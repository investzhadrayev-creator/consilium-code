#!/usr/bin/env python3
"""Место в списке (п. 3.7 закона редакции 4): команда поверх valuation_v4.rank_list.

    python3 tools/valuation_rank.py --dir DIR --as-of YYYY-MM-DD [--ticker T]

Вход -- папка с машинными выходами <T>_<дата>_valuation.json. Берётся новейший расчёт каждой компании не позже дня расчёта; расчёты
старше 30 дней в упорядочивание не входят (толкование архитектора к п. 3.7, п. 2.13). Это справка, не совет.
Коды: 0 -- место напечатано (или таблица); 4 -- не посчитано (названная причина); 2 -- ошибка запуска.
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import valuation_v4 as V  # noqa: E402


def records_from_dir(path, as_of):
    best = {}
    for f in sorted(glob.glob(os.path.join(path, "*_valuation.json"))):
        try:
            with open(f, encoding="utf-8") as fh:
                R = json.load(fh)
        except (OSError, ValueError):
            continue
        rec = R.get("rank_record")
        if not isinstance(rec, dict) or not rec.get("ticker") or str(rec.get("calc_date") or "") > as_of:
            continue
        cur = best.get(rec["ticker"])
        if cur is None or rec["calc_date"] > cur["calc_date"]:
            best[rec["ticker"]] = rec
    return [best[t] for t in sorted(best)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", required=True)
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--ticker")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code not in (0, None) else 0
    recs = records_from_dir(a.dir, a.as_of) if os.path.isdir(a.dir) else []
    if not recs:
        print(V.NO_RANK_LINE)
        return 4
    r = V.rank_list(recs, a.as_of)
    if a.ticker:
        t = a.ticker.upper()
        fy = next((x.get("fy_end") for x in recs if x["ticker"] == t), None)
        line = V.place_line(r, t, (fy or "")[:4] or "?")
        print(line)
        return 0 if any(x["ticker"] == t for x in r["ranked"]) else 4
    for x in r["ranked"]:
        print("%d. %s (доходность прибыли %.1f %%, отдача на капитал %.1f %%)" % (x["place"], x["ticker"], x["earn_yield"] * 100, x["k1"] * 100))
    for x in r["excluded"]:
        print("— %s: %s" % (x["ticker"], x["reason"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
