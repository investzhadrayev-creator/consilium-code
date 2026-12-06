#!/usr/bin/env python3
"""Расчёт оценки, ответа «покупать / ждать / не покупать» и цен покупки строго по закону
mailbox/DECISION_2026-12-07_VALUATION_RULES_v2.md (п. 0.5 закона: первая задача на код).

    SEC_USER_AGENT="Имя email" TIINGO_TOKEN=... python3 tools/valuation.py TICKER --as-of YYYY-MM-DD --out-dir DIR

Выход: <TICKER>_<as_of>_valuation.json (машинный) и <TICKER>_<as_of>_valuation.txt (блок для человека).

Детерминированно: ИИ не вызывается. Факты -- слой карточки (tools/floor1_card.py: адаптер К2, split-пересчёт, рост выручки,
EPS/FCF), цены -- Tiingo. Математика затухания и дисконтирования -- ivc_lib.ivc (чистая функция старого конвейера, через
tools/dossier.load_ivc): темп, затухание, множитель, поправка на акции, дивиденды, ставка 12 %.
Missing != zero != default: нет входа -> именованный отказ с причиной; при ЛЮБОМ отказе ответа, цен и порогов нет
(частичных оценок «с дыркой» не бывает).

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

LAW_FILE = "mailbox/DECISION_2026-12-07_VALUATION_RULES_v2.md"
HURDLE = 0.12                      # п. 1.1
YEARS = 10                         # п. 1.1
GROWTH_CAP = 0.20                  # п. 1.3
TERMINAL_G = 0.04                  # п. 1.3
PE_CAP = 30                        # п. 1.4
SHARES_MAX = 0.20                  # п. 1.5
LADDER = (Fraction(11, 10), Fraction(12, 10), Fraction(13, 10))   # п. 1.7: оценка / 1,1; 1,2; 1,3
ACTIVE_STEP = Fraction(12, 10)     # п. 1.7: действует 20 %
EXPENSIVE = Fraction(12, 10)       # п. 1.8: +20 %
VERY_EXPENSIVE = Fraction(14, 10)  # п. 1.8: +40 %
PRICE_DAYS = 3900                  # глубина цен: 10 лет + запас
US_EXCHANGES = ("NYSE", "NASDAQ", "NYSE ARCA", "NYSE MKT", "NYSE AMERICAN", "AMEX", "BATS", "CBOE")
NO_CROSS_CHECK = "перекрёстной проверки не было"
SECTION2 = ("Не рассчитано по закону (раздел 2): требуемая доходность 20 % для рисковых бумаг и список рисковых бумаг; "
            "сравнение с VOO; оценка компаний без прибыли; проверка правил на истории")
ANSWER_RU = {"BUY": "Покупать", "WAIT": "Ждать", "DONT_BUY": "Не покупать", "NOT_COMPUTED": "Не рассчитано"}
SHARES_WINDOW = 5                  # п. 5 задачи #556: 5 последних ФГ
SHARES_MIN_YEARS = 3               # меньше 3 лет истории числа акций -> отказ
# числа из отчётности: у каждого обязан быть номер документа SEC (правило 4 CLAUDE.md), кроме явных допущений
REPORT_INPUTS = ("base_per_share", "growth_rate", "exit_multiple", "shares_change", "dividend_per_share", "dividend_growth")
ASSUMPTION_TEXT = {
    "DIVIDEND_GROWTH_ZERO": "Рост дивиденда принят нулевым, потому что истории дивидендов для расчёта роста нет. Это не измерено и занижает оценку.",
    "DIVIDEND_ZERO_NO_FACTS": "Дивиденд принят нулевым, потому что в отчётности нет ни одного факта о дивидендах. Это не измерено: нельзя отличить «не платит» от «данные не прочитаны».",
}
# допущение (число принято за отсутствием данных) разрешено ТОЛЬКО для этих двух входов и ТОЛЬКО с этим кодом (аудит #563, п. 6a);
# для любого другого входа пометка «допущение» не принимается никогда: нет номера документа SEC -- защита не пропускает
ALLOWED_ASSUMPTIONS = {"dividend_per_share": "DIVIDEND_ZERO_NO_FACTS", "dividend_growth": "DIVIDEND_GROWTH_ZERO"}
PE_PRICE_MAX_AGE_DAYS = 5          # ЕДИНСТВЕННЫЙ источник допуска (задача #569; fc.PRICE_FRESH_DAYS для P/E не использовать): сбор, публикация, защита. аудит #563, п. 6c: цена точки P/E -- не позже конца ФГ и не раньше чем за 5 календарных дней до него
EXIT_OK, EXIT_NOT_COMPUTED, EXIT_NO_ENV, EXIT_PAIR_EXISTS = 0, 4, 2, 3
REQUIRED_INPUTS = ("price", "base_per_share", "growth_rate", "exit_multiple", "shares_change", "dividend_per_share",
                   "dividend_growth", "hurdle")


def refusal(code, reason):
    return fc.refusal(code, reason)


def is_ref(x):
    return isinstance(x, dict) and "refused" in x


def fact(value, source, period, accn=None, note=None, unit=None, origin=None):
    """origin: None -- обычный факт; "assumption" -- число принято за отсутствием данных (не измерено, п. 6 задачи #556);
    "derived" -- получено из других фактов (accn -- их документы)."""
    d = {"value": value, "source": source, "period": period, "accn": accn or [], "unit": unit}
    if note:
        d["note"] = note
    if origin:
        d["origin"] = origin
    return d


def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


# ----------------------------------------------------------------------------- правила (чистые функции)

def growth_rate(g3, g5):
    """п. 1.3. g3, g5 -- факт{value} | отказ. -> (g, [пометки], [отказы], детали)."""
    have = [(n, g) for n, g in (("3 года", g3), ("5 лет", g5)) if not is_ref(g) and g is not None and num(g.get("value"))]
    if not have:
        return None, [], [refusal("NO_REVENUE_HISTORY", "нет истории выручки: ни темпа за 3 года, ни за 5 лет")], {}
    notes = []
    if len(have) == 1:
        notes.append("доступен только темп выручки за %s: взят он" % have[0][0])
    raw = min(g["value"] for _, g in have)
    g = min(raw, GROWTH_CAP)
    if raw > GROWTH_CAP:
        notes.append("темп выручки %.1f%% ограничен потолком 20%%" % (raw * 100))
    if g < 0:
        notes.append("выручка падает")
    return g, notes, [], {"raw_min": raw, "capped": g}


def exit_multiple(pe5, pe10):
    """п. 1.4. pe5/pe10 -- списки положительных P/E по годам окна (годы с неположительной прибылью уже исключены).
    Окно годно при >= 3 точек. -> (множитель, [пометки], [отказы], детали)."""
    meds = {}
    for name, pts in (("5 лет", pe5), ("10 лет", pe10)):
        if pts is not None and len(pts) >= 3:
            meds[name] = statistics.median(pts)
    if not meds:
        return None, [], [refusal("PE_HISTORY_SHORT", "мало истории P/E: нет трёх точек ни за 5, ни за 10 лет")], {}
    notes = []
    if len(meds) == 1:
        notes.append("три точки P/E есть только за %s: взята медиана этого окна" % next(iter(meds)))
    m = min(list(meds.values()) + [PE_CAP])
    return m, notes, [], {"medians": meds, "cap": PE_CAP}


def shares_change_check(chg):
    """п. 1.5. chg -- факт{value: среднегодовое изменение} | отказ. -> отказ | None."""
    if is_ref(chg) and chg.get("refused") == "SHARES_HISTORY_SHORT":
        return chg
    if is_ref(chg) or chg is None or not num(chg.get("value")):
        return refusal("NO_SHARES_HISTORY", "нет истории числа акций" + (": " + chg["reason"] if is_ref(chg) else ""))
    if abs(chg["value"]) > SHARES_MAX:
        return refusal("SHARES_IMPLAUSIBLE", "изменение числа акций неправдоподобно: %.1f%% в год (больше 20%%)" % (chg["value"] * 100))
    return None


def dividend_growth(d3, d5, g):
    """п. 1.5. -> (рост, использованные факты). Нет истории -> (0.0, []): это ДОПУЩЕНИЕ (занижает оценку), его
    оформляет compute: origin=assumption + строка в R["assumptions"], а не пометка в заметках."""
    used = [x for x in (d3, d5) if not is_ref(x) and x is not None and num(x.get("value"))]
    if not used:
        return 0.0, []
    return min(min(x["value"] for x in used), g), used


def choose_base(eps, fcfps):
    """п. 1.2. eps, fcfps -- факт{value} | отказ. -> (список ног [(имя, значение)], [пометки], [отказы]).
    Неизвестное (отказ) НЕ считается неположительным."""
    miss = [(n, x) for n, x in (("прибыль на акцию", eps), ("свободный денежный поток на акцию", fcfps))
            if is_ref(x) or x is None or not num(x.get("value"))]
    if miss:
        return [], [], [refusal("BASE_UNKNOWN", "не прочитано: %s (%s); без обеих величин не понять, какая оценка меньше"
                                % (", ".join(n for n, _ in miss), "; ".join(x["reason"] if is_ref(x) else "нет значения" for _, x in miss)))]
    legs = [(n, x["value"]) for n, x in (("eps", eps), ("fcf_per_share", fcfps)) if x["value"] > 0]
    if not legs:
        return [], [], [refusal("NO_EARNINGS", "у компании нет ни прибыли, ни свободного денежного потока")]
    notes = [] if len(legs) == 2 else ["положительна только одна отправная точка (%s): оценка считается от неё" %
                                       ("прибыль на акцию" if legs[0][0] == "eps" else "свободный денежный поток на акцию")]
    return legs, notes, []


def leg_value(ivc, leg, base, g, mult, dil, dps0, dg):
    """Оценка на акцию от одной отправной точки через ivc_lib.ivc. Цена в ivc НЕ участвует в оценке: подставлена 1.0,
    «доходность дивиденда» = дивиденд в деньгах (d0 = price * dy = dps0), поэтому итог от рыночной цены не зависит (п. 1.5)."""
    inp = {"price": 1.0, "growth_rate": g, "future_pe": mult, "hurdle": HURDLE, "discount_rate": HURDLE, "years": YEARS,
           "terminal_growth": min(TERMINAL_G, g), "fade": True, "share_dilution_cagr": dil,
           "dividend_yield": dps0, "dividend_growth": dg}
    inp.update({"eps_normalized": base} if leg == "eps" else {"eps_normalized": None, "levered_fcf_per_share": base})
    r = ivc(inp)
    if "error" in r:
        return None, refusal("IVC_ERROR", r["error"])
    if r["flags"] or r["self_tests"].get("iv_recompute_ok") is not True:
        return None, refusal("IVC_FLAGS", "ivc_lib вернул флаги/сбой самопроверки: %s %s" % (r["flags"], r["self_tests"]))
    return r, None


def decide(price, iv):
    """п. 1.6 (+ активная ступень п. 1.7). Точные дроби: граница -- ровно. -> код ответа."""
    p, v = Fraction(price), Fraction(iv)
    if p <= Fraction(float(v / ACTIVE_STEP)):      # сравнение с ОПУБЛИКОВАННОЙ ценой покупки: цена ровно = цене в отчёте -> «Покупать»
        return "BUY"
    if p <= v:
        return "WAIT"
    return "DONT_BUY"


def ladder(iv):
    """п. 1.7: три цены покупки (оценка / 1,1; 1,2; 1,3). -> {10, 20, 30} -> float."""
    v = Fraction(iv)
    return {"10": float(v / LADDER[0]), "20": float(v / LADDER[1]), "30": float(v / LADDER[2])}


def levels(iv):
    """п. 1.8: «дорого» -- цена выше оценки на 20 % и больше; «очень дорого» -- на 40 % и больше (пороги цены)."""
    v = Fraction(iv)
    return {"expensive": float(v * EXPENSIVE), "very_expensive": float(v * VERY_EXPENSIVE)}


# ----------------------------------------------------------------------------- ядро: все входы -> результат

def compute(I, ivc=None):
    """I -- входы (см. gather). -> dict результата. Любой отказ -> status NOT_COMPUTED, без ответа, цен и порогов."""
    ivc = ivc or dos.load_ivc()
    R = {"ticker": I["ticker"], "as_of": I["as_of"], "law": I["law"], "inputs": {}, "steps": {}, "notes": [], "refusals": [],
         "assumptions": [], "cross_check": NO_CROSS_CHECK}
    ref = R["refusals"]
    notes = R["notes"]
    price = I["price"]
    if I.get("sec_refusal"):         # отчётность не прочитана вовсе: одна причина, а не по отказу на каждый вход
        ref.append(I["sec_refusal"])
        R["inputs"]["price"] = price
        return _finish_refused(R, I)
    # 0.4: валюта
    rc, pc = I.get("report_currency"), I.get("price_currency")
    if is_ref(rc) or is_ref(pc) or rc is None or pc is None:
        ref.append(refusal("CURRENCY_UNKNOWN", "не определена валюта: " + _currency_why(rc, pc)))
    elif rc != pc:
        ref.append(refusal("DIFFERENT_CURRENCIES", "разные валюты: отчётность в %s, цена в %s" % (rc, pc)))
    if is_ref(price):
        ref.append(price)
    elif not num(price.get("value")) or price["value"] <= 0:
        ref.append(refusal("NO_PRICE", "нет положительной цены закрытия"))
    # 1.2
    legs, n, r = choose_base(I["eps"], I["fcf_per_share"])
    notes += n
    ref += r
    # 1.3
    g, n, r, gd = growth_rate(I["rev_cagr_3y"], I["rev_cagr_5y"])
    notes += n
    ref += r
    # 1.4
    mult, n, r, md = exit_multiple(I["pe_5y"], I["pe_10y"])
    notes += n
    ref += r
    # 1.5 акции
    r = shares_change_check(I["shares_change"])
    if r:
        ref.append(r)
    # 1.5 дивиденды
    dps0 = I["dps0"]
    if is_ref(dps0) or dps0 is None or not num(dps0.get("value")):
        ref.append(refusal("NO_DIVIDEND_FACT", "не определён дивиденд на акцию за последний год" +
                           (": " + dps0["reason"] if is_ref(dps0) else "")))
    elif dps0["value"] < 0:
        ref.append(refusal("DIVIDEND_NEGATIVE", "дивиденд на акцию отрицателен: данные не годны"))
    elif dps0["value"] == 0:
        notes.append("дивидендов нет")

    for k, v in (("price", price), ("eps_per_share", I["eps"]), ("fcf_per_share", I["fcf_per_share"]),
                 ("rev_cagr_3y", I["rev_cagr_3y"]), ("rev_cagr_5y", I["rev_cagr_5y"]), ("shares_change", I["shares_change"]),
                 ("dividend_per_share", dps0), ("dividend_growth_3y", I["dps_g3"]), ("dividend_growth_5y", I["dps_g5"])):
        R["inputs"][k] = v
    R["inputs"]["hurdle"] = fact(HURDLE, "закон п. 1.1", "горизонт %d лет" % YEARS)
    R["pe_points"] = {"5y": I["pe_5y"], "10y": I["pe_10y"], "detail": I.get("pe_points"),
                      "price_freshness_days": I.get("pe_price_freshness_days")}
    if ref:
        return _finish_refused(R, I)

    dg, dg_used = dividend_growth(I["dps_g3"], I["dps_g5"], g)
    dil = I["shares_change"]["value"]
    vals = {}
    for leg, base in legs:
        res, bad = leg_value(ivc, leg, base, g, mult, dil, dps0["value"], dg)
        if bad:
            ref.append(bad)
            continue
        vals[leg] = {"base": base, "intrinsic_value": res["intrinsic_value"], "fv10_per_share": res["fv10_per_share"],
                     "eps_terminal": res["eps_terminal"], "eps_terminal_dilution_adj": res["eps_terminal_dilution_adj"]}
    if ref:
        return _finish_refused(R, I)
    leg = min(vals, key=lambda k: vals[k]["intrinsic_value"])
    pick = vals[leg]
    iv = pick["intrinsic_value"]
    pvd = sum(dps0["value"] * (1 + dg) ** (y - 1) / (1 + HURDLE) ** y for y in range(1, YEARS + 1))
    pv_fv = pick["fv10_per_share"] / (1 + HURDLE) ** YEARS
    if abs(iv - (pv_fv + pvd)) > 0.02:       # самопроверка: итог = дисконтированный выход + дисконтированные дивиденды
        ref.append(refusal("SELFTEST_FAILED", "итог %.2f не сходится с суммой %.2f" % (iv, pv_fv + pvd)))
        return _finish_refused(R, I)
    # производные входы несут номера документов SEC тех фактов, из которых получены (правило 4 CLAUDE.md)
    leg_fact = I["eps"] if leg == "eps" else I["fcf_per_share"]
    g_used = [x for x in (I["rev_cagr_3y"], I["rev_cagr_5y"]) if not is_ref(x) and x is not None and num(x.get("value"))]
    R["inputs"]["base_per_share"] = fact(pick["base"], leg_fact.get("source"), leg_fact.get("period"), _accn_union(leg_fact),
                                         note="отправная точка: " + leg, unit=leg_fact.get("unit"), origin="derived")
    R["inputs"]["growth_rate"] = fact(g, "закон п. 1.3 по выручке SEC", "min(3 года, 5 лет), потолок 20 %", _accn_union(*g_used),
                                      note=json.dumps(gd, ensure_ascii=False), origin="derived")
    pe_used = [p for p in (I.get("pe_points") or []) if _in_used_window(p, md["medians"])]
    R["inputs"]["exit_multiple"] = fact(mult, "закон п. 1.4: цена Tiingo / прибыль на акцию SEC", "медианы P/E по годам, предел 30",
                                        _accn_union(*pe_used), note=json.dumps(md, ensure_ascii=False), origin="derived")
    if dg_used:
        R["inputs"]["dividend_growth"] = fact(dg, "закон п. 1.5 по дивиденду SEC", "min(3 года, 5 лет) не выше темпа выручки",
                                              _accn_union(*dg_used), origin="derived")
    else:
        R["inputs"]["dividend_growth"] = fact(dg, "допущение (закон п. 1.5 истории роста не даёт)", "нет истории", note=ASSUMPTION_TEXT["DIVIDEND_GROWTH_ZERO"],
                                              origin="assumption")
        R["assumptions"].append({"code": "DIVIDEND_GROWTH_ZERO", "text": ASSUMPTION_TEXT["DIVIDEND_GROWTH_ZERO"] +
                                 (" На оценку не влияет: дивидендов нет." if dps0["value"] == 0 else "")})
    if dps0.get("origin") == "assumption":
        R["assumptions"].append({"code": "DIVIDEND_ZERO_NO_FACTS", "text": ASSUMPTION_TEXT["DIVIDEND_ZERO_NO_FACTS"]})
    fade = [g if y <= 5 else g + (min(TERMINAL_G, g) - g) * (y - 5) / (YEARS - 5) for y in range(1, YEARS + 1)]
    R["steps"] = {"base_leg": leg, "base_per_share": pick["base"], "growth_by_year": fade, "exit_multiple": mult, "pe_medians": md["medians"],
                  "shares_change_per_year": dil, "eps_year10": pick["eps_terminal"], "eps_year10_share_adj": pick["eps_terminal_dilution_adj"],
                  "fv10_per_share": pick["fv10_per_share"], "pv_exit": pv_fv, "pv_dividends": pvd, "dividends_start": dps0["value"],
                  "dividend_growth": dg, "intrinsic_value": iv, "both_legs": {k: v["intrinsic_value"] for k, v in vals.items()}}
    R["status"] = "OK"
    R["intrinsic_value"] = iv
    R["answer"] = decide(price["value"], iv)
    R["buy_prices"] = ladder(iv)
    R["active_step_pct"] = 20
    R["levels"] = levels(iv)
    R["thresholds"] = {"buy_10": R["buy_prices"]["10"], "buy_20": R["buy_prices"]["20"], "buy_30": R["buy_prices"]["30"],
                       "expensive": R["levels"]["expensive"], "very_expensive": R["levels"]["very_expensive"]}
    R["input_hash"] = _hash(I)
    return guarded(R)       # п. 0.5: защита стоит на самом результате, а значит и на JSON, и на .txt


def _blank(R):
    R["status"] = "NOT_COMPUTED"
    R["answer"] = "NOT_COMPUTED"
    R["intrinsic_value"] = None
    R["buy_prices"] = None
    R["levels"] = None
    R["thresholds"] = None
    R["active_step_pct"] = None
    return R


def _finish_refused(R, I):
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
             R.get("levels") is None and R.get("thresholds") is None and R.get("status") == "NOT_COMPUTED")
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


# ----------------------------------------------------------------------------- защита п. 0.5

def can_publish(R):
    """п. 0.5: можно ли публиковать ответ и цены покупки по машинному выходу. -> (bool, [причины запрета]).
    Можно, только если: указана версия закона (имя и sha256), нет отказов, все входы раздела 1 есть с источником и периодом,
    оценка положительна и согласована с ответом и ценами."""
    why = []
    law = R.get("law") or {}
    if law.get("file") != LAW_FILE or not isinstance(law.get("sha256"), str) or len(law.get("sha256")) != 64:
        why.append("не указана версия закона (имя файла и sha256)")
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
    pe_why = _pe_points_problems(R)
    why += pe_why
    iv = R.get("intrinsic_value")
    if not num(iv) or iv <= 0:
        why.append("нет положительной оценки")
    elif not why:
        p = (inp.get("price") or {}).get("value")
        if R.get("answer") != decide(p, iv) or R.get("buy_prices") != ladder(iv) or R.get("levels") != levels(iv):
            why.append("ответ, цены или уровни не сходятся с оценкой")
    return (not why), why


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

def money(x):
    return "%.2f" % x


def render_outputs(R):
    """-> (json_text, txt_text). Защита стоит на ОБЕИХ поверхностях: оба текста строятся из одного R, прошедшего guarded();
    если текст не собрался (ValueError) -- не записано ничего."""
    R = guarded(R)
    txt = render_text(R)
    return json.dumps(R, ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n", txt


def render_text(R):
    ok, why = can_publish(R)
    L = []
    law = R.get("law") or {}
    law_line = ("Закон: %s (sha256 %s)." % (law["file"], law["sha256"][:12]) if isinstance(law.get("file"), str) and isinstance(law.get("sha256"), str)
                else "Версия закона в расчёте не указана.")
    if not ok:
        L.append("Не рассчитано: %s." % "; ".join(x["reason"] for x in R["refusals"]) if R.get("refusals") else
                 "Не рассчитано: расчёт не прошёл проверку (%s)." % "; ".join(why))
        L.append("Ответа «покупать / ждать / не покупать», цен покупки и порогов цены нет: частичной оценки закон не допускает.")
        L.append("Что нужно, чтобы рассчитать: " + _needs(R))
        L.append("Тикер %s, дата расчёта %s." % (R["ticker"], R["as_of"]))
        L.append(SECTION2 + ".")
        L.append(law_line)
        return "\n".join(L) + "\n"
    S, I = R["steps"], R["inputs"]
    bp, lv = R["buy_prices"], R["levels"]
    price, iv = I["price"]["value"], R["intrinsic_value"]
    base_name = "прибыль на акцию" if S["base_leg"] == "eps" else "свободный денежный поток на акцию"
    both = S["both_legs"]
    L.append("Ответ: %s. %s на %s." % (ANSWER_RU[R["answer"]], R["ticker"], R["as_of"]))
    L.append("Оценка на акцию: %s. Цена закрытия на %s (%s): %s." % (money(iv), I["price"]["period"], I["price"]["source"], money(price)))
    L.append("Цены покупки: с запасом 10%% — %s; 20%% — %s (действует); 30%% — %s." % (money(bp["10"]), money(bp["20"]), money(bp["30"])))
    L.append("Действует запас 20%%: %s." % R["cross_check"])
    L.append("Для бумаг в портфеле: «дорого» от цены %s (на 20%% выше оценки), «очень дорого» от %s (на 40%% выше)." %
             (money(lv["expensive"]), money(lv["very_expensive"])))
    L.append("Отправная точка: %s, потому что %s." % (base_name, "по ней оценка меньше" if len(both) == 2 else "вторая не положительна"))
    L.append("Оценка от прибыли: %s; от денежного потока: %s." % tuple(money(both[k]) if k in both else "не считается"
                                                                       for k in ("eps", "fcf_per_share")))
    L.append("Расчёт по шагам:")
    L.append("1) отправная точка %s за последний год: %s." % (base_name, money(S["base_per_share"])))
    L.append("2) темп роста выручки %.1f%% в год: %s." % (S["growth_by_year"][0] * 100,
             "5 лет без изменения, затем плавно к 4% на десятом году" if S["growth_by_year"][0] > TERMINAL_G else "все 10 лет без изменения"))
    L.append("3) выходной множитель %.1f: меньшее из медиан P/E (%s) и предела 30." % (
        S["exit_multiple"], ", ".join("за %s %.1f" % kv for kv in S["pe_medians"].items())))
    L.append("4) число акций меняется на %.2f%% в год." % (S["shares_change_per_year"] * 100))
    L.append("5) прибыль десятого года на акцию с учётом числа акций: %s; с множителем: %s." % (money(S["eps_year10_share_adj"]), money(S["fv10_per_share"])))
    L.append("6) дивиденды за 10 лет, приведённые к сегодняшнему дню: %s (старт %s на акцию, рост %.1f%%)." %
             (money(S["pv_dividends"]), money(S["dividends_start"]), S["dividend_growth"] * 100))
    L.append("7) итог: выход %s приведён по 12%% в год плюс дивиденды %s = %s." % (money(S["pv_exit"]), money(S["pv_dividends"]), money(iv)))
    if R["notes"]:
        L.append("Пометки: " + "; ".join(R["notes"]) + ".")
    if R.get("assumptions"):
        L.append("Допущения (не измерены): " + " ".join(a["text"] for a in R["assumptions"]))
    L.append(SECTION2 + ".")
    L.append(law_line)
    if len(L) > 25:
        raise ValueError("блок для человека длиннее 25 строк: %d" % len(L))
    return "\n".join(L) + "\n"


def _needs(R):
    codes = {x["refused"] for x in R.get("refusals") or []}
    need = {"NO_EARNINGS": "компания должна показать положительную прибыль или свободный денежный поток (оценка компаний без прибыли в законе не определена)",
            "DIFFERENT_CURRENCIES": "решение по иностранным компаниям (валюты отчётности и цены совпадают только у американских)",
            "PE_HISTORY_SHORT": "три годовых точки P/E хотя бы в одном окне (нужна история цен и прибыли)",
            "NO_REVENUE_HISTORY": "история выручки за 3 или 5 лет",
            "NO_SHARES_HISTORY": "история числа акций", "SHARES_IMPLAUSIBLE": "проверка данных о числе акций",
            "BASE_UNKNOWN": "чтобы источник отдал прибыль и денежный поток на акцию"}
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
    with open(os.path.join(ROOT, LAW_FILE), "rb") as fh:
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
    names = ("eps", "fcf_per_share", "rev_cagr_3y", "rev_cagr_5y", "shares_change", "dps0", "dps_g3", "dps_g5")
    if bad:
        for k in names:
            I[k] = bad
        I.update(report_currency=bad, pe_5y=None, pe_10y=None, sec_refusal=bad)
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
    if fc.is_ok(F["fcf_latest"]) and shares and raw.get("fcf") and raw["fcf"][-1]["end"] == shares[-1]["end"]:
        sh = shares[-1]["val"]
        I["fcf_per_share"] = fact(F["fcf_latest"]["value"] / sh / extra, "SEC (адаптер К2, карточка)", "ФГ %s" % shares[-1]["end"],
                                  F["fcf_latest"].get("prov"), note="(OCF - capex) / разводнённые акции; " + F["fcf_latest"]["basis"], unit="USD/sh")
    else:
        I["fcf_per_share"] = F["fcf_latest"] if not fc.is_ok(F["fcf_latest"]) else refusal("MISSING_INPUT", "нет акций последнего ФГ для FCF на акцию")
    for k in ("rev_cagr_3y", "rev_cagr_5y"):
        f = F[k]
        I[k] = fact(f["value"], "SEC (адаптер К2, карточка)", f["basis"], f.get("prov"), unit="ratio") if fc.is_ok(f) else f
    # изменение числа акций (п. 1.5): среднегодовое, split-очищенное; окно -- 5 последних ФГ, при меньшей истории самое длинное >= 3 лет
    I["shares_change"] = _shares_change(shares, out, F)
    units = {r.get("unit") for k in ("revenue", "net_income") for r in ((out.get(k + "_audit") or out.get(k) or [])[-1:])}
    I["report_currency"] = (units.pop() if len(units) == 1 else refusal("CURRENCY_UNKNOWN", "единицы отчётности не определены или различаются: %s" % sorted(map(str, units))))
    I["dps0"], I["dps_g3"], I["dps_g5"] = _dividends(out, fy, events, extra)
    pts = _pe_points(eps_pts, rows, as_of, extra)
    I["pe_points"] = pts
    I["pe_price_freshness_days"] = PE_PRICE_MAX_AGE_DAYS
    I["pe_5y"], I["pe_10y"] = [p["pe"] for p in pts if p["in_5y"]], [p["pe"] for p in pts]
    return I


def _shares_change(shares, out, F):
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
    return refusal("SHARES_HISTORY_SHORT", "мало истории числа акций: нужно не меньше %d финансовых лет, есть меньше" % SHARES_MIN_YEARS)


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
