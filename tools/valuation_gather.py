#!/usr/bin/env python3
"""Сбор входов для расчёта оценки по закону mailbox/DECISION_2026-12-08_VALUATION_RULES_v4.md (редакция 4, п. 0.3, 0.9, 0.11).

Две части:
  * ЧИСТАЯ (build_inputs): факты SEC (companyfacts), список документов (submissions) и цены -> входы I. Без сети: на неё
    опираются тесты. Каждая величина -- факт с источником, номером документа SEC, датой подачи, периодом и названием показателя.
  * ЖИВАЯ (live_inputs): ходит в SEC (User-Agent только из env SEC_USER_AGENT) и в Tiingo (токен из env TIINGO_TOKEN).

Missing != zero != default: нет строки -> {"refused": код, "reason": причина}; ничего не подставляется.
Исключения из п. 0.8 -- только названные в законе (пп. 0.4, 0.11, 2.5, 2.6): здесь реализованы 0.4 (базовое число акций в убыточный
год, с пометкой) и 0.11 (все обязательства вместо долга, с пометкой); 2.5 и 2.6 -- в valuation_v4.
"""
import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import valuation_v4 as V  # noqa: E402

LAW_FILE = V.LAW_V4_FILE
PRICE_DAYS = 3900                      # глубина цен: 10 лет + запас
PRICE_GAP_DAYS = 7                     # цена конца ФГ для истории P/E: не старше 7 дней до конца года
YEARS_BACK = 6                         # T, T−1 … T−5: пять лет роста требуют шесть точек (п. 0.10)
ANNUAL_FORM = "10-K"                   # п. 0.9: только годовые 10-K; поправки 10-K/A не берутся
DURATION_DAYS = (350, 380)
BRIDGE_MIN_OVERLAP = 2                 # шов двух показателей одного входа: не меньше стольких общих лет с РАВНЫМИ значениями
BRIDGE_INPUTS = {"revenue": "выручка", "cost_of_revenue": "себестоимость"}   # решение архитектора (#709, 08.12): шов ТОЛЬКО для этих входов
US_EXCHANGES = ("NYSE", "NASDAQ", "NYSE ARCA", "NYSE MKT", "NYSE AMERICAN", "AMEX", "BATS", "CBOE")
SOURCE_SEC = "SEC EDGAR, годовой отчёт 10-K (companyfacts)"

# ----------------------------------------------------------------------------- п. 0.3: перечень допустимых показателей отчётности
# вход -> {kind: duration|instant, unit, tags: [(таксономия, показатель)] в порядке приоритета}.
# Меняется только задачей с тестами (п. 0.3). Выбор показателя на ряд: первый из списка, у которого есть значение за год T; из
# таких -- тот, у которого больше лет в окне; склейка рядов из разных показателей запрещена (урок MA: шов даёт ложный темп).
INPUT_TABLE = {
    "revenue": {"kind": "duration", "unit": "USD", "tags": [
        ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
        ("us-gaap", "RevenueFromContractWithCustomerIncludingAssessedTax"),
        ("us-gaap", "Revenues"), ("us-gaap", "SalesRevenueNet")]},
    "cost_of_revenue": {"kind": "duration", "unit": "USD", "tags": [
        ("us-gaap", "CostOfRevenue"), ("us-gaap", "CostOfGoodsAndServicesSold"), ("us-gaap", "CostOfGoodsSold"),
        ("us-gaap", "CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization")],
        "note_tags": {"CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization":
                      "себестоимость без амортизации: валовая маржа и К2 могут быть завышены"}},
    "operating_income": {"kind": "duration", "unit": "USD", "tags": [("us-gaap", "OperatingIncomeLoss")]},
    "net_income": {"kind": "duration", "unit": "USD", "tags": [("us-gaap", "NetIncomeLoss"), ("us-gaap", "ProfitLoss")],
                   "note_tags": {"ProfitLoss": "строки «относящаяся к обыкновенным акционерам» нет: взята чистая прибыль компании (п. 0.4)"}},
    "ocf": {"kind": "duration", "unit": "USD", "tags": [
        ("us-gaap", "NetCashProvidedByUsedInOperatingActivities"),
        ("us-gaap", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations")]},
    "capex": {"kind": "duration", "unit": "USD", "tags": [
        ("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment"), ("us-gaap", "PaymentsToAcquireProductiveAssets"),
        # LLY: строка «Purchases of property and equipment» (10-K 0000059478-26-000013, R9) -- общая покупка основных средств
        ("us-gaap", "PaymentsToAcquireOtherPropertyPlantAndEquipment")]},
    "shares_diluted": {"kind": "duration", "unit": "shares", "tags": [
        ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding"),
        ("us-gaap", "WeightedAverageNumberOfShareOutstandingBasicAndDiluted")]},
    "shares_basic": {"kind": "duration", "unit": "shares", "tags": [("us-gaap", "WeightedAverageNumberOfSharesOutstandingBasic")]},
    "dividends_paid": {"kind": "duration", "unit": "USD", "tags": [("us-gaap", "PaymentsOfDividendsCommonStock")]},
    "dividend_declared_ps": {"kind": "duration", "unit": "USD/shares", "tags": [("us-gaap", "CommonStockDividendsPerShareDeclared")]},
    "assets": {"kind": "instant", "unit": "USD", "tags": [("us-gaap", "Assets")]},
    "current_liabilities": {"kind": "instant", "unit": "USD", "tags": [("us-gaap", "LiabilitiesCurrent")]},
    "liabilities": {"kind": "instant", "unit": "USD", "tags": [("us-gaap", "Liabilities")]},
}
# Деньги (п. 0.11): один показатель «деньги и краткосрочные вложения» либо сумма двух строк; одной из них недостаточно.
CASH_TOTAL_TAGS = [("us-gaap", "CashCashEquivalentsAndShortTermInvestments")]
CASH_PARTS = {"cash": [("us-gaap", "CashAndCashEquivalentsAtCarryingValue")],
              "short_term": [("us-gaap", "ShortTermInvestments"), ("us-gaap", "MarketableSecuritiesCurrent"),
                             ("us-gaap", "AvailableForSaleSecuritiesDebtSecuritiesCurrent")]}
# Долг (п. 0.11): процентный долг без операционной аренды. Строки, не пересекающиеся по смыслу, складываются:
#   LongTermDebt -- весь долг с текущей частью; иначе LongTermDebtNoncurrent + LongTermDebtCurrent;
#   краткосрочные заимствования и коммерческие бумаги прибавляются отдельно; DebtCurrent -- весь текущий долг (тогда
#   LongTermDebtCurrent, ShortTermBorrowings и CommercialPaper не берутся, чтобы не считать дважды).
DEBT_LT_TOTAL = [("us-gaap", "LongTermDebt")]
DEBT_LT_NONCURRENT = [("us-gaap", "LongTermDebtNoncurrent"), ("us-gaap", "ConvertibleNotesPayableNoncurrent"),
                      ("us-gaap", "ConvertibleDebtNoncurrent"), ("us-gaap", "NotesPayableNoncurrent"),
                      ("us-gaap", "LongTermNotesPayable"), ("us-gaap", "LongTermNotesAndLoans")]   # векселя и займы без текущей части (ORCL)
# Итог «долгосрочный с текущей частью и краткосрочный» одной строкой: берётся ТОЛЬКО когда долгосрочной части (ни общей, ни без
# текущей) найти не удалось; тогда он берётся один, без прибавления текущих строк (они в него уже входят). Иначе один лишь текущий
# долг был бы принят за весь долг (AVGO: 3,15 млрд вместо 67,12 млрд; ORCL: 7,2 млрд вместо 129,5 млрд).
DEBT_ALL_COMBINED = [("us-gaap", "DebtLongtermAndShorttermCombinedAmount")]
DEBT_CURRENT_ALL = [("us-gaap", "DebtCurrent")]
DEBT_CURRENT_LT_PART = [("us-gaap", "LongTermDebtCurrent")]
DEBT_SHORT_EXTRA = [("us-gaap", "ShortTermBorrowings"), ("us-gaap", "CommercialPaper")]

TABLE_VERSION = "2026-12-09/1"


def table_text():
    """Перечень допустимых показателей одним текстом (для sha256 в машинном выходе)."""
    return json.dumps({"inputs": INPUT_TABLE, "cash_total": CASH_TOTAL_TAGS, "cash_parts": CASH_PARTS, "debt": [
        DEBT_LT_TOTAL, DEBT_LT_NONCURRENT, DEBT_CURRENT_ALL, DEBT_CURRENT_LT_PART, DEBT_SHORT_EXTRA, DEBT_ALL_COMBINED]}, sort_keys=True, ensure_ascii=False)


def table_info():
    return {"version": TABLE_VERSION, "sha256": hashlib.sha256(table_text().encode("utf-8")).hexdigest()}


def refusal(code, reason):
    return {"refused": code, "reason": reason}


def is_ref(x):
    return isinstance(x, dict) and "refused" in x


def law_info(root=None):
    path = os.path.join(root or ROOT, LAW_FILE)
    if not os.path.isfile(path):
        return {"file": LAW_FILE, "sha256": None}
    with open(path, "rb") as fh:
        return {"file": LAW_FILE, "sha256": hashlib.sha256(fh.read()).hexdigest()}


def addendum_info(root=None):
    """Замок по файлу дополнения 1 (как law_info; корень -- репозиторий, другой корень только явным параметром root): файл есть -> принято, sha256 файла в выходе; файла нет -> не принято."""
    path = os.path.join(root or ROOT, V.ADDENDUM1_FILE)
    if not os.path.isfile(path):
        return {"file": V.ADDENDUM1_FILE, "sha256": None, "accepted": False}
    with open(path, "rb") as fh:
        return {"file": V.ADDENDUM1_FILE, "sha256": hashlib.sha256(fh.read()).hexdigest(), "accepted": True}


def addendum2_info(root=None):
    """Замок по файлу дополнения 2 -- тем же порядком, что addendum_info: файл есть -> принято, sha256 файла в выходе; файла нет -> не принято."""
    path = os.path.join(root or ROOT, V.ADDENDUM2_FILE)
    if not os.path.isfile(path):
        return {"file": V.ADDENDUM2_FILE, "sha256": None, "accepted": False}
    with open(path, "rb") as fh:
        return {"file": V.ADDENDUM2_FILE, "sha256": hashlib.sha256(fh.read()).hexdigest(), "accepted": True}


def addendum3_info(root=None):
    """Замок по файлу дополнения 3 (проект, #956). Файла нет -> None: в входы расчёта ключа нет вовсе, выход прежний до байта.
    Файл есть -> {"file", "sha256", "accepted": True}."""
    path = os.path.join(root or ROOT, V.ADDENDUM3_FILE)
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        return {"file": V.ADDENDUM3_FILE, "sha256": hashlib.sha256(fh.read()).hexdigest(), "accepted": True}


def _d(s):
    return dt.date.fromisoformat(s)


def _days(a, b):
    return (_d(b) - _d(a)).days


# ----------------------------------------------------------------------------- чтение обложки и напечатанной прибыли на акцию
# ОДИН код для расчёта (дополнение 2, пп. 1.2, 1.3) и для измерителя tools/shares_sanity.py (перенесено из него без изменения смысла).

def _rows(facts, tax, tag, unit):
    try:
        return facts["facts"][tax][tag]["units"].get(unit) or []
    except (KeyError, TypeError, AttributeError):
        return []


def _dedupe(vals):
    """Схлопывает только повторы ОДНОГО И ТОГО ЖЕ факта: ключ = конец, число, КЛАСС (и сырая строка, если она есть).
    Два класса с одинаковым числом акций -- разные факты и не схлопываются."""
    seen, out = set(), []
    for v in vals:
        k = (v["end"], v["val"], v.get("class"), v.get("row"))
        if k not in seen:
            seen.add(k)
            out.append(v)
    return out


def cover_values(facts, accn):
    """Все значения dei:EntityCommonStockSharesOutstanding документа accn (10-K). Нет -- отказ (не ноль)."""
    rows = [{"end": r.get("end"), "val": r["val"], "class": None, "row": json.dumps(r, sort_keys=True)}
            for r in _rows(facts, "dei", "EntityCommonStockSharesOutstanding", "shares")
            if r.get("accn") == accn and r.get("form") == ANNUAL_FORM and V.num(r.get("val"))]
    rows = sorted(_dedupe(rows), key=lambda r: (r["end"] or "", r["val"]))
    if not rows:
        return refusal("NOT_READ", "на обложке документа %s нет dei:EntityCommonStockSharesOutstanding" % accn)
    return [{"end": r["end"], "val": r["val"], "class": None} for r in rows]


def printed_eps(facts, accn, end):
    """us-gaap:EarningsPerShareDiluted за ФГ с концом end из документа accn (без разреза по классам). Нет -- отказ.
    Единица каждого значения сохраняется ("unit"): значение не в долларах (EUR/shares ...) не сравнивается (п. 1.3, валюта отчёта).
    Значения в долларах есть -- берутся только они; иначе -- значения в других единицах, с названием единицы."""
    try:
        units = sorted(facts["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"])
    except (KeyError, TypeError, AttributeError):
        units = []
    rows = []
    for u in [x for x in units if x.endswith("/shares")]:
        for r in _rows(facts, "us-gaap", "EarningsPerShareDiluted", u):
            if r.get("accn") != accn or r.get("form") != ANNUAL_FORM or r.get("end") != end or not r.get("start") or not V.num(r.get("val")):
                continue
            if not DURATION_DAYS[0] <= _days(r["start"], end) <= DURATION_DAYS[1]:
                continue
            rows.append({"end": end, "val": r["val"], "unit": u})
    usd = _dedupe([r for r in rows if r["unit"] == V.EPS_USD_UNIT])
    rows = usd or _dedupe(rows)
    if not rows:
        return refusal("NOT_READ", "нет стандартного показателя EarningsPerShareDiluted без разреза по классам за ФГ, закончившийся %s, в документе %s" % (end, accn))
    return rows


def common_values(facts, accn, end, full_tag):
    """Все значения тега «прибыль для обыкновенных акций» (full_tag вида us-gaap:...; USD) за ФГ с концом end из годового документа accn. -> [числа]."""
    tag = full_tag.split(":")[1]
    out = []
    for r in _rows(facts, "us-gaap", tag, "USD"):
        if r.get("accn") != accn or r.get("form") != ANNUAL_FORM or r.get("end") != end or not r.get("start") or not V.num(r.get("val")):
            continue
        if not DURATION_DAYS[0] <= _days(r["start"], end) <= DURATION_DAYS[1]:
            continue
        out.append(r["val"])
    return out


def eps_numerator_inputs(facts, I):
    """Дополнение 3, П-1…П-3: числитель прибыли на акцию по каждому году ряда (все годы истории). Берётся из документа, из которого взято число акций года:
    (а) разводнённая строка, (б) базовая строка, (в) чистая прибыль.
    -> [{"end", "accn", "source", "value", "tag", "why", "unread", "net_income", "net_income_accn", "common_values", "common_basic_values"}].
    Строки (а) и (б) не напечатаны -> чистая прибыль с названной причиной; на (а) или (б) несколько РАЗНЫХ значений -> год не прочитан
    (source None, value None, причина названа), на следующую ступень и на чистую прибыль не переходим; чистая прибыль не прочитана -> value None."""
    S = I.get("series") or {}
    out = []
    for i, e in enumerate(I.get("ends") or []):
        sd = (S.get("shares_diluted") or [])[i] if i < len(S.get("shares_diluted") or []) else None
        ni = (S.get("net_income") or [])[i] if i < len(S.get("net_income") or []) else None
        ni_ok = isinstance(ni, dict) and not is_ref(ni) and V.num(ni.get("value"))
        rec = {"end": e, "accn": None, "source": V.EPS_SRC_NET, "value": ni["value"] if ni_ok else None, "tag": ni.get("tag") if ni_ok else None, "why": None,
               "unread": False, "net_income": ni["value"] if ni_ok else None, "net_income_accn": ni.get("accn") if ni_ok else None,
               "common_values": [], "common_basic_values": []}
        if e is None:
            rec["why"] = "годового отчёта за этот год нет"
        elif not isinstance(sd, dict) or is_ref(sd) or not sd.get("accn"):
            rec["why"] = "документ числа акций года не определён: строку для обыкновенных акций искать негде"
        else:
            rec["accn"] = sd["accn"]
            dv = common_values(facts, sd["accn"], e, V.EPS_COMMON_TAG)
            bv = common_values(facts, sd["accn"], e, V.EPS_COMMON_BASIC_TAG)
            rec["common_values"], rec["common_basic_values"] = dv, bv
            pick = V.eps_numerator_pick(dv, bv)
            if pick["unread"]:
                rec.update(source=None, value=None, tag=None, why=pick["why"], unread=True)
            elif pick["source"] in (V.EPS_SRC_COMMON, V.EPS_SRC_COMMON_BASIC):
                rec.update(source=pick["source"], value=pick["value"], tag=V.EPS_COMMON_TAG if pick["source"] == V.EPS_SRC_COMMON else V.EPS_COMMON_BASIC_TAG)
            else:
                rec["why"] = pick["why"]
            if rec["source"] == V.EPS_SRC_NET:
                rec["accn"] = rec["net_income_accn"]      # документ чистой прибыли -- свой; не определён -- None (печатается «не определён», проверка 1.3 год не сверяет)
        out.append(rec)
    return out


def parse_instance_cover(xml_text):
    """Обложка из самого документа (XBRL-экземпляр *_htm.xml): ВСЕ значения dei:EntityCommonStockSharesOutstanding с классом, если он
    назван в разрезе (companyfacts такие значения теряет). -> [{"val", "end", "class"}] | отказ. Класс -- имя члена разреза или None."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        return refusal("NOT_READ", "экземпляр XBRL не разобран: %s" % str(e)[:80])
    loc = lambda t: t.rsplit("}", 1)[-1]   # noqa: E731
    ctx = {}
    for c in root:
        if loc(c.tag) == "context":
            dims = [m.text.strip() for m in c.iter() if loc(m.tag) in ("explicitMember", "typedMember") and (m.text or "").strip()]
            inst = [e.text for e in c.iter() if loc(e.tag) == "instant"]
            ctx[c.get("id")] = (dims, inst[0] if inst else None)
    out = []
    for e in root:
        if loc(e.tag) != "EntityCommonStockSharesOutstanding" or e.get("contextRef") not in ctx:
            continue
        try:
            v = float(e.text)
        except (TypeError, ValueError):
            continue
        dims, end = ctx[e.get("contextRef")]
        out.append({"val": v, "end": end, "class": ", ".join(dims) or None})
    out = _dedupe(out)
    return out or refusal("NOT_READ", "в экземпляре XBRL нет dei:EntityCommonStockSharesOutstanding")


def parse_instance(xml_text, accn):
    """Экземпляр XBRL документа accn -> {"accn", "doc_type", "period_end", "cover"}. accn -- номер документа, из которого экземпляр
    взят (имя файла / адрес загрузки), не из самого XML. doc_type и period_end -- dei:DocumentType и dei:DocumentPeriodEndDate."""
    meta = {"accn": accn, "doc_type": None, "period_end": None, "cover": parse_instance_cover(xml_text)}
    try:
        for e in ET.fromstring(xml_text):
            t = e.tag.rsplit("}", 1)[-1]
            if t == "DocumentType" and meta["doc_type"] is None:
                meta["doc_type"] = (e.text or "").strip()
            elif t == "DocumentPeriodEndDate" and meta["period_end"] is None:
                meta["period_end"] = (e.text or "").strip()
    except ET.ParseError:
        pass
    return meta


def check_instance(inst, accn, fy_end):
    """Экземпляр годится для обложки документа accn с концом ФГ fy_end? -> обложка (список) | именованный отказ. Подмены нет."""
    if inst["accn"] != accn:
        return refusal("ACCN_MISMATCH", "экземпляр XBRL взят из документа %s, а расчёт стоит на документе %s (последний 10-K, п. 0.9): обложка не читается"
                       % (inst["accn"], accn))
    if inst["doc_type"] != ANNUAL_FORM:
        return refusal("DOC_MISMATCH", "экземпляр документа %s: dei:DocumentType = %r, ожидался %s" % (accn, inst["doc_type"], ANNUAL_FORM))
    if inst["period_end"] != fy_end:
        return refusal("DOC_MISMATCH", "экземпляр документа %s: dei:DocumentPeriodEndDate = %r, конец ФГ расчёта %s" % (accn, inst["period_end"], fy_end))
    return inst["cover"]


# ----------------------------------------------------------------------------- чистая часть: из companyfacts в ряды

def _units(facts, tax, tag):
    try:
        return facts["facts"][tax][tag]["units"]
    except (KeyError, TypeError):
        return {}


def annual_rows(facts, tax, tag, unit, kind, as_of):
    """{конец периода: запись} -- годовые 10-K, поданные не позже дня расчёта; в каждом году -- из ПОСЛЕДНЕГО поданного документа (п. 0.9).
    -> (rows, другие_единицы). Единица не та (не USD/shares) -> rows пуст, а в другие_единицы названы найденные."""
    units = _units(facts, tax, tag)
    others = sorted(k for k in units if k != unit)
    by_end = {}
    for f in units.get(unit) or []:
        if f.get("form") != ANNUAL_FORM:
            continue
        filed, end = f.get("filed") or "", f.get("end") or ""
        if not filed or not end or filed > as_of or end > as_of or f.get("val") is None:
            continue
        if kind == "duration":
            if not f.get("start"):
                continue
            if not DURATION_DAYS[0] <= _days(f["start"], end) <= DURATION_DAYS[1]:
                continue
        elif f.get("start"):
            continue
        cur = by_end.get(end)
        key = (filed, f.get("accn") or "")
        if cur is None or key > (cur["filed"], cur["accn"]):
            by_end[end] = {"end": end, "val": f["val"], "accn": f.get("accn") or "", "filed": filed, "tag": "%s:%s" % (tax, tag), "unit": unit,
                           "kind": kind, "days": _days(f["start"], end) if kind == "duration" else None}
    return by_end, others


def year_ends(facts, as_of):
    """Концы финансовых лет [T, T−1, …] (до YEARS_BACK штук): из выручки и чистой прибыли по годовым 10-K. Пропущенный год -- None
    на его месте и дальше (ряд не склеивается через дыру). -> (список, accn_последнего_документа|None, filed_последнего)."""
    ends = set()
    last = None
    for key in ("net_income", "revenue"):
        t = INPUT_TABLE[key]
        for tax, tag in t["tags"]:
            rows, _ = annual_rows(facts, tax, tag, t["unit"], t["kind"], as_of)
            ends.update(rows)
            for r in rows.values():
                if last is None or (r["filed"], r["accn"]) > (last["filed"], last["accn"]):
                    last = r
    if not ends:
        return [], None, None
    out = [max(ends)]
    while len(out) < YEARS_BACK:
        prev = out[-1]
        if prev is None:
            out.append(None)
            continue
        cand = [e for e in ends if 350 <= _days(e, prev) <= 380]
        out.append(max(cand) if cand else None)
    return out, (last or {}).get("accn"), (last or {}).get("filed")


def _fact(rec, name, note=None):
    f = {"value": rec["val"], "source": SOURCE_SEC, "accn": rec["accn"], "filed": rec["filed"], "tag": rec["tag"],
         "unit": rec["unit"], "period": "ФГ, закончившийся %s" % rec["end"], "end": rec["end"], "input": name}
    if note:
        f["note"] = note
    return f


def _missing(name, end, why=None):
    return refusal("NOT_READ", "нет показателя «%s» за финансовый год, закончившийся %s%s" % (name, end, (": " + why) if why else ""))


def series(facts, name, ends, as_of, spec=None):
    """Ряд входа по годам ends (T первым): список фактов или отказов. Один показатель на весь ряд. Единственное исключение -- шов
    _bridge() для выручки и себестоимости (BRIDGE_INPUTS; решение архитектора в #709, 08.12); у каждой величины ряда свой показатель
    (поле tag) и документ (accn), у шовной величины ещё поле bridge. Для остальных входов шва нет."""
    spec = spec or INPUT_TABLE[name]
    cands = []
    for tax, tag in spec["tags"]:
        rows, _ = annual_rows(facts, tax, tag, spec["unit"], spec["kind"], as_of)
        have = [e for e in ends if e and e in rows]
        cands.append((tax, tag, rows, have))
    top = ends[0] if ends else None
    ok = [c for c in cands if top and top in c[3]] or [c for c in cands if c[3]]
    if not ok:
        return [refusal("NOT_READ", "нет показателя «%s» ни под одним из допустимых названий (%s) за финансовый год, закончившийся %s" % (
            name, ", ".join(t for _, t in spec["tags"]), e)) if e else refusal("ABSENT", "годового отчёта за этот год нет") for e in ends]
    best = max(ok, key=lambda c: (len(c[3]), -cands.index(c)))
    _, tag, rows, _ = best
    out = []
    for i, e in enumerate(ends):
        if e is None:
            out.append(refusal("ABSENT", "годового отчёта за этот год нет"))
        elif e in rows:
            out.append(_fact(rows[e], name, (spec.get("note_tags") or {}).get(tag)))
        else:
            bridged = _bridge(name, ends, i, best, cands)
            out.append(bridged if bridged else _missing(name, e))
    return out


def _same_basis(a, b, day_tol=0):
    """Две записи сравнимы: та же единица, тот же вид периода (годовая длительность) и та же длительность в днях. day_tol=0 -- для записей
    ОДНОГО года двух показателей; day_tol=1 -- для записей РАЗНЫХ лет (високосный год даёт 365 вместо 364 дней)."""
    da, db = a.get("days"), b.get("days")
    same_len = da == db if day_tol == 0 else (da is not None and db is not None and abs(da - db) <= day_tol)
    return a.get("unit") == b.get("unit") and a.get("kind") == b.get("kind") and same_len


def _bridge(name, ends, i, best, cands):
    """Год ends[i] пуст у выбранного показателя, но есть у другого показателя ТОГО ЖЕ входа из перечня (п. 0.3). Только для входов
    BRIDGE_INPUTS. Берётся только при доказанном шве (урок MA: непроверенный шов даёт ложный темп): оба показателя дают РАВНЫЕ и
    не нулевые значения во всех общих годах окна, таких годов не меньше BRIDGE_MIN_OVERLAP, и пустой год стоит рядом с общим годом. Перед сравнением
    значений сверяются единица измерения и вид/длительность периода обоих показателей (в общих годах и в пустом году); расхождение -- шва нет.
    Иначе -- None (пропуск остаётся пропуском)."""
    if name not in BRIDGE_INPUTS:
        return None
    _, tag, rows, _ = best
    e = ends[i]
    near = [ends[j] for j in (i - 1, i + 1) if 0 <= j < len(ends) and ends[j]]
    for tax2, tag2, rows2, have2 in cands:
        if tag2 == tag or e not in rows2:
            continue
        common = [x for x in ends if x and x in rows and x in rows2]
        if len(common) < BRIDGE_MIN_OVERLAP or not all(_same_basis(rows[x], rows2[x]) for x in common):
            continue
        if any(rows[x]["val"] != rows2[x]["val"] or not rows[x]["val"] for x in common):
            continue
        if not any(x in common for x in near):
            continue
        if not _same_basis(rows[common[0]], rows2[e], 1):
            continue
        yrs = sorted(x[:4] for x in common)
        note = "шов показателей %s и %s: значения равны во всех общих годах (%s), год взят из второго показателя" % (tag, tag2, ", ".join(yrs))
        f = _fact(rows2[e], name, "; ".join(x for x in ((INPUT_TABLE[name].get("note_tags") or {}).get(tag2), note) if x))
        f["bridge"] = {"from_tag": tag2, "main_tag": tag, "common_years": yrs}
        return f
    return None


def instant_group(facts, groups, end, as_of):
    """Первая строка из groups с значением на конец ФГ end: -> запись | None."""
    for tax, tag in groups:
        rows, _ = annual_rows(facts, tax, tag, "USD", "instant", as_of)
        if end in rows:
            return rows[end]
    return None


def cash_fact(facts, end, as_of, addendum=False):
    """Деньги (п. 0.11) на конец ФГ end. Нет ни общей строки, ни обеих частей -- отказ (одна часть без другой ноль не означает).
    Дополнение 1 принято (п. 1.2): есть денежные средства, строки краткосрочных вложений нет -> Деньги = денежные средства, с пометкой «с запасом»
    (исключение из п. 0.8: замена может только занизить). Денежных средств нет -> отказ и тогда (п. 1.3). Таблица показателей не расширяется (п. 1.5)."""
    if end is None:
        return refusal("ABSENT", "годового отчёта за этот год нет")
    tot = instant_group(facts, CASH_TOTAL_TAGS, end, as_of)
    if tot:
        return dict(_fact(tot, "cash"), components=[{"tag": tot["tag"], "value": tot["val"], "accn": tot["accn"]}])
    c = instant_group(facts, CASH_PARTS["cash"], end, as_of)
    s = instant_group(facts, CASH_PARTS["short_term"], end, as_of)
    if c and s:
        comps = [{"tag": x["tag"], "value": x["val"], "accn": x["accn"]} for x in (c, s)]
        return {"value": c["val"] + s["val"], "source": SOURCE_SEC, "accn": sorted({c["accn"], s["accn"]}), "filed": max(c["filed"], s["filed"]),
                "tag": " + ".join(x["tag"] for x in (c, s)), "unit": "USD", "period": "ФГ, закончившийся %s" % end, "end": end,
                "input": "cash", "components": comps, "note": "денежные средства и краткосрочные вложения: сумма двух строк"}
    if c and not s and addendum:
        return dict(_fact(c, "cash"), components=[{"tag": c["tag"], "value": c["val"], "accn": c["accn"]}], basis=V.CASH_BASIS, basis_note=V.CASH_NOTE,
                    note="денежные средства без краткосрочных вложений: строки вложений нет среди стандартных показателей")
    if c and not s:
        miss, have = "краткосрочных вложений", c["tag"]
    elif s and not c:
        miss, have = "денежных средств", s["tag"]
    else:
        miss, have = "общая строка, строка денежных средств и строка краткосрочных вложений", None
    r = refusal("CASH_UNREAD", "Деньги не прочитаны: не найдена строка %s%s" % (miss, " (есть только %s)" % have if have else ""))
    r["missing"] = miss
    return r


DEBT_COMBINED_BASIS = V.DEBT_COMBINED_BASIS
DEBT_COMBINED_NOTE = "долг взят по общей строке до вычета дисконта и расходов на выпуск: может быть немного выше балансового"   # прежнее чтение
DEBT_CURRENT_ONLY_NOTE = V.DEBT_NOTE_CURRENT_ONLY


def _debt_record(comps, end, addendum=False):
    rec = {"value": sum(x["val"] for x in comps), "source": SOURCE_SEC, "accn": sorted({x["accn"] for x in comps}),
           "filed": max(x["filed"] for x in comps), "tag": " + ".join(x["tag"] for x in comps), "unit": "USD",
           "period": "ФГ, закончившийся %s" % end, "end": end, "input": "debt",
           "components": [{"tag": x["tag"], "value": x["val"], "accn": x["accn"]} for x in comps],
           "note": "процентный долг без операционной аренды: сумма найденных строк"}
    if any(x["tag"].split(":")[-1] == DEBT_ALL_COMBINED[0][1] for x in comps):
        rec["basis"] = DEBT_COMBINED_BASIS
        rec["basis_note"] = V.DEBT_NOTE_BEFORE_DISCOUNT if addendum else DEBT_COMBINED_NOTE      # п. 2.2: дословно по дополнению
    return rec


def debt_fact(facts, end, as_of, addendum=False):
    """Долг (п. 0.11): сумма найденных строк процентного долга; ни одной -- все обязательства с пометкой; не прочитаны и они -- отказ.
    Найдена ТОЛЬКО текущая часть (долгосрочной нет): это не весь долг -- берутся все обязательства, текущая часть остаётся справкой."""
    if end is None:
        return refusal("ABSENT", "годового отчёта за этот год нет")
    comps = []
    have_long = False

    def add(group):
        r = instant_group(facts, group, end, as_of)
        if r:
            comps.append(r)
        return r
    lt = add(DEBT_LT_TOTAL)
    if not lt:
        have_long = bool(add(DEBT_LT_NONCURRENT))
    else:
        have_long = True
    if not comps:                       # долгосрочной части нет ни одной строкой: итог «весь долг» -- один, без прибавлений
        add(DEBT_ALL_COMBINED)
        if comps:
            return _debt_record(comps, end, addendum)
    cur_all = add(DEBT_CURRENT_ALL) if not lt else None
    if not lt and not cur_all:
        add(DEBT_CURRENT_LT_PART)
    if not cur_all:
        for tax, tag in DEBT_SHORT_EXTRA:
            add([(tax, tag)])
    if comps and have_long:
        return _debt_record(comps, end, addendum)
    cur = _debt_record(comps, end, addendum) if comps else None
    li = instant_group(facts, [("us-gaap", "Liabilities")], end, as_of)
    if li and cur and addendum and li["val"] < cur["value"]:      # п. 2.1: замена может только завысить; обязательства меньше найденной части долга -- данные противоречат
        r = refusal("DEBT_UNDEFINED", "долг не определён: все обязательства по балансу меньше найденной текущей части долга, данные противоречат друг другу")
        r["current_part_found"] = {k: cur[k] for k in ("value", "tag", "accn", "filed", "components")}
        return r
    if li:
        rec = dict(_fact(li, "debt"), components=[{"tag": li["tag"], "value": li["val"], "accn": li["accn"]}], liabilities_instead=True,
                   note=DEBT_CURRENT_ONLY_NOTE if cur else V.DEBT_NOTE_NO_LINES)
        if cur:
            rec["current_part_found"] = {k: cur[k] for k in ("value", "tag", "accn", "filed", "components")}
        return rec
    r = refusal("DEBT_UNDEFINED", "долг не определён: ни строк долга, ни всех обязательств в отчётности нет" if not cur else
                "долг не определён: найдена только текущая часть долга, а всех обязательств в отчётности нет")
    if cur:
        r["current_part_found"] = {k: cur[k] for k in ("value", "tag", "accn", "filed", "components")}
    return r


def reporting_currency(facts, as_of):
    """п. 0.6: валюта отчётности -- доллар США. Единицы выручки и чистой прибыли; нет USD -- отказ с названием найденных."""
    found, usd = set(), False
    for key in ("net_income", "revenue"):
        for tax, tag in INPUT_TABLE[key]["tags"]:
            rows, others = annual_rows(facts, tax, tag, "USD", "duration", as_of)
            usd = usd or bool(rows)
            found.update(others)
    if usd:
        return "USD"
    if not found:
        return refusal("NO_FACTS", "не рассчитано: отчётность SEC не получена или в ней нет годовых 10-K")
    return refusal("CURRENCY_MISMATCH", "не рассчитано: разные валюты (отчётность не в долларах США: %s)" % (", ".join(sorted(found)) or "единицы не найдены"))


def filings_info(submissions, as_of, data_filed):
    """Список документов (п. 0.9, 2.13, 3.4): последний 10-K, новее ли он данных, число 10-Q после годового. Нет списка -- отказ."""
    if not isinstance(submissions, dict) or "filings" not in submissions:
        return refusal("LIST_UNAVAILABLE", "список документов SEC получить не удалось")
    r = (submissions.get("filings") or {}).get("recent") or {}
    rows = [{"form": f, "filed": d, "accn": a, "report": p} for f, d, a, p in zip(
        r.get("form") or [], r.get("filingDate") or [], r.get("accessionNumber") or [], r.get("reportDate") or []) if d and d <= as_of]
    tenk = sorted((x for x in rows if x["form"] == ANNUAL_FORM), key=lambda x: (x["filed"], x["accn"]))
    out = {"source": "SEC EDGAR, список документов (submissions)", "as_of": as_of, "has_10k": bool(tenk),
           "latest_10k": tenk[-1] if tenk else None, "newer_annual": None, "quarterlies": None}
    if tenk and data_filed and tenk[-1]["filed"] > data_filed:
        out["newer_annual"] = tenk[-1]
    if data_filed:
        q = [x for x in rows if x["form"] == "10-Q" and data_filed < x["filed"]]
        out["quarterlies"] = {"count": len(q), "accn": [x["accn"] for x in sorted(q, key=lambda x: x["filed"])], "after": data_filed}
    return out


REPORT_FORMS = ("10-K", "10-K/A", "10-Q", "10-Q/A")


def reporting_since(submissions, since, until):
    """п. 2.13: сколько документов отчётности (10-K, 10-Q и их поправки) подано после since и не позже until. Списка нет -- None (не ноль)."""
    if not isinstance(submissions, dict) or "filings" not in submissions:
        return None
    r = (submissions.get("filings") or {}).get("recent") or {}
    return sum(1 for f, d in zip(r.get("form") or [], r.get("filingDate") or []) if f in REPORT_FORMS and d and since < d <= until)


def splits_from_rows(rows, as_of):
    """Сплиты из цен Tiingo: [{date, factor}] не позже дня расчёта."""
    return [{"date": d, "factor": sf, "source": "Tiingo, splitFactor"} for d, (_, sf) in sorted(rows.items()) if sf != 1.0 and d <= as_of]


def price_fact(rows, as_of, ticker):
    px = {d: v[0] for d, v in rows.items() if v[0] is not None and d <= as_of}
    if not px:
        return refusal("NO_PRICES", "цены закрытия не получены")
    d = max(px)
    return {"value": px[d], "source": "Tiingo", "date": d, "period": "закрытие %s" % d, "unit": "USD", "input": "price", "ticker": ticker}


def price_history(rows, ends):
    """Цена закрытия последнего торгового дня каждого ФГ (п. 3.8): не позже конца года и не старше PRICE_GAP_DAYS."""
    px = {d: v[0] for d, v in rows.items() if v[0] is not None}
    out = []
    for e in ends:
        if e is None:
            out.append(refusal("ABSENT", "годового отчёта за этот год нет"))
            continue
        ds = [d for d in px if d <= e]
        if not ds or _days(max(ds), e) > PRICE_GAP_DAYS:
            out.append(refusal("NO_PRICE", "нет цены закрытия за %d дней до %s" % (PRICE_GAP_DAYS, e)))
            continue
        out.append({"value": px[max(ds)], "source": "Tiingo", "date": max(ds), "period": "закрытие %s" % max(ds), "unit": "USD", "fy_end": e})
    return out


def shares_check_inputs(facts, I, cover_instance=None):
    """Входы проверок числа акций (дополнение 2, пп. 1.2, 1.3): обложка ТОГО ЖЕ 10-K, по которому идёт расчёт (data_accn), и напечатанная
    разводнённая прибыль на акцию за три последних года из документов, в которых лежит число акций каждого года. Читает тот же код, что измеритель.
    cover_instance -- разобранный экземпляр XBRL документа (parse_instance): у значения есть класс; нет его -- companyfacts (класс не назван)."""
    accn, ends, S = I.get("data_accn"), I.get("ends") or [], I.get("series") or {}
    out = {"cover_accn": accn, "cover_filed": I.get("data_filed")}
    if cover_instance is not None:
        out["cover"] = check_instance(cover_instance, accn, ends[0]) if ends and ends[0] else refusal("NO_DATA", "нет годов")
        out["cover_source"] = "экземпляр XBRL документа %s" % cover_instance.get("accn")
        out["cover_source_kind"] = "instance"
    else:
        out["cover"] = cover_values(facts, accn) if accn else refusal("NOT_READ", "номер документа расчёта не определён")
        out["cover_source"] = "companyfacts (экземпляра XBRL нет; класс не назван)"
        out["cover_source_kind"] = "companyfacts_fallback"      # экземпляр не прочитан (или не запрашивался): число с обложки взято из сводных данных без разреза по классам
    years = []
    for i in range(3):
        e = ends[i] if i < len(ends) else None
        sd = (S.get("shares_diluted") or [None] * 3)[i] if i < len(S.get("shares_diluted") or []) else None
        if e is None:
            years.append({"end": None, "accn": None, "values": refusal("ABSENT", "годового отчёта за этот год нет")})
        elif not isinstance(sd, dict) or is_ref(sd):
            years.append({"end": e, "accn": None, "values": refusal("NOT_READ", "число акций года не прочитано: документ, из которого брать напечатанную прибыль, не определён")})
        else:
            years.append({"end": e, "accn": sd["accn"], "values": printed_eps(facts, sd["accn"], e)})
    out["printed_eps"] = years
    return out


def build_inputs(ticker, as_of, facts, submissions, rows, exchange, law=None, addendum=None, addendum2=None, cover_instance=None, addendum3=None):
    """ВСЕ входы расчёта. facts -- companyfacts или None; submissions -- ответ SEC о компании или None; rows -- цены Tiingo.
    addendum, addendum2 -- замки по файлам дополнений 1 и 2 (addendum_info, addendum2_info); по умолчанию читаются из репозитория.
    cover_instance -- разобранный XBRL-экземпляр документа расчёта (только для дополнения 2).
    addendum3 -- замок по файлу дополнения 3 (addendum3_info; None -- читать из репозитория, False -- замка нет): файла нет -- ключа в входах нет, выход прежний."""
    I = {"ticker": ticker, "as_of": as_of, "law": law or law_info(), "table": table_info(), "addendum1": addendum or addendum_info(),
         "addendum2": addendum2 or addendum2_info()}
    a3 = addendum3_info() if addendum3 is None else (addendum3 or None)      # None -- прочитать из репозитория; False -- замка нет (явно, для тестов)
    if a3 is not None:
        I["addendum3"] = a3
    on = V.addendum_on(I["addendum1"])
    I["price"] = price_fact(rows, as_of, ticker)
    I["price_currency"] = ("USD" if (exchange or "").strip().upper() in US_EXCHANGES else
                           refusal("PRICE_CURRENCY_UNKNOWN", "не рассчитано: валюта цены не определена (биржа %r не из списка американских)" % exchange))
    I["splits"] = splits_from_rows(rows, as_of)
    sic = (submissions or {}).get("sic")
    I["sic"] = ({"value": int(sic), "source": "SEC EDGAR, сведения о компании", "period": "на день расчёта", "input": "sic",
                 "name": (submissions or {}).get("sicDescription")}
                if isinstance(sic, str) and sic.strip().isdigit() else
                refusal("SIC_UNKNOWN", "не рассчитано: отрасль не определена"))
    if not facts or not isinstance(facts, dict) or "facts" not in facts:
        bad = refusal("NO_FACTS", "отчётность SEC не получена")
        I.update(report_currency=bad, ends=[], filings=filings_info(submissions, as_of, None), series={}, cash=bad, debt=bad,
                 price_history=[], data_accn=None, data_filed=None, has_data=False)
        return I
    ends, data_accn, data_filed = year_ends(facts, as_of)
    I["ends"], I["data_accn"], I["data_filed"], I["has_data"] = ends, data_accn, data_filed, bool(ends)
    I["filings"] = filings_info(submissions, as_of, data_filed)
    I["report_currency"] = reporting_currency(facts, as_of)
    S = {}
    for name in INPUT_TABLE:
        S[name] = series(facts, name, ends, as_of) if ends else []
    # убыточный год без разводнённого числа акций: базовое, с пометкой (исключение из п. 0.4, названо в законе)
    for i, e in enumerate(ends):
        sd, sb, ni = S["shares_diluted"][i], S["shares_basic"][i], S["net_income"][i]
        if is_ref(sd) and sd.get("refused") == "NOT_READ" and not is_ref(sb) and not is_ref(ni) and ni["value"] <= 0:
            S["shares_diluted"][i] = dict(sb, note="исключение из п. 0.4: за убыточный год разводнённое число акций не указано, взято базовое среднее")
    I["series"] = S
    I["cash"] = cash_fact(facts, ends[0], as_of, on) if ends else refusal("NO_FACTS", "нет годов")
    I["debt"] = debt_fact(facts, ends[0], as_of, on) if ends else refusal("NO_FACTS", "нет годов")
    I["price_history"] = price_history(rows, ends)
    if V.addendum2_on(I["addendum2"]) and ends:     # входы дополнения 2 собираются только при принятом дополнении: без файла входы прежние
        I["shares_check"] = shares_check_inputs(facts, I, cover_instance)
    if V.addendum3_on(I.get("addendum3")) and ends:     # входы дополнения 3 собираются только при принятом дополнении
        I["eps_numerator"] = eps_numerator_inputs(facts, I)
    return I


# ----------------------------------------------------------------------------- живая часть

def fetch_instance(cik, accn, ef):
    """Живьём: XBRL-экземпляр (*_htm.xml) документа accn из каталога документа на EDGAR. -> текст | None (нет такого файла)."""
    import urllib.request
    base = "https://www.sec.gov/Archives/edgar/data/%d/%s/" % (int(cik), accn.replace("-", ""))
    names = [i["name"] for i in ef._get(base + "index.json")["directory"]["item"]]
    inst = [n for n in names if n.endswith("_htm.xml")]
    if not inst:
        return None
    ef._throttle()
    req = urllib.request.Request(base + inst[0], headers={"User-Agent": ef.SEC_USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8")


def _tiingo(path, token, retries=2):
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request("https://api.tiingo.com/tiingo/daily/" + path, headers={"User-Agent": "Consilium valuation"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            last = str(e).replace(token, "***")[:160]
            time.sleep(1 + i)
    raise RuntimeError(last)


def tiingo_rows(ticker, token, as_of):
    start = (_d(as_of) - dt.timedelta(days=PRICE_DAYS)).isoformat()
    rows = _tiingo("%s/prices?startDate=%s&endDate=%s&token=%s" % (ticker, start, as_of, token), token)
    return {x["date"][:10]: (float(x["close"]) if x.get("close") is not None else None, float(x.get("splitFactor") or 1.0)) for x in rows}


def tiingo_exchange(ticker, token):
    return (_tiingo("%s?token=%s" % (ticker, token), token).get("exchangeCode") or "").strip()


def live_inputs(ticker, as_of, token):
    """Сеть: SEC (User-Agent из env SEC_USER_AGENT) и Tiingo. Любой сбой источника -> отказ в соответствующем входе, не подстановка."""
    micro = os.path.join(ROOT, sorted(d for d in os.listdir(ROOT) if d.startswith("CONSILIUM_REPO_v4_2_"))[-1], "microservice")
    if micro not in sys.path:
        sys.path.insert(0, micro)
    import edgar_facts as ef
    try:
        rows, exch = tiingo_rows(ticker, token, as_of), tiingo_exchange(ticker, token)
    except Exception as e:
        rows, exch = {}, ""
        print("Tiingo недоступен: %s" % e, file=sys.stderr)
    facts = subs = None
    cik = None
    try:
        cik = ef._resolve_cik(ticker)
        if cik:
            facts = ef._companyfacts(cik)
            subs = ef._get("https://data.sec.gov/submissions/CIK%s.json" % cik)
    except Exception as e:
        print("SEC недоступен: %s" % str(e)[:160], file=sys.stderr)
    inst = None
    if cik and facts and V.addendum2_on(addendum2_info()):      # дополнение 2: обложка читается из экземпляра XBRL документа расчёта (у значения есть класс)
        _, accn, _ = year_ends(facts, as_of)
        try:
            x = fetch_instance(cik, accn, ef) if accn else None
            inst = parse_instance(x, accn) if x else None
        except Exception as e:
            print("экземпляр XBRL %s недоступен: %s" % (accn, str(e)[:120]), file=sys.stderr)
    return build_inputs(ticker, as_of, facts, subs, rows, exch, cover_instance=inst)
