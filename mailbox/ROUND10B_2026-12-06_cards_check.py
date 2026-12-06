#!/usr/bin/env python3
# Пункт 2б ROUND10B: классификация каждой ячейки поля/флага в карточках этажа 1. Только чтение. Запуск: python3 -I mailbox/ROUND10B_2026-12-06_cards_check.py
import csv, collections, sys
CLASS_CODES = {"NOT_APPLICABLE", "OUT_OF_SCOPE_FORM", "NOT_REPORTED", "SHORT_HISTORY"}          # tools/floor1_card.py:68-79
GAP_CODES = {"INSUFFICIENT_HISTORY", "MISSING_INPUT", "STALE_SERIES", "DEBT_TAG_ABSENT", "SPLIT_IN_WINDOW"}  # именованные отказы-пробелы
FLAG_STATES = {"CLEAR", "RAISED"}
CARDS = ["2026-11-14", "2026-11-21", "2026-11-28", "2026-12-05"]
for d in CARDS:
    path = f"Reports/floor1/FLOOR1_{d}.csv"
    allrows = list(csv.DictReader(open(path, encoding="utf-8")))
    rows = [r for r in allrows if r["ticker"] != "_TOTAL"]   # _TOTAL — сводная строка, не тикер
    print(f"(строк _TOTAL исключено: {len(allrows) - len(rows)})")
    hdr = rows[0].keys()
    fields = [k[:-8] for k in hdr if k.endswith("__reason")]
    flags = [k[:-10] for k in hdr if k.endswith("__evidence")]
    cnt = collections.Counter(); other = []
    for r in rows:
        prov = bool(r["prov_accessions"].strip())
        for f in fields:
            v, why = r[f].strip(), r[f + "__reason"].strip()
            if v and not why:
                cnt["число+prov(строка)" if prov else "число БЕЗ prov"] += 1
                if not prov: other.append((r["ticker"], f, "число без prov_accessions строки"))
            elif not v and why:
                code = why.split(":")[0].strip()
                if code in CLASS_CODES: cnt["отказ-класс(CLASS_CODES)"] += 1
                elif code in GAP_CODES: cnt["отказ-пробел(именован)"] += 1
                else: cnt["иное"] += 1; other.append((r["ticker"], f, "причина без известного кода: " + why[:60]))
            else:
                cnt["иное"] += 1; other.append((r["ticker"], f, f"значение={v!r} причина={why[:40]!r}"))
        for f in flags:
            v, ev = r[f].strip(), r[f + "__evidence"].strip()
            if v in FLAG_STATES and ev:
                cnt["флаг CLEAR/RAISED+улика" + ("" if prov else " БЕЗ prov")] += 1
            elif v in CLASS_CODES | {"UNDETERMINED"} and ev:
                code = ev.split(":")[0].strip()
                if v in CLASS_CODES or code in CLASS_CODES: cnt["флаг-отказ-класс"] += 1
                elif code in GAP_CODES: cnt["флаг-отказ-пробел(именован)"] += 1
                else: cnt["иное"] += 1; other.append((r["ticker"], f, f"UNDETERMINED без кода: {ev[:60]}"))
            else:
                cnt["иное"] += 1; other.append((r["ticker"], f, f"флаг={v!r} улика={ev[:40]!r}"))
    total = len(rows) * (len(fields) + len(flags))
    print(f"== {path}: тикеров {len(rows)}, полей {len(fields)}, флагов {len(flags)}, ячеек {total}")
    for k, n in sorted(cnt.items()): print(f"   {k}: {n}")
    print(f"   сумма: {sum(cnt.values())}")
    print(f"   'иное' (+без prov): {len(other)}")
    for o in other: print("     ", *o)
