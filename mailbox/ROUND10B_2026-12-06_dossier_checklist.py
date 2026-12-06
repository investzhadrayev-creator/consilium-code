#!/usr/bin/env python3
# Пункт 3 ROUND10B: структурные факты по трём досье для чек-листа DECISION_2026-11-02_DOSSIER_COMPLETENESS §1.1–1.6, §3.
# Только чтение. Запуск: python3 -I mailbox/ROUND10B_2026-12-06_dossier_checklist.py
import re
D = "Reports/dossiers/"
FILES = {"NFLX v2": ("NFLX_2020-02-15_machine_v2.md", "NFLX_2020-02-15_brief_v2.md"),
         "UBER": ("UBER_2026-11-02_machine.md", "UBER_2026-11-02_brief.md"),
         "RDDT": ("RDDT_2026-11-02_machine.md", "RDDT_2026-11-02_brief.md")}
OK_CLASSES = ["SHORT_HISTORY", "NOT_REPORTED", "NOT_APPLICABLE", "OUT_OF_SCOPE_FORM", "NON_GAAP_NOT_CHECKED", "UP_C_ECONOMIC_COUNT_UNTAGGED"]
BAD = ["MISSING_INPUT", "STALE_SERIES", "DEBT_TAG_ABSENT", "DEBT_TAG_INCONSISTENT", "Q4_UNDERIVABLE", "Traceback", "Error"]
for name, (m, b) in FILES.items():
    t = open(D + m, encoding="utf-8").read(); bt = open(D + b, encoding="utf-8").read()
    print("=====", name, m, b)
    print("1.2 разделы:", {s: bool(re.search(r"^## \(%s\)" % s, t, re.M)) for s in "абвгде"})
    sec = lambda a, z: t.split("## (%s)" % a)[1].split("## (%s)" % z)[0] if z else t.split("## (%s)" % a)[1]
    bsec = sec("б", "в")
    rows = [l for l in bsec.splitlines() if re.match(r"^\| (rev_|gm_|om_|nm_|ni_|eps_|fcf_|shares_|net_debt_|rs_|dd_)", l)]
    ref = [l for l in rows if "ОТКАЗ" in l]
    print("1.3 полей в (б):", len(rows), "; отказов:", len(ref))
    for l in ref: print("     ", l.split("|")[1].strip(), "->", re.search(r"ОТКАЗ (\w+)", l).group(1))
    print("1.3 коды ОТКАЗ во всём machine:", sorted(set(re.findall(r"ОТКАЗ (\w+)", t))))
    print("1.3 коды нашей вины в тексте machine:", {k: len(re.findall(k, t)) for k in BAD if k in t})
    print("1.1 (е):", [l.strip() for l in sec("е", None).splitlines() if l.startswith("- Время") or l.startswith("- Хэш")])
    print("1.1 провенанс-колонка в (б): строк без accession/Tiingo:", [l.split("|")[1].strip() for l in rows if "ОТКАЗ" not in l and not re.search(r"\d{10}-\d{2}-\d{6}|Tiingo", l)])
    print("1.4 CASH_DECAY:", re.search(r"\*\*CASH_DECAY\*\*[^\n]*", t).group(0)[:140])
    gs = sec("г", "д")
    print("1.5 (г): EV/S-таблица:", "Таблица 1." in gs, "; путь по капитализации (P/S):", "Таблица 1а" in gs, "; пометка:", "оценка по капитализации, не по стоимости компании" in gs, "; VOO/QQQ:", "VOO" in gs and "QQQ" in gs, "; обратный DCF:", "Обратный DCF" in gs)
    ds = sec("д", "е")
    print("1.6 (д): 'должно быть правдой':", "ДОЛЖНО БЫТЬ ПРАВДОЙ" in t, "; опровергнет:", "Что опровергнет" in ds, "; EV/S-строка:", "EV/S" in ds, "; P/S-строка:", "P/S" in ds)
    print("§3 brief:", [l for l in bt.splitlines() if re.match(r"^\d+ отказов из \d+ полей", l)] or "СТРОКИ «N отказов из M полей» НЕТ")
    print("a) NON_GAAP_NOT_CHECKED в (а):", "NON_GAAP_NOT_CHECKED" in sec("а", "б"))
