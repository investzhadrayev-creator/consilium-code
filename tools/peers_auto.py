#!/usr/bin/env python3
"""Автоматический подбор конкурентов по открытым данным SEC: та же отрасль (код SIC), ближайшие по выручке.

    python3 tools/peers_auto.py --as-of YYYY-MM-DD --watchlist config/watchlist.csv [--tickers A,B]
                                [--n 5] [--min-revenue 300000000] [--sic-map <файл>] --out-dir Reports/peers

Инструмент только читает SEC и пишет файлы со списками. В оценки, вердикты, цены и сообщения
оператору не подключён. Сеть -- ТОЛЬКО через ef._get (пауза и User-Agent из SEC_USER_AGENT) из
CONSILIUM_REPO_v4_2_<новейший>/microservice/edgar_facts.py; теги выручки берутся оттуда же
(ef.DURATION_TAGS["revenue"], тот же порядок).

ГЛАВНЫЙ ИНВАРИАНТ: Missing != zero != default. Нет кода SIC, нет выручки компании в срезе, не набралось
ни одного кандидата даже на двух цифрах -- именованный отказ с причиной, а не пустой и не «похожий» список.
Отказ по одной компании не останавливает остальные.

Решения, принятые здесь (подробности -- в описании PR):
  * Выручка кандидата при нескольких тегах: первый по приоритету тег таблицы, у которого в срезе есть
    значение (в годовом коде при отсутствии одного тега на всё окно -- тоже приоритет). Тег пишется в файл.
    Нулевая и отрицательная выручка -- отсутствие (как DROP_ZERO_FIELDS в годовом коде).
  * Выручка -- из двух срезов: календарный год as-of (Y) и предыдущий (Y-1). Есть оба -- берётся Y, один -- он;
    год пишется у каждой компании (revenue_year), а не один на файл. Круг кандидатов -- объединение обоих срезов.
  * Срез frames SEC не фильтруется по дате подачи (в нём нет поля filed): as-of выбирает только год среза
    и отсечку формы 10-Q по дате подачи (filingDate <= as-of).
  * Две строки одного CIK (классы акций) -- одна компания: в списке остаётся тикер, первый по алфавиту.
"""
import argparse
import csv
import datetime as dt
import glob
import json
import math
import os
import re
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def _latest_repo_dir():
    keyed = []
    for d in glob.glob(os.path.join(ROOT, "CONSILIUM_REPO_v4_2_*")):
        m = re.search(r"v4_2_(\d+)$", d)
        if m:
            keyed.append((int(m.group(1)), d))
    return max(keyed)[1] if keyed else None


_REPO = _latest_repo_dir()
if _REPO is None:
    raise SystemExit("нет каталога CONSILIUM_REPO_v4_2_*")
sys.path.insert(0, os.path.join(_REPO, "microservice"))
import edgar_facts as ef   # noqa: E402

REVENUE_TAGS = list(ef.DURATION_TAGS["revenue"])
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FRAMES_URL = "https://data.sec.gov/api/xbrl/frames/us-gaap/%s/USD/CY%d.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK%s.json"
MIN_POOL = 3
LEVELS = (4, 3, 2)
NOT_OPERATING = "не операционная компания (у эмитента нет кода SIC)"


class MapError(Exception):
    """Круг кандидатов построить нельзя (сетевой сбой): молча неполный круг хуже остановки."""


def _d(s):
    return dt.date.fromisoformat(s)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# ---------------------------------------------------------------- круг кандидатов (сеть)

def _frame(get, tag, year):
    """Срез одного тега за календарный год. 404 -- среза нет (пусто); любой другой сбой -- MapError."""
    try:
        data = get(FRAMES_URL % (tag, year))
    except Exception as e:
        if getattr(e, "code", None) == 404:
            return []
        raise MapError("срез %s CY%d не получен: %s" % (tag, year, str(e)[:100]))
    rows = (data or {}).get("data")
    return rows if isinstance(rows, list) else []


def revenue_for_year(get, year):
    """{cik: {revenue, tag, accession, year}} за один календарный год; приоритет тегов -- по таблице."""
    out = {}
    for tag in REVENUE_TAGS:
        for r in _frame(get, tag, year):
            cik = r.get("cik")
            if cik is None or not _num(r.get("val")) or r["val"] <= 0:
                continue
            out.setdefault(int(cik), {"revenue": r["val"], "tag": tag, "accession": r.get("accn"), "year": year})
    return out


def revenue_by_cik(get, as_of):
    """((Y-1, Y), {cik: запись}): у компании есть Y -- берём Y, иначе Y-1; год пишется в запись. Оба среза пусты -- MapError."""
    y = _d(as_of).year
    cur, prev = revenue_for_year(get, y), revenue_for_year(get, y - 1)
    if not cur and not prev:
        raise MapError("срезы выручки SEC за CY%d и CY%d пусты" % (y - 1, y))
    merged = dict(prev)
    merged.update(cur)          # Y перекрывает Y-1
    return (y - 1, y), merged


def _has_10q(sub, as_of):
    rec = ((sub.get("filings") or {}).get("recent")) or {}
    forms, dates = rec.get("form") or [], rec.get("filingDate") or []
    return any(f == "10-Q" and i < len(dates) and dates[i] <= as_of for i, f in enumerate(forms))


def build_sic_map(get, as_of, min_revenue, targets, progress=None):
    years, rev = revenue_by_cik(get, as_of)
    try:
        trows = list(get(TICKERS_URL).values())
    except Exception as e:
        raise MapError("company_tickers.json не получен: %s" % str(e)[:100])
    by_ticker = {str(r["ticker"]).upper(): (str(r["cik_str"]).zfill(10), r.get("title")) for r in trows}
    not_found = sorted(t for t in targets if t not in by_ticker)
    target_ciks = {by_ticker[t][0] for t in targets if t in by_ticker}
    need = sorted({c for c, _ in by_ticker.values()
                   if c in target_ciks or (int(c) in rev and rev[int(c)]["revenue"] >= min_revenue)})
    subs, failures = {}, []
    for i, cik in enumerate(need):
        if progress and i % 100 == 0:
            progress("карточки эмитентов: %d из %d" % (i, len(need)))
        try:
            subs[cik] = get(SUBMISSIONS_URL % cik)
        except Exception as e:
            failures.append({"cik": cik, "reason": "карточка эмитента не получена: %s" % str(e)[:100]})
    cands = []
    for tkr in sorted(by_ticker):
        cik, title = by_ticker[tkr]
        if cik not in subs:
            continue
        s, r = subs[cik], rev.get(int(cik)) or {}
        cands.append({"ticker": tkr, "cik": cik, "name": s.get("name") or title, "sic": (s.get("sic") or "").strip() or None,
                      "sic_description": s.get("sicDescription") or None, "has_10q": _has_10q(s, as_of),
                      "revenue": r.get("revenue"), "revenue_year": r.get("year"),
                      "revenue_tag": r.get("tag"), "revenue_accession": r.get("accession")})
    return {"as_of": as_of, "min_revenue": min_revenue, "revenue_years": list(years), "revenue_tags": REVENUE_TAGS,
            "tickers_not_found": not_found, "fetch_failures": failures, "candidates": cands}


# ---------------------------------------------------------------- выбор (чистые функции, без сети)

def _sic4(c):
    s = c.get("sic")
    return s.zfill(4) if isinstance(s, str) and s.isdigit() else None


def _valid_revenue(c):
    return _num(c.get("revenue")) and c["revenue"] > 0


def pick_peers(company, cands, n, min_revenue):
    """Возвращает (уровень, [кандидаты по близости выручки]); пул пуст на двух цифрах -- (None, [])."""
    sic, rev = _sic4(company), company["revenue"]
    eligible, seen = [], set()
    for c in sorted(cands, key=lambda x: x["ticker"]):          # один CIK -- одна компания, первый тикер по алфавиту
        if c["cik"] == company["cik"] or c["cik"] in seen or c["ticker"] == company["ticker"]:
            continue
        if not (c.get("has_10q") is True and _valid_revenue(c) and c["revenue"] >= min_revenue and _sic4(c)):
            continue
        seen.add(c["cik"])
        eligible.append(c)
    for level in LEVELS:
        pool = [c for c in eligible if _sic4(c)[:level] == sic[:level]]
        if len(pool) >= MIN_POOL or level == LEVELS[-1]:
            pool.sort(key=lambda c: (abs(math.log(c["revenue"] / rev)), c["ticker"]))
            return (level, pool[:n]) if pool else (None, [])
    return None, []


def _peer_row(c, company):
    return {"ticker": c["ticker"], "name": c.get("name"), "revenue": c["revenue"],
            "revenue_ratio": c["revenue"] / company["revenue"], "sic": _sic4(c),
            "revenue_year": c.get("revenue_year"), "revenue_accession": c.get("revenue_accession")}


def read_override(path):
    """{ticker: {"add": [..], "remove": [..]}}; файла нет -- None (нормальный случай)."""
    if not path or not os.path.exists(path):
        return None
    out = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            t = (r.get("ticker") or "").strip().upper()
            if not t:
                continue
            o = out.setdefault(t, {"add": [], "remove": []})
            for k in ("add", "remove"):
                o[k] += [x.strip().upper() for x in (r.get(k) or "").split(";") if x.strip()]
    return out


def build_company(ticker, smap, n, override):
    by_t = {c["ticker"]: c for c in smap["candidates"]}
    base = {"ticker": ticker}
    comp = by_t.get(ticker)
    if comp is None:
        if ticker in (smap.get("tickers_not_found") or []):
            return dict(base, refusal={"reason": "тикер не найден в company_tickers.json SEC: " + NOT_OPERATING})
        return dict(base, refusal={"reason": "тикера нет в круге кандидатов (карточка эмитента не получена или SIC_MAP собран без него)"})
    base.update(cik=comp["cik"], name=comp.get("name"))
    if not _sic4(comp):
        return dict(base, refusal={"reason": NOT_OPERATING})
    base.update(sic=_sic4(comp), sic_description=comp.get("sic_description"))
    if not _valid_revenue(comp):
        ys = smap.get("revenue_years") or [smap.get("revenue_year")]
        return dict(base, refusal={"reason": "нет выручки компании в сводных срезах SEC за %s (ни по одному тегу)"
                                   % " и ".join("CY%s" % y for y in ys)})
    base.update(revenue=comp["revenue"], revenue_year=comp.get("revenue_year"), revenue_tag=comp.get("revenue_tag"),
                revenue_accession=comp.get("revenue_accession"))
    level, picked = pick_peers(comp, smap["candidates"], n, smap["min_revenue"])
    if not picked:
        return dict(base, refusal={"reason": "не набралось ни одного кандидата даже по первым двум цифрам SIC"})
    peers = [_peer_row(c, comp) for c in picked]
    base.update(level=level, peers=peers, manual_override=None)
    o = (override or {}).get(ticker)
    if o:
        applied = {"file": "config/peers_override.csv", "add": [], "remove": [], "remove_not_in_list": [], "add_not_in_circle": []}
        for t in o["remove"]:
            keep = [p for p in peers if p["ticker"] != t]
            (applied["remove"] if len(keep) < len(peers) else applied["remove_not_in_list"]).append(t)
            peers = keep
        for t in o["add"]:
            if t == ticker or any(p["ticker"] == t for p in peers):
                continue
            c = by_t.get(t)
            if c and _valid_revenue(c):
                peers.append(_peer_row(c, comp))
            else:   # данных нет -- строка без чисел, не подстановка
                peers.append({"ticker": t, "name": None, "revenue": None, "revenue_ratio": None, "sic": None,
                              "revenue_year": None, "revenue_accession": None, "manual_unverified": True})
                applied["add_not_in_circle"].append(t)
            applied["add"].append(t)
        base["peers"], base["manual_override"] = peers, applied
    return base


# ---------------------------------------------------------------- сводка для оператора

def _money(v):
    return "нет данных" if v is None else "%.1f млрд $" % (v / 1e9) if v >= 1e9 else "%.0f млн $" % (v / 1e6)


def peers_md(as_of, res, warnings=()):
    ok = [r for r in res if "refusal" not in r]
    L = ["# Конкуренты по отрасли SEC — на %s" % as_of, "",
         "Подобраны автоматически: та же отрасль по классификации SEC, ближайшие по размеру выручки. "
         "Уровень отрасли: 4 цифры кода — самая узкая, 3 — шире, 2 — самая широкая (набрано мало кандидатов). "
         "Компаний с готовым списком: %d из %d." % (len(ok), len(res)), "",
         "Выручка — за последний закрытый финансовый год каждой компании (срезы SEC за Y−1 и Y).", "",
         "| Компания | Отрасль | Конкуренты | Уровень отрасли | Отказ и причина |", "|---|---|---|---|---|"]
    for r in res:
        if "refusal" in r:
            ind = "%s (%s)" % (r["sic_description"], r["sic"]) if r.get("sic") else "—"
            L.append("| %s | %s | — | — | %s |" % (r["ticker"], ind, r["refusal"]["reason"]))
            continue
        pe = "; ".join("%s (%s)" % (p["ticker"], _money(p["revenue"])) + (" [вручную, не проверен]" if p.get("manual_unverified") else "")
                       for p in r["peers"]) or "— (все убраны поправкой)"
        mo = r.get("manual_override")
        lvl = "по первым %d цифрам кода" % r["level"]
        if mo:
            lvl += "; применена ручная поправка оператора: добавлено [%s], убрано [%s]" % (", ".join(mo["add"]), ", ".join(mo["remove"]))
        L.append("| %s | %s (%s) | %s | %s | — |" % (r["ticker"], r["sic_description"], r["sic"], pe, lvl))
    if warnings:
        L += ["", "**Предупреждения:**"] + ["- " + w for w in warnings]
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- запуск

def _tickers(args):
    out = [t.strip().upper() for t in (args.tickers or "").split(",") if t.strip()]
    if args.watchlist:
        with open(args.watchlist, encoding="utf-8") as f:
            out += [r["ticker"].strip().upper() for r in csv.DictReader(f) if (r.get("ticker") or "").strip()]
    seen, res = set(), []
    for t in out:
        if t not in seen:
            seen.add(t)
            res.append(t)
    return res


def _progress(msg):
    print(msg, file=sys.stderr, flush=True)


def main(argv, get=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--tickers", default="")
    ap.add_argument("--watchlist", default="")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--min-revenue", type=float, default=300_000_000)
    ap.add_argument("--sic-map", default="")
    ap.add_argument("--override", default=os.path.join(ROOT, "config", "peers_override.csv"))
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    try:
        _d(a.as_of)
    except ValueError:
        print("as-of должна быть датой YYYY-MM-DD")
        return 2
    tickers = _tickers(a)
    if not tickers or a.n < 1 or a.min_revenue < 0:
        print("не заданы тикеры (--tickers / --watchlist), либо --n < 1, либо --min-revenue < 0")
        return 2
    os.makedirs(a.out_dir, exist_ok=True)
    warnings = []
    if a.sic_map:
        with open(a.sic_map, encoding="utf-8") as f:
            smap = json.load(f)
        if a.min_revenue < smap["min_revenue"]:
            print("--min-revenue (%s) ниже порога готового круга (%s): кандидаты ниже порога круга в нём отсутствуют"
                  % (a.min_revenue, smap["min_revenue"]))
            return 2
        map_src = a.sic_map
        if smap.get("as_of") != a.as_of:
            w = "дата готового круга (%s) не совпадает с --as-of (%s): годы выручки и отсечка 10-Q могут не соответствовать запросу" \
                % (smap.get("as_of") or "не указана", a.as_of)
            warnings.append(w)
            print("ПРЕДУПРЕЖДЕНИЕ: " + w, file=sys.stderr, flush=True)
    else:
        if get is None:
            if not os.environ.get("SEC_USER_AGENT"):
                print("SEC_USER_AGENT не задан: запросы в SEC без настоящего User-Agent не отправляем")
                return 2
            get = ef._get
        try:
            smap = build_sic_map(get, a.as_of, a.min_revenue, set(tickers), _progress)
        except MapError as e:
            print("круг кандидатов не построен: %s" % e)
            return 4
        map_src = os.path.join(a.out_dir, "SIC_MAP_%s.json" % a.as_of)
        with open(map_src, "w", encoding="utf-8") as f:
            json.dump(smap, f, ensure_ascii=False, indent=1)
    override = read_override(a.override)
    res = []
    for t in tickers:
        try:
            r = build_company(t, smap, a.n, override)
        except Exception as e:      # сбой одной компании не останавливает остальные
            r = {"ticker": t, "refusal": {"reason": "внутренняя ошибка: %s" % str(e)[:120]}}
        res.append(r)
    doc = {"as_of": a.as_of, "n": a.n, "min_revenue": smap["min_revenue"], "sic_map": map_src,
           "revenue_years": smap.get("revenue_years"), "warnings": warnings,
           "override_file_present": override is not None, "companies": res}
    with open(os.path.join(a.out_dir, "PEERS_%s.json" % a.as_of), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    with open(os.path.join(a.out_dir, "PEERS_%s.md" % a.as_of), "w", encoding="utf-8") as f:
        f.write(peers_md(a.as_of, res, warnings))
    got = sum(1 for r in res if "refusal" not in r)
    print("компаний со списком: %d из %d" % (got, len(res)))
    return 0 if got else 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
