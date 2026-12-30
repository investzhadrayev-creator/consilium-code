#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Таблицы для глубокого отчёта по одной компании из данных, которые уже лежат в хранилище (issue #1401).

    python3 tools/report_pack.py --ticker META --as-of 2026-12-28 --price META=729.11 --price GOOGL=290.16 ...
        --price-source "текст" [--oneoff файл.json] [--out-dir Reports/pack]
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
STALE_MAX_DAYS = 170                # самые свежие известные 4 квартала не старше стольких дней до даты цены
FY_SHOWN = 6                        # полных финансовых лет в таблице 1
YEARS_BACK = 5
TOOL = "tools/report_pack.py"
FORMULA_ROIC = ("операционная прибыль за 4 квартала ÷ (все активы − краткосрочные обязательства) на конец последнего квартала; "
                "деньги из капитала НЕ вычитаются (так в отчётах NVDA и META)")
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


def quarters_of(j, as_of):
    by = {}
    for q in j.get("quarters") or []:
        pe = q.get("period_end") if isinstance(q, dict) else None
        if isinstance(pe, str) and DATE_RE.match(pe) and pe <= as_of:
            by[pe] = q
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
    return ok(sum(vals), [a for q in qs for a in C.accns(q, f)], quarters=[q["period_end"] for q in qs])


def refuse_from(*cells):
    return "; ".join(c["refusal"] for c in cells if not is_ok(c))


def acc_of(*cells):
    return [a for c in cells if is_ok(c) for a in c.get("accns", [])]


def ratio(a, b, num_name, den_name, positive_den=True):
    """a / b; отказ любой части -- отказ. Знаменатель не положителен -- «убыток» (для прибыли) или отказ."""
    if not (is_ok(a) and is_ok(b)):
        return no(refuse_from(a, b))
    if b["value"] <= 0 if positive_den else b["value"] == 0:
        return loss("%s за 4 квартала не положительна: отношение не считается" % den_name, accns=acc_of(a, b))
    return ok(a["value"] / b["value"], acc_of(a, b))


def year_ago(by_end, pe):
    d = pd(pe)
    for k, q in by_end.items():
        if 350 <= (d - pd(k)).days <= 380:
            return q
    return None


def fcf_cell(ocf, capex):
    if not (is_ok(ocf) and is_ok(capex)):
        return no(refuse_from(ocf, capex))
    return ok(ocf["value"] - abs(capex["value"]), acc_of(ocf, capex))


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
def table_q8(qs, oneoff):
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
        revc = ok(rev, C.accns(q, "revenue")) if rev is not None else no(why_r)
        oic = ok(oi, C.accns(q, "operating_income")) if oi is not None else no(why_o)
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
                yoy = ok(rev / pr - 1, C.accns(q, "revenue") + C.accns(prev, "revenue"), compared_with=prev["period_end"])
        margin = ratio(oic, revc, "операционная прибыль", "выручка") if is_ok(oic) and is_ok(revc) and revc["value"] > 0 else \
            no(refuse_from(oic, revc) if not (is_ok(oic) and is_ok(revc)) else "выручка не положительна: маржа не определена")
        row = {"period_end": pe, "label": "%s (ФГ%s %s)" % (pe, q.get("fy"), q.get("fp")), "revenue": revc, "yoy": yoy,
               "operating_income": oic, "margin": margin}
        if oneoff is not None:
            items = adj.get(pe, [])
            if not is_ok(oic):
                row["oi_ex_oneoff"] = no(oic["refusal"])
                row["margin_ex_oneoff"] = no(oic["refusal"])
            else:
                s = sum(i["amount_pretax"] for i in items)
                srcs = [i["source"] for i in items]
                row["oi_ex_oneoff"] = ok(oic["value"] - s, oic["accns"] + [x for x in srcs if ACCN_RE.fullmatch(x)],
                                         oneoff_total=s, oneoff_sources=srcs, oneoff_count=len(items))
                row["margin_ex_oneoff"] = (ok(row["oi_ex_oneoff"]["value"] / rev, row["oi_ex_oneoff"]["accns"])
                                           if rev is not None and rev > 0 else no("выручка не положительна или не прочитана: маржа не определена"))
        rows.append(row)
    return {"rows": rows, "has_oneoff": oneoff is not None,
            "formula": "рост = выручка квартала ÷ выручка того же квартала год назад − 1; маржа = операционная прибыль ÷ выручка; "
                       "без разовых = операционная прибыль − сумма разовых до налога (из --oneoff)"}


# ---------------------------------------------------------------------------------------------- таблица 3
def level_cell(q, f):
    v, why = qread(q, f)
    return ok(v, C.accns(q, f), quarter=q["period_end"]) if v is not None else no(why)


def table_4v4(qs, own_price_note=None):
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
    growth = (ratio(rev0, rev1, "выручка", "выручка предыдущих 4 кварталов") if is_ok(rev0) and is_ok(rev1) else no(refuse_from(rev0, rev1)))
    if is_ok(growth):
        growth = ok(rev0["value"] / rev1["value"] - 1, growth["accns"])
    rows.append({"metric": "Выручка за 4 квартала и её рост", "formula": "выручка 4 кварталов ÷ выручка предыдущих 4 кварталов − 1",
                 "last4": rev0, "prev4": rev1, "change": growth, "change_kind": "pct"})
    m0, m1 = ratio(oi0, rev0, "операционная прибыль", "выручка"), ratio(oi1, rev1, "операционная прибыль", "выручка")
    if not is_ok(m0) and m0.get("loss"):
        m0 = no(m0["refusal"].replace("убыток: ", ""))      # убыточная выручка -- не «убыток»: убытком называется отрицательная ПРИБЫЛЬ
    mchg = ok(m0["value"] - m1["value"], acc_of(m0, m1)) if is_ok(m0) and is_ok(m1) else no(refuse_from(m0, m1))
    rows.append({"metric": "Операционная маржа за 4 квартала", "formula": "операционная прибыль ÷ выручка (суммы за 4 квартала); изменение в процентных пунктах",
                 "last4": m0, "prev4": m1, "change": mchg, "change_kind": "pp"})
    rows.append({"metric": "Свободные деньги ÷ чистая прибыль", "formula": "(деньги от работы − |траты на стройку и оборудование|) ÷ чистая прибыль, суммы за 4 квартала",
                 "last4": ratio(fcf0, ni0, "свободные деньги", "чистая прибыль"), "prev4": ratio(fcf1, ni1, "свободные деньги", "чистая прибыль"),
                 "change": None, "change_kind": "x"})
    rows.append({"metric": "Траты на стройку и оборудование ÷ деньги от работы", "formula": "|траты| ÷ деньги от работы, суммы за 4 квартала",
                 "last4": ratio(ok(abs(cx0["value"]), cx0["accns"]) if is_ok(cx0) else cx0, ocf0, "траты", "деньги от работы"),
                 "prev4": ratio(ok(abs(cx1["value"]), cx1["accns"]) if is_ok(cx1) else cx1, ocf1, "траты", "деньги от работы"),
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
        if not (is_ok(a) and is_ok(b)):
            return no(refuse_from(a, b))
        return ok(a["value"] + b["value"], acc_of(a, b), quarter=q["period_end"])
    c0 = cash_sti(qs[-1])
    c1 = cash_sti(qy) if (qy and not qy_gap) else no(qy_gap or "нет квартала годом раньше")
    rows.append({"metric": "Деньги с краткосрочными вложениями", "formula": "деньги + краткосрочные вложения на конец квартала (нет любого слагаемого — отказ, не ноль)",
                 "last4": c0, "prev4": c1,
                 "change": ok(c0["value"] - c1["value"], acc_of(c0, c1)) if is_ok(c0) and is_ok(c1) else no(refuse_from(c0, c1)), "change_kind": "money"})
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
    # отдача на капитал
    a_, l_ = None, None
    roic = None
    if all(isinstance((qs[-1].get("fields") or {}).get(k), dict) for k in ("total_assets", "current_liabilities")):
        a_, l_ = level_cell(qs[-1], "total_assets"), level_cell(qs[-1], "current_liabilities")
        if is_ok(a_) and is_ok(l_) and is_ok(oi0):
            cap = a_["value"] - l_["value"]
            roic = ok(oi0["value"] / cap, acc_of(oi0, a_, l_), capital=cap) if cap > 0 else no("капитал (активы − краткосрочные обязательства) не положителен")
        else:
            roic = no(refuse_from(oi0, a_, l_))
    else:
        roic = no("в квартальном хранилище нет полей «все активы» и «краткосрочные обязательства» (читаются только: %s): капитал не из чего собрать, число не выдаётся"
                  % ", ".join(sorted((qs[-1].get("fields") or {}).keys())))
    rows.append({"metric": "Отдача на капитал", "formula": FORMULA_ROIC, "last4": roic, "prev4": None, "change": None, "change_kind": "pct"})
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


def resolve_peers(ticker, as_of, override, peers_dir):
    """-> {"names": [...], "missing": {тикер: причина}, "source": str | None, "refusal": str | None}.
    Закреплённый список из config/peers_override.csv; компании там нет -- свежий слой peers (core2_cards.peer_lists)."""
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


def _mcell(m, key, accn_key=None, accns=None):
    v = m.get(key)
    if v is None:
        return no((m.get("why") or {}).get(key) or "причина не записана")
    src = (m.get("sources") or {}).get(accn_key or key) or []
    return ok(v, accns if accns is not None else [x for x in src if not str(x).startswith("цена:")])


def peer_row(t, a, cache, own=False):
    m, src, why = metrics_for(t, a, cache)
    row = {"ticker": t, "own": own, "file": src}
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
    row["debt_flag"] = flag
    row["debt_case"] = dr.get("case")
    row["notes"] = list(m.get("notes") or [])
    return row


def table_peers(a, own_ticker, cache):
    pr = resolve_peers(own_ticker, a.as_of, a.override_data, a.peers_dir)
    t = {"peers_source": pr["source"], "rows": [peer_row(own_ticker, a, cache, own=True)], "peers_refusal": pr["refusal"], "missing_named": pr["missing"],
         "formulas": {"growth_q": "выручка квартала ÷ выручка того же квартала год назад − 1",
                      "growth_4q": "выручка 4 кварталов ÷ выручка предыдущих 4 кварталов − 1",
                      "margin": "операционная прибыль ÷ выручка (квартал; 4 квартала)",
                      "ev_oi": "(капитализация + долг − деньги с краткосрочными вложениями) ÷ операционная прибыль за 4 квартала; капитализация = цена из --price × разводнённые акции последнего квартала",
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
        out.append((None, bad, w[-1]["period_end"]) if bad else ({"end": w[-1]["period_end"], "known": max(ff), "ni": sum(vals), "accns": sorted(set(acc)), "qs": w}, None, w[-1]["period_end"]))
    return out


def shares_in_window(w):
    for q in reversed(w):
        v, why = qread(q, "shares_diluted")
        if v is not None:
            return v, q
    return None, None


def multiple_at(d, price, windows, splits, file_as_of):
    """Цена ÷ прибыль за 4 квартала, известных на дату d. -> ячейка со значением / «убыток» / отказом."""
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
    ratio_ = split_ratio(splits, file_as_of, d)
    sh_d = sh * ratio_
    if w["ni"] <= 0:
        return loss("чистая прибыль за 4 квартала, кончающиеся %s, не положительна" % w["end"], kind="loss", window_end=w["end"], accns=w["accns"])
    cap = price * sh_d
    return ok(cap / w["ni"], w["accns"] + C.accns(shq, "shares_diluted"), window_end=w["end"], window_known=w["known"], shares_quarter=shq["period_end"],
              shares_in_file_base=sh, split_ratio=ratio_, shares_in_price_base=sh_d, price=price, cap=cap, net_income_4q=w["ni"])


def table_own_multiple(j, qs, a, own_ticker):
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
        t["today"] = multiple_at(a.as_of, px, windows, splits or [], file_as_of)
        t["today"]["price"] = px
        t["today"]["price_source"] = a.price_source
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
    out.update(min=ok(lo[0], lo[2]["accns"], date=lo[1]), max=ok(hi[0], hi[2]["accns"], date=hi[1]),
               median=ok(statistics.median(v for v, _d, _c in vals), accns, n=len(vals)),
               first_date=vals[0][1], last_date=vals[-1][1])
    return out


# ---------------------------------------------------------------------------------------------- вход
def load_oneoff(path, ticker):
    """-> список проверенных позиций. Без источника, суммы, поля или квартала -- InputError."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as e:
        raise InputError("--oneoff %s не читается: %s" % (path, str(e)[:100]))
    if isinstance(data, dict):
        if data.get("ticker") not in (None, ticker):
            raise InputError("--oneoff: файл про %s, а пакет про %s" % (data.get("ticker"), ticker))
        items = data.get("items")
    else:
        items = data
    if not isinstance(items, list) or not items:
        raise InputError("--oneoff: нужен непустой список позиций (items); пустой файл — это не «разовых сумм нет»")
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
        s = src.strip() if isinstance(src, str) else ""
        if not (ACCN_RE.fullmatch(s) or re.match(r"^https?://\S+$", s)):
            raise InputError("--oneoff, позиция %d (%s, %s): нет источника — нужен accession (0000000000-00-000000) или ссылка; разовая сумма без источника не принимается" % (n, field, quarter))
        out.append({"quarter": quarter, "field": field, "amount_pretax": amt, "source": s, "note": it.get("note")})
    return out


def parse_prices(items):
    res = {}
    for s in items or []:
        t, sep, v = s.partition("=")
        t = t.strip().upper()
        try:
            x = float(v)
        except ValueError:
            x = None
        if not sep or not t or x is None or not (x > 0 and math.isfinite(x)):
            raise InputError("--price %r: нужен вид ТИКЕР=положительное число" % s)
        if t in res:
            raise InputError("--price %s задан дважды" % t)
        res[t] = x
    return res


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
                     "quarterly_file": src, "price": a.prices.get(t), "price_source": a.price_source or None,
                     "prices_given": a.prices, "oneoff_file": a.oneoff, "currency_rule": "суммы только в USD; другая валюта — отказ с её названием",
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
        pack["meta"]["oneoff_items"] = a.oneoff_items
        pack["meta"]["oneoff_not_in_table2"] = [i for i in a.oneoff_items if i["field"] != "operating_income" or i["quarter"] not in {q["period_end"] for q in qs[-8:]}]
    cache = {}
    pack["table1_fiscal_years"] = table_fy(qs)
    pack["table2_quarters"] = table_q8(qs, a.oneoff_items)
    pack["table3_last4_vs_prev4"] = table_4v4(qs)
    pack["table4_peers"] = table_peers(a, t, cache)
    pack["table5_own_multiple"] = table_own_multiple(j, qs, a, t)
    refs = []
    collect_refusals({k: v for k, v in pack.items() if k.startswith("table")}, "", refs)
    pack["refusals"] = refs
    return pack


# ---------------------------------------------------------------------------------------------- Markdown
def f_money(v):
    return "{:,.0f}".format(v / 1e6).replace(",", " ")


def f_pct(v):
    return "%.1f %%" % (v * 100)


def f_pp(v):
    return "%+.1f п.п." % (v * 100)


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
    return fmt(c["value"]) + extra


def esc(s):
    return str(s).replace("|", "/").replace("\n", " ")


def md_table(head, rows):
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(esc(x) for x in r) + " |" for r in rows]


def render_md(p):
    m = p["meta"]
    L = ["# Таблицы для глубокого отчёта: %s на %s" % (m["ticker"], m["as_of"]), "",
         "- Команда: `%s`" % m["command"],
         "- Квартальный файл: %s; последний квартал: %s" % (m["quarterly_file"], m["last_quarter"]),
         "- Цена %s: %s; источник цены: %s" % (m["ticker"], m["price"] if m["price"] is not None else "нет в --price", m["price_source"] or "не указан"),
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
            row += [show(r["oi_ex_oneoff"], f_money, (" (разовых %s)" % f_money(r["oi_ex_oneoff"]["oneoff_total"])) if is_ok(r["oi_ex_oneoff"]) and r["oi_ex_oneoff"]["oneoff_count"] else ""),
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
        rows.append([r["ticker"] + (" (эта компания)" if r.get("own") else ""), r.get("last_quarter") or "—", show(r["growth_q"], f_pct), show(r["growth_4q"], f_pct),
                     show(r["margin_q"], f_pct), show(r["margin_4q"], f_pct), show(r["ev_oi"], f_x, fl), show(r["pe"], f_x)])
    L += md_table(["Компания", "Последний квартал", "Рост за квартал (г/г)", "Рост за 4 кв.", "Маржа квартала", "Маржа 4 кв.",
                   "(капитализация + долг − деньги) ÷ операц. прибыль 4 кв.", "Цена ÷ прибыль 4 кв."], rows) + [""]
    L += ["Формулы:"] + ["- %s: %s" % (k, v) for k, v in t4["formulas"].items()] + [""]
    t5 = p["table5_own_multiple"]
    L += ["## 5. Собственный множитель: цена ÷ прибыль за 4 квартала", "", "- Формула: %s" % t5["formula"], "- База: %s" % t5["basis"], "- %s" % t5["loss_rule"], ""]
    rows = []
    for key in ("5y", "all"):
        s = t5["series"][key]
        if "min" not in s:
            rows.append([s.get("label", key) if isinstance(s, dict) else key, "отказ: " + (s.get("refusal") if isinstance(s, dict) else str(s)), "", "", "", "", ""])
            continue
        rows.append([s["label"], "%s (%s)" % (f_x(s["min"]["value"]), s["min"]["date"]), f_x(s["median"]["value"]), "%s (%s)" % (f_x(s["max"]["value"]), s["max"]["date"]),
                     "%d из %d" % (s["days_with_multiple"], s["days_total"]), "%d дн. / %d окон" % (s["days_loss"], s["loss_windows_count"]), str(s["days_refused"])])
    td = t5["today"]
    L += md_table(["Период", "Минимум (дата)", "Медиана", "Максимум (дата)", "Дней с множителем", "Убыток за 4 кв.: дней / окон (в статистику не входят)", "Дней с отказом"], rows) + [""]
    L += ["- Сегодня (цена %s из --price на %s): %s" % (td.get("price"), m["as_of"], show(td, f_x))]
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
        a.prices = parse_prices(a.price)
        a.oneoff_items = load_oneoff(a.oneoff, a.ticker) if a.oneoff else None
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
