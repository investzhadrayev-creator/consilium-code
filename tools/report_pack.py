#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Таблицы для глубокого отчёта по одной компании из данных, которые уже лежат в хранилище (issue #1401).

    python3 tools/report_pack.py --ticker META --as-of 2026-12-28 --price META=729.11@2026-12-28 --price GOOGL=282.49@2026-12-18 ...
        --price-source "текст" [--peers A,B,C --peers-source "текст"] [--oneoff файл.json] [--out-dir Reports/pack]
        [--quarterly-dir Reports/quarterly_long_v2] [--quarterly-dir-v1 Reports/quarterly_long]
        [--prices-dir Reports/prices_long] [--peers-dir Reports/peers] [--override config/peers_override.csv]

Сети нет, ключей нет. Читает только файлы хранилища; пишет <T>_<as-of>_pack.json и .md.

Инвариант проекта -- Missing != zero != default. Любое неизвестное число -- ячейка {"refusal": причина}; сумма 4 кварталов
при одном отказе или пропущенном квартале -- отказ; у каждого числа в JSON -- accession исходных ячеек. Цена на дату отчёта --
только из --price: цены нет -- отказ с именем компании, последняя цена из файла не подставляется. Никаких выводов и оценок.

Что здесь НЕ написано второй раз (берётся из tools/core2_cards.py и tools/peers_auto.py): чтение ячеек (val / why / accns),
разбор долга (debt_reading), метрики конкурентов (metrics), список конкурентов (peer_lists), файл поправок (read_override).

Коды выхода: 0 -- пакет записан (отказы в ячейках -- нормальный исход); 2 -- вход неверен, ничего не записано.
"""
import argparse
import csv
import datetime
import glob
import json
import math
import os
import re
import statistics
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import core2_cards as C      # noqa: E402
import peers_auto as PA      # noqa: E402

DATE_RE = C.DATE_RE
ACCN_RE = re.compile(r"\b\d{10}-\d{2}-\d{6}\b")
FILE_RE = re.compile(r"^(?P<t>.+?)_(?P<d>\d{4}-\d{2}-\d{2})(?:_r(?P<r>\d+))?\.json$")
PEERS_RE = re.compile(r"^PEERS_(?P<d>\d{4}-\d{2}-\d{2})(?:_v(?P<v>\d+))?\.json$")

QGAP_MIN, QGAP_MAX = 70, 110        # дней между концами соседних кварталов (13 недель = 91; 52/53-недельные годы -- 84..98)
PRICE_STALE_DAYS = 5                # цена старше даты отчёта больше чем на столько календарных дней -- флаг в строке компании
PE_DIFF_FLAG = 0.02                 # два способа «цена ÷ прибыль» расходятся больше чем на 2 % -- флаг
STALE_MAX_DAYS = 170                # самые свежие известные 4 квартала не старше стольких дней до даты цены
FY_SHOWN = 6                        # полных финансовых лет в таблице 1
YEARS_BACK = 5
TOOL = "tools/report_pack.py"
FORMULA_ROIC = "операционная прибыль за 4 квартала × (1 − налог) ÷ (собственный капитал + долг), деньги не вычитаются"
FORMULA_ROIC_PRE = "операционная прибыль за 4 квартала ÷ (собственный капитал + долг), деньги не вычитаются"
FORMULA_MARGIN_EX = "(операционная прибыль за 4 квартала − разовые суммы до налога из --oneoff) ÷ выручка за 4 квартала; хотя бы один из 4 кварталов вне covered_quarters — отказ"
NO_ONEOFF_TEXT = "разовые суммы не вычтены"
FORMULA_MULT_HIST = ("(цена закрытия на дату × число разводнённых акций в базе сплита этой даты) ÷ чистая прибыль за 4 квартала, "
                     "известных на эту дату (first_filed не позже даты цены)")


class InputError(Exception):
    """Вход неверен: ничего не записываем, код выхода 2."""


# ---------------------------------------------------------------------------------------------- ячейки
def ok(value, accns=None, **kw):
    d = {"value": value, "accns": sorted(set(accns or []))}
    d.update(kw)
    return d


def no(reason, **kw):
    d = {"refusal": reason}
    d.update(kw)
    return d


def is_ok(c):
    return isinstance(c, dict) and "refusal" not in c and "value" in c


def loss(reason, **kw):
    return no("убыток: " + reason, loss=True, **kw)


def pd(s):
    return datetime.date.fromisoformat(s)


# ---------------------------------------------------------------------------------------------- квартальные файлы
def _candidates(qdir, ticker, as_of):
    best, newer = None, 0
    for p in glob.glob(os.path.join(qdir, "*.json")):
        m = FILE_RE.match(os.path.basename(p))
        if not m or m.group("t") != ticker:
            continue
        if m.group("d") > as_of:
            newer += 1
            continue
        key = (m.group("d"), int(m.group("r") or 0))     # при одинаковой дате старшая редакция: _r3 > _r2 > без суффикса
        if best is None or key > best[0]:
            best = (key, p)
    return (best[1] if best else None), newer


def pick_quarterly(ticker, as_of, v2_dir, v1_dir):
    """-> (json | None, откуда: str | None, причина | None). Нет файла в v2 -- берём v1 с пометкой, откуда взято."""
    notes = []
    for qdir, label in ((v2_dir, "quarterly_long_v2"), (v1_dir, "quarterly_long")):
        path, newer = _candidates(qdir, ticker, as_of)
        if path is None:
            notes.append("в %s нет файла не позже %s%s" % (label, as_of, " (есть только более поздние: %d)" % newer if newer else ""))
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                j = json.load(fh)
        except (OSError, ValueError) as e:
            return None, None, "файл %s не читается: %s" % (os.path.basename(path), str(e)[:80])
        if not isinstance(j, dict) or j.get("ticker") != ticker:
            return None, None, "в файле %s другой тикер: %s" % (os.path.basename(path), j.get("ticker") if isinstance(j, dict) else "?")
        j["_file"] = os.path.basename(path)
        src = "%s/%s" % (label, os.path.basename(path))
        if label == "quarterly_long":
            src += " (взято из quarterly_long: %s)" % "; ".join(notes)
        return j, src, None
    return None, None, "; ".join(notes)


INV_PARTS = ("short_term_debt_securities", "short_term_equity_securities")
INV_FLAG = "вложения сложены из двух строк"


def _usd_part(q, f):
    """-> (значение | None, причина | None). Строки бумаг нет в core2_cards.MONEY, поэтому валюту проверяем здесь сами: не USD -- не число."""
    v = C.val(q, f)
    c = (q.get("fields") or {}).get(f)
    if v is not None and isinstance(c, dict) and c.get("unit") != "USD":
        return None, "единица %s, не USD" % c.get("unit")
    return v, (None if v is not None else C.why(q, f))


def fold_investments(q):
    """short_term_investments в отказе, но есть строки долговых и (или) акционерных бумаг того же квартала (NVDA). Обе строки есть -- ячейка
    вложений = их сумма с пометкой combined_from (accession обеих строк). Есть одна -- отказ с причиной, какой строки нет. Нет ни одной --
    ячейка остаётся как в файле. Исходный квартал не меняется: возвращается копия."""
    if C.val(q, "short_term_investments") is not None:
        return q
    (a, wa), (b, wb) = (_usd_part(q, f) for f in INV_PARTS)
    if a is None and b is None:
        return q
    pe = q["period_end"]
    if a is not None and b is not None:
        cell = {"value": a + b, "unit": "USD", "combined_from": list(INV_PARTS), "period_end": pe,
                "accns": sorted(set(C.accns(q, INV_PARTS[0]) + C.accns(q, INV_PARTS[1])))}
    else:
        have, lack = (INV_PARTS[0], INV_PARTS[1]) if a is not None else (INV_PARTS[1], INV_PARTS[0])
        lack_why = wb if a is not None else wa
        cell = {"refusal": {"field": "short_term_investments", "quarter": pe,
                            "reason": "краткосрочные вложения за %s: %s; есть только строка %s, строки %s нет (%s): вложения не сложены, одна строка вместо суммы не берётся"
                                      % (pe, C.why(q, "short_term_investments"), have, lack, lack_why)}}
    out = dict(q)
    out["fields"] = dict(q.get("fields") or {})
    out["fields"]["short_term_investments"] = cell
    return out


def investments_combined(q):
    c = (q.get("fields") or {}).get("short_term_investments")
    return isinstance(c, dict) and bool(c.get("combined_from"))


def quarters_of(j, as_of):
    by = {}
    for q in j.get("quarters") or []:
        pe = q.get("period_end") if isinstance(q, dict) else None
        if isinstance(pe, str) and DATE_RE.match(pe) and pe <= as_of:
            by[pe] = fold_investments(q)
    return [by[k] for k in sorted(by)]


def chain_gap(qs):
    """None -- кварталы идут подряд; иначе причина с датами. Пропущенный квартал -- разрыв около 180 дней."""
    for a, b in zip(qs, qs[1:]):
        d = (pd(b["period_end"]) - pd(a["period_end"])).days
        if not QGAP_MIN <= d <= QGAP_MAX:
            return "кварталы идут не подряд: между %s и %s разрыв %d дн. (строки квартала в файле нет)" % (a["period_end"], b["period_end"], d)
    return None


def money_unit(q, f):
    c = (q.get("fields") or {}).get(f)
    return c.get("unit") if isinstance(c, dict) and C.num(c.get("value")) else None


def qread(q, f):
    """-> (значение | None, причина | None). Деньги только в USD: другая валюта -- отказ с её названием."""
    v = C.val(q, f)
    if v is not None:
        return v, None
    u = money_unit(q, f)
    if f in C.MONEY and u not in (None, "USD"):
        return None, "%s за %s: валюта отчётности %s, не USD" % (f, q["period_end"], u)
    return None, "%s за %s: %s" % (f, q["period_end"], C.why(q, f) or "причина не записана")


def sum_cells(qs, f):
    """Сумма поля за подряд идущие кварталы. Разрыв или отказ в любом квартале -- отказ всей суммы."""
    gap = chain_gap(qs)
    if gap:
        return no(gap)
    vals, bad = [], []
    for q in qs:
        v, why = qread(q, f)
        (bad if v is None else vals).append(why if v is None else v)
    if bad:
        return no("; ".join(bad))
    extra = window_marks(qs, (f,))       # (#1524, #1558) обе пометки окна
    return ok(sum(vals), [a for q in qs for a in C.accns(q, f)], quarters=[q["period_end"] for q in qs], **extra)


# (#1558, #1577) Виды пометок числа, текст берётся из core2_cards (своего не заводим): ключ ячейки -> текст.
MARK_KINDS = (("mixed", C.MIXED_COMPOSITION), ("unverified", C.UNVERIFIED_BASIS), ("partial", C.PARTIAL_REVENUE))


def window_marks(qs, fields):
    """Пометки суммы кварталов qs по полям fields: {ключ: текст} для тех видов, что есть у хотя бы одной ячейки окна."""
    hit = {"mixed": C.mixed_composition(qs, fields), "unverified": C.unverified_composition(qs, fields), "partial": C.partial_revenue(qs, fields)}
    return {k: t for k, t in MARK_KINDS if hit[k]}


def mixed_note(*cells):
    """(#1524, #1558) Пометки, которые несёт любая из ячеек-слагаемых: {ключ: текст}. Единственное место переноса пометок от слагаемых к результату."""
    return {k: t for k, t in MARK_KINDS if any(isinstance(c, dict) and c.get(k) for c in cells)}


def with_mixed(cell, *srcs):
    n = mixed_note(*srcs)
    if n and is_ok(cell):
        cell = dict(cell, **n)
    return cell


def qcell(q, f, cell):
    """(#1558, #1564) Ячейка одного квартала: если состав периодов не проверен (unverified) либо квартал взят на первой базе
    (basis_mismatch -> mixed, как в карточке core2_cards.quarter_rows), число выходит с пометкой."""
    return with_mixed(cell, {"unverified": C.unverified_composition([q], (f,)), "mixed": C.mixed_composition([q], (f,)),
                             "partial": C.partial_revenue([q], (f,))})


def refuse_from(*cells):
    return "; ".join(c["refusal"] for c in cells if not is_ok(c))


def acc_of(*cells):
    return [a for c in cells if is_ok(c) for a in c.get("accns", [])]


def ratio(a, b, num_name, den_name, revenue_den=False):
    """a / b; отказ любой части -- отказ. Знаменатель не положителен: прибыль -- «убыток»; выручка (revenue_den) -- обычный отказ,
    потому что убытком называется отрицательная ПРИБЫЛЬ, а не выручка. Правило одно для последних и предыдущих 4 кварталов."""
    if not (is_ok(a) and is_ok(b)):
        return no(refuse_from(a, b))
    if b["value"] <= 0:
        if revenue_den:
            return no("%s за 4 квартала не положительна: отношение не считается" % den_name, accns=acc_of(a, b))
        return loss("%s за 4 квартала не положительна: отношение не считается" % den_name, accns=acc_of(a, b))
    return with_mixed(ok(a["value"] / b["value"], acc_of(a, b)), a, b)       # (#1537) пометка состава переносится из слагаемых


def year_ago(by_end, pe):
    d = pd(pe)
    for k, q in by_end.items():
        if 350 <= (d - pd(k)).days <= 380:
            return q
    return None


def fcf_cell(ocf, capex):
    if not (is_ok(ocf) and is_ok(capex)):
        return no(refuse_from(ocf, capex))
    return with_mixed(ok(ocf["value"] - abs(capex["value"]), acc_of(ocf, capex)), ocf, capex)


# ---------------------------------------------------------------------------------------------- таблица 1
def fy_groups(qs):
    """Кварталы -> финансовые годы по ЦЕПОЧКЕ Q1→Q2→Q3→Q4 (соседние по дате, fp идёт на единицу вверх), а не по метке fy:
    в хранилище у части 10-Q метка fy сдвинута (NVDA: квартал на 2020-04-26 помечен ФГ2020 Q1, хотя он ФГ2021). Метка года -- у Q4
    (она из 10-K), а у незаконченного года -- наибольшая метка среди его кварталов. -> {fy: [кварталы]}, {fy: [причина]} при конфликте."""
    chains = []
    for q in qs:
        fp = q.get("fp")
        if fp not in ("Q1", "Q2", "Q3", "Q4"):
            continue
        n = int(fp[1])
        prev = chains[-1][-1] if chains else None
        if prev is not None and int(prev["fp"][1]) + 1 == n and QGAP_MIN <= (pd(q["period_end"]) - pd(prev["period_end"])).days <= QGAP_MAX:
            chains[-1].append(q)
        else:
            chains.append([q])
    groups, conflicts = {}, {}
    for g in chains:
        q4 = [q for q in g if q["fp"] == "Q4"]
        labels = [q["fy"] for q in g if isinstance(q.get("fy"), int)]
        if not labels:
            continue
        fy = q4[0]["fy"] if q4 and isinstance(q4[0].get("fy"), int) else max(labels)
        if fy in groups:
            conflicts.setdefault(fy, []).append("две цепочки кварталов получили метку ФГ %d (%s и %s)" % (fy, groups[fy][0]["period_end"], g[0]["period_end"]))
            continue
        groups[fy] = g
    return groups, conflicts


def table_fy(qs):
    groups, conflicts = fy_groups(qs)
    if not qs or not groups or qs[-1]["period_end"] != max(g[-1]["period_end"] for g in groups.values()):
        return {"rows": [], "refusal": "нет кварталов с финансовым годом (fy/fp)"}
    cur = max(groups)
    cur_complete = [q["fp"] for q in groups[cur]] == ["Q1", "Q2", "Q3", "Q4"]
    last_full = cur if cur_complete else cur - 1
    years = list(range(last_full - FY_SHOWN + 1, last_full + 1)) + ([] if cur_complete else [cur])
    rows = []
    for fy in years:
        g = groups.get(fy)
        row = {"fy": fy}
        if not g or fy in conflicts:
            row.update(label="ФГ %d" % fy, complete=True, quarters=len(g or []),
                       cells=no("; ".join(conflicts[fy]) if fy in conflicts else "в файле нет кварталов ФГ %d" % fy))
            rows.append(row)
            continue
        full = fy != cur or cur_complete
        fps = [q["fp"] for q in g]
        row.update(label="ФГ %d" % fy if full else "ФГ %d (%d %s)" % (fy, len(g), "квартал" if len(g) == 1 else ("квартала" if len(g) < 5 else "кварталов")),
                   complete=full, quarters=len(g), last_quarter_end=g[-1]["period_end"], first_quarter_end=g[0]["period_end"])
        labels = sorted({q["fy"] for q in g if isinstance(q.get("fy"), int)})
        if labels != [fy]:
            row["fy_label_note"] = "метки fy у кварталов в файле расходятся (%s); год определён по цепочке Q1→Q4, метка взята у Q4" % ", ".join(str(x) for x in labels)
        miss = None
        if full and fps != ["Q1", "Q2", "Q3", "Q4"]:
            miss = "в ФГ %d нет квартала %s (в файле строки нет)" % (fy, ", ".join(x for x in ("Q1", "Q2", "Q3", "Q4") if x not in fps))
        elif not full and fps != ["Q%d" % (i + 1) for i in range(len(g))]:
            miss = "в неполном ФГ %d кварталы не с Q1 подряд: %s" % (fy, ", ".join(fps))
        cells = {}
        for key, f in (("revenue", "revenue"), ("operating_income", "operating_income"), ("net_income", "net_income"),
                       ("ocf", "ocf"), ("capex", "capex")):
            cells[key] = no(miss) if miss else sum_cells(g, f)
        cells["fcf"] = fcf_cell(cells["ocf"], cells["capex"])
        row["cells"] = cells
        rows.append(row)
    return {"rows": rows, "formula": "сумма кварталов ФГ; свободные деньги = деньги от работы − |траты на стройку и оборудование|",
            "fiscal_year_note": "финансовые годы компаний не выравниваются; дата последнего квартала указана в каждой строке; ФГ собран по цепочке кварталов Q1→Q4"}


# ---------------------------------------------------------------------------------------------- таблица 2
def table_q8(qs, oneoff, covered=None):
    by_end = {q["period_end"]: q for q in qs}
    rows = []
    adj = {}
    for it in (oneoff or []):
        if it["field"] == "operating_income":
            adj.setdefault(it["quarter"], []).append(it)
    for q in qs[-8:]:
        pe = q["period_end"]
        rev, why_r = qread(q, "revenue")
        oi, why_o = qread(q, "operating_income")
        revc = qcell(q, "revenue", ok(rev, C.accns(q, "revenue"))) if rev is not None else no(why_r)
        oic = qcell(q, "operating_income", ok(oi, C.accns(q, "operating_income"))) if oi is not None else no(why_o)
        prev = year_ago(by_end, pe)
        if prev is None:
            yoy = no("нет квартала годом раньше (строки за ~%s в файле нет)" % (pd(pe) - datetime.timedelta(days=365)).isoformat())
        else:
            pr, why_p = qread(prev, "revenue")
            if pr is None:
                yoy = no("выручка годом раньше: " + why_p)
            elif rev is None:
                yoy = no(why_r)
            elif pr <= 0:
                yoy = no("выручка годом раньше (%s) не положительна: рост не определён" % prev["period_end"])
            else:
                yoy = with_mixed(ok(rev / pr - 1, C.accns(q, "revenue") + C.accns(prev, "revenue"), compared_with=prev["period_end"],
                                    **({"mixed": C.MIXED_COMPOSITION} if C.pair_mixed(q, prev, "revenue") else {})),
                                 revc, qcell(prev, "revenue", ok(pr)))
        margin = ratio(oic, revc, "операционная прибыль", "выручка") if is_ok(oic) and is_ok(revc) and revc["value"] > 0 else \
            no(refuse_from(oic, revc) if not (is_ok(oic) and is_ok(revc)) else "выручка не положительна: маржа не определена")
        row = {"period_end": pe, "label": "%s (ФГ%s %s)" % (pe, q.get("fy"), q.get("fp")), "revenue": revc, "yoy": yoy,
               "operating_income": oic, "margin": margin}
        if oneoff is not None:
            items = adj.get(pe, [])
            if pe not in (covered or []):
                row["oi_ex_oneoff"] = no("разовые суммы за квартал не проверены")
                row["margin_ex_oneoff"] = no("разовые суммы за квартал не проверены")
            elif not is_ok(oic):
                row["oi_ex_oneoff"] = no(oic["refusal"])
                row["margin_ex_oneoff"] = no(oic["refusal"])
            else:
                s = sum(i["amount_pretax"] for i in items)
                srcs = [i["source"] for i in items]
                row["oi_ex_oneoff"] = with_mixed(ok(oic["value"] - s, oic["accns"] + [x for x in srcs if ACCN_RE.fullmatch(x)],
                                                    oneoff_total=s, oneoff_sources=srcs, oneoff_count=len(items), oneoff_checked_none=not items), oic)
                row["margin_ex_oneoff"] = (with_mixed(ok(row["oi_ex_oneoff"]["value"] / rev, row["oi_ex_oneoff"]["accns"]), row["oi_ex_oneoff"], revc)
                                           if rev is not None and rev > 0 else no("выручка не положительна или не прочитана: маржа не определена"))
        rows.append(row)
    return {"rows": rows, "has_oneoff": oneoff is not None, "oneoff_covered_quarters": covered,
            "formula": "рост = выручка квартала ÷ выручка того же квартала год назад − 1; маржа = операционная прибыль ÷ выручка; "
                       "без разовых = операционная прибыль − сумма разовых до налога (из --oneoff); квартал вне covered_quarters файла — отказ «не проверены»"}


# ---------------------------------------------------------------------------------------------- таблица 3
def equity_cell(q):
    """(#1410) Собственный капитал на конец квартала. Отрицательный капитал -- число. «Вместе с долей меньшинства» -- число с флагом рядом.
    Нет поля в файле (файл собран до #1410) или отказ в ячейке -- отказ с причиной; валюта не USD -- отказ."""
    pe = q["period_end"]
    c = (q.get("fields") or {}).get("equity")
    if not isinstance(c, dict):
        return no("в квартальном файле нет поля equity за %s (файл собран до #1410): собственный капитал не прочитан" % pe)
    if "refusal" in c or not C.num(c.get("value")):
        r = c.get("refusal")
        return no("собственный капитал за %s: %s" % (pe, (r.get("reason") if isinstance(r, dict) else r) or "причина не записана"))
    if c.get("unit") != "USD":
        return no("собственный капитал за %s: валюта отчётности %s, не USD" % (pe, c.get("unit")))
    return ok(c["value"], C.accns(q, "equity"), quarter=pe, **({"flag": c["flag"]} if c.get("flag") else {}))


def roic_cells(qs, oi0, tax, tax_source):
    """(#1410) -> (до налога, после налога). Операционная прибыль за 4 квартала ÷ (собственный капитал + долг) на конец последнего квартала; деньги не
    вычитаются. Налог только из --tax с --tax-source: нет любого -- отказ ТОЛЬКО в «после налога», «до налога» остаётся. Капитал + долг не больше нуля --
    отказ с цифрами. Флаги (капитал с долей меньшинства; долг неполон) идут рядом с числом."""
    q = qs[-1]
    eq, debt = equity_cell(q), level_cell(q, "debt_total")
    dr = C.debt_reading(q)
    flags = []
    if is_ok(eq) and eq.get("flag"):
        flags.append("капитал " + eq["flag"])
    if is_ok(debt) and dr["case"] not in (C.DEBT_FULL, C.DEBT_NONE):
        flags.append("долг неполон: " + dr["text"])
    if not (is_ok(eq) and is_ok(debt) and is_ok(oi0)):
        r = no(refuse_from(oi0, eq, debt))
        return r, no(r["refusal"])
    den = eq["value"] + debt["value"]
    accns = acc_of(oi0, eq, debt)
    if den <= 0:
        r = no("собственный капитал + долг не больше нуля (%s + %s = %s на %s): отдача на капитал не считается" % (eq["value"], debt["value"], den, q["period_end"]),
               accns=accns)
        return r, no(r["refusal"], accns=accns)
    extra = {"equity": eq["value"], "debt": debt["value"], "capital": den, "capital_quarter": q["period_end"], "flags": flags}
    pre = with_mixed(ok(oi0["value"] / den, accns, **extra), oi0)       # (#1537) пометка состава из операционной прибыли
    if tax is None:
        post = no("ставка налога не задана (--tax %s=доля): отдача после налога не считается" % "ТИКЕР", accns=accns)
    elif not (tax_source or "").strip():
        post = no("у ставки налога нет источника (--tax-source): число без происхождения не берём", accns=accns)
    elif oi0["value"] <= 0:
        post = no("операционная прибыль за 4 квартала не положительна: налог к убытку не применяется, отдача после налога не считается", accns=accns)
    else:
        post = with_mixed(ok(oi0["value"] * (1 - tax) / den, accns, tax=tax, tax_source=tax_source.strip(), **extra), oi0)
    return pre, post


def margin_ex_oneoff_cell(w, oneoff, covered, oi, rev):
    """(#1410) Операционная маржа за 4 квартала без разовых сумм. Без --oneoff -- «разовые суммы не вычтены»; хотя бы один из 4 кварталов не проверен -- отказ."""
    if oneoff is None:
        return no(NO_ONEOFF_TEXT + " (--oneoff не дан)")
    ends = [q["period_end"] for q in w]
    missing = [e for e in ends if e not in (covered or [])]
    if missing:
        return no("разовые суммы за %s не проверены (нет в covered_quarters): маржа без разовых не считается" % ", ".join(missing))
    if not (is_ok(oi) and is_ok(rev)):
        return no(refuse_from(oi, rev))
    if rev["value"] <= 0:
        return no("выручка за 4 квартала не положительна: маржа без разовых не определена")
    items = [i for i in oneoff if i["field"] == "operating_income" and i["quarter"] in ends]
    tot = sum(i["amount_pretax"] for i in items)
    srcs = [i["source"] for i in items]
    return with_mixed(ok((oi["value"] - tot) / rev["value"], oi["accns"] + rev["accns"] + [x for x in srcs if ACCN_RE.fullmatch(x)],
                         oneoff_total=tot, oneoff_count=len(items), oneoff_sources=srcs, oneoff_checked_none=not items), oi, rev)


CASH_COMPOSITION = {"value": "деньги + краткосрочные вложения", "no_line": "только деньги (строки краткосрочных вложений на балансе нет)"}


def level_cell(q, f):
    v, why = qread(q, f)
    return ok(v, C.accns(q, f), quarter=q["period_end"]) if v is not None else no(why)


def table_4v4(qs, own_price_note=None, oneoff=None, covered=None, tax=None, tax_source=None):
    t = {"formulas": {}, "rows": []}
    if len(qs) < 4:
        return {"rows": [], "refusal": "в файле меньше 4 кварталов"}
    w0 = qs[-4:]
    w1 = qs[-8:-4] if len(qs) >= 8 else None
    gap8 = chain_gap(qs[-8:]) if w1 else "в файле меньше 8 кварталов"
    t["windows"] = {"last4": [q["period_end"] for q in w0], "prev4": [q["period_end"] for q in w1] if w1 else None}

    def S(f):
        a = sum_cells(w0, f)
        b = sum_cells(w1, f) if (w1 and not gap8) else no(gap8 or "нет предыдущих 4 кварталов")
        return a, b
    rev0, rev1 = S("revenue")
    oi0, oi1 = S("operating_income")
    ni0, ni1 = S("net_income")
    ocf0, ocf1 = S("ocf")
    cx0, cx1 = S("capex")
    fcf0, fcf1 = fcf_cell(ocf0, cx0), fcf_cell(ocf1, cx1)
    rows = t["rows"]
    growth = ratio(rev0, rev1, "выручка", "выручка предыдущих 4 кварталов", revenue_den=True)
    if is_ok(growth):
        growth = with_mixed(ok(rev0["value"] / rev1["value"] - 1, growth["accns"]), rev0, rev1)
    rows.append({"metric": "Выручка за 4 квартала и её рост", "formula": "выручка 4 кварталов ÷ выручка предыдущих 4 кварталов − 1",
                 "last4": rev0, "prev4": rev1, "change": growth, "change_kind": "pct"})
    m0 = ratio(oi0, rev0, "операционная прибыль", "выручка", revenue_den=True)       # пометка состава переносится самим ratio() (#1537)
    m1 = ratio(oi1, rev1, "операционная прибыль", "выручка", revenue_den=True)
    mchg = with_mixed(ok(m0["value"] - m1["value"], acc_of(m0, m1)), m0, m1) if is_ok(m0) and is_ok(m1) else no(refuse_from(m0, m1))
    rows.append({"metric": "Операционная маржа за 4 квартала", "formula": "операционная прибыль ÷ выручка (суммы за 4 квартала); изменение в процентных пунктах",
                 "last4": m0, "prev4": m1, "change": mchg, "change_kind": "pp"})
    rows.append({"metric": "Свободные деньги ÷ чистая прибыль", "formula": "(деньги от работы − |траты на стройку и оборудование|) ÷ чистая прибыль, суммы за 4 квартала",
                 "last4": ratio(fcf0, ni0, "свободные деньги", "чистая прибыль"), "prev4": ratio(fcf1, ni1, "свободные деньги", "чистая прибыль"),
                 "change": None, "change_kind": "x"})
    rows.append({"metric": "Траты на стройку и оборудование ÷ деньги от работы", "formula": "|траты| ÷ деньги от работы, суммы за 4 квартала",
                 "last4": ratio(with_mixed(ok(abs(cx0["value"]), cx0["accns"]), cx0) if is_ok(cx0) else cx0, ocf0, "траты", "деньги от работы"),
                 "prev4": ratio(with_mixed(ok(abs(cx1["value"]), cx1["accns"]), cx1) if is_ok(cx1) else cx1, ocf1, "траты", "деньги от работы"),
                 "change": None, "change_kind": "x"})
    qy = qs[-5] if len(qs) >= 5 else None
    qy_gap = chain_gap(qs[-5:]) if qy else "в файле меньше 5 кварталов"

    def pair(f):
        a = level_cell(qs[-1], f)
        b = level_cell(qy, f) if (qy and not qy_gap) else no(qy_gap or "нет квартала годом раньше")
        return a, b
    d0, d1 = pair("debt_total")
    dr0, dr1 = C.debt_reading(qs[-1]), (C.debt_reading(qy) if qy else None)
    chg = ok(d0["value"] - d1["value"], acc_of(d0, d1)) if is_ok(d0) and is_ok(d1) else no(refuse_from(d0, d1))
    rows.append({"metric": "Долг (на конец последнего квартала и годом раньше)", "formula": "строка долга из отчёта; флаг полноты — из debt_reading (tools/core2_cards.py)",
                 "last4": d0, "prev4": d1, "change": chg, "change_kind": "money",
                 "flag_last4": dr0["text"] if dr0["case"] not in (C.DEBT_FULL, C.DEBT_NONE) else None, "flag_last4_case": dr0["case"],
                 "flag_prev4": dr1["text"] if dr1 and dr1["case"] not in (C.DEBT_FULL, C.DEBT_NONE) else None,
                 "flag_prev4_case": dr1["case"] if dr1 else None,
                 "reading_last4": dr0["text"], "reading_prev4": dr1["text"] if dr1 else None})

    def cash_sti(q):
        a, b = level_cell(q, "cash"), level_cell(q, "short_term_investments")
        sr = C.sti_reading(q)
        if is_ok(a) and sr["case"] == "no_line":      # (#1410) строки вложений на балансе нет: деньги без вложений, флаг рядом, не ноль и не отказ
            return ok(a["value"], a["accns"] + sr["accn"], quarter=q["period_end"], flag=C.STI_NO_LINE_FLAG, sti_state="no_line")
        if not (is_ok(a) and is_ok(b)):
            return no(refuse_from(a, b))
        return ok(a["value"] + b["value"], acc_of(a, b), quarter=q["period_end"], sti_state="value", **({"flag": INV_FLAG} if investments_combined(q) else {}))

    def cash_change(c0, c1):
        """(#1413) Разность только у величин одного состава: «деньги + вложения» на обе даты или «только деньги» (no_line) на обе. Состав разный -- отказ с причиной."""
        if not (is_ok(c0) and is_ok(c1)):
            return no(refuse_from(c0, c1))
        if c0.get("sti_state") != c1.get("sti_state"):
            return no("состав величин разный: на %s %s, на %s %s; разность не считается" % (
                c0["quarter"], CASH_COMPOSITION[c0.get("sti_state")], c1["quarter"], CASH_COMPOSITION[c1.get("sti_state")]), accns=acc_of(c0, c1))
        return ok(c0["value"] - c1["value"], acc_of(c0, c1))
    c0 = cash_sti(qs[-1])
    c1 = cash_sti(qy) if (qy and not qy_gap) else no(qy_gap or "нет квартала годом раньше")
    rows.append({"metric": "Деньги с краткосрочными вложениями", "formula": "деньги + краткосрочные вложения на конец квартала (нет любого слагаемого — отказ, не ноль); если на балансе строки вложений нет (no_line) — только деньги, с флагом",
                 "last4": c0, "prev4": c1,
                 "flag_last4": c0.get("flag") if is_ok(c0) else None, "flag_prev4": c1.get("flag") if is_ok(c1) else None,
                 "change": cash_change(c0, c1), "change_kind": "money"})
    # число акций: последний квартал окна с данными и квартал ровно год назад от него
    sh = None
    for q in reversed(w0):
        v, why = qread(q, "shares_diluted")
        if v is not None:
            sh = q
            break
    if sh is None:
        s0 = no("нет числа разводнённых акций ни в одном из последних 4 кварталов")
        s1, schg = no("нет базового квартала"), no("нет числа акций")
    else:
        by_end = {q["period_end"]: q for q in qs}
        s0 = level_cell(sh, "shares_diluted")
        pq = year_ago(by_end, sh["period_end"])
        if pq is None:
            s1 = no("нет квартала годом раньше от %s" % sh["period_end"])
        else:
            s1 = level_cell(pq, "shares_diluted")
        schg = ok(s0["value"] / s1["value"] - 1, acc_of(s0, s1)) if is_ok(s0) and is_ok(s1) and s1["value"] > 0 else no(refuse_from(s0, s1) or "базовое число акций не положительно")
    rows.append({"metric": "Число разводнённых акций (среднее за квартал) и изменение за год",
                 "formula": "последний из 4 кварталов, где число акций есть; сравнение с кварталом ровно год назад; база сплита — на дату файла",
                 "last4": s0, "prev4": s1, "change": schg, "change_kind": "pct_shares"})
    # (#1410) отдача на капитал: до налога и после налога; нет налога -- отказ только в строке «после налога»
    pre, post = roic_cells(qs, oi0, tax, tax_source)
    fl = "; ".join(pre.get("flags") or post.get("flags") or []) if (is_ok(pre) or is_ok(post)) else ""
    rows.append({"metric": "Отдача на капитал до налога", "formula": FORMULA_ROIC_PRE, "last4": pre, "prev4": None, "change": None, "change_kind": "pct",
                 "flag_last4": fl or None})
    rows.append({"metric": "Отдача на капитал после налога", "formula": FORMULA_ROIC, "last4": post, "prev4": None, "change": None, "change_kind": "pct",
                 "flag_last4": fl or None})
    # (#1410) маржа без разовых сумм за 4 квартала; нужен --oneoff
    mx0 = margin_ex_oneoff_cell(w0, oneoff, covered, oi0, rev0)
    mx1 = margin_ex_oneoff_cell(w1, oneoff, covered, oi1, rev1) if (w1 and not gap8) else no(gap8 or "нет предыдущих 4 кварталов")
    rows.append({"metric": "Операционная маржа за 4 квартала без разовых сумм", "formula": FORMULA_MARGIN_EX, "last4": mx0, "prev4": mx1,
                 "change": with_mixed(ok(mx0["value"] - mx1["value"], acc_of(mx0, mx1)), mx0, mx1) if is_ok(mx0) and is_ok(mx1) else no(refuse_from(mx0, mx1)), "change_kind": "pp"})
    return t


# ---------------------------------------------------------------------------------------------- таблица 4
def read_peers_layer(peers_dir, as_of):
    best = None
    for p in glob.glob(os.path.join(peers_dir, "PEERS_*.json")):
        m = PEERS_RE.match(os.path.basename(p))
        if m and m.group("d") <= as_of:
            key = (m.group("d"), int(m.group("v") or 0))
            if best is None or key > best[0]:
                best = (key, p)
    if best is None:
        return None, None
    with open(best[1], encoding="utf-8") as fh:
        return json.load(fh), os.path.basename(best[1])


def resolve_peers(ticker, as_of, override, peers_dir, cli=None, cli_source=None):
    """-> {"names": [...], "missing": {тикер: причина}, "source": str | None, "refusal": str | None}.
    Порядок: --peers (с обязательным --peers-source) главнее всего; затем закреплённый список из config/peers_override.csv;
    компании там нет -- свежий слой peers (core2_cards.peer_lists)."""
    if cli:
        return {"names": list(cli), "missing": {}, "source": "--peers (главнее закреплённого и слоя peers): %s" % cli_source.strip(), "refusal": None}
    o = (override or {}).get(ticker)
    if o and o.get("set"):
        return {"names": list(o["set"]), "missing": dict(o.get("missing") or {}), "source": "config/peers_override.csv: закреплено оператором (set)", "refusal": None}
    pj, fname = read_peers_layer(peers_dir, as_of)
    if pj is None:
        return {"names": [], "missing": {}, "source": None, "refusal": "нет слоя peers не позже %s и компании нет в config/peers_override.csv" % as_of}
    names, src = C.peer_lists(pj, {}, [ticker])[ticker]
    note = "слой peers %s (как в core2_cards.py)" % fname
    if o:
        names = [x for x in names if x not in set(o.get("remove") or [])] + [x for x in (o.get("add") or []) if x not in names]
        note += "; поправки add/remove из config/peers_override.csv"
    if not names:
        return {"names": [], "missing": {}, "source": note, "refusal": "компании нет в слое %s и в config/peers_override.csv, или список пуст" % fname}
    return {"names": names, "missing": {}, "source": "%s; %s" % (note, src) if src else note, "refusal": None}


def metrics_for(t, a, cache):
    """-> (метрики core2 | None, источник файла | None, причина | None)."""
    if t in cache:
        return cache[t]
    j, src, why = pick_quarterly(t, a.as_of, a.quarterly_dir, a.quarterly_dir_v1)
    if j is None:
        cache[t] = (None, None, why)
        return cache[t]
    qs = quarters_of(j, a.as_of)
    j = dict(j)
    j["quarters"] = qs
    gap = chain_gap(qs[-9:]) if len(qs) >= 5 else None
    if gap:
        j["company_refusal"] = {"reason": gap}
    px = a.prices.get(t)
    m = C.metrics(j, px, a.price_source if (a.price_source or "").strip() else None)
    if px is None:      # причина с именем компании вместо общей «нет цены в файле цен»
        for k, v in list(m["why"].items()):
            if isinstance(v, str) and "нет цены в файле цен" in v:
                m["why"][k] = v.replace("нет цены в файле цен", "нет цены %s в --price: последняя цена из файла не подставляется" % t)
    cache[t] = (m, src, None)
    return cache[t]


def m_marks(m, key):
    """(#1558) Пометки показателя key из метрик карточки (core2_cards.flag_maps): {ключ: текст}."""
    return {k: t for k, t in MARK_KINDS if (m.get(k) or {}).get(key)}


def _mcell(m, key, accn_key=None, accns=None):
    v = m.get(key)
    if v is None:
        return no((m.get("why") or {}).get(key) or "причина не записана")
    src = (m.get("sources") or {}).get(accn_key or key) or []
    return ok(v, accns if accns is not None else [x for x in src if not str(x).startswith("цена:")], **m_marks(m, key))


NO_DEBT_FLAG = "на балансе нет строк долга, долг в расчёт не вошёл"


def no_debt_multiple(m, qs):
    """(капитализация − деньги с краткосрочными вложениями) ÷ операционная прибыль за 4 квартала, когда на балансе нет строк долга.
    Нет цены, акций, денег, вложений или положительной прибыли -- отказ. Долг в формуле НЕ участвует, и флаг это говорит."""
    if m.get("cap") is None:
        return no("нет капитализации: " + (m["why"].get("cap") or "причина не записана"))
    cash, sti = C.val(qs[-1], "cash"), C.val(qs[-1], "short_term_investments")
    sr = C.sti_reading(qs[-1])
    sti_no_line = sr["case"] == "no_line"        # (#1410) строки вложений на балансе нет: считаем по деньгам, флаг рядом
    if cash is None or (sti is None and not sti_no_line):
        return no("нет %s в последнем квартале" % " и ".join(n for n, v in (("денег", cash), ("краткосрочных вложений", sti)) if v is None))
    if m.get("oi_ttm") is None:
        return no(m["why"].get("oi_ttm") or "нет операционной прибыли за 4 квартала")
    if m["oi_ttm"] <= 0:
        return loss("операционная прибыль за 4 квартала не положительна")
    ev = m["cap"] - (cash if sti_no_line else cash + sti)
    if ev <= 0:
        return no("капитализация не больше денег с краткосрочными вложениями: отношение не определено")
    accs = [x for x in (m["sources"].get("cap") or []) if not str(x).startswith("цена:")]
    accs += C.accns(qs[-1], "cash") + (sr["accn"] if sti_no_line else C.accns(qs[-1], "short_term_investments")) + (m["sources"].get("oi_ttm") or [])
    return ok(ev / m["oi_ttm"], accs, flag=NO_DEBT_FLAG + ("; " + C.STI_NO_LINE_FLAG if sti_no_line else ""),
              **m_marks(m, "oi_ttm"))       # (#1537, #1558)


def peer_row(t, a, cache, own=False):
    m, src, why = metrics_for(t, a, cache)
    row = {"ticker": t, "own": own, "file": src, "price_date": a.price_dates.get(t), "price_flag": price_flag(a, t)}
    if m is None:
        row.update(refusal=why, last_quarter=None)
        for k in ("growth_q", "growth_4q", "margin_q", "margin_4q", "ev_oi", "pe"):
            row[k] = no("нет данных по компании %s: %s" % (t, why))
        return row
    if m.get("refusal"):
        row.update(refusal=m["refusal"], last_quarter=m.get("last_q"))
        for k in ("growth_q", "growth_4q", "margin_q", "margin_4q", "ev_oi", "pe"):
            row[k] = no("нет данных по компании %s: %s" % (t, m["refusal"]))
        return row
    qs = m["quarters"]
    row["last_quarter"] = m["last_q"]
    row["price"] = m.get("price")
    row["growth_q"] = _mcell(m, "rev_yoy")
    row["growth_4q"] = _mcell(m, "rev_growth_ttm")
    oq = _mcell(m, "opm_q", accns=C.accns(qs[-1], "operating_income") + C.accns(qs[-1], "revenue"))
    row["margin_q"] = oq
    row["margin_4q"] = _mcell(m, "opm_ttm")
    dr = m.get("debt_reading") or {}
    flag = dr.get("text") if dr.get("case") not in (C.DEBT_FULL, C.DEBT_NONE, None) else None
    if m.get("price") is None:
        row["ev_oi"] = row["pe"] = no(m["why"].get("price") or "нет цены %s в --price" % t)
    elif m.get("oi_ttm") is not None and m["oi_ttm"] <= 0:
        row["ev_oi"] = loss("операционная прибыль за 4 квартала не положительна")
    else:
        row["ev_oi"] = _mcell(m, "ev_oi")
    if m.get("price") is None:
        pass
    elif (m.get("eps_ttm") is not None and m["eps_ttm"] <= 0) or (m.get("eps_ttm") is None and m.get("ni_ttm") is not None and m["ni_ttm"] <= 0):
        row["pe"] = loss("прибыль на акцию (или чистая прибыль) за 4 квартала не положительна")
    else:
        row["pe"] = _mcell(m, "pe_ttm")
    row["ev_oi_no_debt"] = None
    if dr.get("case") == C.DEBT_NO_LINE:
        # (#1405 п.5) в поле долга остаётся отказ; отдельным числом -- (капитализация − деньги) ÷ операционная прибыль, с флагом
        row["ev_oi_no_debt"] = no_debt_multiple(m, qs)
        if not is_ok(row["ev_oi"]) and not row["ev_oi"].get("loss"):
            row["ev_oi"]["refusal"] = row["ev_oi"]["refusal"].replace(", считаю без долга", ": стоимость предприятия с долгом не считается (число без долга — в отдельном столбце)")
    row["cash_flag"] = INV_FLAG if investments_combined(qs[-1]) else (C.STI_NO_LINE_FLAG if m.get("sti_no_line") else None)
    row["debt_flag"] = flag
    row["debt_case"] = dr.get("case")
    row["notes"] = list(m.get("notes") or [])
    return row


def table_peers(a, own_ticker, cache):
    pr = resolve_peers(own_ticker, a.as_of, a.override_data, a.peers_dir, a.peers_cli, a.peers_source)
    t = {"peers_source": pr["source"], "rows": [peer_row(own_ticker, a, cache, own=True)], "peers_refusal": pr["refusal"], "missing_named": pr["missing"],
         "formulas": {"growth_q": "выручка квартала ÷ выручка того же квартала год назад − 1",
                      "growth_4q": "выручка 4 кварталов ÷ выручка предыдущих 4 кварталов − 1",
                      "margin": "операционная прибыль ÷ выручка (квартал; 4 квартала)",
                      "ev_oi": "(капитализация + долг − деньги с краткосрочными вложениями) ÷ операционная прибыль за 4 квартала; капитализация = цена из --price × разводнённые акции последнего квартала",
         "ev_oi_no_debt": "только если на балансе нет строк долга: (капитализация − деньги с краткосрочными вложениями) ÷ операционная прибыль за 4 квартала; долг в расчёт не входит",
                      "pe": "цена из --price ÷ прибыль на акцию за 4 квартала (сумма 4 кварталов)"},
         "fiscal_year_note": "финансовые годы компаний не выравниваются: у каждой строки указана дата последнего квартала"}
    for p in pr["names"]:
        t["rows"].append(peer_row(p, a, cache))
    for p, why in pr["missing"].items():
        t["rows"].append({"ticker": p, "own": False, "file": None, "refusal": "пропуск назван в config/peers_override.csv: " + why, "last_quarter": None,
                          **{k: no("пропущен оператором: " + why) for k in ("growth_q", "growth_4q", "margin_q", "margin_4q", "ev_oi", "pe")}})
    return t


# ---------------------------------------------------------------------------------------------- таблица 5
def read_prices(path):
    """-> ([(дата, close)] по возрастанию, [(дата сплита, коэффициент)], причина | None)."""
    if not os.path.exists(path):
        return None, None, "нет файла цен %s" % path
    rows, splits = [], []
    with open(path, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            d = (r.get("date") or "").strip()
            if not DATE_RE.match(d):
                continue
            try:
                c = float(r.get("close") or "")
            except ValueError:
                c = None
            rows.append((d, c if (c is not None and c > 0 and math.isfinite(c)) else None))
            try:
                f = float(r.get("splitFactor") or 1)
            except ValueError:
                f = 1.0
            if f != 1.0 and f > 0:
                k = round(1 / f) if f < 1 else None
                splits.append((d, (1.0 / k) if (k and abs(1 / f - k) < 1e-6) else f))
    rows.sort()
    return rows, sorted(splits), None


def split_ratio(splits, frm, to):
    """Во сколько раз число акций в базе даты `to` больше, чем в базе даты `frm` (сплит 10:1 между ними -- 10)."""
    if frm == to:
        return 1.0
    if frm < to:
        return math.prod(f for d, f in splits if frm < d <= to)
    return 1.0 / math.prod(f for d, f in splits if to < d <= frm)


def ttm_windows(qs):
    """Для каждого квартала i: окно из 4 подряд кварталов с чистой прибылью. -> [(окно | None, причина | None)]."""
    out = []
    for i in range(len(qs)):
        if i < 3:
            out.append((None, "в файле нет трёх кварталов до %s" % qs[i]["period_end"], qs[i]["period_end"]))
            continue
        w = qs[i - 3:i + 1]
        gap = chain_gap(w)
        if gap:
            out.append((None, gap, w[-1]["period_end"]))
            continue
        vals, ff, acc, bad = [], [], [], None
        for q in w:
            v, why = qread(q, "net_income")
            c = (q.get("fields") or {}).get("net_income")
            f = c.get("first_filed") if isinstance(c, dict) else None
            if v is None:
                bad = why
                break
            if not (isinstance(f, str) and DATE_RE.match(f)):
                bad = "у чистой прибыли за %s нет first_filed: когда число стало известно — неизвестно, на дату цены его брать нельзя" % q["period_end"]
                break
            vals.append(v)
            ff.append(f)
            acc += C.accns(q, "net_income")
        out.append((None, bad, w[-1]["period_end"]) if bad else ({"end": w[-1]["period_end"], "known": max(ff), "ni": sum(vals), "accns": sorted(set(acc)), "qs": w,
                                                                                                                 **window_marks(w, ("net_income",))}, None, w[-1]["period_end"]))
    return out


def shares_in_window(w):
    for q in reversed(w):
        v, why = qread(q, "shares_diluted")
        if v is not None:
            return v, q
    return None, None


def multiple_at(d, price, windows, splits, file_as_of, price_date=None):
    """Цена ÷ прибыль за 4 квартала, известных на дату d. -> ячейка со значением / «убыток» / отказом.
    (#1410, замечание аудита №7) Число акций приводится к базе сплита ДАТЫ ЦЕНЫ (price_date; для ряда цен это сама d), а не к --as-of:
    цена торговалась в базе своего дня, и сплит между датой цены и датой отчёта обязан войти в коэффициент."""
    if price is None:
        return no("нет цены закрытия на %s" % d)
    cand = [w for w, _why, _end in windows if w and w["known"] <= d and w["end"] <= d]
    if not cand:
        refused = [(end, x) for w, x, end in windows if w is None and x and end <= d]
        why = max(refused)[1] if refused else "в файле нет кварталов, кончающихся не позже этой даты"
        return no("на %s нет ни одного набора из 4 подряд кварталов прибыли, известного к этой дате (%s)" % (d, why), kind="no_window")
    w = max(cand, key=lambda x: x["end"])
    age = (pd(d) - pd(w["end"])).days
    if age > STALE_MAX_DAYS:
        return no("самые свежие известные на %s 4 квартала кончаются %s (%d дн. назад, предел %d): следующий квартал не прочитан" % (d, w["end"], age, STALE_MAX_DAYS), kind="stale")
    sh, shq = shares_in_window(w["qs"])
    if sh is None:
        return no("на %s нет числа разводнённых акций ни в одном из 4 кварталов окна, кончающегося %s" % (d, w["end"]), kind="no_shares")
    if not (isinstance(file_as_of, str) and DATE_RE.match(file_as_of)):
        return no("в файле нет as_of: база сплита числа акций неизвестна", kind="no_base")
    sdate = price_date or d
    ratio_ = split_ratio(splits, file_as_of, sdate)
    sh_d = sh * ratio_
    if w["ni"] <= 0:
        return loss("чистая прибыль за 4 квартала, кончающиеся %s, не положительна" % w["end"], kind="loss", window_end=w["end"], accns=w["accns"])
    cap = price * sh_d
    return ok(cap / w["ni"], w["accns"] + C.accns(shq, "shares_diluted"), window_end=w["end"], window_known=w["known"], shares_quarter=shq["period_end"],
              shares_in_file_base=sh, split_ratio=ratio_, split_date=sdate, shares_in_price_base=sh_d, price=price, cap=cap, net_income_4q=w["ni"],
              **{k: t for k, t in MARK_KINDS if w.get(k)})       # (#1537, #1558) собственный множитель: пометки из чистой прибыли окна


FORMULA_PE_EPS = "цена ÷ сумма разводнённой прибыли на акцию за 4 квартала (способ таблицы 4)"
FORMULA_PE_SHARES = "цена × разводнённые акции (в базе сплита даты цены) ÷ чистая прибыль за 4 квартала (способ таблицы 5)"


def pe_two_ways(a, own_ticker, cache, today):
    """(#1405 п.6) Один и тот же показатель двумя способами рядом; расхождение (по акциям ÷ по прибыли на акцию − 1) больше PE_DIFF_FLAG -- флаг.
    Нет любого из двух чисел -- расхождение не считается (отказ с причиной), флага расхождения нет."""
    by_eps = peer_row(own_ticker, a, cache, own=True)["pe"]
    out = {"by_eps": by_eps, "by_eps_formula": FORMULA_PE_EPS, "by_shares": today, "by_shares_formula": FORMULA_PE_SHARES, "flag": None}
    if is_ok(by_eps) and is_ok(today):
        d = today["value"] / by_eps["value"] - 1
        out["diff"] = with_mixed(ok(d, acc_of(by_eps, today)), by_eps, today)
        if abs(d) > PE_DIFF_FLAG:
            out["flag"] = "два способа расходятся на %.1f %% (порог %.0f %%)" % (abs(d) * 100, PE_DIFF_FLAG * 100)
    else:
        out["diff"] = no("сравнить нельзя: " + (refuse_from(by_eps, today) or "нет числа"))
    return out


def table_own_multiple(j, qs, a, own_ticker, cache):
    t = {"formula": FORMULA_MULT_HIST,
         "basis": "цена — close (как торговалась в тот день) из prices_long; число акций из квартального файла приведено к базе сплита даты цены "
                  "(файл на %s держит числа в базе своей даты; коэффициенты — splitFactor из prices_long)" % (j.get("as_of") if j else "?"),
         "loss_rule": "кварталы с убытком за 4 квартала в медиану, минимум и максимум не входят; их число показано"}
    windows = ttm_windows(qs)
    file_as_of = j.get("as_of") if j else None
    px = a.prices.get(own_ticker)
    rows, splits, why = read_prices(os.path.join(a.prices_dir, "%s.csv" % own_ticker))
    if px is None:
        t["today"] = no("нет цены %s в --price: последняя цена из файла не подставляется" % own_ticker)
    elif not (a.price_source or "").strip():
        t["today"] = no("у цены %s нет источника (--price-source): число без происхождения не берём" % own_ticker)
    else:
        t["today"] = multiple_at(a.as_of, px, windows, splits or [], file_as_of, price_date=a.price_dates.get(own_ticker))
        t["today"]["price"] = px
        t["today"]["price_source"] = a.price_source
        t["today"]["price_date"] = a.price_dates.get(own_ticker)
        t["today"]["price_flag"] = price_flag(a, own_ticker)
    t["pe_two_ways"] = pe_two_ways(a, own_ticker, cache, t["today"])
    if rows is None:
        t["series"] = {k: no(why) for k in ("5y", "all")}
        return t
    start5 = pd(a.as_of).replace(year=pd(a.as_of).year - YEARS_BACK) if not (pd(a.as_of).month == 2 and pd(a.as_of).day == 29) \
        else datetime.date(pd(a.as_of).year - YEARS_BACK, 2, 28)
    pts = []
    for d, c in rows:
        if d > a.as_of:
            continue
        pts.append((d, multiple_at(d, c, windows, splits, file_as_of)))
    t["series"] = {"5y": stats([p for p in pts if p[0] >= start5.isoformat()], "5 лет: с %s по %s" % (start5.isoformat(), a.as_of)),
                   "all": stats(pts, "весь ряд цен: с %s по %s" % (pts[0][0] if pts else "—", a.as_of))}
    t["splits_in_price_file"] = [{"date": d, "factor": f} for d, f in splits]
    return t


def stats(pts, label):
    vals = [(c["value"], d, c) for d, c in pts if is_ok(c)]
    losses = [(d, c) for d, c in pts if not is_ok(c) and c.get("kind") == "loss"]
    ref = {}
    for d, c in pts:
        if not is_ok(c) and c.get("kind") != "loss":
            k = c.get("kind") or "other"
            ref.setdefault(k, {"days": 0, "first": d, "last": d, "example": c["refusal"]})
            ref[k]["days"] += 1
            ref[k]["last"] = d
    out = {"label": label, "days_total": len(pts), "days_with_multiple": len(vals), "days_loss": len(losses),
           "loss_windows": sorted({c["window_end"] for d, c in losses}), "loss_windows_count": len({c["window_end"] for d, c in losses}),
           "days_refused": sum(v["days"] for v in ref.values()), "refused_by_reason": ref}
    if not vals:
        out["refusal"] = "нет ни одного дня с определённым множителем"
        return out
    lo = min(vals, key=lambda x: (x[0], x[1]))
    hi = max(vals, key=lambda x: (x[0], -pd(x[1]).toordinal()))
    accns = sorted({x for _v, _d, c in vals for x in c["accns"]})
    out.update(min=with_mixed(ok(lo[0], lo[2]["accns"], date=lo[1]), lo[2]), max=with_mixed(ok(hi[0], hi[2]["accns"], date=hi[1]), hi[2]),
               median=with_mixed(ok(statistics.median(v for v, _d, _c in vals), accns, n=len(vals)), *[c for _v, _d, c in vals]),
               first_date=vals[0][1], last_date=vals[-1][1])
    return out


# ---------------------------------------------------------------------------------------------- вход
def load_oneoff(path, ticker):
    """-> (проверенные кварталы, позиции). Нет covered_quarters, источника, суммы, поля или квартала -- InputError.
    Квартал из covered_quarters без позиций -- «проверено, разовых нет»; квартал вне списка -- в таблице 2 отказ «не проверены»."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as e:
        raise InputError("--oneoff %s не читается: %s" % (path, str(e)[:100]))
    if not isinstance(data, dict) or "covered_quarters" not in data:
        raise InputError("--oneoff: нет поля covered_quarters (список кварталов, которые автор проверил): файл не принимается")
    if data.get("ticker") not in (None, ticker):
        raise InputError("--oneoff: файл про %s, а пакет про %s" % (data.get("ticker"), ticker))
    cov = data["covered_quarters"]
    if not isinstance(cov, list) or not cov:
        raise InputError("--oneoff: covered_quarters — непустой список концов кварталов YYYY-MM-DD; пустой список — это не «всё проверено»")
    for c in cov:
        try:
            ok_date = isinstance(c, str) and DATE_RE.match(c) and pd(c)
        except ValueError:
            ok_date = False
        if not ok_date:
            raise InputError("--oneoff, covered_quarters: %r — не конец квартала YYYY-MM-DD" % (c,))
    if len(set(cov)) != len(cov):
        raise InputError("--oneoff, covered_quarters: квартал назван дважды")
    items = data.get("items")
    if not isinstance(items, list):
        raise InputError("--oneoff: нужен список items (пустой — если во всех covered_quarters разовых нет)")
    out = []
    for n, it in enumerate(items, 1):
        if not isinstance(it, dict):
            raise InputError("--oneoff, позиция %d: не объект" % n)
        amt, field, quarter, src = it.get("amount_pretax"), it.get("field"), it.get("quarter"), it.get("source")
        if not C.num(amt) or not math.isfinite(amt):
            raise InputError("--oneoff, позиция %d: нет суммы до налога (amount_pretax — число)" % n)
        if field not in C.MONEY:
            raise InputError("--oneoff, позиция %d: поле %r не из списка %s" % (n, field, ", ".join(C.MONEY)))
        if not (isinstance(quarter, str) and DATE_RE.match(quarter)):
            raise InputError("--oneoff, позиция %d: квартал — конец периода YYYY-MM-DD, получено %r" % (n, quarter))
        if quarter not in cov:
            raise InputError("--oneoff, позиция %d: квартал %s не назван в covered_quarters: автор не отметил его проверенным" % (n, quarter))
        s = src.strip() if isinstance(src, str) else ""
        if not (ACCN_RE.fullmatch(s) or re.match(r"^https?://\S+$", s)):
            raise InputError("--oneoff, позиция %d (%s, %s): нет источника — нужен accession (0000000000-00-000000) или ссылка; разовая сумма без источника не принимается" % (n, field, quarter))
        out.append({"quarter": quarter, "field": field, "amount_pretax": amt, "source": s, "note": it.get("note")})
    return list(cov), out


def parse_prices(items, as_of):
    """--price ТИКЕР=число@ГГГГ-ММ-ДД. Дата обязательна. Дата позже --as-of -- вход не принимается. -> ({тикер: цена}, {тикер: дата})."""
    res, dates = {}, {}
    for s in items or []:
        t, sep, rest = s.partition("=")
        t = t.strip().upper()
        v, at, d = rest.partition("@")
        try:
            x = float(v)
        except ValueError:
            x = None
        if not sep or not t or x is None or not (x > 0 and math.isfinite(x)):
            raise InputError("--price %r: нужен вид ТИКЕР=положительное число@ГГГГ-ММ-ДД" % s)
        d = d.strip()
        if not at or not DATE_RE.match(d):
            raise InputError("--price %r: нет даты цены (вид ТИКЕР=число@ГГГГ-ММ-ДД): цена без даты не принимается" % s)
        try:
            pd(d)
        except ValueError:
            raise InputError("--price %r: %r — не дата" % (s, d))
        if d > as_of:
            raise InputError("--price %r: дата цены %s позже --as-of %s: цена из будущего не принимается" % (s, d, as_of))
        if t in res:
            raise InputError("--price %s задан дважды" % t)
        res[t], dates[t] = x, d
    return res, dates


def parse_tax(items, ticker):
    """--tax ТИКЕР=доля (0 <= доля < 1). -> {тикер: доля}. Не число, вне диапазона, повтор -- InputError. Без --tax-source ставка в «после налога» не идёт."""
    res = {}
    for s_ in items or []:
        t, sep, v = s_.partition("=")
        t = t.strip().upper()
        try:
            x = float(v)
        except ValueError:
            x = None
        if not sep or not t or x is None or not math.isfinite(x) or not (0 <= x < 1):
            raise InputError("--tax %r: нужен вид ТИКЕР=доля, где 0 <= доля < 1 (0.16 — шестнадцать процентов)" % s_)
        if t in res:
            raise InputError("--tax %s задан дважды" % t)
        res[t] = x
    return res


def price_flag(a, t):
    """Флаг строки: цена старше --as-of больше чем на PRICE_STALE_DAYS календарных дней. Нет цены или не старше -- None."""
    d = a.price_dates.get(t)
    if d is None:
        return None
    age = (pd(a.as_of) - pd(d)).days
    if age > PRICE_STALE_DAYS:
        return "цена на %d дн. старше даты отчёта %s (предел %d)" % (age, a.as_of, PRICE_STALE_DAYS)
    return None


def parse_peers(raw, source, ticker):
    """--peers A,B,C и обязательный к нему --peers-source. -> список | None. Без источника, пустой список, свой тикер, повтор -- InputError."""
    src = (source or "").strip()
    if raw is None:
        if src:
            raise InputError("--peers-source без --peers: источник есть, списка нет")
        return None
    if not raw.strip():
        raise InputError("--peers задан пустым: нужен вид A,B,C")
    if not src:
        raise InputError("--peers без --peers-source: список конкурентов без источника не принимается")
    names = [x.strip().upper() for x in raw.split(",")]
    if not all(names):
        raise InputError("--peers %r: пустое имя в списке (нужен вид A,B,C)" % raw)
    if ticker in names:
        raise InputError("--peers: в списке сама компания %s" % ticker)
    if len(set(names)) != len(names):
        raise InputError("--peers %r: тикер назван дважды" % raw)
    return names


# ---------------------------------------------------------------------------------------------- сборка
def collect_refusals(node, path, out):
    if isinstance(node, dict):
        if "refusal" in node and isinstance(node["refusal"], str):
            out.append({"where": path, "reason": node["refusal"], "loss": bool(node.get("loss"))})
        for k, v in node.items():
            if k != "refusal":
                collect_refusals(v, "%s.%s" % (path, k) if path else k, out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            collect_refusals(v, "%s[%d]" % (path, i), out)


def build(a, argv):
    t = a.ticker
    j, src, why = pick_quarterly(t, a.as_of, a.quarterly_dir, a.quarterly_dir_v1)
    pack = {"meta": {"ticker": t, "as_of": a.as_of, "tool": TOOL, "command": "python3 %s %s" % (TOOL, " ".join(argv)),
                     "quarterly_file": src, "price": a.prices.get(t), "price_date": a.price_dates.get(t), "price_flag": price_flag(a, t),
                     "price_source": a.price_source or None, "prices_given": a.prices, "price_dates": a.price_dates,
                     "tax": a.tax, "tax_source": (a.tax_source or "").strip() or None, "taxes_given": a.taxes, "peers_cli": a.peers_cli, "peers_source_cli": a.peers_source or None, "oneoff_file": a.oneoff, "currency_rule": "суммы только в USD; другая валюта — отказ с её названием",
                     "no_conclusions": "в пакете нет выводов, оценок и слов «дёшево/дорого»"}}
    if j is None:
        pack["meta"]["refusal"] = why
        raise InputError("нет квартальных данных %s: %s" % (t, why))
    qs = quarters_of(j, a.as_of)
    if j.get("company_refusal"):
        raise InputError("в файле %s отказ по компании: %s" % (j["_file"], (j["company_refusal"] or {}).get("reason")))
    if not qs:
        raise InputError("в файле %s нет кварталов не позже %s" % (j["_file"], a.as_of))
    pack["meta"]["last_quarter"] = qs[-1]["period_end"]
    pack["meta"]["quarters_in_file"] = len(qs)
    if a.oneoff_items is not None:
        pack["meta"]["oneoff_covered_quarters"] = a.oneoff_covered
        pack["meta"]["oneoff_items"] = a.oneoff_items
        pack["meta"]["oneoff_not_in_table2"] = [i for i in a.oneoff_items if i["field"] != "operating_income" or i["quarter"] not in {q["period_end"] for q in qs[-8:]}]
    cache = {}
    pack["table1_fiscal_years"] = table_fy(qs)
    pack["table2_quarters"] = table_q8(qs, a.oneoff_items, a.oneoff_covered)
    pack["table3_last4_vs_prev4"] = table_4v4(qs, oneoff=a.oneoff_items, covered=a.oneoff_covered, tax=a.tax, tax_source=a.tax_source)
    pack["table4_peers"] = table_peers(a, t, cache)
    pack["table5_own_multiple"] = table_own_multiple(j, qs, a, t, cache)
    refs = []
    collect_refusals({k: v for k, v in pack.items() if k.startswith("table")}, "", refs)
    pack["refusals"] = refs
    return pack


# ---------------------------------------------------------------------------------------------- Markdown
def f_money(v):
    return "{:,.0f}".format(v / 1e6).replace(",", " ")


def _small(p):
    """Число в процентах (или п.п.) меньше 0,1 по модулю: один знак после запятой даёт «-0.0» -- печатаем два."""
    return abs(p) < 0.1


def f_pct(v):
    p = v * 100
    if _small(p):
        t = "%.2f" % p
        return "%s %%" % ("0.00" if t == "-0.00" else t)
    return "%.1f %%" % p


def f_pp(v):
    p = v * 100
    if _small(p):
        t = "%+.2f" % p
        return "%s п.п." % ("0.00" if t in ("-0.00", "+0.00") else t)
    return "%+.1f п.п." % p


def f_x(v):
    return "%.1f×" % v


def f_ratio(v):
    return "%.2f" % v


def f_shares(v):
    return "{:,.0f} млн".format(v / 1e6).replace(",", " ")


def show(c, fmt, extra=""):
    if c is None:
        return "—"
    if not is_ok(c):
        return ("убыток (%s)" % c["refusal"].replace("убыток: ", "")) if c.get("loss") else "отказ: " + c["refusal"]
    return fmt(c["value"]) + extra + "".join(" ⚑ " + c[k] for k, _t in MARK_KINDS if c.get(k))      # (#1524, #1558) пометки состава рядом с числом


def esc(s):
    return str(s).replace("|", "/").replace("\n", " ")


def md_table(head, rows):
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(esc(x) for x in r) + " |" for r in rows]


def render_md(p):
    m = p["meta"]
    L = ["# Таблицы для глубокого отчёта: %s на %s" % (m["ticker"], m["as_of"]), "",
         "- Команда: `%s`" % m["command"],
         "- Квартальный файл: %s; последний квартал: %s" % (m["quarterly_file"], m["last_quarter"]),
         "- Цена %s: %s%s; источник цены: %s" % (m["ticker"], m["price"] if m["price"] is not None else "нет в --price",
                                              (" на %s" % m["price_date"]) if m.get("price_date") else "", m["price_source"] or "не указан"),
         "- Суммы — млн USD; у каждого числа в `.json` есть accession исходных ячеек. Выводов и оценок в пакете нет.", ""]
    t1 = p["table1_fiscal_years"]
    L += ["## 1. По финансовым годам (млн USD)", "", "_%s; %s._" % (t1.get("formula", ""), t1.get("fiscal_year_note", "")), ""]
    rows = []
    for r in t1["rows"]:
        c = r["cells"]
        if "revenue" not in c:
            rows.append([r["label"], "", show(c, f_money), "", "", "", "", ""])
            continue
        rows.append([r["label"] + (" ⚑ " + r["fy_label_note"] if r.get("fy_label_note") else ""), r.get("last_quarter_end", ""), show(c["revenue"], f_money), show(c["operating_income"], f_money), show(c["net_income"], f_money),
                     show(c["ocf"], f_money), show(c["capex"], f_money), show(c["fcf"], f_money)])
    L += md_table(["Год", "Последний квартал", "Выручка", "Операционная прибыль", "Чистая прибыль", "Деньги от работы", "Траты на стройку и оборудование", "Свободные деньги"], rows) + [""]
    t2 = p["table2_quarters"]
    L += ["## 2. Последние 8 кварталов (млн USD)", "", "_%s._" % t2["formula"], ""]
    head = ["Квартал", "Выручка", "Рост к тому же кварталу год назад", "Операционная прибыль", "Маржа"]
    if t2["has_oneoff"]:
        head += ["Операционная прибыль без разовых", "Маржа без разовых"]
    rows = []
    for r in t2["rows"]:
        row = [r["label"], show(r["revenue"], f_money), show(r["yoy"], f_pct), show(r["operating_income"], f_money), show(r["margin"], f_pct)]
        if t2["has_oneoff"]:
            ox = r["oi_ex_oneoff"]
            row += [show(ox, f_money, ((" (разовых %s)" % f_money(ox["oneoff_total"])) if ox["oneoff_count"] else " (проверено, разовых нет)") if is_ok(ox) else ""),
                    show(r["margin_ex_oneoff"], f_pct)]
        rows.append(row)
    L += md_table(head, rows) + [""]
    t3 = p["table3_last4_vs_prev4"]
    L += ["## 3. Последние 4 квартала против предыдущих 4", ""]
    if t3.get("refusal"):
        L += ["отказ: " + t3["refusal"], ""]
    else:
        w = t3["windows"]
        L += ["_Последние 4: кварталы по %s. Предыдущие 4: %s._" % (", ".join(w["last4"]), ", ".join(w["prev4"]) if w["prev4"] else "нет"), ""]
        rows = []
        for r in t3["rows"]:
            k = r["change_kind"]
            if k == "money":
                f1, f2, fc = f_money, f_money, f_money
            elif k == "pct":
                f1 = f2 = f_pct if "маржа" in r["metric"].lower() or "капитал" in r["metric"].lower() else f_money
                fc = f_pp if "маржа" in r["metric"].lower() else f_pct
            elif k == "pp":
                f1 = f2 = f_pct
                fc = f_pp
            elif k == "pct_shares":
                f1 = f2 = f_shares
                fc = f_pct
            else:
                f1 = f2 = f_ratio
                fc = f_ratio
            if r["metric"].startswith("Выручка"):
                f1 = f2 = f_money
                fc = f_pct
            fl0 = (" ⚑ " + r["flag_last4"]) if r.get("flag_last4") else ""
            fl1 = (" ⚑ " + r["flag_prev4"]) if r.get("flag_prev4") else ""
            rows.append([r["metric"], show(r["last4"], f1, fl0), show(r["prev4"], f2, fl1), show(r["change"], fc)])
        L += md_table(["Показатель", "Последние 4 кв.", "Предыдущие 4 кв. (для долга, денег, акций — год назад)", "Изменение"], rows) + [""]
        L += ["Формулы:"] + ["- %s: %s" % (r["metric"], r["formula"]) for r in t3["rows"]] + [""]
    t4 = p["table4_peers"]
    L += ["## 4. Конкуренты", "", "- Список: %s" % (t4["peers_source"] or ("нет: " + (t4.get("peers_refusal") or "причина не записана"))), "- %s" % t4["fiscal_year_note"], ""]
    rows = []
    for r in t4["rows"]:
        fl = (" ⚑ " + r["debt_flag"]) if r.get("debt_flag") else ""
        if r.get("cash_flag"):
            fl += " ⚑ " + r["cash_flag"]
        nd = r.get("ev_oi_no_debt")
        nd_txt = show(nd, f_x, (" ⚑ " + nd["flag"]) if is_ok(nd) else "") if nd is not None else "—"
        pr_txt = ("%s на %s" % (r["price"], r["price_date"]) if r.get("price") is not None and r.get("price_date") else "—") + ((" ⚑ " + r["price_flag"]) if r.get("price_flag") else "")
        rows.append([r["ticker"] + (" (эта компания)" if r.get("own") else ""), r.get("last_quarter") or "—", pr_txt, show(r["growth_q"], f_pct), show(r["growth_4q"], f_pct),
                     show(r["margin_q"], f_pct), show(r["margin_4q"], f_pct), show(r["ev_oi"], f_x, fl), nd_txt, show(r["pe"], f_x)])
    L += md_table(["Компания", "Последний квартал", "Цена на дату", "Рост за квартал (г/г)", "Рост за 4 кв.", "Маржа квартала", "Маржа 4 кв.",
                   "(капитализация + долг − деньги) ÷ операц. прибыль 4 кв.", "Без долга: (капитализация − деньги) ÷ операц. прибыль 4 кв.", "Цена ÷ прибыль 4 кв."], rows) + [""]
    L += ["Формулы:"] + ["- %s: %s" % (k, v) for k, v in t4["formulas"].items()] + [""]
    t5 = p["table5_own_multiple"]
    L += ["## 5. Собственный множитель: цена ÷ прибыль за 4 квартала", "", "- Формула: %s" % t5["formula"], "- База: %s" % t5["basis"], "- %s" % t5["loss_rule"], ""]
    rows = []
    for key in ("5y", "all"):
        s = t5["series"][key]
        if "min" not in s:
            rows.append([s.get("label", key) if isinstance(s, dict) else key, "отказ: " + (s.get("refusal") if isinstance(s, dict) else str(s)), "", "", "", "", ""])
            continue
        rows.append([s["label"], show(s["min"], f_x, " (%s)" % s["min"]["date"]), show(s["median"], f_x), show(s["max"], f_x, " (%s)" % s["max"]["date"]),
                     "%d из %d" % (s["days_with_multiple"], s["days_total"]), "%d дн. / %d окон" % (s["days_loss"], s["loss_windows_count"]), str(s["days_refused"])])
    td = t5["today"]
    L += md_table(["Период", "Минимум (дата)", "Медиана", "Максимум (дата)", "Дней с множителем", "Убыток за 4 кв.: дней / окон (в статистику не входят)", "Дней с отказом"], rows) + [""]
    L += ["- Сегодня (цена %s из --price на %s, дата цены %s%s): %s" % (td.get("price"), m["as_of"], td.get("price_date") or "—",
                                                                       (" ⚑ " + td["price_flag"]) if td.get("price_flag") else "", show(td, f_x))]
    tw = t5["pe_two_ways"]
    L += ["- Цена ÷ прибыль двумя способами (одна и та же цена, одна и та же дата):",
          "  - по прибыли на акцию: %s; формула: %s" % (show(tw["by_eps"], f_x), tw["by_eps_formula"]),
          "  - по числу акций: %s; формула: %s" % (show(tw["by_shares"], f_x), tw["by_shares_formula"]),
          "  - расхождение (по акциям ÷ по прибыли на акцию − 1): %s%s" % (show(tw["diff"], f_pct), (" ⚑ " + tw["flag"]) if tw.get("flag") else "")]
    for key in ("5y", "all"):
        s = t5["series"][key]
        for k, v in (s.get("refused_by_reason") or {}).items():
            L.append("- %s, отказ «%s»: %d дн. (с %s по %s); пример: %s" % (s["label"], k, v["days"], v["first"], v["last"], v["example"]))
    L += ["", "## Отказы (%d)" % len(p["refusals"]), ""]
    seen = {}
    for r in p["refusals"]:
        seen.setdefault(r["reason"], []).append(r["where"])
    for reason, where in seen.items():
        L.append("- %s — %d яч.; например `%s`" % (reason, len(where), where[0]))
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------------------------- main
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ticker", required=True)
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--price", action="append", default=[], help="ТИКЕР=цена; можно несколько")
    ap.add_argument("--price-source", default="")
    ap.add_argument("--peers", default=None, help="A,B,C: список конкурентов; главнее закреплённого и слоя peers; нужен --peers-source")
    ap.add_argument("--peers-source", default="", help="текст: откуда список --peers")
    ap.add_argument("--tax", action="append", default=[], help="ТИКЕР=доля налога (0.16); для строки «отдача на капитал после налога»; нужен --tax-source")
    ap.add_argument("--tax-source", default="", help="текст: откуда ставка налога; без него строка «после налога» — отказ")
    ap.add_argument("--oneoff", default="")
    ap.add_argument("--out-dir", default=os.path.join(ROOT, "Reports", "pack"))
    ap.add_argument("--quarterly-dir", default=os.path.join(ROOT, "Reports", "quarterly_long_v2"))
    ap.add_argument("--quarterly-dir-v1", default=os.path.join(ROOT, "Reports", "quarterly_long"))
    ap.add_argument("--prices-dir", default=os.path.join(ROOT, "Reports", "prices_long"))
    ap.add_argument("--peers-dir", default=os.path.join(ROOT, "Reports", "peers"))
    ap.add_argument("--override", default=os.path.join(ROOT, "config", "peers_override.csv"))
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        a.ticker = a.ticker.strip().upper()
        if not DATE_RE.match(a.as_of):
            raise InputError("--as-of должен быть YYYY-MM-DD, получено %r" % a.as_of)
        try:
            pd(a.as_of)
        except ValueError:
            raise InputError("--as-of %r — не дата" % a.as_of)
        a.prices, a.price_dates = parse_prices(a.price, a.as_of)
        a.taxes = parse_tax(a.tax, a.ticker)
        a.tax = a.taxes.get(a.ticker)
        a.peers_cli = parse_peers(a.peers, a.peers_source, a.ticker)
        a.oneoff_covered, a.oneoff_items = load_oneoff(a.oneoff, a.ticker) if a.oneoff else (None, None)
        try:
            a.override_data = PA.read_override(a.override)
        except PA.OverrideError as e:
            raise InputError("файл поправок конкурентов: %s" % e)
        pack = build(a, argv)
        md = render_md(pack)
    except InputError as e:
        print("вход неверен, ничего не записано: %s" % e, file=sys.stderr)
        return 2
    os.makedirs(a.out_dir, exist_ok=True)
    base = os.path.join(a.out_dir, "%s_%s_pack" % (a.ticker, a.as_of))
    with open(base + ".json", "w", encoding="utf-8") as fh:
        json.dump(pack, fh, ensure_ascii=False, indent=1)
    with open(base + ".md", "w", encoding="utf-8") as fh:
        fh.write(md)
    print("report_pack: %s на %s записан в %s.{json,md}; отказов в ячейках: %d" % (a.ticker, a.as_of, base, len(pack["refusals"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
