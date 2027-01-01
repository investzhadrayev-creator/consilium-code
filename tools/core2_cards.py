#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Новое ядро, шаг 3: карточка по каждой компании списка и общая таблица с отбором.

    python3 tools/core2_cards.py --as-of YYYY-MM-DD --peers Reports/peers/PEERS_<дата>_v3.json
        --prices prices.json --sp-fwd 17.5 --sp-10y 19.1 --sp-source "<откуда и когда>"
        [--watchlist config/watchlist.csv] [--quarterly-dir Reports/quarterly]
        [--peers-fixed fixed.json] [--out-dir Reports/core2/<as-of>]

Только отчёты: в вердикты, уведомления и Telegram не подключено. Сети нет: цены, множители S&P 500 и
квартальные файлы (tools/quarterly_facts.py) приходят аргументами.

Инвариант проекта -- Missing != zero != default: любое недостающее число -- None с причиной; в медианы, суммы и
отбор оно не идёт; в карточке пишется «нет данных: причина». Формулы метрик перенесены из прототипа архитектора
без изменений, кроме мест, где прототип подставлял умолчание (см. примечания «ОТЛИЧИЕ ОТ ПРОТОТИПА»).

Выходы: metrics.json, SUMMARY.md, CARD_<ТИКЕР>.md. Коды выхода: 0 -- отчёт записан; 2 -- вход неверен, ничего не записано.
"""
import argparse
import csv
import glob
import json
import os
import re
import statistics
import sys

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FILE_RE = re.compile(r"^(?P<t>.+)_(?P<d>\d{4}-\d{2}-\d{2})\.json$")
MONEY = ("revenue", "operating_income", "net_income", "ocf", "capex", "receivables", "cash",
         "short_term_investments", "debt_total", "gross_profit", "inventory")

# пороги правила отбора (одни и те же в отборе и в «вехах»); сравнение -- по неокруглённым числам
REV_GROWTH_MIN = 0.10      # выручка за 4 квартала к предыдущим 4 кварталам: рост не ниже
MARGIN_DROP_MAX = 0.01     # операционная маржа за 4 квартала упала не больше чем на 1,0 п.п.
DISC_MAX = -0.20           # показатель цены минимум на 20 % ниже медианы конкурентов
FCF_NI_MIN = 0.80          # НЕ условие отбора: ниже -- предупреждение «прибыль слабо подтверждена деньгами»
TOL = 1e-12                # допуск на двоичную арифметику: ровно на пороге -- проходит
BASIS_DEBT, BASIS_NODEBT = "с долгом", "без долга"
SCENARIO_YEARS = 2
OI_PATHS = (("−⅓", 2.0 / 3.0), ("без изменений", 1.0), ("+15 % в год", 1.15 ** SCENARIO_YEARS), ("+30 % в год", 1.30 ** SCENARIO_YEARS))

SECTIONS = ("## 1. 8 кварталов", "## 2. Отрасль и рынок", "## 3. Что заложено в цене",
            "## 4. Сценарии на 2 года", "## 5. Вехи к следующему отчёту")


# ------------------------------------------------------------------ чтение квартальных файлов
def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def pos(x):
    return num(x) and x > 0


def val(q, f):
    """Значение поля квартала или None. Деньги принимаются только в USD: другая единица -- не число, а отказ."""
    c = (q.get("fields") or {}).get(f)
    if not isinstance(c, dict) or "refusal" in c or not num(c.get("value")):
        return None
    if f in MONEY and c.get("unit") != "USD":
        return None
    return c["value"]


def why(q, f):
    c = (q.get("fields") or {}).get(f)
    if isinstance(c, dict) and "refusal" in c:
        r = c["refusal"]
        return r.get("reason") if isinstance(r, dict) else str(r)
    if isinstance(c, dict) and num(c.get("value")) and f in MONEY and c.get("unit") != "USD":
        return "единица %s, не USD" % c.get("unit")
    return "нет поля"


def accns(q, f):
    c = (q.get("fields") or {}).get(f)
    if not isinstance(c, dict):
        return []
    out = list(c.get("accns") or [])
    if c.get("accn") and c["accn"] not in out:
        out.append(c["accn"])
    return out


# (#1524) Квартал-разность мог сложиться из двух составов компании (basis_mismatch), а часть кварталов суммы могла быть пересчитана
# (restated), часть -- нет. Сумма четырёх кварталов и всё, что из неё считается (рост за 4 квартала, маржа за 4 квартала), получает эту пометку.
MIXED_COMPOSITION = "кварталы в разном составе компании"
# (#1556) Нет сведений о первой подаче операнда разности, пересчёта нет: смешение не доказано, число остаётся, но база не проверена.
UNVERIFIED_BASIS = "состав периодов не проверен: нет сведений о первой подаче"
# (#1577) Выручка квартала не сходится с валовой прибылью + себестоимостью больше чем на 1 %, более широкого тега нет (quarterly_facts: revenue_partial).
# Число остаётся, рядом причина: всё, что посчитано из этой выручки (рост, маржа, DSO), может быть посчитано от неполного числа.
PARTIAL_REVENUE = "выручка может быть неполной: не сходится с валовой прибылью + себестоимостью больше чем на 1 %"


def _fcell(q, f):
    c = (q.get("fields") or {}).get(f)
    return c if isinstance(c, dict) and "refusal" not in c and num(c.get("value")) else None


def mixed_composition(qs, fields):
    """Сумма кварталов qs по полям fields смешивает составы: есть квартал с basis_mismatch либо по полю часть кварталов пересчитана, часть нет."""
    for f in fields:
        cs = [c for c in (_fcell(q, f) for q in qs) if c is not None]
        if any(c.get("basis_mismatch") for c in cs):
            return True
        if 0 < sum(1 for c in cs if c.get("restated")) < len(cs):
            return True
    return False


def unverified_composition(qs, fields):
    """(#1556) Среди ячеек qs по полям fields есть ячейка basis_unverified: состав её периодов не проверен (нет сведений о первой подаче)."""
    return any(c.get("basis_unverified") for f in fields for c in (_fcell(q, f) for q in qs) if c is not None)


def partial_revenue(qs, fields):
    """(#1577) Среди ячеек qs по полям fields есть ячейка с revenue_partial (выручка не сошлась с валовой прибылью + себестоимостью)."""
    return any(c.get("revenue_partial") for f in fields for c in (_fcell(q, f) for q in qs) if c is not None)


def _base_kind(c):
    """На какой базе стоит число ячейки: first (квартал-разность из первых значений), restated (текущее после пересчёта), plain (как подано)."""
    return "first" if c.get("basis_mismatch") else ("restated" if c.get("restated") else "plain")


def pair_mixed(qa, qb, f):
    """Сравнение двух кварталов (рост к тому же кварталу год назад): базы разные, если ячейки стоят на разной базе
    (первая опубликованная / пересчитанная / как подана). (#1556 п.6) Квартал на первой базе против квартала на другой базе -- с пометкой."""
    a, b = _fcell(qa, f), _fcell(qb, f)
    return a is not None and b is not None and _base_kind(a) != _base_kind(b)


# (#1556 п.4-5) ОДИН реестр: из каких окон кварталов и полей считается каждый выводимый показатель. Пометки m["mixed"] / m["unverified"]
# строятся ТОЛЬКО из него, свойство-тест перебирает его же. Новый показатель без записи здесь -- красный тест полноты.
RV, OI, EPS, NI, OCF, CX = ("revenue",), ("operating_income",), ("eps_diluted",), ("net_income",), ("ocf",), ("capex",)
FLAG_INPUTS = {
    "rev_growth_ttm": (("L4", RV), ("P4", RV)),
    "rev_yoy": (("L1", RV), ("Y1", RV)), "rev_yoy_prev": (("Y1", RV), ("Y2", RV)),
    "oi_ttm": (("L4", OI),), "cap_oi_run": (("L1", OI),),
    "opm_ttm": (("L4", RV + OI),), "opm_ttm_prev": (("P4", RV + OI),), "opm_q": (("L1", RV + OI),),
    "eps_ttm": (("L4", EPS),), "eps_ttm_prev": (("P4", EPS),), "eps_growth": (("L4", EPS), ("P4", EPS)), "eps_run": (("L1", EPS),),
    "ni_ttm": (("L4", NI),), "fcf_ttm": (("L4", OCF + CX),), "capex_to_ocf": (("L4", OCF + CX),),
    "dso": (("L1", RV),), "dso_prev": (("Y1", RV),), "ni_to_oi": (("L4", NI + OI),),
}
# показатели, где сравниваются ДВА квартала: база каждого сравнивается (pair_mixed), а не «хоть один помечен»
FLAG_PAIRS = {"rev_yoy": ("L1", "Y1", "revenue"), "rev_yoy_prev": ("Y1", "Y2", "revenue")}
# показатели, считаемые из других показателей: помечены, если помечен хоть один вход
FLAG_DEPS = {
    "cap_oi": ("oi_ttm",), "ev_oi": ("oi_ttm",), "proj_oi2": ("oi_ttm",),
    "pe_ttm": ("eps_ttm",), "pe_run": ("eps_run",), "implied_vs_ttm": ("eps_ttm",),
    "fcf_to_ni": ("fcf_ttm", "ni_ttm"), "fcf_to_cap": ("fcf_ttm",), "cash_weak": ("fcf_to_ni",),
    "core": ("ni_ttm", "eps_ttm", "oi_ttm"), "loss": ("ni_ttm", "oi_ttm"),
}
# условия отбора: от каких показателей зависит вход условия (пометка справочная, итог условия не меняет)
COND_INPUTS = {"profitable": ("core",), "rev_growth": ("rev_growth_ttm",), "margin_drop_ok": ("opm_ttm", "opm_ttm_prev"),
               "fcf_positive": ("fcf_ttm",), "cheaper_20": ("disc_peer",)}
# Не из кварталов-разностей: цена, число акций (среднее за квартал, вычитанием не получается), баланс -- ячеек basis_* у них не бывает.
FLAG_NOT_FLOW = ("price", "cap", "shares", "shares_yoy", "net_debt", "ev", "implied_eps")
# Ключи, которые в карточке и таблицах не печатаются и в пометки не входят (#1537).
FLAG_UNPRINTED = ("rev_ttm", "rev_ttm_prev", "oi_growth")


def _window(qs, name):
    n = len(qs)
    if name == "L4":
        return qs[-4:] if n >= 4 else []
    if name == "P4":
        return qs[-8:-4] if n >= 8 else []
    if name == "L1":
        return qs[-1:]
    if name == "Y1":
        return qs[-5:-4] if n >= 5 else []
    if name == "Y2":
        return qs[-9:-8] if n >= 9 else []
    raise KeyError(name)


def flag_maps(qs):
    """-> ({показатель: MIXED_COMPOSITION}, {показатель: UNVERIFIED_BASIS}, {показатель: PARTIAL_REVENUE}) по реестру FLAG_INPUTS / FLAG_DEPS.
    Только помеченные показатели."""
    base_mx, base_un, base_pt = {}, {}, {}
    for k, parts in FLAG_INPUTS.items():
        if k in FLAG_PAIRS:
            wa, wb, fld = FLAG_PAIRS[k]
            a, b = _window(qs, wa), _window(qs, wb)
            base_mx[k] = bool(a and b and pair_mixed(a[0], b[0], fld))
        else:
            base_mx[k] = any(mixed_composition(_window(qs, w), fs) for w, fs in parts)
        base_un[k] = any(unverified_composition(_window(qs, w), fs) for w, fs in parts)
        base_pt[k] = any(partial_revenue(_window(qs, w), fs) for w, fs in parts)

    def hit(table, k):
        if k in table:
            return table[k]
        return any(hit(table, d) for d in FLAG_DEPS[k])
    mx_out = {k: MIXED_COMPOSITION for k in list(FLAG_INPUTS) + list(FLAG_DEPS) if hit(base_mx, k)}
    un_out = {k: UNVERIFIED_BASIS for k in list(FLAG_INPUTS) + list(FLAG_DEPS) if hit(base_un, k)}
    pt_out = {k: PARTIAL_REVENUE for k in list(FLAG_INPUTS) + list(FLAG_DEPS) if hit(base_pt, k)}
    return mx_out, un_out, pt_out


DEBT_FULL, DEBT_OTHER, DEBT_NO_LINE, DEBT_NONE, DEBT_NOT_FOUND = "full", "current_may_be_in_other", "no_debt_line_on_balance", "no_debt", "not_found"
DEBT_BASIS_WORDS = {"total_tag": "итоговая строка отчёта", "sum_of_parts": "сумма долгосрочной и краткосрочной частей из отчёта",
                    "set": "сумма долгосрочной и краткосрочной частей из отчёта", "single_balance_line": "единственная строка долга на балансе, краткосрочной строки нет",
                    "face_lines_sum": "сумма строк долга на лицевой странице баланса"}


def debt_reading(q):
    """(#1372) Что за число стоит в поле debt_total квартала q -- ровно пять случаев, словами. -> {"case", "text", "lines"}.
    Старые файлы (без state / reason / basis.kind) читаются как раньше: число есть -- это «полный долг», отказ -- «не найдено»."""
    c = (q.get("fields") or {}).get("debt_total")
    if not isinstance(c, dict) or "refusal" in c or not num(c.get("value")):
        r = c.get("refusal") if isinstance(c, dict) else None
        state = r.get("state") if isinstance(r, dict) else None
        name = r.get("name") if isinstance(r, dict) else None
        if DEBT_NO_LINE in (state, name):
            return {"case": DEBT_NO_LINE, "lines": [], "text": "на балансе нет строк долга: это не «долга нет», число не выдаётся"}
        return {"case": DEBT_NOT_FOUND, "lines": [], "text": "долг не найден: " + (why(q, "debt_total") or "причина не записана")}
    flags = [x for x in (c.get("current_part_may_be_in_other") or []) if isinstance(x, dict) and x.get("line")]
    if flags:
        names = "; ".join("«%s»" % x["line"] for x in flags)
        label = [x for x in flags if x.get("reason") == "label_says_current_portion_exists"]
        why_ = ("подпись строки «%s» сама говорит, что текущая часть вынесена отдельно, а отдельной строки текущей части на балансе нет" % label[0]["line"]
                if label else "строки краткосрочного долга на балансе нет")
        return {"case": DEBT_OTHER, "lines": [x["line"] for x in flags],
                "text": "долг — только долгосрочная часть; %s; текущая часть могла остаться в прочих обязательствах (%s)" % (why_, names)}
    if c.get("state") == "no_debt" or (c.get("value") == 0 and c.get("state") in (None, "no_debt")):
        return {"case": DEBT_NONE, "lines": [], "text": "долга нет: в отчёте на эту дату долг равен нулю"}
    kind = (c.get("basis") or {}).get("kind")
    return {"case": DEBT_FULL, "lines": [], "text": "полный долг" + ((": " + DEBT_BASIS_WORDS[kind]) if kind in DEBT_BASIS_WORDS else "")}


STI_NO_LINE_STATE = "no_line"
STI_NO_LINE_FLAG = "строки краткосрочных вложений на балансе нет"


def sti_reading(q):
    """(#1410) Что стоит в поле short_term_investments квартала q. -> {"case": "value" | "no_line" | "refused", "value", "why", "accn"}.
    no_line -- лицевая страница баланса отчёта прочитана и строки краткосрочных вложений на ней нет (state=no_line в отказе): это НЕ ноль и НЕ число,
    но и не «не нашли»; чистый долг считается по деньгам с флагом STI_NO_LINE_FLAG. Любой другой отказ (в том числе «строка есть, тег не прочитан»)
    остаётся отказом. Старые файлы без state читаются как отказ."""
    c = (q.get("fields") or {}).get("short_term_investments")
    v = val(q, "short_term_investments")
    if v is not None:
        return {"case": "value", "value": v, "why": None, "accn": accns(q, "short_term_investments")}
    r = c.get("refusal") if isinstance(c, dict) else None
    if isinstance(r, dict) and r.get("state") == STI_NO_LINE_STATE:
        acc = r.get("accn") or (r.get("face_page") or {}).get("accn")
        return {"case": "no_line", "value": None, "why": r.get("reason") or "", "accn": [acc] if acc else []}
    return {"case": "refused", "value": None, "why": why(q, "short_term_investments"), "accn": []}


def pick_file(qdir, ticker, as_of):
    """Самый свежий файл тикера с датой в имени не позже as_of. -> (путь | None, причина | None)."""
    best, newer = None, 0
    for p in glob.glob(os.path.join(qdir, "*.json")):
        m = FILE_RE.match(os.path.basename(p))
        if not m or m.group("t") != ticker:
            continue
        if m.group("d") <= as_of:
            if best is None or m.group("d") > best[0]:
                best = (m.group("d"), p)
        else:
            newer += 1
    if best:
        return best[1], None
    return None, ("нет файла квартальных данных не позже %s" % as_of) + ("; есть только более поздние (%d)" % newer if newer else "")


def load_quarterly(qdir, ticker, as_of):
    """-> (json | None, причина | None). Файл другого тикера внутри -- отказ, не подстановка."""
    path, reason = pick_file(qdir, ticker, as_of)
    if path is None:
        return None, reason
    try:
        with open(path, encoding="utf-8") as fh:
            j = json.load(fh)
    except (OSError, ValueError) as e:
        return None, "файл %s не читается: %s" % (os.path.basename(path), str(e)[:80])
    if not isinstance(j, dict) or j.get("ticker") != ticker:
        return None, "в файле %s другой тикер: %s" % (os.path.basename(path), j.get("ticker") if isinstance(j, dict) else "?")
    j["_file"] = os.path.basename(path)
    return j, None


def grab(qs, f, n):
    """Последние n значений подряд. -> (значения | None, причина | None, [accn])."""
    sel = qs[-n:]
    vals = [val(q, f) for q in sel]
    if len(sel) < n:
        return None, "нет %s: в файле меньше %d кварталов" % (f, n), []
    miss = [q["period_end"] for q, v in zip(sel, vals) if v is None]
    if miss:
        return None, "нет %s за %s (%s)" % (f, ", ".join(miss), why(sel[[q["period_end"] for q in sel].index(miss[0])], f)), []
    acc = sorted({a for q in sel for a in accns(q, f)})
    return vals, None, acc


# ------------------------------------------------------------------ метрики (формулы прототипа)
def metrics(j, price, price_src, sp_10y=None):
    m = {"ticker": j["ticker"], "file": j.get("_file"), "price": None, "notes": [], "why": {}, "sources": {}}
    if price is not None and not pos(price):
        m["why"]["price"] = "цена в файле цен не положительное число"
        price = None
    elif price is not None and not price_src:
        m["why"]["price"] = "у цены нет источника (поле source): число без происхождения не берём"
        price = None
    elif price is None:
        m["why"]["price"] = "нет цены в файле цен"
    if price is not None:
        m["price"] = price
        m["price_source"] = price_src
    if j.get("company_refusal"):
        m["refusal"] = (j["company_refusal"] or {}).get("reason") or "отказ без причины"
        return m
    qs = sorted([q for q in (j.get("quarters") or []) if q.get("period_end")], key=lambda q: q["period_end"])
    if len(qs) < 5:
        m["refusal"] = "меньше 5 кварталов в отчётности"
        return m
    m["last_q"] = qs[-1]["period_end"]
    m["quarters"] = qs
    W = m["why"]

    def put(key, value, reason=None, src=None):
        m[key] = value
        if value is None:
            W[key] = reason or "нет исходных данных"
        elif src:
            m["sources"][key] = src
        return value

    # рост выручки г/г: последний квартал и квартал годом раньше
    rev = [val(q, "revenue") for q in qs]

    def yoy(i):
        if i - 4 < -len(rev):
            return None
        a, b = rev[i], rev[i - 4]
        return (a / b - 1) if (a is not None and b is not None and b > 0) else None
    ysrc = sorted(set(accns(qs[-1], "revenue") + accns(qs[-5], "revenue")))
    put("rev_yoy", yoy(-1), "нет выручки за %s или за %s" % (qs[-1]["period_end"], qs[-5]["period_end"]), ysrc)
    if len(rev) >= 9:
        put("rev_yoy_prev", yoy(-5), "нет выручки за кварталы, нужные для роста годом раньше", sorted(set(accns(qs[-5], "revenue") + accns(qs[-9], "revenue"))))
    else:
        put("rev_yoy_prev", None, "в файле меньше 9 кварталов")
    r4, r4w, r4a = grab(qs, "revenue", 4)
    r4p, r4pw, r4pa = grab(qs[:-4], "revenue", 4) if len(qs) >= 8 else (None, "в файле меньше 8 кварталов", [])
    oi4, oi4w, oi4a = grab(qs, "operating_income", 4)
    oi4p, oi4pw, oi4pa = grab(qs[:-4], "operating_income", 4) if len(qs) >= 8 else (None, "в файле меньше 8 кварталов", [])
    put("rev_ttm", sum(r4) if r4 else None, r4w, r4a)
    # (#1537) Ключи rev_ttm, rev_ttm_prev, oi_growth убраны: сами числа в карточке и таблицах не печатаются (рост несут rev_growth_ttm, маржу -- opm_*).
    # oi_ttm печатается как «операционная прибыль через 2 года» (oi2) и питает cap_oi, ev_oi, множители и проекцию: пометка идёт туда же.
    m["mixed"], m["unverified"], m["partial"] = flag_maps(qs)       # (#1556, #1577) один реестр FLAG_INPUTS / FLAG_DEPS для всех видов пометок
    put("rev_ttm_prev", sum(r4p) if r4p else None, r4pw, r4pa)
    put("rev_growth_ttm", (sum(r4) / sum(r4p) - 1) if (r4 and r4p and sum(r4p) > 0) else None,
        r4w or r4pw or "выручка за предыдущие 4 квартала не положительна", sorted(set(r4a + r4pa)))
    put("oi_ttm", sum(oi4) if oi4 else None, oi4w, oi4a)
    put("opm_ttm", (sum(oi4) / sum(r4)) if (oi4 and r4 and sum(r4) > 0) else None, oi4w or r4w or "выручка за 4 квартала не положительна", sorted(set(oi4a + r4a)))
    put("opm_ttm_prev", (sum(oi4p) / sum(r4p)) if (oi4p and r4p and sum(r4p) > 0) else None, oi4pw or r4pw or "выручка за предыдущие 4 квартала не положительна", sorted(set(oi4pa + r4pa)))
    if m["oi_ttm"] is not None and oi4p:
        base = sum(oi4p)
        put("oi_growth", (m["oi_ttm"] / base - 1) if base > 0 else None, "операционная прибыль за предыдущие 4 квартала не положительна: рост не определён", sorted(set(oi4a + oi4pa)))
    else:
        put("oi_growth", None, oi4w or oi4pw or "нет операционной прибыли за 4 + 4 квартала")
    oq, rq = val(qs[-1], "operating_income"), val(qs[-1], "revenue")
    put("opm_q", (oq / rq) if (oq is not None and rq) else None, "нет операционной прибыли или выручки последнего квартала")
    e4, e4w, e4a = grab(qs, "eps_diluted", 4)
    e4p, e4pw, e4pa = grab(qs[:-4], "eps_diluted", 4) if len(qs) >= 8 else (None, "в файле меньше 8 кварталов", [])
    put("eps_ttm", sum(e4) if e4 else None, e4w, e4a)
    put("eps_ttm_prev", sum(e4p) if e4p else None, e4pw, e4pa)
    put("eps_growth", (m["eps_ttm"] / m["eps_ttm_prev"] - 1) if (e4 and e4p and m["eps_ttm_prev"] > 0) else None,
        "нет прибыли на акцию за 4 + 4 квартала или база не положительна", sorted(set(e4a + e4pa)))
    eq = val(qs[-1], "eps_diluted")
    put("eps_run", eq * 4 if eq is not None else None, "нет прибыли на акцию последнего квартала: " + why(qs[-1], "eps_diluted"), accns(qs[-1], "eps_diluted"))
    ni4, ni4w, ni4a = grab(qs, "net_income", 4)
    ocf4, ocf4w, ocf4a = grab(qs, "ocf", 4)
    cx4, cx4w, cx4a = grab(qs, "capex", 4)
    put("ni_ttm", sum(ni4) if ni4 else None, ni4w, ni4a)
    put("fcf_ttm", (sum(ocf4) - sum(abs(x) for x in cx4)) if (ocf4 and cx4) else None, ocf4w or cx4w, sorted(set(ocf4a + cx4a)))
    put("fcf_to_ni", (m["fcf_ttm"] / m["ni_ttm"]) if (m["fcf_ttm"] is not None and ni4 and m["ni_ttm"] > 0) else None,
        "нет свободных денег или чистой прибыли за 4 квартала" if (m["fcf_ttm"] is None or not ni4) else "чистая прибыль за 4 квартала не положительна",
        sorted(set(ocf4a + cx4a + ni4a)))
    put("capex_to_ocf", (sum(abs(x) for x in cx4) / sum(ocf4)) if (ocf4 and cx4 and sum(ocf4) > 0) else None,
        ocf4w or cx4w or "операционный денежный поток не положителен", sorted(set(ocf4a + cx4a)))

    # срок оплаты (дни)
    def dso(q):
        a, r = val(q, "receivables"), val(q, "revenue")
        return a / r * 91 if (a is not None and r) else None
    put("dso", dso(qs[-1]), "нет дебиторской задолженности или выручки последнего квартала", sorted(set(accns(qs[-1], "receivables") + accns(qs[-1], "revenue"))))
    put("dso_prev", dso(qs[-5]), "нет дебиторской задолженности или выручки квартала годом раньше", sorted(set(accns(qs[-5], "receivables") + accns(qs[-5], "revenue"))))
    # искажение прибыли статьями вне основной деятельности
    m["ni_to_oi"] = None
    if ni4 and oi4 and sum(oi4) > 0:
        m["ni_to_oi"] = sum(ni4) / sum(oi4)
        if m["ni_to_oi"] > 1.0 or m["ni_to_oi"] < 0.55:
            m["notes"].append("прибыль по отчёту заметно отличается от операционной (%.0f %%): возможны разовые статьи" % (100 * m["ni_to_oi"]) + mark_text(m, ("ni_to_oi",)))
    # число акций и капитализация. Число акций -- последнее известное «разводнённое среднее»: это не акции на дату цены.
    sh, sh_i = None, None
    for i in range(len(qs) - 1, -1, -1):
        sh = val(qs[i], "shares_diluted")
        if sh:
            sh_i = i
            break
    put("shares", sh, "нет числа разводнённых акций ни в одном квартале", accns(qs[sh_i], "shares_diluted") if sh_i is not None else None)
    m["shares_q"] = qs[sh_i]["period_end"] if sh_i is not None else None
    if sh_i is not None and sh_i != len(qs) - 1:
        m["notes"].append("число акций взято за %s, а не за последний квартал" % m["shares_q"])
    # изменение разводнённого числа акций за год: последний квартал с данными к кварталу годом раньше
    if sh_i is not None and sh_i - 4 >= 0:
        sh0 = val(qs[sh_i - 4], "shares_diluted")
        put("shares_yoy", (sh / sh0 - 1) if sh0 else None, "нет числа акций за %s (год до %s)" % (qs[sh_i - 4]["period_end"], m["shares_q"]),
            sorted(set(accns(qs[sh_i], "shares_diluted") + accns(qs[sh_i - 4], "shares_diluted"))))
    else:
        put("shares_yoy", None, "нет числа акций или квартала годом раньше")
    if price is not None and sh:
        m["cap"] = price * sh
        m["sources"]["cap"] = ["цена: " + price_src] + m["sources"].get("shares", [])
    else:
        put("cap", None, "нет цены" if price is None else W.get("shares", "нет числа акций"))
        if price is None:
            W["cap"] = "нет цены: " + W.get("price", "")
    # ОТЛИЧИЕ ОТ ПРОТОТИПА: прототип считал отсутствующие краткосрочные вложения нулём (cash + (sti or 0)).
    # Здесь net_debt определён только когда есть и деньги, и вложения, и долг.
    cash, sti, debt = val(qs[-1], "cash"), val(qs[-1], "short_term_investments"), val(qs[-1], "debt_total")
    sr = sti_reading(qs[-1])
    # (#1410) строки вложений на балансе нет (state=no_line): вложения в формуле отсутствуют, а не равны нулю "молча" -- чистый долг по деньгам, флаг рядом
    m["sti_no_line"] = sr["case"] == "no_line"
    m["net_debt_flag"] = STI_NO_LINE_FLAG if m["sti_no_line"] else None
    nd_ok = cash is not None and (sti is not None or m["sti_no_line"]) and debt is not None
    dr = debt_reading(qs[-1])
    m["debt_reading"] = dr
    nd_why = "нет " + ", ".join(n for n, v in (("денег", cash), ("краткосрочных вложений", None if m["sti_no_line"] else sti), ("долга", debt)) if v is None) + " в последнем квартале"
    if dr["case"] == DEBT_NO_LINE:
        # (#1372) нет строк долга на балансе: ноль в расчёт молча НЕ подставляется; множитель с долгом не считается, сравнение идёт «без долга», и это написано
        others = [n for n, v in (("денег", cash), ("краткосрочных вложений", None if m["sti_no_line"] else sti)) if v is None]
        nd_why = "на балансе нет строк долга, считаю без долга" + ("; также нет " + ", ".join(others) + " в последнем квартале" if others else "")
        m["notes"].append("на балансе нет строк долга, считаю без долга: число долга не выдано и нулём не заменено (%s)" % m["last_q"])
    elif dr["case"] == DEBT_OTHER:
        m["notes"].append("долг: текущая часть могла остаться в прочих обязательствах (%s)" % "; ".join("«%s»" % x for x in dr["lines"]))
    liquid = None if not nd_ok else (cash if m["sti_no_line"] else cash + sti)     # no_line: на балансе строки нет, слагаемого нет (не «ноль вложений»)
    put("net_debt", (debt - liquid) if nd_ok else None, nd_why,
        sorted(set(accns(qs[-1], "cash") + (sr["accn"] if m["sti_no_line"] else accns(qs[-1], "short_term_investments")) + accns(qs[-1], "debt_total"))))
    if m["sti_no_line"] and nd_ok:
        m["notes"].append("%s: чистый долг = долг − деньги (%s)" % (STI_NO_LINE_FLAG, m["last_q"]))
    # множители
    pe_src = ["цена: %s" % price_src] + m["sources"].get("eps_ttm", [])
    put("pe_ttm", (price / m["eps_ttm"]) if (price and m["eps_ttm"] and m["eps_ttm"] > 0) else None,
        "нет цены" if not price else (W.get("eps_ttm") or "прибыль на акцию за 4 квартала не положительна"), pe_src)
    put("pe_run", (price / m["eps_run"]) if (price and m["eps_run"] and m["eps_run"] > 0) else None,
        "нет цены" if not price else (W.get("eps_run") or "прибыль на акцию последнего квартала не положительна"))
    put("cap_oi", (m["cap"] / m["oi_ttm"]) if (m["cap"] and m["oi_ttm"] and m["oi_ttm"] > 0) else None,
        W.get("cap") if not m["cap"] else (W.get("oi_ttm") or "операционная прибыль за 4 квартала не положительна"),
        m["sources"].get("cap", []) + m["sources"].get("oi_ttm", []))
    oi_run = oq * 4 if oq is not None else None
    # цена с учётом долга: (капитализация + чистый долг) / операционная прибыль. Нет любого слагаемого -- не определена, не ноль.
    ev = (m["cap"] + m["net_debt"]) if (m["cap"] and m["net_debt"] is not None) else None
    put("ev", ev, W.get("cap") if not m["cap"] else ("нет чистого долга: " + W.get("net_debt", "причина не записана")),
        m["sources"].get("cap", []) + m["sources"].get("net_debt", []))
    put("ev_oi", (ev / m["oi_ttm"]) if (ev is not None and ev > 0 and m["oi_ttm"] and m["oi_ttm"] > 0) else None,
        W.get("ev") if ev is None else ("стоимость предприятия (капитализация + чистый долг) не положительна" if ev <= 0 else (W.get("oi_ttm") or "операционная прибыль за 4 квартала не положительна")),
        m["sources"].get("ev", []) + m["sources"].get("oi_ttm", []))
    put("cap_oi_run", (m["cap"] / oi_run) if (m["cap"] and oi_run and oi_run > 0) else None, "нет капитализации или операционная прибыль квартала не положительна")
    put("fcf_to_cap", (m["fcf_ttm"] / m["cap"]) if (m["fcf_ttm"] is not None and m["cap"]) else None,
        W.get("fcf_ttm") if m["fcf_ttm"] is None else W.get("cap", "нет капитализации"),
        sorted(set(m["sources"].get("fcf_ttm", []) + m["sources"].get("cap", []))))
    # НЕ условие отбора: прибыль слабо подтверждена деньгами
    r = m["fcf_to_ni"]
    m["cash_weak"] = None if r is None else (r < FCF_NI_MIN)
    if r is not None and r < FCF_NI_MIN:
        m["notes"].append("прибыль слабо подтверждена деньгами: %s" % f(r, 1, True) + mark_text(m, ("fcf_to_ni",)))
    # вне ядра: нет операционной прибыли за 4 квартала
    profit_ok = (m["eps_ttm"] is not None and m["eps_ttm"] > 0) or (m["ni_ttm"] is not None and m["ni_ttm"] > 0)
    loss = (m["oi_ttm"] is not None and m["oi_ttm"] <= 0) or (m["ni_ttm"] is not None and m["ni_ttm"] <= 0)
    m["core"] = bool(profit_ok and not loss)
    m["core_state"] = "да" if m["core"] else ("нет" if loss else "нет данных")
    m["loss"] = bool(loss)
    if loss:
        m["notes"].append("вне ядра: убыток за 4 квартала" + mark_text(m, ("loss",), need_all=False))
    elif not profit_ok:
        m["notes"].append("вне ядра: нет данных о прибыли за 4 квартала")
    if m["core"] and m["oi_ttm"] is None:
        m["notes"].append("операционная прибыль в отчётности не найдена")
    if m["opm_ttm"] is not None and abs(m["opm_ttm"]) > 1.0:
        m["notes"].append("данные о выручке или прибыли требуют проверки" + mark_text(m, ("opm_ttm",)))
    # что заложено в цене: какой прибыли на акцию соответствует цена при среднем множителе S&P 500 за 10 лет
    set_implied(m, sp_10y)
    return m


def set_implied(m, sp_10y):
    W = m["why"]
    price = m.get("price")
    if not sp_10y:
        m["implied_eps"] = None
        W["implied_eps"] = "нет множителя S&P 500 за 10 лет с источником"
    elif not price:
        m["implied_eps"] = None
        W["implied_eps"] = W.get("price", "нет цены")
    else:
        m["implied_eps"] = price / sp_10y
    e = m.get("eps_ttm")
    ok = bool(m.get("implied_eps") and e and e > 0)
    m["implied_vs_ttm"] = (m["implied_eps"] / e - 1) if ok else None
    if not ok:
        W["implied_vs_ttm"] = W.get("implied_eps") or W.get("eps_ttm") or "прибыль на акцию за 4 квартала не положительна"


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


# ------------------------------------------------------------------ конкуренты, отбор
def peer_drop_reason(pm, file_reason=None, key="cap_oi"):
    """Почему конкурент не вошёл в медиану показателя key (cap_oi или ev_oi); None -- вошёл."""
    if pm is None:
        return "нет файла: %s" % (file_reason or "квартальных данных нет")
    if pm.get("refusal"):
        return "нет файла: в нём отказ (%s)" % pm["refusal"]
    if pm.get(key) is not None:
        return None
    if pm.get("loss"):
        return "убыток за 4 квартала"
    if pm.get("oi_ttm") is None:
        return "нет операционной прибыли: " + pm["why"].get("oi_ttm", "")
    if pm.get("price") is None:
        return "нет цены: " + pm["why"].get("price", "")
    if pm.get("shares") is None:
        return "нет числа акций: " + pm["why"].get("shares", "")
    if key == "ev_oi" and pm.get("cap_oi") is not None:
        return "нет цены с учётом долга: " + pm["why"].get("ev_oi", "")
    return "операционная прибыль не положительна или нет данных: " + pm["why"].get(key, "")


def split_peers(names, peer_ms, peer_missing, key):
    used, dropped = [], []
    for p in names:
        r = peer_drop_reason(peer_ms.get(p), peer_missing.get(p), key)
        (dropped if r else used).append({"ticker": p, "reason": r} if r else p)
    return used, dropped


def attach_peers(m, peer_ms, peer_missing, source):
    """peer_ms: {тикер: метрики}; peer_missing: {тикер: причина отсутствия файла}. Пишет в m базис, выборку и медианы.

    Базис один на компанию и всех её конкурентов. «С долгом» -- если ev_oi есть у компании и минимум у двух конкурентов;
    иначе «без долга» (cap_oi) с причиной. Все медианы (цена, рост, маржа, цена к прибыли) -- по одной выборке `used`."""
    t = m["ticker"]
    names = [p for p in list(peer_ms) + list(peer_missing) if p != t]
    ev_used, ev_dropped = split_peers(names, peer_ms, peer_missing, "ev_oi")
    if m.get("ev_oi") is not None and len(ev_used) >= 2:
        basis, key, used, dropped, own = BASIS_DEBT, "ev_oi", ev_used, ev_dropped, m["ev_oi"]
        m["basis_note"] = None
    else:
        used, dropped = split_peers(names, peer_ms, peer_missing, "cap_oi")
        basis, key, own = BASIS_NODEBT, "cap_oi", m.get("cap_oi")
        if m.get("ev_oi") is None:
            why_nodebt = "у компании нет цены с учётом долга: %s" % (m["why"].get("ev_oi") or "причина не записана")
        else:
            why_nodebt = "цена с учётом долга есть у %d конкурентов из %d, нужно минимум два" % (len(ev_used), len(names))
        m["basis_note"] = "сравнение без учёта долга: " + why_nodebt
    m["basis"] = basis
    m["basis_key"] = key
    m["own_mult"] = own
    m["peer_names"] = used
    m["peer_dropped"] = dropped
    m["peer_source"] = source
    m["peer_mult"] = med([peer_ms[p].get(key) for p in used])
    m["peer_cap_oi"] = med([peer_ms[p].get("cap_oi") for p in used])
    m["peer_ev_oi"] = med([peer_ms[p].get("ev_oi") for p in used]) if key == "ev_oi" else None
    # медианы роста, маржи и цены к прибыли -- по ТОЙ ЖЕ выборке used; у кого нет значения, тот назван
    m["peer_growth"] = med([peer_ms[p].get("rev_yoy") for p in used])
    m["peer_margin"] = med([peer_ms[p].get("opm_ttm") for p in used])
    m["peer_pe"] = med([peer_ms[p].get("pe_ttm") for p in used])
    m["peer_median_missing"] = {
        k: [p for p in used if peer_ms[p].get(src) is None]
        for k, src in (("peer_growth", "rev_yoy"), ("peer_margin", "opm_ttm"), ("peer_pe", "pe_ttm"))}
    m["peer_count_in_calc"] = len(used)
    m["disc_peer"] = (own / m["peer_mult"] - 1) if (own and m["peer_mult"]) else None
    # (#1537, #1556) Пометки (состав / база не проверена) доходят до множителей и медиан: число помечено, если помечен хоть один участник
    # (своё oi_ttm или любой конкурент в выборке, давший значение). Оба вида пометок -- одним проходом по MARK_KINDS.
    for dname, label in MARK_KINDS:
        def own_has(k, dn=dname):
            return bool((m.get(dn) or {}).get(k))

        def peer_mx(src, only_valued=True, dn=dname):
            return any(((peer_ms[p].get(dn) or {}).get(src)) and (not only_valued or peer_ms[p].get(src) is not None) for p in used)
        own_mx = own_has(key)
        pm_mult = peer_mx(key)
        pmx = {"own_mult": own_mx, "peer_mult": pm_mult, "disc_peer": own_mx or pm_mult, "cheaper_than_all": own_mx or peer_mx(key, False),
               "peer_growth": peer_mx("rev_yoy"), "peer_margin": peer_mx("opm_ttm"), "peer_cap_oi": peer_mx("cap_oi"),
               "peer_ev_oi": peer_mx("ev_oi") and key == "ev_oi", "peer_pe": peer_mx("pe_ttm"),
               "proj_own": own_mx or own_has("proj_oi2"), "proj_peer": pm_mult or own_has("proj_oi2")}
        for k in pmx:
            m.setdefault(dname, {}).pop(k, None)     # повторный вызов attach_peers не оставляет пометок от прежней выборки, кроме proj_oi2-зависимых ниже
        m[dname].update({k: label for k, hit in pmx.items() if hit})
    if m.get("disc_peer") is None:
        m["why"]["disc_peer"] = ((m["why"].get(key) or m["why"].get("cap_oi") or "нет показателя цены") if not own else
                                 ("нет конкурентов в расчёте: " + ("; ".join("%s: %s" % (d["ticker"], d["reason"]) for d in dropped) or "список конкурентов пуст")))
    if len(used) < 2:
        m["notes"].append("в расчёте меньше двух конкурентов (%d): «дешевле каждого» не определено" % len(used))
    # «дешевле каждого конкурента»: показатель на базисе меньше минимального среди конкурентов в расчёте
    if not own:
        m["cheaper_than_all"] = None
        m["why"]["cheaper_than_all"] = m["why"].get("disc_peer", "нет показателя цены")
    elif len(used) < 2:
        m["cheaper_than_all"] = None
        m["why"]["cheaper_than_all"] = "не определено: в расчёте меньше двух конкурентов (%d)" % len(used)
    else:
        m["cheaper_than_all"] = own < min(peer_ms[p][key] for p in used)
    m["selection"] = select(m)


def tri(x):
    return "да" if x is True else ("нет" if x is False else "нет данных")


COND_NAMES = (("profitable", "прибыльная (в ядре)"),
              ("rev_growth", "выручка за 4 квартала выросла не меньше чем на 10 % к предыдущим 4 кварталам"),
              ("margin_drop_ok", "операционная маржа за 4 квартала упала не больше чем на 1,0 п.п."),
              ("fcf_positive", "свободные деньги за 4 квартала больше нуля"),
              ("cheaper_20", "показатель цены минимум на 20 % ниже медианы конкурентов"))


def margin_delta(m):
    """Изменение операционной маржи за 4 квартала к предыдущим 4 кварталам, доли (−0,01 = −1,0 п.п.); None -- нет данных."""
    if m.get("opm_ttm") is None or m.get("opm_ttm_prev") is None:
        return None
    return m["opm_ttm"] - m["opm_ttm_prev"]


def select(m):
    """Правило отбора: пять условий, каждое да / нет / None (нет данных). Итог: проходит / не проходит / не определено."""
    if m.get("refusal"):
        return {"result": "не определено (нет данных: %s)" % m["refusal"], "conditions": {}, "missing": [m["refusal"]]}
    W = m["why"]
    c = {}
    c["profitable"] = True if m["core_state"] == "да" else (False if m["core_state"] == "нет" else None)
    c["rev_growth"] = (m["rev_growth_ttm"] >= REV_GROWTH_MIN - TOL) if m.get("rev_growth_ttm") is not None else None
    d = margin_delta(m)
    c["margin_drop_ok"] = (d >= -MARGIN_DROP_MAX - TOL) if d is not None else None
    c["fcf_positive"] = (m["fcf_ttm"] > 0) if m.get("fcf_ttm") is not None else None
    c["cheaper_20"] = (m["disc_peer"] <= DISC_MAX + TOL) if m.get("disc_peer") is not None else None
    reasons = {
        "profitable": W.get("eps_ttm") or "нет данных о прибыли за 4 квартала",
        "rev_growth": W.get("rev_growth_ttm"),
        "margin_drop_ok": W.get("opm_ttm") or W.get("opm_ttm_prev"),
        "fcf_positive": W.get("fcf_ttm"),
        "cheaper_20": W.get("disc_peer"),
    }
    missing = ["%s: %s" % (k, reasons[k]) for k, v in c.items() if v is None]
    failed = [k for k, v in c.items() if v is False]
    if failed:
        result = "не проходит"
    elif missing:
        result = "не определено (нет данных: %s)" % "; ".join(missing)
    else:
        result = "проходит"
    return {"result": result, "conditions": c, "missing": missing, "failed": failed}


def group_of(m):
    if m.get("refusal"):
        return 3
    if m["selection"]["result"] == "проходит":
        return 0
    return 1 if m.get("core") else 2


def sort_key(m):
    d = m.get("disc_peer")
    return (group_of(m), d if d is not None else 9, m["ticker"])


# ------------------------------------------------------------------ формат
def f(x, n=1, pct=False, plus=False, why_=None):
    if x is None:
        return "нет данных" + (": " + why_ if why_ else "")
    if pct:
        x = x * 100
    s = ("%+." + str(n) + "f" if plus else "%." + str(n) + "f") % x
    s = s.replace(".", ",").replace("-", "−")
    return s + (" %" if pct else "")


def fm(x):
    """Деньги, млн USD с пробелом тысяч."""
    if x is None:
        return "нет данных"
    return ("{:,.0f}".format(x / 1e6)).replace(",", " ").replace("-", "−")


def cell(s):
    return str(s).replace("|", "/").replace("\n", " ")


def why_of(m, k):
    return m["why"].get(k) or "причина не записана"


def mark_text(m, keys, need_all=True):
    """(#1524, #1556) Пометки рядом с числом: «кварталы в разном составе» и/или «состав периодов не проверен»; пусто, если числа нет (отказ не метится).
    need_all=True: число определено только когда есть ВСЕ keys (сравнение двух чисел); False: метятся непустые из keys (условие с несколькими входами)."""
    live = [k for k in keys if m.get(k) is not None or k.startswith("proj_")]
    if not live or (need_all and len(live) != len(keys)):
        return ""
    return "".join(" ⚑ " + label for dname, label in MARK_KINDS if any((m.get(dname) or {}).get(k) for k in live))


MARK_KINDS = (("mixed", MIXED_COMPOSITION), ("unverified", UNVERIFIED_BASIS), ("partial", PARTIAL_REVENUE))


def mx(m, *keys):
    """Пометка рядом с числом, если хоть одно из keys посчитано из кварталов разного состава или с непроверенной базой."""
    return mark_text(m, keys)


def mx_any(m, *keys):
    """То же для условия с несколькими входами: метится, если помечен хоть один вход, у которого есть значение."""
    return mark_text(m, keys, need_all=False)


def fw(m, k, n=1, pct=False, plus=False):
    return f(m.get(k), n, pct, plus, why_of(m, k) if m.get(k) is None else None) + (mx(m, k) if m.get(k) is not None else "")


def fw0(m, k, n=1, pct=False, plus=False):
    """f() без причины отказа, с пометкой состава (#1524): для сводной таблицы, где причина в отдельной колонке."""
    return f(m.get(k), n, pct, plus) + (mx(m, k) if m.get(k) is not None else "")


# ------------------------------------------------------------------ карточка
ROW_FLAG_FIELDS = RV + OI + EPS + OCF + CX       # поля, числа которых печатаются в строке таблицы «квартал до»


def quarter_rows(m):
    qs = m["quarters"]
    rows = []
    for i in range(max(0, len(qs) - 8), len(qs)):
        q = qs[i]
        rv, oi, ni = val(q, "revenue"), val(q, "operating_income"), val(q, "net_income")
        ocf, cx = val(q, "ocf"), val(q, "capex")
        prev = val(qs[i - 4], "revenue") if i - 4 >= 0 else None
        ar = val(q, "receivables")
        # (#1556) пометка строки: число строки посчитано из ячейки квартала с basis_mismatch / basis_unverified, либо рост г/г сравнивает разные базы
        cells = [c for c in (_fcell(q, fld) for fld in ROW_FLAG_FIELDS) if c is not None]
        hit_mx = any(c.get("basis_mismatch") for c in cells) or (i - 4 >= 0 and pair_mixed(q, qs[i - 4], "revenue"))
        hit_un = any(c.get("basis_unverified") for c in cells) or (i - 4 >= 0 and unverified_composition([qs[i - 4]], RV))
        hit_pt = any(c.get("revenue_partial") for c in cells) or (i - 4 >= 0 and partial_revenue([qs[i - 4]], RV))      # (#1577)
        rows.append({"mark": ("".join(" ⚑ " + label for label, hit in ((MIXED_COMPOSITION, hit_mx), (UNVERIFIED_BASIS, hit_un), (PARTIAL_REVENUE, hit_pt)) if hit)),
            "q": q["period_end"], "rev": rv,
            "yoy": (rv / prev - 1) if (rv is not None and prev) else None,
            "oi": oi, "opm": (oi / rv) if (oi is not None and rv) else None,
            "eps": val(q, "eps_diluted"),
            "fcf": (ocf - abs(cx)) if (ocf is not None and cx is not None) else None,
            "dso": (ar / rv * 91) if (ar is not None and rv) else None,
            "sh": val(q, "shares_diluted"), "ni": ni})
    return rows


def what_is_seen(m):
    """Строки «что видно», собранные по правилам из чисел. Нет числа -- «нет данных: причина»."""
    L = []
    a, b = m.get("rev_yoy"), m.get("rev_yoy_prev")
    if a is None or b is None:
        L.append("Рост выручки: нет данных: %s" % (why_of(m, "rev_yoy") if a is None else why_of(m, "rev_yoy_prev")))
    else:
        word = "ускоряется" if a > b else ("замедляется" if a < b else "не меняется")
        L.append("Рост выручки %s: %s г/г в последнем квартале против %s год назад.%s" % (word, f(a, 1, True, True), f(b, 1, True, True), mx(m, "rev_yoy", "rev_yoy_prev")))
    a, b = m.get("opm_ttm"), m.get("opm_ttm_prev")
    if a is None or b is None:
        L.append("Маржа: нет данных: %s" % (why_of(m, "opm_ttm") if a is None else why_of(m, "opm_ttm_prev")))
    else:
        d = (a - b) * 100
        word = "выросла" if d > 0 else ("упала" if d < 0 else "не изменилась")
        L.append("Операционная маржа за 4 квартала %s%s: %s против %s годом раньше.%s" % (
            word, (" на %s п.п." % f(abs(d), 1)) if d else "", f(a, 1, True), f(b, 1, True), mx(m, "opm_ttm", "opm_ttm_prev")))
    s = m.get("shares_yoy")
    if s is None:
        L.append("Число акций: нет данных: %s" % why_of(m, "shares_yoy"))
    else:
        word = "меньше" if s < 0 else ("больше" if s > 0 else "прежнее")
        L.append("Акций стало %s%s за год." % (word, (" на %s" % f(abs(s), 1, True)) if s else ""))
    fc, ni = m.get("fcf_ttm"), m.get("ni_ttm")
    if fc is None or ni is None:
        L.append("Свободные деньги и чистая прибыль: нет данных: %s" % (why_of(m, "fcf_ttm") if fc is None else why_of(m, "ni_ttm")))
    else:
        word = "больше" if fc > ni else ("меньше" if fc < ni else "ровно столько же, сколько")
        L.append("Свободные деньги за 4 квартала %s чистой прибыли (%s и %s млн USD).%s" % (word, fm(fc), fm(ni), mx(m, "fcf_ttm", "ni_ttm")))
    return L


def scenarios(m):
    """Таблица «что если» (не прогноз) на том же базисе, что и сравнение с конкурентами.
    «С долгом»: цена акции = (множитель × операционная прибыль − чистый долг) ÷ число акций; «без долга»: множитель × прибыль ÷ акции."""
    own = m.get("own_mult")
    if own is None:
        return None, "нет данных: нет показателя цены на базисе сравнения (%s)" % why_of(m, "disc_peer" if m.get("basis") else "cap_oi")
    if not m.get("price"):
        return None, "нет данных: нет цены"
    nd = m["net_debt"] if m.get("basis") == BASIS_DEBT else 0.0
    rows = []
    for label, k in OI_PATHS:
        oi2 = m["oi_ttm"] * k
        own_p = (own * oi2 - nd) / m["shares"]
        peer = ((m["peer_mult"] * oi2 - nd) / m["shares"]) if m.get("peer_mult") else None
        rows.append({"path": label, "oi2": oi2, "own": own_p, "own_pct": own_p / m["price"] - 1,
                     "peer": peer, "peer_pct": (peer / m["price"] - 1) if peer is not None else None})
    return rows, None


def milestones(m):
    W = m["why"]
    L = []
    L.append("Выручка за 4 квартала — рост к предыдущим 4 кварталам не ниже %s (порог отбора); сейчас %s; последний квартал г/г: %s." % (
        f(REV_GROWTH_MIN, 1, True), fw(m, "rev_growth_ttm", 1, True, True), fw(m, "rev_yoy", 1, True, True)))
    d = margin_delta(m)
    L.append("Операционная маржа за 4 квартала — упала не больше чем на %s п.п. к предыдущим 4 кварталам; сейчас изменение %s п.п. (маржа %s)." % (
        f(MARGIN_DROP_MAX * 100, 1), f(d * 100, 1, False, True) if d is not None else "нет данных: " + (W.get("opm_ttm") or W.get("opm_ttm_prev") or "причина не записана"),
        fw(m, "opm_ttm", 1, True)))
    fc = m.get("fcf_ttm")
    if fc is None:
        L.append("Свободные деньги за 4 квартала — больше нуля: нет данных: %s" % W.get("fcf_ttm", "причина не записана"))
    elif fc > 0:
        L.append("Свободные деньги за 4 квартала — оставаться больше нуля; сейчас %s млн USD.%s" % (fm(fc), mx(m, "fcf_ttm")))
    else:
        L.append("Свободные деньги за 4 квартала — выйти выше нуля; сейчас %s млн USD.%s" % (fm(fc), mx(m, "fcf_ttm")))
    r = m.get("fcf_to_ni")
    if r is None:
        L.append("Свободные деньги к чистой прибыли — нет данных: %s" % W.get("fcf_to_ni", "причина не записана"))
    elif r >= FCF_NI_MIN:
        L.append("Свободные деньги — не ниже %s чистой прибыли; сейчас %s.%s" % (f(FCF_NI_MIN, 0, True), f(r, 1, True), mx(m, "fcf_to_ni")))
    else:
        L.append("Свободные деньги — выйти выше %s чистой прибыли; сейчас %s.%s" % (f(FCF_NI_MIN, 0, True), f(r, 1, True), mx(m, "fcf_to_ni")))
    L.append("Срок оплаты — не выше %s дн. (текущий).%s" % (f(m["dso"], 0), mx(m, "dso")) if m.get("dso") is not None
             else "Срок оплаты — нет данных: %s" % W.get("dso", "причина не записана"))
    L.append("Число акций — не растёт (за год сейчас: %s)." % fw(m, "shares_yoy", 1, True, True) if m.get("shares_yoy") is not None
             else "Число акций — нет данных: %s" % W.get("shares_yoy", "причина не записана"))
    L.append("Дата следующего отчёта: в данных нет.")
    return L


def sec_docs(m):
    out = set()
    for q in m.get("quarters") or []:
        for k in (q.get("fields") or {}):
            out.update(accns(q, k))
    return sorted(out)


def cond_lines(m):
    """[(название, «да / нет / нет данных» + числа)] по пяти условиям; числа с одним знаком после запятой."""
    c = m["selection"]["conditions"]
    W = m["why"]
    d = margin_delta(m)
    basis = m.get("basis")
    num_ = {
        "profitable": (("чистая прибыль за 4 квартала %s млн USD" % fm(m.get("ni_ttm"))) if m.get("ni_ttm") is not None else "чистая прибыль: " + why_of(m, "ni_ttm"))
        + mx_any(m, "core"),
        "rev_growth": ("рост за 4 квартала %s; рядом, не в правиле: последний квартал г/г %s" % (fw(m, "rev_growth_ttm", 1, True, True), fw(m, "rev_yoy", 1, True, True)))
        if m.get("rev_growth_ttm") is not None else "%s; рядом, не в правиле: последний квартал г/г %s" % (why_of(m, "rev_growth_ttm"), fw(m, "rev_yoy", 1, True, True)),
        "margin_drop_ok": ("изменение %s п.п.: %s → %s%s" % (f(d * 100, 1, False, True), f(m["opm_ttm_prev"], 1, True), f(m["opm_ttm"], 1, True), mx(m, "opm_ttm", "opm_ttm_prev")))
        if d is not None else (W.get("opm_ttm") or W.get("opm_ttm_prev") or "причина не записана"),
        "fcf_positive": (("свободные деньги за 4 квартала %s млн USD" % fm(m["fcf_ttm"])) if m.get("fcf_ttm") is not None else why_of(m, "fcf_ttm")) + mx(m, "fcf_ttm"),
        "cheaper_20": ("разница %s; базис «%s»: у компании %s, медиана конкурентов %s" % (
            f(m["disc_peer"], 1, True, True) + mx(m, "disc_peer"), basis, f(m["own_mult"]) + mx(m, "own_mult"), f(m["peer_mult"]) + mx(m, "peer_mult"))) if m.get("disc_peer") is not None
        else why_of(m, "disc_peer") + ((" (базис «%s»)" % basis) if basis else ""),
    }
    return [(name, "%s (%s)" % (tri(c.get(k)), num_[k])) for k, name in COND_NAMES]


def card(m, as_of, peers_in, sp):
    t = m["ticker"]
    L = ["# %s — карточка на %s" % (t, as_of), ""]
    if m.get("refusal"):
        L += ["**Нет данных: %s**" % m["refusal"], ""]
        for h in SECTIONS:
            L += [h, "", "нет данных: %s" % m["refusal"], ""]
        L += ["### Предупреждения", "", "- %s" % m["refusal"], "", "### Документы SEC", "", "нет данных: %s" % m["refusal"], ""]
        return "\n".join(L)
    L += ["Отбор: **%s**." % m["selection"]["result"], ""]
    for w in [n for n in m["notes"] if n.startswith("прибыль слабо подтверждена деньгами")]:
        L += ["**ПРЕДУПРЕЖДЕНИЕ: %s** (не условие отбора).\n" % w]
    L += ["Условия отбора (пороги сравниваются по неокруглённым числам):", ""]
    L += ["- %s: %s" % (name, line) for name, line in cond_lines(m)]
    L.append("")
    # 1
    L += [SECTIONS[0], "",
          "| Квартал до | Выручка, млн USD | Рост г/г | Операционная прибыль, млн USD | Маржа | Прибыль на акцию, USD | Свободные деньги, млн USD | Срок оплаты, дн. | Число акций, млн |",
          "|" + "---|" * 9]
    for r in quarter_rows(m):
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["q"] + r["mark"], fm(r["rev"]), f(r["yoy"], 1, True, True), fm(r["oi"]), f(r["opm"], 1, True), f(r["eps"], 2),
            fm(r["fcf"]), f(r["dso"], 0), fm(r["sh"])))
    L += ["", "Что видно:"] + ["- " + s for s in what_is_seen(m)] + [""]
    # 2
    L += [SECTIONS[1], "", "| Компания | Рост выручки г/г (последний квартал) | Маржа за 4 кв. | Капитализация ÷ опер. прибыль | (Капитализация + чистый долг) ÷ опер. прибыль | Цена ÷ прибыль |", "|---|---|---|---|---|---|"]
    L.append("| **%s** | %s | %s | %s | %s | %s |" % (t, fw(m, "rev_yoy", 1, True, True), fw(m, "opm_ttm", 1, True), fw(m, "cap_oi"), fw(m, "ev_oi"), fw(m, "pe_ttm")))
    for p in m.get("peer_names") or []:
        pm = peers_in[p]
        L.append("| %s | %s | %s | %s | %s | %s |" % (p, f(pm.get("rev_yoy"), 1, True, True) + mx(pm, "rev_yoy"), f(pm.get("opm_ttm"), 1, True) + mx(pm, "opm_ttm"),
                                                  f(pm.get("cap_oi")) + mx(pm, "cap_oi"), f(pm.get("ev_oi")) + mx(pm, "ev_oi"), f(pm.get("pe_ttm")) + mx(pm, "pe_ttm")))
    L.append("| медиана конкурентов (выборка: %s) | %s | %s | %s | %s | %s |" % (
        ", ".join(m.get("peer_names") or []) or "пусто", f(m.get("peer_growth"), 1, True, True) + mx(m, "peer_growth"), f(m.get("peer_margin"), 1, True) + mx(m, "peer_margin"),
        f(m.get("peer_cap_oi")) + mx(m, "peer_cap_oi"),
        (f(m.get("peer_ev_oi")) + mx(m, "peer_ev_oi")) if m.get("basis") == BASIS_DEBT else "не считается: базис «без долга»", f(m.get("peer_pe")) + mx(m, "peer_pe")))
    if sp.get("ok_fwd") or sp.get("ok_10y"):
        L.append("| S&P 500 (цена ÷ прибыль вперёд на 12 мес.): сейчас %s, среднее за 10 лет %s | нет данных | нет данных | нет данных | нет данных | — |" % (
            f(sp["fwd"]) if sp["ok_fwd"] else "нет данных: " + sp["why_fwd"], f(sp["ten"]) if sp["ok_10y"] else "нет данных: " + sp["why_10y"]))
    else:
        L.append("| S&P 500 | нет данных: %s | | | | |" % sp["why_fwd"])
    L += ["", "Базис сравнения с конкурентами: **%s** (%s)." % (m.get("basis", "нет данных"),
          "показатель — (капитализация + чистый долг) ÷ операционная прибыль" if m.get("basis") == BASIS_DEBT else "показатель — капитализация ÷ операционная прибыль")]
    if m.get("basis_note"):
        L.append("**%s.**" % (m["basis_note"][0].upper() + m["basis_note"][1:]))
    L += ["Все медианы в строке выше считаны по одной выборке конкурентов (%d)." % len(m.get("peer_names") or [])]
    for k, nm in (("peer_growth", "рост выручки"), ("peer_margin", "маржа"), ("peer_pe", "цена ÷ прибыль")):
        mis = (m.get("peer_median_missing") or {}).get(k) or []
        if mis:
            L.append("- медиана «%s» считана без значений: %s (у них нет этого числа)" % (nm, ", ".join(mis)))
    L += ["", "Источник списка конкурентов: %s." % (m.get("peer_source") or "нет данных: список конкурентов не получен"), ""]
    if m.get("peer_dropped"):
        L.append("Выпали из выборки (базис «%s»):" % m.get("basis", "нет данных"))
        L += ["- %s: %s" % (d["ticker"], d["reason"]) for d in m["peer_dropped"]]
    else:
        L.append("Из медианы никто не выпал." if m.get("peer_names") else "Конкурентов в расчёте нет.")
    L.append("")
    if sp.get("ok_10y") or sp.get("ok_fwd"):
        L += ["Источник S&P 500: %s." % sp["source"], ""]
    # 3
    L += [SECTIONS[2], "", "- Цена акции: %s USD (источник: %s)." % (f(m.get("price"), 2), m.get("price_source") or "нет данных: " + why_of(m, "price")),
          "- Цена ÷ прибыль за 4 квартала: %s." % fw(m, "pe_ttm"),
          "- Капитализация ÷ операционная прибыль: %s; (капитализация + чистый долг) ÷ операционная прибыль: %s." % (fw(m, "cap_oi"), fw(m, "ev_oi")),
          "- Чистый долг (полный долг − деньги − краткосрочные вложения), млн USD: %s." % (fm(m["net_debt"]) if m.get("net_debt") is not None else "нет данных: " + why_of(m, "net_debt")),
          "- Что за число долга (квартал %s): %s." % (m.get("last_q"), (m.get("debt_reading") or {}).get("text") or "нет данных: поле долга не прочитано")]
    if m.get("implied_vs_ttm") is not None:
        d = m["implied_vs_ttm"]
        L.append("- При среднем за 10 лет множителе S&P 500 (%s) цене %s USD соответствует прибыль на акцию %s USD; это на %s %s фактической за 4 квартала (%s USD)." % (
            f(sp["ten"]), f(m["price"], 2), f(m["implied_eps"], 2), f(abs(d), 0, True), "выше" if d > 0 else ("ниже" if d < 0 else "— столько же, сколько"), f(m["eps_ttm"], 2)) + mx(m, "implied_vs_ttm", "eps_ttm"))
    else:
        L.append("- Какой прибыли соответствует цена при среднем множителе рынка: нет данных: %s." % why_of(m, "implied_vs_ttm"))
    L += ["- Оговорка: множитель рынка считан «вперёд» (на прибыль следующих 12 месяцев), а прибыль компании — прошлая, за 4 квартала; сравнение приблизительное.", ""]
    # 4
    L += [SECTIONS[3], "", "Не прогноз, а таблица «что если», одинаковая для всех компаний. Число акций — последнее известное (%s). Базис: %s." % (
        f(m.get("shares") / 1e6, 1) + " млн" if m.get("shares") else "нет данных",
        ("«с долгом»: цена акции = (множитель × операционная прибыль − чистый долг) ÷ число акций" if m.get("basis") == BASIS_DEBT else
         "«без долга»: цена акции = множитель × операционная прибыль ÷ число акций") if m.get("basis") else "нет данных"), ""]
    rows, why_s = scenarios(m)
    if rows is None:
        L.append("Отказ: %s" % why_s)
    else:
        L += ["| Операционная прибыль через 2 года | Млн USD | Цена при нынешнем собственном множителе (%s), USD | К текущей | Цена при медиане конкурентов (%s), USD | К текущей |" % (m["basis"], m["basis"]), "|---|---|---|---|---|---|"]
        mo, ow, pe = mx(m, "proj_oi2"), mx(m, "proj_own"), mx(m, "proj_peer")
        for r in rows:
            L.append("| %s | %s%s | %s%s | %s%s | %s | %s |" % (r["path"], fm(r["oi2"]), mo, f(r["own"], 2), ow, f(r["own_pct"], 0, True, True), ow,
                                                                (f(r["peer"], 2) + pe) if r["peer"] is not None else "нет данных: нет медианы конкурентов",
                                                                (f(r["peer_pct"], 0, True, True) + pe) if r["peer"] is not None else f(r["peer_pct"], 0, True, True)))
    L.append("")
    # 5
    L += [SECTIONS[4], ""] + ["- " + s for s in milestones(m)] + [""]
    L += ["### Предупреждения", ""] + (["- " + n for n in m["notes"]] or ["- нет"]) + [""]
    docs = sec_docs(m)
    L += ["### Документы SEC", "", ("Номера (accession): " + ", ".join(docs)) if docs else "нет данных: в файле нет номеров документов", ""]
    return "\n".join(L)


# ------------------------------------------------------------------ сводка
def cond_mark(m, k):
    """(#1556) ⚑ рядом с условием отбора, если хоть один его вход посчитан из помеченных кварталов. Итог условия пометка не меняет."""
    keys = COND_INPUTS[k]
    hit = any((m.get(dn) or {}).get(x) and (m.get(x) is not None) for dn, _l in MARK_KINDS for x in keys)
    return " ⚑" if hit else ""


def short_conds(m):
    """а/б/в/г/д -- пять условий отбора в порядке правила, «да / нет / нет данных»."""
    c = m["selection"]["conditions"]
    return " / ".join(tri(c.get(k)) + cond_mark(m, k) for k, _ in COND_NAMES)


def summary(rows, as_of, px_date, sp, warnings):
    cnt = {"проходит": 0, "не проходит": 0, "не определено": 0}
    for m in rows:
        r = m["selection"]["result"]
        cnt["проходит" if r == "проходит" else ("не проходит" if r == "не проходит" else "не определено")] += 1
    out_core = sum(1 for m in rows if group_of(m) >= 2)
    L = ["# Новое ядро — сводная таблица на %s" % as_of, "",
         "## ДЛЯ ОПЕРАТОРА",
         "- Что это: отчёт по %d компаниям списка — рост, маржа, свободные деньги, цена с учётом долга против конкурентов; это не вердикт." % len(rows),
         "- Итог отбора: проходит %d, не проходит %d, не определено %d; вне ядра или отказ: %d." % (cnt["проходит"], cnt["не проходит"], cnt["не определено"], out_core),
         "- Основа: цены на %s, множитель S&P 500 — %s; уведомлений не шлёт." % (px_date or "дата не указана", "задан" if sp["ok_10y"] else "нет данных"), ""]
    for w in warnings:
        L.append("ПРЕДУПРЕЖДЕНИЕ: " + w)
    if warnings:
        L.append("")
    L += ["⚑ у условия или числа: вход посчитан из кварталов с пометкой (разный состав компании или состав периодов не проверен); пометка справочная, итог условия не меняет.", ""]
    L += ["Условия отбора по порядку: (а) прибыльна / (б) выручка 4 кв. ≥ +10,0 % / (в) маржа упала не больше чем на 1,0 п.п. / (г) свободные деньги > 0 / (д) показатель цены ≥ 20 % ниже медианы конкурентов.", ""]
    L += ["| Компания | Рост выручки за 4 кв. (последний кв. г/г) | Маржа за 4 кв.: год назад → сейчас | Свободные деньги за 4 кв., млн USD | Базис сравнения | Показатель цены | Медиана конкурентов | Разница | Дешевле каждого конкурента | Цена ÷ прибыль | Предупреждение | Условия а / б / в / г / д | Отбор |",
          "|" + "---|" * 13]
    for m in sorted(rows, key=sort_key):
        if m.get("refusal"):
            L.append("| %s | нет данных: %s%s %s |" % (m["ticker"], cell(m["refusal"]), "|" * 11, cell(m["selection"]["result"])))
            continue
        warn = [n for n in m["notes"] if n.startswith("прибыль слабо подтверждена деньгами")]
        basis = (m.get("basis") or "нет данных") + ((" (" + cell(m["basis_note"]) + ")") if m.get("basis_note") else "")
        L.append("| %s | %s (%s) | %s → %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            m["ticker"], fw0(m, "rev_growth_ttm", 1, True, True), fw0(m, "rev_yoy", 1, True, True),
            fw0(m, "opm_ttm_prev", 1, True), fw0(m, "opm_ttm", 1, True), fm(m.get("fcf_ttm")) + mx(m, "fcf_ttm"), basis,
            fw0(m, "own_mult"), fw0(m, "peer_mult"), fw0(m, "disc_peer", 1, True, True),
            (tri(m.get("cheaper_than_all")) + mx(m, "cheaper_than_all")) if m.get("cheaper_than_all") is not None else "не определено",
            fw0(m, "pe_ttm"), cell(warn[0]) if warn else "нет", short_conds(m), cell(m["selection"]["result"])))
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ вход
def read_watchlist(path):
    with open(path, encoding="utf-8", newline="") as fh:
        rd = csv.DictReader(fh)
        if not rd.fieldnames or "ticker" not in rd.fieldnames:
            raise ValueError("в %s нет столбца ticker" % path)
        out = []
        for r in rd:
            t = (r.get("ticker") or "").strip()
            if t and t not in out:
                out.append(t)
    if not out:
        raise ValueError("в %s нет ни одного тикера" % path)
    return out


def read_json(path, what):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as e:
        raise ValueError("%s (%s) не читается: %s" % (what, path, str(e)[:100]))


def peer_lists(peers_json, fixed, tickers):
    """-> {тикер: (список конкурентов, источник-строка)}. --peers-fixed для тикера заменяет список целиком."""
    res = {}
    comp = {c.get("ticker"): c for c in (peers_json.get("companies") or []) if isinstance(c, dict)}
    for t in tickers:
        if isinstance(fixed.get(t), dict) and isinstance(fixed[t].get("peers"), list):
            res[t] = ([p for p in fixed[t]["peers"] if isinstance(p, str)], "задан вручную (--peers-fixed): %s" % (fixed[t].get("source") or "источник не указан"))
            continue
        c = comp.get(t)
        if c is None:
            res[t] = ([], None)
        else:
            ps = [p for p in (c.get("peers") or []) if isinstance(p, dict) and p.get("ticker")]
            labels = sorted({(p.get("source") or {}).get("label") or "источник у конкурента не указан" for p in ps})
            res[t] = ([p["ticker"] for p in ps], ("%s (файл конкурентов на %s)" % ("; ".join(labels), peers_json.get("as_of") or "дата не указана")) if ps else None)
    return res


def build(a):
    as_of = a.as_of
    tickers = read_watchlist(a.watchlist)
    px = read_json(a.prices, "файл цен")
    peers_json = read_json(a.peers, "файл конкурентов")
    fixed = read_json(a.peers_fixed, "файл --peers-fixed") if a.peers_fixed else {}
    warnings = []
    prices = px.get("prices") if isinstance(px.get("prices"), dict) else {}
    psrc = px.get("source") if isinstance(px.get("source"), dict) else {}
    if not isinstance(px.get("prices"), dict):
        warnings.append("в файле цен нет словаря prices: цен нет ни по одной компании")
    if px.get("date") != as_of:
        warnings.append("дата цен (%s) не совпадает с --as-of (%s)" % (px.get("date") or "не указана", as_of))
    if peers_json.get("as_of") != as_of:
        warnings.append("дата файла конкурентов (%s) не совпадает с --as-of (%s)" % (peers_json.get("as_of") or "не указана", as_of))
    sp = {"fwd": a.sp_fwd, "ten": a.sp_10y, "source": a.sp_source}
    have_src = bool(a.sp_source and a.sp_source.strip())
    sp["ok_fwd"] = pos(a.sp_fwd) and have_src
    sp["ok_10y"] = pos(a.sp_10y) and have_src
    for k, v, ok in (("fwd", a.sp_fwd, sp["ok_fwd"]), ("10y", a.sp_10y, sp["ok_10y"])):
        sp["why_" + k] = "" if ok else ("не задан --sp-source: число без источника не берём" if (pos(v) and not have_src) else "не задан --sp-%s" % k)
    lists = peer_lists(peers_json, fixed, tickers)
    cache = {}

    def get(t):
        if t not in cache:
            j, reason = load_quarterly(a.quarterly_dir, t, as_of)
            if j is None:
                cache[t] = (None, reason)
            else:
                src = psrc.get(t)
                cache[t] = (metrics(j, prices.get(t), src if isinstance(src, str) and src.strip() else None,
                                    a.sp_10y if sp["ok_10y"] else None), None)
        return cache[t]

    rows = []
    for t in tickers:
        m, reason = get(t)
        if m is None:
            m = {"ticker": t, "refusal": reason, "notes": [], "why": {}, "sources": {}}
        plist, psource = lists[t]
        if not m.get("refusal"):
            pms, pmiss = {}, {}
            for p in plist:
                pm, r = get(p)
                if pm is None:
                    pmiss[p] = r
                else:
                    pms[p] = pm
            attach_peers(m, pms, pmiss, psource)
            if psource is None:
                m["notes"].append("список конкурентов не получен: " + ("тикера нет в файле конкурентов" if not plist else "нет источника"))
                m["peer_source"] = None
            m["_peers_in"] = pms
        else:
            m["selection"] = select(m)
        rows.append(m)
    return as_of, rows, px, sp, warnings, cache


def write_all(a):
    as_of, rows, px, sp, warnings, cache = build(a)
    os.makedirs(a.out_dir, exist_ok=True)
    clean = {}
    for m in rows:
        d = {k: v for k, v in m.items() if k not in ("quarters", "_peers_in")}
        if m.get("quarters"):
            d["sec_documents"] = sec_docs(m)
        clean[m["ticker"]] = d
    used_peers = sorted({p for m in rows for p in (m.get("peer_names") or [])} - set(clean))
    meta = {"as_of": as_of, "prices_date": px.get("date"), "sp500": {"fwd_pe_now": sp["fwd"] if sp["ok_fwd"] else None, "fwd_pe_10y_avg": sp["ten"] if sp["ok_10y"] else None,
            "source": a.sp_source if (sp["ok_fwd"] or sp["ok_10y"]) else None,
            "why": {k: sp["why_" + k] for k in ("fwd", "10y") if sp["why_" + k]}}, "warnings": warnings,
            "thresholds": {"rev_growth_ttm_min": REV_GROWTH_MIN, "margin_drop_max_pp": MARGIN_DROP_MAX * 100, "price_multiple_discount_max": DISC_MAX,
                           "fcf_to_ni_warning_below": FCF_NI_MIN}}
    peers_only = {}
    for p in used_peers:
        m = cache.get(p, (None, None))[0]
        if m is not None:
            peers_only[p] = {k: v for k, v in m.items() if k not in ("quarters", "_peers_in")}
    with open(os.path.join(a.out_dir, "metrics.json"), "w", encoding="utf-8") as fh:
        json.dump({"meta": meta, "companies": clean, "peers_only": peers_only}, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(a.out_dir, "SUMMARY.md"), "w", encoding="utf-8") as fh:
        fh.write(summary(rows, as_of, px.get("date"), sp, warnings))
    for m in rows:
        with open(os.path.join(a.out_dir, "CARD_%s.md" % m["ticker"]), "w", encoding="utf-8") as fh:
            fh.write(card(m, as_of, m.get("_peers_in") or {}, sp) + "\n")
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--watchlist", default="config/watchlist.csv")
    ap.add_argument("--quarterly-dir", default="Reports/quarterly")
    ap.add_argument("--peers", required=True)
    ap.add_argument("--peers-fixed", default="")
    ap.add_argument("--prices", required=True)
    ap.add_argument("--sp-fwd", type=float, default=None)
    ap.add_argument("--sp-10y", type=float, default=None)
    ap.add_argument("--sp-source", default="")
    ap.add_argument("--out-dir", default="")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if not DATE_RE.match(a.as_of):
        print("--as-of должен быть YYYY-MM-DD, получено %r" % a.as_of, file=sys.stderr)
        return 2
    a.out_dir = a.out_dir or os.path.join("Reports", "core2", a.as_of)
    try:
        rows = write_all(a)
    except (ValueError, OSError) as e:
        print("вход неверен, ничего не записано: %s" % e, file=sys.stderr)
        return 2
    n_ok = sum(1 for m in rows if m["selection"]["result"] == "проходит")
    print("core2_cards: компаний %d, проходит %d; записано в %s" % (len(rows), n_ok, a.out_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
