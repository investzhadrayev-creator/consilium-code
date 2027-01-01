#!/usr/bin/env python3
"""Квартальные показатели компаний из отчётности SEC (companyfacts) с происхождением каждого числа.

    python3 tools/quarterly_facts.py --as-of YYYY-MM-DD --tickers NVDA,META [--watchlist config/watchlist.csv]
                                     [--quarters 12] [--compact] --out-dir Reports/quarterly

Инструмент только читает SEC и пишет файлы данных. В оценки, вердикты и цены не подключён.
Сетевой код, фильтр as-of, таблицы тегов и обнаружение подтверждённых сплитов берутся из
CONSILIUM_REPO_v4_2_<новейший>/microservice/edgar_facts.py (не дублируются).

ГЛАВНЫЙ ИНВАРИАНТ: Missing != zero != default. Числа нет или его нельзя получить перечисленными
способами -- в файле НЕ ноль и не подстановка, а именованный отказ {field, quarter, reason}.
Отказ по одному полю не останавливает остальные.

Способ получения (method) пишется у КАЖДОГО числа:
  reported     -- квартальный факт есть в отчётности как есть (период 80-100 дней);
  fy_minus_9m  -- четвёртый квартал: годовое значение минус значение за девять месяцев того же года;
  ytd_diff     -- денежный поток (в отчётах нарастающим итогом): итог с начала года минус итог
                  предыдущего квартала; первый квартал -- reported.
  eps_diluted в четвёртом квартале (fy_minus_9m) помечается approx=true: прибыль на акцию не
  складывается по кварталам.

Первая публикация (first_*). У каждого числа и у каждого элемента sources: first_filed -- самая ранняя
дата подачи среди всех фактов того же тега, единицы и периода (start,end), прошедших фильтр форм и as-of;
first_accn, first_form -- из той же подачи; first_value и restated=true пишутся только если первое значение
отличается от текущего. Для расчётных способов (fy_minus_9m, ytd_diff) first_filed -- самая поздняя из
first_filed слагаемых (день, когда число впервые можно было посчитать), first_value -- та же арифметика над
первыми значениями. Нет filed у факта -- first_filed_refusal с причиной, даты по умолчанию нет.
Приведение к базе сплита restated не вызывает (сравнивается raw_value).

Режим «как было известно на дату» (--as-of): подачи позже даты отсекаются, в прогоне виден только тот
отчёт, который уже был опубликован. Для периода, поданного к этой дате один раз, значение прогона на
прошлую дату равно first_value (или value, если пересчёта не было) сегодняшнего прогона. Дата подачи
отчёта (10-Q/10-K) обычно ПОЗЖЕ пресс-релиза о результатах: first_filed -- верхняя граница момента, когда число
стало известно рынку, а не сам момент. Дата пресс-релиза здесь не собирается (отдельная задача).

--compact: у чисел method=reported, собранных из одного факта, массив sources не пишется (те же данные
лежат в самом значении: tag, unit, form, accn, filed, period_*, first_*). Расчётные способы и сумма двух
частей долга оставляют sources. Без флага вывод прежний плюс first_*.

Длинная история (--quarters 40): сетка строится из самих отчётов; у компании с короткой историей кварталов
меньше запрошенных, кварталов раньше самого раннего просто нет (не отказы по полям), это видно в сводке
покрытия («Кварталов в сетке», «Самый ранний квартал»).

derived_operating_income (#1316) -- операционная прибыль, которой нет в отчёте отдельной строкой (LLY, ASTS): считается из
СТРОК ТОГО ЖЕ отчёта двумя независимыми способами, число выдаётся только если они сошлись в пределах 0,5 %:
  значение = выручка - расходы (CostsAndExpenses, либо себестоимость + OperatingExpenses, либо перечисленные строки:
             себестоимость, НИОКР, приобретённые НИОКР в процессе, коммерческие и общие, реструктуризация);
  проверка = прибыль до налога - NonoperatingIncomeExpense.
Не сошлись / нет второго способа -- именованный отказ, подстановки нет. Банки (процентные и непроцентные строки без итога
«операционная прибыль») не вычисляются: отказ bank_operating_income_not_reported. Работает только там, где отчётный тег
отказал («нет факта за период», «нет ни одного факта по тегам»): заполненные значения не меняются.

Решения, принятые здесь (подробности -- в описании PR):
  * Один тег на поле на компанию (тег, покрывающий больше кварталов; при равенстве -- по приоритету
    таблицы). Подмешивания другого тега в соседний квартал нет: это тот же дефект «шва», что
    лечили в годовом коде (MA, v4.2.45).
  * Пересчёты: на один период берётся ПОСЛЕДНИЙ поданный на as-of факт (как _annual_merged).
  * shares_diluted за 4-й квартал: вычитанием из годового нельзя (среднее за год минус среднее за
    9 месяцев -- не число акций квартала) -> отказ, если факта «как есть» нет.
  * Нулевые revenue / gross_profit / operating_income считаются отсутствием (DROP_ZERO_FIELDS).
  * debt_total: LongTermDebt; иначе LongTermDebtNoncurrent + текущая часть ТОЛЬКО если есть обе
    части (в годовом коде недостающая часть подставляется нулём с флагом -- здесь это отказ).
"""
import argparse
import csv
import datetime as dt
import glob
import json
import math
import os
import re
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def _latest_repo_dir():
    dirs = glob.glob(os.path.join(ROOT, "CONSILIUM_REPO_v4_2_*"))
    keyed = []
    for d in dirs:
        m = re.search(r"v4_2_(\d+)$", d)
        if m:
            keyed.append((int(m.group(1)), d))
    return max(keyed)[1] if keyed else None


_REPO = _latest_repo_dir()
if _REPO is None:
    raise SystemExit("нет каталога CONSILIUM_REPO_v4_2_*")
sys.path.insert(0, os.path.join(_REPO, "microservice"))
import edgar_facts as ef   # noqa: E402

FLOW_FIELDS = ["revenue", "gross_profit", "operating_income", "pretax_income", "net_income", "eps_diluted",
               "shares_diluted", "ocf", "capex"]
STOCK_FIELDS = ["receivables", "inventory", "cash", "short_term_investments", "debt_total",
                "shares_outstanding", "short_term_debt_securities", "short_term_equity_securities", "equity"]
ALL_FIELDS = FLOW_FIELDS + STOCK_FIELDS
SPECIAL_FIELDS = ("debt_total", "shares_outstanding", "equity")     # свой путь чтения, общей таблицы тегов нет
CASHFLOW_FIELDS = {"ocf", "capex"}          # в 10-Q идут нарастающим итогом
NOT_SUBTRACTABLE = {"shares_diluted"}       # среднее за год - среднее за 9 мес. не равно среднему за квартал

TAGS = {f: list(ef.DURATION_TAGS[f]) for f in
        ("revenue", "gross_profit", "operating_income", "net_income", "ocf", "capex")}
# Только разводнённое среднее; «базовое» -- другой показатель, подставлять его под имя diluted нельзя.
TAGS["shares_diluted"] = ["WeightedAverageNumberOfDilutedSharesOutstanding",
                          "WeightedAverageNumberOfShareOutstandingBasicAndDiluted"]
TAGS["eps_diluted"] = ["EarningsPerShareDiluted"]
# Прибыль до налогов -- ОТДЕЛЬНЫЙ показатель, операционную прибыль не заменяет. Domestic+Foreign не
# складываем: по живым данным (диагноз 2026-12-18) эти теги только годовые, квартальных нет.
TAGS["pretax_income"] = ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                         "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"]
TAGS["receivables"] = ["AccountsReceivableNetCurrent", "ReceivablesNetCurrent"]
TAGS["inventory"] = ["InventoryNet"]
TAGS["cash"] = list(ef.INSTANT_TAGS["cash"])
TAGS["short_term_investments"] = list(ef.INSTANT_TAGS["short_term_investments"])
# (#1358) Долговые бумаги и котируемые акции -- РАЗНЫЕ ряды, друг в друга и в short_term_investments не складываются.
# Старый ряд short_term_investments не меняется. Общие теги только «Current»; без явной строки отчёта (EXPLICIT_LINES)
# тег, не называющий текущую часть баланса, не берётся.
TAGS["short_term_debt_securities"] = ["AvailableForSaleSecuritiesDebtSecuritiesCurrent", "DebtSecuritiesCurrent"]
TAGS["short_term_equity_securities"] = ["EquitySecuritiesFVNICurrent"]
# (#1358) Явная строка отчёта по компании. Дополняет, не заменяет: значения, которые поле уже имело, не меняются;
# valid_from_end -- самый ранний конец периода, где подпись подтверждена отчётом; раньше строка не применяется.
# Строка заполняет только клетки, где прежний путь дал отказ. line_verified_accn -- отчёты, по которым подпись строки
# прочитана на лицевой странице (R-страница отчёта SEC), а не угадана по имени тега.
EXPLICIT_LINES = {
    ("LLY", "capex"): {
        "tags": ["PaymentsToAcquireOtherPropertyPlantAndEquipment"],
        "line": "Purchases of property and equipment", "includes": ["основные средства"],
        "separate_lines_not_included": ["Purchases of in-process research and development (PaymentsToAcquireInProcessResearchAndDevelopment)",
                                        "Purchases of noncurrent investments", "Cash paid for acquisitions, net of cash acquired"],
        "line_verified_accn": ["0000059478-26-000108", "0000059478-26-000013"], "valid_from_end": "2023-03-31"},
    ("MELI", "capex"): {
        "tags": ["PaymentsToAcquireProductiveAssets"],
        "line": "Investments in property and equipment, intangible assets and intangible assets at fair value",
        "includes": ["основные средства", "нематериальные активы", "нематериальные активы по справедливой стоимости"],
        "separate_lines_not_included": ["Purchases of investments", "Changes in loans receivable, net"],
        "scope_note": "охват шире, чем у тега PaymentsToAcquirePropertyPlantAndEquipment в более ранних кварталах (только основные средства): "
                      "на 2024-03-31 тега расходятся (146000000 против 148000000), шов не проверен",
        "line_verified_accn": ["0001099590-26-000029", "0001099590-26-000006"], "valid_from_end": "2024-12-31"},
    ("NVDA", "short_term_equity_securities"): {
        "tags": ["EquitySecuritiesFvNi"],
        "line": "Marketable equity securities (оборотные активы)", "includes": ["котируемые акции"],
        "separate_lines_not_included": ["Marketable debt securities (тег DebtSecuritiesCurrent -- ряд short_term_debt_securities)",
                                        "Non-marketable securities"],
        "line_verified_accn": ["0001045810-26-000101"], "valid_from_end": "2026-01-25"},
    ("NVDA", "short_term_debt_securities"): {
        "tags": ["DebtSecuritiesCurrent"],
        "line": "Marketable debt securities (оборотные активы)", "includes": ["долговые бумаги"],
        "separate_lines_not_included": ["Marketable equity securities (ряд short_term_equity_securities)"],
        "line_verified_accn": ["0001045810-26-000101"], "valid_from_end": "2026-01-25"},
}
CAPEX_RECON_TOL = 0.01
UNITS = {"eps_diluted": ["USD/shares"], "shares_diluted": ["shares"]}
DROP_ZERO = set(ef.DROP_ZERO_FIELDS)
COVER = ("dei", "EntityCommonStockSharesOutstanding")
RECON_TOL = 0.20     # тот же порог, что в edgar_facts() (RECON_TOL)
QDAYS = 91.3125


class Refuse(Exception):
    """Именованный отказ: причина обязательна, значения нет. name -- машинное имя вида отказа (необязательно)."""

    def __init__(self, msg, name=None, extra=None):
        super().__init__(msg)
        self.name = name
        self.extra = extra      # (#1365) дополнительные ключи отказа (state, face_page); в сумму/значение не попадают


def _d(s):
    return dt.date.fromisoformat(s)


def _plus1(s):
    return (_d(s) + dt.timedelta(days=1)).isoformat()


def _forms_ok(f):
    return str(f.get("form", "")).startswith(("10-K", "10-Q"))


def _idx(days):
    """Сколько кварталов в периоде длиной days, либо None (период не кратен кварталу)."""
    if days is None:
        return None
    n = round(days / QDAYS)
    if n < 1 or n > 4:
        return None
    if n == 1:
        return 1 if 80 <= days <= 100 else None
    if abs(days - n * QDAYS) <= 12:
        return n
    # 52/53-недельный год (COST): кварталы 1-3 по 12 недель, итоги с начала года 24 и 36 недель
    # (ef._days не включает последний день: 12 недель = 83, 24 = 167, 36 = 251).
    if n in (2, 3) and abs(days - (n * 84 - 1)) <= 3:
        return n
    return None


def _unit_rows(facts, taxonomy, tag, field):
    units = ef._concept(facts, taxonomy, tag)
    if not units:
        return [], None
    for u in UNITS.get(field, ["USD", "shares", "pure", "USD/shares"]):
        if u in units:
            return [dict(f, _unit=u) for f in units[u]], u
    return [], None


def _first_info(group):
    """Самая ранняя подача среди всех фактов одного периода (после фильтров форм и as-of).
    Нет filed хотя бы у одного факта группы -- раннюю подачу установить нельзя: именованный отказ,
    даты «по умолчанию» нет. Две самые ранние подачи в один день с разными значениями --
    дата известна, значение нет (first_value_refusal)."""
    if any(not f.get("filed") for f in group):
        return {"first_filed_refusal": "у факта нет даты подачи (filed): самую раннюю подачу установить нельзя"}
    first = min(f["filed"] for f in group)
    top = [f for f in group if f["filed"] == first]
    out = {"first_filed": first, "first_accn": top[0].get("accn"), "first_form": top[0].get("form")}
    if len({f["val"] for f in top}) > 1:
        out["first_value_refusal"] = "в самую раннюю дату подачи поданы два разных значения: однозначного первого значения нет"
    else:
        out["first_value"] = top[0]["val"]
    return out


class _Series:
    """Факты одного тега: по ключу (start,end) -- последний поданный. Пересчёт одного периода
    в нескольких отчётах: побеждает более поздняя подача (на as-of фильтр уже применён).
    К выбранному факту прикладывается _first -- сведения о самой ранней подаче того же периода."""

    def __init__(self, rows, drop_zero):
        by, self.zero_ends, self.conflicts = {}, set(), set()
        groups = {}
        for f in rows:
            if not _forms_ok(f) or f.get("end") is None or f.get("val") is None:
                continue
            if drop_zero and f["val"] == 0:
                self.zero_ends.add(f["end"])
                continue
            k = (f.get("start"), f["end"])
            groups.setdefault(k, []).append(f)
            cur = by.get(k)
            if cur is None or (f.get("filed") or "") > (cur.get("filed") or ""):
                by[k] = f
        for k, g in groups.items():
            # спор «два значения в один день» -- только если он в ПОСЛЕДНЕЙ подаче (выбранной); спор более
            # ранней подачи, которую позже перекрыл пересчёт, текущее число не делает неоднозначным
            if any((f.get("filed") or "") == (by[k].get("filed") or "") and f["val"] != by[k]["val"] for f in g):
                self.conflicts.add(k)
        self.groups = groups
        self.by = {k: dict(f, _first=_first_info(groups[k])) for k, f in by.items()}

    def dur(self):
        return [f for (s, e), f in self.by.items() if s is not None]

    def at_end(self, end):
        return [f for (s, e), f in self.by.items() if e == end and s is not None]

    def instant(self, end):
        got = [f for (s, e), f in self.by.items() if e == end and s is None]
        return got[0] if got else None


def _first_union(f, first_sers):
    """Первая публикация периода факта f среди подач под ЛЮБЫМ тегом из first_sers (теги поля, прошедшие
    сверку шва для компании). Без шва first_sers -- серия самого факта, результат прежний."""
    if not first_sers:
        return f
    k = (f.get("start"), f.get("end"))
    group = [r for ser in first_sers for r in ser.groups.get(k, [])]
    return dict(f, _first=_first_info(group)) if group else f


def _src(f, tag, role=None):
    d = {"tag": tag, "unit": f.get("_unit"), "form": f.get("form"), "accn": f.get("accn"),
         "filed": f.get("filed"), "start": f.get("start"), "end": f.get("end"), "value": f.get("val")}
    if role:
        d["role"] = role
    fi = f.get("_first") or {}
    for k in ("first_filed", "first_accn", "first_form", "first_filed_refusal", "first_value_refusal"):
        if k in fi:
            d[k] = fi[k]
    if "first_value" in fi and fi["first_value"] != f.get("val"):
        d["first_value"] = fi["first_value"]
        d["restated"] = True
    return d


BASIS_MISMATCH_REFUSAL = "один из операндов разности пересчитан после подачи, а у другого нет первого опубликованного значения: однозначного числа нет"
BASIS_UNVERIFIED_REASON = "состав периодов не проверен: нет сведений о первой подаче"
BASIS_RESTATED_NO_FIRST_REFUSAL = "операнд помечен как пересчитанный, но его первого значения нет: базу восстановить нельзя"


def _operand_name(src, is_annual):
    """Словами: какой операнд разности (для текста отказа и пометки)."""
    if src.get("role") == "minuend":
        return "год" if is_annual else "нарастающий итог с начала года"
    return "девять месяцев" if is_annual else "предыдущий нарастающий итог"


def _lacks_first(src):
    """Про операнд нет сведений о первом значении: нет даты первой подачи, либо спор значений в первый день."""
    return "first_filed" not in src or "first_value_refusal" in src


def _flow_value(ser, tag, field, end, first_sers=None):
    """(number, qstart) либо Refuse. end -- конец квартала."""
    # 1) reported
    rep = [f for f in ser.at_end(end) if _idx(ef._days(f["start"], f["end"])) == 1]
    if rep:
        f = rep[0]
        if (f["start"], end) in ser.conflicts:
            raise Refuse("два разных значения поданы в один день: однозначного числа нет")
        return {"value": f["val"], "method": "reported", "sources": [_src(_first_union(f, first_sers), tag)]}, f["start"]
    # 2) разность нарастающих итогов / год минус девять месяцев
    ytd = [f for f in ser.at_end(end) if (_idx(ef._days(f["start"], f["end"])) or 0) >= 2]
    if not ytd:
        raise Refuse("нет факта за период")
    y = sorted(ytd, key=lambda f: f["start"])[0]           # самый длинный период с этим концом
    n = _idx(ef._days(y["start"], y["end"]))
    is_annual = n == 4
    if field not in CASHFLOW_FIELDS and not is_annual:
        raise Refuse("нет факта за период (поле не нарастающее, за 2-й/3-й квартал есть только итог с начала года)")
    if field in NOT_SUBTRACTABLE:
        raise Refuse("среднее число акций за квартал нельзя получить вычитанием годового и девятимесячного; факта «как есть» нет")
    prev = [f for f in ser.dur() if f["start"] == y["start"] and f["end"] < end
            and _idx(ef._days(f["start"], f["end"])) == n - 1]
    if not prev:
        raise Refuse("нет значения за %s для вычитания" % ("девять месяцев" if is_annual else "предыдущий период с начала года"))
    p = sorted(prev, key=lambda f: f["end"])[-1]
    if (y["start"], end) in ser.conflicts or (p["start"], p["end"]) in ser.conflicts:
        raise Refuse("два разных значения поданы в один день: однозначного числа нет")
    qstart = _plus1(p["end"])
    qlen = ef._days(qstart, end) + 1
    # 16/17-недельный 4-й квартал допустим только как «год минус три квартала»; длинный остаток
    # возможен лишь при 12-недельной сетке (_idx), иначе остаток <= 105 дней.
    long_q4 = is_annual and 105 < qlen <= 119
    if not (80 <= qlen <= 105 or long_q4):
        raise Refuse("длина полученного квартала неправдоподобна (%d дн.)" % qlen)
    method = "fy_minus_9m" if is_annual else "ytd_diff"
    ys, ps = _src(_first_union(y, first_sers), tag, "minuend"), _src(_first_union(p, first_sers), tag, "subtrahend")
    out = {"value": y["val"] - p["val"], "method": method, "sources": [ys, ps]}
    # (#1524) Разность допустима только из операндов ОДНОЙ базы. Отказ -- только когда один операнд пересчитан (restated),
    # а первого опубликованного значения нет у него самого или у другого: базу не восстановить. Если пересчёта нет ни у одного
    # операнда, смешения баз нет -- прежнее поведение, значение из поданных чисел. Причина отказа берётся из first_*_refusal.
    # (#1556 п.3) restated ⇒ first_value: операнд, помеченный пересчитанным, обязан нести первое значение; иначе именованный отказ, не ys["value"].
    for s_ in (ys, ps):
        if "restated" in s_ and "first_value" not in s_:
            raise Refuse("%s (операнд «%s»)" % (BASIS_RESTATED_NO_FIRST_REFUSAL, _operand_name(s_, is_annual)), name="basis_restated_without_first_value")
    restated = [s_ for s_ in (ys, ps) if "restated" in s_]
    nofirst = [s_ for s_ in (ys, ps) if _lacks_first(s_)]
    if nofirst and restated:
        # (#1556 п.2) Текст называет операнд без первого значения и говорит, пересчитан ли он (он не пересчитан: restated требует first_value),
        # и какой операнд пересчитан; причина -- из first_filed_refusal / first_value_refusal.
        parts = []
        for s_ in nofirst:
            why_ = s_.get("first_filed_refusal") or s_.get("first_value_refusal") or "нет сведений о первой подаче"
            parts.append("у операнда «%s» нет первого значения (%s); он %s" % (_operand_name(s_, is_annual), why_, "пересчитан" if "restated" in s_ else "не пересчитан"))
        parts += ["операнд «%s» пересчитан" % _operand_name(s_, is_annual) for s_ in restated]
        raise Refuse("%s: %s" % (BASIS_MISMATCH_REFUSAL, "; ".join(parts)), name="basis_mismatch_no_first_value")
    if len(restated) == 1:
        # пересчитан только один операнд, у другого первая подача известна и он не пересчитан: квартал из первых значений обоих
        out["mixed_value"] = out["value"]
        out["value"] = ys.get("first_value", ys["value"]) - ps.get("first_value", ps["value"])
        out["quarter_basis"], out["basis_mismatch"] = "first_published", True
    # (#1558 п.2) Оба операнда пересчитаны (restated), но текущие значения взяты из разных отчётов: пометку НЕ ставим. По данным (201 файл
    # 2026-12-30) таких ячеек 626 из 15583 разностей, и у 621 из них даты подачи текущих значений разные: 10-K и следующий за ним 10-Q (350),
    # два 10-Q (258) -- это штатный вид, а не признак смешения; пометка встала бы почти у каждой такой ячейки и перестала бы что-либо значить.
    elif nofirst:
        # (#1556 п.1) пересчёта нет ни у одного операнда, но о первой подаче хотя бы одного ничего не известно: смешение не доказано, число остаётся,
        # ячейка помечена. Отказа нет.
        out["basis_unverified"] = True
        out["basis_unverified_reason"] = BASIS_UNVERIFIED_REASON + " (операнд «%s»)" % "»; «".join(_operand_name(s_, is_annual) for s_ in nofirst)
    if field == "revenue" and out["value"] < 0:
        raise Refuse("выручка квартала после вычитания отрицательна (%s, способ %s, база: %s): числа нет"
                     % (out["value"], method, out.get("quarter_basis") or "как поданы"), name="negative_revenue")
    if field == "eps_diluted" and method == "fy_minus_9m":
        out["approx"] = True
    if long_q4:
        out["period_days"] = qlen      # квартал длиннее 13 недель: сравнивать с соседними осторожно
    return out, qstart


def _last_val(ser, field, end):
    """Значение поля в квартале end (число или None) -- только для сравнения конкурирующих тегов."""
    if end is None:
        return None
    try:
        return _flow_value(ser, "", field, end)[0]["value"]
    except Refuse:
        return None


def _instant_value(ser, tag, end, first_sers=None):
    f = ser.instant(end)
    if not f:
        raise Refuse("нет факта на конец периода")
    if (None, end) in ser.conflicts:
        raise Refuse("два разных значения поданы в один день: однозначного числа нет")
    return {"value": f["val"], "method": "reported", "sources": [_src(_first_union(f, first_sers), tag)]}


DEBT_NOT_FOUND = "debt_not_found"
DEBT_RECONCILE_FAILED = "debt_reconcile_failed"
DEBT_PARTS_MISMATCH = "debt_parts_from_different_filings"
DEBT_ZERO_CONTRADICTED = "debt_zero_contradicted"
DEBT_TOL = 0.01      # сверка частей с итогом того же отчёта: расхождение больше 1 % -- отказ
# (#1358) Наборы «долгосрочная часть + краткосрочная часть» ОДНОГО баланса сверх прежних тегов таблицы edgar_facts.
# Берутся только если ОБЕ части поданы на эту дату тем же отчётом; check -- итог того же отчёта (если подан на дату).
# Аренда в сумму не входит. Облигации/займы отдельными рядами не прибавляются: SeniorNotes -- детализация, а не часть.
DEBT_SETS = [
    {"name": "noncurrent+short_term_borrowings", "noncurrent": ["LongTermDebtNoncurrent"], "current": ["ShortTermBorrowings"],
     "check": ["NotesPayable", "DebtLongtermAndShorttermCombinedAmount"]},
    {"name": "notes_and_loans_noncurrent+notes_payable_current", "noncurrent": ["LongTermNotesAndLoans"],
     "current": ["NotesPayableCurrent"], "check": ["DebtLongtermAndShorttermCombinedAmount"]},
]
# Теги долга, которые на дату есть, но в сумму НЕ взяты: нужны, чтобы причина отказа называла, что именно лежит в отчёте.
DEBT_UNTAKEN = {
    "ConvertibleLongTermNotesPayable": "только долгосрочная часть конвертируемых нот; текущей части тега нет",
    "ConvertibleNotesPayable": "одна часть конвертируемых нот; второй части того же баланса нет",
    "ConvertibleDebtCurrent": "только краткосрочная часть; долгосрочной нет",
    "ConvertibleDebtNoncurrent": "только долгосрочная часть; краткосрочной нет",
    "LongTermNotesPayable": "одна часть долга; второй части того же баланса нет",
    "NotesPayable": "итог без состава, самостоятельно не берётся",
    "NotesPayableCurrent": "только краткосрочная часть",
    "LongTermNotesAndLoans": "только долгосрочная часть",
    "ShortTermBorrowings": "только краткосрочная часть",
    "LineOfCredit": "одна кредитная линия, не весь долг",
    "LongTermLineOfCredit": "одна кредитная линия, не весь долг",
    "SeniorNotes": "детализация внутри долга, не часть",
    "OtherLongTermDebt": "детализация внутри долга, не часть",
    "LongTermDebtAndCapitalLeaseObligations": "включает финансовую аренду; отделить аренду по тегам нельзя",
    "LongTermDebtAndCapitalLeaseObligationsCurrent": "включает финансовую аренду; отделить аренду по тегам нельзя",
    "DebtAndCapitalLeaseObligations": "включает финансовую аренду; отделить аренду по тегам нельзя",
    "LongTermDebtNoncurrent": "только долгосрочная часть; текущей части в отчёте нет",
    "LongTermDebtCurrent": "только краткосрочная часть; долгосрочной в отчёте нет",
}
LEASE_TAGS = ["FinanceLeaseLiability", "FinanceLeaseLiabilityNoncurrent", "FinanceLeaseLiabilityCurrent"]


def _debt_one(facts, end, tags):
    for tag in tags:
        rows, _u = _unit_rows(facts, "us-gaap", tag, "debt")
        s = _Series(rows, False).instant(end)
        if s:
            return tag, s
    return None, None


def _debt_leases(facts, end):
    """Финансовая аренда на ту же дату: в долг НЕ входит, указывается отдельно (если есть)."""
    out = []
    for tag in LEASE_TAGS:
        t, f = _debt_one(facts, end, [tag])
        if f:
            out.append({"tag": t, "value": f["val"], "accn": f.get("accn"), "form": f.get("form"), "filed": f.get("filed"),
                        "not_in_debt_total": True})
    return out


def _debt_untaken(facts, end):
    out = []
    for tag, why in DEBT_UNTAKEN.items():
        t, f = _debt_one(facts, end, [tag])
        if f:
            out.append("%s=%s (accn %s): не взят, %s" % (t, f["val"], f.get("accn"), why))
    return out


def _debt_state(res):
    res["state"] = "no_debt" if res["value"] == 0 else "debt"
    return res


def _debt_all_tags():
    tags = list(ef.DEBT_FULL_LT) + list(ef.DEBT_NONCURRENT) + list(ef.DEBT_CUR) + list(ef.DEBT_COMBINED)
    for st in DEBT_SETS:
        tags += st["noncurrent"] + st["current"] + st["check"]
    tags += list(DEBT_UNTAKEN)
    return list(dict.fromkeys(tags))


def _debt_positive(facts, end):
    """(#1358-доработка) Все теги долга, которые на эту дату БОЛЬШЕ нуля: их наличие опровергает ноль другого тега."""
    out = []
    for tag in _debt_all_tags():
        t, f = _debt_one(facts, end, [tag])
        if f and f["val"] > 0:
            out.append({"tag": t, "value": f["val"], "accn": f.get("accn")})
    return out


def _debt_assemble(facts, end):
    """Полный набор ОДНОГО баланса (обе части одним отчётом): LongTermDebtNoncurrent + текущая часть, затем DEBT_SETS.
    Возвращает (res, None) или (None, причина). Итоговый тег другой базы (DEBT_COMBINED) набором не считается."""
    nt, nonc = _debt_one(facts, end, ef.DEBT_NONCURRENT)
    ct, cur = _debt_one(facts, end, ef.DEBT_CUR)
    why = []
    if nonc and cur:
        if nonc.get("accn") == cur.get("accn"):
            return {"value": nonc["val"] + cur["val"], "method": "reported",
                    "sources": [_src(nonc, nt, "noncurrent"), _src(cur, ct, "current")],
                    "basis": {"kind": "sum_of_parts", "tags": [nt, ct]}}, None
        why.append("%s и %s поданы разными отчётами (%s, %s)" % (nt, ct, nonc.get("accn"), cur.get("accn")))
    for st in DEBT_SETS:
        a_t, a = _debt_one(facts, end, st["noncurrent"])
        b_t, b = _debt_one(facts, end, st["current"])
        if not (a and b):
            continue
        if a.get("accn") != b.get("accn"):
            why.append("%s и %s поданы разными отчётами (%s, %s)" % (a_t, b_t, a.get("accn"), b.get("accn")))
            continue
        total = a["val"] + b["val"]
        c_t, c = _debt_one(facts, end, st["check"])
        if c and c.get("accn") == a.get("accn") and abs(total - c["val"]) / max(abs(c["val"]), 1) > DEBT_TOL:
            why.append("набор %s не сошёлся с итогом %s %s того же отчёта" % (st["name"], c_t, c["val"]))
            continue
        res = {"value": total, "method": "reported", "composition": st["name"],
               "sources": [_src(a, a_t, "noncurrent"), _src(b, b_t, "current")],
               "basis": {"kind": "set", "name": st["name"], "tags": [a_t, b_t]}}
        if c and c.get("accn") == a.get("accn"):
            res["reconciled_to"] = {"tag": c_t, "value": c["val"], "accn": c.get("accn")}
        return res, None
    return None, "; ".join(why) if why else "полного набора частей одного баланса на эту дату нет"


def _debt_zero_rule(facts, end, res):
    """Правило нуля (#1358, доработка): ноль итогового тега или обеих частей -- «долга нет» только если на ту же дату
    ни один другой тег долга не больше нуля. Есть противоречие: собирается полный набор одного баланса -- берётся его
    сумма (ноль остаётся в superseded_zero); не собирается -- отказ debt_zero_contradicted с перечнем тегов и accn."""
    if res["value"] != 0:
        return res
    contra = _debt_positive(facts, end)
    if not contra:
        return res
    zero_src = [{"tag": s_["tag"], "value": s_["value"], "accn": s_["accn"]} for s_ in res["sources"]]
    listing = "; ".join("%s=%s (accn %s)" % (c["tag"], c["value"], c["accn"]) for c in contra)
    full, why = _debt_assemble(facts, end)
    if full is None or full["value"] <= 0:
        raise Refuse("ноль %s опровергнут другими тегами долга на ту же дату: %s; полный набор одного баланса не собирается (%s); "
                     "«долга нет» не ставится, число не выдаётся"
                     % ("; ".join("%s=%s (accn %s)" % (z["tag"], z["value"], z["accn"]) for z in zero_src), listing,
                        why or "сумма набора не больше нуля"), DEBT_ZERO_CONTRADICTED)
    full["superseded_zero"] = zero_src
    full["contradicted_by"] = contra
    return full


def _debt(facts, end, face=None):
    """Три состояния (#1358): долг N (state=debt) / долга нет (state=no_debt: итоговый тег или обе части РАВНЫ НУЛЮ в отчёте) /
    не найдено (отказ debt_not_found с причиной). Отсутствие тега «долга нет» НЕ значит."""
    ft, full = _debt_one(facts, end, ef.DEBT_FULL_LT)
    nt, nonc = _debt_one(facts, end, ef.DEBT_NONCURRENT)
    ct, cur = _debt_one(facts, end, ef.DEBT_CUR)
    if full and nonc and cur:
        comp = nonc["val"] + cur["val"]
        if full["val"] and abs(comp - full["val"]) / max(abs(full["val"]), 1) > RECON_TOL:
            raise Refuse("долг спорный: LongTermDebt %s расходится с суммой частей %s больше чем на 20%% (debt_uncertain)"
                         % (full["val"], comp))
    leases = _debt_leases(facts, end)

    def done(res):
        res = _debt_zero_rule(facts, end, res)
        if leases:
            res["excluded_leases"] = leases
        return _debt_state(res)
    if full:
        return done({"value": full["val"], "method": "reported", "sources": [_src(full, ft)],
                     "basis": {"kind": "total_tag", "tag": ft}})
    if nonc and cur:
        return done({"value": nonc["val"] + cur["val"], "method": "reported",
                     "sources": [_src(nonc, nt, "noncurrent"), _src(cur, ct, "current")],
                     "basis": {"kind": "sum_of_parts", "tags": [nt, ct]}})
    part_only = (nt if nonc else ct) if (nonc or cur) else None
    ct2, comb = _debt_one(facts, end, ef.DEBT_COMBINED)
    if comb and not part_only:      # при известной одной части итоговый тег, как раньше, не берётся (иная база: AVGO)
        return done({"value": comb["val"], "method": "reported", "sources": [_src(comb, ct2)],
                     "basis": {"kind": "total_tag", "tag": ct2}})
    for st in DEBT_SETS:
        a_t, a = _debt_one(facts, end, st["noncurrent"])
        b_t, b = _debt_one(facts, end, st["current"])
        if not (a and b):
            continue
        if a.get("accn") != b.get("accn"):
            raise Refuse("части долга (%s, %s) поданы разными отчётами (%s, %s): сумма одного баланса не установлена"
                         % (a_t, b_t, a.get("accn"), b.get("accn")), DEBT_PARTS_MISMATCH)
        total = a["val"] + b["val"]
        c_t, c = _debt_one(facts, end, st["check"])
        if c and c.get("accn") == a.get("accn") and abs(total - c["val"]) / max(abs(c["val"]), 1) > DEBT_TOL:
            raise Refuse("сверка не сошлась (failed): %s %s + %s %s = %s, итог того же отчёта %s = %s, расхождение больше 1%% (accn %s)"
                         % (a_t, a["val"], b_t, b["val"], total, c_t, c["val"], a.get("accn")), DEBT_RECONCILE_FAILED)
        res = {"value": total, "method": "reported", "composition": st["name"],
               "sources": [_src(a, a_t, "noncurrent"), _src(b, b_t, "current")],
               "basis": {"kind": "set", "name": st["name"], "tags": [a_t, b_t]}}
        if c and c.get("accn") == a.get("accn"):
            res["reconciled_to"] = {"tag": c_t, "value": c["val"], "accn": c.get("accn")}
        return done(res)
    other = _debt_untaken(facts, end)
    if part_only:
        old = "есть только одна часть долга (%s); недостающую часть нулём не подставляем" % part_only
    else:
        old = ("не найдено: нет факта на конец периода (ни полного долга, ни его частей); отсутствие тега не означает «долга нет»"
               + ("; в отчёте есть: " + "; ".join(other) if other else "; других тегов долга на эту дату нет"))
    if face is None:                # чтения лицевой страницы нет (старый путь): прежний отказ
        raise Refuse(old, DEBT_NOT_FOUND)
    lt_t, lt = _debt_one(facts, end, SINGLE_LT_TAGS)
    if lt and not cur:              # (#1365) в тегах только долгосрочная часть: смотрим баланс
        return _debt_face_single(facts, end, lt_t, lt, face, old, done)
    accn = (cur or {}).get("accn") or face.get("hint")
    return _debt_face_refusal(facts, end, part_only, accn, face, old, other)

# ---------------------------------------------------------------------------------------------
# (#1365) Лицевая страница баланса того же отчёта (R-страница SEC по accn). Тегов «только одна часть долга» мало, чтобы отличить
# «краткосрочной части у компании нет» от «её нет в тегах»: это видно только в самом балансе. Страница читается, строки
# обязательств и их теги записываются рядом с числом. Недостающая часть нулём не подставляется нигде.
FACE_NOT_READ = "debt_face_page_unreadable"
FACE_NO_DEBT_LINE = "no_debt_line_on_balance"        # состояние: на лицевой странице нет ни одной строки долга; это НЕ no_debt
FACE_CUR_LINE = "debt_current_line_on_balance_not_in_tags"
FACE_LT_AMBIG = "debt_face_lt_lines_ambiguous"
FACE_LINE_MISMATCH = "debt_face_line_not_matching_fact"
FACE_ZERO_SINGLE = "debt_single_line_zero_not_asserted"
FACE_NOTE_DIVERGES = "debt_note_diverges_from_face_line"
MAY_BE_IN_OTHER = "current_part_may_be_in_other"
FACE_SUM_KIND = "face_lines_sum"                     # (#1372) basis.kind: сумма строк долга одной страницы
FACE_SUM_TOTAL = "debt_face_sum_not_matching_total"  # (#1372) сумма строк не сошлась с итогом долга того же отчёта
REASON_LABEL_CURRENT = "label_says_current_portion_exists"          # (#1372) подпись строки сама говорит, что текущая часть вынесена
REASON_OTHER_LINE = "other_current_liabilities_line_on_balance"      # строка прочих/смешанных краткосрочных обязательств
LABEL_CURRENT_PORTION = re.compile(r"\b(net\s+of|less|excluding|excl\.?|exclusive\s+of|without)\s+(the\s+)?(current|short[\s-]*term)\b", re.I)
FACE_MIXED_LABEL = re.compile(r"accounts\s+payable\s+and\s+accrued", re.I)     # «Accounts payable and accrued liabilities» (SNPS): в смешанной строке может лежать текущая часть
# теги, под которыми подают ИТОГ, а не часть: две строки с такими тегами вместе не складываются
FACE_TOTAL_LIKE_TAGS = {"LongTermDebt", "DebtLongtermAndShorttermCombinedAmount", "DebtAndCapitalLeaseObligations", "DebtInstrumentCarryingAmount",
                        "LongTermDebtFairValue", "LongTermDebtGross", "DebtCurrentAndNoncurrent"}
FACE_TOL = DEBT_TOL
DISCOUNT_TAG = "DebtInstrumentUnamortizedDiscountPremiumAndDebtIssuanceCostsNet"   # (#1384) неамортизированный дисконт и расходы по выпуску
FACE_SCALES = {"thousands": 1e3, "millions": 1e6, "billions": 1e9}
FACE_TITLE_OK = re.compile(r"balance\s+sheets?|financial\s+(condition|position)|statements?\s+of\s+condition|assets\s+and\s+liabilities", re.I)
FACE_TITLE_NO = re.compile(r"parenthetical|details|narrative|policies|tables?\s*\)?$", re.I)
FACE_TOTAL_TAGS = {"LiabilitiesCurrent", "Liabilities", "LiabilitiesNoncurrent"}
FACE_EQUITY_TAGS = {"StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
                    "LiabilitiesAndStockholdersEquity", "StockholdersEquityAbstract", "RedeemablePreferredStockCarryingAmount"}
FACE_DEBT_TAG = re.compile(r"(Debt|NotesPayable|NotesAndLoans|Borrowings|LineOfCredit|LoansPayable|Debentures|ConvertibleNotes|"
                           r"SeniorNotes|CreditFacilit)")
FACE_DEBT_LABEL = re.compile(r"\b(debt|notes?|borrowings?|loans?|credit\s+facilit\w*|line\s+of\s+credit|debentures?|convertible)\b", re.I)
FACE_NOT_DEBT_TAG = re.compile(r"OtherThan|DebtIssuanceCost|InterestPayable|DebtSecurities")
FACE_NOT_DEBT_LABEL = re.compile(r"preferred|stock|equity|receivable|warrant|derivative|deposit", re.I)
FACE_OTHER_LABEL = re.compile(r"\bother\b", re.I)
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _face_text(h):
    import html as _html
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<br\s*/?>", " | ", h)))).strip()


def _face_number(txt):
    t = re.sub(r"[\s$]", "", txt)
    if not t:
        return None
    if re.fullmatch(r"[—–-]+", t):
        return 0.0
    m = re.fullmatch(r"(\()?(-?[\d,]*\.?\d+)\)?", t)
    if not m:
        return None
    v = float(m.group(2).replace(",", ""))
    return -v if m.group(1) else v


def parse_face_page(html_text):
    """R-страница -> {title, scale, dates, rows}. rows: label, tag (без префикса таксономии), prefix, values (None -- ячейка пуста)."""
    import html as _html
    mt = re.search(r'<th class="tl"[^>]*>(.*?)</th>', html_text, re.S)
    title = _face_text(mt.group(1)) if mt else ""
    ms = re.search(r"\$\s*in\s+(Thousands|Millions|Billions)", title, re.I)
    scale = FACE_SCALES[ms.group(1).lower()] if ms else (1.0 if re.search(r"USD\s*\(\$\)", title) else None)
    dates = []
    for h in re.findall(r'<th class="th"[^>]*>(.*?)</th>', html_text, re.S):
        m = re.search(r"([A-Za-z]{3,})\.?\s+(\d{1,2}),\s+(\d{4})", _face_text(h))
        dates.append("%s-%02d-%02d" % (m.group(3), _MONTHS[m.group(1)[:3].lower()], int(m.group(2))) if m and m.group(1)[:3].lower() in _MONTHS else None)
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html_text, re.S):
        tds = re.findall(r"<td([^>]*)>(.*?)</td>", tr, re.S)
        if not tds or not re.search(r'class="pl\b', tds[0][0]):
            continue
        tds = tds[:1] + [x for x in tds[1:] if not re.search(r'class="th\b', x[0])]     # td класса th -- сноска, не значение
        mtag = re.search(r"defref_([^_']+)_([^']+)'", tds[0][1])
        rows.append({"label": _face_text(tds[0][1]), "prefix": mtag.group(1) if mtag else None, "tag": mtag.group(2) if mtag else None,
                     "values": [_face_number(_html.unescape(re.sub(r"<[^>]+>", "", c))) for _a, c in tds[1:]]})
    return {"title": title, "scale": scale, "dates": dates, "rows": rows}


def _face_kind(row, section):
    """Тип строки обязательств: total / debt / lease / debt_and_lease / other_current / plain."""
    tag, label = row["tag"] or "", row["label"]
    if tag in FACE_TOTAL_TAGS:
        return "total"
    text = tag + " " + label
    is_lease = bool(re.search(r"lease", text, re.I))
    is_debt = bool((FACE_DEBT_TAG.search(tag) or FACE_DEBT_LABEL.search(label)) and not FACE_NOT_DEBT_LABEL.search(label)
                   and not FACE_NOT_DEBT_TAG.search(tag))
    if is_lease and is_debt:
        # (#1372) слово «lease» только в ТЕГЕ, а подпись чистая («Long-term debt», AVGO): компания показывает строку как долг, число берётся как
        # на странице, тег с арендой записывается рядом (lease_in_tag). Слово в подписи (EAT: «debt and finance leases») -- прежний отказ.
        return "debt_and_lease" if re.search(r"lease", label, re.I) else "debt"
    if is_lease:
        return "lease"
    if is_debt:
        return "debt"
    if section in ("current", "unclassified") and ((FACE_OTHER_LABEL.search(label) and re.search(r"liabilit|accrued", label, re.I))
                                                     or FACE_MIXED_LABEL.search(label)):
        return "other_current"
    return "plain"


def _asset_lines(rows, col):
    """(#1410) Строки АКТИВОВ лицевой страницы с числом в столбце даты: label, tag, prefix, section (current / noncurrent / unclassified), shown.
    Итоги (AssetsCurrent) в список не входят. Нет строки AssetsCurrent -- баланс без деления, все строки unclassified."""
    vis = [(r, r["values"][col] if col < len(r["values"]) else None) for r in rows]
    icur = next((i for i, (r, _v) in enumerate(vis) if r["tag"] == "AssetsCurrent"), None)
    out = []
    for i, (r, v) in enumerate(vis):
        if v is None or r["tag"] == "AssetsCurrent":
            continue
        out.append({"label": r["label"], "tag": r["tag"], "prefix": r["prefix"], "shown": v,
                    "section": "unclassified" if icur is None else ("current" if i < icur else "noncurrent")})
    return out


def face_view(page, end):
    """Строки обязательств на дату end: (все строки с секцией и типом) + разбор по типам. Нет столбца/итога активов -- отказ."""
    if page.get("scale") is None:
        raise Refuse("единицы страницы (USD, тысячи/миллионы) не распознаны", FACE_NOT_READ)
    if end not in page["dates"]:
        raise Refuse("на странице нет столбца на дату %s (столбцы: %s)" % (end, ", ".join(str(d) for d in page["dates"])), FACE_NOT_READ)
    col = page["dates"].index(end)
    rows = page["rows"]
    ia = next((i for i, r in enumerate(rows) if r["tag"] == "Assets"), None)
    if ia is None:
        raise Refuse("на странице нет строки итога активов (Assets): структура баланса не распознана", FACE_NOT_READ)
    liab = []
    for r in rows[ia + 1:]:
        v = r["values"][col] if col < len(r["values"]) else None
        if r["tag"] in FACE_EQUITY_TAGS or (v is None and re.search(r"equity|deficit", r["label"], re.I)
                                                 and not re.search(r"liabilit", r["label"], re.I)):     # «Liabilities, ... and equity» -- заголовок обязательств
            break
        liab.append(dict(r, value=v))
    icur = next((i for i, r in enumerate(liab) if r["tag"] == "LiabilitiesCurrent"), None)
    lines = []
    for i, r in enumerate(liab):
        if r["value"] is None:
            continue            # заголовок раздела или строка без значения на эту дату: на этом балансе её нет
        section = "unclassified" if icur is None else ("current" if i < icur else ("total" if i == icur else "noncurrent"))
        lines.append({"label": r["label"], "tag": r["tag"], "prefix": r["prefix"], "section": section,
                      "shown": r["value"], "kind": _face_kind(r, section), "lease_in_tag": bool(re.search(r"lease", r["tag"] or "", re.I))})
    if not any(x["kind"] == "total" for x in lines) and not lines:
        raise Refuse("на странице после итога активов нет ни одной строки обязательств", FACE_NOT_READ)
    return {"column_date": end, "scale": page["scale"], "title": page["title"], "lines": lines, "asset_lines": _asset_lines(rows[:ia], col),
            "lt": [x for x in lines if x["kind"] == "debt" and x["section"] in ("noncurrent", "unclassified")],
            "cur": [x for x in lines if x["kind"] == "debt" and x["section"] == "current"],
            "combined": [x for x in lines if x["kind"] == "debt_and_lease"],
            "other_current": [x for x in lines if x["kind"] == "other_current"]}


def _face_json(view, accn, url=None):
    d = {"accn": accn, "report": view["title"], "column_date": view["column_date"], "scale": view["scale"],
         "liability_lines": [{k: x[k] for k in ("label", "tag", "section", "shown")} for x in view["lines"] if x["kind"] != "total"]}
    if url:
        d["url"] = url
    return d


def _face_listing(view):
    return "; ".join("«%s» (%s, %s, %s)" % (x["label"], x["tag"], x["section"], x["shown"]) for x in view["lines"] if x["kind"] != "total") or "—"


def _face_read(face, accn, end, old):
    """Страница не прочиталась -- отказ с именем FACE_NOT_READ (а не прежнее молчание), прежняя причина сохраняется."""
    if not accn:
        raise Refuse("%s; лицевая страница баланса не прочитана: у даты нет отчёта (accn), по которому её открыть" % old, FACE_NOT_READ,
                     {"state": FACE_NOT_READ})
    key = (accn, end)
    if key not in face["cache"]:
        try:
            page, url = face["read"](accn)
            face["cache"][key] = (face_view(page, end), url, None)
        except Refuse as r:
            face["cache"][key] = (None, None, str(r))
        except Exception as e:
            face["cache"][key] = (None, None, "%s: %s" % (type(e).__name__, str(e)[:160]))
    view, url, err = face["cache"][key]
    if view is None:
        raise Refuse("%s; лицевая страница баланса отчёта %s не прочитана: %s" % (old, accn, err), FACE_NOT_READ,
                     {"state": FACE_NOT_READ, "face_page": {"accn": accn, "error": err}})
    return view, url


def _fact_in_accn(facts, end, tags, accn):
    for tag in tags:
        rows, _u = _unit_rows(facts, "us-gaap", tag, "debt")
        for r in rows:
            if r.get("end") == end and r.get("accn") == accn and not r.get("start"):
                return tag, r
    return None, None


# Теги «только долгосрочная часть», для которых работает правило одной строки (первый найденный на дату).
SINGLE_LT_TAGS = ["LongTermDebtNoncurrent", "ConvertibleLongTermNotesPayable", "ConvertibleDebtNoncurrent", "LongTermNotesPayable",
                  "LongTermNotesAndLoans"]
NOTE_TOTAL_TAGS = ["LongTermDebt", "DebtLongtermAndShorttermCombinedAmount"]
NOTE_CURRENT_TAGS = ["LongTermDebtCurrent", "DebtCurrent", "ShortTermBorrowings", "NotesPayableCurrent"]


def _same_section_total_doubt(group, half):
    """Строка группы (одна секция) равна сумме остальных строк группы -- одна может быть итогом другой."""
    for i, x in enumerate(group):
        if not x["shown"]:
            continue
        others = [y["shown"] for j, y in enumerate(group) if j != i]
        for mask in range(1, 1 << len(others)):
            if abs(sum(v for k, v in enumerate(others) if mask >> k & 1) - x["shown"]) <= half:
                return x
    return None


def _debt_face_sum(facts, end, view, fj, accn, old, lease_view=None):
    """(#1372) Сумма строк долга ОДНОЙ лицевой страницы: долгосрочные (обычно одна) + одна или несколько краткосрочных, все из одного столбца
    одной страницы, единицы со страницы. Любое сомнение -- именованный отказ. Возвращает res (state=debt) или поднимает Refuse."""
    lt, cur = view["lt"], view["cur"]
    lines = lt + cur
    half = 0.5      # половина единицы страницы (в единицах страницы)

    def refuse(msg, name):
        raise Refuse("%s; сумма строк лицевой страницы (accn %s) не собрана: %s; число не выдаётся" % (old, accn, msg), name,
                     {"state": name, "face_page": fj})
    tags = [x["tag"] for x in lines]
    if len(set(tags)) != len(tags):
        refuse("у двух строк долга один и тот же тег (%s)" % ", ".join(t for t in tags if tags.count(t) > 1), FACE_LT_AMBIG)
    for x in lines:
        if x["tag"] in FACE_TOTAL_LIKE_TAGS or re.search(r"\btotal\b", x["label"], re.I):
            refuse("строка «%s» (%s) похожа на итог долга, а не на его часть" % (x["label"], x["tag"]), FACE_LT_AMBIG)
        if x["shown"] < 0:
            refuse("строка «%s» (%s) отрицательна (%s)" % (x["label"], x["tag"], x["shown"]), FACE_LT_AMBIG)
    if len(lines) > 8:
        refuse("строк долга больше восьми (%d)" % len(lines), FACE_LT_AMBIG)
    for group in (lt, cur):
        if len(group) > 1:
            d = _same_section_total_doubt(group, half)
            if d:
                refuse("строка «%s» (%s = %s) равна сумме остальных строк той же секции: возможно, это итог"
                       % (d["label"], d["tag"], d["shown"]), FACE_LT_AMBIG)
    scale = view["scale"]
    out, srcs = [], []
    for x in lines:
        v = x["shown"] * scale
        t, row = _fact_in_accn(facts, end, [x["tag"]], accn)
        if row is not None and abs(row["val"] - v) > scale * half + 1e-6:
            refuse("строка «%s» (%s = %s ед. страницы) не совпадает с фактом того же отчёта %s = %s"
                   % (x["label"], x["tag"], x["shown"], t, row["val"]), FACE_LINE_MISMATCH)
        role = "noncurrent" if x in lt else "current"
        ser_t, ser = _debt_one(facts, end, [x["tag"]])
        if row is not None and ser and ser.get("accn") == accn and ser.get("val") == row["val"]:
            srcs.append(_src(ser, x["tag"], role))
        elif row is not None:
            srcs.append(dict(_src(dict(row, _unit="USD"), x["tag"], role), page_value=v))
        else:       # факта по тегу строки нет: число -- со страницы, единицы со страницы
            srcs.append({"tag": x["tag"], "unit": "USD", "form": None, "accn": accn, "filed": None, "start": None, "end": end,
                         "value": v, "role": role, "from_page_only": True})
        out.append({"line": x["label"], "tag": x["tag"], "section": x["section"], "shown": x["shown"], "value": v, "accn": accn,
                    "fact_checked": row is not None, "lease_in_tag": bool(x.get("lease_in_tag"))})
    total = sum(x["shown"] for x in lines) * scale
    if total == 0:
        refuse("все строки долга показаны нулём; «долга нет» по нулям строк не утверждается", FACE_ZERO_SINGLE)
    checked = []
    for tag in NOTE_TOTAL_TAGS:
        t, f = _fact_in_accn(facts, end, [tag], accn)
        if not f:
            continue
        rec = {"tag": t, "value": f["val"], "accn": accn}
        checked.append(rec)
        if abs(total - f["val"]) / max(abs(f["val"]), 1) <= FACE_TOL:
            continue
        # (#1384) итог отчёта может быть по НОМИНАЛУ, а строки баланса -- по балансовой стоимости. Сверяем «итог минус дисконт» только если
        # дисконт есть в том же отчёте (тот же accn и дата); нет тега -- отказ, как раньше.
        dt, disc = _fact_in_accn(facts, end, [DISCOUNT_TAG], accn)
        if disc is None:
            refuse("итог долга того же отчёта %s = %s расходится с суммой строк %s больше чем на 1%%" % (t, f["val"], total), FACE_SUM_TOTAL)
        # знак тега у эмитентов разный (AVGO даёт -2192 млн): дисконт всегда уменьшает номинал, поэтому берём модуль; исходное значение пишем в basis
        net = f["val"] - abs(disc["val"])
        rec.update({"discount_tag": dt, "discount_value": disc["val"], "total_less_discount": net})
        if abs(total - net) / max(abs(net), 1) > FACE_TOL:
            refuse("итог долга того же отчёта %s = %s (за вычетом дисконта %s = %s: %s) расходится с суммой строк %s больше чем на 1%%"
                   % (t, f["val"], dt, disc["val"], net, total), FACE_SUM_TOTAL)
    res = {"value": total, "method": "reported", "sources": srcs,
           "basis": {"kind": FACE_SUM_KIND, "accn": accn, "scale": scale, "lines": out, "total_checked": checked,
                     "total_in_report": bool(checked)},
           "face_page": fj}
    leases = _debt_leases(facts, end)
    if leases:
        if any(x["lease_in_tag"] for x in out):
            res["finance_lease_inside_lines"] = [dict({k: v for k, v in l.items() if k != "not_in_debt_total"}, included_in_lines=True) for l in leases]
        else:
            res["excluded_leases"] = leases
    return _debt_state(res)


def _debt_face_single(facts, end, nt, nonc, face, old, done):
    """Правило одной строки: в тегах есть только долгосрочная часть (LongTermDebtNoncurrent). Число = эта часть, если на лицевой
    странице того же отчёта ровно одна строка долгосрочного долга и НЕТ ни одной строки краткосрочного долга/займов/нот/текущей части."""
    accn = nonc.get("accn")
    view, url = _face_read(face, accn, end, old)
    fj = _face_json(view, accn, url)
    if view["cur"] and view["lt"] and not view["combined"]:         # (#1372) обе стороны на странице: пробуем сумму строк
        return _debt_face_sum(facts, end, view, fj, accn, old)
    if view["cur"] or view["combined"]:
        raise Refuse("%s; на лицевой странице баланса (accn %s) есть строка краткосрочного долга или долга с арендой, которой нет в тегах: %s; "
                     "сумма не собирается, число не выдаётся" % (old, accn, "; ".join("«%s» (%s)" % (x["label"], x["tag"]) for x in view["cur"] + view["combined"])),
                     FACE_CUR_LINE, {"state": FACE_CUR_LINE, "face_page": fj})
    if len(view["lt"]) != 1:
        raise Refuse("%s; на лицевой странице баланса (accn %s) строк долгосрочного долга %d (ожидалась одна): %s; число не выдаётся"
                     % (old, accn, len(view["lt"]), _face_listing(view)), FACE_LT_AMBIG if view["lt"] else FACE_LINE_MISMATCH,
                     {"state": FACE_LT_AMBIG if view["lt"] else FACE_LINE_MISMATCH, "face_page": fj})
    line = view["lt"][0]
    if line["tag"] != nt or abs(line["shown"] * view["scale"] - nonc["val"]) > view["scale"] / 2.0 + 1e-6:
        raise Refuse("%s; строка лицевой страницы «%s» (%s = %s ед. страницы) не совпадает с фактом %s = %s (accn %s); число не выдаётся"
                     % (old, line["label"], line["tag"], line["shown"], nt, nonc["val"], accn), FACE_LINE_MISMATCH,
                     {"state": FACE_LINE_MISMATCH, "face_page": fj})
    chosen = nonc["val"]
    if chosen == 0:
        raise Refuse("%s; на лицевой странице (accn %s) строка «%s» показана нулём, но единственная часть долга, равная нулю, «долга нет» не "
                     "утверждает (текущая часть может лежать в прочих обязательствах: %s); число не выдаётся"
                     % (old, accn, line["label"], "; ".join("«%s»" % x["label"] for x in view["other_current"]) or "таких строк нет"),
                     FACE_ZERO_SINGLE, {"state": FACE_ZERO_SINGLE, "face_page": fj})
    notes = []
    for tags, kind in ((NOTE_TOTAL_TAGS, "total"), (NOTE_CURRENT_TAGS, "current")):
        for tag in tags:
            t, f = _fact_in_accn(facts, end, [tag], accn)
            if not f:
                continue
            gap = abs(f["val"] - chosen) if kind == "total" else abs(f["val"])
            notes.append({"tag": t, "value": f["val"], "role": kind})
            if gap / max(abs(chosen), 1) > FACE_TOL:
                raise Refuse("%s; примечание того же отчёта (accn %s): %s = %s расходится с долгосрочной частью %s больше чем на 1%% (%s); "
                             "число не выдаётся" % (old, accn, t, f["val"], chosen, "итог" if kind == "total" else "текущая часть"),
                             FACE_NOTE_DIVERGES, {"state": FACE_NOTE_DIVERGES, "face_page": fj, "note_facts": notes})
    res = {"value": chosen, "method": "reported", "sources": [_src(nonc, nt)],
           "basis": {"kind": "single_balance_line", "tag": nt, "line": line["label"], "accn": accn,
                     "no_current_debt_line_on_balance": True, "note_checked": notes},
           "face_page": fj}
    flags = []
    if LABEL_CURRENT_PORTION.search(line["label"]):       # (#1372) подпись сама говорит, что текущая часть вынесена из строки
        flags.append({"line": line["label"], "tag": line["tag"], "shown": line["shown"], "reason": REASON_LABEL_CURRENT})
    flags += [{"line": x["label"], "tag": x["tag"], "shown": x["shown"], "reason": REASON_OTHER_LINE} for x in view["other_current"]]
    if flags:
        res[MAY_BE_IN_OTHER] = flags
    return done(res)


def _debt_face_refusal(facts, end, part_only, accn, face, old, untaken):
    """Нет второй части / нет тегов: читаем лицевую страницу и отказываем ИМЕНОВАННО. Строки долга нет вообще (и в тегах тоже) --
    состояние no_debt_line_on_balance (НЕ no_debt): число не выдаётся. Долг с арендой одним тегом (EAT) не вычитается, состав называется."""
    view, url = _face_read(face, accn, end, old)
    fj = _face_json(view, accn, url)
    debt_lines = view["lt"] + view["cur"] + view["combined"]
    if view["lt"] and view["cur"] and not view["combined"]:         # (#1372) обе стороны на странице: пробуем сумму строк
        return _debt_face_sum(facts, end, view, fj, accn, old)
    if view["combined"]:
        parts = "; ".join("«%s» (%s) = %s: долг и финансовая аренда одним тегом, не вычитается" % (x["label"], x["tag"], x["shown"]) for x in view["combined"])
        raise Refuse("%s; лицевая страница баланса (accn %s): %s; число долга без аренды не выдаётся" % (old, accn, parts), DEBT_NOT_FOUND,
                     {"face_page": fj})
    if not debt_lines and not part_only and not untaken:
        raise Refuse("на лицевой странице баланса (accn %s, столбец %s) нет ни одной строки долга, займов, нот или текущей части долга; "
                     "это НЕ «долга нет»: число не выдаётся. Строки обязательств: %s; %s"
                     % (accn, end, _face_listing(view), old), FACE_NO_DEBT_LINE, {"state": FACE_NO_DEBT_LINE, "face_page": fj})
    raise Refuse("%s; лицевая страница баланса (accn %s): строки долга %s; строки обязательств: %s"
                 % (old, accn, "; ".join("«%s» (%s, %s, %s)" % (x["label"], x["tag"], x["section"], x["shown"]) for x in debt_lines) or "нет",
                    _face_listing(view)), DEBT_NOT_FOUND, {"face_page": fj})

# ---------------------------------------------------------------------------------------------
# (#1410) Собственный капитал акционеров компании на конец квартала. Отрицательный капитал -- число, не отказ.
# StockholdersEquity -- капитал акционеров компании. Есть только капитал вместе с долей меньшинства -- берётся он, с флагом
# EQUITY_NCI_FLAG (basis.kind=including_noncontrolling_interest); молча одно под видом другого не подставляется.
EQUITY_PARENT_TAGS = ["StockholdersEquity"]
EQUITY_WITH_NCI_TAGS = ["StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"]
EQUITY_NCI_FLAG = "вместе с долей меньшинства"
EQUITY_NOT_FOUND = "equity_not_found"


def _equity_fact(facts, end, tag):
    rows, _u = _unit_rows(facts, "us-gaap", tag, "equity")
    ser = _Series(rows, False)
    f = ser.instant(end)
    if f and (None, end) in ser.conflicts:
        raise Refuse("два разных значения %s поданы в один день: однозначного числа капитала нет" % tag, EQUITY_NOT_FOUND)
    return f


def _equity(facts, end):
    for tags, kind in ((EQUITY_PARENT_TAGS, "parent"), (EQUITY_WITH_NCI_TAGS, "including_noncontrolling_interest")):
        for tag in tags:
            f = _equity_fact(facts, end, tag)
            if f:
                res = {"value": f["val"], "method": "reported", "sources": [_src(f, tag)], "basis": {"kind": kind, "tag": tag}}
                if kind != "parent":
                    res["flag"] = EQUITY_NCI_FLAG
                return res
    raise Refuse("нет факта капитала на конец периода: ни %s, ни %s" % (", ".join(EQUITY_PARENT_TAGS), ", ".join(EQUITY_WITH_NCI_TAGS)),
                 EQUITY_NOT_FOUND)


# ---------------------------------------------------------------------------------------------
# (#1410) Краткосрочные вложения: «нет факта на конец периода» не отличает «строки на балансе нет» от «строку не нашли».
# Как для долга (#1365): читается лицевая страница баланса отчёта. Строки нет -- состояние no_line (accession страницы), число НЕ ноль;
# строка есть, а тег не прочитан -- отказ с подписью строки. Страница не прочиталась -- прежний отказ + FACE_NOT_READ.
STI_NO_LINE = "no_short_term_investments_line_on_balance"
STI_LINE_NOT_READ = "short_term_investments_line_on_balance_not_read"
STI_STATE_NO_LINE = "no_line"
STI_STATE_LINE_NOT_READ = "line_not_read"
# строка похожа на вложения: широко, чтобы «строки нет» не объявлялось из-за необычной подписи (ошибка в безопасную сторону -- «строка есть»)
STI_LABEL = re.compile(r"investment|marketable|securit|available[\s-]*for[\s-]*sale|held[\s-]*to[\s-]*maturity|deposit|treasur|certificates?\b|"
                       r"money\s+market|commercial\s+paper|\bbonds?\b|\bfunds?\b", re.I)
STI_TAG = re.compile(r"Securit|Investment|Marketable|Deposit|AvailableForSale|HeldToMaturity|CommercialPaper|MoneyMarket", re.I)
STI_ABSENT_PREFIXES = ("нет факта за период", "нет ни одного факта по тегам", "нет значения за", "нет факта на конец периода")


def _sti_lines(view):
    return [x for x in view["asset_lines"] if x["section"] in ("current", "unclassified")
            and (STI_LABEL.search(x["label"]) or STI_TAG.search(x["tag"] or ""))]


def _face_assets_json(view, accn, url=None):
    d = {"accn": accn, "report": view["title"], "column_date": view["column_date"], "scale": view["scale"],
         "current_asset_lines": [{k: x[k] for k in ("label", "tag", "section", "shown")} for x in view["asset_lines"] if x["section"] != "noncurrent"]}
    if url:
        d["url"] = url
    return d


def _sti_face_refusal(face, accn, end, old):
    """Всегда бросает Refuse: FACE_NOT_READ / STI_NO_LINE / STI_LINE_NOT_READ. Число не выдаётся ни в одном из случаев."""
    view, url = _face_read(face, accn, end, old)
    fj = _face_assets_json(view, accn, url)
    lines = _sti_lines(view)
    listing = "; ".join("«%s» (%s, %s)" % (x["label"], x["tag"], x["section"]) for x in view["asset_lines"] if x["section"] != "noncurrent") or "—"
    if not lines:
        raise Refuse("%s; на лицевой странице баланса (accn %s, столбец %s) нет строки краткосрочных вложений или ценных бумаг среди оборотных активов; "
                     "это состояние no_line, НЕ ноль: число не выдаётся. Оборотные активы: %s" % (old, accn, end, listing), STI_NO_LINE,
                     {"state": STI_STATE_NO_LINE, "accn": accn, "face_page": fj})
    raise Refuse("%s; на лицевой странице баланса (accn %s) строка есть, но факт по тегу не прочитан: %s; число не выдаётся"
                 % (old, accn, "; ".join("«%s» (тег %s%s, показано %s)" % (x["label"], x["tag"], "" if x["prefix"] in (None, "us-gaap") else ", префикс " + str(x["prefix"]),
                                                                          x["shown"]) for x in lines)),
                 STI_LINE_NOT_READ, {"state": STI_STATE_LINE_NOT_READ, "accn": accn, "face_page": fj,
                                     "lines": [{k: x[k] for k in ("label", "tag", "prefix", "shown")} for x in lines]})


def _sti_face_pass(grid, cells, deps, cik):
    """Для кварталов, где short_term_investments отказал словами «нет факта»: заменить отказ именованным (по лицевой странице)."""
    for e in grid:
        if e is None:
            continue
        c = cells.get(("short_term_investments", e))
        if not c or "refusal" not in c or not c["refusal"].startswith(STI_ABSENT_PREFIXES):
            continue
        face = _face_for(deps, cells, e, cik)
        if face is None:
            continue
        try:
            _sti_face_refusal(face, face.get("hint"), e, c["refusal"])
        except Refuse as r:
            cells[("short_term_investments", e)] = dict({"refusal": str(r)}, **({"name": r.name} if r.name else {}),
                                                        **({"extra": r.extra} if r.extra else {}))

# ---------------------------------------------------------------------------------------------
# Шов тегов. Поле компании берётся из «основного» тега (больше кварталов в сетке); кварталы, где основной
# тег отказывает, могут быть закрыты ДРУГИМ тегом таблицы поля только если шов между ними проверен.
# Допуск сверки -- точное равенство (SEAM_TOL = 0): один и тот же показатель, поданный под двумя тегами,
# совпадает до цента; любое расхождение означает другой охват (ProfitLoss включает долю неконтролирующих,
# выручка до/после смены учёта и т. п.), а подгонять такие числа под допуск -- значит подмешивать «похожий» тег.
SEAM_TOL = 0
SEAM_NO_OVERLAP = "смена тега без проверяемого перекрытия"
SEAM_DIVERGED = "смена тега: значения на общих периодах расходятся (шов не проверен)"


def _cell(field, ser, tag, end, first_sers=None):
    return (_flow_value(ser, tag, field, end, first_sers) if field in FLOW_FIELDS
            else (_instant_value(ser, tag, end, first_sers), None))


def _seam_check(field, tag_a, ser_a, tag_b, ser_b):
    """Сверка шва двух тегов поля по ВСЕЙ истории (не только по окну сетки): на каждом периоде, где оба
    тега дают число, значения должны совпасть. Проверен = есть хотя бы один общий период и расхождений нет."""
    ends = sorted({f["end"] for ser in (ser_a, ser_b) for f in ser.by.values() if f.get("end")})
    overlap, diverged = [], []
    for e in ends:
        try:
            va = _cell(field, ser_a, tag_a, e)[0]["value"]
            vb = _cell(field, ser_b, tag_b, e)[0]["value"]
        except Refuse:
            continue
        overlap.append((e, va, vb))
        if abs(va - vb) > SEAM_TOL:
            diverged.append((e, va, vb))
    return {"tags": [tag_a, tag_b], "overlap": overlap, "diverged": diverged,
            "verified": bool(overlap) and not diverged}


def _plan_field(field, primary, sers):
    """sers: {tag: ser}; primary -- основной тег. Возвращает план: allowed (теги, связанные с основным цепочкой
    ПРОВЕРЕННЫХ швов, в порядке присоединения), checks ({(a,b): результат сверки})."""
    tags = list(sers)
    checks = {}
    for i, a in enumerate(tags):
        for b in tags[i + 1:]:
            checks[(a, b)] = _seam_check(field, a, sers[a], b, sers[b])

    def chk(a, b):
        return checks.get((a, b)) or checks.get((b, a))
    allowed, grew = [primary], True
    while grew:
        grew = False
        for t in tags:
            if t not in allowed and any(chk(t, u)["verified"] for u in allowed):
                allowed.append(t)
                grew = True
    return {"allowed": allowed, "checks": checks, "chk": chk, "sers": sers, "primary": primary}


def _seam_reason(plan, tag):
    c = plan["chk"](tag, plan["primary"])
    why = SEAM_DIVERGED if (c and c["diverged"]) else SEAM_NO_OVERLAP
    if c and c["diverged"]:
        e, va, vb = c["diverged"][0]
        det = "%s: %s=%s, %s=%s" % (e, c["tags"][0], va, c["tags"][1], vb)
    else:
        det = "общих периодов с основным тегом %s нет" % plan["primary"]
    return "%s: тег %s даёт значение за этот квартал; %s" % (why, tag, det)


def _planned_cell(field, plan, e):
    """Ячейка (res, qstart) по плану шва либо Refuse. Основной тег побеждает; иначе -- тег с проверенным
    швом (все такие теги за этот квартал обязаны совпасть); иначе -- отказ с названной причиной."""
    sers, primary = plan["sers"], plan["primary"]
    first_sers = [sers[t] for t in plan["allowed"]]
    ser = sers[primary]
    try:
        return _cell(field, ser, primary, e, first_sers)
    except Refuse as r:
        base = r
        if field in DROP_ZERO and e in ser.zero_ends:
            base = Refuse("в отчёте значение 0; как в годовом коде ноль у этого поля считается отсутствием")
    got = []
    for t in plan["allowed"][1:]:
        try:
            got.append((t, _cell(field, sers[t], t, e, first_sers)))
        except Refuse:
            pass
    if got:
        if len({g[1][0]["value"] for g in got}) > 1:
            raise Refuse("теги с проверенным швом дают за этот квартал разные значения: " +
                         ", ".join("%s=%s" % (g[0], g[1][0]["value"]) for g in got))
        return got[0][1]
    for t in sers:
        if t != primary and t not in plan["allowed"]:
            try:
                _cell(field, sers[t], t, e)
            except Refuse:
                continue
            raise Refuse(_seam_reason(plan, t))
    raise base


def _seams_report(field, plan, used_dates):
    """Список tag_seams поля: проверенные швы между тегами, из которых реально взяты числа (used_dates:
    {tag: самый ранний квартал с этим тегом}). Дата шва -- первый квартал, где в ряду появился более поздний
    из двух тегов; период сверки -- общий период ближе всего к дате."""
    out = []
    for (a, b), c in plan["checks"].items():
        if not c["verified"] or a not in used_dates or b not in used_dates:
            continue
        date = max(used_dates[a], used_dates[b])
        ov = min(c["overlap"], key=lambda o: abs((_d(o[0]) - _d(date)).days))
        out.append({"date": date, "tags": [a, b], "check_period": ov[0], "values": {a: ov[1], b: ov[2]},
                    "overlap_periods": len(c["overlap"]), "tolerance": SEAM_TOL})
    return sorted(out, key=lambda x: x["date"])


# ---------------------------------------------------------------------------------------------
# Расчётная операционная прибыль (#1316). Только для кварталов, где отчётный тег OperatingIncomeLoss отказал.
DERIVED = "derived_operating_income"
DERIVE_TOL = 0.005                    # два способа обязаны сойтись в пределах 0,5 %
NONOP_TAG = "NonoperatingIncomeExpense"
COST_TOTAL_TAG = "CostsAndExpenses"
OPEX_TOTAL_TAG = "OperatingExpenses"
COST_OF_REVENUE_TAGS = ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold", "CostOfServices"]
# Строки расходов для способа «перечисленные строки»: (имя строки, варианты; вариант = все теги вместе).
# Вариант берётся первый, у которого есть значения по ВСЕМ его тегам за квартал. Строки необязательны:
# пропущенная строка не подставляется нулём -- сверка с вторым способом тогда не сойдётся и будет отказ.
COST_LINES = [
    ("cost_of_revenue", [[t] for t in COST_OF_REVENUE_TAGS]),
    ("research_and_development", [["ResearchAndDevelopmentExpense"],
                                  ["ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost",
                                   "ResearchAndDevelopmentAssetAcquiredOtherThanThroughBusinessCombinationWrittenOff"]]),
    ("selling_general_administrative", [["SellingGeneralAndAdministrativeExpense"],
                                       ["SellingAndMarketingExpense", "GeneralAndAdministrativeExpense"]]),
    ("restructuring_impairment", [["RestructuringSettlementAndImpairmentProvisions"], ["RestructuringCharges"]]),
]
ACQUIRED_IPRD_TAG = "ResearchAndDevelopmentAssetAcquiredOtherThanThroughBusinessCombinationWrittenOff"
# Признаки банка: строки отчёта о прибылях, которых у небанков нет. Если хотя бы одна подана за период квартала --
# операционной прибыли в обычном смысле у компании нет.
BANK_TAGS = ["NoninterestExpense", "InterestExpenseDeposits", "InterestIncomeExpenseAfterProvisionForLoanLoss"]
NO_FACT_PREFIXES = ("нет факта за период", "нет ни одного факта по тегам", "нет значения за")


def _aux(facts, cache, tag):
    if tag not in cache:
        rows, _u = _unit_rows(facts, "us-gaap", tag, "aux")
        cache[tag] = _Series(rows, False)
    return cache[tag]


def _aux_term(facts, cache, tag, e):
    """(res, qstart) квартала по вспомогательному тегу либо Refuse (в т. ч. «нет тега»)."""
    ser = _aux(facts, cache, tag)
    if not ser.by:
        raise Refuse("нет тега %s" % tag)
    return _flow_value(ser, tag, "operating_income", e)


def _is_bank(facts, cache, e):
    """Тег-признак банка, поданный за период с концом e (любой длины), либо None."""
    for tag in BANK_TAGS:
        if any(f["end"] == e for f in _aux(facts, cache, tag).dur()):
            return tag
    return None


def _leaves(res, component, sign, leg):
    out = []
    for src in res["sources"]:
        k = -1 if src.get("role") == "subtrahend" else 1
        out.append(dict(src, component=component, sign=sign * k, leg=leg))
    return out


def _term_json(component, res, sign):
    return {"component": component, "tag": res["sources"][0]["tag"], "sign": sign, "value": res["value"],
            "method": res["method"], "accns": [s_["accn"] for s_ in res["sources"]]}


def _term_period_unit_problem(e, ref, name, r_):
    """None либо текст расхождения периода/единицы слагаемого r_ с опорой ref (выручка квартала e)."""
    qs = r_.get("period_start")
    if qs is None or qs != ref["period_start"] or r_.get("period_end", e) != e:
        return ("период", "%s: %s..%s, у выручки %s..%s" % (name, qs, r_.get("period_end", e), ref["period_start"], e))
    for s_ in r_["sources"]:
        role = s_.get("role")
        if role == "subtrahend":
            ok = s_.get("start") is not None and s_.get("end") is not None and _plus1(s_["end"]) == qs
        else:
            ok = s_.get("end") == e and (role == "minuend" or s_.get("start") == qs) and s_.get("start") is not None
        if not ok:
            return ("период", "%s: факт %s..%s (accn %s) не складывается в квартал %s..%s" % (name, s_.get("start"), s_.get("end"), s_.get("accn"), qs, e))
    return None


def _check_terms_period_unit(e, rev, named):
    """Период (начало и конец) и единица каждого слагаемого обоих способов совпадают с выручкой (named: [(имя, res)])."""
    units = {s_.get("unit") for s_ in rev["sources"]}
    if len(units) != 1 or None in units:
        raise Refuse("единица выручки не определена однозначно (%s): слагаемые не сверить" % sorted(map(str, units)),
                     name="derived_operating_income_unit_mismatch")
    unit = next(iter(units))
    for name, r_ in named:
        got = {s_.get("unit") for s_ in r_["sources"]}
        if got != {unit}:
            raise Refuse("слагаемое %s подано в единице %s, выручка в %s: операционная прибыль не вычисляется" % (name, sorted(map(str, got)), unit),
                         name="derived_operating_income_unit_mismatch")
    for name, r_ in named:
        pr = _term_period_unit_problem(e, rev, name, r_)
        if pr:
            raise Refuse("слагаемое %s относится к другому периоду (%s): операционная прибыль не вычисляется" % (pr[1], pr[0]),
                         name="derived_operating_income_period_mismatch")


def _derive_operating_income(facts, cache, e, cells):
    """Операционная прибыль квартала e из строк отчёта: два способа, сверка 0,5 %. -> res (как у других чисел)
    либо Refuse. Нет всех слагаемых любого способа -- Refuse, ноль не подставляется."""
    rev, pre = cells.get(("revenue", e)), cells.get(("pretax_income", e))
    absent = []                       # строки расходов из списка, которых в отчёте нет (не нули, не пропуск без следа)
    if not rev or "value" not in rev:
        raise Refuse("нет выручки за квартал")
    # способ-проверка: прибыль до налога минус прочие неоперационные доходы/расходы
    if not pre or "value" not in pre:
        raise Refuse("нет прибыли до налога за квартал: второго способа нет")
    try:
        nonop, nq = _aux_term(facts, cache, NONOP_TAG, e)
        nonop["period_start"] = nq
    except Refuse as r:
        raise Refuse("второго способа нет (%s: %s)" % (NONOP_TAG, r))
    # способ-значение: выручка минус расходы
    terms, lines, variant = [("revenue", rev, 1)], [], None
    qstarts = {}                      # id(res) -> начало квартала слагаемого (из _flow_value)
    try:
        tot, _q = _aux_term(facts, cache, COST_TOTAL_TAG, e)
        tot["period_start"] = _q
        terms.append((COST_TOTAL_TAG, tot, -1))
        variant, lines = "revenue_minus_CostsAndExpenses", [{"line": "costs_and_expenses", "tags": [COST_TOTAL_TAG], "value": tot["value"]}]
    except Refuse:
        try:
            opx, _q = _aux_term(facts, cache, OPEX_TOTAL_TAG, e)
            opx["period_start"] = _q
        except Refuse:
            opx = None
        if opx is not None:
            for t in COST_OF_REVENUE_TAGS:
                try:
                    cr, _q = _aux_term(facts, cache, t, e)
                except Refuse:
                    continue
                cr["period_start"] = _q
                terms.append((t, cr, -1))
                lines.append({"line": "cost_of_revenue", "tags": [t], "value": cr["value"]})
                break
            else:
                absent.append({"line": "cost_of_revenue", "tags_tried": list(COST_OF_REVENUE_TAGS)})
            terms.append((OPEX_TOTAL_TAG, opx, -1))
            lines.append({"line": "operating_expenses", "tags": [OPEX_TOTAL_TAG], "value": opx["value"]})
            variant = "revenue_minus_cost_of_revenue_minus_OperatingExpenses" if len(lines) == 2 else "revenue_minus_OperatingExpenses"
        else:
            for name, alts in COST_LINES:
                for alt in alts:
                    try:
                        got = []
                        for t in alt:
                            g, gq = _aux_term(facts, cache, t, e)
                            g["period_start"] = gq
                            got.append((t, g))
                    except Refuse:
                        continue
                    for t, g in got:
                        terms.append((t, g, -1))
                    lines.append({"line": name, "tags": list(alt), "value": sum(g["value"] for _t, g in got)})
                    break
                else:
                    absent.append({"line": name, "tags_tried": [list(a) for a in alts]})
            if not any(l["line"] != "cost_of_revenue" for l in lines):
                raise Refuse("строк расходов (НИОКР, коммерческие и общие, итога расходов) в отчёте нет")
            variant = "revenue_minus_listed_cost_lines"
    value = sum(sg * r_["value"] for _c, r_, sg in terms)
    check = pre["value"] - nonop["value"]
    # период (начало и конец) и единица КАЖДОГО слагаемого обоих способов совпадают с выручкой; иначе -- отказ
    _check_terms_period_unit(e, rev, [(c, r_) for c, r_, _sg in terms] + [("pretax_income", pre), (NONOP_TAG, nonop)])
    base = max(abs(value), abs(check))
    diff = abs(value - check)
    if diff > DERIVE_TOL * base:
        raise Refuse("два способа расчёта операционной прибыли не сошлись: выручка минус расходы (%s) = %s, прибыль до налога "
                     "минус неоперационные статьи = %s (расхождение %.2f %% при допуске 0,5 %%); строк расходов нет в отчёте: %s; число не выдаётся"
                     % (variant, value, check, 100.0 * diff / base if base else 0.0, ", ".join(a_["line"] for a_ in absent) or "нет"),
                     name="derived_operating_income_mismatch")
    sources = []
    for comp, r_, sg in terms:
        sources += _leaves(r_, comp, sg, "value")
    sources += _leaves(pre, "pretax_income", 1, "check") + _leaves(nonop, NONOP_TAG, -1, "check")
    deriv = {"value_leg": {"formula": variant, "terms": [_term_json(c, r_, sg) for c, r_, sg in terms], "value": value},
             "check_leg": {"formula": "pretax_income - %s" % NONOP_TAG,
                           "terms": [_term_json("pretax_income", pre, 1), _term_json(NONOP_TAG, nonop, -1)], "value": check},
             "diff_pct": round(100.0 * diff / base, 6) if base else 0.0, "tolerance_pct": 100 * DERIVE_TOL,
             "operating_cost_lines": lines, "operating_cost_lines_absent": absent,
             "acquired_ipr_and_d_included": any(ACQUIRED_IPRD_TAG in l["tags"] for l in lines)}
    res = {"value": value, "method": DERIVED, "sources": sources, "derivation": deriv,
           "period_start": rev["period_start"], "period_end": e}
    if any(r_.get("basis_mismatch") for _c, r_, _sg in terms):
        res["basis_mismatch"] = True      # (#1524) слагаемое взято из первых опубликованных значений: состав квартала смешан
    unv = [r_ for _c, r_, _sg in terms if r_.get("basis_unverified")]
    if unv:
        res["basis_unverified"] = True    # (#1556) у слагаемого состав периодов не проверен
        # (#1558 п.3) причины ВСЕХ помеченных слагаемых, без повторов, в порядке слагаемых -- не только первого
        reasons = []
        for r_ in unv:
            t_ = r_.get("basis_unverified_reason") or BASIS_UNVERIFIED_REASON
            if t_ not in reasons:
                reasons.append(t_)
        res["basis_unverified_reason"] = "; ".join(reasons)
    return res


def _absence_note(facts, field, e):
    """Пояснение к отказу «нет факта за период»: что в отчётности по тегам поля есть вообще."""
    best_q, best_a = None, None
    for tag in TAGS[field]:
        rows, _u = _unit_rows(facts, "us-gaap", tag, field)
        for f in rows:
            if not _forms_ok(f) or f.get("val") is None or not f.get("end") or not f.get("start"):
                continue
            k = _idx(ef._days(f["start"], f["end"]))
            if k == 1 and (best_q is None or f["end"] > best_q[0]):
                best_q = (f["end"], tag, f.get("accn"))
            elif k == 4 and (best_a is None or f["end"] > best_a[0]):
                best_a = (f["end"], tag, f.get("accn"), f["start"], f["val"])
    if best_q and best_q[0] < e:
        return ("; тег %s подан без разреза за кварталы только до %s (accn %s), позже его в отчётности нет: возможно, "
                "число подаётся только с разрезом (классы акций, сегменты) или другим тегом -- companyfacts разрезов не содержит"
                % (best_q[1], best_q[0], best_q[2]))
    if not best_q and best_a:
        return ("; тег %s подан без разреза только за годовые периоды (последний %s..%s, accn %s): квартальных значений нет"
                % (best_a[1], best_a[3], best_a[0], best_a[2]))
    return ""


# ---------------------------------------------------------------------------------------------
# (#1575) Итоговая выручка. Тег RevenueFromContractWithCustomer... не включает доход, не относящийся к договорам с клиентами
# (MELI: проценты по кредитам, 7 506 вместо 10 750 «Net revenues and financial income»). Свойство, которое проверяется: выручка
# обязана сходиться с валовой прибылью + себестоимостью ТОГО ЖЕ периода в пределах REV_TOL. Более широкий тег берётся ТОЛЬКО
# если этим сходится он, а выбранный -- нет. Проверить нельзя (нет валовой прибыли / себестоимости) -- число не меняется и
# не объявляется полным. Не сошлось, а лучшего тега нет -- пометка revenue_partial с цифрами, число не подменяется.
REV_TOL = 0.01
REVENUE_PARTIAL = "revenue_partial"
REV_NOT_RECONCILED = "сверка выручки не выполнена"
REV_PART_RECONCILED = "сверка выручки выполнена не по всем кварталам"
REV_TOTAL_REASON = ("более широкий тег выручки: валовая прибыль + себестоимость сходятся с ним в пределах 1 %, "
                    "а с выбранным по покрытию тегом -- нет (выбранный тег не включает часть выручки)")


def _recon_parts(facts, cache, e):
    """(валовая прибыль, (себестоимость, тег)) квартала e; отсутствующее слагаемое -- None."""
    try:
        gp = _flow_value(_aux(facts, cache, "GrossProfit"), "GrossProfit", "gross_profit", e)[0]["value"]
    except Refuse:
        gp = None
    for t in COST_OF_REVENUE_TAGS:
        try:
            return gp, (_aux_term(facts, cache, t, e)[0]["value"], t)
        except Refuse:
            continue
    return gp, None


def _recon_target(facts, cache, e):
    """(валовая прибыль + себестоимость, gp, cost, тег себестоимости) квартала e либо None, если любого слагаемого нет
    либо сумма не положительна (сверять не с чем: ни «сошлось», ни «не сошлось» не утверждается)."""
    gp, cost = _recon_parts(facts, cache, e)
    if gp is None or cost is None or gp + cost[0] <= 0:
        return None
    return gp + cost[0], gp, cost[0], cost[1]


def _recon_ok(value, target):
    return target > 0 and abs(value - target) / target <= REV_TOL


def _revenue_total_pick(facts, grid, cands, pick):
    """Вернуть (кандидат, запись-конфликт) либо (pick, None). Кандидат B заменяет pick, если на каждом проверяемом
    квартале B не хуже pick по сходимости с валовой прибылью + себестоимостью, а на последнем квартале, где они
    различаются, B сходится и больше, pick не сходится."""
    cache, best = {}, None
    latest = None                     # самый свежий квартал сетки, где есть значение выбранного тега
    for e in grid:
        if e is not None:
            try:
                _flow_value(pick[3], pick[2], "revenue", e)
                latest = e
            except Refuse:
                pass
    for b in cands:
        if b is pick:
            continue
        rows = []
        for e in grid:
            if e is None:
                continue
            try:
                va = _flow_value(pick[3], pick[2], "revenue", e)[0]["value"]
                vb = _flow_value(b[3], b[2], "revenue", e)[0]["value"]
            except Refuse:
                continue
            tg = _recon_target(facts, cache, e)
            if tg is not None:
                rows.append((e, va, vb, tg[0]))
        diff = [r for r in rows if r[2] > r[1] * (1 + REV_TOL)]
        if not diff or any(_recon_ok(r[1], r[3]) and not _recon_ok(r[2], r[3]) for r in rows):
            continue
        last = diff[-1]
        if last[0] != latest:
            continue      # замена обязана подтверждаться и покрывать самый свежий квартал выбранного тега (QVCG: один старый квартал -- мало)
        if _recon_ok(last[2], last[3]) and not _recon_ok(last[1], last[3]):
            if best is None or len(diff) > len(best[1]):
                best = (b, diff)
    if best is None:
        return pick, None
    b, diff = best
    e, va, vb, tg = diff[-1]
    return b, {"field": "revenue", "chosen": b[2],
               "rejected": [{"tag": pick[2], "value_at_check": va}], "check_period": e,
               "chosen_value_at_check": vb, "gross_profit_plus_cost_of_revenue": tg,
               "quarters_compared": len(diff), "reason": REV_TOTAL_REASON}


def _revenue_partial_pass(facts, grid, cells):
    """Пометка revenue_partial у кварталов, где выручка не сходится с валовой прибылью + себестоимостью больше чем на REV_TOL.
    Число не меняется. Нет слагаемых для проверки -- в ячейке ничего не утверждается, а в файл компании идёт ОДНА строка
    «сверка выручки не выполнена» с причиной (иначе «сверено» и «не сверялось» неотличимы). -> строка для файла либо None."""
    cache, with_rev, checked, no_gp, no_cost, nonpos = {}, 0, 0, 0, 0, 0
    for e in grid:
        if e is None:
            continue
        c = cells.get(("revenue", e))
        if not c or "value" not in c:
            continue
        with_rev += 1
        tg = _recon_target(facts, cache, e)
        if tg is None:
            gp, cost = _recon_parts(facts, cache, e)
            no_gp += gp is None
            no_cost += cost is None
            nonpos += gp is not None and cost is not None
            continue
        checked += 1
        if _recon_ok(c["value"], tg[0]):
            continue
        c[REVENUE_PARTIAL] = {
            "reason": "выручка не сходится с валовой прибылью + себестоимостью того же периода больше чем на 1 %; "
                      "более широкого тега выручки, который сошёлся бы, нет: число может быть неполным",
            "revenue": c["value"], "gross_profit": tg[1], "cost_of_revenue": tg[2], "cost_tag": tg[3],
            "gross_profit_plus_cost_of_revenue": tg[0],
            "diff_pct": round((tg[0] - c["value"]) / tg[0] * 100, 2)}
    if not with_rev or checked == with_rev:
        return None
    why = [t for t in ("нет валовой прибыли в %d кв." % no_gp if no_gp else "", "нет себестоимости в %d кв." % no_cost if no_cost else "",
                       "валовая прибыль + себестоимость не положительна в %d кв." % nonpos if nonpos else "") if t]
    return {"status": REV_NOT_RECONCILED if not checked else REV_PART_RECONCILED, "reason": "; ".join(why),
            "quarters_with_revenue": with_rev, "quarters_reconciled": checked}


MULTI_CLASS_NAME = "per_share_absent_in_companyfacts"   # имя -- только факт («нет в companyfacts»); причину код не проверяет


def _post_cells(facts, grid, cells):
    """Второй проход по ячейкам: операционная прибыль (банк / расчёт / причина), причины отказов по акциям."""
    cache = {}
    for e in grid:
        if e is None:
            continue
        c = cells[("operating_income", e)]
        if "refusal" in c and c["refusal"].startswith(NO_FACT_PREFIXES):
            orig = c["refusal"]
            bank = _is_bank(facts, cache, e)
            if bank:
                cells[("operating_income", e)] = {
                    "refusal": "банк: операционная прибыль не подаётся (в отчёте процентные и непроцентные строки, итога «операционная "
                               "прибыль» нет; признак: %s за этот период). Не вычисляется; прибыль до налога -- в поле pretax_income" % bank,
                    "name": "bank_operating_income_not_reported"}
            else:
                try:
                    cells[("operating_income", e)] = _derive_operating_income(facts, cache, e, cells)
                except Refuse as r:
                    if r.name:
                        cells[("operating_income", e)] = {"refusal": str(r), "name": r.name}
                    else:
                        cells[("operating_income", e)] = {"refusal": "%s; вычислить из строк отчёта нельзя: %s" % (orig, r)}
        for field in FLOW_FIELDS:
            c = cells[(field, e)]
            if "refusal" in c and c["refusal"].startswith("нет факта за период") and field != "operating_income":
                c["refusal"] += _absence_note(facts, field, e)
        eps, sh = cells[("eps_diluted", e)], cells[("shares_diluted", e)]
        if ("refusal" in eps and "refusal" in sh and eps["refusal"].startswith(NO_FACT_PREFIXES)
                and sh["refusal"].startswith(NO_FACT_PREFIXES + ("среднее число акций за квартал",)) and "value" in cells[("net_income", e)]):
            note = ("; возможная причина: у компании несколько классов акций -- прибыль на акцию и среднее число акций подаются по "
                    "классам (с разрезом), companyfacts разрезов не содержит. Число акций одного класса за число акций компании "
                    "не принимается; полное число (с учётом обмениваемых долей) из этих данных получить нельзя")
            for f_ in ("eps_diluted", "shares_diluted"):
                cells[(f_, e)]["refusal"] += note
                cells[(f_, e)]["name"] = MULTI_CLASS_NAME


def _grid(facts, n):
    """Концы кварталов: все концы 80-100-дневных фактов, годовых периодов и балансовых дат по
    тегам инструмента. Дыра между соседними концами > 110 дней даёт кварталы-пустышки (end=None)."""
    ends = set()
    for field in ALL_FIELDS:
        if field in SPECIAL_FIELDS:
            continue
        for tag in TAGS[field]:
            rows, _u = _unit_rows(facts, "us-gaap", tag, field)
            for f in rows:
                if not _forms_ok(f) or not f.get("end") or f.get("val") is None:
                    continue
                if f.get("start"):
                    k = _idx(ef._days(f["start"], f["end"]))
                    if k in (1, 4):
                        ends.add(f["end"])
                else:
                    ends.add(f["end"])
    seq = sorted(ends)
    out = []
    for i, e in enumerate(seq):
        if out and out[-1] is not None:
            gap = ef._days(out[-1], e)
            for _ in range(max(0, round(gap / QDAYS) - 1)):
                out.append(None)
        out.append(e)
    return out[-n:]


def _fy_fp(facts, end):
    """fy/fp -- поля самой отчётности: берём самый ранний по подаче факт с этим концом периода
    (оригинальная отчёт, не сравнительные данные из следующих). Q4: fp=Q4, fy из 10-K."""
    best = None
    for field in ALL_FIELDS:
        if field in SPECIAL_FIELDS:
            continue
        for tag in TAGS[field]:
            rows, _u = _unit_rows(facts, "us-gaap", tag, field)
            for f in rows:
                if f.get("end") == end and _forms_ok(f) and f.get("fy") and f.get("fp"):
                    if best is None or (f.get("filed") or "") < (best.get("filed") or ""):
                        best = f
    if not best:
        return None, None
    return best["fy"], ("Q4" if best["fp"] == "FY" else best["fp"])


def _cover_shares(facts, end, accn_end, concept_getter, cik, as_of):
    units = ef._concept(facts, COVER[0], COVER[1])
    if concept_getter is not None:
        try:
            extra = concept_getter(cik, COVER[0], COVER[1])
            if as_of:
                extra = ef._filter_units_as_of(extra, as_of)
            units = ef._merge_units(units, extra)
        except Exception:
            pass
    if not units or "shares" not in units:
        raise Refuse("нет значения на обложке отчёта (dei:EntityCommonStockSharesOutstanding)")
    rows = [f for f in units["shares"] if _forms_ok(f) and f.get("val") is not None
            and accn_end.get(f.get("accn")) == end]
    if not rows:
        raise Refuse("нет значения на обложке отчёта за этот квартал")
    vals = {f["val"] for f in rows}
    if len(vals) > 1:
        raise Refuse("на обложке несколько значений (классы акций); однозначного числа нет, суммировать без разметки нельзя")
    f = sorted(rows, key=lambda r: r.get("filed") or "")[-1]
    f = dict(f, _unit="shares", _first=_first_info(rows))
    return {"value": f["val"], "method": "reported",
            "sources": [_src(f, COVER[0] + ":" + COVER[1])]}


def _first_of(res):
    """Первая публикация числа из первых публикаций слагаемых. Дата -- самая ПОЗДНЯЯ из first_filed
    слагаемых (день, когда число впервые можно было посчитать); accn/form -- той подачи; значение
    считается тем же способом (вычитание / сумма частей долга), что и текущее."""
    srcs = res["sources"]
    if res["method"] == DERIVED:
        # слагаемые и ПРОВЕРОЧНЫЙ способ: число впервые можно было выдать, когда поданы все (самая поздняя из first_filed)
        bad = [s_ for s_ in srcs if "first_filed" not in s_]
        if bad:
            return {"first_filed_refusal": "слагаемое %s: %s" % (bad[0].get("component"), bad[0].get("first_filed_refusal") or "нет сведений о первой подаче")}
        latest = max(srcs, key=lambda s_: s_["first_filed"])
        out = {"first_filed": latest["first_filed"], "first_accn": latest["first_accn"], "first_form": latest["first_form"]}
        if any("first_value_refusal" in s_ for s_ in srcs):
            out["first_value_refusal"] = next(s_["first_value_refusal"] for s_ in srcs if "first_value_refusal" in s_)
            return out
        first = sum(s_["sign"] * s_.get("first_value", s_["value"]) for s_ in srcs if s_["leg"] == "value")
        if first != res["value"]:
            out["first_value"], out["restated"] = first, True
        return out
    bad = [s_ for s_ in srcs if "first_filed" not in s_]
    if bad:
        reason = bad[0].get("first_filed_refusal") or "нет сведений о первой подаче"
        if len(srcs) > 1:
            reason = "слагаемое %s: %s" % (bad[0].get("role") or bad[0]["tag"], reason)
        return {"first_filed_refusal": reason}
    last = max(srcs, key=lambda s_: s_["first_filed"])
    out = {"first_filed": last["first_filed"], "first_accn": last["first_accn"], "first_form": last["first_form"]}
    if any("first_value_refusal" in s_ for s_ in srcs):
        out["first_value_refusal"] = next(s_["first_value_refusal"] for s_ in srcs if "first_value_refusal" in s_)
        return out
    fv = {(s_.get("role") or "single"): s_.get("first_value", s_["value"]) for s_ in srcs}
    if len(srcs) == 1:
        first = fv["single"]
    elif "minuend" in fv:
        first = fv["minuend"] - fv["subtrahend"]
    else:
        first = sum(fv.values())          # части долга: noncurrent + current
    # сравниваем с числом ДО приведения к базе сплита: first_value хранится в базе первой подачи
    cur = res.get("raw_value", res["value"])
    if first != cur:
        out["first_value"], out["restated"] = first, True
    return out


def _number(res, compact=False):
    top = max(res["sources"], key=lambda s_: s_["filed"] or "") if res["method"] == DERIVED else res["sources"][0]
    out = {"value": res["value"], "unit": res["sources"][0]["unit"], "tag": DERIVED if res["method"] == DERIVED else top["tag"],
           "form": top["form"], "accn": top["accn"],
           "filed": max(s["filed"] or "" for s in res["sources"]) or None,
           "period_start": res.get("period_start"), "period_end": res.get("period_end"),
           "method": res["method"]}
    out.update(_first_of(res))
    out["accns"] = list(dict.fromkeys(s["accn"] for s in res["sources"])) if res["method"] == DERIVED else [s["accn"] for s in res["sources"]]
    if res.get("derivation"):
        out["derivation"] = res["derivation"]
        out["check_diff_pct"] = res["derivation"]["diff_pct"]       # расхождение двух способов -- рядом с числом
    # --compact: у числа «как есть» из одного факта sources дублирует поля самого значения.
    # Расчётные способы и сумма двух частей долга оставляют sources: иначе слагаемые не видны.
    if not (compact and res["method"] == "reported" and len(res["sources"]) == 1):
        out["sources"] = res["sources"]
    if res.get("approx"):
        out["approx"] = True
    for k in ("raw_value", "split_adjusted", "period_days", "state", "excluded_leases", "composition", "reconciled_to", "line", "basis", "quarter_basis",
              "face_page", MAY_BE_IN_OTHER, "finance_lease_inside_lines", "flag", "superseded_zero", "contradicted_by", "zero_between_nonzero", "zero_next_to_nonzero", "superseded_refusal", "scope_change", "basis_mismatch", "mixed_value", "basis_unverified", "basis_unverified_reason", REVENUE_PARTIAL):
        if k in res:
            out[k] = res[k]
    return out


def _explicit_series(ticker, facts):
    out = {}
    for (t, field), spec in EXPLICIT_LINES.items():
        if t != ticker:
            continue
        sers = []
        for tag in spec["tags"]:
            rows, _u = _unit_rows(facts, "us-gaap", tag, field)
            ser = _Series(rows, False)
            if ser.by:
                sers.append((tag, ser))
        out[field] = sers
    return out


def _explicit_cell(ticker, field, facts, end, explicit_sers):
    """Клетка по явной строке отчёта компании; None -- явной строки нет или и она отказывает (прежний отказ остаётся)."""
    spec = EXPLICIT_LINES.get((ticker, field))
    if not spec or end < spec["valid_from_end"]:     # до даты, на которой подпись строки прочитана, строка не применяется
        return None
    for tag, ser in explicit_sers.get(field, []):
        try:
            res, qs = _cell(field, ser, tag, end)
        except Refuse:
            continue
        res["period_start"], res["period_end"] = qs, end
        res["line"] = {"label": spec["line"], "includes": spec["includes"],
                       "separate_lines_not_included": spec["separate_lines_not_included"],
                       "line_verified_accn": spec["line_verified_accn"]}
        if spec.get("scope_note"):
            res["line"]["scope_note"] = spec["scope_note"]
        return res
    return None


def _capex_year_ends(ticker, facts, ends):
    """Концы финансовых лет сетки: конец годового (4 квартала) факта по любому тегу capex компании. {конец: [теги]}."""
    tags = list(TAGS["capex"])
    for (t, field), spec in EXPLICIT_LINES.items():
        if t == ticker and field == "capex":
            tags += [x for x in spec["tags"] if x not in tags]
    out = {}
    for tag in tags:
        rows, _u = _unit_rows(facts, "us-gaap", tag, "capex")
        for (s_, e_), f in _Series(rows, False).by.items():
            if e_ in ends and s_ is not None and _idx(ef._days(s_, e_)) == 4:
                out.setdefault(e_, [])
                if tag not in out[e_]:
                    out[e_].append(tag)
    return out


def _capex_reconcile(ticker, facts, grid, cells):
    """Сумма четырёх кварталов финансового года = годовое значение из 10-K (то же тег и период). Расхождение больше 1 % --
    failed с причиной (Q4 клетка становится именованным отказом: число, не прошедшее сверку, не выдаём).
    Каждый финансовый год сетки получает запись: ok / failed / not_checked (с причиной): молча пропущенных лет нет."""
    out = []
    real = set(e for e in grid if e)
    ye = _capex_year_ends(ticker, facts, real)
    for i, e in enumerate(grid):
        if e is None or e not in ye:
            continue
        rec = {"fiscal_year_end": e}

        def nc(reason, **kw):
            rec.update(status="not_checked", reason=reason, **kw)
            out.append(rec)
        if i < 3:
            nc("в сетке нет трёх предыдущих кварталов года (начало ряда)")
            continue
        qs = grid[i - 3:i + 1]
        if any(x is None for x in qs):
            nc("в четырёх кварталах года есть пропуск сетки (нет квартала отчётности)")
            continue
        cs = [cells.get(("capex", x)) for x in qs]
        missing = [x for x, c in zip(qs, cs) if not (c and "value" in c)]
        if missing:
            nc("у кварталов %s нет значения capex (отказ): сумму четырёх кварталов не из чего составить" % ", ".join(missing))
            continue
        q4 = cs[3]
        if q4.get("method") != "fy_minus_9m":
            nc("Q4 получен способом %s, а не годом минус девять месяцев: сверка суммы с годом этим кодом не делается" % q4.get("method"))
            continue
        tag = q4["sources"][0]["tag"]
        rows, _u = _unit_rows(facts, "us-gaap", tag, "capex")
        yr = [f for (s_, e_), f in _Series(rows, False).by.items() if e_ == e and s_ is not None and _idx(ef._days(s_, e_)) == 4]
        if not yr:
            nc("по тегу Q4 (%s) годового значения на эту дату нет (годовые значения есть по: %s)" % (tag, ", ".join(ye[e])), tag=tag)
            continue
        annual = yr[0]["val"]
        tot = sum(c["value"] for c in cs)
        diff = abs(tot - annual) / max(abs(annual), 1)
        rec.update({"quarters_sum": tot, "annual": annual, "annual_accn": yr[0].get("accn"),
                    "tag": tag, "diff_pct": round(diff * 100, 4), "status": "ok" if diff <= CAPEX_RECON_TOL else "failed"})
        if rec["status"] == "failed":
            rec["reason"] = "сумма четырёх кварталов %s расходится с годовым значением %s больше чем на 1%%" % (tot, annual)
            cells[("capex", e)] = {"refusal": "сверка не сошлась (failed): " + rec["reason"] + " (accn %s)" % yr[0].get("accn"),
                                   "name": "capex_reconcile_failed"}
        out.append(rec)
    return out


def _debt_zero_context(grid, cells):
    """Ноль долга (state=no_debt) среди ненулевых: число НЕ меняется, рядом пометка с ближайшими кварталами, где долг больше нуля
    (отказы и подряд идущие нули пропускаются). С двух сторон -- zero_between_nonzero; с одной -- zero_next_to_nonzero."""
    idx = [i for i, e in enumerate(grid) if e]

    def nearest(pos, step):
        j = pos + step
        while 0 <= j < len(grid):
            e = grid[j]
            c = cells.get(("debt_total", e)) if e else None
            if c and "value" in c and c["value"] > 0:
                return {"period_end": e, "value": c["value"], "accn": c["sources"][0]["accn"], "grid_steps": abs(j - pos)}
            j += step
        return None
    for i in idx:
        c = cells.get(("debt_total", grid[i]))
        if not (c and "value" in c and c.get("state") == "no_debt"):
            continue
        p, n = nearest(i, -1), nearest(i, 1)
        if p and n:
            c["zero_between_nonzero"] = {"prev": p, "next": n}
        elif p or n:
            c["zero_next_to_nonzero"] = {"prev": p, "next": n}


def _scope_change(ticker, grid, cells):
    """Первая клетка поля, взятая по явной строке с более широким охватом (scope_note): смена охвата видна в самой клетке
    (с последним значением прежнего тега до неё). Остальные клетки несут scope_note в line."""
    for (t, field), spec in EXPLICIT_LINES.items():
        if t != ticker or not spec.get("scope_note"):
            continue
        prev = None
        for e in grid:
            if e is None:
                continue
            c = cells.get((field, e))
            if c and "value" in c and "line" in c:
                ch = {"note": spec["scope_note"], "new_line": spec["line"]}
                if prev:
                    ch.update(previous_period_end=prev[0], previous_tag=prev[1], previous_value=prev[2])
                c["scope_change"] = ch
                break
            if c and "value" in c:
                prev = (e, c["sources"][0]["tag"], c["value"])


def _face_for(deps, cells, e, cik):
    """Читатель лицевых страниц для _debt и accn-подсказка даты (отчёт, в котором лежат балансовые факты этой даты)."""
    rd = deps.get("face_page")
    if not rd:
        return None
    # отчёт даты: первая подача балансового факта (оригинальный отчёт, где дата -- основной столбец), а не последняя перепубликация
    hint = next((c["sources"][0].get("first_accn") or c["sources"][0]["accn"] for f in ("cash", "receivables", "inventory", "short_term_investments")
                 for c in [cells.get((f, e))] if c and "value" in c and c.get("sources")), None)
    return {"read": lambda accn: rd(cik, accn), "cache": deps.setdefault("_face_cache", {}), "hint": hint}


def build_company(ticker, as_of, n, deps, compact=False):
    """Файл-словарь одной компании. Любой сбой компании -- company_refusal, не исключение."""
    base = {"ticker": ticker, "as_of": as_of, "quarters_requested": n, "quarters": []}
    try:
        cik = deps["resolve_cik"](ticker)
    except Exception as e:
        return dict(base, company_refusal={"reason": "ошибка сети при поиске CIK: %s" % str(e)[:120]})
    if not cik:
        return dict(base, company_refusal={"reason": "неизвестный тикер: нет в списке SEC"})
    try:
        raw = deps["companyfacts"](cik)
    except Exception as e:
        return dict(base, cik=cik, company_refusal={"reason": "ошибка сети при загрузке отчётности: %s" % str(e)[:120]})
    facts = ef._filter_facts_as_of(raw, as_of)
    base["cik"] = cik
    base["entity_name"] = (raw or {}).get("entityName")
    forms = set()
    for tax in ((facts or {}).get("facts") or {}).values():
        for blk in tax.values():
            for rows in (blk.get("units") or {}).values():
                forms.update(str(f.get("form", "")) for f in rows)
    if not any(f.startswith("10-Q") for f in forms):
        if any(f.startswith(("20-F", "40-F", "6-K")) for f in forms):
            why = "компания подаёт 20-F/6-K: квартальных фактов в XBRL нет"
        else:
            why = "в отчётности до этой даты нет ни одного 10-Q: квартальных фактов нет"
        return dict(base, company_refusal={"reason": why})

    grid = _grid(facts, n)
    if not grid:
        return dict(base, company_refusal={"reason": "нет ни одного периода по тегам инструмента"})

    # серии и выбор одного тега на поле
    chosen = {}
    conflicts = []
    accn_end = {}
    plans = {}
    for field in ALL_FIELDS:
        if field in SPECIAL_FIELDS:
            continue
        cands = []
        for pri, tag in enumerate(TAGS[field]):
            rows, _u = _unit_rows(facts, "us-gaap", tag, field)
            ser = _Series(rows, field in DROP_ZERO)
            for f in ser.by.values():
                if f.get("accn") and f.get("end"):
                    accn_end[f["accn"]] = max(accn_end.get(f["accn"], ""), f["end"])
            if not ser.by:
                continue
            got = 0
            for e in grid:
                if e is None:
                    continue
                try:
                    (_flow_value(ser, tag, field, e) if field in FLOW_FIELDS else _instant_value(ser, tag, e))
                    got += 1
                except Refuse:
                    pass
            last = max((e for e in grid if e), default=None)
            cands.append((-got, pri, tag, ser, _last_val(ser, field, last)))
        if cands:
            cands.sort(key=lambda c: (c[0], c[1]))
            top = [c for c in cands if c[0] == cands[0][0]]
            pick = top[0]
            if field == "revenue" and len(top) > 1:
                # Один показатель -- итоговая выручка. При равном покрытии тег-подмножество (OSCR:
                # ASC 606 даёт ~0.1% премий) не должен выигрывать по приоритету таблицы: берём тег с
                # большим значением в последнем квартале и пишем конфликт в файл (громко).
                vals = [(c[4], c) for c in top if c[4] is not None]
                if len(vals) > 1:
                    hi = max(vals, key=lambda v: v[0])
                    lo = min(vals, key=lambda v: v[0])
                    if lo[0] > 0 and hi[0] / lo[0] - 1 > RECON_TOL:
                        pick = hi[1]
                        conflicts.append({"field": field, "chosen": pick[2],
                                          "rejected": [{"tag": c[2], "last_quarter_value": c[4]} for c in top if c is not pick],
                                          "chosen_last_quarter_value": pick[4],
                                          "reason": "теги с равным покрытием расходятся больше чем на 20% в последнем квартале; взят больший (итог, а не часть)"})
            if field == "revenue":
                pick, rev_conflict = _revenue_total_pick(facts, grid, cands, pick)
                if rev_conflict:
                    conflicts.append(rev_conflict)
            chosen[field] = (pick[2], pick[3])
            order = [pick] + [c for c in cands if c is not pick]
            if len(order) > 1:
                plans[field] = _plan_field(field, pick[2], {c[2]: c[3] for c in order})
    # ограничим accn_end датой <= обложки (обложка всегда позже конца периода) -- делается при поиске

    explicit_sers = _explicit_series(ticker, facts)
    cells = {}   # (field, end) -> число или отказ
    qmeta = {}
    for e in grid:
        if e is None:
            continue
        for field in ALL_FIELDS:
            try:
                if field == "debt_total":
                    res, qs = _debt(facts, e, _face_for(deps, cells, e, cik)), None
                elif field == "equity":
                    res, qs = _equity(facts, e), None
                elif field == "shares_outstanding":
                    res, qs = _cover_shares(facts, e, accn_end, deps.get("concept"), cik, as_of), None
                elif field not in chosen:
                    raise Refuse("нет ни одного факта по тегам: %s" % ", ".join(TAGS[field]))
                elif field in plans:
                    res, qs = _planned_cell(field, plans[field], e)
                else:
                    tag, ser = chosen[field]
                    try:
                        res, qs = _cell(field, ser, tag, e)
                    except Refuse as r:
                        if field in DROP_ZERO and e in ser.zero_ends:
                            raise Refuse("в отчёте значение 0; как в годовом коде ноль у этого поля считается отсутствием")
                        raise r
                res["period_start"], res["period_end"] = qs, e
                cells[(field, e)] = res
            except Refuse as r:
                ex = _explicit_cell(ticker, field, facts, e, explicit_sers)
                if ex is not None:
                    ex["superseded_refusal"] = dict({"reason": str(r)}, **({"name": r.name} if r.name else {}))
                    cells[(field, e)] = ex
                else:
                    cells[(field, e)] = dict({"refusal": str(r)}, **({"name": r.name} if r.name else {}),
                                             **({"extra": r.extra} if getattr(r, "extra", None) else {}))
        starts = [c["period_start"] for (f, ee), c in cells.items() if ee == e and "value" in c and c.get("period_start")]
        qmeta[e] = min(starts) if starts else None

    _post_cells(facts, grid, cells)
    rev_recon = _revenue_partial_pass(facts, grid, cells)
    _sti_face_pass(grid, cells, deps, cik)
    _debt_zero_context(grid, cells)
    _scope_change(ticker, grid, cells)
    capex_rec = _capex_reconcile(ticker, facts, grid, cells)
    _apply_splits(grid, cells, facts, cik, as_of, deps)

    quarters, prev = [], None
    for e in grid:
        if e is None:
            quarters.append({"period_start": None, "period_end": None, "fy": None, "fp": None,
                             "fields": {f: {"refusal": {"field": f, "quarter": None, "reason":
                                            "в этом месте нет ни одного квартала отчётности (пропуск между соседними периодами)"}}
                                        for f in ALL_FIELDS}})
            prev = None
            continue
        fy, fp = _fy_fp(facts, e)
        qs = qmeta.get(e) or (_plus1(prev) if prev else None)
        fields = {}
        for field in ALL_FIELDS:
            c = cells[(field, e)]
            if "refusal" in c:
                fields[field] = {"refusal": dict({"field": field, "quarter": e, "reason": c["refusal"]},
                                                 **({"name": c["name"]} if c.get("name") else {}), **(c.get("extra") or {}))}
            else:
                fields[field] = _number(c, compact)
        quarters.append({"period_start": qs, "period_end": e, "fy": fy, "fp": fp, "fields": fields})
        prev = e
    base["quarters"] = quarters
    if capex_rec:
        base["reconcile_capex"] = capex_rec
    used_lines = {f: dict(EXPLICIT_LINES[(ticker, f)]) for (t, f) in EXPLICIT_LINES if t == ticker}
    if used_lines:
        base["explicit_lines"] = used_lines
    base["tags_chosen"] = {f: chosen[f][0] for f in chosen}
    seams, refused = {}, {}
    for field, plan in plans.items():
        used = {}
        for e in grid:
            c = cells.get((field, e)) if e else None
            if c and "value" in c and c.get("method") != DERIVED:
                t = c["sources"][0]["tag"]
                used[t] = min(used.get(t, e), e)
        rep = _seams_report(field, plan, used)
        if rep:
            seams[field] = rep
        un = []
        for t, ser in plan["sers"].items():
            if t in plan["allowed"]:
                continue
            n = sum(1 for e in grid if e and "refusal" in cells[(field, e)] and cells[(field, e)]["refusal"].startswith(("смена тега",)) and ("тег %s " % t) in cells[(field, e)]["refusal"])
            if n:
                un.append({"tag": t, "quarters_left_refused": n, "reason": _seam_reason(plan, t)})
        if un:
            refused[field] = un
    if seams:
        base["tag_seams"] = seams
    if refused:
        base["tag_seams_unverified"] = refused
    if conflicts:
        base["tag_conflicts"] = conflicts
    if rev_recon:
        base["revenue_reconciliation"] = rev_recon
    if deps.get("price_splits"):
        fix_shares(base, deps["price_splits"](ticker))
    return base


def _apply_splits(grid, cells, facts, cik, as_of, deps):
    """Скачки shares_diluted в чистое число раз между соседними кварталами. Подтверждённый сплит
    (перепубликация прежнего периода, механизм годового кода) -- приводим к одной базе (последней);
    неподтверждённый -- отказ по eps_diluted и shares_diluted за кварталы до скачка."""
    pts = [(e, cells[("shares_diluted", e)]) for e in grid if e is not None and "value" in cells.get(("shares_diluted", e), {})]
    if len(pts) < 2:
        return
    try:
        conf = deps["splits"](facts, TAGS["shares_diluted"], cik, as_of) or []
    except Exception:
        conf = []
    jumps = []
    for (ea, a), (eb, b) in zip(pts, pts[1:]):
        lo, hi = sorted((a["value"], b["value"]))
        if lo <= 0:
            continue
        ratio = hi / lo
        factor = next((c for c in ef._CLEAN_SPLIT_FACTORS if abs(ratio - c) / c <= 0.01), None)
        if not factor:
            continue
        fa = max(s["filed"] or "" for s in a["sources"])
        fb = max(s["filed"] or "" for s in b["sources"])
        forward = b["value"] > a["value"]
        ok = forward and any(c["factor"] == factor and fa < c["latest_filed"] and fb > c["earliest_filed"] for c in conf)
        jumps.append((ea, factor, ok, forward))
    order = [e for e in grid if e is not None]
    for ea, factor, ok, forward in jumps:
        before = [e for e in order if e <= ea]
        for e in before:
            for field in ("eps_diluted", "shares_diluted"):
                c = cells.get((field, e))
                if not c or "value" not in c:
                    continue
                if not ok:
                    cells[(field, e)] = {"refusal": "сплит в %s-кратном размере обнаружен по числу акций, но не подтверждён "
                                                    "пересчётом прежних периодов в отчётности: базы акций не сопоставимы" % factor}
                else:
                    raw = c["value"]
                    c["value"] = raw * factor if field == "shares_diluted" else raw / factor
                    c["raw_value"] = raw
                    c["split_adjusted"] = {"factor": factor, "to": "база после сплита", "confirmed": True}
    # производные значения (вычитание), собранные из операндов по разные стороны подтверждённого пересчёта
    for e in order:
        for field in ("eps_diluted",):
            c = cells.get((field, e))
            if not c or "value" not in c or len(c["sources"]) < 2:
                continue
            fl = sorted(s["filed"] or "" for s in c["sources"])
            for s in conf:
                if fl[0] < s["latest_filed"] <= fl[-1]:
                    cells[(field, e)] = {"refusal": "операнды вычитания поданы до и после сплита: базы акций разные"}
                    break


# ---------------------------------------------------------------------------------------------
# Проверка числа акций shares_diluted: единицы, база сплита, нули (задача #1301).
# Источник проверки -- НЕ само число: (1) чистая прибыль / прибыль на акцию того же квартала
# (только при |прибыль на акцию| >= SH_EPS_MIN), (2) где её нет -- ближайший уже проверенный соседний квартал.
# Подтверждено -- значение исправляется, исходное остаётся рядом (as_filed). Не подтверждено -- именованный отказ.
# ---------------------------------------------------------------------------------------------
SH_EPS_MIN = 0.05                       # |прибыль на акцию| ниже -- округление до цента делает отношение негодным
SH_EPS_BAND = (0.5, 2.0)                # сплит: число акций «сходится» с прибылью/EPS, если лежит в этих границах
SH_EPS_UNIT_BAND = (1 / 8.0, 8.0)       # единицы: шире (классы акций, неконтролирующая доля), но степени 1000 (в 1000 раз) не пересекает
SH_GAP_DAYS = 200                       # сосед дальше этого числа дней не источник сверки (пропуск в сетке, другая компания/структура)
SH_NEIGH_BAND = (1 / 3.0, 3.0)          # ... с соседним кварталом -- в этих
SH_UNIT_LIKE = 4.0                      # отношение в пределах такого множителя от степени 1000 похоже на ошибку единиц
SH_UNIT_MULTS = (1000, 1000000, 1 / 1000.0, 1 / 1000000.0)    # множители к поданному значению
SH_SPLIT_FIT = 1.3                      # после приведения к сплиту сосед отличается не больше чем на 30%
SH_SPLIT_GAIN = 1.5                     # и приведение улучшает совпадение не меньше чем в 1.5 раза
SH_JUMP = 3.0                           # самопроверка: соседние кварталы не отличаются больше чем в 3 раза
SH_JUMP_EXCEPTIONS = {}                 # (тикер, конец квартала) -> причина; заполняется явно и печатается


def _num(c):
    return c.get("value") if isinstance(c, dict) and isinstance(c.get("value"), (int, float)) \
        and not isinstance(c.get("value"), bool) else None


def _in(x, band):
    return band[0] <= x <= band[1]


def _implied(q):
    """Число акций, которое следует из чистой прибыли и прибыли на акцию квартала; None -- проверка недоступна."""
    n, e = _num(q["fields"].get("net_income")), _num(q["fields"].get("eps_diluted"))
    ec = q["fields"].get("eps_diluted") or {}
    if n is None or e is None or ec.get("approx") or abs(e) < SH_EPS_MIN or n == 0 or (n > 0) != (e > 0):
        return None
    return n / e


def _scale(v, m):
    if m >= 1:
        return v * int(m)
    d = int(round(1 / m))
    return v // d if v % d == 0 else v / d


def _fits(v, ref, band, mults):
    """Множители из mults (с единицей), при которых v*m сходится с ref; лучший первым."""
    out = []
    for m in (1,) + tuple(mults):
        r = _scale(v, m) / ref
        if _in(r, band):
            out.append((abs(math.log(r)), m))
    return [m for _d_, m in sorted(out)]


def _unit_like(r):
    return any(1 / SH_UNIT_LIKE <= r / (1000.0 ** k) <= SH_UNIT_LIKE for k in (-2, -1, 1, 2))


def _refuse_cell(q, field, reason):
    q["fields"][field] = {"refusal": {"field": field, "quarter": q["period_end"], "reason": reason}}


def _snap(f):
    """Коэффициент в файле цен округлён (0.0833333333): обратный сплит 1:N возвращаем к точному 1/N."""
    k = round(1 / f) if f and f < 1 else None
    return 1.0 / k if k and abs(1 / f - k) < 1e-6 else f


def _split_candidates(splits, end, as_of, filed=None):
    """Какой коэффициент приведения возможен. Документ, поданный ДО сплита, его не содержит: берутся сплиты позже даты подачи
    (и позже конца периода) -- один кандидат. Даты подачи нет -- все хвосты списка сплитов (частично приведённое число)."""
    after = [(d, f) for d, f in sorted((d, _snap(f)) for d, f in (splits or [])) if max(end, filed or end) < d <= as_of and f != 1]
    if filed:
        return [(after, round(math.prod(f for _d_, f in after), 14))] if after else []
    out = []
    for j in range(len(after)):
        p = 1.0
        for _d_, f in after[j:]:
            p *= f
        out.append((after[j:], round(p, 14)))
    return out


def _split_pending(splits, cell, end, as_of):
    """[(сплиты, коэффициент)], которые у ячейки ЕЩЁ не учтены. Ожидаемый коэффициент -- по дате подачи документа ячейки;
    из него вычтено то, что уже учёл прежний механизм приведения (split_adjusted без поля splits, коэффициент factor).
    Ячейка, приведённая этим кодом (есть splits), -- ничего: дважды не приводим."""
    sa = cell.get("split_adjusted")
    if sa and "splits" in sa:
        return []
    f_old = sa.get("factor", 1) if sa else 1
    out = []
    for used, M in _split_candidates(splits, end, as_of, cell.get("filed")):
        mn = round(M / f_old, 14)
        if abs(mn - 1) > 1e-9 and (mn > 1) == (M > 1):
            out.append((used, mn))
    return out


def fix_shares(res, splits, log=None):
    """Исправляет shares_diluted (и eps_diluted при сплите) в словаре одной компании НА МЕСТЕ.
    splits: [(дата 'YYYY-MM-DD', коэффициент)] из prices_long; None -- файла цен нет (сплиты не проверяются, это видно в log).
    Возвращает список записей {ticker, quarter, field, was, now, basis}."""
    log = [] if log is None else log
    qs = [q for q in res.get("quarters", []) if q.get("period_end")]
    ticker, as_of = res.get("ticker"), res.get("as_of")

    def rec(q, field, was, now, basis):
        log.append({"ticker": ticker, "quarter": q["period_end"], "field": field, "was": was, "now": now, "basis": basis})

    # 1) ноль -- именованный отказ
    for q in qs:
        c = q["fields"].get("shares_diluted")
        if _num(c) == 0:
            _refuse_cell(q, "shares_diluted", "компания подала 0 акций (accn %s): ноль не число акций, значение не подставляется" % c.get("accn"))
            rec(q, "shares_diluted", 0, "отказ", "компания подала 0")

    vq = [q for q in qs if (_num(q["fields"].get("shares_diluted")) or 0) > 0]
    cur = {id(q): _num(q["fields"]["shares_diluted"]) for q in vq}      # текущее значение квартала
    done = {id(q) for q in vq if q["fields"]["shares_diluted"].get("unit_fix")}
    fixed_unit = {}

    def neighbour(i):
        best = None
        for j, p in enumerate(vq):
            if id(p) in done and j != i and abs((_d(p["period_end"]) - _d(vq[i]["period_end"])).days) <= SH_GAP_DAYS \
                    and (best is None or abs(j - i) < abs(best - i) or (abs(j - i) == abs(best - i) and j < best)):
                best = j
        return best

    # 2) единицы: якоря -- кварталы, где число сходится с прибылью/EPS без изменений
    for q in vq:
        I = _implied(q)
        if I and id(q) not in done and _in(cur[id(q)] / I, SH_EPS_UNIT_BAND):
            done.add(id(q))
    while True:
        todo = [(i, q) for i, q in enumerate(vq) if id(q) not in done]
        if not todo:
            break
        ranked = []
        for i, q in todo:
            j = neighbour(i)
            if j is not None:
                ranked.append((abs(j - i), i, q, j))
        if ranked:
            ranked.sort(key=lambda t: (t[0], t[1]))
            _dist, i, q, j = ranked[0]
            ref = cur[id(vq[j])]
        else:
            # якорей нет вовсе: единственный источник -- прибыль/EPS (если даёт один ответ), иначе не трогаем
            cand = [(i, q) for i, q in todo if _implied(q)]
            if not cand and not done:
                # сверять не с чем вовсе (прибыли/EPS нет): основа ряда -- квартал с числом ближе всего к медиане ряда, без изменения
                med = sorted(cur[id(p)] for p in vq)[len(vq) // 2]
                seed = min(vq, key=lambda p: abs(math.log(cur[id(p)] / med)))
                done.add(id(seed))
                continue
            if not cand:
                break
            i, q = cand[0]
            ref = None
        v, I = cur[id(q)], _implied(q)
        fe = _fits(v, I, SH_EPS_UNIT_BAND, SH_UNIT_MULTS) if I else []
        fn = _fits(v, ref, SH_NEIGH_BAND, SH_UNIT_MULTS) if ref else []
        m, basis, note = 1, None, None
        if fe and fn:
            both = [x for x in fe if x in fn]
            if both:
                m, basis = both[0], "eps_ratio+neighbour"
            elif I and any(_in(_scale(I, k) / ref, SH_NEIGH_BAND) for k in (1000, 1000000, 1 / 1000.0, 1 / 1000000.0)):
                # прибыль на акцию сама не сходится с числом акций в степень 1000 -- решают соседи
                m, basis, note = fn[0], "neighbour", "eps_diluted квартала сам не сходится с прибылью и числом акций в степень 1000: решает сосед"
            else:
                _refuse_cell(q, "shares_diluted", "единицы числа акций не подтверждены: сверка с прибылью/EPS и с соседним кварталом дают разные "
                             "множители (%s и %s); поданное значение %s не используется" % (fe[0], fn[0], v))
                rec(q, "shares_diluted", v, "отказ", "источники расходятся")
                done.add(id(q))
                continue
        elif fe:
            m, basis = fe[0], "eps_ratio"
        elif fn:
            m, basis = fn[0], "neighbour"
        else:
            ref_any = I or ref
            if ref_any and _unit_like(v / ref_any):
                _refuse_cell(q, "shares_diluted", "число акций %s похоже на ошибку единиц (отношение к %s = %.4g), но степень 1000 не подтверждена "
                             "ни прибылью/EPS, ни соседним кварталом" % (v, "прибыли/EPS квартала" if I else "соседнему кварталу", v / ref_any))
                rec(q, "shares_diluted", v, "отказ", "единицы не подтверждены")
                done.add(id(q))
                continue
        done.add(id(q))
        if m != 1:
            c = q["fields"]["shares_diluted"]
            new = _scale(v, m)
            c["as_filed"] = c.get("raw_value", c["value"])
            c["value"] = new
            c["unit_fix"] = {"multiplier": m, "basis": basis, "reference": (I if basis.startswith("eps") else ref), "reference_kind":
                             "net_income/eps_diluted" if basis.startswith("eps") else "соседний квартал"}
            if note:
                c["unit_fix"]["note"] = note
            cur[id(q)] = new
            fixed_unit[id(q)] = True
            rec(q, "shares_diluted", v, new, "единицы ×%g (%s)" % (m, basis))

    # 3) база сплита: от нового к старому, соседом служит следующий квартал в уже приведённом виде
    for k in range(len(vq) - 2, -1, -1):
        q, nxt = vq[k], vq[k + 1]
        c = q["fields"]["shares_diluted"]
        if "value" not in c or "value" not in nxt["fields"]["shares_diluted"]:
            continue
        if (_d(nxt["period_end"]) - _d(q["period_end"])).days > SH_GAP_DAYS:
            continue
        cands = _split_pending(splits, c, q["period_end"], as_of)
        if not cands:
            continue
        if _split_pending(splits, nxt["fields"]["shares_diluted"], nxt["period_end"], as_of):
            continue            # сосед сам ещё не на сегодняшней базе: сверять с ним нельзя
        v, ref, I = cur[id(q)], cur[id(nxt)], _implied(q)
        e1 = abs(math.log(v / ref))
        best = None
        for used, M in cands:
            eM = abs(math.log(v * M / ref))
            if eM <= math.log(SH_SPLIT_FIT) and eM <= e1 - math.log(SH_SPLIT_GAIN) and (best is None or eM < best[0]):
                best = (eM, used, M)
        basis = "neighbour"
        if best is None and I and not _in(v / I, SH_EPS_BAND):
            for used, M in cands:
                if _in(v * M / I, SH_EPS_BAND):
                    best, basis = (0, used, M), "eps_ratio"
                    break
        if best is None:
            continue
        _e, used, M = best
        was_eps = _eps_state(q, v, M, I)
        c["as_filed"] = c.get("as_filed", c.get("raw_value", c["value"]))
        c["value"] = _scale(v, M) if float(M).is_integer() else int(round(v * M))
        c["split_adjusted"] = _split_note(c.get("split_adjusted"), M, used, as_of, basis, ticker)
        cur[id(q)] = c["value"]
        rec(q, "shares_diluted", v, c["value"], "сплит ×%g (%s)" % (M, basis))
        ec = q["fields"].get("eps_diluted")
        if _num(ec) is None or (ec.get("split_adjusted") or {}).get("splits") or ec["value"] == 0:
            continue
        if was_eps == "adjusted":
            continue
        if was_eps == "same_base" or (c.get("accn") and c.get("accn") == ec.get("accn")):
            ec["as_filed"] = ec.get("raw_value", ec["value"])
            ec["value"] = round(ec["value"] / M, 8)
            ec["split_adjusted"] = _split_note(ec.get("split_adjusted"), M, used, as_of,
                                               "eps_ratio" if was_eps == "same_base" else "same_filing", ticker)
            rec(q, "eps_diluted", ec["as_filed"], ec["value"], "сплит ×%g (EPS на той же базе, что число акций)" % M)
        else:
            _refuse_cell(q, "eps_diluted", "база сплита прибыли на акцию не подтверждена: число акций этого квартала приведено (сплит ×%g), "
                         "а сверка прибыль/EPS недоступна и EPS подан в другом документе (%s и %s)" % (M, ec.get("accn"), c.get("accn")))
            rec(q, "eps_diluted", ec["value"], "отказ", "база сплита EPS не подтверждена")
    return log


def _split_note(old, M, used, as_of, basis, ticker):
    out = {"factor": M, "splits": [{"date": d, "factor": f} for d, f in used], "to": "база на %s" % as_of, "basis": basis,
           "source": "Reports/prices_long/%s.csv" % ticker}
    if old:
        out["previous_adjustment"] = old     # прежний механизм уже привёл ячейку на этот коэффициент; здесь -- остаток
    return out


def _eps_state(q, v, M, I):
    """На какой базе прибыль на акцию относительно числа акций до приведения: same_base / adjusted / unknown."""
    if not I:
        return "unknown"
    if _in(v / I, SH_EPS_BAND):
        return "same_base"
    if _in(v * M / I, SH_EPS_BAND):
        return "adjusted"
    return "unknown"


def _eps_confirms(q):
    """Число акций квартала сходится с прибылью/EPS (в SH_EPS_UNIT_BAND): независимое подтверждение, что значение настоящее."""
    I, v = _implied(q), _num(q["fields"].get("shares_diluted"))
    return bool(I and v and _in(v / I, SH_EPS_UNIT_BAND))


def shares_selfcheck(results, exceptions=None):
    """Соседние кварталы shares_diluted (по порядку, без пропусков сетки) отличаются не больше чем в SH_JUMP раз.
    results: [(тикер, файл-словарь)]. Возвращает (нарушения, исключения). Исключение -- только явное:
      * (тикер, конец квартала) в SH_JUMP_EXCEPTIONS с причиной (сделка, выход на биржу -- решает человек);
      * либо скачок подтверждён прибылью/EPS с ОБЕИХ сторон (число акций сходится с чистой прибылью / EPS в обоих кварталах).
    Всё остальное -- нарушение; список печатается целиком."""
    exc = SH_JUMP_EXCEPTIONS if exceptions is None else exceptions
    bad, ok = [], []
    for t, r in results:
        prev = None
        for q in r.get("quarters", []):
            if not q.get("period_end"):
                prev = None
                continue
            v = _num(q["fields"].get("shares_diluted"))
            if not v or v <= 0:
                continue
            if prev and not (1 / SH_JUMP <= v / prev[1] <= SH_JUMP):
                row = {"ticker": t, "from": prev[0], "to": q["period_end"], "was": prev[1], "now": v, "ratio": v / prev[1]}
                key = (t, q["period_end"])
                if key in exc:
                    row["reason"] = exc[key]
                    ok.append(row)
                elif _eps_confirms(prev[2]) and _eps_confirms(q):
                    row["reason"] = "число акций сходится с чистой прибылью / EPS в обоих кварталах: скачок настоящий"
                    ok.append(row)
                else:
                    bad.append(row)
            prev = (q["period_end"], v, q)
    return bad, ok


def read_price_splits(path):
    """[(дата, коэффициент)] из Reports/prices_long/<T>.csv (splitFactor != 1); None -- файла нет."""
    if not os.path.exists(path):
        return None
    out = []
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                x = float(row["splitFactor"])
            except (KeyError, ValueError):
                continue
            if x != 1.0:
                out.append((row["date"], x))
    return out


def coverage_md(as_of, n, results):
    names = [("revenue", "выручка"), ("operating_income", "операционная прибыль"),

             ("eps_diluted", "прибыль на акцию"), ("ocf", "деньги от основной деятельности"),
             ("capex", "покупка основных средств"), ("receivables", "долги покупателей")]
    L = ["# Покрытие квартальных данных на %s" % as_of, "",
         "В ячейках: сколько кварталов из %d получено из отчётности. Остальное — отказ с причиной (нулей и подстановок нет)." % n, "",
         "«Кварталов в сетке» — сколько кварталов вообще есть в отчётности компании (не больше %d). Если их меньше %d, "
         "кварталов раньше самого раннего просто нет: это не отказы, по ним полей в файле нет. "
         "«restated» — сколько чисел имеют первое опубликованное значение, отличное от текущего." % (n, n), "",
         "| Компания | Кварталов в сетке | Самый ранний квартал | " + " | ".join(h for _k, h in names) +
         " | restated | Без даты первой подачи | Отказов | Первая причина отказа |",
         "|---|---|---|" + "---|" * (len(names) + 4)]
    D, V, C = [], [], []      # строки сводок: долг, вложения, сверка capex
    for t, r in results:
        if r.get("company_refusal"):
            L.append("| %s | — | — | " % t + " | ".join("—" for _ in names) +
                     " | — | — | компания целиком | %s |" % r["company_refusal"]["reason"])
            continue
        qs = r["quarters"]
        real = [q for q in qs if q["period_end"]]
        cnt = ["%d/%d" % (sum(1 for q in qs if "value" in q["fields"][k]), n) for k, _h in names]
        nums = [v for q in qs for v in q["fields"].values() if "value" in v]
        restated = sum(1 for v in nums if v.get("restated"))
        nofirst = sum(1 for v in nums if "first_filed_refusal" in v)
        refs = [(q, f, v["refusal"]) for q in qs for f, v in q["fields"].items() if "refusal" in v]
        first = ("%s, %s: %s" % (refs[0][1], refs[0][0]["period_end"] or "пропущенный квартал", refs[0][2]["reason"])) if refs else "—"
        L.append("| %s | %d | %s | %s | %d | %d | %d | %s |" % (
            t, len(real), real[0]["period_end"] if real else "—", " | ".join(cnt), restated, nofirst, len(refs), first))
        dv = [q["fields"]["debt_total"] for q in real]
        d_debt = sum(1 for v in dv if v.get("state") == "debt")
        d_zero = sum(1 for v in dv if v.get("state") == "no_debt")
        d_nf = sum(1 for v in dv if v.get("refusal", {}).get("name") == DEBT_NOT_FOUND)
        d_contra = sum(1 for v in dv if v.get("refusal", {}).get("name") == DEBT_ZERO_CONTRADICTED)
        d_single = sum(1 for v in dv if v.get("basis", {}).get("kind") == "single_balance_line")
        d_nol = sum(1 for v in dv if v.get("refusal", {}).get("name") == FACE_NO_DEBT_LINE)
        d_unread = sum(1 for v in dv if v.get("refusal", {}).get("name") == FACE_NOT_READ)
        d_other = sum(1 for v in dv if "refusal" in v) - d_nf - d_contra - d_nol - d_unread
        d_flag = sum(1 for v in dv if "zero_between_nonzero" in v or "zero_next_to_nonzero" in v)
        D.append("| %s | %d | %d | %d | %d | %d | %d | %d | %d | %d |" % (t, d_debt, d_zero, d_nf, d_contra, d_other, d_flag, d_single, d_nol, d_unread))
        V.append("| %s | %d/%d | %d/%d |" % (t, sum(1 for q in real if "value" in q["fields"]["short_term_debt_securities"]), len(real),
                                            sum(1 for q in real if "value" in q["fields"]["short_term_equity_securities"]), len(real)))
        rc = r.get("reconcile_capex") or []
        C.append("| %s | %d | %d | %d |" % (t, sum(1 for x in rc if x["status"] == "ok"), sum(1 for x in rc if x["status"] == "failed"),
                                            sum(1 for x in rc if x["status"] == "not_checked")))
    if D:
        L += ["", "## Долг (debt_total): кварталов по состояниям", "",
              "«долг» -- число; «долга нет» -- ноль в отчёте, на ту же дату других положительных тегов долга нет; «не найдено» -- "
              "отказ debt_not_found; «ноль опровергнут» -- отказ debt_zero_contradicted; «иной отказ» -- прочие причины; "
              "«пометка нуля» -- у нуля есть zero_between_nonzero / zero_next_to_nonzero; «одна строка» -- число по правилу single_balance_line "
              "(лицевая страница баланса, #1365; входит в «долг»); «нет строки долга» -- no_debt_line_on_balance (НЕ «долга нет»); "
              "«страница не прочиталась» -- debt_face_page_unreadable.", "",
              "| Компания | долг | долга нет | не найдено | ноль опровергнут | иной отказ | пометка нуля | из них одна строка | нет строки долга | страница не прочиталась |",
              "|---|---|---|---|---|---|---|---|---|---|"] + D
        L += ["", "## Краткосрочные вложения: кварталов со значением", "",
              "| Компания | долговые бумаги | акции |", "|---|---|---|"] + V
        L += ["", "## Сверка capex (сумма четырёх кварталов против года): финансовых лет", "",
              "| Компания | сошлось | не сошлось | не проверялось |", "|---|---|---|---|"] + C
        tot = [sum(int(r.split("|")[i]) for r in C) for i in (2, 3, 4)]
        L += ["", "Итого по файлу: сошлось %d, не сошлось %d, не проверялось %d." % tuple(tot)]
    return "\n".join(L) + "\n"


def _fmt(x):
    if isinstance(x, float) and x == int(x):
        x = int(x)
    return ("{:,}".format(x).replace(",", " ")) if isinstance(x, (int, float)) and not isinstance(x, bool) else str(x)


def shares_fix_md(run_date, log, bad, ok, no_prices):
    L = ["# Исправление числа акций (shares_diluted) и базы сплита EPS — %s" % run_date, "",
         "Инструмент: `python3 tools/quarterly_facts.py fix-shares` (функция `fix_shares`). Источник проверки — чистая прибыль / прибыль на акцию "
         "того же квартала (при |EPS| ≥ %s), где её нет — ближайший проверенный соседний квартал (не дальше %d дней); сплиты — "
         "`splitFactor` из `Reports/prices_long/<T>.csv`. Исходное значение остаётся в поле `as_filed`; основание — в `unit_fix` / `split_adjusted`. "
         "Не подтверждено — именованный отказ, значение не подставляется." % (SH_EPS_MIN, SH_GAP_DAYS), "",
         "Изменено значений: %d, компаний: %d." % (len(log), len({r["ticker"] for r in log})), "",
         "| Компания | Квартал | Поле | Было | Стало | Основание |", "|---|---|---|---|---|---|"]
    for r in sorted(log, key=lambda r: (r["ticker"], r["quarter"], r["field"])):
        L.append("| %s | %s | %s | %s | %s | %s |" % (r["ticker"], r["quarter"], r["field"], _fmt(r["was"]), _fmt(r["now"]), r["basis"]))
    L += ["", "## Самопроверка: соседние кварталы shares_diluted не отличаются больше чем в %g раз" % SH_JUMP, "",
          "Явные исключения (скачок подтверждён и назван): %d." % len(ok)]
    for r in ok:
        L.append("- %s %s → %s: %s → %s (×%.3g) — %s" % (r["ticker"], r["from"], r["to"], _fmt(r["was"]), _fmt(r["now"]), r["ratio"], r["reason"]))
    L += ["", "НЕ ОБЪЯСНЕНО (скачок остался, причина данными не установлена; не исправлен и не спрятан): %d." % len(bad)]
    for r in bad:
        L.append("- %s %s → %s: %s → %s (×%.3g)" % (r["ticker"], r["from"], r["to"], _fmt(r["was"]), _fmt(r["now"]), r["ratio"]))
    if no_prices:
        L += ["", "Без файла цен (сплиты не проверялись): %s." % ", ".join(sorted(no_prices))]
    L += ["", "## Границы метода (что НЕ проверялось)", "",
          "- eps_diluted четвёртых кварталов (method=fy_minus_9m, approx) не приводится: у такого квартала нет числа акций, по которому можно подтвердить базу.",
          "- Квартал, у которого ближайший проверенный сосед дальше %d дней (пропуски в сетке), сверкой с соседом не проверяется и остаётся как есть." % SH_GAP_DAYS,
          "- eps_diluted, не сходящийся с чистой прибылью и числом акций в степень 1000 (не сплит), здесь не правится: поле не входило в задачу единиц."]
    return "\n".join(L) + "\n"


def fix_main(argv):
    ap = argparse.ArgumentParser(prog="quarterly_facts.py fix-shares")
    ap.add_argument("--dir", required=True, help="каталог *_<as-of>.json (Reports/quarterly_long_v2)")
    ap.add_argument("--prices-dir", required=True, help="Reports/prices_long")
    ap.add_argument("--report", default="", help="куда записать таблицу «компания, квартал, было, стало, основание»")
    ap.add_argument("--run-date", default="")
    ap.add_argument("--write", action="store_true", help="записать изменённые файлы и COVERAGE (без флага -- только отчёт)")
    a = ap.parse_args(argv)
    files = sorted(glob.glob(os.path.join(a.dir, "*_????-??-??.json")))
    results, log, changed, no_prices, texts = [], [], {}, [], {}
    for f in files:
        t = os.path.basename(f).rsplit("_", 1)[0]
        with open(f, encoding="utf-8") as fh:
            text = fh.read()
        r = json.loads(text)
        results.append((t, r))
        texts[t] = (f, text)
        if r.get("company_refusal"):
            continue
        sp = read_price_splits(os.path.join(a.prices_dir, "%s.csv" % t))
        if sp is None:
            no_prices.append(t)
        one = fix_shares(r, sp)
        if one:
            log += one
            changed[t] = r
    bad, ok = shares_selfcheck(results)
    run_date = a.run_date or dt.date.today().isoformat()
    md = shares_fix_md(run_date, log, bad, ok, no_prices)
    print("изменено значений: %d, компаний: %d (%s)" % (len(log), len(changed), ", ".join(sorted(changed))))
    print("без файла цен (сплиты не проверялись): %s" % (", ".join(sorted(no_prices)) or "нет"))
    print("самопроверка: исключений названо %d, НЕ ОБЪЯСНЕНО %d" % (len(ok), len(bad)))
    for r in ok:
        print("  исключение: %s %s -> %s x%.3g: %s" % (r["ticker"], r["from"], r["to"], r["ratio"], r["reason"]))
    for r in bad:
        print("  НЕ ОБЪЯСНЕНО: %s %s -> %s %s -> %s x%.3g" % (r["ticker"], r["from"], r["to"], _fmt(r["was"]), _fmt(r["now"]), r["ratio"]))
    if a.write:
        for t, r in changed.items():
            with open(texts[t][0], "w", encoding="utf-8") as fh:
                json.dump(r, fh, ensure_ascii=False, indent=1)
        for cf in glob.glob(os.path.join(a.dir, "COVERAGE*_????-??-??.md")):
            with open(cf, encoding="utf-8") as fh:
                lines = fh.read().split("\n")
            for t, r in changed.items():
                row = coverage_md(r["as_of"], r["quarters_requested"], [(t, r)]).rstrip("\n").split("\n")[-1]
                lines = [row if ln.startswith("| %s |" % t) else ln for ln in lines]
            with open(cf, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines))
        if a.report:
            with open(a.report, "w", encoding="utf-8") as fh:
                fh.write(md)
    return 3 if bad else 0


def _get_text(url):
    import gzip
    import urllib.request
    ef._throttle()
    req = urllib.request.Request(url, headers={"User-Agent": ef.SEC_USER_AGENT, "Accept-Encoding": "gzip, deflate"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", "replace")


def _face_page_live(cik, accn):
    """(страница, url): лицевая страница баланса отчёта accn. Какая R-страница баланс -- по FilingSummary.xml (ShortName), не по номеру."""
    base = "https://www.sec.gov/Archives/edgar/data/%d/%s/" % (int(cik), accn.replace("-", ""))
    summ = _get_text(base + "FilingSummary.xml")
    for m in re.finditer(r"<Report\b[^>]*>(.*?)</Report>", summ, re.S):
        nm = re.search(r"<ShortName>(.*?)</ShortName>", m.group(1), re.S)
        fn = re.search(r"<HtmlFileName>(.*?)</HtmlFileName>", m.group(1), re.S)
        if nm and fn and FACE_TITLE_OK.search(nm.group(1)) and not FACE_TITLE_NO.search(nm.group(1)):
            return parse_face_page(_get_text(base + fn.group(1))), base + fn.group(1)
    raise Refuse("в FilingSummary отчёта %s нет страницы баланса" % accn, FACE_NOT_READ)


def compare_runs(old_dir, new_dir, old_sfx, new_sfx, run_date):
    """(#1365) Сравнение двух прогонов одного as-of: каждая клетка (тикер, квартал, поле). Клетки с ЧИСЛОМ в прежнем файле обязаны
    остаться теми же; исключения называются. Возвращает (markdown, число_исключений)."""
    rows, exceptions, added, renamed, same, flags = [], [], [], [], 0, []
    for fn in sorted(glob.glob(os.path.join(old_dir, "*_%s%s.json" % (run_date, old_sfx)))):
        t = os.path.basename(fn).split("_")[0]
        nf = os.path.join(new_dir, "%s_%s%s.json" % (t, run_date, new_sfx))
        if not os.path.exists(nf):
            exceptions.append((t, "-", "-", "нет нового файла"))
            continue
        old, new = json.load(open(fn, encoding="utf-8")), json.load(open(nf, encoding="utf-8"))
        if old.get("company_refusal") or new.get("company_refusal"):
            if old.get("company_refusal") != new.get("company_refusal"):
                exceptions.append((t, "-", "-", "отказ компании изменился"))
            continue
        oq = {q["period_end"]: q for q in old["quarters"] if q["period_end"]}
        nq = {q["period_end"]: q for q in new["quarters"] if q["period_end"]}
        for e in sorted(set(oq) | set(nq)):
            if e not in oq or e not in nq:
                exceptions.append((t, e, "-", "квартал есть только в одном прогоне"))
                continue
            for f in sorted(set(oq[e]["fields"]) | set(nq[e]["fields"])):
                a, b = oq[e]["fields"].get(f), nq[e]["fields"].get(f)
                if a == b:
                    same += 1
                    continue
                a_num, b_num = a is not None and "value" in a, b is not None and "value" in b
                if f == "debt_total" and a_num and b_num and {k: v for k, v in a.items() if k != MAY_BE_IN_OTHER} == \
                        {k: v for k, v in b.items() if k != MAY_BE_IN_OTHER}:
                    flags.append((t, e, a.get("value"), a.get(MAY_BE_IN_OTHER), b.get(MAY_BE_IN_OTHER)))       # (#1372) число и всё остальное то же; изменилась только пометка
                elif f == "debt_total" and not a_num and b_num:
                    added.append((t, e, b))
                elif f == "debt_total" and not a_num and not b_num:
                    renamed.append((t, e, (a or {}).get("refusal", {}), b.get("refusal", {})))
                else:
                    exceptions.append((t, e, f, "было %s, стало %s" % (json.dumps(a, ensure_ascii=False)[:90], json.dumps(b, ensure_ascii=False)[:90])))
    L = ["# Сравнение прогонов %s: прежний (суффикс «%s») и новый («%s»)" % (run_date, old_sfx, new_sfx), "",
         "Клеток без изменений: %d. Добавлено чисел долга: %d. Отказ по долгу остался отказом (причина/имя уточнены): %d. "
         "Число прежнее, изменилась только пометка current_part_may_be_in_other: %d. "
         "**Исключений (изменилась клетка с числом или не-долговая клетка): %d.**" % (same, len(added), len(renamed), len(flags), len(exceptions)), "",
         "## Исключения", ""]
    L += ["- %s %s %s: %s" % x for x in exceptions] or ["нет"]
    L += ["", "## Число прежнее, пометка изменилась (current_part_may_be_in_other)", "",
          "| Компания | Дата | Число | Пометка была | Пометка стала |", "|---|---|---|---|---|"]
    L += ["| %s | %s | %s | %s | %s |" % (t, e, v, "; ".join(x["line"] for x in (a or [])) or "—",
                                           "; ".join("%s [%s]" % (x["line"], x.get("reason")) for x in (b or [])) or "—") for t, e, v, a, b in flags]
    L += ["", "## Добавленные числа долга (были отказом)", "",
          "| Компания | Дата | Строка лицевой страницы | Тег | accn | Что взято | Пометка current_part_may_be_in_other |", "|---|---|---|---|---|---|---|"]
    L += ["| %s | %s | %s | %s | %s | %s (%s) | %s |" % (
        t, e, b.get("basis", {}).get("line") or " + ".join("«%s» %s" % (x["line"], x["value"]) for x in b.get("basis", {}).get("lines", [])),
        b["tag"] if b.get("basis", {}).get("kind") != FACE_SUM_KIND else " + ".join(x["tag"] for x in b["basis"]["lines"]),
        b["accn"], b["value"], b.get("basis", {}).get("kind"),
        "; ".join(x["line"] for x in b.get(MAY_BE_IN_OTHER, [])) or "—") for t, e, b in added]
    L += ["", "## Отказы по долгу: имя до -> после", ""]
    cnt = {}
    states = {}
    for t, e, _a, b in renamed:
        if b.get("state"):
            states.setdefault((t, b["state"]), []).append(e)
    for _t, _e, a, b in renamed:
        k = "%s -> %s" % (a.get("name"), b.get("name"))
        cnt[k] = cnt.get(k, 0) + 1
    L += ["- %s: %d" % (k, v) for k, v in sorted(cnt.items())] or ["нет"]
    L += ["", "## Состояния по лицевой странице (отказ с состоянием): компания -- состояние -- кварталов -- даты", ""]
    L += ["- %s -- %s -- %d -- %s" % (t, st, len(ds), ", ".join(ds)) for (t, st), ds in sorted(states.items())] or ["нет"]
    return "\n".join(L) + "\n", len(exceptions)


def compare_main(argv):
    ap = argparse.ArgumentParser(prog="quarterly_facts.py compare")
    ap.add_argument("--dir", required=True)
    ap.add_argument("--run-date", required=True)
    ap.add_argument("--old-suffix", default="")
    ap.add_argument("--new-suffix", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    md, n = compare_runs(a.dir, a.dir, a.old_suffix, a.new_suffix, a.run_date)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(md)
    print("исключений: %d" % n)
    return 0


_FILE_RE = re.compile(r"^(?P<t>.+?)_(?P<d>\d{4}-\d{2}-\d{2})(?:_r(?P<r>\d+))?\.json$")


def _newest_file(dirpath, ticker, before=None, only=None):
    """Самый свежий файл тикера (дата, затем ревизия _rN); before -- дата строго раньше; only -- ровно эта дата."""
    best = None
    for fn in os.listdir(dirpath):
        m = _FILE_RE.match(fn)
        if not m or m.group("t") != ticker or (before and m.group("d") >= before) or (only and m.group("d") != only):
            continue
        k = (m.group("d"), int(m.group("r") or 0))
        if best is None or k > best[0]:
            best = (k, os.path.join(dirpath, fn))
    return best[1] if best else None


def _cell_state(c):
    return "num" if isinstance(c, dict) and "value" in c else ("refusal" if isinstance(c, dict) and "refusal" in c else "absent")


def compare_fields(old_dir, new_dir, new_date, tickers):
    """(#1410) Сверка нового прогона с прежними файлами по КАЖДОМУ полю каждого квартала (прежний файл не меняется).
    same -- число то же; changed -- числа разные (старое, новое, accn); appeared -- было отказом/не было поля, стало число;
    vanished -- было число, стало отказом/нет квартала (с причиной); both_refusal / new_only_quarter -- справочно.
    -> dict(per_field, changed, appeared, vanished, missing_files)."""
    per, changed, appeared, vanished, missing, gone_companies = {}, [], [], [], [], []
    for t in tickers:
        of, nf = _newest_file(old_dir, t, before=new_date), _newest_file(new_dir, t, only=new_date)
        if not of or not nf:
            missing.append((t, "нет прежнего файла" if not of else "нет нового файла"))
            continue
        old, new = json.load(open(of, encoding="utf-8")), json.load(open(nf, encoding="utf-8"))
        if old.get("company_refusal") or new.get("company_refusal"):
            if old.get("company_refusal") and not new.get("company_refusal"):
                pass        # прежде была отказом, теперь файл есть: клеток для сравнения «было число» нет
            elif new.get("company_refusal") and not old.get("company_refusal"):
                vanished.append((t, "-", "-", "новый файл -- отказ компании: %s" % (new["company_refusal"] or {}).get("reason")))
                gone_companies.append(t)        # (#1413) компания целиком: считается отдельным числом «компаний», не растворяется в числе клеток
            continue
        oq = {q["period_end"]: q for q in old["quarters"] if q.get("period_end")}
        nq = {q["period_end"]: q for q in new["quarters"] if q.get("period_end")}
        for e, q in oq.items():
            for f, a in q["fields"].items():
                row = per.setdefault(f, dict(same=0, changed=0, appeared=0, vanished=0, both_refusal=0))
                if _cell_state(a) != "num":
                    continue
                b = ((nq.get(e) or {}).get("fields") or {}).get(f)
                if e not in nq:
                    row["vanished"] += 1
                    vanished.append((t, e, f, "квартала нет в новом файле"))
                elif _cell_state(b) != "num":
                    row["vanished"] += 1
                    vanished.append((t, e, f, ((b or {}).get("refusal") or {}).get("reason", "поля нет в новом файле")[:200] if b else "поля нет в новом файле"))
                elif a["value"] == b["value"]:
                    row["same"] += 1
                else:
                    row["changed"] += 1
                    changed.append((t, e, f, a["value"], b["value"], a.get("accn"), b.get("accn")))
        for e, q in nq.items():
            for f, b in q["fields"].items():
                row = per.setdefault(f, dict(same=0, changed=0, appeared=0, vanished=0, both_refusal=0))
                a = ((oq.get(e) or {}).get("fields") or {}).get(f)
                if _cell_state(b) == "num" and _cell_state(a) != "num":
                    row["appeared"] += 1
                    appeared.append((t, e, f, "новый квартал" if e not in oq else ("поля не было в прежнем файле" if a is None else "был отказ")))
                elif _cell_state(b) != "num" and _cell_state(a) != "num":
                    row["both_refusal"] += 1
    return {"per_field": per, "changed": changed, "appeared": appeared, "vanished": vanished, "missing_files": missing, "vanished_companies": gone_companies}


def compare_all_main(argv):
    ap = argparse.ArgumentParser(prog="quarterly_facts.py compare-all")
    ap.add_argument("--dir", required=True)
    ap.add_argument("--new-date", required=True)
    ap.add_argument("--tickers", required=True, help="через запятую или @файл со списком")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    ts = open(a.tickers[1:]).read().split() if a.tickers.startswith("@") else a.tickers.split(",")
    r = compare_fields(a.dir, a.dir, a.new_date, ts)
    L = ["# Сверка прогона %s с прежними файлами по полям" % a.new_date, "", "Компаний в сверке: %d; без пары файлов: %d." % (len(ts), len(r["missing_files"])), "",
         "| Поле | совпало | изменилось | появилось | пропало | отказ в обоих |", "|---|---|---|---|---|---|"]
    tot = dict(same=0, changed=0, appeared=0, vanished=0, both_refusal=0)
    for f, v in sorted(r["per_field"].items()):
        L.append("| %s | %d | %d | %d | %d | %d |" % (f, v["same"], v["changed"], v["appeared"], v["vanished"], v["both_refusal"]))
        for k in tot:
            tot[k] += v[k]
    L.append("| **всего** | %d | %d | %d | %d | %d |" % tuple(tot[k] for k in ("same", "changed", "appeared", "vanished", "both_refusal")))
    L += ["", "Итого пропало: %d клеток и %d компаний целиком (%s)." % (tot["vanished"], len(r["vanished_companies"]), ", ".join(r["vanished_companies"]) or "нет")]
    L += ["", "## Пропавшие (было число, стало отказом) -- должно быть пусто; причина названа", ""]
    L += ["- %s %s %s: %s" % x for x in r["vanished"]] or ["нет"]
    L += ["", "## Изменённые числа: старое -> новое, accn (старый -> новый)", ""]
    L += ["- %s %s %s: %s -> %s; accn %s -> %s" % x for x in r["changed"]] or ["нет"]
    L += ["", "## Без пары файлов", ""] + (["- %s: %s" % x for x in r["missing_files"]] or ["нет"])
    L += ["", "## Появилось: %d (по полям -- в таблице выше; список в JSON рядом)" % len(r["appeared"]), ""]
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    with open(os.path.splitext(a.out)[0] + ".json", "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=1)
    print("совпало %d, изменилось %d, появилось %d, пропало %d клеток и %d компаний" % (tot["same"], tot["changed"], tot["appeared"], tot["vanished"], len(r["vanished_companies"])))
    return 0


def _live_deps():
    return {"resolve_cik": ef._resolve_cik, "companyfacts": ef._companyfacts, "concept": ef._companyconcept,
            "face_page": _face_page_live,
            "price_splits": lambda t: read_price_splits(os.path.join(ROOT, "Reports", "prices_long", "%s.csv" % t)),
            "splits": lambda facts, tags, cik, as_of: ef._detect_confirmed_splits(facts, tags, cik=cik, as_of=as_of)}


def _tickers(args):
    out = []
    if args.tickers:
        out += [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
    if args.watchlist:
        with open(args.watchlist, encoding="utf-8") as f:
            out += [r["ticker"].strip().upper() for r in csv.DictReader(f) if r.get("ticker", "").strip()]
    seen, res = set(), []
    for t in out:
        if t not in seen:
            seen.add(t)
            res.append(t)
    return res


def main(argv, deps=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--tickers", default="")
    ap.add_argument("--watchlist", default="")
    ap.add_argument("--quarters", type=int, default=12)
    ap.add_argument("--compact", action="store_true",
                    help="у чисел method=reported (один факт) не писать sources")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--suffix", default="", help="суффикс имени файлов (например _r2): файлы прежней ревизии не заменяются")
    a = ap.parse_args(argv)
    try:
        _d(a.as_of)
    except ValueError:
        print("as-of должна быть датой YYYY-MM-DD")
        return 2
    tickers = _tickers(a)
    if not tickers or a.quarters < 1:
        print("не заданы тикеры (--tickers / --watchlist) или --quarters < 1")
        return 2
    if deps is None:
        if not os.environ.get("SEC_USER_AGENT"):
            print("SEC_USER_AGENT не задан: запросы в SEC без настоящего User-Agent не отправляем")
            return 2
        deps = _live_deps()
    os.makedirs(a.out_dir, exist_ok=True)
    results, got = [], 0
    for t in tickers:
        try:
            r = build_company(t, a.as_of, a.quarters, deps, a.compact)
        except Exception as e:      # сбой одной компании не останавливает остальные
            r = {"ticker": t, "as_of": a.as_of, "quarters": [],
                 "company_refusal": {"reason": "внутренняя ошибка: %s" % str(e)[:120]}}
        with open(os.path.join(a.out_dir, "%s_%s%s.json" % (t, a.as_of, a.suffix)), "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
        if not r.get("company_refusal"):
            got += 1
        results.append((t, r))
    with open(os.path.join(a.out_dir, "COVERAGE_%s%s.md" % (a.as_of, a.suffix)), "w", encoding="utf-8") as f:
        f.write(coverage_md(a.as_of, a.quarters, results))
    print("компаний получено: %d из %d" % (got, len(tickers)))
    return 0 if got else 4


if __name__ == "__main__":
    sys.exit(fix_main(sys.argv[2:]) if sys.argv[1:2] == ["fix-shares"] else
             compare_main(sys.argv[2:]) if sys.argv[1:2] == ["compare"] else
             compare_all_main(sys.argv[2:]) if sys.argv[1:2] == ["compare-all"] else main(sys.argv[1:]))
