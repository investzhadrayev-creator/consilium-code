#!/usr/bin/env python3
"""Расчёт оценки, ответа «покупать / ждать / не покупать» и цен покупки строго по закону
mailbox/DECISION_2026-12-07_VALUATION_RULES_v3.md (редакция 3; п. 0.5 закона: код не выдаёт ответ вне закона).

    SEC_USER_AGENT="Имя email" TIINGO_TOKEN=... python3 tools/valuation.py TICKER --as-of YYYY-MM-DD --out-dir DIR

Выход: <TICKER>_<as_of>_valuation.json (машинный) и <TICKER>_<as_of>_valuation.txt (блок для человека).

Детерминированно: ИИ не вызывается. Факты -- слой карточки (tools/floor1_card.py: адаптер К2, split-пересчёт, рост выручки,
EPS, свободный денежный поток), цены -- Tiingo. Математика затухания и дисконтирования -- ivc_lib.ivc (чистая функция старого
конвейера, через tools/dossier.load_ivc). Оценка считается ТОЛЬКО от прибыли на акцию; свободный денежный поток -- проверка
прибыли (п. 1.3), в оценку не входит.
Missing != zero != default: нет входа -> именованный отказ с причиной; при ЛЮБОМ отказе ответа, цен и порогов нет
(частичных оценок «с дыркой» не бывает). Где закон не определяет -- отказ «закон не определяет: ...», выбор не делается.

Файл ЯДРА (compute, decide, ladder, levels, can_publish) не ходит в сеть; живой сбор -- gather().
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import statistics
import sys
import time
import urllib.request
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "guards"))

import floor1_card as fc   # noqa: E402
import dossier as dos      # noqa: E402  (load_ivc, spot_price -- переиспользовано, не переписано)

LAW_FILE = "mailbox/DECISION_2026-12-07_VALUATION_RULES_v3.md"
HURDLE = 0.12                      # п. 1.1
YEARS = 10                         # п. 1.1
CASH_RATIO = Fraction(1, 2)        # п. 1.3: свободный денежный поток не меньше половины чистой прибыли
GROWTH_CAP = 0.20                  # п. 1.4
TERMINAL_G = 0.04                  # п. 1.4
PE_CAP = 15                        # п. 1.5
SHARES_MAX = 0.20                  # п. 1.6
LADDER = (Fraction(11, 10), Fraction(12, 10), Fraction(13, 10))   # п. 1.9: оценка / 1,1; 1,2; 1,3
LADDER_KEYS = ("1.1", "1.2", "1.3")
FY_AFTER_ASOF = "конец финансового года позже дня расчёта"
ACTIVE_STEP = Fraction(13, 10)     # п. 1.9: действует деление на 1,3
EXPENSIVE = Fraction(12, 10)       # п. 1.11: +20 %
VERY_EXPENSIVE = Fraction(14, 10)  # п. 1.11: +40 %
ONE_OFF_RATIO = Fraction(13, 10)   # п. 2.5: чистая прибыль больше операционной более чем в 1,3 раза
STALE_DAYS = 300                   # п. 2.1
SENS_MULT_DELTA = 3                # п. 2.2 (а)
SENS_SHARES_DELTA = 0.02           # п. 2.2 (в)
PRICE_DAYS = 3900                  # глубина цен: 10 лет + запас
US_EXCHANGES = ("NYSE", "NASDAQ", "NYSE ARCA", "NYSE MKT", "NYSE AMERICAN", "AMEX", "BATS", "CBOE")
NO_CROSS_CHECK = "перекрёстной проверки каждого отчёта другими ИИ пока нет"
PERMANENT_LINE = "Модель не проверена на истории. Ответ верен только при выполнении её допущений"   # п. 2.6
ONLY_NEW_BUY = "Ответ относится только к новой покупке и не является указанием продавать"            # п. 1.10
STALE_LINE = "данным почти год: скоро выйдет новый годовой отчёт, оценка может устареть"              # п. 2.1
ONE_OFF_WARNING = "чистая прибыль намного больше операционной — в ней могут быть разовые статьи"                  # п. 2.5, дословно
ONE_OFF_NOT_DONE = "проверка на разовые статьи не выполнена: операционная прибыль не прочитана"                  # п. 2.5, дословно
AGE_UNKNOWN = "возраст данных определить не удалось"                                                    # п. 1.10 / 2.1
QUARTERS_UNKNOWN = "число квартальных отчётов после годового определить не удалось"
LAW_NOT_ACCEPTED = "редакция 3 правил не принята"
SECTION3 = ("Не рассчитывается (раздел 3 закона): компании без прибыли и с прибылью, не подтверждённой деньгами; "
            "квартальные данные; очистка прибыли от разовых статей; требуемая доходность 20 % для рисковых бумаг; "
            "сравнение с VOO; перекрёстная проверка отчётов другими ИИ; проверка правил на истории")
ANSWER_RU = {"BUY": "Покупать", "WAIT": "Ждать", "DONT_BUY": "Не покупать", "NOT_COMPUTED": "Не рассчитано"}
SHARES_WINDOW = 5                  # п. 1.6: 5 последних ФГ
SHARES_MIN_YEARS = 3               # меньше 3 лет истории числа акций -> отказ
SENS_IDS = ("multiple_minus_3", "growth_halved", "shares_plus_2pp")
# числа из отчётности: у каждого обязан быть номер документа SEC (правило 4 CLAUDE.md), кроме явных допущений
REPORT_INPUTS = ("base_per_share", "net_income", "free_cash_flow", "growth_rate", "exit_multiple", "shares_change",
                 "dividend_per_share", "dividend_growth")
ASSUMPTION_TEXT = {
    "DIVIDEND_GROWTH_ZERO": "Рост дивиденда принят нулевым, потому что истории дивидендов для расчёта роста нет. Это не измерено и занижает оценку.",
    "DIVIDEND_ZERO_NO_FACTS": "Дивиденд принят нулевым, потому что в отчётности нет ни одного факта о дивидендах. Это не измерено: нельзя отличить «не платит» от «данные не прочитаны».",
}
# допущение (число принято за отсутствием данных) разрешено ТОЛЬКО для этих двух входов и ТОЛЬКО с этим кодом (аудит #563, п. 6a);
# для любого другого входа пометка «допущение» не принимается никогда: нет номера документа SEC -- защита не пропускает
ALLOWED_ASSUMPTIONS = {"dividend_per_share": "DIVIDEND_ZERO_NO_FACTS", "dividend_growth": "DIVIDEND_GROWTH_ZERO"}
PE_PRICE_MAX_AGE_DAYS = 5          # ЕДИНСТВЕННЫЙ источник допуска (п. 1.5: не раньше чем за 5 календарных дней до конца года): сбор, публикация, защита
EXIT_OK, EXIT_NOT_COMPUTED, EXIT_NO_ENV, EXIT_PAIR_EXISTS = 0, 4, 2, 3
REQUIRED_INPUTS = ("price", "base_per_share", "net_income", "free_cash_flow", "growth_rate", "exit_multiple", "shares_change",
                   "dividend_per_share", "dividend_growth", "hurdle")
STEP_KEYS = ("base_per_share", "net_income", "free_cash_flow", "cash_ratio", "growth_by_year", "exit_multiple", "pe_medians",
             "shares_change_window", "shares_change_last_year", "shares_change_taken", "shares_change_per_year",
             "eps_year10_share_adj", "fv10_per_share", "pv_exit", "pv_dividends", "dividends_start", "dividend_growth",
             "intrinsic_value")


def refusal(code, reason):
    return fc.refusal(code, reason)


def not_defined(what):
    """Закон не отвечает однозначно: именованный отказ, выбор не делается."""
    return refusal("LAW_UNDEFINED", "закон не определяет: " + what)


def is_ref(x):
    return isinstance(x, dict) and "refused" in x


def fact(value, source, period, accn=None, note=None, unit=None, origin=None):
    """origin: None -- обычный факт; "assumption" -- число принято за отсутствием данных (не измерено);
    "derived" -- получено из других фактов (accn -- их документы)."""
    d = {"value": value, "source": source, "period": period, "accn": accn or [], "unit": unit}
    if note:
        d["note"] = note
    if origin:
        d["origin"] = origin
    return d


def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def ok_fact(x):
    return isinstance(x, dict) and not is_ref(x) and num(x.get("value"))


# ----------------------------------------------------------------------------- числа и тексты для человека

def cents(x):
    """Округление до цента (половина -- вверх) по кратчайшей десятичной записи числа. -> float."""
    q = Fraction(repr(float(x))) * 100
    n = (q + Fraction(1, 2)).__floor__()
    return float(Fraction(n, 100))


def _fnum(x, nd=2):
    s = "%.*f" % (nd, abs(x))
    return ("-" if x < 0 and float(s) != 0 else "") + s.replace(".", ",")


def usd(x):
    """«$12,34»: знак валюты, запятая как десятичный разделитель."""
    s = _fnum(x)
    return ("-$" + s[1:]) if s.startswith("-") else "$" + s


def usd_big(x):
    a = abs(x)
    if a >= 1e9:
        t = _fnum(x / 1e9) + " млрд"
    elif a >= 1e6:
        t = _fnum(x / 1e6) + " млн"
    else:
        t = _fnum(x)
    return ("-$" + t[1:]) if t.startswith("-") else "$" + t


def pct(x, nd=1):
    return _fnum(x * 100, nd) + " %"


def ru_date(iso):
    try:
        y, m, d = str(iso).split("-")
        return "%s.%s.%s" % (d, m, y)
    except ValueError:
        return str(iso)


# ----------------------------------------------------------------------------- правила (чистые функции)

def earnings_check(eps, ni, fcf):
    """п. 1.2 и 1.3. eps -- факт на акцию | отказ; ni, fcf -- факты в долларах за ТОТ ЖЕ год | отказ.
    -> ([отказы], детали). Свободный денежный поток ровно в половину чистой прибыли -- проверка пройдена."""
    if not ok_fact(eps):
        why = (": " + eps["reason"]) if is_ref(eps) else ""
        return [refusal("EARNINGS_UNREAD", "прибыль не прочитана" + why)], {}
    if eps["value"] <= 0:
        return [refusal("NO_EARNINGS", "у компании нет прибыли: прибыль на акцию %s" % usd(eps["value"]))], {}
    if not ok_fact(ni):
        return [refusal("EARNINGS_UNREAD", "прибыль не прочитана: нет чистой прибыли в долларах для денежной проверки")], {}
    if ni["value"] <= 0:       # до деления: чистая прибыль не положительна при положительной прибыли на акцию (аудит 2, п. 6)
        return [refusal("EARNINGS_UNREAD", "прибыль не прочитана: чистая прибыль не положительна при положительной прибыли на акцию — "
                        "данные не согласованы (чистая прибыль %s, прибыль на акцию %s)" % (usd_big(ni["value"]), usd(eps["value"])))], {}
    if not ok_fact(fcf):
        why = (": " + fcf["reason"]) if is_ref(fcf) else ""
        return [refusal("FCF_UNREAD", "денежный поток не прочитан" + why)], {}
    det = {"net_income": ni["value"], "free_cash_flow": fcf["value"], "ratio": fcf["value"] / ni["value"]}
    if Fraction(repr(float(fcf["value"]))) < Fraction(repr(float(ni["value"]))) * CASH_RATIO:
        return [refusal("CASH_NOT_CONFIRMED", "прибыль не подтверждена деньгами: свободный денежный поток %s, чистая прибыль %s"
                        % (usd_big(fcf["value"]), usd_big(ni["value"])))], det
    return [], det


def growth_rate(g3, g5):
    """п. 1.4. g3, g5 -- факт{value} | отказ. -> (g, [пометки], [отказы], детали)."""
    have = [(n, g) for n, g in (("3 года", g3), ("5 лет", g5)) if not is_ref(g) and g is not None and num(g.get("value"))]
    if not have:
        return None, [], [refusal("NO_REVENUE_HISTORY", "нет истории выручки: ни темпа за 3 года, ни за 5 лет" +
                          "".join("; за %s: %s" % (n, g["reason"]) for n, g in (("3 года", g3), ("5 лет", g5)) if is_ref(g) and g.get("reason")))], {}
    notes = []
    if len(have) == 1:
        notes.append("доступен только темп выручки за %s: взят он" % have[0][0])
    raw = min(g["value"] for _, g in have)
    g = min(raw, GROWTH_CAP)
    if raw > GROWTH_CAP:
        notes.append("темп выручки %s ограничен потолком 20 %%" % pct(raw))
    if g < 0:
        notes.append("выручка падает")
    return g, notes, [], {"raw_min": raw, "capped": g}


def exit_multiple(pe5, pe10):
    """п. 1.5. pe5/pe10 -- списки положительных P/E по годам окна (годы с неположительной прибылью уже исключены).
    Окно годно при >= 3 точек. -> (множитель, [пометки], [отказы], детали)."""
    meds = {}
    for name, pts in (("5 лет", pe5), ("10 лет", pe10)):
        if pts is not None and len(pts) >= 3:
            meds[name] = statistics.median(pts)
    if not meds:
        return None, [], [refusal("PE_HISTORY_SHORT", "мало истории P/E: нет трёх точек ни за 5, ни за 10 лет (точек за 5 лет: %d, за 10 лет: %d)" %
                          (len(pe5 or []), len(pe10 or [])))], {}
    notes = []
    if len(meds) == 1:
        notes.append("три точки P/E есть только за %s: взята медиана этого окна и предел %d" % (next(iter(meds)), PE_CAP))
    m = min(list(meds.values()) + [PE_CAP])
    return m, notes, [], {"medians": meds, "cap": PE_CAP}


def shares_pick(win, last):
    """п. 1.6. win, last -- факты{value: среднегодовое изменение за окно / за последний ФГ} | отказ.
    -> (выбранный факт, "window"|"last_year", отказ|None). Берётся та, при которой акций больше; равны -- окно.
    Любая из двух больше 20 % в год в любую сторону -- ошибка данных."""
    for name, x in (("за окно до 5 лет", win), ("за последний год", last)):
        if is_ref(x) and x.get("refused") == "SHARES_HISTORY_SHORT":
            return None, None, x
        if not ok_fact(x):
            return None, None, refusal("NO_SHARES_HISTORY", "нет истории числа акций (%s)%s" % (name, (": " + x["reason"]) if is_ref(x) else ""))
    for name, x in (("за окно до 5 лет", win), ("за последний год", last)):
        if abs(x["value"]) > SHARES_MAX:
            return None, None, refusal("SHARES_IMPLAUSIBLE", "изменение числа акций неправдоподобно: %s в год %s (больше 20 %%)" % (pct(x["value"]), name))
    return (last, "last_year", None) if last["value"] > win["value"] else (win, "window", None)


def dividend_growth(d3, d5, g):
    """п. 1.7. -> (рост, использованные факты). Нет истории -> (0.0, []): это ДОПУЩЕНИЕ (занижает оценку), его
    оформляет compute: origin=assumption + строка в R["assumptions"], а не пометка в заметках."""
    used = [x for x in (d3, d5) if not is_ref(x) and x is not None and num(x.get("value"))]
    if not used:
        return 0.0, []
    return min(min(x["value"] for x in used), g), used


def eps_value(ivc, base, g, mult, dil, dps0, dg):
    """Оценка на акцию от прибыли на акцию через ivc_lib.ivc. Цена в ivc НЕ участвует в оценке: подставлена 1.0,
    «доходность дивиденда» = дивиденд в деньгах (d0 = price * dy = dps0), поэтому итог от рыночной цены не зависит (п. 1.7)."""
    inp = {"price": 1.0, "growth_rate": g, "future_pe": mult, "hurdle": HURDLE, "discount_rate": HURDLE, "years": YEARS,
           "terminal_growth": min(TERMINAL_G, g), "fade": True, "share_dilution_cagr": dil,
           "dividend_yield": dps0, "dividend_growth": dg, "eps_normalized": base}
    r = ivc(inp)
    if "error" in r:
        return None, refusal("IVC_ERROR", r["error"])
    if r["flags"] or r["self_tests"].get("iv_recompute_ok") is not True:
        return None, refusal("IVC_FLAGS", "ivc_lib вернул флаги/сбой самопроверки: %s %s" % (r["flags"], r["self_tests"]))
    return r, None


def decide(price, iv):
    """п. 1.10. Сравнение -- с числами в том виде, в каком они напечатаны (цент). -> код ответа."""
    p, v = Fraction(repr(cents(price))), Fraction(repr(cents(iv)))
    if p <= Fraction(repr(cents(v / ACTIVE_STEP))):
        return "BUY"
    if p <= v:
        return "WAIT"
    return "DONT_BUY"


def ladder(iv):
    """п. 1.9: три цены покупки от округлённой оценки (оценка / 1,1; 1,2; 1,3), в центах. -> {"1.1","1.2","1.3"}."""
    v = Fraction(repr(cents(iv)))
    return {k: cents(v / d) for k, d in zip(LADDER_KEYS, LADDER)}


def levels(iv):
    """п. 1.11: «дорого» -- цена выше оценки на 20 % и больше; «очень дорого» -- на 40 % и больше (пороги цены, в центах)."""
    v = Fraction(repr(cents(iv)))
    return {"expensive": cents(v * EXPENSIVE), "very_expensive": cents(v * VERY_EXPENSIVE)}


def portfolio_state(price, iv):
    """п. 1.11: состояние цены относительно оценки для бумаги в портфеле. -> "VERY_EXPENSIVE" | "EXPENSIVE" | None."""
    p, lv = cents(price), levels(iv)
    return "VERY_EXPENSIVE" if p >= lv["very_expensive"] else "EXPENSIVE" if p >= lv["expensive"] else None


def one_off_check(ni, opi):
    """п. 2.5. ni, opi -- факты в долларах | отказ. -> {"status": "warning"|"ok"|"not_checked", "line": ...}."""
    if not ok_fact(ni) or not ok_fact(opi):
        return {"status": "not_checked", "line": ONE_OFF_NOT_DONE}
    if Fraction(repr(float(ni["value"]))) > ONE_OFF_RATIO * Fraction(repr(float(opi["value"]))):
        return {"status": "warning", "line": ONE_OFF_WARNING}
    return {"status": "ok", "line": None}


def age_block(fy_end, as_of, quarterlies, why=None):
    """п. 2.1. quarterlies -- {"count": N, "accn": [...]} | отказ | None. -> блок «возраст данных».
    Конец ФГ неизвестен или не читается -- именованная строка «возраст данных определить не удалось: <причина>», а не пропуск."""
    try:
        days = (dt.date.fromisoformat(as_of) - dt.date.fromisoformat(fy_end)).days
    except (ValueError, TypeError):
        reason = why or ("конец финансового года не определён" if not fy_end else "конец финансового года %r не читается как дата" % (fy_end,))
        return {"fy_end": fy_end, "days": None, "stale": None, "stale_line": None, "quarterlies": None,
                "quarterly_line": QUARTERS_UNKNOWN, "unreadable": True, "unreadable_line": "%s: %s" % (AGE_UNKNOWN, reason)}
    if days < 0:       # конец ФГ позже дня расчёта: данные из будущего, возраст не определён (аудит 3, п. 4)
        return {"fy_end": fy_end, "days": None, "stale": None, "stale_line": None, "quarterlies": None,
                "quarterly_line": QUARTERS_UNKNOWN, "unreadable": True,
                "unreadable_line": "%s: %s" % (AGE_UNKNOWN, FY_AFTER_ASOF)}
    B = {"fy_end": fy_end, "days": days, "stale": days > STALE_DAYS, "stale_line": STALE_LINE if days > STALE_DAYS else None}
    if isinstance(quarterlies, dict) and isinstance(quarterlies.get("count"), int) and not isinstance(quarterlies.get("count"), bool):
        B["quarterlies"] = quarterlies["count"]
        B["quarterly_accn"] = quarterlies.get("accn") or []
        B["quarterly_line"] = ("после годового отчёта вышло %d квартальных; в оценке они не учтены" % quarterlies["count"]
                               if quarterlies["count"] > 0 else None)
    else:
        B["quarterlies"] = None
        B["quarterly_line"] = QUARTERS_UNKNOWN
    return B


# ----------------------------------------------------------------------------- ядро: все входы -> результат

def compute(I, ivc=None):
    """I -- входы (см. gather). -> dict результата. Любой отказ -> status NOT_COMPUTED, без ответа, цен и порогов."""
    ivc = ivc or dos.load_ivc()
    R = {"ticker": I["ticker"], "as_of": I["as_of"], "law": I["law"], "inputs": {}, "steps": {}, "notes": [], "refusals": [],
         "assumptions": [], "cross_check": NO_CROSS_CHECK}
    ref = R["refusals"]
    notes = R["notes"]
    price = I["price"]
    if not law_accepted(I["law"]):
        ref.append(refusal("LAW_NOT_ACCEPTED", LAW_NOT_ACCEPTED))
    if I.get("sec_refusal"):         # отчётность не прочитана вовсе: одна причина, а не по отказу на каждый вход
        ref.append(I["sec_refusal"])
        R["inputs"]["price"] = price
        return _finish_refused(R, I)
    # 0.4: валюта
    rc, pc = I.get("report_currency"), I.get("price_currency")
    if is_ref(rc) or is_ref(pc) or rc is None or pc is None:
        ref.append(refusal("CURRENCY_UNKNOWN", "валюта цены или отчётности не определена: " + _currency_why(rc, pc)))
    elif rc != pc:
        ref.append(refusal("DIFFERENT_CURRENCIES", "разные валюты: отчётность в %s, цена в %s" % (rc, pc)))
    if is_ref(price):
        ref.append(price)
    elif not num(price.get("value")) or price["value"] <= 0:
        ref.append(refusal("NO_PRICE", "нет положительной цены закрытия"))
    # 1.2 и 1.3: прибыль и денежная проверка
    r, cash = earnings_check(I["eps"], I["ni"], I["fcf"])
    ref += r
    # 1.4
    g, n, r, gd = growth_rate(I["rev_cagr_3y"], I["rev_cagr_5y"])
    notes += n
    ref += r
    # 1.5
    mult, n, r, md = exit_multiple(I["pe_5y"], I["pe_10y"])
    notes += n
    ref += r
    # 1.6 акции
    shares, shares_which, r = shares_pick(I["shares_window"], I["shares_last_year"])
    if r:
        ref.append(r)
    # 1.7 дивиденды
    dps0 = I["dps0"]
    if is_ref(dps0) or dps0 is None or not num(dps0.get("value")):
        ref.append(refusal("NO_DIVIDEND_FACT", "дивиденд на акцию не прочитан" +
                           (": " + dps0["reason"] if is_ref(dps0) else "")))
    elif dps0["value"] < 0:
        ref.append(refusal("DIVIDEND_NEGATIVE", "дивиденд на акцию отрицателен: данные не годны"))
    elif dps0["value"] == 0:
        notes.append("дивидендов нет")

    for k, v in (("price", price), ("eps_per_share", I["eps"]), ("net_income", I["ni"]), ("free_cash_flow", I["fcf"]),
                 ("rev_cagr_3y", I["rev_cagr_3y"]), ("rev_cagr_5y", I["rev_cagr_5y"]),
                 ("shares_change_window", I["shares_window"]), ("shares_change_last_year", I["shares_last_year"]),
                 ("dividend_per_share", dps0), ("dividend_growth_3y", I["dps_g3"]), ("dividend_growth_5y", I["dps_g5"])):
        R["inputs"][k] = v
    if ok_fact(I.get("op_income")):
        R["inputs"]["operating_income"] = I["op_income"]
    R["inputs"]["hurdle"] = fact(HURDLE, "закон п. 1.1", "горизонт %d лет" % YEARS)
    R["pe_points"] = {"5y": I["pe_5y"], "10y": I["pe_10y"], "detail": I.get("pe_points"),
                      "price_freshness_days": I.get("pe_price_freshness_days")}
    if ref:
        return _finish_refused(R, I)

    dg, dg_used = dividend_growth(I["dps_g3"], I["dps_g5"], g)
    dil = shares["value"]
    res, bad = eps_value(ivc, I["eps"]["value"], g, mult, dil, dps0["value"], dg)
    if bad:
        ref.append(bad)
        return _finish_refused(R, I)
    iv_raw = res["intrinsic_value"]
    pvd = sum(dps0["value"] * (1 + dg) ** (y - 1) / (1 + HURDLE) ** y for y in range(1, YEARS + 1))
    pv_fv = res["fv10_per_share"] / (1 + HURDLE) ** YEARS
    if abs(iv_raw - (pv_fv + pvd)) > 0.02:       # самопроверка: итог = дисконтированный выход + дисконтированные дивиденды
        ref.append(refusal("SELFTEST_FAILED", "итог %.2f не сходится с суммой %.2f" % (iv_raw, pv_fv + pvd)))
        return _finish_refused(R, I)
    iv = cents(iv_raw)                           # п. 1.8: оценка округляется до цента
    # производные входы несут номера документов SEC тех фактов, из которых получены (правило 4 CLAUDE.md)
    g_used = [x for x in (I["rev_cagr_3y"], I["rev_cagr_5y"]) if ok_fact(x)]
    R["inputs"]["base_per_share"] = fact(I["eps"]["value"], I["eps"].get("source"), I["eps"].get("period"), _accn_union(I["eps"]),
                                         note="прибыль на акцию последнего ФГ (оценка считается только от неё)", unit=I["eps"].get("unit"),
                                         origin="derived")
    R["inputs"]["growth_rate"] = fact(g, "закон п. 1.4 по выручке SEC", "min(3 года, 5 лет), потолок 20 %", _accn_union(*g_used),
                                      note=json.dumps(gd, ensure_ascii=False), origin="derived")
    pe_used = [p for p in (I.get("pe_points") or []) if _in_used_window(p, md["medians"])]
    R["inputs"]["exit_multiple"] = fact(mult, "закон п. 1.5: цена Tiingo / прибыль на акцию SEC", "медианы P/E по годам, предел %d" % PE_CAP,
                                        _accn_union(*pe_used), note=json.dumps(md, ensure_ascii=False), origin="derived")
    R["inputs"]["shares_change"] = fact(dil, shares.get("source"), shares.get("period"), _accn_union(shares),
                                        note="худшее для акционера из двух: " + ("изменение за последний год" if shares_which == "last_year"
                                                                                  else "изменение за окно до 5 лет"),
                                        unit="ratio", origin="derived")
    if dg_used:
        R["inputs"]["dividend_growth"] = fact(dg, "закон п. 1.7 по дивиденду SEC", "min(3 года, 5 лет) не выше темпа выручки",
                                              _accn_union(*dg_used), origin="derived")
    else:
        R["inputs"]["dividend_growth"] = fact(dg, "допущение (закон п. 1.7 истории роста не даёт)", "нет истории", note=ASSUMPTION_TEXT["DIVIDEND_GROWTH_ZERO"],
                                              origin="assumption")
        R["assumptions"].append({"code": "DIVIDEND_GROWTH_ZERO", "text": ASSUMPTION_TEXT["DIVIDEND_GROWTH_ZERO"] +
                                 (" На оценку не влияет: дивидендов нет." if dps0["value"] == 0 else "")})
    if dps0.get("origin") == "assumption":
        R["assumptions"].append({"code": "DIVIDEND_ZERO_NO_FACTS", "text": ASSUMPTION_TEXT["DIVIDEND_ZERO_NO_FACTS"]})
    fade = [g if y <= 5 else g + (min(TERMINAL_G, g) - g) * (y - 5) / (YEARS - 5) for y in range(1, YEARS + 1)]
    R["steps"] = {"base_per_share": I["eps"]["value"], "net_income": cash["net_income"], "free_cash_flow": cash["free_cash_flow"],
                  "cash_ratio": cash["ratio"], "growth_by_year": fade, "exit_multiple": mult, "pe_medians": md["medians"],
                  "shares_change_window": I["shares_window"]["value"], "shares_change_last_year": I["shares_last_year"]["value"],
                  "shares_change_taken": shares_which, "shares_change_per_year": dil,
                  "eps_year10": res["eps_terminal"], "eps_year10_share_adj": res["eps_terminal_dilution_adj"],
                  "fv10_per_share": res["fv10_per_share"], "pv_exit": pv_fv, "pv_dividends": pvd, "dividends_start": dps0["value"],
                  "dividend_growth": dg, "intrinsic_value_unrounded": iv_raw, "intrinsic_value": iv}
    R["status"] = "OK"
    R["intrinsic_value"] = iv
    R["answer"] = decide(price["value"], iv)
    R["buy_prices"] = ladder(iv)
    R["active_step"] = "1.3"
    R["levels"] = levels(iv)
    R["portfolio_state"] = portfolio_state(price["value"], iv)
    R["thresholds"] = {"buy": R["buy_prices"][LADDER_KEYS[2]], "valuation": iv,
                       "expensive": R["levels"]["expensive"], "very_expensive": R["levels"]["very_expensive"]}
    # раздел 2: всё считает код
    R["data_age"] = age_block(I.get("fy_end"), I["as_of"], I.get("quarterlies"))
    R["sensitivity"] = _sensitivity(ivc, I, g, mult, dil, dps0["value"], price["value"])
    R["pe_table"] = {"points": I.get("pe_points"), "medians": md["medians"], "cap": PE_CAP}
    R["one_offs"] = one_off_check(I["ni"], I.get("op_income"))
    R["permanent_line"] = PERMANENT_LINE
    R["input_hash"] = _hash(I)
    return guarded(R)       # п. 0.5: защита стоит на самом результате, а значит и на JSON, и на .txt


def _sensitivity(ivc, I, g, mult, dil, dps0, price):
    """п. 2.2: три пересчёта при изменении ОДНОГО входа. Для каждого -- оценка, действующая цена покупки, ответ.
    Что закон не определяет -- именованный отказ строки, а не выбор."""
    out = []
    hist3, hist5 = I["dps_g3"], I["dps_g5"]
    cases = (
        ("multiple_minus_3", "выходной множитель на %d меньше" % SENS_MULT_DELTA, mult - SENS_MULT_DELTA, g, dil,
         None if mult - SENS_MULT_DELTA > 0 else not_defined("множитель на %d меньше при множителе %s: результат не положителен" % (SENS_MULT_DELTA, _fnum(mult, 1)))),
        ("growth_halved", "темп роста вдвое ниже", mult, g / 2, dil,
         None if g >= 0 else not_defined("«вдвое ниже» при отрицательном темпе роста (%s)" % pct(g))),
        ("shares_plus_2pp", "число акций растёт на 2 п. п. в год быстрее (хуже для акционера)", mult, g, dil + SENS_SHARES_DELTA, None),
    )
    for sid, title, m2, g2, d2, undefined in cases:
        row = {"id": sid, "title": title}
        if undefined:
            row["refusal"] = undefined
        else:
            dg2, _ = dividend_growth(hist3, hist5, g2)      # рост дивиденда не выше темпа (п. 1.7): правило применяется к новому темпу
            res, bad = eps_value(ivc, I["eps"]["value"], g2, m2, d2, dps0, dg2)
            if bad:
                row["refusal"] = bad
            else:
                iv2 = cents(res["intrinsic_value"])
                row.update({"exit_multiple": m2, "growth_rate": g2, "shares_change": d2, "intrinsic_value": iv2,
                            "buy_price": ladder(iv2)[LADDER_KEYS[2]], "answer": decide(price, iv2)})
        out.append(row)
    return out


def _blank(R):
    """«Не рассчитано» (п. 1.10): оценки, цен, уровней, порогов и чувствительности нет; возраст данных и строка п. 2.6 остаются."""
    R["status"] = "NOT_COMPUTED"
    R["answer"] = "NOT_COMPUTED"
    R["intrinsic_value"] = None
    R["buy_prices"] = None
    R["levels"] = None
    R["thresholds"] = None
    R["active_step"] = None
    R["portfolio_state"] = None
    for k in ("sensitivity", "pe_table", "one_offs"):
        R.pop(k, None)
    if not isinstance(R.get("data_age"), dict):
        R["data_age"] = age_block(None, R.get("as_of"), None, "расчёт остановлен до чтения конца финансового года")
    R["permanent_line"] = PERMANENT_LINE
    return R


def _finish_refused(R, I):
    R["data_age"] = age_block(I.get("fy_end"), I["as_of"], I.get("quarterlies"),
                              (I.get("sec_refusal") or {}).get("reason") and "отчётность не прочитана: " + I["sec_refusal"]["reason"])
    _blank(R)
    R["input_hash"] = _hash(I)
    return R


def guarded(R):
    """Защита п. 0.5 на машинном выходе. OK-результат, не прошедший can_publish, превращается в «не рассчитано» с причиной
    (отказ PUBLISH_GUARD_BLOCKED); любой не-OK результат очищается от ответа, цен и порогов. Прошедший защиту -- как есть."""
    if R.get("status") == "OK":
        ok, why = can_publish(R)
        if ok:
            return R
        R.setdefault("refusals", []).append(refusal("PUBLISH_GUARD_BLOCKED", "защита п. 0.5 не пропустила результат: " + "; ".join(why)))
        return _blank(R)
    clean = (R.get("answer") == "NOT_COMPUTED" and R.get("intrinsic_value") is None and R.get("buy_prices") is None and
             R.get("levels") is None and R.get("thresholds") is None and R.get("status") == "NOT_COMPUTED" and
             not any(k in R for k in ("sensitivity", "pe_table", "one_offs")) and R.get("portfolio_state") is None and
             isinstance(R.get("data_age"), dict) and R.get("permanent_line") == PERMANENT_LINE)
    if not clean:
        if not R.get("refusals"):
            R["refusals"] = [refusal("PUBLISH_GUARD_BLOCKED", "статус расчёта не OK и причин отказа нет")]
        _blank(R)
    return R


def _accn_union(*facts):
    out = []
    for f in facts:
        for a in (f.get("accn") or []):
            if a and a not in out:
                out.append(a)
    return out


def _in_used_window(point, medians):
    return ("5 лет" in medians and point.get("in_5y")) or "10 лет" in medians


def _currency_why(rc, pc):
    parts = []
    for name, x in (("отчётности", rc), ("цены", pc)):
        parts.append("валюта %s: %s" % (name, x["reason"] if is_ref(x) else "не получена"))
    return "; ".join(p for p, x in zip(parts, (rc, pc)) if x is None or is_ref(x))


def _hash(I):
    return hashlib.sha256(json.dumps(I, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def law_accepted(law):
    """п. 0.5: файл редакции 3 лежит в репозитории, и его sha256 -- тот, что записан в выходе."""
    path = os.path.join(ROOT, LAW_FILE)
    if not isinstance(law, dict) or law.get("file") != LAW_FILE or not os.path.isfile(path):
        return False
    with open(path, "rb") as fh:
        return isinstance(law.get("sha256"), str) and law["sha256"] == hashlib.sha256(fh.read()).hexdigest()


# ----------------------------------------------------------------------------- защита п. 0.5

def can_publish(R):
    """п. 0.5: можно ли публиковать ответ и цены покупки по машинному выходу. -> (bool, [причины запрета]).
    Можно, только если: файл редакции 3 принят в репозиторий (имя и sha256 совпадают), нет отказов, все входы раздела 1 есть
    с источником, периодом и (для отчётности) номером документа, все обязательные части раздела 2 есть в выходе,
    оценка положительна и согласована с ответом и ценами."""
    why = []
    if not law_accepted(R.get("law")):
        why.append(LAW_NOT_ACCEPTED)
    if R.get("refusals"):
        why.append("есть отказы: %s" % ", ".join(x.get("refused", "?") for x in R["refusals"]))
    if R.get("status") != "OK":
        why.append("статус расчёта не OK")
    inp = R.get("inputs") or {}
    for k in REQUIRED_INPUTS:
        x = inp.get(k)
        if not isinstance(x, dict) or is_ref(x) or not num(x.get("value")):
            why.append("нет входа раздела 1: %s" % k)
        elif not x.get("source") or not x.get("period"):
            why.append("у входа %s нет источника или периода" % k)
        elif x.get("origin") == "assumption":
            why += _assumption_problems(R, k, x)
        elif k in REPORT_INPUTS and not _has_accn(x):
            why.append("у входа %s нет номера документа SEC (accession)" % k)
    if "operating_income" in inp and not _has_accn(inp["operating_income"]):
        why.append("у входа operating_income нет номера документа SEC (accession)")
    why += _pe_points_problems(R)
    why += _section2_problems(R)
    iv = R.get("intrinsic_value")
    if not num(iv) or iv <= 0:
        why.append("нет положительной оценки")
    elif not why:
        p = (inp.get("price") or {}).get("value")
        if (R.get("answer") != decide(p, iv) or R.get("buy_prices") != ladder(iv) or R.get("levels") != levels(iv)
                or R.get("portfolio_state") != portfolio_state(p, iv) or iv != cents(iv)
                or R.get("thresholds") != {"buy": ladder(iv)[LADDER_KEYS[2]], "valuation": iv,
                                           "expensive": levels(iv)["expensive"], "very_expensive": levels(iv)["very_expensive"]}):
            why.append("ответ, цены или уровни не сходятся с оценкой")
    return (not why), why


def _section2_problems(R):
    """Все обязательные части раздела 2 есть в выходе и согласованы с входами (п. 0.5)."""
    why = []
    inp, S = R.get("inputs") or {}, R.get("steps") or {}
    miss = [k for k in STEP_KEYS if S.get(k) is None]
    if miss:
        why.append("нет расчёта по шагам (п. 2.4): %s" % ", ".join(miss))
    else:
        ni, fcf = S["net_income"], S["free_cash_flow"]
        if not (num(ni) and num(fcf) and ni > 0 and Fraction(repr(float(fcf))) >= Fraction(repr(float(ni))) * CASH_RATIO):
            why.append("денежная проверка (п. 1.3) в выходе не пройдена или не читается")
    A = R.get("data_age")
    if isinstance(A, dict) and (A.get("unreadable_line") or "").endswith(FY_AFTER_ASOF):
        why.append("возраст данных: " + FY_AFTER_ASOF)
    elif isinstance(A, dict) and isinstance(A.get("days"), int) and A["days"] < 0:
        why.append("возраст данных: " + FY_AFTER_ASOF)
    if not isinstance(A, dict) or not A.get("fy_end") or not isinstance(A.get("days"), int):
        why.append("нет возраста данных (п. 2.1)")
    else:
        if A.get("stale") != (A["days"] > STALE_DAYS) or (A["days"] > STALE_DAYS and A.get("stale_line") != STALE_LINE):
            why.append("возраст данных: строка о почти годовых данных не сходится с порогом %d дней" % STALE_DAYS)
        q = A.get("quarterlies")
        if isinstance(q, int) and not isinstance(q, bool):
            if q > 0 and not A.get("quarterly_line"):
                why.append("возраст данных: нет строки о квартальных отчётах")
        elif A.get("quarterly_line") != QUARTERS_UNKNOWN:
            why.append("возраст данных: число квартальных не определено и это не названо")
    sens = R.get("sensitivity")
    p = (inp.get("price") or {}).get("value")
    if not isinstance(sens, list) or [x.get("id") for x in sens if isinstance(x, dict)] != list(SENS_IDS):
        why.append("нет трёх строк чувствительности (п. 2.2)")
    else:
        for x in sens:
            if x.get("refusal"):
                if not is_ref(x["refusal"]):
                    why.append("чувствительность %s: отказ не назван" % x["id"])
            elif not (num(x.get("intrinsic_value")) and num(x.get("buy_price")) and x.get("answer") in ("BUY", "WAIT", "DONT_BUY")):
                why.append("чувствительность %s: нет оценки, цены покупки или ответа" % x["id"])
            elif not num(p):
                why.append("чувствительность %s: цена во входах не число, сверку с ответом провести нельзя" % x["id"])
            elif x["answer"] != decide(p, x["intrinsic_value"]) or x["buy_price"] != ladder(x["intrinsic_value"])[LADDER_KEYS[2]]:
                why.append("чувствительность %s: ответ или цена покупки не сходятся с оценкой" % x["id"])
    T = R.get("pe_table")
    det = (R.get("pe_points") or {}).get("detail")
    if not isinstance(T, dict) or not isinstance(T.get("points"), list) or not T["points"] or T["points"] != det or not isinstance(T.get("medians"), dict):
        why.append("нет таблицы истории P/E (п. 2.3), совпадающей с точками расчёта")
    O = R.get("one_offs")
    if not isinstance(O, dict) or O.get("status") not in ("warning", "ok", "not_checked"):
        why.append("нет проверки на разовые статьи (п. 2.5)")
    else:
        want = one_off_check(inp.get("net_income"), inp.get("operating_income"))
        if O != want:
            why.append("проверка на разовые статьи не сходится со входами (п. 2.5)")
    if R.get("permanent_line") != PERMANENT_LINE:
        why.append("нет постоянной строки (п. 2.6)")
    return why


def _assumption_problems(R, k, x):
    """Допущение допустимо только для входа из ALLOWED_ASSUMPTIONS и только под его точным кодом в R["assumptions"] (с текстом)."""
    code = ALLOWED_ASSUMPTIONS.get(k)
    if code is None:
        return ["вход %s помечен допущением, но допущение разрешено только для %s: нужен номер документа SEC" % (k, ", ".join(sorted(ALLOWED_ASSUMPTIONS)))]
    listed = [a for a in R.get("assumptions") or [] if isinstance(a, dict) and a.get("code") == code and str(a.get("text") or "").strip()]
    out = []
    if not listed:
        out.append("допущение во входе %s: в assumptions нет записи с кодом %s и текстом" % (k, code))
    if not str(x.get("note") or "").strip():
        out.append("допущение во входе %s не названо словами" % k)
    if x.get("value") != 0:
        out.append("допущение во входе %s должно быть нулевым, а не %r" % (k, x.get("value")))
    return out


def _has_accn(x):
    a = x.get("accn")
    return isinstance(a, list) and bool(a) and all(isinstance(i, str) and i.strip() for i in a)


def _price_age_days(pt):
    """Календарных дней от даты цены до конца ФГ (отрицательно -- цена позже конца ФГ). Не читается -> None."""
    try:
        return (dt.date.fromisoformat(str(pt["fy_end"])) - dt.date.fromisoformat(str(pt["price_date"]))).days
    except (ValueError, TypeError):
        return None


PE_POINT_KEYS = ("fy_end", "price_date", "price_close", "split_factor_after", "price_adjusted", "eps_per_share", "pe", "accn", "in_5y")


def _pe_points_problems(R):
    """Каждая точка P/E, из которой взята медиана, прослеживаема: конец ФГ, цена и её дата, прибыль на акцию, документ;
    допуск свежести цены -- в выходе; медианы и выходной множитель пересчитываются из точек."""
    why = []
    pp = R.get("pe_points") or {}
    det = pp.get("detail")
    if not isinstance(det, list) or not det:
        return ["нет точек P/E с провенансом (pe_points.detail)"]
    if not num(pp.get("price_freshness_days")):
        why.append("в выходе нет допуска свежести цены для P/E")
    elif pp["price_freshness_days"] != PE_PRICE_MAX_AGE_DAYS:
        why.append("допуск свежести цены P/E в выходе (%s) не равен закону (%d дн.)" % (pp["price_freshness_days"], PE_PRICE_MAX_AGE_DAYS))
    for i, pt in enumerate(det):
        miss = [k for k in PE_POINT_KEYS if pt.get(k) in (None, "", [])]
        if miss:
            why.append("точка P/E №%d: нет %s" % (i, ", ".join(miss)))
            continue
        if not _has_accn(pt):
            why.append("точка P/E %s: нет номера документа" % pt["fy_end"])
        age = _price_age_days(pt)
        if age is None:
            why.append("точка P/E %s: даты ФГ или цены не читаются" % pt["fy_end"])
        elif not 0 <= age <= PE_PRICE_MAX_AGE_DAYS:
            why.append("точка P/E %s: цена от %s не свежая (возраст %d дн., допуск 0..%d от конца ФГ)" % (pt["fy_end"], pt["price_date"], age, PE_PRICE_MAX_AGE_DAYS))
        if not (pt["price_adjusted"] > 0 and pt["eps_per_share"] > 0) or abs(pt["price_adjusted"] / pt["eps_per_share"] - pt["pe"]) > 1e-3 * pt["pe"] + 1e-4:
            why.append("точка P/E %s: P/E не равен цене / прибыли на акцию" % pt["fy_end"])
    if not why:
        win = {"5 лет": [p["pe"] for p in det if p["in_5y"]], "10 лет": [p["pe"] for p in det]}
        meds = [statistics.median(v) for v in win.values() if len(v) >= 3]
        mult = (R.get("inputs", {}).get("exit_multiple") or {}).get("value")
        if not meds or not num(mult) or abs(min(meds + [PE_CAP]) - mult) > 1e-6:
            why.append("выходной множитель не сходится с медианами точек P/E")
    return why


# ----------------------------------------------------------------------------- блок для человека

def render_outputs(R):
    """-> (json_text, txt_text). Защита стоит на ОБЕИХ поверхностях: оба текста строятся из одного R, прошедшего guarded();
    если текст не собрался (ValueError) -- не записано ничего."""
    R = guarded(R)
    txt = render_text(R)
    return json.dumps(R, ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n", txt


def render_text(R):
    """п. 2.7: простым русским. Путь к закону, контрольные суммы, имена полей и коды -- только в машинном выходе."""
    ok, why = can_publish(R)
    L = []
    if not ok:
        reasons = [x["reason"] for x in R.get("refusals") or [] if x.get("reason")]
        L.append("Не рассчитано: %s." % "; ".join(reasons) if reasons else
                 "Не рассчитано: расчёт не прошёл проверку (%s)." % "; ".join(why))
        L.append("Ответа «покупать / ждать / не покупать», оценки, цен покупки и порогов цены нет: частичной оценки закон не допускает.")
        L.append("Что нужно, чтобы рассчитать: " + _needs(R))
        L.append("Тикер %s, дата расчёта %s." % (R["ticker"], ru_date(R["as_of"])))
        L += _age_lines(R.get("data_age"))
        L.append(PERMANENT_LINE + ".")
        L.append(SECTION3 + ".")
        return "\n".join(L) + "\n"
    S, I = R["steps"], R["inputs"]
    bp, lv = R["buy_prices"], R["levels"]
    price, iv = I["price"]["value"], R["intrinsic_value"]
    act = bp[LADDER_KEYS[2]]
    L.append("Ответ: %s. %s на %s." % (ANSWER_RU[R["answer"]], R["ticker"], ru_date(R["as_of"])))
    if R["one_offs"]["line"]:
        L.append(R["one_offs"]["line"][0].upper() + R["one_offs"]["line"][1:] + ".")
    L.append(ONLY_NEW_BUY + ".")
    L.append("Оценка на акцию: %s. Цена закрытия на %s (%s): %s." % (usd(iv), ru_date(I["price"]["period"]), I["price"]["source"], usd(price)))
    L.append("Цена покупки (оценка, делённая на 1,3): %s. Для справки: делённая на 1,1 — %s; делённая на 1,2 — %s." %
             (usd(act), usd(bp["1.1"]), usd(bp["1.2"])))
    L.append("Для бумаг в портфеле: «дорого» от цены %s (на 20 %% выше оценки), «очень дорого» от %s (на 40 %% выше). %s" %
             (usd(lv["expensive"]), usd(lv["very_expensive"]),
              {"VERY_EXPENSIVE": "Сейчас — очень дорого.", "EXPENSIVE": "Сейчас — дорого."}.get(R["portfolio_state"], "Сейчас — не дорого.")))
    L.append("Пороги цены для ежедневной проверки: цена покупки %s, оценка %s, «дорого» %s, «очень дорого» %s." %
             (usd(R["thresholds"]["buy"]), usd(R["thresholds"]["valuation"]), usd(R["thresholds"]["expensive"]), usd(R["thresholds"]["very_expensive"])))
    L += _age_lines(R["data_age"], True)
    L.append("Что будет, если одно допущение изменить (цена покупки — оценка, делённая на 1,3):")
    for x in R["sensitivity"]:
        if x.get("refusal"):
            L.append("  — %s: не рассчитано (%s)." % (x["title"], x["refusal"]["reason"]))
        else:
            L.append("  — %s: оценка %s, цена покупки %s, ответ «%s»." % (x["title"], usd(x["intrinsic_value"]), usd(x["buy_price"]), ANSWER_RU[x["answer"]]))
    L.append("История множителя P/E (цена закрытия последнего торгового дня года / прибыль на акцию, на сегодняшнее число акций):")
    for p in R["pe_table"]["points"]:
        L.append("  — %s: цена %s на %s, прибыль на акцию %s, P/E %s." % (p["fy_end"][:4], usd(p["price_adjusted"]), ru_date(p["price_date"]),
                                                                          usd(p["eps_per_share"]), _fnum(p["pe"], 1)))
    L.append("  Медианы: " + "; ".join("за %s — %s" % (k, _fnum(v, 1)) for k, v in R["pe_table"]["medians"].items()) + ".")
    gr = S["growth_by_year"][0]
    L.append("Расчёт по шагам:")
    L.append("1) прибыль на акцию за последний год: %s." % usd(S["base_per_share"]))
    L.append("2) проверка деньгами: свободный денежный поток %s, чистая прибыль %s, отношение %s — не меньше половины, проверка пройдена." %
             (usd_big(S["free_cash_flow"]), usd_big(S["net_income"]), _fnum(S["cash_ratio"], 2)))
    L.append("3) темп роста выручки %s в год: %s." % (pct(gr), "5 лет без изменения, затем плавно к 4 % на десятом году" if gr > TERMINAL_G else "все 10 лет без изменения"))
    L.append("4) выходной множитель %s: меньшее из медиан P/E (%s) и предела %d." % (
        _fnum(S["exit_multiple"], 1), ", ".join("за %s %s" % (k, _fnum(v, 1)) for k, v in S["pe_medians"].items()), PE_CAP))
    L.append("5) число акций за 5 лет (или самый длинный срок, не меньше 3) меняется на %s в год, за последний год — на %s; взято %s — оно хуже для акционера." %
             (pct(S["shares_change_window"], 2), pct(S["shares_change_last_year"], 2), "последнее" if S["shares_change_taken"] == "last_year" else "пятилетнее"))
    L.append("6) прибыль на акцию через 10 лет с учётом числа акций: %s; с множителем: %s." % (usd(S["eps_year10_share_adj"]), usd(S["fv10_per_share"])))
    L.append("7) дивиденды за 10 лет, приведённые к сегодняшнему дню: %s (старт %s на акцию, рост %s)." %
             (usd(S["pv_dividends"]), usd(S["dividends_start"]), pct(S["dividend_growth"])))
    L.append("8) итог: выход %s, приведённый по 12 %% в год, плюс дивиденды %s = %s." % (usd(S["pv_exit"]), usd(S["pv_dividends"]), usd(iv)))
    if R["notes"]:
        L.append("Пометки: " + "; ".join(R["notes"]) + ".")
    if R.get("assumptions"):
        L.append("Допущения (не измерены): " + " ".join(a["text"] for a in R["assumptions"]))
    L.append(R["cross_check"][0].upper() + R["cross_check"][1:] + ": действует деление на 1,3.")
    L.append(PERMANENT_LINE + ".")
    L.append(SECTION3 + ".")
    return "\n".join(L) + "\n"


def _age_lines(A, priced=False):
    """п. 2.1 для блока для человека. priced -- оценка есть (формулировка «оценка стоит на ...»); иначе «не рассчитано»."""
    if not isinstance(A, dict) or A.get("unreadable") or not A.get("fy_end") or not isinstance(A.get("days"), int):
        line = (A or {}).get("unreadable_line") or "%s: нет данных о возрасте" % AGE_UNKNOWN
        return [line[0].upper() + line[1:] + "."]
    if priced:
        L = ["Возраст данных: оценка стоит на годовом отчёте за год, закончившийся %s; со дня его окончания прошло %d дн." % (ru_date(A["fy_end"]), A["days"])]
    else:
        L = ["Возраст данных: последний годовой отчёт — за год, закончившийся %s; со дня его окончания прошло %d дн." % (ru_date(A["fy_end"]), A["days"])]
    for k in ("stale_line", "quarterly_line"):
        if A.get(k):
            L.append(A[k][0].upper() + A[k][1:] + ".")
    return L


def _needs(R):
    codes = {x["refused"] for x in R.get("refusals") or []}
    need = {"NO_EARNINGS": "компания должна показать положительную прибыль (оценка компаний без прибыли в законе не определена)",
            "EARNINGS_UNREAD": "чтобы источник отдал прибыль",
            "CASH_NOT_CONFIRMED": "прибыль должна подтвердиться деньгами: свободный денежный поток не меньше половины чистой прибыли (иного способа оценки закон пока не даёт)",
            "FCF_UNREAD": "чтобы источник отдал деньги от основной деятельности и вложения в основные средства",
            "DIFFERENT_CURRENCIES": "решение по иностранным компаниям (валюты отчётности и цены совпадают только у американских)",
            "PE_HISTORY_SHORT": "три годовых точки P/E хотя бы в одном окне (нужна история цен и прибыли)",
            "NO_REVENUE_HISTORY": "история выручки за 3 или 5 лет",
            "NO_SHARES_HISTORY": "история числа акций", "SHARES_IMPLAUSIBLE": "проверка данных о числе акций",
            "LAW_NOT_ACCEPTED": "принять редакцию 3 правил (слить закон в репозиторий)"}
    return "; ".join(need[c] for c in sorted(codes) if c in need) or "устранить названные причины и пересчитать"


# ----------------------------------------------------------------------------- живой сбор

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
    start = (fc._d(as_of) - dt.timedelta(days=PRICE_DAYS)).isoformat()
    rows = _tiingo("%s/prices?startDate=%s&endDate=%s&token=%s" % (ticker, start, as_of, token), token)
    return {x["date"][:10]: (float(x["close"]) if x.get("close") is not None else None, float(x.get("splitFactor") or 1.0)) for x in rows}


def tiingo_exchange(ticker, token):
    return (_tiingo("%s?token=%s" % (ticker, token), token).get("exchangeCode") or "").strip()


def _cum_split_after(rows, d0, as_of):
    f = 1.0
    for d, (_, sf) in rows.items():
        if d0 < d <= as_of and sf != 1.0:
            f *= sf
    return f


def law_info():
    """Имя файла закона и его sha256 -> попадают в машинный выход (п. 0.5)."""
    path = os.path.join(ROOT, LAW_FILE)
    if not os.path.isfile(path):         # файла редакции 3 нет: sha256 нет, расчёт даст отказ «редакция 3 правил не принята»
        return {"file": LAW_FILE, "sha256": None}
    with open(path, "rb") as fh:
        return {"file": LAW_FILE, "sha256": hashlib.sha256(fh.read()).hexdigest()}


def gather(ticker, as_of, src, rows, exchange):
    """Живые данные -> входы I для compute(). src -- fc.LiveSource; rows -- Tiingo {date: (close, splitFactor)}."""
    I = {"ticker": ticker, "as_of": as_of, "law": law_info()}
    try:
        out, facts, cik = src.read(ticker)
    except Exception as e:
        out, facts, cik = {"_errors": {"adapter": "%s: %s" % (type(e).__name__, str(e)[:140])}}, None, None
    sec_ok = not out.get("_errors") and (out.get("revenue") or out.get("net_income"))
    bad = None
    if not sec_ok:
        in_scope, why_scope = fc.annual_scope(src, cik, as_of) if cik else (None, None)
        bad = (refusal(fc.OUT_OF_SCOPE_FORM, "нет годовой отчётности 10-K (%s): валюту и данные по правилам закона не прочитать" % why_scope)
               if in_scope is False else fc.sec_unavailable(out, facts))
    # цена и валюта цены
    px = {d: v[0] for d, v in rows.items() if v[0] is not None}
    price, pdate, pref = dos.spot_price({d: (c, None) for d, c in px.items()}, as_of) if px else (None, None, refusal("NO_PRICES", "Tiingo не вернул цены"))
    I["price"] = pref if pref else fact(price, "Tiingo", pdate, unit="USD")
    I["price_currency"] = ("USD" if exchange.upper() in US_EXCHANGES else
                           refusal("PRICE_CURRENCY_UNKNOWN", "биржа %r не из списка американских: валюта цены не подтверждена" % exchange))
    names = ("eps", "ni", "fcf", "op_income", "rev_cagr_3y", "rev_cagr_5y", "shares_window", "shares_last_year", "dps0", "dps_g3", "dps_g5")
    if bad:
        for k in names:
            I[k] = bad
        I.update(report_currency=bad, pe_5y=None, pe_10y=None, sec_refusal=bad, fy_end=None, quarterlies=None)
        return I
    F, raw = fc.sec_fields(out, facts, src.ef, as_of)
    fy = F["eps_latest"] and (raw["eps"][-1]["end"] if raw.get("eps") else None)
    shares, eps_pts = raw.get("shares") or [], raw.get("eps") or []
    ni = raw.get("ni") or []
    filed = (ni[-1].get("filed") if ni else None) or as_of
    events, _ = fc.split_events((out.get("_flags") or {}).get("confirmed_splits") or [])
    extra = 1.0     # сплиты ПОСЛЕ подачи последнего отчёта, которых адаптер не пересчитал (п. 0.4)
    for d, (_, sf) in sorted(rows.items()):
        if filed < d <= as_of and sf != 1.0 and not any(abs(e["factor"] - sf) < 1e-9 and e["pre"] <= d <= e["post"] for e in events):
            extra *= sf

    def basis(x, period):
        return fact(x["value"] / extra, "SEC (адаптер К2, карточка)", period, x.get("prov"),
                    note=(x["basis"] + ("; пересчёт на сплит после отчёта, коэффициент %g" % extra if extra != 1.0 else "")), unit="USD/sh")
    if fc.is_ok(F["eps_latest"]):
        I["eps"] = basis(F["eps_latest"], "ФГ %s" % fy)
    else:
        I["eps"] = F["eps_latest"]
    I["fy_end"] = fy
    I["ni"], I["fcf"] = _cash_facts(raw, F, fy, extra)
    I["op_income"] = _op_income(out, fy)
    I["quarterlies"] = _quarterlies(src, cik, ni, (ni[-1].get("filed") if ni else None), as_of)
    if fc.is_ok(I["eps"]) and fy and ni and ni[-1].get("end") != fy:    # п. 1.2: один и тот же ФГ у прибыли на акцию и чистой прибыли
        I["eps"] = refusal("FY_MISMATCH", "финансовый год прибыли на акцию (%s) и чистой прибыли (%s) не совпадают" % (fy, ni[-1].get("end")))
    newer = (I["quarterlies"] or {}).get("newer_annual") if isinstance(I["quarterlies"], dict) else None
    if fc.is_ok(I["eps"]) and newer:        # п. 1.2: отправная точка -- ПОСЛЕДНИЙ ФГ
        I["eps"] = refusal("NEWER_ANNUAL", "вышел более новый годовой отчёт (%s, подан %s), в данных его ещё нет" % (newer["accn"], newer["filed"]))
    for k in ("rev_cagr_3y", "rev_cagr_5y"):
        f = F[k]
        I[k] = fact(f["value"], "SEC (адаптер К2, карточка)", f["basis"], f.get("prov"), unit="ratio") if fc.is_ok(f) else f
    # изменение числа акций (п. 1.5): среднегодовое, split-очищенное; окно -- 5 последних ФГ, при меньшей истории самое длинное >= 3 лет
    I["shares_window"], I["shares_last_year"] = _shares_change(shares, F), _shares_last_year(shares, F)
    units = {r.get("unit") for k in ("revenue", "net_income") for r in ((out.get(k + "_audit") or out.get(k) or [])[-1:])}
    I["report_currency"] = (units.pop() if len(units) == 1 else refusal("CURRENCY_UNKNOWN", "единицы отчётности не определены или различаются: %s" % sorted(map(str, units))))
    I["dps0"], I["dps_g3"], I["dps_g5"] = _dividends(out, fy, events, extra)
    pts = _pe_points(eps_pts, rows, as_of, extra)
    I["pe_points"] = pts
    I["pe_price_freshness_days"] = PE_PRICE_MAX_AGE_DAYS
    I["pe_5y"], I["pe_10y"] = [p["pe"] for p in pts if p["in_5y"]], [p["pe"] for p in pts]
    return I


def _shares_change(shares, F):
    """Окно: 5 последних ФГ; истории меньше -- самое длинное доступное, но не меньше 3 лет; меньше 3 -- отказ."""
    if not shares:
        return F["shares_chg_1y"] if is_ref(F["shares_chg_1y"]) else refusal("MISSING_INPUT", "нет ряда акций")
    b = shares[-1]
    for n in range(SHARES_WINDOW, SHARES_MIN_YEARS - 1, -1):
        a = fc.at_offset(shares, n)
        if a is None:
            continue
        if a["val"] <= 0 or b["val"] <= 0:
            return refusal("NO_SHARES_HISTORY", "число акций не положительно в окне %s..%s: данные не годны" % (a["end"], b["end"]))
        return fact((b["val"] / a["val"]) ** (1.0 / n) - 1, "SEC (адаптер К2), разводнённые акции, пересчёт на сплиты",
                    "ФГ %s..%s (%d лет)" % (a["end"], b["end"], n), fc.accns(a, b), unit="ratio",
                    note=("окно 5 последних ФГ" if n == SHARES_WINDOW else
                          "истории меньше 5 ФГ: взято самое длинное доступное окно, %d ФГ (не меньше 3)" % n))
    return refusal("SHARES_HISTORY_SHORT", "мало истории числа акций: нужно не меньше %d финансовых лет, в ряду %d значений" % (SHARES_MIN_YEARS + 0, len(shares)))


def _shares_last_year(shares, F):
    """Изменение разводнённого числа акций за последний ФГ (п. 1.6), очищено от сплитов. Нет истории -- отказ, не ноль."""
    if not shares:
        return F["shares_chg_1y"] if is_ref(F["shares_chg_1y"]) else refusal("MISSING_INPUT", "нет ряда акций")
    b, a = shares[-1], fc.at_offset(shares, 1)
    if a is None:
        return refusal("SHARES_HISTORY_SHORT", "мало истории числа акций: нет точки за предыдущий ФГ (в ряду %d значений)" % len(shares))
    if a["val"] <= 0 or b["val"] <= 0:
        return refusal("NO_SHARES_HISTORY", "число акций не положительно в окне %s..%s: данные не годны" % (a["end"], b["end"]))
    return fact(b["val"] / a["val"] - 1, "SEC (адаптер К2), разводнённые акции, пересчёт на сплиты", "ФГ %s..%s (1 год)" % (a["end"], b["end"]),
                fc.accns(a, b), unit="ratio", note="последний финансовый год")


def _cash_facts(raw, F, fy, extra):
    """Чистая прибыль и свободный денежный поток (в долларах, не на акцию) за ОДИН и тот же ФГ -- для денежной проверки п. 1.3.
    Не совпали годы или не прочитано -- отказ, а не подстановка. Сплиты на суммы не влияют."""
    ni, fcf = raw.get("ni") or [], raw.get("fcf") or []
    ni_f = (fact(ni[-1]["val"], "SEC (адаптер К2, карточка)", "ФГ %s" % ni[-1]["end"], fc.accns(ni[-1]), unit="USD",
                 note="чистая прибыль за ФГ")
            if ni else refusal("MISSING_INPUT", "нет чистой прибыли за последний ФГ"))
    if not fc.is_ok(F["fcf_latest"]) or not fcf:
        fcf_f = F["fcf_latest"] if not fc.is_ok(F["fcf_latest"]) else refusal("MISSING_INPUT", "нет ряда свободного денежного потока")
    elif ni and fcf[-1]["end"] != ni[-1]["end"]:
        fcf_f = refusal("FY_MISMATCH", "ФГ чистой прибыли (%s) и свободного денежного потока (%s) не совпадают" % (ni[-1]["end"], fcf[-1]["end"]))
    else:
        fcf_f = fact(fcf[-1]["val"], "SEC (адаптер К2, карточка)", "ФГ %s" % fcf[-1]["end"], F["fcf_latest"].get("prov"), unit="USD",
                     note="деньги от основной деятельности минус вложения в основные средства; " + F["fcf_latest"]["basis"])
    return ni_f, fcf_f


def _op_income(out, fy):
    """Операционная прибыль за тот же ФГ (п. 2.5). Нет -- отказ: тогда печатается «проверка на разовые статьи не выполнена»."""
    rows = out.get("operating_income_audit") or out.get("operating_income")
    cur, ref = fc.current(rows, fy, "operating_income")
    if ref:
        return ref
    r = cur[-1]
    return fact(r["val"], "SEC (адаптер К2, карточка)", "ФГ %s" % r["end"], fc.accns(r), unit="USD", note="операционная прибыль за ФГ")


def _quarterlies(src, cik, ni, filed, as_of):
    """п. 2.1: сколько квартальных отчётов (10-Q) подано после годового и не позже дня расчёта. Список документов не получен или
    самого годового отчёта в нём нет (значит, список неполон) -- отказ, а не ноль."""
    if not ni or not filed or not cik:
        return refusal("QUARTERS_UNKNOWN", "нет даты подачи годового отчёта или номера компании")
    try:
        lst = src.listing(cik)
    except Exception as e:
        return refusal("QUARTERS_UNKNOWN", "список документов SEC не получен: %s" % str(e)[:100])
    accn = ni[-1].get("accn")
    if not any(x.get("accession") == accn and x.get("form") == "10-K" for x in lst):
        return refusal("QUARTERS_UNKNOWN", "годового отчёта %s нет в списке документов SEC: список неполон" % accn)
    qs = sorted((x for x in lst if x.get("form") == "10-Q" and filed < str(x.get("filing_date")) <= as_of), key=lambda x: x["filing_date"])
    newer = [x for x in lst if x.get("form") == "10-K" and str(x.get("filing_date")) > filed and str(x.get("filing_date")) <= as_of]
    newer.sort(key=lambda x: str(x["filing_date"]))
    return {"count": len(qs), "accn": [x["accession"] for x in qs], "source": "SEC, список документов", "period": "после %s до %s" % (filed, as_of),
            "newer_annual": {"accn": newer[-1]["accession"], "filed": str(newer[-1]["filing_date"])} if newer else None}


def per_share_adjust(rows, events):
    """Ряд «на акцию» (дивиденд) на сегодняшней базе: сплит после подачи строки делит значение (число акций умножается, на акцию -- делится).
    Строки с недоказуемой базой выбрасываются (не угадываются). -> (ряд, [концы выброшенных])."""
    out, dropped = [], []
    for r in rows or []:
        k, _, why = fc.split_adjust_point(dict(r, val=1.0), events) if events else (1.0, [], None)
        if why:
            dropped.append(r["end"])
        else:
            out.append(dict(r, val=r["val"] / k, orig_val=r["val"]))
    return out, dropped


def _dividends(out, fy, events, extra):
    dps = out.get("dps_audit") or out.get("dps") or []
    paid = out.get("dividends_paid_audit") or out.get("dividends_paid") or []
    row = next((r for r in dps if r["end"] == fy), None)
    paid_fy = next((r for r in paid if r["end"] == fy), None)
    adj, _ = per_share_adjust(dps, events)
    arow = next((r for r in adj if r["end"] == fy), None)
    if row is not None:
        if arow is None:
            d0 = refusal("SPLIT_IN_WINDOW", "дивиденд ФГ %s: база сплита недоказуема (дата подачи внутри окна неопределённости)" % fy)
        else:
            d0 = fact(arow["val"] / extra, "SEC", "ФГ %s" % fy, fc.accns(row), unit="USD/sh", note="дивиденд на акцию из отчётности, в деньгах; тег %s" % row.get("tag"))
    elif paid_fy is not None and paid_fy["val"] > 0:
        d0 = refusal("DIVIDEND_PER_SHARE_UNREAD", "компания платила дивиденды (выплата %s за ФГ %s), но дивиденд на акцию не прочитан: ноль не подставляется" % (paid_fy["val"], fy))
    elif paid_fy is not None or (not dps and not paid):
        d0 = fact(0.0, "SEC", "ФГ %s" % fy, fc.accns(paid_fy) if paid_fy else [], unit="USD/sh",
                  note=("выплата дивидендов за ФГ %s равна нулю" % fy) if paid_fy else ASSUMPTION_TEXT["DIVIDEND_ZERO_NO_FACTS"],
                  origin=None if paid_fy else "assumption")
    else:
        d0 = refusal("DIVIDEND_UNCLEAR", "дивиденды в прошлом были, за последний ФГ %s фактов нет: неясно, платила ли компания" % fy)
    series = adj      # свой пересчёт на сплиты: dps_series адаптера сплит в окне НЕ ловит (NVDA: 0,16 -> 0,016 читалось как спад)
    g = {}
    for n in (3, 5):
        if not series:
            g[n] = refusal("INSUFFICIENT_HISTORY", "нет ряда дивиденда на акцию")
        else:
            f = fc.cagr(series, n, "dps")
            g[n] = fact(f["value"], "SEC", f["basis"], f.get("prov"), unit="ratio") if fc.is_ok(f) else f
    return d0, g[3], g[5]


def _pe_points(eps_pts, rows, as_of, extra):
    """P/E по годам: close на конец ФГ / EPS ФГ, оба на сегодняшней базе акций. Только годы с EPS > 0 и свежей ценой.
    Каждая точка несёт всё, что нужно для проверки: конец ФГ, цену и её дату, коэффициент сплитов после, прибыль на акцию, документ."""
    px = {d: v[0] for d, v in rows.items() if v[0] is not None}
    pts = []
    for k in range(10):
        e = fc.at_offset(eps_pts, k)
        if e is None:
            continue
        d, p = fc._at_or_before(px, e["end"])
        if d is None or (fc._d(e["end"]) - fc._d(d)).days > PE_PRICE_MAX_AGE_DAYS:
            continue
        eps = e["val"] / extra
        if eps > 0:
            cum = _cum_split_after(rows, d, as_of)
            pts.append({"fy_end": e["end"], "price_date": d, "price_close": p, "split_factor_after": cum, "price_adjusted": p / cum,
                        "eps_per_share": eps, "pe": round((p / cum) / eps, 4), "accn": fc.accns(e), "in_5y": k < 5})
    return pts


# ----------------------------------------------------------------------------- вывод

def write_pair(json_path, txt_path, json_text, txt_text):
    """Оба файла или ни одного. Оба уже есть -> FileExistsError (готовый расчёт не перезаписывается). Остался один из двух
    (сорванный прогон) -> повторный запуск его заменяет. Сначала пишутся оба временных файла и лишь потом ставятся на место:
    сбой записи не оставляет ни одного нового файла. -> список заменённых «сирот»."""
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
    except BaseException:       # второй файл не встал на место: первый новый убирается, остаются «оба или ни одного»
        for path in placed:
            if os.path.exists(path):
                os.remove(path)
        for tmp, _ in tmps:
            if os.path.exists(tmp):
                os.remove(tmp)
        raise
    return present


EXIT_HELP = """Коды возврата:
  0  рассчитано: записаны оба файла (.json и .txt), в них ответ и цены покупки
  4  НЕ РАССЧИТАНО (названный отказ): оба файла записаны, в них причина, ответа и цен нет. Это не ошибка запуска
  2  ошибка запуска: нет env TIINGO_TOKEN или SEC_USER_AGENT, либо неверные аргументы (файлы не записаны)
  3  готовая пара файлов уже есть и не перезаписывается (файлы не тронуты)
Файлы пишутся парой: оба или ни одного (временные имена и переименование)."""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter, epilog=EXIT_HELP)
    ap.add_argument("ticker")
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    token = os.environ.get("TIINGO_TOKEN") or ""
    if not token or not (os.environ.get("SEC_USER_AGENT") or "").strip():
        print("ОТКАЗ: нужны env TIINGO_TOKEN и SEC_USER_AGENT; расчёт НЕ записан.", file=sys.stderr)
        return EXIT_NO_ENV
    t = a.ticker.upper()
    try:
        rows, exch = tiingo_rows(t, token, a.as_of), tiingo_exchange(t, token)
    except Exception as e:
        rows, exch = {}, ""
        print("Tiingo недоступен: %s" % e, file=sys.stderr)
    I = gather(t, a.as_of, fc.LiveSource(a.as_of), rows, exch)
    R = compute(I)
    jtext, ttext = render_outputs(R)      # оба текста готовы до записи любого файла
    os.makedirs(a.out_dir, exist_ok=True)
    base = os.path.join(a.out_dir, "%s_%s_valuation" % (t, a.as_of))
    try:
        orphans = write_pair(base + ".json", base + ".txt", jtext, ttext)
    except FileExistsError as e:
        print("ОТКАЗ: %s" % e, file=sys.stderr)
        return EXIT_PAIR_EXISTS
    if orphans:
        print("Заменён остаток сорванного прогона: %s" % ", ".join(orphans), file=sys.stderr)
    print("%s: %s" % (base, ANSWER_RU[R["answer"]]))
    return EXIT_OK if R["status"] == "OK" else EXIT_NOT_COMPUTED


if __name__ == "__main__":
    sys.exit(main())
