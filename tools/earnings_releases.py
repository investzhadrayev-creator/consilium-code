#!/usr/bin/env python3
"""Пресс-релизы компаний о квартальных результатах (8-K, пункт 2.02, приложение EX-99.x) из SEC.

    python3 tools/earnings_releases.py --as-of YYYY-MM-DD --tickers NVDA,META [--quarters 8] --out-dir Reports/releases

Инструмент только читает SEC и пишет файлы. В оценки, вердикты и цены не подключён. ИИ в нём нет:
прогноз не извлекается и не пересказывается -- сохраняется текст первоисточника, а места, где прогноз
МОЖЕТ находиться, помечаются списком слов (outlook_candidates). Кандидат -- повод прочитать, не вывод.

Сетевой код, User-Agent (env SEC_USER_AGENT) и ограничение частоты запросов берутся из
CONSILIUM_REPO_v4_2_<новейший>/microservice/edgar_facts.py (_throttle, SEC_USER_AGENT); сетка кварталов --
из tools/quarterly_facts.py (_grid). Не дублируются.

ГЛАВНЫЙ ИНВАРИАНТ: Missing != zero != default. Чего нет (время приёма, приложение, квартал) -- в манифесте
{"refusal": причина} и запись в refusals, а не пустая строка, не дата подачи вместо времени приёма и не
"ближайший" квартал. Отказ по одному релизу не останавливает остальные.

Способ определения типа приложения: страница документов фильтра <accn>-index.htm, таблица
«Document Format Files», колонка Type (EX-99.1, EX-99.2 ...). Имя файла и порядок в списке не используются:
у Nvidia релиз -- q3fy27pr.htm, у других -- ex991.htm или произвольное имя.
Код возврата: 0 -- получена хотя бы одна компания; 2 -- неверные аргументы / нет SEC_USER_AGENT; 4 -- ни одной.
"""
import argparse
import datetime as dt
import gzip
import hashlib
import html.parser
import json
import os
import re
import sys
import urllib.request

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import quarterly_facts as Q   # noqa: E402  (подключает edgar_facts новейшего дерева)

ef = Q.ef
BIND_MAX_DAYS = 100        # квартал привязывается, если конец квартала раньше подачи не более чем на 100 дней
EX_RE = re.compile(r"^EX-99(\.(\d+))?$", re.I)
SAFE_HARBOR_RE = re.compile(r"forward[- ]looking statements|safe harbor", re.I)

# Признаки прогноза. Список широкий намеренно: лучше лишний кандидат, чем пропущенный прогноз
# (пропуск молчаливый, лишний кандидат виден читателю). Обоснование -- в описании PR.
OUTLOOK_PATTERNS = [
    r"\boutlook\b", r"\bguidance\b", r"\bforecasts?\b", r"\bexpects?\b", r"\bexpected\b", r"\bexpecting\b",
    r"\banticipat\w*", r"\bprojects?\b", r"\bprojected\b", r"\bprojections?\b", r"\btargets?\b",
    r"\bfor the (?:\w+\s+){1,3}quarter of (?:fiscal|fy)", r"\bfull[- ]year\b", r"\bfull fiscal year\b",
    r"\bfor (?:fiscal|the year)\s+20\d\d\b", r"\bnext quarter\b", r"\bnext fiscal\b",
    r"\braises?\b", r"\braised\b", r"\blowers?\b", r"\blowered\b", r"\breaffirm\w*", r"\breiterat\w*",
    r"\bplus or minus\b", r"\b(?:is|are) (?:expected|projected) to be\b",
]
OUTLOOK_RE = re.compile("|".join(OUTLOOK_PATTERNS), re.I)


class Refuse(Exception):
    pass


def _d(s):
    return dt.date.fromisoformat(s)


# ---------- сеть (только поверх edgar_facts) ----------

def _get_text(url):
    ef._throttle()
    req = urllib.request.Request(url, headers={"User-Agent": ef.SEC_USER_AGENT, "Accept-Encoding": "gzip, deflate",
                                               "Host": url.split("/")[2]})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", "replace")


def _live_deps():
    return {"resolve_cik": ef._resolve_cik, "companyfacts": ef._companyfacts,
            "submissions": lambda cik: ef._get("https://data.sec.gov/submissions/CIK%s.json" % cik),
            "submissions_page": lambda name: ef._get("https://data.sec.gov/submissions/%s" % name),
            "text": _get_text}


# ---------- HTML -> текст ----------

_BLOCK = {"p", "div", "br", "li", "ul", "ol", "table", "h1", "h2", "h3", "h4", "h5", "h6", "section", "hr",
          "center", "pre", "blockquote", "tbody", "thead"}


class _Text(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines, self.cur = [], []
        self.skip = 0
        self.in_row = False
        self.cell = None
        self.cell_depth = 0
        self.cells = []

    def _flush(self):
        t = " ".join("".join(self.cur).split())
        if t:
            self.lines.append(t)
        self.cur = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "td" or tag == "th":
            if self.cell is not None:
                self.cell_depth += 1
            elif self.in_row:
                self.cell = []
        elif tag == "tr":
            if self.cell is not None:
                self.cur.append(" ")
            else:
                self._flush()
                self.in_row, self.cells = True, []
        elif tag in _BLOCK:
            if self.cell is not None:
                self.cell.append(" ")
            else:
                self._flush()

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag == "td" or tag == "th":
            if self.cell is not None and self.cell_depth > 0:
                self.cell_depth -= 1
            elif self.cell is not None:
                t = " ".join("".join(self.cell).split())
                if t:                       # пустые ячейки-распорки отбрасываются, числа остаются в своей строке
                    self.cells.append(t)
                self.cell = None
        elif tag == "tr" and self.cell is None and self.in_row:
            if self.cells:
                self.lines.append("\t".join(self.cells))
            self.in_row, self.cells = False, []
        elif tag in _BLOCK and self.cell is None:
            self._flush()

    def handle_data(self, data):
        if self.skip:
            return
        (self.cell if self.cell is not None else self.cur).append(data)


def html_to_text(raw):
    p = _Text()
    p.feed(raw)
    p.close()
    p._flush()
    return "\n".join(p.lines) + "\n" if p.lines else ""


def to_text(name, raw):
    if name.lower().endswith((".htm", ".html")) or re.search(r"<\s*(html|body|table|p|div)\b", raw[:5000], re.I):
        return html_to_text(raw)
    lines = [" ".join(l.split()) for l in raw.replace("\r", "").split("\n")]
    out, blank = [], False
    for l in lines:
        if not l:
            if not blank and out:
                out.append("")
            blank = True
        else:
            out.append(l)
            blank = False
    return "\n".join(out).strip("\n") + "\n" if any(out) else ""


# ---------- страница документов фильтра ----------

class _Index(html.parser.HTMLParser):
    """Таблица «Document Format Files»: строки (Document, href, Type)."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_tbl = False
        self.row = None
        self.cell = None
        self.rows = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self.in_tbl = "Document Format Files" in (a.get("summary") or "")
        elif self.in_tbl and tag == "tr":
            self.row = []
        elif self.in_tbl and self.row is not None and tag in ("td", "th"):
            self.cell = {"text": "", "href": None}
        elif self.cell is not None and tag == "a" and a.get("href"):
            self.cell["href"] = a["href"]

    def handle_endtag(self, tag):
        if tag == "table":
            self.in_tbl = False
        elif tag in ("td", "th") and self.cell is not None:
            self.row.append(self.cell)
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if len(self.row) >= 4:
                self.rows.append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell["text"] += data


def parse_index(raw):
    p = _Index()
    p.feed(raw)
    out = []
    for r in p.rows:
        typ = " ".join(r[3]["text"].split())
        href = r[2]["href"]
        if href:
            out.append({"name": href.rsplit("/", 1)[-1], "href": href, "type": typ})
    return out


# ---------- привязка к кварталу, кандидаты ----------

def quarter_ends(facts):
    return [e for e in Q._grid(facts, 400) if e]


def bind_quarter(filed, ends):
    """Ближайший конец квартала, предшествующий подаче (строго раньше) не более чем на 100 дней."""
    prev = [e for e in ends if e < filed]
    if not prev:
        raise Refuse("в сетке кварталов компании нет конца квартала раньше даты подачи")
    e = max(prev)
    days = (_d(filed) - _d(e)).days
    if days > BIND_MAX_DAYS:
        raise Refuse("ближайший конец квартала %s раньше подачи на %d дн. (> %d)" % (e, days, BIND_MAX_DAYS))
    return e


def outlook_candidates(text):
    """Строки текста (абзац или строка таблицы) с признаками прогноза. start/end -- символы файла.
    Абзац-кандидат (не строка таблицы) захватывает примыкающие за ним строки таблицы: прогноз часто стоит
    таблицей под заголовком «Guidance», а в строках таблицы («Reported Revenue ... $6.710 billion») слов-признаков нет."""
    lines, pos = [], 0
    for line in text.split("\n"):
        lines.append((pos, pos + len(line), line))
        pos += len(line) + 1
    out, i = [], 0
    while i < len(lines):
        start, end, line = lines[i]
        if not (line.strip() and OUTLOOK_RE.search(line)):
            i += 1
            continue
        c = {"matched": sorted({m.group(0).lower() for m in OUTLOOK_RE.finditer(line)})}
        j = i + 1
        if "\t" not in line:
            while j < len(lines) and "\t" in lines[j][2]:
                j += 1
            if j > i + 1:
                c["table_rows_following"] = j - i - 1
        end = lines[j - 1][1]
        c.update({"start": start, "end": end, "text": text[start:end][:300]})
        if SAFE_HARBOR_RE.search(line):
            c["safe_harbor_boilerplate"] = True
        out.append(c)
        i = j
    return out


# ---------- список релизов ----------

def _rows(block):
    n = len(block.get("accessionNumber") or [])
    keys = ["accessionNumber", "form", "items", "filingDate", "acceptanceDateTime", "primaryDocument"]
    for i in range(n):
        r = {k: (block.get(k) or [None] * n)[i] if len(block.get(k) or []) == n else None for k in keys}
        yield r


def _is_202(r):
    return "2.02" in [x.strip() for x in str(r.get("items") or "").split(",")]


def find_filings(cik, as_of, n, deps):
    """8-K с пунктом 2.02, поданные не позже as-of; последние n. 8-K/A -- отдельно, не входят в n."""
    sub = deps["submissions"](cik)
    pages = list(((sub.get("filings") or {}).get("files")) or [])
    rows = list(_rows((sub.get("filings") or {}).get("recent") or {}))

    def pick():
        base = [r for r in rows if r["form"] == "8-K" and _is_202(r) and r["filingDate"] and r["filingDate"] <= as_of]
        return sorted(base, key=lambda r: (r["filingDate"], r["accessionNumber"]), reverse=True)

    # старые страницы -- только если последних не хватает
    while len(pick()) < n and pages:
        pg = pages.pop(0)
        rows += list(_rows(deps["submissions_page"](pg["name"])))
    chosen = pick()[:n]
    if not chosen:
        return [], []
    floor = chosen[-1]["filingDate"]
    amend = [r for r in rows if r["form"] == "8-K/A" and _is_202(r) and r["filingDate"]
             and floor <= r["filingDate"] <= as_of]
    amend.sort(key=lambda r: (r["filingDate"], r["accessionNumber"]), reverse=True)
    return chosen, amend


def _slug(typ):
    return typ.lower().replace("-", "").replace(".", "-")     # EX-99.1 -> ex99-1


def process_release(r, cik, ticker, ends, out_dir, deps):
    """-> (запись манифеста, список отказов). Сбой одного релиза не бросает исключение наружу."""
    accn, filed = r["accessionNumber"], r["filingDate"]
    rec = {"accn": accn, "form": r["form"], "items": r["items"], "filed": filed}
    if r["form"] == "8-K/A":
        rec["amendment"] = True
    refs = []

    def refuse(field, why):
        refs.append({"accn": accn, "field": field, "reason": why})
        return {"refusal": why}

    rec["acceptance_datetime"] = r["acceptanceDateTime"] if r.get("acceptanceDateTime") else \
        refuse("acceptance_datetime", "в списке документов SEC нет времени приёма (acceptanceDateTime)")
    try:
        rec["period_end"] = bind_quarter(filed, ends)
    except Refuse as e:
        rec["period_end"] = refuse("period_end", str(e))
    nodash = accn.replace("-", "")
    base = "https://www.sec.gov/Archives/edgar/data/%d/%s/" % (int(cik), nodash)
    rec["index_url"] = base + "%s-index.htm" % accn
    try:
        docs = parse_index(deps["text"](rec["index_url"]))
    except Exception as e:
        docs = None
        rec["exhibit"] = refuse("exhibit", "ошибка сети при загрузке списка документов фильтра: %s" % str(e)[:120])
    if docs is not None:
        exs = [(d, EX_RE.match(d["type"])) for d in docs]
        exs = sorted([(d, m) for d, m in exs if m], key=lambda x: (int(x[1].group(2) or 0), x[0]["name"]))
        if not exs:
            rec["exhibit"] = refuse("exhibit", "в фильтре нет приложения типа EX-99.x")
        else:
            saved = []
            for d, _m in exs:
                url = "https://www.sec.gov" + d["href"] if d["href"].startswith("/") else base + d["name"]
                try:
                    txt = to_text(d["name"], deps["text"](url))
                except Exception as e:
                    saved.append({"type": d["type"], "name": d["name"], "url": url,
                                  "refusal": refuse("exhibit_text:%s" % d["type"], "ошибка сети при загрузке приложения: %s" % str(e)[:120])})
                    continue
                if not txt.strip():
                    saved.append({"type": d["type"], "name": d["name"], "url": url,
                                  "refusal": refuse("exhibit_text:%s" % d["type"], "после преобразования текст пуст")})
                    continue
                fn = "%s_%s_%s.txt" % (filed, accn, _slug(d["type"]))
                tdir = os.path.join(out_dir, ticker)
                os.makedirs(tdir, exist_ok=True)
                with open(os.path.join(tdir, fn), "w", encoding="utf-8", newline="\n") as f:
                    f.write(txt)
                cands = outlook_candidates(txt)
                e = {"type": d["type"], "name": d["name"], "url": url, "file": "%s/%s" % (ticker, fn),
                     "sha256": hashlib.sha256(txt.encode("utf-8")).hexdigest(), "chars": len(txt),
                     "outlook_candidates": cands}
                if not cands:
                    e["outlook_candidates_note"] = "признаков прогноза не найдено"
                saved.append(e)
            prim = next((e for e in saved if e["type"].upper() == "EX-99.1"), None)
            if prim is None:
                rec["exhibit"] = refuse("exhibit", "нет приложения EX-99.1 (есть: %s)" % ", ".join(e["type"] for e in saved))
            elif "refusal" in prim:
                rec["exhibit"] = prim["refusal"]
            else:
                rec["exhibit"] = {"name": prim["name"], "type": prim["type"]}
                for k in ("url", "file", "sha256", "chars", "outlook_candidates", "outlook_candidates_note"):
                    if k in prim:
                        rec[k] = prim[k]
            others = [e for e in saved if e is not prim]
            if others:
                rec["other_exhibits"] = others
    return rec, refs


def build_company(ticker, as_of, n, out_dir, deps):
    base = {"ticker": ticker, "as_of": as_of, "quarters_requested": n, "releases": [], "refusals": []}
    try:
        cik = deps["resolve_cik"](ticker)
    except Exception as e:
        return dict(base, company_refusal={"reason": "ошибка сети при поиске CIK: %s" % str(e)[:120]})
    if not cik:
        return dict(base, company_refusal={"reason": "неизвестный тикер: нет в списке SEC"})
    base["cik"] = cik
    try:
        chosen, amend = find_filings(cik, as_of, n, deps)
    except Exception as e:
        return dict(base, company_refusal={"reason": "ошибка сети при загрузке списка документов: %s" % str(e)[:120]})
    if not chosen:
        return dict(base, company_refusal={"reason": "нет 8-K с пунктом 2.02, поданных не позже as-of"})
    ends = None
    try:
        raw = deps["companyfacts"](cik)
        ends = quarter_ends(ef._filter_facts_as_of(raw, as_of))
    except Exception as e:
        grid_why = "ошибка сети/данных при загрузке сетки кварталов: %s" % str(e)[:120]
    for r in chosen + amend:
        if ends is None:
            rec, refs = process_release_no_grid(r, cik, ticker, grid_why, out_dir, deps)
        else:
            try:
                rec, refs = process_release(r, cik, ticker, ends, out_dir, deps)
            except Exception as e:
                rec = {"accn": r["accessionNumber"], "form": r["form"], "items": r["items"], "filed": r["filingDate"],
                       "refusal": "внутренняя ошибка: %s" % str(e)[:120]}
                refs = [{"accn": r["accessionNumber"], "field": "release", "reason": rec["refusal"]}]
        base["releases"].append(rec)
        base["refusals"] += refs
    return base


def process_release_no_grid(r, cik, ticker, why, out_dir, deps):
    """Сетка кварталов недоступна: привязка -- отказ, остальное как обычно (передаём пустую сетку)."""
    rec, refs = process_release(r, cik, ticker, [], out_dir, deps)
    for x in refs:
        if x["field"] == "period_end":
            x["reason"] = why
            rec["period_end"] = {"refusal": why}
    return rec, refs


# ---------- вывод ----------

def coverage_md(as_of, n, results):
    L = ["# Покрытие пресс-релизов о результатах на %s" % as_of, "",
         "Релиз = 8-K с пунктом 2.02, поданный не позже as-of; берутся последние %d. 8-K/A считаются отдельно и в %d не входят. "
         "Кандидаты прогноза — места текста с признаками прогноза (список слов), не извлечённый прогноз. Отказы — с причиной, подстановок нет." % (n, n), "",
         "| Компания | Релизов найдено из %d | С текстом EX-99.1 | Привязано к кварталу | С кандидатами прогноза | 8-K/A | Отказов | Первая причина отказа |" % n,
         "|---|---|---|---|---|---|---|---|"]
    for t, r in results:
        if r.get("company_refusal"):
            L.append("| %s | — | — | — | — | — | компания целиком | %s |" % (t, r["company_refusal"]["reason"]))
            continue
        rels = [x for x in r["releases"] if not x.get("amendment")]
        am = [x for x in r["releases"] if x.get("amendment")]
        txt = sum(1 for x in rels if "sha256" in x)
        bound = sum(1 for x in rels if isinstance(x.get("period_end"), str))
        cand = sum(1 for x in rels if x.get("outlook_candidates"))
        first = "%s, %s: %s" % (r["refusals"][0]["accn"], r["refusals"][0]["field"], r["refusals"][0]["reason"]) if r["refusals"] else "—"
        L.append("| %s | %d из %d | %d | %d | %d | %d | %d | %s |" % (t, len(rels), n, txt, bound, cand, len(am), len(r["refusals"]), first))
    return "\n".join(L) + "\n"


def _tickers(s):
    seen, res = set(), []
    for t in (x.strip().upper() for x in s.split(",")):
        if t and t not in seen:
            seen.add(t)
            res.append(t)
    return res


def main(argv, deps=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--tickers", default="")
    ap.add_argument("--quarters", type=int, default=8)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    try:
        _d(a.as_of)
    except ValueError:
        print("as-of должна быть датой YYYY-MM-DD")
        return 2
    tickers = _tickers(a.tickers)
    if not tickers or a.quarters < 1:
        print("не заданы тикеры (--tickers) или --quarters < 1")
        return 2
    if deps is None:
        if not os.environ.get("SEC_USER_AGENT"):
            print("SEC_USER_AGENT не задан: запросы в SEC без настоящего User-Agent не отправляем")
            return 2
        deps = _live_deps()
    os.makedirs(a.out_dir, exist_ok=True)
    results, got = [], 0
    for t in tickers:
        try:
            r = build_company(t, a.as_of, a.quarters, a.out_dir, deps)
        except Exception as e:      # сбой одной компании не останавливает остальные
            r = {"ticker": t, "as_of": a.as_of, "releases": [], "refusals": [],
                 "company_refusal": {"reason": "внутренняя ошибка: %s" % str(e)[:120]}}
        with open(os.path.join(a.out_dir, "%s_releases_%s.json" % (t, a.as_of)), "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
        if not r.get("company_refusal"):
            got += 1
        results.append((t, r))
    with open(os.path.join(a.out_dir, "COVERAGE_%s.md" % a.as_of), "w", encoding="utf-8") as f:
        f.write(coverage_md(a.as_of, a.quarters, results))
    print("компаний получено: %d из %d" % (got, len(tickers)))
    return 0 if got else 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
