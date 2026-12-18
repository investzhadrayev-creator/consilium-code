#!/usr/bin/env python3
"""Слой 2 подбора конкурентов: компании, которых эмитент сам называет конкурентами в годовом отчёте 10-K.

    python3 tools/peers_named.py --as-of YYYY-MM-DD --watchlist config/watchlist.csv [--tickers A,B]
                                 --sic-map Reports/peers/SIC_MAP_<дата>.json [--aliases config/brand_aliases.csv]
                                 --out-dir Reports/peers

Пишет NAMED_<as-of>.json и .md. Инструмент только читает SEC и пишет файлы со списками; в оценки, вердикты и
сообщения не подключён. Внешние модели (LLM) не вызываются: разбор детерминированный (регулярные выражения).
Сеть -- только через ef._throttle/ef.SEC_USER_AGENT (те же паузы и User-Agent из SEC_USER_AGENT, что у ef._get).
В проекте нет готового чтения HTML-текста отчётов: ef._get разбирает только JSON, поэтому текст документа
читается функцией fetch_text ниже -- с тем же _throttle и тем же User-Agent.

ГЛАВНЫЙ ИНВАРИАНТ: Missing != zero != default. Нет 10-K (иностранный эмитент), нет раздела о конкуренции, нет
совпадений -- именованный отказ или пустой слой 2 с причиной, а не «похожие» компании.

Что считается совпадением:
  * ключ компании -- её название из SEC без правовой формы, служебных слов и обозначений классов акций;
    совпадение целой фразой, С УЧЁТОМ РЕГИСТРА, по границам слов. Название SEC целиком в верхнем регистре
    (NVIDIA CORP) пробуется в двух видах: как есть и в «Заглавном» виде (слова длиннее трёх букв; короткие -- как есть);
  * однословный ключ из COMMON_WORD_KEYS (обычное английское слово) не используется;
  * марка из config/brand_aliases.csv (alias,ticker) засчитывается её владельцу; пустой тикер -- «названа, но без
    отчётности SEC», в список для сравнения не идёт;
  * сама компания (по CIK, значит и её второй класс акций) и компании без 10-Q не берутся.
"""
import argparse
import csv
import datetime as dt
import gzip
import html
import json
import os
import re
import sys
import urllib.request

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peers_auto as P   # noqa: E402

ef = P.ef
ROOT = P.ROOT
SECTION_MAX = 20_000
QUOTE_MAX = 300
HEADING_MAX = 80          # заголовок -- короткая строка
PARAGRAPH_MIN = 80        # за заголовком идёт абзац (так отличаем заголовок от строки оглавления и от списка названий)
SUBMISSIONS_URL = P.SUBMISSIONS_URL
TICKERS_URL = P.TICKERS_URL
NO_SEC = "названа, но без отчётности SEC"

# Однословные ключи, совпадающие с обычным английским словом: по названию компании НЕ ищем (ложные срабатывания).
# Марки из brand_aliases.csv этим списком не ограничены -- их владелец назван оператором явно.
COMMON_WORD_KEYS = frozenset("""
target block gap ally apple best general first national american united global western southern northern central
pacific atlantic summit dollar express republic capital focus citizen progressive chase wells cable charter sun power
energy engine hub one fox news live pool rocket affirm upstart
""".split())

LEGAL_WORDS = frozenset("""
inc incorporated corp corporation co company ltd limited llc plc holdings holding group the lp
""".split())


# ---------------------------------------------------------------- ключи компаний

def name_keys(name):
    """Ключи поиска из названия SEC: без правовой формы, служебных слов, запятых, точек и обозначений классов акций.
    Пустой список -- ключа нет (в том числе для однословного обычного слова)."""
    if not name:
        return []
    s = re.sub(r"/[A-Za-z]{2,}/?\s*$", " ", name)                       # «/DE», «/NEW/»
    s = re.sub(r"(?i)[-\s]+(?:class|cl)\.?\s*[A-Z0-9]\b", " ", s)       # «Class A», «-CL B»
    s = re.sub(r"[,.]", " ", s)
    words = [w for w in s.split() if w.lower() not in LEGAL_WORDS]
    if not words:
        return []
    key = " ".join(words)
    variants = [key]
    if not any(ch.islower() for ch in key):                              # SEC часто пишет названия ЗАГЛАВНЫМИ
        title = " ".join(w if len(w) <= 3 else w.capitalize() for w in words)
        if title != key:
            variants.append(title)
    if len(words) == 1 and words[0].lower() in COMMON_WORD_KEYS:
        return []
    return [v for v in variants if len(v) >= 2]


def _phrase_re(key):
    parts = [re.escape(p) for p in key.split()]
    return re.compile(r"(?<![A-Za-z0-9])" + r"\s+".join(parts) + r"(?![A-Za-z0-9])")      # регистр -- как есть


def _norm_text(t):
    return t.replace("’", "'").replace("‘", "'").replace(" ", " ")


def read_aliases(path):
    """[(alias, ticker|None)]; файла нет -- None (отличие от пустого файла)."""
    if not path or not os.path.exists(path):
        return None
    out = []
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            a, t = (r.get("alias") or "").strip(), (r.get("ticker") or "").strip().upper()
            if a:
                out.append((_norm_text(a), t or None))
    return out


# ---------------------------------------------------------------- текст отчёта

# Строчные теги (текст внутри слова может лежать в соседних span/ix:*): граница такого тега -- не пробел. Остальные теги -- пробел.
_INLINE_TAG = re.compile(r"(?is)</?(?:span|a|b|i|u|em|strong|font|sup|sub|small|big|ix:[a-z]+)(?=[\s/>])[^>]*>")


def html_to_text(raw):
    raw = re.sub(r"(?is)<ix:header>.*?</ix:header>", " ", raw)
    raw = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h[1-6]|table)>", "\n", raw)
    raw = _INLINE_TAG.sub("", raw)     # строчные теги слово не разрывают: «i</span><span>ncluding» -- одно слово, как в браузере
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in html.unescape(raw).replace(" ", " ").split("\n")]
    lines = [re.sub(r"^([•·◦▪])(?=\S)", r"\1 ", ln) for ln in lines]      # маркер списка в своём span не склеивается с пунктом
    return "\n".join(ln for ln in lines if ln)


def _is_heading_shape(line):
    return (len(line) <= HEADING_MAX and line[:1].isupper() and not line.rstrip().endswith((".", ";", ":", ","))
            and not line.isdigit())


_START = re.compile(r"^(Competition|Competitive|Competitors)\b")
_ITEM = re.compile(r"^(Item|ITEM)\s+\d+[AB]?\b|^(Part|PART)\s+[IV]+\b")


def extract_competition_section(text):
    """(текст раздела, None) либо (None, причина). Раздел -- от заголовка Competition/Competitive/Competitors до
    следующего заголовка (короткая строка без точки, за которой идёт абзац, либо Item/Part); не больше SECTION_MAX знаков.
    Ищется только в части «Business»: до первого настоящего заголовка Item 1A."""
    lines = text.split("\n")

    def is_heading(i):
        ln = lines[i]
        if _ITEM.match(ln):
            return True
        return (_is_heading_shape(ln) and i + 1 < len(lines) and len(lines[i + 1]) >= PARAGRAPH_MIN)

    end_business = len(lines)
    for i, ln in enumerate(lines):
        if re.match(r"^(Item|ITEM)\s+1A\b", ln) and i + 1 < len(lines) and len(lines[i + 1]) >= PARAGRAPH_MIN:
            end_business = i
            break
    for i in range(end_business):
        if _START.match(lines[i]) and _is_heading_shape(lines[i]) and i + 1 < len(lines) and len(lines[i + 1]) >= PARAGRAPH_MIN:
            body = []
            for j in range(i + 1, end_business):
                if is_heading(j) and not _START.match(lines[j]):
                    break
                body.append(lines[j])
            sec = "\n".join(body)
            if not sec.strip():
                continue
            return sec[:SECTION_MAX], None
    return None, "в части «Business» не найден заголовок Competition/Competitive/Competitors с текстом под ним"


# ---------------------------------------------------------------- поиск названных

def _quote(section, pos, end):
    """Предложение раздела, где найдено совпадение; не длиннее QUOTE_MAX (окно вокруг совпадения)."""
    a = max(section.rfind(". ", 0, pos), section.rfind("\n", 0, pos))
    a = 0 if a < 0 else a + 1
    cut = [m for m in (section.find(". ", end), section.find("\n", end)) if m >= 0]
    b = min(cut) + 1 if cut else len(section)
    s = section[a:b].strip()
    if len(s) > QUOTE_MAX:
        rel = max(0, pos - a - (QUOTE_MAX - (end - pos)) // 2)
        s = section[a + rel:a + rel + QUOTE_MAX].strip()
        if len(s) > QUOTE_MAX:
            s = s[:QUOTE_MAX]
    return re.sub(r"\s+", " ", s)


def _representatives(smap):
    """{cik: кандидат}: главный класс акций -- первый в порядке company_tickers.json (как в слое 1)."""
    return P.representatives(smap["candidates"])


def find_named(section, company, smap, aliases, tickers_all=None):
    """(найденные, названные без отчётности SEC, исключённые). Одна запись на тикер -- с самым ранним совпадением."""
    section = _norm_text(section)
    rep = _representatives(smap)
    by_t = {c["ticker"]: c for c in smap["candidates"]}
    hits = {}      # cik -> (pos, end, kind, key)
    no_sec, excluded = {}, []

    def note(cik, pos, end, kind, key):
        if cik not in hits or pos < hits[cik][0]:
            hits[cik] = (pos, end, kind, key)

    for cik, c in rep.items():
        for key in name_keys(c.get("name")):
            m = _phrase_re(key).search(section)
            if m:
                note(cik, m.start(), m.end(), "name", key)
    for alias, tkr in aliases or []:
        m = _phrase_re(alias).search(section)
        if not m:
            continue
        if tkr is None:
            no_sec.setdefault(alias, {"alias": alias, "note": NO_SEC, "sentence": _quote(section, m.start(), m.end())})
            continue
        owner = by_t.get(tkr)
        if owner is None:
            if tickers_all is None:
                reason = "нет в круге SIC_MAP; наличие в company_tickers.json не проверено (список не получен)"
            else:
                reason = "тикер не найден" if tkr not in tickers_all else "вне круга кандидатов SIC_MAP"
            excluded.append({"alias": alias, "ticker": tkr, "reason": reason})
            continue
        note(owner["cik"], m.start(), m.end(), "brand", alias)
    found = []
    for cik, (pos, end, kind, key) in sorted(hits.items(), key=lambda kv: kv[1][0]):
        c = rep[cik]
        if cik == company["cik"]:
            continue                                            # сама компания и её второй класс акций
        if c.get("has_10q") is not True:
            excluded.append({"ticker": c["ticker"], "key": key, "reason": "нет формы 10-Q на дату as-of"})
            continue
        found.append({"ticker": c["ticker"], "name": c.get("name"), "matched_by": {"kind": kind, "key": key},
                      "sentence": _quote(section, pos, end)})
    return found, list(no_sec.values()), excluded


# ---------------------------------------------------------------- сеть

def fetch_text(url):
    """Текст документа SEC: те же паузы (ef._throttle) и User-Agent (SEC_USER_AGENT), что у ef._get."""
    ef._throttle()
    req = urllib.request.Request(url, headers={"User-Agent": ef.SEC_USER_AGENT, "Accept-Encoding": "gzip, deflate"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="replace")


def latest_10k(sub, as_of):
    """Последний 10-K с датой подачи <= as-of: (запись, None) либо (None, причина)."""
    rec = ((sub.get("filings") or {}).get("recent")) or {}
    forms, dates = rec.get("form") or [], rec.get("filingDate") or []
    accs, docs = rec.get("accessionNumber") or [], rec.get("primaryDocument") or []
    best = None
    for i, f in enumerate(forms):
        if f == "10-K" and i < min(len(dates), len(accs), len(docs)) and dates[i] <= as_of:
            if best is None or dates[i] > best["filed"]:
                best = {"form": f, "filed": dates[i], "accession": accs[i], "primary_document": docs[i]}
    if best:
        return best, None
    if any(f in ("20-F", "40-F") for f in forms):
        return None, "годового отчёта 10-K нет (подаёт 20-F/40-F -- иностранный эмитент)"
    return None, "10-K с датой подачи не позже %s не найден среди последних подач эмитента" % as_of


def build_named_company(ticker, smap, as_of, aliases, get, get_text, tickers_all=None):
    by_t = {c["ticker"]: c for c in smap["candidates"]}
    base = {"ticker": ticker}
    comp = by_t.get(ticker)
    if comp is None:
        return dict(base, refusal={"reason": "тикера нет в круге кандидатов SIC_MAP"})
    base.update(cik=comp["cik"], name=comp.get("name"))
    try:
        sub = get(SUBMISSIONS_URL % comp["cik"])
    except Exception as e:
        return dict(base, refusal={"reason": "карточка эмитента не получена: %s" % str(e)[:100]})
    filing, why = latest_10k(sub, as_of)
    if filing is None:
        return dict(base, refusal={"reason": why})
    url = "https://www.sec.gov/Archives/edgar/data/%d/%s/%s" % (int(comp["cik"]), filing["accession"].replace("-", ""),
                                                                 filing["primary_document"])
    filing["url"] = url
    base["filing"] = filing
    try:
        text = html_to_text(get_text(url))
    except Exception as e:
        return dict(base, refusal={"reason": "текст 10-K не получен: %s" % str(e)[:100]})
    section, why = extract_competition_section(text)
    if section is None:
        return dict(base, refusal={"reason": why})
    found, no_sec, excluded = find_named(section, comp, smap, aliases, tickers_all)
    for f in found:
        f["accession"] = filing["accession"]
    base.update(section_chars=len(section), named=found, named_without_sec=no_sec, excluded=excluded)
    return base


# ---------------------------------------------------------------- вывод

def named_md(as_of, res):
    ok = [r for r in res if "refusal" not in r]
    L = ["# Конкуренты, названные компанией в годовом отчёте — на %s" % as_of, "",
         "Слой 2: из раздела о конкуренции последнего 10-K. Компаний с разобранным разделом: %d из %d." % (len(ok), len(res)), ""]
    for r in res:
        L.append("## %s" % r["ticker"])
        if "refusal" in r:
            L += ["- **Отказ:** %s" % r["refusal"]["reason"], ""]
            continue
        L.append("- Отчёт: %s, подан %s" % (r["filing"]["accession"], r["filing"]["filed"]))
        if not r["named"]:
            L.append("- Совпадений нет: слой 2 пуст (итог — из слоя 1).")
        for n in r["named"]:
            L.append("- %s (%s) — найден по %s «%s»: «%s»" % (n["ticker"], n["name"], "марке" if n["matched_by"]["kind"] == "brand"
                                                             else "названию", n["matched_by"]["key"], n["sentence"]))
        for n in r["named_without_sec"]:
            L.append("- %s — %s: «%s»" % (n["alias"], n["note"], n["sentence"]))
        for e in r["excluded"]:
            L.append("- Не взят: %s — %s" % (e.get("ticker") or e.get("alias"), e["reason"]))
        L.append("")
    return "\n".join(L)


def _tickers(args):
    out = [t.strip().upper() for t in (args.tickers or "").split(",") if t.strip()]
    if args.watchlist:
        with open(args.watchlist, encoding="utf-8") as f:
            out += [r["ticker"].strip().upper() for r in csv.DictReader(f) if (r.get("ticker") or "").strip()]
    return list(dict.fromkeys(out))


def main(argv, get=None, get_text=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--tickers", default="")
    ap.add_argument("--watchlist", default="")
    ap.add_argument("--sic-map", required=True)
    ap.add_argument("--aliases", default=os.path.join(ROOT, "config", "brand_aliases.csv"))
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    try:
        dt.date.fromisoformat(a.as_of)
    except ValueError:
        print("as-of должна быть датой YYYY-MM-DD")
        return 2
    tickers = _tickers(a)
    if not tickers:
        print("не заданы тикеры (--tickers / --watchlist)")
        return 2
    aliases = read_aliases(a.aliases)
    if aliases is None:
        print("нет файла марок %s: без него слой 2 неполон, остановка" % a.aliases)
        return 2
    with open(a.sic_map, encoding="utf-8") as f:
        smap = json.load(f)
    if get is None:
        if not os.environ.get("SEC_USER_AGENT"):
            print("SEC_USER_AGENT не задан: запросы в SEC без настоящего User-Agent не отправляем")
            return 2
        get = ef._get
    get_text = get_text or fetch_text
    tickers_all = None
    try:
        tickers_all = {str(r["ticker"]).upper() for r in get(TICKERS_URL).values()}
    except Exception as e:
        print("company_tickers.json не получен (пометка «тикер не найден» будет недоступна): %s" % str(e)[:100], file=sys.stderr)
    os.makedirs(a.out_dir, exist_ok=True)
    res = []
    for t in tickers:
        try:
            r = build_named_company(t, smap, a.as_of, aliases, get, get_text, tickers_all)
        except Exception as e:      # сбой одной компании не останавливает остальные
            r = {"ticker": t, "refusal": {"reason": "внутренняя ошибка: %s" % str(e)[:120]}}
        res.append(r)
    doc = {"as_of": a.as_of, "sic_map": a.sic_map, "aliases_file": a.aliases, "aliases_count": len(aliases),
           "tickers_list_available": tickers_all is not None, "companies": res}
    with open(os.path.join(a.out_dir, "NAMED_%s.json" % a.as_of), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    with open(os.path.join(a.out_dir, "NAMED_%s.md" % a.as_of), "w", encoding="utf-8") as f:
        f.write(named_md(a.as_of, res))
    got = sum(1 for r in res if "refusal" not in r)
    print("компаний с разобранным разделом: %d из %d" % (got, len(res)))
    return 0 if got else 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
