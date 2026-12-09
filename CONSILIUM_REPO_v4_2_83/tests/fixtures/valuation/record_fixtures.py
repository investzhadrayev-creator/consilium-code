#!/usr/bin/env python3
"""Запись снимков входов расчёта оценки редакции 4: tests/fixtures/valuation/<T>_<YYYYMMDD>_{sec,px}.json (задача #676, часть 3).

Скрипт лежит рядом с тем, что им записано. Снимки читает tests/test_valuation_snapshots.py: tools/valuation.compute по снимку
должен дать ответ и ключевые числа, записанные в тесте.

Запись (ходит ТОЛЬКО в SEC; нужен env SEC_USER_AGENT; в Tiingo не ходит -- общий часовой лимит нужен для выпуска отчётов):
    python3 tests/fixtures/valuation/record_fixtures.py UBER NVDA ORCL IONQ --as-of 2026-12-08 \\
        --price UBER=63.86 NVDA=130.87 ORCL=94.80 IONQ=31.21 --price-date 2026-12-07 --px-dir DIR [--out-dir DIR]
  _sec.json: {"cik", "as_of", "facts": companyfacts, урезанный до показателей перечня tools/valuation_gather (таблица, Деньги, Долг,
              Liabilities) и до годовых 10-K; "subs": sic и список документов (форма, дата подачи, номер, отчётная дата)}
  _px.json:  {"exch", "rows": {дата: [закрытие, splitFactor]}, "source": ...}. Цена дня расчёта -- ФИКСИРОВАННОЕ число из живого
              прогона (--price, --price-date). Сплиты и цены концов финансовых лет -- из ранее записанного файла цен
              (--px-dir/<T>_px.json: записан с Tiingo 06.12.2026 в #563), урезанного до строк сплитов и недели перед каждым концом года.
  Запись отказывается, если build_inputs на урезанных данных даёт иной вход расчёта, чем на полных. Существующие файлы не перезаписываются.

Проверка (офлайн, без env):
    python3 tests/fixtures/valuation/record_fixtures.py --check [--dir DIR]
  для каждого комплекта: строки цен читаются как [закрытие, splitFactor]; в фактах только показатели перечня; вход расчёта собирается.
  Код возврата 0 -- все комплекты прошли; 1 -- есть непрошедшие (названы); 2 -- ошибка запуска.
"""
import argparse
import copy
import datetime as dt
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))     # корень рабочего дерева кода
ROOT = os.path.dirname(REPO)                                       # корень репозитория (tools/ лежит здесь)
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.dont_write_bytecode = True

import valuation_gather as G    # noqa: E402

PX_WEEK = 7


def listed_tags():
    """Показатели us-gaap, названные в перечне tools/valuation_gather (таблица входов, Деньги, Долг, все обязательства)."""
    out = {t for spec in G.INPUT_TABLE.values() for _, t in spec["tags"]}
    groups = [G.CASH_TOTAL_TAGS, *G.CASH_PARTS.values(), G.DEBT_LT_TOTAL, G.DEBT_LT_NONCURRENT, G.DEBT_CURRENT_ALL,
              G.DEBT_CURRENT_LT_PART, G.DEBT_SHORT_EXTRA, G.DEBT_ALL_COMBINED, [("us-gaap", "Liabilities")]]
    for g in groups:
        out |= {t for _, t in g}
    return out


def trim_facts(facts):
    keep = listed_tags()
    out = {"cik": facts.get("cik"), "entityName": facts.get("entityName"), "facts": {"us-gaap": {}}}
    for tag, v in (facts.get("facts", {}).get("us-gaap", {}) or {}).items():
        if tag not in keep:
            continue
        units = {}
        for u, rows in v.get("units", {}).items():
            r = [x for x in rows if x.get("form") == G.ANNUAL_FORM]
            if r:
                units[u] = r
        if units:
            out["facts"]["us-gaap"][tag] = {"units": units}
    return out


def trim_subs(subs):
    r = (subs.get("filings") or {}).get("recent") or {}
    keys = ("form", "filingDate", "accessionNumber", "reportDate")
    idx = [i for i, f in enumerate(r.get("form") or []) if f in ("10-K", "10-K/A", "10-Q", "10-Q/A")]
    return {"sic": subs.get("sic"), "sicDescription": subs.get("sicDescription"),
            "filings": {"recent": {k: [(r.get(k) or [])[i] for i in idx] for k in keys}}}


def trim_rows(rows, ends):
    """Строки сплитов и неделя перед каждым концом финансового года (для истории «цена / прибыль»)."""
    keep = {}
    for d, v in rows.items():
        if v[1] != 1.0:
            keep[d] = v
            continue
        for e in ends:
            if e and 0 <= (dt.date.fromisoformat(e) - dt.date.fromisoformat(d)).days <= PX_WEEK:
                keep[d] = v
    return keep


def full_input(ticker, as_of, facts, subs, rows, exch):
    return json.dumps(G.build_inputs(ticker, as_of, facts, subs, rows, exch, law={"file": "x", "sha256": None}),
                      sort_keys=True, ensure_ascii=False, default=str)


def px_rows(px, last_price, last_date):
    return {d: tuple(v) for d, v in px["rows"].items() if d < last_date} | {last_date: (last_price, 1.0)}


def record(ticker, as_of, price, price_date, px_dir, out_dir):
    sys.path.insert(0, os.path.join(REPO, "microservice"))
    import edgar_facts as ef
    paths = [os.path.join(out_dir, "%s_%s_%s.json" % (ticker, as_of.replace("-", ""), k)) for k in ("sec", "px")]
    if any(os.path.exists(p) for p in paths):
        print("%s: файлы уже есть, не перезаписываются" % ticker, file=sys.stderr)
        return 1
    cik = ef._resolve_cik(ticker)
    facts, subs = ef._companyfacts(cik), ef._get("https://data.sec.gov/submissions/CIK%s.json" % cik)
    with open(os.path.join(px_dir, "%s_px.json" % ticker), encoding="utf-8") as fh:
        old = json.load(fh)
    full_rows = px_rows(old, price, price_date)
    ends = G.year_ends(facts, as_of)[0]
    t_facts, t_subs = trim_facts(facts), trim_subs(subs)
    t_rows = trim_rows(full_rows, ends) | {price_date: (price, 1.0)}
    if full_input(ticker, as_of, facts, subs, full_rows, old["exch"]) != full_input(ticker, as_of, t_facts, t_subs, t_rows, old["exch"]):
        print("%s: вход расчёта на урезанных данных не совпал с полным: запись отменена" % ticker, file=sys.stderr)
        return 1
    os.makedirs(out_dir, exist_ok=True)
    sec = {"cik": cik, "as_of": as_of, "facts": t_facts, "subs": t_subs}
    px = {"exch": old["exch"], "rows": {d: list(v) for d, v in sorted(t_rows.items())},
          "source": "Tiingo: сплиты и цены концов лет -- файл записи 06.12.2026 (#563); цена дня расчёта %s = %s -- число живого прогона 08.12.2026 "
                    "(#670), нового обращения к Tiingo нет" % (price_date, price),
          "price_source": {"provider": "Tiingo", "kind": "цена закрытия", "date": price_date, "value": price,
                           "origin": "Tiingo, цена закрытия %s.%s.%s; значение из живого прогона, комментарий к #670" % (price_date[8:], price_date[5:7], price_date[:4])}}
    for p, d in zip(paths, (sec, px)):
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    print("%s: записано %s" % (ticker, ", ".join(os.path.basename(p) for p in paths)))
    return 0


def load_set(prefix):
    with open(prefix + "_sec.json", encoding="utf-8") as fh:
        sec = json.load(fh)
    with open(prefix + "_px.json", encoding="utf-8") as fh:
        px = json.load(fh)
    return sec, px


def check(dirpath):
    bad, n = [], 0
    for sec_path in sorted(glob.glob(os.path.join(dirpath, "*_sec.json"))):
        prefix = sec_path[:-len("_sec.json")]
        name = os.path.basename(prefix)
        n += 1
        try:
            sec, px = load_set(prefix)
        except (OSError, ValueError) as e:
            bad.append("%s: не читается (%s)" % (name, e))
            continue
        extra = sorted(set(sec["facts"]["facts"]["us-gaap"]) - listed_tags())
        if extra:
            bad.append("%s: в фактах показатели вне перечня: %s" % (name, ", ".join(extra)))
        if not all(isinstance(v, list) and len(v) == 2 and all(isinstance(x, (int, float)) for x in v) for v in px["rows"].values()):
            bad.append("%s: строка цен не в виде [закрытие, splitFactor]" % name)
            continue
        ps = px.get("price_source")
        if not isinstance(ps, dict) or ps.get("provider") != "Tiingo" or ps.get("value") != (px["rows"].get(ps.get("date")) or [None])[0]:
            bad.append("%s: нет поля источника цены (price_source) или оно не совпадает со строкой цен" % name)
            continue
        rows = {d: (v[0], v[1]) for d, v in px["rows"].items()}
        I = G.build_inputs(name.split("_")[0], sec["as_of"], sec["facts"], sec["subs"], rows, px["exch"])
        if not I.get("has_data"):
            bad.append("%s: вход расчёта не собрался (нет годов)" % name)
    for b in bad:
        print("НЕ ПРОШЁЛ: " + b)
    print("комплектов: %d, не прошли: %d" % (n, len(bad)))
    return 2 if n == 0 else (1 if bad else 0)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("tickers", nargs="*")
    ap.add_argument("--as-of")
    ap.add_argument("--price", nargs="*", default=[], help="ТИКЕР=число: фиксированная цена из живого прогона")
    ap.add_argument("--price-date")
    ap.add_argument("--px-dir")
    ap.add_argument("--out-dir", default=HERE)
    ap.add_argument("--dir", default=HERE)
    ap.add_argument("--check", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code not in (0, None) else 0
    if a.check:
        return check(a.dir)
    prices = dict(p.split("=", 1) for p in a.price)
    if not a.tickers or not a.as_of or not a.price_date or not a.px_dir or any(t not in prices for t in a.tickers):
        print("ОТКАЗ: нужны тикеры, --as-of, --price ТИКЕР=число для каждого, --price-date и --px-dir", file=sys.stderr)
        return 2
    if not (os.environ.get("SEC_USER_AGENT") or "").strip():
        print("ОТКАЗ: нужен env SEC_USER_AGENT", file=sys.stderr)
        return 2
    rc = 0
    for t in a.tickers:
        rc = max(rc, record(t.upper(), a.as_of, float(prices[t]), a.price_date, a.px_dir, a.out_dir))
    return rc


if __name__ == "__main__":
    sys.exit(main())
