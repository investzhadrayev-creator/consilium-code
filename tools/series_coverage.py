#!/usr/bin/env python3
"""Полнота входных рядов по списку: за какие из YEARS_BACK последних ФГ значение есть, за какие нет, и почему (по companyfacts SEC).

    SEC_USER_AGENT="Имя email" python3 tools/series_coverage.py --as-of YYYY-MM-DD [--cache-dir DIR] [--json OUT] [--tickers A,B]
    SEC_USER_AGENT="Имя email" python3 tools/series_coverage.py --as-of YYYY-MM-DD --capex-compare TAG [--cache-dir DIR] [--tickers A,B]

--capex-compare TAG: «было → стало» по входам (только SEC, без цен): для каждой компании входы собираются дважды -- с перечнем
вложений как в коде и с тем же перечнем без TAG -- и сравниваются все входы (кроме отпечатка самой таблицы). Расчёт ответа не делается
(нужны цены); печатается, у кого изменились входы и какие вложения были и стали.

Без цен и без Tiingo: вызывается только valuation_gather.build_inputs с пустым рядом цен. --cache-dir: companyfacts/submissions
кладутся туда и читаются оттуда (повторный запуск не ходит в сеть). Причина пропуска ищется по первоисточнику, не угадывается:
она называется только из того, что нашлось в данных; не нашлось объяснения -- так и пишется.
"""
import argparse
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import valuation_gather as G  # noqa: E402

SERIES = [("revenue", "выручка"), ("net_income", "чистая прибыль"), ("operating_income", "операционная прибыль"),
          ("ocf", "деньги от основной деятельности"), ("capex", "вложения"), ("cost_of_revenue", "себестоимость"),
          ("shares_diluted", "число акций разводнённое"), ("dividends_paid", "дивиденды")]


def load(ticker, cache_dir):
    p = os.path.join(cache_dir, ticker + ".json") if cache_dir else None
    if p and os.path.exists(p):
        d = json.load(open(p))
        return d["facts"], d["subs"]
    micro = os.path.join(ROOT, sorted(x for x in os.listdir(ROOT) if x.startswith("CONSILIUM_REPO_v4_2_"))[-1], "microservice")
    sys.path.insert(0, micro)
    import edgar_facts as ef
    cik = ef._resolve_cik(ticker)
    if not cik:
        return None, None
    facts = ef._companyfacts(cik)
    subs = ef._get("https://data.sec.gov/submissions/CIK%s.json" % cik)
    if p:
        json.dump({"facts": facts, "subs": subs}, open(p, "w"))
    return facts, subs


KEYWORDS = {"revenue": ("Revenue", "Sales"), "net_income": ("NetIncomeLoss", "ProfitLoss"), "operating_income": ("OperatingIncome",),
            "ocf": ("OperatingActivities",), "capex": ("PaymentsToAcquire", "PaymentsForCapital", "CapitalExpenditure"),
            "cost_of_revenue": ("CostOf", "CostsAndExpenses"), "shares_diluted": ("WeightedAverage", "Diluted"),
            "dividends_paid": ("PaymentsOfDividends", "Dividends")}


def outside_table(facts, name, end):
    """Показатели ВНЕ перечня с годовой записью на этот ФГ и похожим названием -- только справка, в расчёт не идут."""
    inside = {t for _, t in G.INPUT_TABLE[name]["tags"]}
    out = []
    for tax, tags in (facts.get("facts") or {}).items():
        for tag, v in tags.items():
            if tag in inside or not any(k in tag for k in KEYWORDS[name]):
                continue
            for unit, rows in (v.get("units") or {}).items():
                if any(r.get("end") == end and r.get("form") == G.ANNUAL_FORM and r.get("start") and
                       G.DURATION_DAYS[0] <= G._days(r["start"], r["end"]) <= G.DURATION_DAYS[1] for r in rows):
                    out.append("%s:%s [%s]" % (tax, tag, unit))
    return out[:6]


def why_missing(facts, name, end, as_of, used_tag):
    """Что в первоисточнике есть за этот ФГ по допустимым показателям входа (любые формы и периоды) -- без домыслов."""
    spec = G.INPUT_TABLE[name]
    found = []
    for tax, tag in spec["tags"]:
        units = G._units(facts, tax, tag)
        for unit, rows in units.items():
            hits = [r for r in rows if r.get("end") == end]
            if not hits:
                continue
            forms = sorted({"%s%s" % (r.get("form"), "" if not r.get("start") else " (период %s дн.)" % G._days(r["start"], r["end"])) for r in hits})
            found.append("%s [%s]: %s" % (tag, unit, ", ".join(forms)))
    if not found:
        alt = outside_table(facts, name, end)
        return "по допустимым показателям за этот ФГ в данных SEC записей нет совсем" + (
            "; вне перечня есть похожие показатели (справка, в расчёт не берутся): " + ", ".join(alt) if alt else "; похожих показателей вне перечня с годовой записью тоже нет")
    return "записи есть, но не прошли отбор (годовой 10-K, период 350–380 дн., единица %s): %s" % (spec["unit"], "; ".join(found))


def analyse(ticker, facts, subs, as_of):
    I = G.build_inputs(ticker, as_of, facts, subs, {}, "NASDAQ")
    out = {"ticker": ticker, "ends": I["ends"], "has_data": I["has_data"], "series": {}, "gaps": []}
    if not I["has_data"]:
        forms = sorted({f for f in ((subs or {}).get("filings", {}).get("recent", {}).get("form") or []) if f.startswith(("10-K", "20-F", "40-F"))})
        out["note"] = "годовых 10-K с выручкой/прибылью в данных нет; формы годовых отчётов в списке SEC: %s" % (", ".join(forms) or "нет")
        return out
    for name, _ in SERIES:
        ser = I["series"][name]
        have = [not G.is_ref(x) for x in ser]
        out["series"][name] = {"have": have, "tags": sorted({x["tag"] for x in ser if not G.is_ref(x)})}
        first = next((i for i, h in enumerate(have) if h), None)
        last = max((i for i, h in enumerate(have) if h), default=None)
        for i, h in enumerate(have):
            if h:
                continue
            inside = first is not None and last is not None and first < i < last
            recent3 = i < 3
            if inside or recent3:
                e = I["ends"][i]
                out["gaps"].append({"series": name, "idx": i, "end": e, "kind": "дыра внутри ряда" if inside else "нет одного из трёх последних лет",
                                    "why": why_missing(facts, name, e, as_of, None) if e else "годового отчёта за этот год нет"})
    return out


def capex_compare(facts, subs, ticker, as_of, tag):
    """-> (изменились ли входы, ряд вложений было, ряд вложений стало). «Было» -- перечень без tag; перечень восстанавливается всегда."""
    spec = G.INPUT_TABLE["capex"]
    full = list(spec["tags"])
    after = G.build_inputs(ticker, as_of, facts, subs, {}, "NASDAQ")
    spec["tags"] = [t for t in full if t[1] != tag]
    try:
        before = G.build_inputs(ticker, as_of, facts, subs, {}, "NASDAQ")
    finally:
        spec["tags"] = full
    strip = lambda I: json.dumps({k: v for k, v in I.items() if k != "table"}, sort_keys=True, ensure_ascii=False, default=str)  # noqa: E731
    show = lambda I: [(x.get("tag"), x.get("value")) if not G.is_ref(x) else "отказ" for x in I["series"].get("capex", [])]  # noqa: E731
    return strip(before) != strip(after), show(before), show(after)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--cache-dir")
    ap.add_argument("--json")
    ap.add_argument("--tickers")
    ap.add_argument("--capex-compare", metavar="TAG", help="сравнить входы с перечнем вложений без TAG и с ним (только SEC)")
    ap.add_argument("--watchlist", default=os.path.join(ROOT, "config", "watchlist.csv"))
    a = ap.parse_args(argv)
    if a.cache_dir:
        os.makedirs(a.cache_dir, exist_ok=True)
    tickers = a.tickers.split(",") if a.tickers else [r["ticker"] for r in csv.DictReader(open(a.watchlist))]
    res = []
    for t in tickers:
        facts, subs = load(t, a.cache_dir)
        if not facts:
            res.append({"ticker": t, "has_data": False, "series": {}, "gaps": [], "note": "companyfacts SEC не получены"})
            continue
        if a.capex_compare:
            res.append({"ticker": t, "cmp": capex_compare(facts, subs, t, a.as_of, a.capex_compare)})
            continue
        res.append(analyse(t, facts, subs, a.as_of))
    if a.capex_compare:
        for r in res:
            if "cmp" not in r:
                print("%s: нет данных SEC (%s)" % (r["ticker"], r.get("note")))
                continue
            changed, before, after = r["cmp"]
            print("%s: %s" % (r["ticker"], "ИЗМЕНИЛОСЬ: вложения было %s -> стало %s" % (before, after) if changed else "входы побайтно те же"))
        print("\nизменились входы у: %s" % (", ".join(r["ticker"] for r in res if "cmp" in r and r["cmp"][0]) or "никого"))
        return 0
    if a.json:
        json.dump(res, open(a.json, "w"), ensure_ascii=False, indent=1, sort_keys=True)
    print("| тикер | " + " | ".join(n for _, n in SERIES) + " |")
    print("|" + "---|" * (len(SERIES) + 1))
    for r in res:
        if not r["has_data"]:
            print("| %s | нет 10-K: %s |" % (r["ticker"], r.get("note", "")) + " |" * (len(SERIES) - 1))
            continue
        cells = []
        for name, _ in SERIES:
            have = r["series"][name]["have"]
            cells.append("".join("●" if h else "○" for h in have))
        print("| %s | %s |" % (r["ticker"], " | ".join(cells)))
    print("\n(● есть, ○ нет; слева направо: T, T−1 … T−5; T — последний ФГ в данных)")
    for r in res:
        for g in r["gaps"]:
            print("- %s · %s · ФГ %s (%s): %s" % (r["ticker"], g["series"], g["end"], g["kind"], g["why"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
