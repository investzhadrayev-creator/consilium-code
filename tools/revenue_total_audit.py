#!/usr/bin/env python3
"""Аудит (#1575): у кого итоговая выручка квартальных файлов отличается от выбранной прежним правилом.

    python3 tools/revenue_total_audit.py --old-dir Reports/quarterly_long_v2 --old-date 2026-12-30 --as-of 2026-12-30 \
        [--quarters 40] [--offset 0 --limit 50] --out /tmp/audit_0.json

Файлы данных не правит. Для каждого тикера: прежний тег и выручка последнего квартала (из сохранённого файла), новый тег и
выручка (живой пересчёт текущим кодом), число кварталов с revenue_partial среди последних четырёх, число кварталов, где
проверка невозможна (нет валовой прибыли или себестоимости), и есть ли более широкая строка выручки среди тегов таблицы.
"""
import argparse
import glob
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quarterly_facts as Q   # noqa: E402


def last_rev(j):
    for q in reversed(j.get("quarters") or []):
        f = (q.get("fields") or {}).get("revenue") or {}
        if "value" in f:
            return q["period_end"], f["value"], f.get("tag"), f.get("revenue_partial")
    return None, None, None, None


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--old-dir", required=True)
    ap.add_argument("--old-date", required=True)
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--quarters", type=int, default=40)
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--limit", type=int, default=10 ** 6)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    files = sorted(glob.glob(os.path.join(a.old_dir, "*_%s.json" % a.old_date)))
    tickers = [re.match(r"(.+)_\d{4}-\d{2}-\d{2}\.json$", os.path.basename(f)).group(1) for f in files]
    deps = Q._live_deps()
    rows = []
    for t, f in list(zip(tickers, files))[a.offset:a.offset + a.limit]:
        old = json.load(open(f, encoding="utf-8"))
        row = {"ticker": t}
        oe, ov, ot, _ = last_rev(old)
        row["old"] = {"end": oe, "value": ov, "tag": ot}
        try:
            new = Q.build_company(t, a.as_of, a.quarters, deps, compact=True)
        except Exception as e:      # сбой компании -- строка с причиной, не пропуск
            row["error"] = str(e)[:200]
            rows.append(row)
            continue
        if new.get("company_refusal"):
            row["refusal"] = new["company_refusal"]["reason"]
            rows.append(row)
            continue
        ne, nv, nt, _ = last_rev(new)
        row["new"] = {"end": ne, "value": nv, "tag": nt}
        last4 = (new.get("quarters") or [])[-4:]
        row["partial_last4"] = sum(1 for q in last4 if (q["fields"].get("revenue") or {}).get("revenue_partial"))
        row["partial_all"] = sum(1 for q in new["quarters"] if (q["fields"].get("revenue") or {}).get("revenue_partial"))
        row["quarters"] = sum(1 for q in new["quarters"] if q.get("period_end"))
        row["revenue_refusals"] = sum(1 for q in new["quarters"] if q.get("period_end") and "refusal" in q["fields"].get("revenue", {}))
        conf = [c for c in (new.get("tag_conflicts") or []) if c.get("field") == "revenue"]
        row["conflict"] = conf[0] if conf else None
        rows.append(row)
        print(t, json.dumps({k: row.get(k) for k in ("old", "new", "partial_last4")}, ensure_ascii=False), flush=True)
    json.dump(rows, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
