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
                "shares_outstanding"]
ALL_FIELDS = FLOW_FIELDS + STOCK_FIELDS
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
UNITS = {"eps_diluted": ["USD/shares"], "shares_diluted": ["shares"]}
DROP_ZERO = set(ef.DROP_ZERO_FIELDS)
COVER = ("dei", "EntityCommonStockSharesOutstanding")
RECON_TOL = 0.20     # тот же порог, что в edgar_facts() (RECON_TOL)
QDAYS = 91.3125


class Refuse(Exception):
    """Именованный отказ: причина обязательна, значения нет."""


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
    out = {"value": y["val"] - p["val"], "method": method,
           "sources": [_src(_first_union(y, first_sers), tag, "minuend"), _src(_first_union(p, first_sers), tag, "subtrahend")]}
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


def _debt(facts, end):
    def one(tags):
        for tag in tags:
            rows, _u = _unit_rows(facts, "us-gaap", tag, "debt")
            s = _Series(rows, False).instant(end)
            if s:
                return tag, s
        return None, None
    ft, full = one(ef.DEBT_FULL_LT)
    nt, nonc = one(ef.DEBT_NONCURRENT)
    ct, cur = one(ef.DEBT_CUR)
    if full and nonc and cur:
        comp = nonc["val"] + cur["val"]
        if full["val"] and abs(comp - full["val"]) / max(abs(full["val"]), 1) > RECON_TOL:
            raise Refuse("долг спорный: LongTermDebt %s расходится с суммой частей %s больше чем на 20%% (debt_uncertain)"
                         % (full["val"], comp))
    if full:
        return {"value": full["val"], "method": "reported", "sources": [_src(full, ft)]}
    if nonc and cur:
        return {"value": nonc["val"] + cur["val"], "method": "reported",
                "sources": [_src(nonc, nt, "noncurrent"), _src(cur, ct, "current")]}
    if nonc or cur:
        raise Refuse("есть только одна часть долга (%s); недостающую часть нулём не подставляем" %
                     (nt if nonc else ct))
    ct2, comb = one(ef.DEBT_COMBINED)
    if comb:
        return {"value": comb["val"], "method": "reported", "sources": [_src(comb, ct2)]}
    raise Refuse("нет факта на конец периода (ни полного долга, ни его частей)")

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


def _grid(facts, n):
    """Концы кварталов: все концы 80-100-дневных фактов, годовых периодов и балансовых дат по
    тегам инструмента. Дыра между соседними концами > 110 дней даёт кварталы-пустышки (end=None)."""
    ends = set()
    for field in ALL_FIELDS:
        if field in ("debt_total", "shares_outstanding"):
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
        if field in ("debt_total", "shares_outstanding"):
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
    out = {"value": res["value"], "unit": res["sources"][0]["unit"], "tag": res["sources"][0]["tag"],
           "form": res["sources"][0]["form"], "accn": res["sources"][0]["accn"],
           "filed": max(s["filed"] or "" for s in res["sources"]) or None,
           "period_start": res.get("period_start"), "period_end": res.get("period_end"),
           "method": res["method"]}
    out.update(_first_of(res))
    out["accns"] = [s["accn"] for s in res["sources"]]
    # --compact: у числа «как есть» из одного факта sources дублирует поля самого значения.
    # Расчётные способы и сумма двух частей долга оставляют sources: иначе слагаемые не видны.
    if not (compact and res["method"] == "reported" and len(res["sources"]) == 1):
        out["sources"] = res["sources"]
    if res.get("approx"):
        out["approx"] = True
    for k in ("raw_value", "split_adjusted", "period_days"):
        if k in res:
            out[k] = res[k]
    return out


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
        if field in ("debt_total", "shares_outstanding"):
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
            chosen[field] = (pick[2], pick[3])
            order = [pick] + [c for c in cands if c is not pick]
            if len(order) > 1:
                plans[field] = _plan_field(field, pick[2], {c[2]: c[3] for c in order})
    # ограничим accn_end датой <= обложки (обложка всегда позже конца периода) -- делается при поиске

    cells = {}   # (field, end) -> число или отказ
    qmeta = {}
    for e in grid:
        if e is None:
            continue
        for field in ALL_FIELDS:
            try:
                if field == "debt_total":
                    res, qs = _debt(facts, e), None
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
                cells[(field, e)] = {"refusal": str(r)}
        starts = [c["period_start"] for (f, ee), c in cells.items() if ee == e and "value" in c and c.get("period_start")]
        qmeta[e] = min(starts) if starts else None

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
                fields[field] = {"refusal": {"field": field, "quarter": e, "reason": c["refusal"]}}
            else:
                fields[field] = _number(c, compact)
        quarters.append({"period_start": qs, "period_end": e, "fy": fy, "fp": fp, "fields": fields})
        prev = e
    base["quarters"] = quarters
    base["tags_chosen"] = {f: chosen[f][0] for f in chosen}
    seams, refused = {}, {}
    for field, plan in plans.items():
        used = {}
        for e in grid:
            c = cells.get((field, e)) if e else None
            if c and "value" in c:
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
    return "\n".join(L) + "\n"


def _live_deps():
    return {"resolve_cik": ef._resolve_cik, "companyfacts": ef._companyfacts, "concept": ef._companyconcept,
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
        with open(os.path.join(a.out_dir, "%s_%s.json" % (t, a.as_of)), "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
        if not r.get("company_refusal"):
            got += 1
        results.append((t, r))
    with open(os.path.join(a.out_dir, "COVERAGE_%s.md" % a.as_of), "w", encoding="utf-8") as f:
        f.write(coverage_md(a.as_of, a.quarters, results))
    print("компаний получено: %d из %d" % (got, len(tickers)))
    return 0 if got else 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
