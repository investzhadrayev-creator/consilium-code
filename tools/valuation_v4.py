#!/usr/bin/env python3
"""Чистые правила оценки по закону mailbox/DECISION_2026-12-08_VALUATION_RULES_v4.md (редакция 4, опытная).

Чистые функции (без сети, без ввода-вывода) на каждый пункт закона по разделам 1–5. Сбор входов -- valuation_gather.py,
расчёт, вывод и защита публикации -- valuation.py, место в списке -- valuation_rank.py.

Принцип проекта: неизвестное -- именованный отказ {"refused": код, "reason": причина}, а не правдоподобная подстановка.
Исключения из п. 0.8 названы в законе и помечаются флагом рядом с числом.
"""
import hashlib
import os
import statistics
from fractions import Fraction

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ----------------------------------------------------------------------------- постоянные (п. 0.12 -- точные, не округлённые)
HURDLE_A = Fraction(12, 100)
YEARS = 10
T_A = 1.12 ** 10                       # ≈ 3,106
A_A = (1 - 1 / T_A) / 0.12             # ≈ 5,65
C_A = 15 / T_A                         # ≈ 4,83
T_B = 1.2 ** 10                        # ≈ 6,192
EXIT_MULT = 15
GROWTH_CAP_A = Fraction(15, 100)       # п. 2.5
GROWTH_CAP_B = Fraction(25, 100)       # п. 4.10
MARGIN_OF_SAFETY = Fraction(13, 10)    # п. 2.8
E1_TO_E3 = Fraction(3, 2)              # п. 2.2 (а)
CASH_HALF = Fraction(1, 2)             # пп. 2.2 (б), 2.3
EXPENSIVE = Fraction(12, 10)           # п. 2.10
ONE_OFF_RATIO = Fraction(13, 10)       # п. 3.5
STALE_DAYS = 300                       # п. 3.4
SUBTYPE_REV_SHARE = Fraction(5, 100)   # п. 4.4
RISK_LIFE_YEARS = 2                    # п. 4.11
RISK_DILUTION = Fraction(15, 100)      # п. 4.11
RANK_MAX_AGE_DAYS = 30                 # толкование архитектора к п. 3.7; п. 2.13
FIN_SIC = tuple(range(6000, 6500)) + tuple(range(6700, 6800))   # п. 1.5
MARGINS_TABLE = (Fraction(10, 100), Fraction(15, 100), Fraction(20, 100), Fraction(30, 100))   # п. 5.2

LINE_P39 = "Правила не проверены на истории. Ответ верен только при выполнении записанных допущений"
LINE_P39B = "Система не оценивает защищённость бизнеса от конкурентов, руководство и сроки погашения долга — это решение за вами"
LINE_B_PERMANENT = (
    "Компания без устойчивой прибыли. Цену покупки для неё система не называет",
    "Капитализация посчитана приближённо, по числу акций последнего годового отчёта: от неё зависят подтип, размывание и требуемая выручка",
    "Вложение в такую бумагу может быть потеряно полностью. Размер позиции выбирайте так, чтобы полная потеря не меняла ваш портфель заметно",
    LINE_P39,
)
STALE_LINE = "данным почти год: скоро выйдет новый годовой отчёт, оценка может устареть"
ONE_OFF_WARNING = "чистая прибыль намного больше операционной — в ней могут быть разовые статьи"
ONE_OFF_LOSS = "чистая прибыль есть при операционном убытке — она получена не основной деятельностью"
ONE_OFF_NOT_DONE = "проверка на разовые статьи не выполнена: операционная прибыль не прочитана"
NO_RANK_LINE = "место в списке: не посчитано (нет данных по списку)"
LAW_V4_FILE = "mailbox/DECISION_2026-12-08_VALUATION_RULES_v4.md"

# ----------------------------------------------------------------------------- дополнение 1 (замок по файлу) и пометки чтения Денег и Долга
ADDENDUM1_FILE = "mailbox/DECISION_2026-12-08_VALUATION_RULES_v4_ADDENDUM_1.md"
ADDENDUM1_OFF_LINE = ("дополнение 1 к правилам оценки не принято: файла %s в репозитории нет; Деньги и Долг читаются по прежним правилам"
                      % ADDENDUM1_FILE)
ADDENDUM1_ON_LINE = "дополнение 1 к правилам оценки принято: Деньги и Долг читаются по дополнению"
CASH_BASIS = "cash_only_no_short_term_line"          # п. 1.2 дополнения
CASH_NOTE = "строка краткосрочных вложений среди стандартных показателей отчёта не найдена: взяты только денежные средства, с запасом"   # п. 1.2
CASH_RISK_NOTE = "деньги взяты с запасом: строка краткосрочных вложений не найдена"                                                      # п. 1.4
DEBT_COMBINED_BASIS = "combined_total_before_discount_and_issue_costs"
DEBT_NOTE_CURRENT_ONLY = "найдена только текущая часть долга: взяты все обязательства, с запасом"                                      # п. 2.1
DEBT_NOTE_NO_LINES = "строк долга нет: взяты все обязательства, с запасом"                                                              # п. 0.11 закона
DEBT_NOTE_BEFORE_DISCOUNT = "долг взят по общей строке до вычета дисконта: может быть немного выше балансового"                        # п. 2.2
CAVEAT_33 = ("Ответ «высокий риск» с такой пометкой означает «обратное не подтверждено отчётностью, которую читает система», "
             "а не «у компании большой долг»")                                                                                           # п. 3.3
RESERVE_PLACE = "место посчитано с запасом"                                                                                              # п. 3.0


def refusal(code, reason):
    return {"refused": code, "reason": reason}


def is_ref(x):
    return isinstance(x, dict) and "refused" in x


def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _F(x):
    return Fraction(repr(float(x)))


def cents(x):
    """п. 0.13: до цента, половина вверх (по кратчайшей десятичной записи). -> float."""
    n = (_F(x) * 100 + Fraction(1, 2)).__floor__()
    return float(Fraction(n, 100))


# ----------------------------------------------------------------------------- п. 0.4, 0.10: на акцию, годы и темпы

def per_share(total, diluted_shares, split_factors_after=()):
    """п. 0.4: величина / (разводнённое число акций × произведение сплитов после конца года). Нет входа -> None (не ноль)."""
    if not num(total) or not num(diluted_shares) or diluted_shares <= 0:
        return None
    k = 1.0
    for f in split_factors_after:
        k *= f
    return total / (diluted_shares * k)


def growth_k(v_t, v_tk, k):
    """п. 0.10: (V(T)/V(T−K))^(1/K) − 1; обе величины положительны, иначе None («не определён»)."""
    if not num(v_t) or not num(v_tk) or v_t <= 0 or v_tk <= 0:
        return None
    return (v_t / v_tk) ** (1.0 / k) - 1


# ----------------------------------------------------------------------------- раздел 1: выбор движка

ABSENT = "ABSENT"   # годового отчёта за этот год нет вовсе (отличается от None: отчёт есть, а прибыль не прочитана)


def select_engine(sic, has_10k, eps3):
    """пп. 1.2–1.5. eps3 = [E(T), E(T−1), E(T−2)]: число | None (отчёт есть, прибыль не прочитана) | ABSENT (отчёта нет).
    -> "A" | "B" | отказ."""
    if sic is None:
        return refusal("SIC_UNKNOWN", "не рассчитано: отрасль не определена")                                  # п. 1.5
    if not has_10k:
        return refusal("NO_10K", "не рассчитано: нет годового отчёта по форме 10-K; отдельные правила не приняты (раздел 6)")
    if sic in FIN_SIC:
        return refusal("FINANCIAL", "не рассчитано: финансовая компания (код SIC %s); отдельные правила не приняты (раздел 6)" % sic)
    eps3 = list(eps3) + [ABSENT] * (3 - len(eps3))
    e1 = eps3[0]
    if not num(e1):                                                                                           # п. 1.4
        return refusal("EARNINGS_UNREAD", "не рассчитано: прибыль не прочитана")
    if any(x is None for x in eps3[1:]):
        return refusal("EARNINGS_UNREAD", "не рассчитано: прибыль не прочитана (отчёт за год есть, прибыли в нём нет)")
    known = [x for x in eps3 if num(x)]
    if any(x <= 0 for x in known):
        return "B"                                                                                            # убыток в любом из лет
    if len(known) == 3:
        return "A"
    return refusal("HISTORY_SHORT", "не рассчитано: мало истории прибыли")                                    # <3 лет и E1 > 0


# ----------------------------------------------------------------------------- раздел 2: движок А

def one_off_check(ni, opi):
    """п. 3.5 (общие величины последнего года). -> {"status": warning|loss|ok|not_checked, "line", "fires_base"}.
    Операционная прибыль не прочитана -> условие п. 2.2(в) считается сработавшим."""
    if not num(ni) or not num(opi):
        return {"status": "not_checked", "line": ONE_OFF_NOT_DONE, "fires_base": True}
    if opi > 0 and _F(ni) > ONE_OFF_RATIO * _F(opi):
        return {"status": "warning", "line": ONE_OFF_WARNING, "fires_base": True}
    if opi <= 0 and ni > 0:
        return {"status": "loss", "line": ONE_OFF_LOSS, "fires_base": True}
    return {"status": "ok", "line": None, "fires_base": False}


def base_e0(e1, e3, fcf_t, ni_t, one_off):
    """п. 2.2. -> (E0, [названные условия словами]). Условия (а), (б), (в) -- строгие неравенства; нет входа -> отказ."""
    if not num(e1) or not num(e3):
        return refusal("BASE_UNREAD", "не рассчитано: нет прибыли на акцию за последний год или средней за три года"), []
    if not num(fcf_t) or not num(ni_t):
        return refusal("FCF_UNDEFINED", "не рассчитано: денежный поток не определён"), []
    why = []
    if _F(e1) > E1_TO_E3 * _F(e3):
        why.append("прибыль на акцию последнего года больше средней за три года более чем в 1,5 раза")
    if _F(fcf_t) < CASH_HALF * _F(ni_t):
        why.append("свободный денежный поток последнего года меньше половины чистой прибыли")
    if one_off.get("fires_base"):
        why.append("предупреждение о разовых статьях: " + (one_off.get("line") or ""))
    return (min(e1, e3) if why else e1), why


def free_cash_flow(ocf, capex):
    """п. 0.11: ОДП − вложения (вложения -- положительный отток). Не прочитано -> None («не определён»), не ноль."""
    if not num(ocf) or not num(capex):
        return None
    return ocf - abs(capex)


def cash_check(ni3, ocf3, capex3):
    """п. 2.3. Три года [T, T−1, T−2]. -> (None | отказ, таблица по годам). Ровно половина -- проходит."""
    rows = []
    for ni, ocf, cx in zip(ni3, ocf3, capex3):
        rows.append({"net_income": ni, "ocf": ocf, "capex": cx, "fcf": free_cash_flow(ocf, cx)})
    if len(rows) < 3 or any(not num(r["fcf"]) or not num(r["net_income"]) for r in rows):
        return refusal("FCF_UNDEFINED", "не рассчитано: денежный поток не определён"), rows
    s_f = sum(_F(r["fcf"]) for r in rows)
    s_n = sum(_F(r["net_income"]) for r in rows)
    if s_f < CASH_HALF * s_n:
        return refusal("CASH_NOT_CONFIRMED", "не рассчитано: прибыль за 3 года не подтверждена деньгами"), rows
    return None, rows


def growth_g(eps_g5, eps_g3, rev_g5, rev_g3):
    """п. 2.5. Каждый аргумент -- темп или None (не определён). -> dict | отказ.
    g = наименьший из определённых; не выше 15 %; отрицательный -> 0 (исключение из п. 0.8, флаг negative)."""
    rev = [x for x in (rev_g5, rev_g3) if num(x)]
    if not rev:
        return refusal("NO_GROWTH_HISTORY", "не рассчитано: нет истории роста")
    eps = [x for x in (eps_g5, eps_g3) if num(x)]
    allr = rev + eps
    lo = min(allr)
    out = {"all": allr, "raw_min": lo, "revenue_only": not eps, "negative": lo < 0, "capped": False}
    if lo < 0:
        out["g"] = 0.0
        out["line"] = ("прибыль или выручка на акцию сокращаются: рост принят нулевым, оценка может быть завышена (фактический темп %s %% в год)"
                       % ("%.1f" % (lo * 100)).replace(".", ",").replace("-", "−"))
        return out
    if _F(lo) > GROWTH_CAP_A:
        out["g"], out["capped"] = float(GROWTH_CAP_A), True
    else:
        out["g"] = lo
    out["line"] = "рост взят только по выручке" if out["revenue_only"] else None
    return out


def dividend_d(paid_ps, declared_ps_adj, fcf_ps):
    """п. 2.6. paid_ps -- сумма выплаченных / акции по п. 0.4; declared_ps_adj -- объявленный, уже делённый на сплиты; fcf_ps -- поток года T на акцию.
    -> (D, пометка | None). Нет ни выплаты, ни объявленного -> D = 0 с пометкой (исключение из п. 0.8)."""
    div = paid_ps if num(paid_ps) else declared_ps_adj if num(declared_ps_adj) else None
    if div is None:
        return 0.0, "дивиденд не прочитан или не выплачивался: в оценку не включён"
    if not num(fcf_ps):
        return refusal("FCF_UNDEFINED", "не рассчитано: денежный поток не определён"), None
    return max(0.0, min(div, fcf_ps)), None


def v1(e0):
    """п. 2.4."""
    return e0 / float(HURDLE_A)


def v2(e0, g, d):
    """п. 2.7: E0 × (1+g)^10 × 15 / T_A + D × A_A."""
    return e0 * (1 + g) ** YEARS * EXIT_MULT / T_A + d * A_A


def valuation(v1_, v2_):
    """п. 2.8. -> (V, цена покупки), оба до цента; V -- большее из V1 и V2."""
    v = cents(max(v1_, v2_))
    return v, cents(_F(v) / MARGIN_OF_SAFETY)


def implied_growth(price, d, e0):
    """п. 3.2: ((цена − D × A_A) / (E0 × C_A))^(1/10) − 1; скобка не положительна -> строка «рост не требуется»."""
    inner = (price - d * A_A) / (e0 * C_A)
    if inner <= 0:
        return None, "рост не требуется: цену оправдывают одни дивиденды"
    return inner ** (1.0 / YEARS) - 1, None


def strict_ruler(eps5, fcf5):
    """п. 3.3: меньшее из средней за 5 лет прибыли на акцию и среднего за 5 лет потока на акцию, / 0,12."""
    if len(eps5) < 5 or len(fcf5) < 5 or any(not num(x) for x in list(eps5[:5]) + list(fcf5[:5])):
        return None, "не определено"
    m = min(sum(eps5[:5]) / 5, sum(fcf5[:5]) / 5)
    if m <= 0:
        return None, "не определено"
    return m / float(HURDLE_A), "стоимость без роста по средней прибыли, подтверждённой деньгами"


def answer_a(price, v, buy, v1_, g_negative, debt_warning, debt_undefined, one_off_line=None, marks=None):
    """п. 2.9 (после проверок «не рассчитано»). Сравнение -- с округлёнными числами (п. 0.13). -> {"answer", "lines"}.
    Отрицательный рост делает «покупать» невозможным."""
    p, vv, bb, vv1 = _F(cents(price)), _F(cents(v)), _F(cents(buy)), _F(cents(v1_))
    lines = []
    if p <= bb and not g_negative:
        ans = "BUY"
    elif p <= bb:
        ans = "WAIT"
    elif p <= vv:
        ans = "WAIT"
    else:
        ans = "DONT_BUY"
    if one_off_line:
        lines.append(one_off_line)                         # предупреждение п. 3.5 -- первой строкой после ответа
    if ans == "BUY" and p <= vv1:
        lines.append("цена не выше стоимости без роста: за рост вы не платите")
    if p <= bb and g_negative:
        lines.append("цена ниже цены покупки, но прибыль или выручка на акцию сокращаются: расчёт верен, только если падение прекратится")
    if ans == "BUY":
        if debt_warning:
            lines.append(with_marks("внимание: высокий долг, в расчётной цене он не вычтен", marks))      # п. 2.3: оговорки к «Покупать»
        if debt_undefined:
            lines.append("внимание: долг не определён")
    lines.append("Ответ относится только к новой покупке и не является указанием продавать")
    return {"answer": ans, "lines": lines}


def portfolio_line_a(price, v):
    """п. 2.10: на сколько % цена выше/ниже оценки; «дорого» при +20 % и больше."""
    p, vv = _F(cents(price)), _F(cents(v))
    diff = float(p / vv - 1)
    return {"diff": diff, "expensive": p >= vv * EXPENSIVE}


def recalc_allowed(engine, valuation_age_days, new_filings_since, split_since, filings_list_ok):
    """п. 2.13: пересчёт на новую цену -- только движок А и только при всех условиях. Движок Б -- всегда отказ."""
    if engine == "B":
        return refusal("NEED_NEW_CALC", "нужен новый расчёт: результат движка Б зависит от цены (пп. 4.7, 4.9)")
    if engine != "A":
        return refusal("NEED_NEW_CALC", "нужен новый расчёт: движок не определён")
    if not filings_list_ok:
        return refusal("NEED_NEW_CALC", "нужен новый расчёт: список документов SEC получить не удалось")
    if not num(valuation_age_days) or valuation_age_days > RANK_MAX_AGE_DAYS:
        return refusal("NEED_NEW_CALC", "нужен новый расчёт: оценке больше 30 дней")
    if new_filings_since:
        return refusal("NEED_NEW_CALC", "нужен новый расчёт: после оценки поданы новые документы отчётности")
    if split_since:
        return refusal("NEED_NEW_CALC", "нужен новый расчёт: после оценки был сплит акций")
    return None


# ----------------------------------------------------------------------------- раздел 3: справка

def data_age(days):
    """п. 3.4 (возраст по дням до дня расчёта). -> {"days", "stale", "line"}."""
    if not num(days) or days < 0:
        return {"days": None, "stale": None, "line": "возраст данных определить не удалось"}
    return {"days": days, "stale": days > STALE_DAYS, "line": STALE_LINE if days > STALE_DAYS else None}


def _undef(why):
    return {"value": None, "why": why}


def k1_roic(op, assets, cur_liab):
    """К1: операционная прибыль / (все активы − краткосрочные обязательства) по годам (новейший первым), медиана."""
    rows, used = [], []
    for o, a, c in zip(op[:5], assets[:5], cur_liab[:5]):
        if not (num(o) and num(a) and num(c)):
            rows.append(_undef("вход не прочитан"))
        elif a - c <= 0:
            rows.append(_undef("знаменатель не положителен"))
        else:
            r = o / (a - c)
            rows.append({"value": r})
            used.append(r)
    if len(used) < 3:
        return {"rows": rows, "median": None, "why": "не определено: мало истории"}
    return {"rows": rows, "median": statistics.median(used), "years": len(used)}


def k2_gross_profit_to_assets(rev, cogs, assets):
    """К2: (выручка − себестоимость) / все активы; последний год и медиана за 5 лет."""
    rows, used = [], []
    for r, c, a in zip(rev[:5], cogs[:5], assets[:5]):
        if not (num(r) and num(c) and num(a)):
            rows.append(_undef("вход не прочитан"))
        elif a <= 0:
            rows.append(_undef("знаменатель не положителен"))
        else:
            v = (r - c) / a
            rows.append({"value": v})
            used.append(v)
    last = rows[0] if rows else _undef("нет данных")
    if len(used) < 3:
        return {"rows": rows, "last": last, "median": None, "why": "не определено: мало истории"}
    return {"rows": rows, "last": last, "median": statistics.median(used), "years": len(used)}


def k3_operating_margin(op, rev):
    """К3: операционная маржа по годам: наименьшая, наибольшая, число лет с операционным убытком."""
    vals, losses = [], 0
    for o, r in zip(op[:5], rev[:5]):
        if num(o) and num(r) and r > 0:
            vals.append(o / r)
            losses += 1 if o < 0 else 0
    if len(vals) < 3:
        return {"min": None, "max": None, "loss_years": None, "why": "не определено: мало истории"}
    return {"min": min(vals), "max": max(vals), "loss_years": losses, "years": len(vals), "warn_loss": losses > 0}


def k4_cash_share(fcf3, ni3):
    """К4: сумма потока за 3 года / сумма чистой прибыли за 3 года; прибыль не положительна -> не определено."""
    if len(fcf3) < 3 or len(ni3) < 3 or any(not num(x) for x in list(fcf3[:3]) + list(ni3[:3])):
        return {"value": None, "why": "не определено: вход не прочитан"}
    s = sum(ni3[:3])
    if s <= 0:
        return {"value": None, "why": "не определено: сумма прибыли не положительна"}
    return {"value": sum(fcf3[:3]) / s}


def _years_ru(y):
    """«4,5 года» / «12,0 года»: дробное число лет -- родительный падеж единственного числа."""
    return ("%.1f года" % y).replace(".", ",")


def k5_debt(debt, cash, fcf3, marks=None):
    """К5: долг (+ пометки Денег и Долга рядом, п. 1.4). Предупреждение -- больше 5 лет или «поток не покрывает долг»."""
    r = _k5_core(debt, cash, fcf3)
    r["marks"] = mark_texts(marks)
    return r


def _k5_core(debt, cash, fcf3):
    if not num(debt):
        return {"text": "долг не определён", "warn": False, "years": None, "undefined": True}
    if not num(cash):
        return {"text": "не определено: Деньги не прочитаны", "warn": False, "years": None, "cash_unread": True}
    if debt <= cash:
        return {"text": "чистого долга нет", "warn": False, "years": None}
    if len(fcf3) < 3 or not all(num(x) for x in fcf3[:3]):
        return {"text": "не определено: свободный денежный поток за 3 года не прочитан", "warn": False, "years": None, "flow_unread": True}
    if len(fcf3) >= 3 and all(num(x) for x in fcf3[:3]):
        avg = sum(fcf3[:3]) / 3
        if avg > 0:
            y = (debt - cash) / avg
            return {"text": "чистый долг покрывается потоком за %s" % _years_ru(y), "years": y, "warn": y > 5,
                    "warn_text": "чистый долг покрывается потоком за %s — дольше 5 лет" % _years_ru(y)}
    return {"text": "поток не покрывает долг: свободный денежный поток не положителен", "warn": True, "years": None,
            "warn_text": "свободный денежный поток не положителен — долг им не покрывается"}


K6_WARNING = "рост числа акций за 5 лет положителен"


def k6_dilution(shares):
    """К6: S(T)/S(T−1) − 1 и рост за 5 лет по п. 0.10 (число акций на единой базе после сплитов, новейший первым)."""
    last = (shares[0] / shares[1] - 1) if len(shares) > 1 and num(shares[0]) and num(shares[1]) and shares[1] > 0 else None
    g5 = growth_k(shares[0], shares[5], 5) if len(shares) > 5 else None
    return {"last_year": last, "g5": g5, "warn": bool(g5 is not None and g5 > 0)}


def quality_panel(op, rev, cogs, assets, cur_liab, ni3, fcf3, debt, cash, shares, marks=None):
    """п. 3.6: К1–К6 с предупреждениями словами. Оценки одним словом нет (п. 7.5)."""
    P = {"K1": k1_roic(op, assets, cur_liab), "K2": k2_gross_profit_to_assets(rev, cogs, assets),
         "K3": k3_operating_margin(op, rev), "K4": k4_cash_share(fcf3, ni3), "K5": k5_debt(debt, cash, fcf3, marks),
         "K6": k6_dilution(shares)}
    w = []
    if P["K3"].get("warn_loss"):
        w.append("был операционный убыток хотя бы в одном из лет")
    if P["K6"]["warn"]:
        w.append(K6_WARNING)
    if P["K5"]["warn"]:
        w.append(P["K5"]["warn_text"])
    P["warnings"] = w
    P["verdict_word"] = None          # п. 3.6/7.5: оценка качества словом не выставляется
    return P


def shares_stop_excluded_reason(stop):
    """Причина «не вошла» для расчёта, остановленного проверкой числа акций (п. 1.5): текст отказа без «не рассчитано: »."""
    p = "не рассчитано: "
    return "не вошла: " + (stop[len(p):] if stop.startswith(p) else stop)


def rank_list(records, as_of=None):
    """п. 3.7. records: dict(ticker, op_income, market_cap, debt, cash, k1[, calc_date ISO]). as_of -- ISO-дата для проверки возраста 30 дней.
    -> {"ranked": [{ticker, place, earn_yield, k1, places}], "excluded": [{ticker, reason}], "M"}.
    Места по каждому показателю: 1 -- лучшая, равные -- одинаковое место с пропуском следующих; итог по сумме мест,
    при равенстве -- по доходности прибыли, затем по тикеру."""
    import datetime as dt
    ok, excl = [], []
    for r in records:
        t = r.get("ticker")
        if as_of and r.get("calc_date"):
            try:
                age = (dt.date.fromisoformat(as_of) - dt.date.fromisoformat(r["calc_date"])).days
            except ValueError:
                age = None
            if age is None or age > RANK_MAX_AGE_DAYS:
                excl.append({"ticker": t, "reason": "не вошла: расчёт устарел"})
                continue
        elif as_of:
            excl.append({"ticker": t, "reason": "не вошла: дата расчёта неизвестна"})
            continue
        if r.get("shares_check_stop"):                     # дополнение 2, п. 1.5: расчёт остановлен проверкой числа акций -- места нет, причина названа
            excl.append({"ticker": t, "reason": shares_stop_excluded_reason(r["shares_check_stop"])})
            continue
        vals = [r.get(k) for k in ("op_income", "market_cap", "debt", "cash", "k1")]
        if not all(num(x) for x in vals):
            excl.append({"ticker": t, "reason": "не вошла: показатель не определён"})
            continue
        den = r["market_cap"] + r["debt"] - r["cash"]
        if den <= 0:
            excl.append({"ticker": t, "reason": "не вошла: знаменатель доходности прибыли не положителен"})
            continue
        ey = r["op_income"] / den
        if ey <= 0 or r["k1"] <= 0:
            excl.append({"ticker": t, "reason": "не вошла: показатель не положителен"})
            continue
        ok.append({"ticker": t, "earn_yield": ey, "k1": r["k1"], "marks": list(r["marks"] or []) if "marks" in r and r["marks"] is not None else None})    # нет поля -- None: «пометки не определены», не «пометок нет»

    def places(key):
        vs = sorted((x[key] for x in ok), reverse=True)
        return {x["ticker"]: 1 + sum(1 for v in vs if v > x[key]) for x in ok}
    pe, pk = places("earn_yield"), places("k1")
    for x in ok:
        x["places"] = (pe[x["ticker"]], pk[x["ticker"]])
        x["sum"] = pe[x["ticker"]] + pk[x["ticker"]]
    ok.sort(key=lambda x: (x["sum"], -x["earn_yield"], x["ticker"]))
    for i, x in enumerate(ok):
        x["place"] = i + 1
    return {"ranked": ok, "excluded": excl, "M": len(ok)}


def place_line(ranking, ticker, fy):
    """п. 3.7: строка места; нет данных по списку -> NO_RANK_LINE."""
    if not isinstance(ranking, dict):
        return NO_RANK_LINE
    me = next((x for x in ranking["ranked"] if x["ticker"] == ticker), None)
    if me is None:
        why = next((x["reason"] for x in ranking["excluded"] if x["ticker"] == ticker), "компании нет в списке")
        return "место в списке: не посчитано (%s)" % why
    line = ("место %d из %d в списке по сочетанию отдачи на капитал и цены (доходность прибыли %s %%, отдача на капитал %s %%); "
            "не вошло в упорядочивание: %d; прибыль — за год %s, цена — на день расчёта"
            % (me["place"], ranking["M"], ("%.1f" % (me["earn_yield"] * 100)).replace(".", ","), ("%.1f" % (me["k1"] * 100)).replace(".", ","),
               len(ranking["excluded"]), fy if fy else "не определён"))
    return line + reserve_suffix(me.get("marks"))


MARKS_UNDEFINED = "пометки не определены: расчёт старого вида"


def reserve_suffix(marks):
    """п. 3.0: рядом с местом компании с пометкой -- «место посчитано с запасом» и причина (все пометки)."""
    t = mark_texts(marks)
    return "; %s: %s" % (RESERVE_PLACE, "; ".join(t)) if t else ""


# ----------------------------------------------------------------------------- раздел 4: движок Б

def subtype(rev3, market_cap):
    """п. 4.4. rev3 = [R(T), R(T−1), R(T−2)] (None -- нет). -> "WITH_REVENUE" | "LOW_REVENUE" | отказ."""
    if not rev3 or not num(rev3[0]):
        return refusal("REVENUE_UNREAD", "не рассчитано: выручка не прочитана")
    if not num(market_cap) or market_cap <= 0:
        return refusal("NO_MARKET_CAP", "не рассчитано: капитализация не определена")
    pos3 = len(rev3) >= 3 and all(num(x) and x > 0 for x in rev3[:3])
    if pos3 and _F(rev3[0]) >= SUBTYPE_REV_SHARE * _F(market_cap):
        return "WITH_REVENUE"
    return "LOW_REVENUE"


def net_cash_per_share(cash, debt, s0):
    """п. 4.5: (Деньги − Долг) / S0; Долг не определён -> «не определено»."""
    if not num(cash) or not num(debt) or not num(s0) or s0 <= 0:
        return None
    return (cash - debt) / s0


def burn(ocf3, capex3, cash):
    """п. 4.6. Списки [T, T−1, T−2] (None -- не прочитано). -> dict | отказ.
    Расход года = max(вложения − ОДП, 0); расход = большее из расхода года T и среднего за три года (нет трёх лет -- расход T с пометкой)."""
    if not num(ocf3[0]) or not num(capex3[0]):
        return refusal("FCF_UNDEFINED", "не рассчитано: денежный поток не определён")
    if not num(cash):
        return refusal("CASH_UNREAD", "не рассчитано: Деньги не прочитаны")
    yr = [max(abs(c) - o, 0) if num(o) and num(c) else None for o, c in zip(ocf3, capex3)]
    b_t = yr[0]
    three = len(yr) >= 3 and all(x is not None for x in yr[:3])
    b = max(b_t, sum(yr[:3]) / 3) if three else b_t
    out = {"by_year": yr, "burn": b, "note": None if three else "данных за три года нет: взят расход года T",
           "fcf_by_year": [free_cash_flow(o, c) for o, c in zip(ocf3, capex3)]}
    if b == 0:
        out["life_years"], out["life_line"] = None, "деньги не расходуются: срок жизни не считается"
    else:
        out["life_years"], out["life_line"] = cash / b, None
    return out


def dilution(shares, burn_amt, market_cap):
    """п. 4.7. shares -- число акций на единой базе, новейший первым. d = max((а) рост за 3 года (иначе 2, 1), не ниже нуля; (б) расход / капитализация)."""
    a, a_note = None, None
    for k in (3, 2, 1):
        if len(shares) > k:
            a = growth_k(shares[0], shares[k], k)
            if a is not None:
                a = max(a, 0.0)
                break
    if a is None:
        a_note = "истории числа акций нет: учтено только размывание от расхода денег"
    b = burn_amt / market_cap if num(market_cap) and market_cap > 0 and num(burn_amt) else None
    cands = [x for x in (a, b) if x is not None]
    if not cands:
        return refusal("DILUTION_UNDEFINED", "не рассчитано: размывание не определено")
    return {"a": a, "b": b, "d": max(cands), "note": a_note,
            "line": "размывание от расхода денег посчитано при сегодняшней цене"}


def target_margin(sub, gross_margin, cogs_read):
    """п. 4.8. -> {"M": Fraction | None, "why": ...}. M не выбирается: «с выручкой» и (себестоимость не прочитана | валовая маржа не положительна | M >= валовой)."""
    if sub == "LOW_REVENUE":
        return {"M": Fraction(10, 100), "why": None}
    if not cogs_read or not num(gross_margin):
        return {"M": None, "why": "себестоимость не прочитана"}
    if gross_margin <= 0:
        return {"M": None, "why": "валовая маржа не положительна"}
    gm = _F(gross_margin)
    m = Fraction(10, 100) if gm < Fraction(20, 100) else Fraction(15, 100) if gm < Fraction(50, 100) else Fraction(20, 100)
    if m >= gm:
        return {"M": None, "why": "целевая маржа не меньше валовой маржи"}
    return {"M": m, "why": None}


def required_revenue(price, s10, m):
    """п. 4.9: R10 = P × T_B × S10 / (15 × M)."""
    return price * T_B * s10 / (EXIT_MULT * float(m))


def required_growth(r10, r0):
    """п. 4.9: N = R10/R0 и N^(1/10) − 1 (для подтипа «с выручкой»)."""
    n = r10 / r0
    return n, n ** (1.0 / YEARS) - 1


def inverse_table(price, s10, r0, sub):
    """п. 5.2: строки для четырёх марж 10/15/20/30 %."""
    out = []
    for m in MARGINS_TABLE:
        r10 = required_revenue(price, s10, m)
        row = {"M": float(m), "R10": r10}
        if sub == "WITH_REVENUE" and num(r0) and r0 > 0:
            row["N"], row["X"] = required_growth(r10, r0)
        out.append(row)
    return out


def compare_growth(rev_t, rev_t1, g3, x):
    """п. 4.10. g3 -- рост выручки за 3 года (None -- не определён). -> {"g", "x_gt_g"} | None (сравнение не делается)."""
    if g3 is None:
        return None
    g = min(max(g3, 0.0), float(GROWTH_CAP_B))
    if num(rev_t) and num(rev_t1) and rev_t < rev_t1:
        g = 0.0
    return {"g": g, "x_gt_g": x > g}


def high_risk(life_years, debt, cash, burn_amt, d, gross_margin, sub, marks=None):
    """п. 4.11: любое из условий. -> [причины]. marks (дополнение 1): рядом с причиной от Денег -- строка п. 1.4; рядом с причиной
    «Долг больше Денег» -- и она, и пометка Долга (п. 2.3), и оговорка п. 3.3, когда Долг заменён всеми обязательствами."""
    why = []
    cash_note = [CASH_RISK_NOTE] if any(m["code"] == "cash_only" for m in (marks or [])) else []
    if life_years is not None and life_years < RISK_LIFE_YEARS:
        why.append(with_notes("срок жизни денег меньше 2 лет", cash_note))
    if not num(debt):
        why.append("долг не определён")
    elif num(cash) and debt > cash and burn_amt > 0:
        why.append(with_notes("долг больше денег при расходе денег", cash_note + mark_texts(marks, "debt")
                               + ([CAVEAT_33] if debt_replaced_by_liabilities(marks) else [])))
    if num(d) and _F(d) > RISK_DILUTION:
        why.append("размывание больше 15 % в год")
    if num(gross_margin) and gross_margin <= 0:          # не прочитана -- не риск, а п. 4.8 / 4.12
        why.append("валовая маржа не положительна")
    if sub == "LOW_REVENUE":
        why.append("почти без выручки или мало истории выручки")
    return why


def with_notes(text, notes):
    return "%s (%s)" % (text, "; ".join(notes)) if notes else text


def answer_b(risk, margin, cmp_):
    """п. 4.12 (после проверок «не рассчитано»). Слова «покупать» и цены покупки нет. -> {"answer", "text"}."""
    if risk:
        return {"answer": "SPEC_HIGH_RISK", "text": "Спекулятивная бумага, высокий риск: " + "; ".join(risk)}
    if margin["M"] is None:
        return {"answer": "SPEC_NO_COMPARISON", "text": "Спекулятивная бумага: сравнение с фактическим ростом не сделано: " + margin["why"]}
    if cmp_ is None:
        return {"answer": "SPEC_NO_COMPARISON",
                "text": "Спекулятивная бумага: сравнение с фактическим ростом не сделано: фактический рост выручки не определён"}
    if cmp_["x_gt_g"]:
        return {"answer": "SPEC_REQUIRED_ABOVE", "text": "Спекулятивная бумага: требуемый рост выше фактического"}
    return {"answer": "SPEC_REQUIRED_NOT_ABOVE", "text": "Спекулятивная бумага: требуемый рост не выше фактического"}


def special_line_b(net_cash_ps, price, burn_amt):
    """п. 5.3."""
    if num(net_cash_ps) and num(price) and net_cash_ps > price and burn_amt == 0:
        return "торгуется ниже чистой денежной позиции, деньги не расходуются"
    return None


def engine_b(price, s0, rev3, cogs_t, ocf3, capex3, cash, debt, shares, marks=None):
    """Сборка движка Б из входов по пп. 4.3–4.12 (чистая; без сети). -> dict (status OK | NOT_COMPUTED с refusal)."""
    mcap = price * s0 if num(price) and num(s0) else None
    sub = subtype(rev3, mcap)
    if is_ref(sub):
        return {"status": "NOT_COMPUTED", "refusal": sub}
    b = burn(ocf3, capex3, cash)
    if is_ref(b):
        return {"status": "NOT_COMPUTED", "refusal": b}
    dl = dilution(shares, b["burn"], mcap)
    if is_ref(dl):
        return {"status": "NOT_COMPUTED", "refusal": dl}
    r0 = rev3[0]
    gm = (r0 - cogs_t) / r0 if num(cogs_t) and num(r0) and r0 > 0 else None
    mg = target_margin(sub, gm, num(cogs_t))
    s10 = s0 * (1 + dl["d"]) ** YEARS
    risk = high_risk(b["life_years"], debt, cash, b["burn"], dl["d"], gm, sub, marks)
    out = {"status": "OK", "subtype": sub, "burn": b, "dilution": dl, "gross_margin": gm, "margin": mg, "risk": risk,
           "net_cash_ps": net_cash_per_share(cash, debt, s0), "market_cap": mcap, "s10": s10,
           "table": inverse_table(price, s10, r0, sub), "cmp": None, "marks": mark_texts(marks)}
    if mg["M"] is not None:
        out["r10"] = required_revenue(price, s10, mg["M"])
        if sub == "WITH_REVENUE":
            out["n"], out["x"] = required_growth(out["r10"], r0)
            g3 = growth_k(rev3[0], rev3[3], 3) if len(rev3) > 3 else None
            out["g3"] = g3
            if not risk:
                out["cmp"] = compare_growth(r0, rev3[1] if len(rev3) > 1 else None, g3, out["x"])
    out["answer"] = answer_b(risk, mg, out["cmp"])
    out["special"] = special_line_b(out["net_cash_ps"], price, b["burn"])
    out["permanent_lines"] = list(LINE_B_PERMANENT)
    return out


# ----------------------------------------------------------------------------- п. 0.7 и п. 7.1

THRESHOLDS_REASON = "редакция опытная, п. 7.1"


def law_accepted(law, root=None):
    """п. 0.7: файл редакции 4 лежит в репозитории, и sha256 в выходе совпадает с ним."""
    path = os.path.join(root or ROOT, LAW_V4_FILE)
    if not isinstance(law, dict) or law.get("file") != LAW_V4_FILE or not os.path.isfile(path):
        return False
    with open(path, "rb") as fh:
        return isinstance(law.get("sha256"), str) and law["sha256"] == hashlib.sha256(fh.read()).hexdigest()


def daily_check_thresholds():
    """п. 7.1: пороги цены для ежедневной проверки НЕ выдаются; поле пустое, причина названа."""
    return {"value": None, "reason": THRESHOLDS_REASON}


# ----------------------------------------------------------------------------- дополнение 1: замок по файлу и пометки

def addendum_on(info):
    """Дополнение 1 включено: вход расчёта говорит «принято» И называет sha256 файла. Сам файл сверяет addendum_accepted (как law_accepted)."""
    return isinstance(info, dict) and info.get("accepted") is True and isinstance(info.get("sha256"), str)


def addendum_accepted(info, root=None):
    """Замок по файлу (как law_accepted): файл дополнения 1 лежит в репозитории, и sha256 в выходе совпадает с ним."""
    path = os.path.join(root or ROOT, ADDENDUM1_FILE)
    if not isinstance(info, dict) or info.get("file") != ADDENDUM1_FILE:
        return False
    if not os.path.isfile(path):
        return False
    with open(path, "rb") as fh:
        return isinstance(info.get("sha256"), str) and info["sha256"] == hashlib.sha256(fh.read()).hexdigest()


def reading_marks(cash, debt, on):
    """Пометки чтения Денег и Долга (пп. 1.2, 1.4, 2.1–2.3). -> список {"kind": cash|debt, "code", "text"}: сначала Деньги, затем Долг.
    Дополнение не принято -> пусто (прежнее чтение: пометки при числе остаются в самих записях Долга, как раньше)."""
    out = []
    if not on:
        return out
    if isinstance(cash, dict) and not is_ref(cash) and cash.get("basis") == CASH_BASIS:
        out.append({"kind": "cash", "code": "cash_only", "text": CASH_NOTE})
    if isinstance(debt, dict) and not is_ref(debt):
        if debt.get("liabilities_instead"):
            if debt.get("current_part_found"):
                out.append({"kind": "debt", "code": "debt_current_only", "text": DEBT_NOTE_CURRENT_ONLY})
            else:
                out.append({"kind": "debt", "code": "debt_all_liabilities", "text": DEBT_NOTE_NO_LINES})
        elif debt.get("basis") == DEBT_COMBINED_BASIS:
            out.append({"kind": "debt", "code": "debt_before_discount", "text": DEBT_NOTE_BEFORE_DISCOUNT})
    return out


def mark_texts(marks, kind=None):
    return [m["text"] for m in (marks or []) if kind is None or m["kind"] == kind]


def with_marks(text, marks):
    """Число или строка и рядом все пометки (Деньги, затем Долг): одна функция для всех поверхностей."""
    t = mark_texts(marks)
    return "%s (%s)" % (text, "; ".join(t)) if t else text


def debt_replaced_by_liabilities(marks):
    return any(m["code"] in ("debt_current_only", "debt_all_liabilities") for m in (marks or []))


# ----------------------------------------------------------------------------- дополнение 3 (проект, не закон): прибыль на акцию от прибыли для обыкновенных акций
# Проект правила П-1…П-5 из карточки #956. Включается только при наличии файла закона и совпадении sha256; без файла выход прежний до байта.

ADDENDUM3_FILE = "mailbox/DECISION_2026-12-16_VALUATION_RULES_v4_ADDENDUM_3.md"       # рабочее имя; окончательное даёт архитектор перед слиянием
ADDENDUM3_ON_LINE = "дополнение 3: принято"
EPS_COMMON_TAG = "us-gaap:NetIncomeLossAvailableToCommonStockholdersDiluted"            # ступень (а)
EPS_COMMON_BASIC_TAG = "us-gaap:NetIncomeLossAvailableToCommonStockholdersBasic"          # ступень (б)
EPS_SRC_COMMON, EPS_SRC_COMMON_BASIC, EPS_SRC_NET = "common", "common_basic", "net_income"
EPS_SRC_RU = {EPS_SRC_COMMON: "прибыль для обыкновенных акций (разводнённый расчёт)",
              EPS_SRC_COMMON_BASIC: "прибыль для обыкновенных акций (базовая)",
              EPS_SRC_NET: "чистая прибыль"}
EPS_LINE_RU = {EPS_SRC_COMMON: "прибыль для обыкновенных акций, разводнённая", EPS_SRC_COMMON_BASIC: "прибыль для обыкновенных акций, базовая"}
EPS_MIXED_WARNING = ("внимание: источник прибыли на акцию в годах расчёта разный (%s); "
                     "темпы роста и средние посчитаны по смешанному ряду")                                                  # П-4


def addendum3_on(info):
    """Дополнение 3 включено: вход расчёта говорит «принято» И называет sha256 файла (как addendum2_on)."""
    if not isinstance(info, dict):
        return False
    return info.get("accepted") is True and isinstance(info.get("sha256"), str)


def addendum3_accepted(info, root=None):
    """Замок по файлу: файл дополнения 3 лежит в репозитории, и sha256 в выходе совпадает с ним."""
    if not isinstance(info, dict) or info.get("file") != ADDENDUM3_FILE:
        return False
    try:
        with open(os.path.join(root or ROOT, ADDENDUM3_FILE), "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return False
    sha = info.get("sha256")
    return isinstance(sha, str) and sha == digest


def _distinct(values):
    return sorted({v for v in (values or []) if num(v)})


def eps_numerator_pick(common_values, basic_values=None):
    """П-1 (ступени а, б, в), П-3. common_values -- ВСЕ значения тега ...CommonStockholdersDiluted за год из документа числа акций (ступень а),
    basic_values -- то же для ...CommonStockholdersBasic (ступень б). -> {"source", "value", "why", "unread"}.
    Ровно одно значение на ступени -> эта ступень. Строки нет на (а) -> смотрим (б); нет ни (а), ни (б) -> чистая прибыль (value None, берётся рядом).
    Несколько РАЗНЫХ значений на (а) или на (б) -> год НЕ ПРОЧИТАН: source None, value None, названная причина; на следующую ступень
    и на чистую прибыль не переходим (подмена неоднозначности запрещена). Одинаковые значения -- одно значение."""
    why_missing = []
    for src, vals_ in ((EPS_SRC_COMMON, common_values), (EPS_SRC_COMMON_BASIC, basic_values)):
        vals = _distinct(vals_)
        if len(vals) == 1:
            return {"source": src, "value": vals[0], "why": None, "unread": False}
        if len(vals) > 1:
            return {"source": None, "value": None, "unread": True,
                    "why": "строка «%s» напечатана несколькими значениями (%s), выбрать нечем" % (EPS_LINE_RU[src], ", ".join(str(v) for v in vals))}
        why_missing.append("строка «%s» в документе числа акций не напечатана" % EPS_LINE_RU[src])
    return {"source": EPS_SRC_NET, "value": None, "why": "; ".join(why_missing), "unread": False}


def eps_sources_mixed(years):
    """П-4. years -- [(конец ФГ, источник | None)] лет, участвующих в расчёте (None -- год не участвует). -> строка-предупреждение | None."""
    used = [(e, s) for e, s in (years or []) if s in EPS_SRC_RU]
    if len({s for _, s in used}) > 1:
        return EPS_MIXED_WARNING % "; ".join("%s — %s" % ((e or "?")[:4], EPS_SRC_RU[s]) for e, s in used)
    return None


# ----------------------------------------------------------------------------- дополнение 2: проверки числа акций (замок и чистые правила)
# Закон: mailbox/DECISION_2026-12-10_VALUATION_RULES_v4_ADDENDUM_2.md, разделы 1 и 3. Пределы и тексты -- дословно из закона; под компанию не подбираются.

ADDENDUM2_FILE = "mailbox/DECISION_2026-12-10_VALUATION_RULES_v4_ADDENDUM_2.md"
ADDENDUM2_OFF_LINE = "дополнение 2: не принято"
ADDENDUM2_ON_LINE = "дополнение 2: принято"
COVER_LO, COVER_HI = Fraction(1, 3), Fraction(3)                # п. 1.2: вне [1/3; 3] -- не пройдена
EPS_LO, EPS_HI = Fraction(90, 100), Fraction(110, 100)          # п. 1.3: вне [0,90; 1,10] -- не пройдена
EPS_MIN_PRINTED = Fraction(5, 100)                              # п. 1.3: |напечатанная| < 0,05 -- год не проверенный
CAP_REVENUE_MULT = 20                                           # п. 1.4

PASSED, FAILED, NOT_RUN = "passed", "failed", "not_run"         # п. 1.1: три состояния; «не выполнена» не равно «пройдена»
STATE_RU = {PASSED: "пройдена", FAILED: "не пройдена", NOT_RUN: "не выполнена"}

SH_UNREAD = "не рассчитано: число акций не прочитано"                                                                       # п. 1.1
SH_COVER_FAILED = "не рассчитано: число акций в расчёте не согласуется с числом акций на обложке отчёта"                    # п. 1.2
SH_COVER_NOT_RUN = "не рассчитано: число акций нечем проверить (обложка не прочитана)"                                      # п. 1.2
SH_COVER_NOT_BASED = "не рассчитано: число акций нечем проверить (число акций на обложке не приведено к одной базе)"        # п. 1.2
SH_EPS_FAILED = "не рассчитано: прибыль на акцию по расчёту не совпадает с напечатанной в отчёте"                           # п. 1.3
SH_EPS_NOT_RUN_A = ("не рассчитано: прибыль на акцию нечем проверить "
                    "(нет ни одного года с сопоставимой напечатанной прибылью на акцию)")                                  # п. 1.3, движок А
SH_EPS_NOT_RUN_B_NOTE = ("проверка «напечатанная прибыль на акцию» не выполнена: нет ни одного года с сопоставимой напечатанной "
                         "прибылью на акцию; расчёт продолжается")                                                    # п. 1.3, движок Б: «это печатается»
SH_PROPORTION_WARNING = ("внимание: показатели отчёта несоразмерны капитализации по расчёту; число акций подтверждено обложкой и "
                         "напечатанной прибылью на акцию — проверьте цену, новости и разовые статьи")                       # п. 1.4
SH_EARLY_WARNING = ("внимание: история числа акций укорочена — за часть ранних лет число акций не прочитано; "
                    "темпы посчитаны по оставшимся годам")                                                                 # п. 1.1
SH_PROPORTION_B_REFUSED = "не рассчитано: показатели отчёта несоразмерны капитализации, а прибыль на акцию нечем проверить"   # п. 1.4, движок Б
SH_PROPORTION_B_UNDEFINED = ("не рассчитано: соразмерность показателей отчёта и капитализации определить нельзя, "
                             "а прибыль на акцию нечем проверить")                                                         # п. 1.4, движок Б, признак не определён
EPS_USD_UNIT = "USD/shares"                                                                                                 # п. 1.3: валюта отчёта -- доллар (п. 0.6)
SH_LINE_TITLE = "Проверка числа акций"                                                                                      # п. 1.6
SHARES_REFUSALS = ("SHARES_UNREAD", "SHARES_COVER_FAILED", "SHARES_COVER_NOT_RUN", "SHARES_EPS_FAILED", "SHARES_EPS_NOT_RUN",
                   "SHARES_PROPORTION_NOT_CHECKED", "SHARES_COVER_NOT_BASED", "SHARES_PROPORTION_UNDEFINED")


def addendum2_on(info):
    """Дополнение 2 включено: вход расчёта говорит «принято» И называет sha256 файла (как addendum_on)."""
    if not isinstance(info, dict):
        return False
    return info.get("accepted") is True and isinstance(info.get("sha256"), str)


def addendum2_accepted(info, root=None):
    """Замок по файлу (как addendum_accepted): файл дополнения 2 лежит в репозитории, и sha256 в выходе совпадает с ним."""
    if not isinstance(info, dict) or info.get("file") != ADDENDUM2_FILE:
        return False
    try:
        with open(os.path.join(root or ROOT, ADDENDUM2_FILE), "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest()
    except OSError:                       # файла нет -- замок закрыт
        return False
    return isinstance(info.get("sha256"), str) and info["sha256"] == digest


SHARES_OLD_FORM_REASON = "не вошла: расчёт старого вида (без проверок числа акций по дополнению 2, файл дополнения лежит в репозитории)"


def is_old_form_output(R, root=None):
    """Выход расчёта старого вида: файл дополнения 2 лежит в дереве, а выход не говорит «принято» с совпадающим sha256 (нет блока проверок, «не принято» или чужой sha256).
    Такой выход не прошёл проверки числа акций: «не выполнена» не равно «пройдена»; в список мест он не входит."""
    if not os.path.isfile(os.path.join(root or ROOT, ADDENDUM2_FILE)):
        return False
    sc = R.get("shares_check") if isinstance(R, dict) else None
    info = sc.get("addendum2") if isinstance(sc, dict) else None
    return not (isinstance(sc, dict) and sc.get("accepted") is True and addendum2_accepted(info, root))


def _shares_positive(x):
    v = x.get("value") if isinstance(x, dict) and not is_ref(x) else None
    return bool(num(v) and v > 0 and v == v and v != float("inf"))


def shares_unread(series, ends):
    """п. 1.1. series -- ряд разводнённого числа акций (факты | отказы), ends -- концы ФГ [T, T−1, …] (None -- отчёта нет).
    Три последних года (T, T−1, T−2) с отчётом: число акций не число или не положительно -> отказ (на них стоит выбор движка и расчёт).
    Годы T−3..T−5 отказа не дают: см. shares_early_unread. -> None | отказ."""
    bad = []
    for i, e in enumerate(ends or []):
        if e is None or i > 2:
            continue
        if not _shares_positive(series[i] if i < len(series or []) else None):
            bad.append(e)
    if bad:
        return refusal("SHARES_UNREAD", SH_UNREAD + " (годы: %s)" % ", ".join(bad))
    return None


def shares_early_unread(series, ends):
    """п. 1.1, годы T−3..T−5 с отчётом: число акций не положительно или не число -> «число акций этого года не прочитано» (не отказ).
    -> [{"index", "fy_end", "value", "kind"}] (value -- исходное значение из данных или None; kind: ноль | отрицательное | не число | не прочитано)."""
    out = []
    for i, e in enumerate(ends or []):
        if e is None or i < 3:
            continue
        x = series[i] if i < len(series or []) else None
        if _shares_positive(x):
            continue
        v = x.get("value") if isinstance(x, dict) and not is_ref(x) else None
        kind = ("ноль" if num(v) and v == 0 else "отрицательное" if num(v) and v < 0 else "не число" if v is not None else "не прочитано")
        out.append({"index": i, "fy_end": e, "value": v if num(v) and v == v and v not in (float("inf"), float("-inf")) else None, "kind": kind})
    return out


def shares_early_line(items):
    """Строка блока для п. 1.1 (годы T−3..T−5). Пустой список -> None."""
    if not items:
        return None
    yrs = ", ".join(x["fy_end"][:4] for x in items)
    kinds = sorted({x["kind"] for x in items})
    why = "в данных ноль" if kinds == ["ноль"] else "в данных: " + ", ".join(kinds)
    return "число акций за %s %s не прочитано (%s): величины на акцию за эти годы не определены" % (yrs, "год" if len(items) == 1 else "годы", why)


def shares_early_warning(items):
    """п. 1.1: предупреждение рядом с ответом -- за любой из лет T−3…T−5 число акций не прочитано; с перечнем лет. Нет таких лет -> None."""
    if not items:
        return None
    return "%s (годы: %s)" % (SH_EARLY_WARNING, ", ".join(x["fy_end"][:4] for x in items))


def cover_check(s0, cover_adj, unbased=None):
    """п. 1.2. s0 -- число акций расчёта (п. 0.5), cover_adj -- [число акций каждого класса на обложке, уже на базе S0 по сплитам] | отказ | None.
    unbased -- причина (строка), если число на обложке прочитано, но к одной базе с S0 не приведено (сплиты после даты обложки неизвестны,
    либо числа классов даны на разные даты). -> {"state", "ratio", "sum", "why"}; why: None | "NOT_READ" | "NOT_BASED".
    Обложка не прочитана или не приведена к базе -> «не выполнена» (не «пройдена»; у двух причин свои слова); отношение вне [1/3; 3] -> «не пройдена»."""
    if unbased:
        return {"state": NOT_RUN, "ratio": None, "sum": None, "why": "NOT_BASED", "why_text": unbased}
    if cover_adj is None or is_ref(cover_adj) or any(not num(x) or x < 0 for x in cover_adj) or not num(s0) or s0 <= 0:
        return {"state": NOT_RUN, "ratio": None, "sum": None, "why": "NOT_READ", "why_text": None}
    total = sum(_F(x) for x in cover_adj)        # класс с нулём акций на обложке (RDDT, класс C) -- прочитанное значение, а не «не прочитано»
    if total <= 0:
        return {"state": NOT_RUN, "ratio": None, "sum": float(total), "why": "NOT_READ", "why_text": "сумма классов на обложке не положительна"}
    r = _F(s0) / total
    return {"state": PASSED if COVER_LO <= r <= COVER_HI else FAILED, "ratio": float(r), "sum": float(total), "why": None, "why_text": None}


def eps_year_check(computed, printed, unit=None, not_comparable=None):
    """п. 1.3, один год. -> {"checked", "ok", "ratio", "why"}. Напечатанная по модулю < 0,05, нет входа, либо дана не в валюте отчёта
    (unit -- единица показателя; None -- единица не передана) -- год не проверенный, причина названа.
    Знаки разные, либо отношение вне [0,90; 1,10] -- год не пройден (разные знаки дают отрицательное отношение, оно вне пределов само;
    признак sign_differs в выходе -- из тех же чисел)."""
    if not_comparable:         # п. 1.3: чистая прибыль, число акций и напечатанная величина года -- не из одного документа (и не на одной базе)
        return {"checked": False, "ok": None, "ratio": None, "why": not_comparable}
    if unit is not None and unit != EPS_USD_UNIT:
        return {"checked": False, "ok": None, "ratio": None, "why": "напечатанная прибыль на акцию дана в другой валюте (%s), валюта отчёта — USD: год не проверяется" % unit}
    if not num(printed):
        return {"checked": False, "ok": None, "ratio": None, "why": "напечатанная прибыль на акцию не прочитана"}
    if abs(_F(printed)) < EPS_MIN_PRINTED:
        return {"checked": False, "ok": None, "ratio": None, "why": "напечатанная прибыль на акцию по модулю меньше 0,05: год не проверяется"}
    if not num(computed):
        return {"checked": False, "ok": None, "ratio": None, "why": "прибыль на акцию по расчёту не определена"}
    r = _F(computed) / _F(printed)
    sign_diff = (computed < 0) != (printed < 0) and computed != 0
    return {"checked": True, "ok": EPS_LO <= r <= EPS_HI, "ratio": float(r), "sign_differs": sign_diff, "why": None}


def printed_eps_check(years):
    """п. 1.3 по годам [{"computed", "printed", "ambiguous"}] (три последних года). -> {"state", "years", "checked"}.
    Хотя бы один проверенный год не пройден -> «не пройдена»; проверенных лет нет -> «не выполнена»; иначе «пройдена».
    Несколько расходящихся напечатанных значений за год без правила выбора -- величина не прочитана: год не проверен (не гадаем, какое верное),
    остальные годы проверяются как обычно. «not_comparable» -- причина (строка), по которой год нельзя сравнивать (документы разные)."""
    rows = []
    for y in years:
        if y.get("ambiguous"):      # несколько расходящихся значений и правила выбора нет -- величина не прочитана (п. 1.1); кандидаты -- в машинном выходе
            rows.append({"checked": False, "ok": None, "ratio": None, "ambiguous": True,
                         "why": "напечатанных значений за год несколько, правила выбора между ними нет: величина считается непрочитанной"})
        else:
            rows.append(eps_year_check(y.get("computed"), y.get("printed"), y.get("printed_unit"), y.get("not_comparable")))
    checked = [r for r in rows if r["checked"]]
    if any(r["ok"] is False for r in checked):
        st = FAILED
    elif not checked:
        st = NOT_RUN
    else:
        st = PASSED
    return {"state": st, "years": rows, "checked": len(checked)}


def proportion_flag(net_income, fcf, revenue, market_cap):
    """п. 1.4: три условия (строгие): прибыль > капитализации; поток > капитализации; выручка > 20 капитализаций.
    Условие без входа -- None (не «ложь»). Признак: True -- выполнено хотя бы одно; False -- все три определены и не выполнены;
    None («не определён») -- ни одно не выполнено, но хотя бы одно определить нельзя. -> {"fired", "conditions", "undefined"}."""
    if not num(market_cap) or market_cap <= 0:
        return {"fired": None, "conditions": {}, "undefined": ["капитализация"]}
    cap = _F(market_cap)
    cond = {"net_income": (_F(net_income) > cap) if num(net_income) else None,
            "fcf": (_F(fcf) > cap) if num(fcf) else None,
            "revenue": (_F(revenue) > CAP_REVENUE_MULT * cap) if num(revenue) else None}
    und = sorted(k for k, v in cond.items() if v is None)
    fired = True if any(v is True for v in cond.values()) else (None if und else False)       # ни одно не выполнено, но одно не определить -- «не определён»
    return {"fired": fired, "conditions": cond, "undefined": und}


def shares_verdict(engine, cover, eps, prop):
    """п. 1.5 и п. 1.4 (отказ движка Б). cover/eps -- результаты проверок, prop -- proportion_flag. -> None | отказ.
    Движок А: обе пройдены. Движок Б: 1.2 пройдена и 1.3 не «не пройдена»; плюс отказ п. 1.4 при несоразмерности и невыполненной 1.3."""
    if cover["state"] == FAILED:
        return refusal("SHARES_COVER_FAILED", SH_COVER_FAILED)
    if cover["state"] == NOT_RUN and cover.get("why") == "NOT_BASED":
        return refusal("SHARES_COVER_NOT_BASED", SH_COVER_NOT_BASED)
    if cover["state"] == NOT_RUN:
        return refusal("SHARES_COVER_NOT_RUN", SH_COVER_NOT_RUN)
    if eps["state"] == FAILED:
        return refusal("SHARES_EPS_FAILED", SH_EPS_FAILED)
    if eps["state"] == NOT_RUN and engine == "A":
        return refusal("SHARES_EPS_NOT_RUN", SH_EPS_NOT_RUN_A)
    if eps["state"] == NOT_RUN and engine == "B" and prop.get("fired") is True:
        return refusal("SHARES_PROPORTION_NOT_CHECKED", SH_PROPORTION_B_REFUSED)
    if eps["state"] == NOT_RUN and engine == "B" and prop.get("fired") is None:
        return refusal("SHARES_PROPORTION_UNDEFINED", SH_PROPORTION_B_UNDEFINED)
    return None
