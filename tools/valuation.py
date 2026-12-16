#!/usr/bin/env python3
"""Расчёт оценки по закону mailbox/DECISION_2026-12-08_VALUATION_RULES_v4.md (редакция 4, опытная; п. 0.7 закона: код не выдаёт ответ вне закона).

    SEC_USER_AGENT="Имя email" TIINGO_TOKEN=... python3 tools/valuation.py TICKER --as-of YYYY-MM-DD --out-dir DIR
    (то же: --ticker TICKER)

Выход: <TICKER>_<as_of>_valuation.json (машинный: входы с источником, периодом и названием показателя, шаги, ответ) и
<TICKER>_<as_of>_valuation.txt (блок для человека). Два движка: А -- компании с устойчивой прибылью, Б -- без неё (п. 1.2).

Детерминированно: ИИ не вызывается. Чистые правила -- tools/valuation_v4.py; сбор входов -- tools/valuation_gather.py.
compute(I) -- чистая функция входов (на ней стоит can_publish: он пересчитывает напечатанное по тем же входам).
Missing != zero != default: нет входа -> именованный отказ с причиной; при любом отказе ответа и цен покупки нет.
"""
import argparse
import copy
import datetime as dt
import json
import os
import re
import sys
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import valuation_gather as G  # noqa: E402
import valuation_v4 as V  # noqa: E402

LAW_FILE = V.LAW_V4_FILE
EDITION = 4
EXIT_OK, EXIT_NO_ENV, EXIT_PAIR_EXISTS, EXIT_NOT_COMPUTED = 0, 2, 3, 4
ANSWER_RU = {"BUY": "Покупать", "WAIT": "Ждать", "DONT_BUY": "Не покупать", "NOT_COMPUTED": "Не рассчитано",
             "SPEC_HIGH_RISK": "Спекулятивная бумага, высокий риск", "SPEC_NO_COMPARISON": "Спекулятивная бумага: сравнение не сделано",
             "SPEC_REQUIRED_ABOVE": "Спекулятивная бумага: требуемый рост выше фактического",
             "SPEC_REQUIRED_NOT_ABOVE": "Спекулятивная бумага: требуемый рост не выше фактического"}
LAW_NOT_ACCEPTED = "редакция 4 правил не принята: файла закона нет в репозитории или его sha256 не совпадает"
ADDENDUM_FILE_IGNORED = "файл дополнения 1 есть в репозитории, а выход говорит «не принято»: замок и файл разошлись, такой выход не публикуется"
ADDENDUM_NOT_ACCEPTED = "дополнение 1 заявлено принятым, но файла дополнения нет в репозитории или его sha256 не совпадает"
ADDENDUM2_FILE_IGNORED = "файл дополнения 2 есть в репозитории, а выход говорит «не принято»: замок и файл разошлись, такой выход не публикуется"
ADDENDUM2_NOT_ACCEPTED = "дополнение 2 заявлено принятым, но файла дополнения нет в репозитории или его sha256 не совпадает"
ADDENDUM3_FILE_IGNORED = "файл дополнения 3 есть в репозитории, а выход говорит «не принято»: замок и файл разошлись, такой выход не публикуется"
ADDENDUM3_NOT_ACCEPTED = "дополнение 3 заявлено принятым, но файла дополнения нет в репозитории или его sha256 не совпадает"
NO_PORTFOLIO_LINE = None


def refusal(code, reason):
    return {"refused": code, "reason": reason}


is_ref = V.is_ref
num = V.num


def val(x):
    """Число из факта; отказ, пропуск, не число -> None (не ноль)."""
    return x["value"] if isinstance(x, dict) and "value" in x and num(x["value"]) else None


def vals(lst):
    return [val(x) for x in (lst or [])]


def at(lst, i):
    return lst[i] if lst is not None and 0 <= i < len(lst) else None


def _canon(x):
    """JSON-вид: Fraction -> float, tuple -> list. Один и тот же вид у расчёта и у файла, чтобы сверка была точной."""
    if isinstance(x, Fraction):
        return float(x)
    if isinstance(x, dict):
        return {str(k): _canon(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_canon(v) for v in x]
    return x


def _prod(xs):
    k = 1.0
    for f in xs:
        k *= f
    return k


# ----------------------------------------------------------------------------- расчёт

def _splits_after(I, filed):
    """Сплиты ПОСЛЕ подачи документа, из которого взята величина (в документе, поданном позже сплита, число акций уже пересчитано:
    применять сплит повторно нельзя -- п. 0.4 «чтобы сплит не был учтён дважды»)."""
    if not filed:
        return None
    return [s["factor"] for s in I.get("splits") or [] if filed < s["date"] <= I["as_of"]]


def _context(I):
    S = I.get("series") or {}
    c = {k: vals(S.get(k)) for k in ("revenue", "cost_of_revenue", "operating_income", "net_income", "ocf", "capex", "assets",
                                       "current_liabilities", "liabilities", "dividends_paid", "dividend_declared_ps", "shares_diluted")}
    n = len(I.get("ends") or [])
    for k in c:
        c[k] = (c[k] + [None] * n)[:n] if c[k] else [None] * n
    sd = S.get("shares_diluted") or []
    c["early_unread"] = []
    if V.addendum2_on(I.get("addendum2")):            # п. 1.1: год T−3..T−5 с непрочитанным числом акций -- ни одного деления на него
        c["early_unread"] = V.shares_early_unread(S.get("shares_diluted"), I.get("ends"))
        for x in c["early_unread"]:
            c["shares_diluted"][x["index"]] = None
    c["factors"] = [(_splits_after(I, x.get("filed")) if isinstance(x, dict) and "value" in x else None) for x in sd] + [None] * (n - len(sd))
    c["s_adj"] = [(c["shares_diluted"][i] * _prod(c["factors"][i]) if num(c["shares_diluted"][i]) and c["factors"][i] is not None else None)
                  for i in range(n)]

    def ps(total):
        return [(V.per_share(total[i], c["shares_diluted"][i], c["factors"][i]) if c["factors"][i] is not None else None) for i in range(n)]
    c["eps_num"] = c["net_income"]                    # числитель прибыли на акцию: без дополнения 3 -- чистая прибыль (п. 0.4), как всегда
    if V.addendum3_on(I.get("addendum3")):            # дополнение 3, П-1: тот же числитель и в расчёте, и в проверке 1.3
        en = I.get("eps_numerator") or []
        c["eps_num"] = [val(at(en, i)) if isinstance(at(en, i), dict) else None for i in range(n)]
    c["eps"], c["rev_ps"] = ps(c["eps_num"]), ps(c["revenue"])
    c["fcf"] = [V.free_cash_flow(c["ocf"][i], c["capex"][i]) for i in range(n)]
    c["fcf_ps"] = ps(c["fcf"])
    c["absent"] = [is_ref(at(S.get("net_income"), i)) and at(S.get("net_income"), i).get("refused") == "ABSENT" for i in range(n)]
    return c


def _fy_age(I):
    T = at(I.get("ends"), 0)
    if not T:
        return {"days": None, "stale": None, "line": V.data_age(None)["line"], "fy_end": None, "quarterlies": None, "quarterlies_line": None}
    a = V.data_age((G._d(I["as_of"]) - G._d(T)).days)
    f = I.get("filings")
    q = (f or {}).get("quarterlies") if isinstance(f, dict) else None
    ql = ("после годового отчёта подано квартальных отчётов (10-Q): %d, в оценке они не учтены" % q["count"] if q else
          "число квартальных отчётов определить не удалось")
    return {"days": a["days"], "stale": a["stale"], "line": a["line"], "fy_end": T, "quarterlies": (q or {}).get("count"), "quarterlies_line": ql}


def _pe_history(I, c):
    """п. 3.8: цена закрытия последнего торгового дня каждого ФГ (на сегодняшней базе после сплитов) / прибыль на акцию года."""
    pts = []
    for i, e in enumerate(I.get("ends") or []):
        pr = at(I.get("price_history"), i)
        eps = at(c["eps"], i)
        pt = {"fy_end": e, "eps": eps, "pe": None, "price_date": None, "close": None, "price_adjusted": None, "why": None}
        if e is None:
            pt["why"] = "годового отчёта за этот год нет"
        elif not isinstance(pr, dict) or is_ref(pr):
            pt["why"] = (pr or {}).get("reason", "цена не получена")
        elif not num(eps):
            pt["why"] = "прибыль на акцию не прочитана"
        elif eps <= 0:
            pt["why"] = "прибыль на акцию не положительна"
        else:
            cum = _prod(s["factor"] for s in I.get("splits") or [] if pr["date"] < s["date"] <= I["as_of"])
            pt.update(price_date=pr["date"], close=pr["value"], split_factor_after=cum, price_adjusted=pr["value"] / cum, pe=(pr["value"] / cum) / eps)
        pts.append(pt)
    p = val(I.get("price"))
    e1 = at(c["eps"], 0)
    cur = (p / e1) if num(p) and num(e1) and e1 > 0 else None
    return {"points": pts, "current": cur,
            "current_why": None if cur is not None else "не определено: цена или прибыль на акцию последнего года не положительны или не прочитаны",
            "line": "справка о настроении рынка: в последний день года прибыль за этот год ещё не была опубликована"}


def _reading(I):
    """Дополнение 1: замок по файлу и пометки чтения Денег и Долга (в машинном выходе всегда: принято ли дополнение и какие пометки)."""
    info = I.get("addendum1")
    on = V.addendum_on(info)
    return {"addendum1": info if isinstance(info, dict) else None, "accepted": on,
            "line": V.ADDENDUM1_ON_LINE if on else V.ADDENDUM1_OFF_LINE,
            "marks": V.reading_marks(I.get("cash"), I.get("debt"), on)}


def _panel(I, c, marks=None):
    debt, cash = val(I.get("debt")), val(I.get("cash"))
    fcf3 = c["fcf"][:3]
    P = V.quality_panel(c["operating_income"], c["revenue"], c["cost_of_revenue"], c["assets"], c["current_liabilities"],
                        c["net_income"][:3], fcf3 if len(fcf3) == 3 and all(num(x) for x in fcf3) else [], debt, cash,
                        [x for x in c["s_adj"]], marks)
    return P


def _rank_record(I, c, panel, marks=None):
    k1 = at(panel["K1"]["rows"], 0)
    p, s0 = val(I.get("price")), at(c["s_adj"], 0)
    return {"ticker": I["ticker"], "calc_date": I["as_of"], "fy_end": at(I.get("ends"), 0), "op_income": at(c["operating_income"], 0),
            "market_cap": (p * s0 if num(p) and num(s0) else None), "debt": val(I.get("debt")), "cash": val(I.get("cash")),
            "k1": (k1 or {}).get("value"), "debt_basis": (I.get("debt") or {}).get("basis") if not is_ref(I.get("debt")) else None,
            "debt_basis_note": (I.get("debt") or {}).get("basis_note") if not is_ref(I.get("debt")) else None,
            "marks": list(marks or [])}


def _blank(I):
    return {"edition": EDITION, "law": I.get("law"), "table": I.get("table"), "ticker": I["ticker"], "as_of": I["as_of"], "engine": None,
            "status": "NOT_COMPUTED", "answer": "NOT_COMPUTED", "answer_text": None, "refusal": None, "lines": [], "steps": {}, "reference": {},
            "rank_record": None, "reading": None, "shares_check": None, "portfolio": None, "recalc": None, "daily_check_thresholds": V.daily_check_thresholds(), "inputs": I}


def _refuse(R, ref):
    R.update(status="NOT_COMPUTED", answer="NOT_COMPUTED", refusal=ref, answer_text=ref["reason"])
    return R


def compute(I):
    """Входы I -> машинный выход R (чистая функция; JSON-вид). Порядок проверок: п. 1.5, п. 0.6, п. 0.9, п. 1.2, затем движок."""
    R = _blank(I)
    c = _context(I)
    T = at(I.get("ends"), 0)
    R["fy_end"] = T
    R["reading"] = _reading(I)
    marks = R["reading"]["marks"]
    R["shares_check"] = _shares_base(I)
    if V.addendum3_on(I.get("addendum3")):
        R["eps_input"] = _eps_input(I, c, 3)
    panel = _panel(I, c, marks) if I.get("has_data") else None
    R["reference"] = {"age": _fy_age(I), "pe_history": _pe_history(I, c) if I.get("has_data") else None, "panel": panel,
                      "computed_on": I.get("recalc_from") or I["as_of"], "debt": I.get("debt"), "cash": I.get("cash"),
                      "debt_minus_cash": (val(I.get("debt")) - val(I.get("cash"))) if num(val(I.get("debt"))) and num(val(I.get("cash"))) else None}
    R["rank_record"] = _rank_record(I, c, panel, marks) if panel else None
    _decide(R, I, c, panel)
    if R.get("eps_input"):
        _eps_set_window(R, I, c)                      # п. 1.6: предупреждение -- по годам, которые движок на самом деле прочитал
    sc = R["shares_check"]
    if sc.get("stop") and R.get("rank_record"):
        R["rank_record"]["shares_check_stop"] = sc["stop"]["reason"]      # п. 1.5: места в списке нет, причина печатается (valuation_rank, V.rank_list)
    _mask_unconfirmed_reference(R)
    return _canon(R)


NOT_PRINTED_SHARES = "не печатается: число акций расчёта не подтверждено проверкой"
NOT_PRINTED_EPS = "не печатается: прибыль на акцию по расчёту не совпадает с напечатанной в отчёте"
NOT_PRINTED_EPS_NOT_RUN = "не печатается: прибыль на акцию нечем проверить"


def _shares_gate(R):
    """Что справочные строки «на акцию» вправе печатать (задача #824). -> {"shares": причина | None, "eps": причина | None}.
    shares: проверка «обложка» не пройдена или не выполнена (в том числе расчёт остановлен до неё) либо отказ п. 1.1 -- строки с делением на число акций
    расчёта или умножением на него числа не печатают. eps: проверка «напечатанная прибыль на акцию» не пройдена или не выполнена («не выполнена» не равно «пройдена», оба движка) -- числа не печатают
    строки на расчётной прибыли на акцию (история «цена / прибыль», «сейчас»); К6 и строки только на числе акций печатаются как есть. Дополнение 2 не принято (замок по файлу) -- проверок нет, строки прежние: ничего не отгораживается."""
    sc = R.get("shares_check") or {}
    if not sc.get("accepted"):
        return {"shares": None, "eps": None}
    ck, ek = sc.get("cover"), sc.get("printed_eps")
    if not sc.get("applies") or sc.get("unread") or not isinstance(ck, dict) or ck.get("state") != V.PASSED:
        return {"shares": NOT_PRINTED_SHARES, "eps": None}
    st = ek.get("state") if isinstance(ek, dict) else None
    return {"shares": None, "eps": NOT_PRINTED_EPS if st == V.FAILED else NOT_PRINTED_EPS_NOT_RUN if st == V.NOT_RUN else None}


def _mask_unconfirmed_reference(R):
    """Справочные величины, построенные на числе акций расчёта, не прошедшем проверку, -- без числа и с названной причиной (не ноль, не пустая строка).
    Строки без деления на число акций (К1–К5, долг, деньги, возраст данных) не трогаются."""
    g = _shares_gate(R)
    ref = R.get("reference") or {}
    ref["shares_gate"] = g
    pe = ref.get("pe_history")
    why = g["shares"] or g["eps"]
    if pe and why:
        for pt in pe["points"]:
            pt.update(eps=None, pe=None, why=why)
        pe.update(current=None, current_why=why)
    if g["shares"]:
        P = ref.get("panel")
        if P:
            P["K6"] = {"last_year": None, "g5": None, "warn": False, "why": g["shares"]}
            P["warnings"] = [w for w in P["warnings"] if w != V.K6_WARNING]
        if R.get("rank_record"):
            R["rank_record"].update(market_cap=None, market_cap_why=g["shares"])


def _decide(R, I, c, panel):
    sic = val(I.get("sic"))
    filings = I.get("filings")
    has_10k = (filings.get("has_10k") if isinstance(filings, dict) else None)
    if has_10k is None:
        has_10k = bool(I.get("has_data"))
    eps3 = [V.ABSENT if c["absent"][i] else c["eps"][i] for i in range(3)] if I.get("has_data") else []
    eng = V.select_engine(sic, has_10k, eps3)
    sc = R["shares_check"]
    if sc["accepted"] and I.get("has_data") and not (is_ref(eng) and eng["refused"] in ("SIC_UNKNOWN", "NO_10K", "FINANCIAL")):
        sc["early_unread"] = [{k: v for k, v in x.items() if k != "index"} for x in c["early_unread"]]
        unread = V.shares_unread((I.get("series") or {}).get("shares_diluted"), I.get("ends"))       # п. 1.1: до любых делений и до выбора ответа
        if unread:
            sc.update(applies=True, stop=unread, unread=True)
            return _refuse(R, unread)
    if is_ref(eng):
        if eng["refused"] == "EARNINGS_UNREAD" and not I.get("has_data"):
            if is_ref(I.get("report_currency")):
                return _refuse(R, I["report_currency"])
            return _refuse(R, refusal("NO_FACTS", "не рассчитано: отчётность SEC не получена"))
        return _refuse(R, eng)
    if is_ref(I.get("report_currency")):
        return _refuse(R, I["report_currency"])
    if not I.get("has_data"):
        return _refuse(R, refusal("NO_FACTS", "не рассчитано: отчётность SEC не получена"))
    if is_ref(I.get("price")):
        return _refuse(R, I["price"])
    if is_ref(I.get("price_currency")):
        return _refuse(R, I["price_currency"])
    if isinstance(filings, dict) and filings.get("newer_annual"):
        n = filings["newer_annual"]
        return _refuse(R, refusal("NEWER_ANNUAL", "не рассчитано: вышел более новый годовой отчёт (%s, подан %s), в данных его нет" % (n["accn"], n["filed"])))
    R["engine"] = eng
    if sc["accepted"]:
        stop = _shares_checks(sc, I, c, eng)
        if stop:
            return _refuse(R, stop)
    (_engine_a if eng == "A" else _engine_b)(R, I, c, panel)
    return R


def _engine_a(R, I, c, panel):
    price = val(I["price"])
    eps, T = c["eps"], R["fy_end"]
    e1, e3 = eps[0], sum(eps[:3]) / 3
    ni_t, opi_t = c["net_income"][0], c["operating_income"][0]
    one = V.one_off_check(ni_t, opi_t)
    steps = {"E": eps[:3], "E1": e1, "E3": e3, "one_off": one, "fcf": c["fcf"][:3]}
    R["steps"] = steps
    e0, why = V.base_e0(e1, e3, c["fcf"][0], ni_t, one)
    if is_ref(e0):
        return _refuse(R, e0)
    steps.update(E0=e0, base_why=why)
    ref, rows = V.cash_check(c["net_income"][:3], c["ocf"][:3], c["capex"][:3])
    steps["cash_check"] = rows
    if ref:
        return _refuse(R, ref)
    g = V.growth_g(V.growth_k(eps[0], at(eps, 5), 5), V.growth_k(eps[0], at(eps, 3), 3),
                   V.growth_k(c["rev_ps"][0], at(c["rev_ps"], 5), 5), V.growth_k(c["rev_ps"][0], at(c["rev_ps"], 3), 3))
    steps["growth"] = {"eps_g5": V.growth_k(eps[0], at(eps, 5), 5), "eps_g3": V.growth_k(eps[0], at(eps, 3), 3),
                       "rev_g5": V.growth_k(c["rev_ps"][0], at(c["rev_ps"], 5), 5), "rev_g3": V.growth_k(c["rev_ps"][0], at(c["rev_ps"], 3), 3)}
    if is_ref(g):
        return _refuse(R, g)
    steps["g"] = g
    paid_ps = V.per_share(c["dividends_paid"][0], c["shares_diluted"][0], c["factors"][0]) if num(c["dividends_paid"][0]) else None
    decl = c["dividend_declared_ps"][0]
    decl_f = _splits_after(I, (at(I["series"]["dividend_declared_ps"], 0) or {}).get("filed"))
    decl_adj = decl / _prod(decl_f) if num(decl) and decl_f is not None else None
    d, dnote = V.dividend_d(paid_ps, decl_adj, c["fcf_ps"][0])
    if is_ref(d):
        return _refuse(R, d)
    steps["D"] = {"value": d, "note": dnote, "paid_ps": paid_ps, "declared_ps_adj": decl_adj, "fcf_ps": c["fcf_ps"][0]}
    v1_, v2_ = V.v1(e0), V.v2(e0, g["g"], d)
    v, buy = V.valuation(v1_, v2_)
    steps.update(V1=v1_, V2=v2_, V=v, buy_price=buy, price=price, V2_parts={"e10": e0 * (1 + g["g"]) ** V.YEARS, "exit": e0 * (1 + g["g"]) ** V.YEARS * V.EXIT_MULT / V.T_A, "dividends": d * V.A_A})
    ig, igline = V.implied_growth(price, d, e0)
    steps["implied_growth"] = {"value": ig, "line": igline, "all_rates": g["all"]}
    sr, srline = V.strict_ruler(eps[:5], c["fcf_ps"][:5])
    steps["strict"] = {"value": sr, "line": srline}
    k5 = panel["K5"]
    ans = V.answer_a(price, v, buy, v1_, g["negative"], k5.get("warn", False), k5.get("undefined", False), one.get("line"), R["reading"]["marks"])
    lines = ans["lines"]
    if g["negative"] and g.get("line"):
        lines.insert(1 if one.get("line") else 0, g["line"])
    R.update(status="OK", answer=ans["answer"], answer_text=ANSWER_RU[ans["answer"]], lines=lines, refusal=None)
    R["portfolio"] = V.portfolio_line_a(price, v)


def _engine_b(R, I, c, panel):
    price, s0 = val(I["price"]), at(c["s_adj"], 0)
    rev4 = [at(c["revenue"], i) for i in range(4)]
    cogs_t = c["cost_of_revenue"][0] if c["cost_of_revenue"] else None
    out = V.engine_b(price, s0, rev4, cogs_t, c["ocf"][:3], c["capex"][:3], val(I["cash"]), val(I["debt"]), c["s_adj"], R["reading"]["marks"])
    out["rev"], out["s0"] = rev4, s0
    if out["status"] != "OK":
        R["steps"] = {k: v for k, v in out.items() if k != "refusal"}
        return _refuse(R, out["refusal"])
    R["steps"] = out
    R.update(status="OK", answer=out["answer"]["answer"], answer_text=out["answer"]["text"], refusal=None)
    R["lines"] = list(out["permanent_lines"])


# ----------------------------------------------------------------------------- дополнение 3 (проект): источник прибыли на акцию (П-1…П-4)

EPS_YEARS_SELECT, EPS_YEARS_ENGINE_A = 3, 6


def _eps_window(R):
    """Сколько последних лет ряда прибыли на акцию расчёт на самом деле читает. Выбор движка -- E(T), E(T−1), E(T−2) (3 года); движок А дальше читает
    E(T−3) и E(T−5) (темпы роста) и E(T…T−4) (строгая линейка): годы T…T−5 (6 лет). Движок Б и отказ до темпов роста -- 3 года."""
    return EPS_YEARS_ENGINE_A if R.get("engine") == "A" and "growth" in (R.get("steps") or {}) else EPS_YEARS_SELECT


def _eps_set_window(R, I, c):
    ei = R["eps_input"]
    w = _eps_window(R)
    for i, y in enumerate(ei["years"]):
        y["used"] = i < w and bool(num(at(c["eps"], i)))
    ei["window_years"] = w
    ei["mixed_warning"] = V.eps_sources_mixed([(y["end"], y["source"] if y["used"] else None) for y in ei["years"]])


def _eps_input(I, c, window):
    """Блок «источник прибыли на акцию» в машинном выходе (только при включённом дополнении 3): по каждому году ряда -- источник, значение, тег, документ,
    причина; рядом чистая прибыль и значения строки «для обыкновенных акций»; предупреждение П-4, если у лет, участвующих в расчёте, источники разные."""
    en = I.get("eps_numerator") or []
    years = []
    for i, e in enumerate(I.get("ends") or []):
        r = at(en, i)
        used = i < window and bool(num(at(c["eps"], i)))
        if not isinstance(r, dict):
            years.append({"end": e, "source": None, "used": used, "why": "входы дополнения 3 за этот год не переданы: числитель не прочитан"})
            continue
        years.append({"end": e, "accn": r.get("accn"), "source": r.get("source"), "source_ru": V.EPS_SRC_RU.get(r.get("source")), "value": r.get("value"),
                      "tag": r.get("tag"), "why": r.get("why"), "net_income": r.get("net_income"), "net_income_accn": r.get("net_income_accn"),
                      "common_values": r.get("common_values"), "common_basic_values": r.get("common_basic_values"), "unread": bool(r.get("unread")), "used": used})
    info = I.get("addendum3")
    return {"addendum3": info, "accepted": True, "line": V.ADDENDUM3_ON_LINE, "years": years,
            "mixed_warning": V.eps_sources_mixed([(y["end"], y["source"] if y["used"] else None) for y in years])}


def _eps_input_lines(R):
    """Строка текста: источник прибыли каждого года простыми словами с номером документа (П-3); предупреждение П-4 печатается отдельно, рядом с ответом (_eps_warning)."""
    ei = R.get("eps_input")
    if not ei:
        return []
    parts = []
    for y in ei["years"]:
        yr = (y["end"] or "?")[:4]
        tail = "" if y.get("used") else " [не участвует в расчёте]"
        if y.get("source") is None:
            parts.append("%s — не прочитано (%s)%s" % (yr, y.get("why") or "причина не записана", tail))
            continue
        if not num(y.get("value")):                     # источник назван, числа нет: печатается «не прочитано» и какая величина не прочитана (п. 1.5)
            what = "чистая прибыль" if y["source"] == "net_income" else y["source_ru"]
            parts.append("%s — не прочитано (не прочитана величина «%s»%s)%s" % (yr, what, ("; " + y["why"]) if y.get("why") else "", tail))
            continue
        s = "%s — %s (документ %s)" % (yr, y["source_ru"], y.get("accn") or "не определён")
        if y.get("why"):
            s += ", причина: %s" % y["why"]
        parts.append(s + tail)
    return ["Источник прибыли на акцию по годам: %s" % "; ".join(parts)]


# ----------------------------------------------------------------------------- дополнение 2: проверки числа акций (пп. 1.1–1.6)

def _shares_base(I):
    """Блок «Проверка числа акций» в машинном выходе: замок по файлу дополнения 2 (как у дополнения 1) и, если принято, результаты проверок."""
    info = I.get("addendum2")
    on = V.addendum2_on(info)
    return {"addendum2": info if isinstance(info, dict) else None, "accepted": on, "line": V.ADDENDUM2_ON_LINE if on else V.ADDENDUM2_OFF_LINE,
            "applies": False, "unread": False, "early_unread": [], "cover": None, "printed_eps": None, "proportion": None, "stop": None}


COVER_FALLBACK_NOTE = "экземпляр отчёта не прочитан, число акций на обложке взято из сводных данных SEC без разреза по классам"


def _shares_checks(sc, I, c, eng):
    """Проверки 1.2, 1.3, 1.4 по входам I["shares_check"]; заполняет блок sc; -> отказ (п. 1.5) или None. Нет входа -- «не выполнена», не «пройдена»."""
    SC = I.get("shares_check") or {}
    s0 = at(c["s_adj"], 0)
    cover, cover_adj, classes, kc, unbased = SC.get("cover"), None, [], None, None
    if isinstance(cover, list) and cover:
        fl = _splits_after(I, SC.get("cover_filed"))
        kc = _prod(fl) if fl is not None else None
        dates = {x.get("end") for x in cover}
        if kc is None:
            unbased = "неизвестны сплиты после даты обложки (дата подачи документа обложки не прочитана)"
        elif len(cover) > 1 and (len(dates) > 1 or None in dates):
            unbased = "числа классов на обложке даны на разные даты (%s): складываются только числа на одну дату" % ", ".join(sorted(str(d) for d in dates))
        else:
            cover_adj = [x["val"] * kc for x in cover]
            classes = [{"class": x.get("class"), "end": x.get("end"), "raw": x["val"], "adjusted": x["val"] * kc} for x in cover]
    ck = V.cover_check(s0, cover_adj, unbased)
    ck["classes_named"] = any(x.get("class") for x in cover) if isinstance(cover, list) else None
    ck["source_kind"] = SC.get("cover_source_kind")
    # что печатается рядом с результатом (п. 1.6): экземпляр не прочитан -- отдельный случай; экземпляр прочитан -- про классы только если значений несколько и не у всех назван класс
    if ck["source_kind"] == "companyfacts_fallback":
        ck["source_note"] = COVER_FALLBACK_NOTE
    elif isinstance(cover, list) and len(cover) > 1 and not all(x.get("class") for x in cover):
        ck["source_note"] = "источник не называет классы акций"
    else:
        ck["source_note"] = None
    ck.update(s0=s0, doc_accn=SC.get("cover_accn"), doc_filed=SC.get("cover_filed"), source=SC.get("cover_source"), split_factor=kc, classes=classes,
              limits=[float(V.COVER_LO), float(V.COVER_HI)],
              refusal=cover if is_ref(cover) else (None if cover_adj else refusal("NOT_BASED" if unbased else "NOT_READ", unbased or ck.get("why_text") or "обложка не прочитана")))
    yrs = []
    S_ser = I.get("series") or {}
    printed_all_years = SC.get("printed_eps")
    for i in range(3):
        if isinstance(printed_all_years, list) and i < len(printed_all_years) and isinstance(printed_all_years[i], dict):
            py = printed_all_years[i]
        else:     # входа за год нет: год не проверен, причина названа (не пустой словарь вместо входа)
            py = {"end": at(I.get("ends"), i), "accn": None,
                  "values": refusal("NOT_READ", "входы проверки за этот год не переданы (напечатанная прибыль на акцию не прочитана)")}
        pv = py.get("values")
        ni, sd = c["eps_num"][i], c["shares_diluted"][i]
        ni_acc, sd_acc = (at(S_ser.get("net_income"), i) or {}).get("accn"), (at(S_ser.get("shares_diluted"), i) or {}).get("accn")
        if V.addendum3_on(I.get("addendum3")):      # П-2: проверка 1.3 берёт тот же числитель и документ, что расчёт
            ni_acc = (at(I.get("eps_numerator") or [], i) or {}).get("accn")
        not_cmp = None
        en_i = at(I.get("eps_numerator") or [], i) if V.addendum3_on(I.get("addendum3")) else None
        if isinstance(en_i, dict) and en_i.get("unread"):      # П-1: числитель года не прочитан (неоднозначная строка) -- год не сверяется, причина названа
            not_cmp = "прибыль на акцию года не прочитана: %s: год не проверяется" % en_i.get("why")
        elif not (ni_acc and sd_acc and py.get("accn")):
            not_cmp = "документ чистой прибыли, числа акций или напечатанной величины года не определён: год не проверяется"
        elif not (ni_acc == sd_acc == py["accn"]):
            not_cmp = ("чистая прибыль (документ %s), число акций (документ %s) и напечатанная величина (документ %s) взяты из разных документов, "
                       "на одну базу по сплитам не приведены: год не проверяется" % (ni_acc, sd_acc, py["accn"]))
        units = sorted({x.get("unit") for x in pv if x.get("unit")}) if isinstance(pv, list) else []
        yrs.append({"end": py.get("end"), "accn": py.get("accn"), "net_income": ni, "diluted_shares_raw": sd,
                    "computed": (ni / sd) if num(ni) and num(sd) and sd > 0 else None,
                    "printed": pv[0]["val"] if isinstance(pv, list) and len(pv) == 1 else None,
                    "printed_unit": pv[0].get("unit") if isinstance(pv, list) and len(pv) == 1 else None,
                    "printed_units": units,
                    "printed_all": [x["val"] for x in pv] if isinstance(pv, list) else None,
                    "printed_refusal": pv if is_ref(pv) else None, "ambiguous": isinstance(pv, list) and len(pv) > 1,
                    "ni_accn": ni_acc, "shares_accn": sd_acc, "not_comparable": not_cmp})
    ek = V.printed_eps_check(yrs)
    for y, r in zip(yrs, ek["years"]):
        y.update(r)
    ek.update(years=yrs, limits=[float(V.EPS_LO), float(V.EPS_HI)], min_printed=float(V.EPS_MIN_PRINTED))
    price, rev0 = val(I.get("price")), at(c["revenue"], 0)
    mcap = price * s0 if num(price) and num(s0) and price > 0 and s0 > 0 else None        # п. 1.4: капитализация определена только при положительных цене и S0
    pf = V.proportion_flag(at(c["net_income"], 0), at(c["fcf"], 0), rev0, mcap)
    pf.update(market_cap=mcap, net_income=at(c["net_income"], 0), fcf=at(c["fcf"], 0), revenue=rev0, line=V.SH_PROPORTION_WARNING if pf["fired"] is True and ck["state"] == V.PASSED and ek["state"] == V.PASSED else None)
    sc.update(applies=True, engine=eng, cover=ck, printed_eps=ek, proportion=pf)
    stop = V.shares_verdict(eng, ck, ek, pf)
    sc["stop"] = stop
    return stop


def _shares_line(R):
    """Строка «Проверка числа акций» (п. 1.6): результат каждой проверки с отношением, номер документа обложки, числа акций по классам."""
    sc = R.get("shares_check") or {}
    if not sc.get("accepted"):
        return None          # без файла дополнения текст блока прежний (строка «дополнение 2: не принято» -- в машинном выходе, shares_check.line)
    if not sc.get("applies"):
        why = (R.get("refusal") or {}).get("reason")      # чем остановлен расчёт: тот же отказ, что в ответе (до проверок числа акций)
        return "%s: не выполнялась (расчёт остановлен раньше: %s)" % (V.SH_LINE_TITLE, _human_reason(why, "не рассчитано: ") if why else "причина остановки в выходе не записана")
    if sc.get("unread"):
        return "%s: не выполнена, число акций не прочитано (%s)" % (V.SH_LINE_TITLE, _human_reason(sc["stop"]["reason"], "не рассчитано: "))
    ck, ek, pf = sc["cover"], sc["printed_eps"], sc["proportion"]
    st = V.STATE_RU
    cls = "; ".join("%s %s" % ((x["class"] or "класс не назван").split(":")[-1].replace("Member", ""), fm(x["adjusted"], "%.0f")) for x in ck["classes"])
    a = "обложка — %s" % st[ck["state"]]
    src = "источник: %s; документ %s, подан %s" % (ck.get("source") or "не назван", ck.get("doc_accn") or "не назван", ck.get("doc_filed") or "дата не прочитана")
    if ck["ratio"] is not None:
        a += " (отношение %s; число акций в расчёте %s; на обложке документа %s: %s, сумма %s; %s%s)" % (
            fm(ck["ratio"], "%.4f"), fm(ck["s0"], "%.0f"), ck["doc_accn"], cls, fm(ck["sum"], "%.0f"), src,
            "; " + ck["source_note"] if ck.get("source_note") else "")
    else:
        a += " (%s; %s)" % ((ck.get("refusal") or {}).get("reason") or "обложка не прочитана", src)
    def _yr(y):
        e = (y["end"] or "?")[:4]
        if y["checked"]:
            return "%s — %s: по расчёту %s, напечатано %s, отношение %s" % (e, "пройден" if y["ok"] else "не пройден", fm(y["computed"], "%.4f"),
                                                                       fm(y["printed"], "%.4f"), fm(y["ratio"], "%.4f"))
        return "%s — не проверен: %s" % (e, y.get("why") or "причина не записана")
    yrs = "; ".join(_yr(y) for y in ek["years"])
    b = "напечатанная прибыль на акцию — %s (%s)" % (st[ek["state"]], yrs)
    pr = "признак несоразмерности: " + ("есть" if pf["fired"] else "нет" if pf["fired"] is not None else "не определён")
    if pf.get("undefined") and not pf["fired"]:
        pr += " (не определено по: %s)" % ", ".join(pf["undefined"])
    return "%s: %s; %s; %s" % (V.SH_LINE_TITLE, a, b, pr)


def _eps_warning(R):
    w = (R.get("eps_input") or {}).get("mixed_warning")
    return [w] if w else []


def _shares_after_answer(R):
    """Строки рядом с ответом: п. 1.1 -- история числа акций укорочена; п. 1.4 -- предупреждение (признак сработал и обе проверки пройдены);
    п. 1.3 для движка Б -- «не выполнена, расчёт продолжается»."""
    sc = R.get("shares_check") or {}
    out = []
    if sc.get("accepted") and sc.get("applies") and not sc.get("stop"):
        ew = V.shares_early_warning(sc.get("early_unread"))
        if ew:
            out.append(ew)
        pf = sc.get("proportion")
        if pf and pf.get("fired") is True and sc["cover"]["state"] == V.PASSED and sc["printed_eps"]["state"] == V.PASSED:
            out.append(V.SH_PROPORTION_WARNING)
        if pf and R.get("engine") == "B" and sc["printed_eps"]["state"] == V.NOT_RUN:
            out.append(V.SH_EPS_NOT_RUN_B_NOTE)
    return out


# ----------------------------------------------------------------------------- пересчёт на новую цену (п. 2.13)

def recalc_on_price(R, new_price, new_as_of, submissions, splits_new=None):
    """Пересчёт готовой оценки на новую цену. -> (R2 | None, отказ | None). Движок Б -- всегда отказ; список документов не получен -- отказ.
    submissions -- ответ SEC о компании (dict) или None; splits_new -- сплиты после дня расчёта [{date, factor}]."""
    old = R["as_of"]
    age = (G._d(new_as_of) - G._d(old)).days
    reps = G.reporting_since(submissions, old, new_as_of)
    ref = V.recalc_allowed(R.get("engine"), age, (reps or 0) > 0 if reps is not None else None, bool(splits_new), reps is not None)
    if ref:
        return None, ref
    I2 = copy.deepcopy(R["inputs"])
    I2["price"], I2["as_of"], I2["recalc_from"] = new_price, new_as_of, old
    I2["splits"] = list(I2.get("splits") or [])
    return compute(I2), None


# ----------------------------------------------------------------------------- защита публикации

def law_accepted(law):
    return V.law_accepted(law, ROOT)


def _provenance_problems(I):
    """п. 0.3: у каждой входной величины -- источник, период, название показателя (для SEC -- номер документа)."""
    bad = []

    def chk(name, x):
        if x is None or is_ref(x):
            return
        if not isinstance(x, dict) or "value" not in x:
            return
        if not x.get("source") or not x.get("period"):
            bad.append("%s: нет источника или периода" % name)
        elif str(x.get("source", "")).startswith("SEC") and x.get("input") not in ("sic",) and (not x.get("accn") or not x.get("tag")):
            bad.append("%s: нет номера документа SEC или названия показателя" % name)
    for k in ("price", "sic", "cash", "debt"):
        chk(k, I.get(k))
    for k, lst in (I.get("series") or {}).items():
        for i, x in enumerate(lst):
            chk("%s[%d]" % (k, i), x)
    return bad


def can_publish(R, text=None, root=None):
    """-> (ok, [причины]). Сверяет напечатанное с ПЕРЕСЧЁТОМ по тем же входам (для обоих движков): R обязан совпасть с compute(R["inputs"]),
    а text -- с render_text пересчёта. Файл закона редакции 4 должен лежать в репозитории (п. 0.7); пороги цены -- пустые с причиной (п. 7.1)."""
    why = []
    if not law_accepted(R.get("law")):
        why.append(LAW_NOT_ACCEPTED)
    I = R.get("inputs")
    if not isinstance(I, dict):
        return False, why + ["в выходе нет входов расчёта: сверить нечем"]
    if R.get("edition") != EDITION:
        why.append("выход не по редакции 4")
    if V.addendum_on(I.get("addendum1")) and not V.addendum_accepted(I.get("addendum1"), root or ROOT):
        why.append(ADDENDUM_NOT_ACCEPTED)
    if not V.addendum_on(I.get("addendum1")) and os.path.isfile(os.path.join(root or ROOT, V.ADDENDUM1_FILE)):
        why.append(ADDENDUM_FILE_IGNORED)       # замок и файл разошлись в обратную сторону: файл есть, а выход читал по-старому
    if V.addendum2_on(I.get("addendum2")) and not V.addendum2_accepted(I.get("addendum2"), root or ROOT):
        why.append(ADDENDUM2_NOT_ACCEPTED)
    if not V.addendum2_on(I.get("addendum2")) and os.path.isfile(os.path.join(root or ROOT, V.ADDENDUM2_FILE)):
        why.append(ADDENDUM2_FILE_IGNORED)
    if V.addendum3_on(I.get("addendum3")) and not V.addendum3_accepted(I.get("addendum3"), root or ROOT):
        why.append(ADDENDUM3_NOT_ACCEPTED)
    if not V.addendum3_on(I.get("addendum3")) and os.path.isfile(os.path.join(root or ROOT, V.ADDENDUM3_FILE)):
        why.append(ADDENDUM3_FILE_IGNORED)
    try:
        R2 = compute(I)
    except Exception as e:      # входы испорчены -- публикации нет
        return False, why + ["пересчёт по входам не выполнился: %s" % type(e).__name__]
    for k in sorted(set(R2) | set(R)):
        if k != "inputs" and _canon(R.get(k)) != R2.get(k):
            why.append("напечатанное не совпадает с пересчётом: поле «%s»" % k)
    if R.get("daily_check_thresholds") != {"value": None, "reason": V.THRESHOLDS_REASON}:
        why.append("пороги цены для ежедневной проверки не пусты (п. 7.1)")
    why += _provenance_problems(I)
    if text is not None and text != render_text(R2):
        why.append("текст блока не совпадает с пересчётом")
    return (not why), why


def guarded(R, text=None, root=None):
    """Если публиковать нельзя -- R заменяется отказом PUBLISH_GUARD (ни ответа, ни цен)."""
    ok, why = can_publish(R, text, root)
    if ok:
        return R
    G2 = dict(R)
    G2.update(status="NOT_COMPUTED", answer="NOT_COMPUTED", answer_text="; ".join(why), lines=[], steps={}, portfolio=None,
              refusal=refusal("PUBLISH_GUARD", "не рассчитано: защита публикации: " + "; ".join(why)))
    return G2


# ----------------------------------------------------------------------------- вывод: блок для человека

def _ru(s):
    """Десятичная запятая вместо точки."""
    return s.replace(".", ",")


def fm(x, f="%.2f", none="не определено"):
    """Число с десятичной запятой и пробелом в тысячах."""
    if not num(x):
        return none
    m = re.match(r"%\.(\d)f$", f)
    nd = int(m.group(1)) if m else 2
    return format(x, ",.%df" % nd).replace(",", " ").replace(".", ",").replace("-", "−")


def usd(x):
    return ("$" + fm(x)) if num(x) else "не определено"


def usd_big(x):
    if not num(x):
        return "не определено"
    a = abs(x)
    s = ("%s млрд $" % fm(a / 1e9) if a >= 1e9 else "%s млн $" % fm(a / 1e6, "%.1f") if a >= 1e6 else "%s $" % fm(a, "%.0f"))
    return ("−" if x < 0 else "") + s


def pct(x, nd=1):
    return (fm(x * 100, "%." + str(nd) + "f") + " %") if num(x) else "не определено"


def plural(n, forms):
    """Согласование с числительным: forms = (1 день, 2 дня, 5 дней)."""
    n = abs(int(n))
    if 11 <= n % 100 <= 14:
        return forms[2]
    return forms[0] if n % 10 == 1 else forms[1] if 2 <= n % 10 <= 4 else forms[2]


def count(n, forms):
    return "%d %s" % (n, plural(n, forms))


def frac_count(x, nd, forms):
    """Число с десятичной частью: «4,5 года», «25,1 раза»; если запятой нет (nd=0) -- обычное согласование."""
    s = fm(x, "%%.%df" % nd)
    return "%s %s" % (s, forms[1] if nd > 0 else plural(round(x), forms))


def ru_date(iso):
    if not iso:
        return "—"
    y, m, d = iso.split("-")
    return "%s.%s.%s" % (d, m, y)


def _year(I, i):
    """Подпись года по индексу ряда: год конца финансового года; если года нет в списке -- по соседним."""
    ends = I.get("ends") or []
    e = at(ends, i)
    if e:
        return e[:4]
    if ends and ends[0]:
        return str(int(ends[0][:4]) - i)
    return "год %d назад" % i


def _by_year(I, items, f, sep="; "):
    return sep.join("%s — %s" % (_year(I, i), f(x)) for i, x in enumerate(items))


def _sources(R):
    I = R["inputs"]
    T = at(I.get("ends"), 0)
    acc = sorted({a for lst in (I.get("series") or {}).values() for x in lst if isinstance(x, dict) and x.get("end") == T and x.get("accn")
                  for a in ([x["accn"]] if isinstance(x["accn"], str) else x["accn"])})
    p = I.get("price") or {}
    return "Источники: годовые отчёты SEC (форма 10-K) за финансовый год, закончившийся %s%s; цена — %s, закрытие %s" % (
        ru_date(T), (", номера документов: " + ", ".join(acc)) if acc else "", p.get("source", "не получена"), ru_date(p.get("date")))


def _age_lines(ref):
    a = ref.get("age") or {}
    out = []
    if a.get("days") is None:
        out.append("Возраст данных: " + (a.get("line") or "определить не удалось"))
    else:
        out.append("Возраст данных: финансовый год закончился %s, до дня расчёта прошло %s" % (
            ru_date(a["fy_end"]), count(a["days"], ("день", "дня", "дней"))))
        if a.get("line"):
            out.append(a["line"])
    if a.get("quarterlies_line"):
        out.append(a["quarterlies_line"])
    return out


def _undef_why(why):
    """«не определено: мало истории» -> «мало истории» (приставку «не определено» печатает сам вызывающий)."""
    w = why or "причина не названа"
    return w[len("не определено: "):] if w.startswith("не определено: ") else w


def _or_undefined(value_text, value, why):
    """Число, либо «не определено (причина)» -- без повтора слов."""
    return value_text if value is not None else "не определено (%s)" % _undef_why(why)


def _panel_lines(P, I):
    if not P:
        return ["Панель качества: не определена (входы не прочитаны)"]
    L = ["Панель качества (справка, на ответ не влияет; оценки одним словом нет):"]
    k1 = P["K1"]
    L.append("  К1 отдача на капитал по годам: %s; медиана %s" % (
        _by_year(I, k1["rows"], lambda r: pct(r.get("value")) if r.get("value") is not None else "не определено (%s)" % _undef_why(r.get("why"))),
        _or_undefined(pct(k1.get("median")), k1.get("median"), k1.get("why"))))
    k2 = P["K2"]
    L.append("  К2 валовая прибыль к активам: последний год %s; медиана %s" % (
        pct((k2.get("last") or {}).get("value")), _or_undefined(pct(k2.get("median")), k2.get("median"), k2.get("why"))))
    k3 = P["K3"]
    if k3.get("min") is not None:
        L.append("  К3 операционная маржа: наименьшая %s, наибольшая %s, лет с операционным убытком %s" % (pct(k3["min"]), pct(k3["max"]), k3["loss_years"]))
    else:
        L.append("  К3 операционная маржа: не определено (%s)" % _undef_why(k3.get("why")))
    k4 = P["K4"]
    L.append("  К4 доля прибыли, пришедшая деньгами (3 года): %s" % _or_undefined(fm(k4.get("value"), "%.2f"), k4.get("value"), k4.get("why")))
    L.append("  К5 долг: " + V.with_notes(re.sub(r"^не определено: (.*)$", r"не определено (\1)", P["K5"]["text"]), P["K5"].get("marks")))
    k6 = P["K6"]
    if k6.get("why"):
        L.append("  К6 размывание доли: " + k6["why"])
    else:
        L.append("  К6 размывание доли: за последний год %s; за 5 лет %s" % (
            pct(k6.get("last_year")), (pct(k6["g5"]) + " в год") if k6.get("g5") is not None else "не определено"))
    for w in P.get("warnings") or []:
        L.append("  Предупреждение: " + w)
    return L


def _pe_lines(pe):
    if not pe:
        return []
    pts = [p for p in pe["points"] if p.get("pe") is not None]
    hidden = next((p["why"] for p in pe["points"] if (p.get("why") or "").startswith("не печатается: ")), None)
    L = ["История «цена / прибыль» (справка): " + (", ".join("%s — %s" % (p["fy_end"][:4], fm(p["pe"], "%.1f")) for p in pts) if pts else hidden or "не определено"),
         "  сейчас: " + (fm(pe["current"], "%.1f") if pe.get("current") is not None else pe["current_why"]), "  " + pe["line"]]
    return L


def _human_reason(reason, prefix):
    return reason[len(prefix):] if reason.startswith(prefix) else reason


CASH_MISSING_RU = {"краткосрочных вложений": "в отчёте найдены денежные средства, но не найдена строка краткосрочных вложений",
                   "денежных средств": "в отчёте найдены краткосрочные вложения, но не найдена строка денежных средств"}


def _cash_why(cc):
    """Причина отказа по Деньгам словами для человека: без названий показателей (они остаются в JSON)."""
    if cc.get("refused") == "CASH_UNREAD":
        return CASH_MISSING_RU.get(cc.get("missing"), "в отчёте не найдены ни общая строка, ни строки денежных средств и краткосрочных вложений")
    return cc["reason"]


def _marks(R):
    return (R.get("reading") or {}).get("marks") or []


def _debt_cash_line(R):
    """Долг, Деньги и их разность -- одной строкой. Дополнение 1 принято: пометка Денег стоит рядом с числом Денег, пометки Долга -- рядом с
    числом Долга, а рядом с разностью -- обе (пп. 1.4, 2.3); справка о текущей части долга -- как раньше."""
    ref = R["reference"]
    marks = _marks(R)
    dd, cc = ref.get("debt") or {}, ref.get("cash") or {}
    if is_ref(dd):
        parts = ["Долг: не определён — %s" % _human_reason(dd["reason"], "долг не определён: ")]
        if dd.get("current_part_found"):
            parts.append("найденная текущая часть долга (справка): %s" % usd_big(dd["current_part_found"]["value"]))
    else:
        if marks:
            dtxt = V.with_notes(usd_big(dd.get("value")), V.mark_texts(marks, "debt"))
        else:
            dtxt = usd_big(dd.get("value")) + ((" (" + dd["note"] + ")") if dd.get("liabilities_instead") else "")
        parts = ["Долг: %s" % dtxt]
        if dd.get("current_part_found"):
            parts.append("найденная текущая часть долга (справка): %s" % usd_big(dd["current_part_found"]["value"]))
    parts.append("Деньги: %s" % (V.with_notes(usd_big(cc.get("value")), V.mark_texts(marks, "cash")) if not is_ref(cc)
                                 else "не определены — %s" % _cash_why(cc)))
    if ref.get("debt_minus_cash") is not None:
        parts.append("Долг минус Деньги: %s" % V.with_marks(usd_big(ref["debt_minus_cash"]), marks))
    return "; ".join(parts)


def _place_line(R):
    ref = R["reference"]
    rc = R["inputs"].get("recalc_from")
    stop = ((R.get("shares_check") or {}).get("stop") or {}).get("reason")
    if stop:
        return "место в списке: не посчитано (не вошла: %s)" % _human_reason(stop, "не рассчитано: ")      # п. 1.5
    t = V.mark_texts(_marks(R))
    tail = ("; при подсчёте по списку: %s: %s" % (V.RESERVE_PLACE, "; ".join(t))) if t else ""
    if rc:
        return "Панель качества и место в списке при пересчёте на новую цену не пересчитываются: они посчитаны на %s" % ru_date(ref.get("computed_on")) + tail
    return V.NO_RANK_LINE + tail


CASH_VERDICT_RU = {"CASH_NOT_CONFIRMED": "проверка не пройдена", "FCF_UNDEFINED": "проверка не определена"}
CASH_PASSED_RU = "проверка пройдена"
CASH_UNKNOWN_RU = "проверка: состояние не определено"


def cash_verdict_ru(rows):
    """Слово-вывод денежной проверки -- ТОЛЬКО из результата самой проверки п. 2.3 (V.cash_check), а не из ветки печати.
    «Пройдена» -- лишь при явном положительном результате: проверка вернула «нет отказа» И таблица полна (три года, свободный поток и
    прибыль определены). Нет результата, он неполон или состояние неизвестно -- «состояние не определено», а не «пройдена»."""
    try:
        ref, table = V.cash_check([r["net_income"] for r in rows], [r["ocf"] for r in rows], [r["capex"] for r in rows])
    except (KeyError, TypeError, IndexError):
        return CASH_UNKNOWN_RU
    if ref is None:
        complete = isinstance(table, list) and len(table) >= 3 and all(num(r.get("fcf")) and num(r.get("net_income")) for r in table)
        return CASH_PASSED_RU if complete else CASH_UNKNOWN_RU
    if not isinstance(ref, dict):
        return CASH_UNKNOWN_RU
    return CASH_VERDICT_RU.get(ref.get("refused"), CASH_UNKNOWN_RU)


def _cash_check_lines(I, rows):
    verdict = cash_verdict_ru(rows)
    L = ["  Денежная проверка по годам:"]
    for i, r in enumerate(rows):
        L.append("    %s: прибыль %s, деньги от основной деятельности %s, вложения %s, свободный поток %s" % (
            _year(I, i), usd_big(r["net_income"]), usd_big(r["ocf"]), usd_big(r["capex"]), usd_big(r["fcf"])))
    ok = all(num(r["fcf"]) and num(r["net_income"]) for r in rows) and len(rows) >= 3
    sn = sum(r["net_income"] for r in rows) if ok else None
    if ok and sn > 0:
        L.append("    за три года свободный поток составил %s от прибыли — %s" % (pct(sum(r["fcf"] for r in rows) / sn, 0), verdict))
    else:
        L.append("    за три года свободный поток к прибыли не определён — %s" % verdict)
    return L


def _text_a(R):
    s, I = R["steps"], R["inputs"]
    L = []
    price = val(I["price"])
    if R["status"] != "OK":
        return L
    L.append("ОТВЕТ: %s. Цена %s; оценка %s; цена покупки %s." % (R["answer_text"], usd(price), usd(s["V"]), usd(s["buy_price"])))
    L += _shares_after_answer(R)
    L += _eps_warning(R)
    L += R["lines"]
    L.append("")
    L.append("Расчёт по шагам (движок А, требуемая доходность 12 % в год, горизонт 10 лет):")
    L.append("  Прибыль на акцию по годам: %s" % _by_year(I, s["E"], fm))
    L.append("  Прибыль на акцию за последний год: %s; средняя за три года: %s" % (fm(s["E1"]), fm(s["E3"])))
    L.append("  База расчёта: %s%s" % (fm(s["E0"]), ("; взята меньшая из этих двух величин, потому что: " + "; ".join(s["base_why"])) if s["base_why"]
                                       else "; взята прибыль на акцию за последний год"))
    L += _cash_check_lines(I, s["cash_check"])
    gg = s["growth"]
    L.append("  Темпы роста в год: прибыль на акцию за 5 лет %s, за 3 года %s; выручка на акцию за 5 лет %s, за 3 года %s" % (
        pct(gg["eps_g5"]), pct(gg["eps_g3"]), pct(gg["rev_g5"]), pct(gg["rev_g3"])))
    g = s["g"]
    L.append("  Рост в расчёте: %s в год%s%s" % (pct(g["g"]), " (ограничение 15 %)" if g["capped"] else "", "; рост взят только по выручке" if g["revenue_only"] else ""))
    d = s["D"]
    L.append("  Дивиденд в расчёте: %s на акцию%s" % (fm(d["value"]), (" — " + d["note"]) if d["note"] else ""))
    L.append("  Стоимость без роста: %s (база расчёта ÷ 0,12)" % usd(s["V1"]))
    p2 = s["V2_parts"]
    L.append("  Стоимость с ростом: %s (прибыль десятого года %s, выход ×15 даёт %s, дивиденды за 10 лет %s)" % (
        usd(s["V2"]), fm(p2["e10"]), fm(p2["exit"]), fm(p2["dividends"])))
    L.append("  Оценка: большая из двух стоимостей — %s; цена покупки: оценка ÷ 1,3 — %s" % (usd(s["V"]), usd(s["buy_price"])))
    ig = s["implied_growth"]
    L.append("  Рост, заложенный в цене: %s" % ((pct(ig["value"]) + " в год на 10 лет") if ig["value"] is not None else ig["line"]))
    L.append("  Строгая линейка (для сравнения): %s%s" % (usd(s["strict"]["value"]) if s["strict"]["value"] is not None else "не определено",
                                                          (" — " + s["strict"]["line"]) if s["strict"]["value"] is not None else ""))
    pf = R.get("portfolio")
    if pf and R["inputs"].get("in_portfolio"):
        L.append("Бумага в портфеле: цена %s оценки на %s%s" % ("выше" if pf["diff"] >= 0 else "ниже", pct(abs(pf["diff"])), "; дорого" if pf["expensive"] else ""))
    return L


def _text_b(R):
    s, I = R["steps"], R["inputs"]
    L = []
    if R["status"] != "OK":
        return L
    L.append("ОТВЕТ: %s. Цены покупки этот движок не называет." % R["answer_text"])
    L += _shares_after_answer(R)
    L += _eps_warning(R)
    b, dl, mg = s["burn"], s["dilution"], s["margin"]
    if s["subtype"] == "WITH_REVENUE" and mg["M"] is not None:
        x = "чтобы цена давала 20 %% в год, выручка за 10 лет должна вырасти в %s (на %s в год) при марже %s" % (
            frac_count(s.get("n"), 1, ("раз", "раза", "раз")) if num(s.get("n")) else "не определено", pct(s.get("x")), pct(mg["M"], 0))
        L.append(x + ("; фактический рост за 3 года — %s в год" % pct(s.get("g3")) if s.get("g3") is not None else ""))
    elif s["subtype"] == "LOW_REVENUE":
        L.append("выручка через 10 лет должна быть не меньше %s при марже 10 %%" % usd_big(s.get("r10")))
    else:
        L.append("единая целевая маржа не определена: обратный расчёт дан в таблице по четырём маржам")
    if s.get("special"):
        L.append(V.with_marks(s["special"], _marks(R)))
    L.append("")
    L.append("Расчёт по шагам (движок Б, требуемая доходность 20 % в год, горизонт 10 лет):")
    L.append("  Подтип: %s" % ("с выручкой" if s["subtype"] == "WITH_REVENUE" else "почти без выручки или мало истории выручки"))
    L.append("  Капитализация (приближённо): %s; число акций: %s" % (usd_big(s["market_cap"]), fm(s["s0"], "%.0f")))
    mk = _marks(R)
    if s["net_cash_ps"] is None:
        L.append("  Чистая денежная позиция на акцию: не определено: долг не определён (это строка баланса, а не нижняя граница цены)")
    elif mk:        # пометки стоят вплотную к числу; пояснение -- после них, без второй скобки
        L.append("  Чистая денежная позиция на акцию: %s — это строка баланса, а не нижняя граница цены" % V.with_marks(usd(s["net_cash_ps"]), mk))
    else:
        L.append("  Чистая денежная позиция на акцию: %s (это строка баланса, а не нижняя граница цены)" % usd(s["net_cash_ps"]))
    L.append("  Расход денег по годам: %s; взят %s%s" % (_by_year(I, b["by_year"], lambda x: usd_big(x) if x is not None else "не определён"),
                                                       usd_big(b["burn"]), ("; " + b["note"]) if b["note"] else ""))
    L.append("  Срок жизни денег: %s" % V.with_marks(b["life_line"] if b["life_line"] else frac_count(b["life_years"], 1, ("год", "года", "лет")), mk))
    L.append("  Свободный денежный поток по годам: " + _by_year(I, b["fcf_by_year"], lambda x: usd_big(x) if x is not None else "не определён"))
    L.append("  Размывание: от роста числа акций %s%s; от расхода денег %s; взято %s в год. %s" % (
        pct(dl["a"]), (" (" + dl["note"] + ")") if dl["note"] else "", pct(dl["b"]), pct(dl["d"]), dl["line"]))
    L.append("  Валовая маржа за последний год (%s): %s; целевая маржа: %s" % (_year(I, 0), pct(s["gross_margin"]),
                                                                          pct(mg["M"], 0) if mg["M"] is not None else "не выбрана (%s)" % mg["why"]))
    if mg["M"] is not None:
        L.append("  Требуемая выручка через 10 лет: %s" % usd_big(s["r10"]))
    if s["risk"]:
        L.append("  Признаки высокого риска: " + "; ".join(s["risk"]))
    L.append("  Таблица обратного расчёта (требуемая выручка через 10 лет при марже):")
    for r in s["table"]:
        L.append("    маржа %s: %s%s" % (pct(r["M"], 0), usd_big(r["R10"]), (", в %s больше сегодняшней, %s в год" % (
            frac_count(r["N"], 1, ("раз", "раза", "раз")), pct(r["X"]))) if "N" in r else ""))
    if num(s["market_cap"]) and num((s.get("rev") or [None])[0]) and s["rev"][0] > 0:
        L.append("  Капитализация к выручке: %s" % fm(s["market_cap"] / s["rev"][0], "%.1f"))
    return L


def bridge_lines(I):
    """Видимость шва показателей (решение #709): по одной строке на вход, где год взят из показателя с другим названием."""
    L = []
    for name, ru in G.BRIDGE_INPUTS.items():
        yrs, common = [], []
        for i, x in enumerate((I.get("series") or {}).get(name) or []):
            if isinstance(x, dict) and x.get("bridge"):
                yrs.append(_year(I, i))
                common = x["bridge"]["common_years"]
        if yrs:
            L.append("%s за %s %s взята из показателя с другим названием; в общих годах (%s) значения совпадают" % (
                ru[0].upper() + ru[1:], ", ".join(yrs), "год" if len(yrs) == 1 else "годы", ", ".join(common)))
    return L


def render_text(R):
    I = R["inputs"]
    ref = R["reference"]
    eng = {"A": "А (компания с устойчивой прибылью)", "B": "Б (компания без устойчивой прибыли)"}.get(R.get("engine"), "не выбран")
    L = ["ОЦЕНКА %s — расчёт на %s. Правила: редакция 4 (опытная); ответ — результат расчёта при записанных допущениях, решение о покупке — за вами" % (
        R["ticker"], ru_date(R["as_of"])), "Движок: %s" % eng]
    if R["status"] != "OK":
        L.append("ОТВЕТ: Не рассчитано. Причина: %s" % _human_reason((R["refusal"] or {}).get("reason", "не названа"), "не рассчитано: "))
        L += _not_computed_values(R)
        L += _eps_warning(R)      # п. 1.6: источники по годам известны и при отказе -- предупреждение печатается и тогда
    else:
        L += _text_a(R) if R["engine"] == "A" else _text_b(R)
    if _shares_line(R):
        L.append(_shares_line(R))
    L += _eps_input_lines(R)
    eu = V.shares_early_line(((R.get("shares_check") or {}).get("early_unread") or []) if (R.get("shares_check") or {}).get("accepted") else [])
    if eu:
        L.append(eu)
    L += bridge_lines(I)
    L.append("")
    L.append(_debt_cash_line(R))
    if not _marks(R) and not is_ref(ref.get("debt") or {}) and (ref.get("debt") or {}).get("basis_note"):
        L.append(ref["debt"]["basis_note"][0].upper() + ref["debt"]["basis_note"][1:])
    L += _age_lines(ref)
    L += _panel_lines(ref.get("panel"), I)
    L += _pe_lines(ref.get("pe_history"))
    L.append(_place_line(R))
    if R["inputs"].get("recalc_from"):
        L.append("Пересчёт на новую цену: оценка посчитана на %s, цена — на %s" % (ru_date(R["inputs"]["recalc_from"]), ru_date(R["as_of"])))
    L.append(_sources(R))
    L.append("")
    if R.get("engine") == "B" and R["status"] == "OK":
        L += list(V.LINE_B_PERMANENT)
    else:
        L += [V.LINE_P39, V.LINE_P39B]
    return "\n".join(L) + "\n"


def _not_computed_values(R):
    """п. 2.9: при «не рассчитано» -- величины, из-за которых расчёт остановлен."""
    s, I = R.get("steps") or {}, R["inputs"]
    L = []
    if s.get("E"):
        L.append("Прибыль на акцию по годам: " + _by_year(I, s["E"], fm))
    if s.get("cash_check"):
        L += _cash_check_lines(I, s["cash_check"])
    if s.get("growth"):
        gg = s["growth"]
        L.append("Темпы роста в год (за 5 лет / за 3 года): прибыль на акцию %s / %s, выручка на акцию %s / %s" % (pct(gg["eps_g5"]), pct(gg["eps_g3"]), pct(gg["rev_g5"]), pct(gg["rev_g3"])))
    return L


# ----------------------------------------------------------------------------- вывод: файлы и команда

def render_outputs(R, text=None, root=None):
    """-> (json_text, txt_text) для ОДНОГО и того же R, прошедшего защиту. Не прошёл -- в оба файла идёт отказ защиты."""
    t = text if text is not None else render_text(R)
    R = guarded(R, t, root)
    if R["status"] != "OK" or R.get("refusal"):
        t = render_text(R)
    return json.dumps(R, ensure_ascii=False, indent=1, sort_keys=True), t


def write_pair(json_path, txt_path, json_text, txt_text):
    """Оба файла или ни одного. Оба уже есть -> FileExistsError (готовый расчёт не перезаписывается). Остался один из двух
    (сорванный прогон) -> повторный запуск его заменяет. Сначала пишутся оба временных файла и лишь потом ставятся на место."""
    present = [p for p in (json_path, txt_path) if os.path.exists(p)]
    if len(present) == 2:
        raise FileExistsError("%s и %s уже есть: готовый расчёт не перезаписывается" % (json_path, txt_path))
    tmps = []
    try:
        for path, text in ((json_path, json_text), (txt_path, txt_text)):
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
            tmps.append((tmp, path))
    except BaseException:
        for tmp, _ in tmps:
            if os.path.exists(tmp):
                os.remove(tmp)
        raise
    placed = []
    try:
        for tmp, path in tmps:
            os.replace(tmp, path)
            placed.append(path)
    except BaseException:
        for path in placed:
            if os.path.exists(path):
                os.remove(path)
        for tmp, _ in tmps:
            if os.path.exists(tmp):
                os.remove(tmp)
        raise
    return present


EXIT_HELP = """Коды возврата:
  0  рассчитано: записаны оба файла (.json и .txt), в них ответ (движок Б -- ответ движка, цены покупки у него нет)
  4  НЕ РАССЧИТАНО (названный отказ): оба файла записаны, в них причина, ответа и цен нет. Это не ошибка запуска
  2  ошибка запуска: нет env TIINGO_TOKEN или SEC_USER_AGENT, либо неверные аргументы (файлы не записаны)
  3  готовая пара файлов уже есть и не перезаписывается (файлы не тронуты)
Файлы пишутся парой: оба или ни одного (временные имена и переименование)."""


def main(argv=None, root=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter, epilog=EXIT_HELP)
    ap.add_argument("ticker", nargs="?")
    ap.add_argument("--ticker", dest="ticker_opt")
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--portfolio", action="store_true", help="бумага в портфеле: печатать п. 2.10")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return EXIT_NO_ENV if e.code not in (0, None) else 0
    tk = a.ticker or a.ticker_opt
    if not tk or (a.ticker and a.ticker_opt and a.ticker.upper() != a.ticker_opt.upper()):
        print("ОТКАЗ: нужен один тикер (позиционно или --ticker)", file=sys.stderr)
        return EXIT_NO_ENV
    token = os.environ.get("TIINGO_TOKEN") or ""
    if not token or not (os.environ.get("SEC_USER_AGENT") or "").strip():
        print("ОТКАЗ: нужны env TIINGO_TOKEN и SEC_USER_AGENT; расчёт НЕ записан.", file=sys.stderr)
        return EXIT_NO_ENV
    try:
        dt.date.fromisoformat(a.as_of)
    except ValueError:
        print("ОТКАЗ: --as-of должен быть датой ГГГГ-ММ-ДД", file=sys.stderr)
        return EXIT_NO_ENV
    t = tk.upper()
    I = G.live_inputs(t, a.as_of, token)
    I["in_portfolio"] = bool(a.portfolio)
    R = compute(I)
    jtext, ttext = render_outputs(R, root=root)      # оба текста готовы до записи любого файла
    R = json.loads(jtext)
    os.makedirs(a.out_dir, exist_ok=True)
    base = os.path.join(a.out_dir, "%s_%s_valuation" % (t, a.as_of))
    try:
        orphans = write_pair(base + ".json", base + ".txt", jtext, ttext)
    except FileExistsError as e:
        print("ОТКАЗ: %s" % e, file=sys.stderr)
        return EXIT_PAIR_EXISTS
    if orphans:
        print("Заменён остаток сорванного прогона: %s" % ", ".join(orphans), file=sys.stderr)
    print("%s: %s" % (base, R["answer_text"] if R["status"] == "OK" else ANSWER_RU["NOT_COMPUTED"]))
    return EXIT_OK if R["status"] == "OK" else EXIT_NOT_COMPUTED


if __name__ == "__main__":
    sys.exit(main())
