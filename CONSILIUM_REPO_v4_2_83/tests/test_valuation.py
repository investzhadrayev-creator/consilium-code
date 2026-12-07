"""tools/valuation.py: расчёт оценки, ответа и цен покупки по закону DECISION_2026-12-07_VALUATION_RULES_v3 (редакция 3).

Всё на синтетике, без сети, ИИ не вызывается. Пины проверяют СВОЙСТВО (число сходится с независимым ручным расчётом
по закону, отказ вместо подстановки, граница -- ровно), а не форму текста. К каждому пину есть мутация в
tools/mutation_probe.py (val-NN).

Файла закона редакции 3 в ветке с кодом может не быть (он приходит отдельной заявкой): тесты ставят V.ROOT на временный
каталог с пробным файлом закона (setUpModule) и возвращают как было. Отсутствие настоящего файла проверяется отдельным пином.
"""
import copy
import hashlib
import os
import re
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, os.path.join(REPO, "tools", "guards"))

import valuation as V    # noqa: E402

LAW = {}
_REAL_ROOT = V.ROOT
_TMP = []


def install_test_law():
    """V.ROOT -> временный каталог с пробным файлом закона; V.LAW_FILE остаётся настоящим. -> law_info()."""
    d = tempfile.mkdtemp()
    _TMP.append(d)
    os.makedirs(os.path.join(d, "mailbox"))
    with open(os.path.join(d, V.LAW_FILE), "w", encoding="utf-8") as fh:
        fh.write("пробный файл закона для тестов\n")
    V.ROOT = d
    return V.law_info()


def setUpModule():
    LAW.update(install_test_law())


def tearDownModule():
    V.ROOT = _REAL_ROOT
    for d in _TMP:
        shutil.rmtree(d, ignore_errors=True)
    del _TMP[:]


def F(v, period="ФГ 2025-12-31", unit=None):
    x = V.fact(v, "SEC", period, ["0000000000-26-000001"])
    if unit:
        x["unit"] = unit
    return x


def pe_pts(v, n=5):
    return [float(v)] * n


def pe_detail(pe5, pe10):
    """Точки P/E с провенансом, согласованные со списками окон: первые len(pe5) -- окно 5 лет, остальные до len(pe10) -- старше."""
    pts = []
    for i, v in enumerate(pe10 if len(pe10) >= len(pe5) else pe5):
        in5 = i < len(pe5)
        pe = float(pe5[i] if in5 else pe10[i])
        pts.append({"fy_end": "%d-12-31" % (2025 - i), "price_date": "%d-12-30" % (2025 - i), "price_close": pe * 2.0,
                    "split_factor_after": 1.0, "price_adjusted": pe * 2.0, "eps_per_share": 2.0, "pe": pe,
                    "accn": ["0000000000-26-0000%02d" % i], "in_5y": in5})
    return pts


def base(**over):
    """Здоровая синтетическая компания: прибыль 5,00 на акцию, чистая прибыль 1000, свободный денежный поток 800 (>= половины)."""
    I = {"ticker": "TST", "as_of": "2026-12-04", "law": dict(LAW),
         "price": V.fact(100.0, "Tiingo", "2026-12-04"), "price_currency": "USD", "report_currency": "USD",
         "eps": F(5.0), "ni": F(1000.0, unit="USD"), "fcf": F(800.0, unit="USD"), "op_income": F(900.0, unit="USD"),
         "rev_cagr_3y": F(0.10), "rev_cagr_5y": F(0.12),
         "shares_window": F(-0.01), "shares_last_year": F(-0.02), "dps0": F(0.0), "dps_g3": V.refusal("INSUFFICIENT_HISTORY", "нет"),
         "dps_g5": V.refusal("INSUFFICIENT_HISTORY", "нет"), "pe_5y": pe_pts(20), "pe_10y": pe_pts(20, 8),
         "pe_price_freshness_days": V.PE_PRICE_MAX_AGE_DAYS, "fy_end": "2025-12-31",
         "quarterlies": {"count": 2, "accn": ["0000000000-26-000100", "0000000000-26-000101"]}}
    I.update(over)
    if "pe_points" not in I:
        I["pe_points"] = pe_detail(I["pe_5y"], I["pe_10y"])
    return I


def ref_iv(base_ps, g, mult, dil, dps0, dg):
    """Независимая ручная реализация закона (не ivc_lib): рост g 5 лет, затем линейно к min(4 %, g); выход = прибыль 10-го
    года / (1+dil)^10 * множитель; дивиденды d0*(1+dg)^(y-1) за годы 1..10; всё по 12 %."""
    tg, e = min(0.04, g), base_ps
    for y in range(1, 11):
        e *= 1 + (g if y <= 5 else g + (tg - g) * (y - 5) / 5)
    pv = (e / (1 + dil) ** 10) * mult / 1.12 ** 10
    pv += sum(dps0 * (1 + dg) ** (y - 1) / 1.12 ** y for y in range(1, 11))
    return pv


def cents_of(x):
    return float(round(__import__("decimal").Decimal(repr(x)), 2))


def run(**over):
    return V.compute(base(**over))


def refused(R, code):
    return any(x["refused"] == code for x in R["refusals"])


class TestEarningsAndCashCheck(unittest.TestCase):
    """п. 1.2, 1.3: оценка только от прибыли на акцию; деньги -- проверка, а не вторая оценка."""

    def test_cash_exactly_half_of_net_income_passes(self):
        R = run(ni=F(1000.0, unit="USD"), fcf=F(500.0, unit="USD"))
        self.assertEqual(R["status"], "OK", R["refusals"])

    def test_cash_slightly_below_half_is_refusal_with_both_sums(self):
        R = run(ni=F(1000.0, unit="USD"), fcf=F(499.99, unit="USD"))
        self.assertTrue(refused(R, "CASH_NOT_CONFIRMED"))
        self.assertEqual(R["answer"], "NOT_COMPUTED")
        txt = V.render_text(R)
        self.assertIn("прибыль не подтверждена деньгами", txt)
        self.assertIn("$499,99", txt)      # обе суммы -- в отчёте
        self.assertIn("$1000,00", txt)

    def test_negative_cash_flow_is_refusal(self):
        for v in (-50.0, -5000.0):      # и малый по модулю, и больший половины прибыли: знак важнее величины
            R = run(fcf=F(v, unit="USD"))
            self.assertTrue(refused(R, "CASH_NOT_CONFIRMED"), v)
            self.assertIsNone(R["intrinsic_value"])

    def test_unread_cash_flow_is_its_own_refusal_not_a_failed_check(self):
        R = run(fcf=V.refusal("MISSING_INPUT", "нет OCF"))
        self.assertTrue(refused(R, "FCF_UNREAD"))
        self.assertFalse(refused(R, "CASH_NOT_CONFIRMED"))
        self.assertIn("денежный поток не прочитан", V.render_text(R))

    def test_cash_flow_does_not_change_the_valuation(self):
        a, b = run(fcf=F(500.0, unit="USD")), run(fcf=F(5000.0, unit="USD"))
        self.assertEqual(a["intrinsic_value"], b["intrinsic_value"])
        # оценка совпадает с ручным расчётом от прибыли на акцию, а не от денежного потока
        want = ref_iv(5.0, 0.10, 15.0, -0.01, 0.0, 0.0)
        self.assertAlmostEqual(a["intrinsic_value"], want, delta=0.011)

    def test_no_second_valuation_in_output(self):
        R = run()
        self.assertNotIn("both_legs", R["steps"])
        self.assertNotIn("fcf_per_share", R["inputs"])

    def test_nonpositive_earnings_is_refusal_no_earnings(self):
        for e in (F(-1.0), F(0.0)):
            R = run(eps=e)
            self.assertTrue(refused(R, "NO_EARNINGS"))
            self.assertEqual(R["answer"], "NOT_COMPUTED")

    def test_unread_earnings_is_not_nonpositive(self):
        R = run(eps=V.refusal("MISSING_INPUT", "нет NI"))
        self.assertTrue(refused(R, "EARNINGS_UNREAD"))
        self.assertFalse(refused(R, "NO_EARNINGS"))

    def test_currency_mismatch_is_refusal(self):
        R = run(report_currency="DKK")
        self.assertTrue(refused(R, "DIFFERENT_CURRENCIES"))
        self.assertEqual(R["answer"], "NOT_COMPUTED")


class TestGrowth(unittest.TestCase):
    def test_cap_20_percent(self):
        g, notes, ref, _ = V.growth_rate(F(0.50), F(0.40))
        self.assertEqual(g, 0.20)
        self.assertTrue(any("потолк" in n for n in notes))

    def test_smaller_of_two(self):
        self.assertEqual(V.growth_rate(F(0.15), F(0.10))[0], 0.10)
        self.assertEqual(V.growth_rate(F(0.10), F(0.15))[0], 0.10)

    def test_one_available_is_taken_with_note(self):
        g, notes, ref, _ = V.growth_rate(V.refusal("INSUFFICIENT_HISTORY", "x"), F(0.07))
        self.assertEqual(g, 0.07)
        self.assertTrue(notes and not ref)

    def test_no_revenue_history_is_a_refusal_not_an_ai_value(self):
        R = run(rev_cagr_3y=V.refusal("INSUFFICIENT_HISTORY", "x"), rev_cagr_5y=V.refusal("INSUFFICIENT_HISTORY", "x"))
        self.assertTrue(refused(R, "NO_REVENUE_HISTORY"))
        self.assertEqual(R["answer"], "NOT_COMPUTED")

    def test_full_rate_5_years_then_fade_to_4_percent(self):
        R = run(rev_cagr_3y=F(0.15), rev_cagr_5y=F(0.15))
        steps = R["steps"]["growth_by_year"]
        self.assertEqual(steps[:5], [0.15] * 5)
        self.assertAlmostEqual(steps[9], 0.04)
        self.assertTrue(all(steps[i] > steps[i + 1] for i in range(4, 9)))
        self.assertAlmostEqual(R["intrinsic_value"], ref_iv(5.0, 0.15, 15.0, -0.01, 0.0, 0.0), delta=0.011)

    def test_rate_below_4_percent_is_held_all_10_years(self):
        R = run(rev_cagr_3y=F(0.02), rev_cagr_5y=F(0.03))
        self.assertEqual(R["steps"]["growth_by_year"], [0.02] * 10)
        self.assertAlmostEqual(R["intrinsic_value"], ref_iv(5.0, 0.02, 15.0, -0.01, 0.0, 0.0), delta=0.011)

    def test_negative_rate_is_held_and_flagged_revenue_falls(self):
        R = run(rev_cagr_3y=F(-0.05), rev_cagr_5y=F(-0.02))
        self.assertEqual(R["steps"]["growth_by_year"], [-0.05] * 10)
        self.assertIn("выручка падает", R["notes"])
        self.assertAlmostEqual(R["intrinsic_value"], ref_iv(5.0, -0.05, 15.0, -0.01, 0.0, 0.0), delta=0.011)


class TestMultiple(unittest.TestCase):
    """п. 1.5: меньшее из медианы 5 лет, медианы 10 лет и предела 15."""

    def test_smaller_of_medians(self):
        m, _, _, _ = V.exit_multiple(pe_pts(12, 5), pe_pts(14, 8))
        self.assertEqual(m, 12)
        m, _, _, _ = V.exit_multiple(pe_pts(14, 5), pe_pts(11, 8))
        self.assertEqual(m, 11)

    def test_cap_is_15(self):
        self.assertEqual(V.exit_multiple(pe_pts(20, 5), pe_pts(40, 8))[0], 15)
        self.assertEqual(V.exit_multiple(pe_pts(15, 5), pe_pts(15, 8))[0], 15)
        self.assertEqual(V.exit_multiple(pe_pts(14.99, 5), pe_pts(40, 8))[0], 14.99)

    def test_three_points_in_one_window_only_is_taken_with_note(self):
        m, notes, ref, _ = V.exit_multiple([20.0, 21.0], pe_pts(12, 8))
        self.assertEqual(m, 12)
        self.assertTrue(notes and not ref)
        m, notes, ref, _ = V.exit_multiple([20.0, 21.0], pe_pts(25, 8))
        self.assertEqual(m, 15)      # предел действует и для одного окна

    def test_no_history_is_refusal_not_a_default_multiple(self):
        m, notes, ref, _ = V.exit_multiple([20.0, 21.0], [22.0])
        self.assertIsNone(m)
        self.assertEqual(ref[0]["refused"], "PE_HISTORY_SHORT")
        R = run(pe_5y=[], pe_10y=[], pe_points=[])
        self.assertEqual(R["answer"], "NOT_COMPUTED")
        self.assertNotIn("exit_multiple", R["inputs"])

    def test_only_positive_earnings_years_enter_the_median(self):
        ends = ["%d-12-31" % y for y in range(2016, 2026)]
        eps = [{"end": e, "val": (-2.0 if e[:4] in ("2020", "2021") else 2.0)} for e in ends]
        rows = {e: (40.0, 1.0) for e in ends}
        pts = V._pe_points(eps, rows, "2026-01-15", 1.0)
        p5, p10 = [p["pe"] for p in pts if p["in_5y"]], [p["pe"] for p in pts]
        self.assertEqual(len(p10), 8)
        self.assertTrue(all(x > 0 for x in p10))
        self.assertEqual(len(p5), 4)      # окно 5 лет: 2025..2021, 2021 с убытком не входит


class TestShares(unittest.TestCase):
    """п. 1.6: две величины, в расчёт идёт та, при которой акций больше; порог 20 % для каждой."""

    def test_missing_history_is_refusal_not_zero(self):
        for k in ("shares_window", "shares_last_year"):
            R = run(**{k: V.refusal("INSUFFICIENT_HISTORY", "нет")})
            self.assertTrue(refused(R, "NO_SHARES_HISTORY"), k)
            self.assertEqual(R["answer"], "NOT_COMPUTED")

    def test_more_than_20_percent_a_year_is_refusal_either_direction_for_each_value(self):
        for k in ("shares_window", "shares_last_year"):
            for v in (0.2001, -0.2001):
                self.assertTrue(refused(run(**{k: F(v)}), "SHARES_IMPLAUSIBLE"), (k, v))
        self.assertEqual(run(shares_window=F(0.20), shares_last_year=F(0.20))["status"], "OK")

    def test_worse_of_two_when_the_five_year_window_is_worse(self):
        R = run(shares_window=F(0.03), shares_last_year=F(-0.01))
        self.assertEqual(R["steps"]["shares_change_taken"], "window")
        self.assertEqual(R["steps"]["shares_change_per_year"], 0.03)
        self.assertAlmostEqual(R["intrinsic_value"], ref_iv(5.0, 0.10, 15.0, 0.03, 0.0, 0.0), delta=0.011)

    def test_worse_of_two_when_the_last_year_is_worse(self):
        R = run(shares_window=F(-0.02), shares_last_year=F(0.05))
        self.assertEqual(R["steps"]["shares_change_taken"], "last_year")
        self.assertEqual(R["steps"]["shares_change_per_year"], 0.05)
        self.assertAlmostEqual(R["intrinsic_value"], ref_iv(5.0, 0.10, 15.0, 0.05, 0.0, 0.0), delta=0.011)

    def test_both_buybacks_take_the_smaller_buyback(self):
        R = run(shares_window=F(-0.03), shares_last_year=F(-0.01))
        self.assertEqual(R["steps"]["shares_change_per_year"], -0.01)      # -1 % -- акций больше, чем при -3 %

    def test_input_carries_documents_and_names_the_taken_value(self):
        R = run(shares_window=F(-0.02), shares_last_year=F(0.05))
        self.assertTrue(V._has_accn(R["inputs"]["shares_change"]))
        self.assertIn("последний год", R["inputs"]["shares_change"]["note"])
        self.assertEqual(R["inputs"]["shares_change_window"]["value"], -0.02)
        self.assertEqual(R["inputs"]["shares_change_last_year"]["value"], 0.05)

    def test_buyback_raises_and_issuance_lowers_value(self):
        a, b, c = (run(shares_window=F(x), shares_last_year=F(x))["intrinsic_value"] for x in (-0.03, 0.0, 0.03))
        self.assertGreater(a, b)
        self.assertGreater(b, c)


class TestDividends(unittest.TestCase):
    def test_value_does_not_depend_on_price(self):
        a = run(dps0=F(2.0), price=V.fact(50.0, "Tiingo", "2026-12-04"))
        b = run(dps0=F(2.0), price=V.fact(400.0, "Tiingo", "2026-12-04"))
        self.assertEqual(a["intrinsic_value"], b["intrinsic_value"])
        self.assertEqual(a["buy_prices"], b["buy_prices"])
        self.assertNotEqual(a["answer"], b["answer"])      # цена меняет ответ, но не оценку

    def test_dividend_in_money_matches_hand_calculation(self):
        R = run(dps0=F(2.0), dps_g3=F(0.05), dps_g5=F(0.08))
        want = ref_iv(5.0, 0.10, 15.0, -0.01, 2.0, 0.05)
        self.assertAlmostEqual(R["intrinsic_value"], want, delta=0.011)
        self.assertGreater(R["intrinsic_value"], run(dps0=F(0.0))["intrinsic_value"])

    def test_dividend_growth_is_min_of_two_not_above_revenue_rate(self):
        self.assertEqual(V.dividend_growth(F(0.30), F(0.05), 0.10)[0], 0.05)
        self.assertEqual(V.dividend_growth(F(0.30), F(0.40), 0.10)[0], 0.10)

    def test_no_history_means_zero_growth_with_note(self):
        g, used = V.dividend_growth(V.refusal("INSUFFICIENT_HISTORY", "x"), V.refusal("INSUFFICIENT_HISTORY", "x"), 0.10)
        self.assertEqual(g, 0.0)
        self.assertEqual(used, [])
        R = run(dps0=F(2.0))
        self.assertEqual([a["code"] for a in R["assumptions"]], ["DIVIDEND_GROWTH_ZERO"])
        self.assertEqual(R["inputs"]["dividend_growth"]["origin"], "assumption")

    def test_no_dividend_is_stated(self):
        self.assertIn("дивидендов нет", run(dps0=F(0.0))["notes"])

    def test_unknown_dividend_is_refusal_not_zero(self):
        R = run(dps0=V.refusal("DIVIDEND_UNCLEAR", "неясно"))
        self.assertTrue(refused(R, "NO_DIVIDEND_FACT"))
        self.assertEqual(R["answer"], "NOT_COMPUTED")

    def test_per_share_series_is_divided_by_later_split(self):
        events = [{"factor": 10.0, "pre": "2024-01-01", "post": "2024-06-01", "ends": []}]
        rows = [{"end": "2023-01-29", "val": 0.16, "filed": "2023-02-24"}, {"end": "2025-01-26", "val": 0.034, "filed": "2025-02-26"}]
        out, dropped = V.per_share_adjust(rows, events)
        self.assertAlmostEqual(out[0]["val"], 0.016)
        self.assertEqual(out[1]["val"], 0.034)
        self.assertEqual(dropped, [])


class TestAnswerAndPrices(unittest.TestCase):
    """п. 1.8, 1.9, 1.10, 1.11, 1.14."""

    def test_boundaries_are_exact(self):
        self.assertEqual(V.decide(100.0, 130.0), "BUY")          # цена ровно = цене покупки (130 / 1,3)
        self.assertEqual(V.decide(100.01, 130.0), "WAIT")
        self.assertEqual(V.decide(130.0, 130.0), "WAIT")         # цена ровно = оценке
        self.assertEqual(V.decide(130.01, 130.0), "DONT_BUY")
        self.assertEqual(V.decide(50.0, 130.0), "BUY")

    def test_comparison_is_with_the_printed_cents(self):
        # 100,00 / 1,3 = 76,923...: напечатано 76,92. Цена 76,92 -- «Покупать», 76,93 -- «Ждать»
        self.assertEqual(V.ladder(100.0)["1.3"], 76.92)
        self.assertEqual(V.decide(76.92, 100.0), "BUY")
        self.assertEqual(V.decide(76.93, 100.0), "WAIT")
        self.assertEqual(V.decide(76.924, 100.0), "BUY")          # цена напечатана как 76,92

    def test_three_divisors_1_1_1_2_1_3(self):
        lad = V.ladder(132.0)
        self.assertEqual(lad["1.1"], 120.0)
        self.assertEqual(lad["1.2"], 110.0)
        self.assertEqual(lad["1.3"], 101.54)

    def test_the_active_price_is_divisor_1_3_and_the_text_never_says_margin_of_safety_percent(self):
        R = run()
        self.assertEqual(R["active_step"], "1.3")
        self.assertEqual(R["thresholds"]["buy"], R["buy_prices"]["1.3"])
        txt = V.render_text(R)
        self.assertIn("цена покупки (оценка, делённая на 1,3)", txt.lower())
        for bad in ("запас 10", "запас 20", "запас 30", "запасом 10", "запасом 20", "запасом 30", "с запасом"):
            self.assertNotIn(bad, txt.lower())
        p = R["buy_prices"]["1.3"]
        self.assertEqual(run(price=V.fact(p, "Tiingo", "2026-12-04"))["answer"], "BUY")
        self.assertNotEqual(run(price=V.fact(round(p + 0.01, 2), "Tiingo", "2026-12-04"))["answer"], "BUY")

    def test_valuation_is_rounded_to_a_cent_and_prices_come_from_the_rounded_value(self):
        R = run()
        self.assertEqual(R["intrinsic_value"], round(R["intrinsic_value"], 2))
        self.assertEqual(R["buy_prices"], V.ladder(R["intrinsic_value"]))

    def test_an_unrounded_valuation_from_the_engine_is_rounded_to_a_cent_by_the_code(self):
        real = V.dos.load_ivc()

        def unrounded(inp):
            r = real(inp)
            r["intrinsic_value"] = r["intrinsic_value"] + 0.004      # доли цента: самопроверка допускает 0,02
            return r
        R = V.compute(base(), ivc=unrounded)
        self.assertEqual(R["status"], "OK", R["refusals"])
        self.assertEqual(R["intrinsic_value"], cents_of(R["steps"]["intrinsic_value_unrounded"]))
        self.assertNotEqual(R["steps"]["intrinsic_value_unrounded"], R["intrinsic_value"])

    def test_levels_plus_20_and_plus_40_percent(self):
        lv = V.levels(100.0)
        self.assertEqual(lv["expensive"], 120.0)
        self.assertEqual(lv["very_expensive"], 140.0)
        R = run()
        self.assertEqual(R["thresholds"]["expensive"], V.levels(R["intrinsic_value"])["expensive"])

    def test_portfolio_state_boundaries(self):
        self.assertIsNone(V.portfolio_state(119.99, 100.0))
        self.assertEqual(V.portfolio_state(120.0, 100.0), "EXPENSIVE")
        self.assertEqual(V.portfolio_state(139.99, 100.0), "EXPENSIVE")
        self.assertEqual(V.portfolio_state(140.0, 100.0), "VERY_EXPENSIVE")

    def test_answer_text_says_it_is_only_for_a_new_purchase(self):
        for p in (10.0, 100.0, 1000.0):
            txt = V.render_text(run(price=V.fact(p, "Tiingo", "2026-12-04")))
            self.assertIn("Ответ относится только к новой покупке и не является указанием продавать", txt)

    def test_thresholds_for_the_daily_check_are_the_active_buy_price_the_valuation_and_two_levels(self):
        R = run()
        self.assertEqual(set(R["thresholds"]), {"buy", "valuation", "expensive", "very_expensive"})
        self.assertEqual(R["thresholds"]["valuation"], R["intrinsic_value"])

    def test_every_refusal_removes_answer_prices_and_thresholds(self):
        bad = [dict(report_currency="EUR"), dict(pe_5y=[], pe_10y=[], pe_points=[]), dict(shares_window=V.refusal("X", "нет")),
               dict(eps=F(-1.0)), dict(fcf=F(1.0, unit="USD")), dict(fcf=V.refusal("X", "нет")), dict(dps0=V.refusal("X", "нет")),
               dict(rev_cagr_3y=V.refusal("X", "н"), rev_cagr_5y=V.refusal("X", "н")),
               dict(price=V.refusal("NO_PRICES", "нет цены")), dict(sec_refusal=V.refusal("OUT_OF_SCOPE_FORM", "20-F"))]
        for kw in bad:
            R = run(**kw)
            self.assertEqual(R["status"], "NOT_COMPUTED", kw)
            self.assertEqual(R["answer"], "NOT_COMPUTED", kw)
            for k in ("intrinsic_value", "buy_prices", "levels", "thresholds"):
                self.assertIsNone(R[k], (k, kw))
            txt = V.render_text(R)
            self.assertTrue(txt.startswith("Не рассчитано"))
            self.assertNotIn("Цена покупки", txt)
            self.assertNotIn("Оценка на акцию", txt)
            self.assertFalse(V.can_publish(R)[0])


class TestSensitivity(unittest.TestCase):
    """п. 2.2: три строки, каждая меняет ровно один вход."""

    def setUp(self):
        self.R = run(dps0=F(0.0))
        self.rows = {x["id"]: x for x in self.R["sensitivity"]}

    def test_three_rows_each_with_valuation_buy_price_and_answer(self):
        self.assertEqual(list(self.rows), list(V.SENS_IDS))
        for x in self.rows.values():
            self.assertTrue(V.num(x["intrinsic_value"]) and V.num(x["buy_price"]))
            self.assertIn(x["answer"], ("BUY", "WAIT", "DONT_BUY"))
            self.assertEqual(x["buy_price"], V.ladder(x["intrinsic_value"])["1.3"])

    def test_multiple_row_changes_only_the_multiple_by_minus_3(self):
        x = self.rows["multiple_minus_3"]
        self.assertAlmostEqual(x["intrinsic_value"], ref_iv(5.0, 0.10, 12.0, -0.01, 0.0, 0.0), delta=0.011)
        self.assertEqual((x["growth_rate"], x["shares_change"]), (0.10, -0.01))

    def test_growth_row_changes_only_the_growth_to_half(self):
        x = self.rows["growth_halved"]
        self.assertAlmostEqual(x["intrinsic_value"], ref_iv(5.0, 0.05, 15.0, -0.01, 0.0, 0.0), delta=0.011)
        self.assertEqual((x["exit_multiple"], x["shares_change"]), (15.0, -0.01))

    def test_shares_row_changes_only_the_shares_by_plus_2_points(self):
        x = self.rows["shares_plus_2pp"]
        self.assertAlmostEqual(x["intrinsic_value"], ref_iv(5.0, 0.10, 15.0, 0.01, 0.0, 0.0), delta=0.011)
        self.assertEqual((x["exit_multiple"], x["growth_rate"]), (15.0, 0.10))

    def test_every_row_is_worse_than_the_base_valuation(self):
        for x in self.rows.values():
            self.assertLess(x["intrinsic_value"], self.R["intrinsic_value"])

    def test_negative_growth_halved_is_not_defined_by_law_and_named(self):
        R = run(rev_cagr_3y=F(-0.05), rev_cagr_5y=F(-0.02))
        row = {x["id"]: x for x in R["sensitivity"]}["growth_halved"]
        self.assertEqual(R["status"], "OK")
        self.assertEqual(row["refusal"]["refused"], "LAW_UNDEFINED")
        self.assertIn("закон не определяет", row["refusal"]["reason"])
        self.assertNotIn("intrinsic_value", row)

    def test_the_row_answer_follows_the_price(self):
        R = run(price=V.fact(1.0, "Tiingo", "2026-12-04"))
        self.assertTrue(all(x["answer"] == "BUY" for x in R["sensitivity"]))

    def test_text_prints_all_three_rows_with_their_answers(self):
        txt = V.render_text(self.R)
        for x in self.R["sensitivity"]:
            self.assertIn(V.usd(x["intrinsic_value"]), txt)
            self.assertIn(V.usd(x["buy_price"]), txt)


class TestDataAge(unittest.TestCase):
    """п. 2.1."""

    def test_300_days_is_not_stale_301_is(self):
        self.assertIsNone(V.age_block("2025-01-01", "2025-10-28", None)["stale_line"])     # 300 дней
        self.assertIs(V.age_block("2025-01-01", "2025-10-28", None)["stale"], False)
        self.assertEqual(V.age_block("2025-01-01", "2025-10-28", None)["days"], 300)
        B = V.age_block("2025-01-01", "2025-10-29", None)                                  # 301 день
        self.assertEqual(B["days"], 301)
        self.assertEqual(B["stale_line"], "данным почти год: скоро выйдет новый годовой отчёт, оценка может устареть")

    def test_quarterlies_after_the_annual_report_are_counted_in_a_line(self):
        B = V.age_block("2025-12-31", "2026-12-04", {"count": 3, "accn": ["a", "b", "c"]})
        self.assertEqual(B["quarterlies"], 3)
        self.assertEqual(B["quarterly_line"], "после годового отчёта вышло 3 квартальных; в оценке они не учтены")

    def test_undeterminable_quarterlies_are_named_not_zero(self):
        for q in (V.refusal("QUARTERS_UNKNOWN", "нет списка"), None):
            B = V.age_block("2025-12-31", "2026-12-04", q)
            self.assertIsNone(B["quarterlies"])
            self.assertEqual(B["quarterly_line"], "число квартальных отчётов после годового определить не удалось")

    def test_the_text_prints_date_days_and_lines(self):
        txt = V.render_text(run(fy_end="2025-01-01", as_of="2026-12-04"))
        self.assertIn("01.01.2025", txt)
        self.assertIn("прошло 702 дн.", txt)
        self.assertIn("оценка стоит на годовом отчёте за год, закончившийся 01.01.2025", txt)
        self.assertIn("Данным почти год", txt)
        self.assertIn("вышло 2 квартальных", txt)
        txt2 = V.render_text(run(quarterlies=V.refusal("QUARTERS_UNKNOWN", "x")))
        self.assertIn("число квартальных отчётов после годового определить не удалось", txt2.lower())


class TestPeTable(unittest.TestCase):
    """п. 2.3: таблица совпадает с точками расчёта."""

    def test_table_is_the_points_of_the_calculation_and_both_medians(self):
        R = run(pe_5y=[10.0, 12.0, 14.0], pe_10y=[10.0, 12.0, 14.0, 16.0, 18.0, 20.0])
        self.assertEqual(R["pe_table"]["points"], R["pe_points"]["detail"])
        self.assertEqual(R["pe_table"]["medians"], {"5 лет": 12.0, "10 лет": 15.0})
        self.assertEqual(R["steps"]["exit_multiple"], 12.0)
        txt = V.render_text(R)
        for p in R["pe_table"]["points"]:
            self.assertIn(V._fnum(p["pe"], 1), txt)

    def test_a_table_that_differs_from_the_points_is_blocked(self):
        R = run()
        R["pe_table"] = copy.deepcopy(R["pe_table"])        # не тот же объект, что точки расчёта
        R["pe_table"]["points"][0]["pe"] += 1.0
        self.assertFalse(V.can_publish(R)[0])
        R = run()
        R["pe_table"] = copy.deepcopy(R["pe_table"])
        R["pe_table"]["points"].pop()
        self.assertFalse(V.can_publish(R)[0])
        R = run()
        del R["pe_table"]
        self.assertFalse(V.can_publish(R)[0])


class TestOneOffs(unittest.TestCase):
    """п. 2.5: чистая прибыль больше операционной более чем в 1,3 раза."""

    def test_boundary_exactly_1_3_is_no_warning_just_above_is(self):
        self.assertEqual(V.one_off_check(F(130.0, unit="USD"), F(100.0, unit="USD"))["status"], "ok")
        self.assertEqual(V.one_off_check(F(130.01, unit="USD"), F(100.0, unit="USD"))["status"], "warning")
        self.assertEqual(V.one_off_check(F(100.0, unit="USD"), F(100.0, unit="USD"))["status"], "ok")

    def test_unreadable_operating_income_is_a_named_line_not_a_pass(self):
        o = V.one_off_check(F(100.0, unit="USD"), V.refusal("MISSING_INPUT", "нет"))
        self.assertEqual(o["status"], "not_checked")
        self.assertEqual(o["line"], "проверка на разовые статьи не выполнена: операционная прибыль не прочитана")   # п. 2.5 дословно
        R = run(op_income=V.refusal("MISSING_INPUT", "нет"))
        self.assertEqual(R["status"], "OK")
        self.assertIn("Проверка на разовые статьи не выполнена: операционная прибыль не прочитана.", V.render_text(R))

    def test_warning_is_the_first_line_after_the_answer_and_does_not_change_the_valuation(self):
        a, b = run(op_income=F(500.0, unit="USD")), run(op_income=F(990.0, unit="USD"))
        self.assertEqual(a["intrinsic_value"], b["intrinsic_value"])
        lines = V.render_text(a).split("\n")
        self.assertTrue(lines[0].startswith("Ответ:"))
        self.assertEqual(lines[1], "Чистая прибыль намного больше операционной — в ней могут быть разовые статьи.")   # п. 2.5 дословно
        self.assertNotIn("разовые статьи", V.render_text(b))

    def test_a_forged_status_is_blocked(self):
        R = run(op_income=F(500.0, unit="USD"))
        R["one_offs"] = {"status": "ok", "line": None}
        self.assertFalse(V.can_publish(R)[0])


class TestNotComputedBlock(unittest.TestCase):
    """п. 1.10: при «не рассчитано» печатаются причина, величины остановки, возраст данных (п. 2.1) и строка п. 2.6;
    оценки, цен, уровней, порогов и чувствительности нет ни в блоке, ни в JSON."""

    CASES = {
        "CASH_NOT_CONFIRMED": dict(fcf=F(100.0, unit="USD")),
        "NO_EARNINGS": dict(eps=F(-1.5)),
        "PE_HISTORY_SHORT": dict(pe_5y=[20.0, 20.0], pe_10y=[20.0, 20.0]),
        "SHARES_IMPLAUSIBLE": dict(shares_window=F(0.25)),
        "NO_REVENUE_HISTORY": dict(rev_cagr_3y=V.refusal("INSUFFICIENT_HISTORY", "нет 3 лет"), rev_cagr_5y=V.refusal("INSUFFICIENT_HISTORY", "нет 5 лет")),
        "SHARES_HISTORY_SHORT": dict(shares_window=V.refusal("SHARES_HISTORY_SHORT", "мало истории числа акций: в ряду 2 значений")),
    }

    def test_json_keeps_data_age_and_permanent_line_and_nothing_priced(self):
        for code, kw in self.CASES.items():
            R = run(**kw)
            self.assertEqual(R["status"], "NOT_COMPUTED", code)
            self.assertEqual(R["data_age"]["fy_end"], "2025-12-31", code)
            self.assertEqual(R["data_age"]["days"], 338, code)
            self.assertEqual(R["permanent_line"], V.PERMANENT_LINE, code)
            for k in ("sensitivity", "pe_table", "one_offs"):
                self.assertNotIn(k, R, (code, k))
            for k in ("intrinsic_value", "buy_prices", "levels", "thresholds", "portfolio_state"):
                self.assertIsNone(R[k], (code, k))

    def test_human_block_has_age_and_permanent_line_and_no_valuation(self):
        txt = V.render_text(run(fcf=F(100.0, unit="USD"), fy_end="2025-01-01", as_of="2026-12-04"))
        self.assertIn("Возраст данных:", txt)
        self.assertIn("01.01.2025", txt)
        self.assertIn("прошло 702 дн.", txt)
        self.assertIn("Данным почти год", txt)                      # строка про 300 дней
        self.assertIn("вышло 2 квартальных", txt)
        self.assertIn(V.PERMANENT_LINE + ".", txt)                  # п. 2.6
        for bad in ("Оценка на акцию", "Цена покупки", "Цена закрытия", "дорого", "Что будет, если", "История множителя", "Расчёт по шагам"):
            self.assertNotIn(bad, txt)

    def test_unknown_quarterlies_are_named_in_the_refused_block(self):
        txt = V.render_text(run(fcf=F(100.0, unit="USD"), quarterlies=V.refusal("QUARTERS_UNKNOWN", "нет списка")))
        self.assertIn("Число квартальных отчётов после годового определить не удалось.", txt)

    def test_unknown_fiscal_year_end_is_a_named_line_not_a_gap(self):
        bad = V.refusal("SEC_READ_FAILED", "адаптер не ответил")
        I = base(sec_refusal=bad, fy_end=None, quarterlies=None)
        R = V.compute(I)
        self.assertEqual(R["status"], "NOT_COMPUTED")
        self.assertTrue(R["data_age"]["unreadable"])
        self.assertTrue(R["data_age"]["unreadable_line"].startswith("возраст данных определить не удалось: "))
        self.assertIn("адаптер не ответил", R["data_age"]["unreadable_line"])
        txt = V.render_text(R)
        self.assertIn("Возраст данных определить не удалось: отчётность не прочитана: адаптер не ответил.", txt)
        self.assertIn(V.PERMANENT_LINE + ".", txt)
        R2 = run(fcf=F(100.0, unit="USD"), fy_end=None)         # конец ФГ не определён, хотя отчётность прочитана
        self.assertIn("возраст данных определить не удалось: конец финансового года не определён", V.render_text(R2).lower())

    def test_guard_strips_priced_parts_from_a_not_computed_result(self):
        R = run(fcf=F(100.0, unit="USD"))
        R["sensitivity"] = [{"id": "x"}]
        R["one_offs"] = {"status": "ok", "line": None}
        R["pe_table"] = {"points": []}
        G = V.guarded(R)
        for k in ("sensitivity", "pe_table", "one_offs"):
            self.assertNotIn(k, G)
        self.assertEqual(G["permanent_line"], V.PERMANENT_LINE)
        R = run(fcf=F(100.0, unit="USD"))
        del R["permanent_line"]
        self.assertEqual(V.guarded(R)["permanent_line"], V.PERMANENT_LINE)
        R = run(fcf=F(100.0, unit="USD"))
        del R["data_age"]
        self.assertTrue(V.guarded(R)["data_age"]["unreadable"])

    def test_every_section_1_refusal_names_the_stopping_numbers(self):
        want = {"CASH_NOT_CONFIRMED": ["$100,00", "$1000,00"], "NO_EARNINGS": ["-$1,50"], "PE_HISTORY_SHORT": ["за 5 лет: 2", "за 10 лет: 2"],
                "SHARES_IMPLAUSIBLE": ["25,0 %"], "NO_REVENUE_HISTORY": ["нет 3 лет", "нет 5 лет"], "SHARES_HISTORY_SHORT": ["2 значений"]}
        for code, kw in self.CASES.items():
            R = run(**kw)
            self.assertTrue(refused(R, code), code)
            reason = [x["reason"] for x in R["refusals"] if x["refused"] == code][0]
            for w in want[code]:
                self.assertIn(w, reason, code)
            txt = V.render_text(R)
            for w in want[code]:
                self.assertIn(w, txt, code)

    def test_short_shares_series_reasons_carry_the_series_length(self):
        sh = [{"end": "2025-12-31", "val": 100.0}, {"end": "2024-12-31", "val": 101.0}]
        r = V._shares_change(sh, {"shares_chg_1y": V.refusal("X", "x")})
        self.assertIn("в ряду 2 значений", r["reason"])
        r = V._shares_last_year([{"end": "2025-12-31", "val": 100.0}], {"shares_chg_1y": V.refusal("X", "x")})
        self.assertIn("в ряду 1 значений", r["reason"])


class TestNetIncomeConsistency(unittest.TestCase):
    """аудит 2, п. 6: чистая прибыль не положительна при положительной прибыли на акцию -- отказ до деления."""

    WORDS = "чистая прибыль не положительна при положительной прибыли на акцию — данные не согласованы"

    def test_zero_net_income_is_a_named_refusal_not_a_division_by_zero(self):
        R = run(ni=F(0.0, unit="USD"))
        self.assertTrue(refused(R, "EARNINGS_UNREAD"))
        self.assertIn("прибыль не прочитана: " + self.WORDS, V.render_text(R))
        self.assertEqual(R["answer"], "NOT_COMPUTED")

    def test_negative_net_income_is_a_named_refusal_not_a_pass(self):
        R = run(ni=F(-500.0, unit="USD"), fcf=F(800.0, unit="USD"))
        self.assertTrue(refused(R, "EARNINGS_UNREAD"))
        self.assertFalse(refused(R, "CASH_NOT_CONFIRMED"))
        self.assertIn(self.WORDS, V.render_text(R))
        self.assertIsNone(R["intrinsic_value"])

    def test_positive_net_income_still_passes(self):
        self.assertEqual(run(ni=F(1.0, unit="USD"), fcf=F(1.0, unit="USD"))["status"], "OK")

    def test_earnings_check_is_refused_before_the_division(self):
        r, det = V.earnings_check(F(5.0), F(0.0, unit="USD"), F(10.0, unit="USD"))
        self.assertEqual(r[0]["refused"], "EARNINGS_UNREAD")
        self.assertEqual(det, {})

    def test_the_guard_blocks_a_forged_output_with_nonpositive_net_income(self):
        for ni in (0.0, -10.0):
            R = run()
            R["steps"]["net_income"] = ni
            R["steps"]["free_cash_flow"] = -50.0 if ni < 0 else 0.0     # 0 >= 0 * 1/2 и -50 >= -5: прежняя проверка пропустила бы
            self.assertFalse(V.can_publish(R)[0], ni)
            self.assertTrue(any("денежная проверка" in w for w in V.can_publish(R)[1]), ni)


class TestGuard(unittest.TestCase):
    def good(self):
        return run(dps0=F(1.0), dps_g3=F(0.05), dps_g5=F(0.05))

    def test_good_output_passes(self):
        ok, why = V.can_publish(self.good())
        self.assertTrue(ok, why)

    def test_output_with_a_refusal_is_blocked(self):
        R = self.good()
        R["refusals"].append(V.refusal("PE_HISTORY_SHORT", "мало"))
        self.assertFalse(V.can_publish(R)[0])

    def test_missing_or_wrong_law_version_is_blocked(self):
        for law in ({}, {"file": V.LAW_FILE}, {"file": "mailbox/OLD.md", "sha256": "a" * 64}, {"file": V.LAW_FILE, "sha256": "short"},
                    {"file": V.LAW_FILE, "sha256": "a" * 64}, {"file": "mailbox/DECISION_2026-12-07_VALUATION_RULES_v2.md", "sha256": LAW["sha256"]}):
            R = self.good()
            R["law"] = law
            self.assertFalse(V.can_publish(R)[0], law)

    def test_without_the_law_file_in_the_repository_the_answer_is_refused_by_name(self):
        empty = tempfile.mkdtemp()
        old = V.ROOT
        try:
            V.ROOT = empty
            R = V.compute(base(law={"file": V.LAW_FILE, "sha256": None}))
            self.assertEqual(R["status"], "NOT_COMPUTED")
            self.assertTrue(refused(R, "LAW_NOT_ACCEPTED"))
            self.assertIn("редакция 3 правил не принята", V.render_text(R))
            good = self.good()
            self.assertFalse(V.can_publish(good)[0])
            self.assertIn("редакция 3 правил не принята", V.can_publish(good)[1])
        finally:
            V.ROOT = old
            shutil.rmtree(empty, ignore_errors=True)

    def test_a_law_file_whose_hash_differs_from_the_output_is_blocked(self):
        R = self.good()
        with open(os.path.join(V.ROOT, V.LAW_FILE), "a", encoding="utf-8") as fh:
            fh.write("правка\n")
        try:
            self.assertFalse(V.can_publish(R)[0])
        finally:
            LAW.update(V.law_info())      # файл пробный: пересчитываем эталон, остальные тесты строят вход заново

    def test_missing_section1_input_is_blocked(self):
        for k in V.REQUIRED_INPUTS:
            R = self.good()
            del R["inputs"][k]
            self.assertFalse(V.can_publish(R)[0], k)
        R = self.good()
        R["inputs"]["growth_rate"]["source"] = ""
        self.assertFalse(V.can_publish(R)[0])

    def test_every_reported_number_needs_a_document_number(self):
        for k in V.REPORT_INPUTS:
            R = self.good()
            if R["inputs"][k].get("origin") == "assumption":
                continue
            R["inputs"][k]["accn"] = []
            self.assertFalse(V.can_publish(R)[0], k)

    def test_missing_any_part_of_section_2_is_blocked(self):
        for part in ("data_age", "sensitivity", "pe_table", "one_offs", "permanent_line"):
            R = self.good()
            del R[part]
            self.assertFalse(V.can_publish(R)[0], part)
        for k in V.STEP_KEYS:
            R = self.good()
            R["steps"].pop(k)
            self.assertFalse(V.can_publish(R)[0], k)
        R = self.good()
        R["sensitivity"].pop()
        self.assertFalse(V.can_publish(R)[0])
        R = self.good()
        R["permanent_line"] = "другая строка"
        self.assertFalse(V.can_publish(R)[0])
        R = self.good()
        R["data_age"]["quarterly_line"] = None
        R["data_age"]["quarterlies"] = None
        self.assertFalse(V.can_publish(R)[0])

    def test_a_sensitivity_row_is_never_skipped_silently_when_the_price_is_not_a_number(self):
        R = self.good()
        R["inputs"]["price"] = dict(R["inputs"]["price"], value="сто")
        why = V._section2_problems(R)
        self.assertEqual(len([w for w in why if "цена во входах не число" in w]), 3)       # по одной причине на каждую из трёх строк

    def test_a_stale_data_age_without_its_line_is_blocked(self):
        R = run(fy_end="2025-01-01")
        self.assertTrue(V.can_publish(R)[0])
        R["data_age"]["stale_line"] = None
        self.assertFalse(V.can_publish(R)[0])

    def test_answer_that_does_not_follow_from_value_is_blocked(self):
        R = self.good()
        R["answer"] = "BUY" if R["answer"] != "BUY" else "DONT_BUY"
        self.assertFalse(V.can_publish(R)[0])
        R = self.good()
        R["buy_prices"]["1.3"] += 1
        self.assertFalse(V.can_publish(R)[0])

    def test_a_cash_check_that_failed_cannot_be_published_even_if_forged_into_steps(self):
        R = self.good()
        R["steps"]["free_cash_flow"] = 100.0
        self.assertFalse(V.can_publish(R)[0])

    def test_text_with_answer_only_when_guard_passes(self):
        R = self.good()
        self.assertTrue(V.render_text(R).startswith("Ответ:"))
        R["refusals"].append(V.refusal("X", "причина"))
        self.assertTrue(V.render_text(R).startswith("Не рассчитано"))

    def test_law_hash_is_the_real_file_hash(self):
        info = V.law_info()
        path = os.path.join(V.ROOT, V.LAW_FILE)
        with open(path, "rb") as fh:
            self.assertEqual(info["sha256"], hashlib.sha256(fh.read()).hexdigest())
        self.assertEqual(info["file"], "mailbox/DECISION_2026-12-07_VALUATION_RULES_v3.md")
        # настоящий репозиторий: либо файл редакции 3 есть и хеш совпадает, либо его нет и хеша нет -- третьего не бывает
        real = os.path.join(_REAL_ROOT, V.LAW_FILE)
        old = V.ROOT
        try:
            V.ROOT = _REAL_ROOT
            got = V.law_info()
            if os.path.isfile(real):
                with open(real, "rb") as fh:
                    self.assertEqual(got["sha256"], hashlib.sha256(fh.read()).hexdigest())
            else:
                self.assertIsNone(got["sha256"])
        finally:
            V.ROOT = old


class TestAudit3(unittest.TestCase):
    """аудит 3: сборка thresholds (п. 1.14) и конец ФГ позже дня расчёта (п. 2.1)."""

    def test_thresholds_are_the_third_buy_price_the_valuation_and_the_two_levels_by_independent_arithmetic(self):
        R = run()
        iv = R["intrinsic_value"]
        self.assertEqual(R["thresholds"], {"buy": cents_of(iv / 1.3), "valuation": iv,
                                           "expensive": cents_of(iv * 1.2), "very_expensive": cents_of(iv * 1.4)})
        self.assertLess(R["thresholds"]["buy"], iv)
        self.assertLess(R["thresholds"]["expensive"], R["thresholds"]["very_expensive"])

    def test_the_guard_blocks_thresholds_that_disagree_with_prices_levels_and_valuation(self):
        for key, val in (("buy", 1.0), ("valuation", 1.0), ("expensive", 1.0), ("very_expensive", 1.0)):
            R = run()
            R["thresholds"][key] = val
            ok, why = V.can_publish(R)
            self.assertFalse(ok, key)
            self.assertIn("ответ, цены или уровни не сходятся с оценкой", why, key)
        R = run()
        R["thresholds"]["expensive"], R["thresholds"]["very_expensive"] = R["thresholds"]["very_expensive"], R["thresholds"]["expensive"]
        self.assertFalse(V.can_publish(R)[0])

    def test_fiscal_year_end_after_the_calculation_day_is_a_named_line_not_a_negative_age(self):
        B = V.age_block("2026-12-05", "2026-12-04", None)
        self.assertIsNone(B["days"])
        self.assertEqual(B["unreadable_line"], "возраст данных определить не удалось: конец финансового года позже дня расчёта")
        self.assertEqual(V.age_block("2026-12-04", "2026-12-04", None)["days"], 0)      # в день расчёта -- ещё не будущее

    def test_the_answer_with_such_a_date_is_not_published_and_the_reason_is_named(self):
        R = run(fy_end="2026-12-05")
        self.assertEqual(R["status"], "NOT_COMPUTED")
        self.assertIsNone(R["intrinsic_value"])
        self.assertIn("конец финансового года позже дня расчёта", " ".join(x["reason"] for x in R["refusals"]))
        self.assertIn("Возраст данных определить не удалось: конец финансового года позже дня расчёта", V.render_text(R))
        self.assertEqual(run(fy_end="2026-12-04")["status"], "OK")

    def test_the_guard_blocks_a_forged_output_with_a_negative_age(self):
        R = run()
        R["data_age"].update(fy_end="2026-12-10", days=-6, stale=False)
        ok, why = V.can_publish(R)
        self.assertFalse(ok)
        self.assertIn("возраст данных: конец финансового года позже дня расчёта", why)


class TestHumanBlock(unittest.TestCase):
    def good_text(self):
        return V.render_text(run(dps0=F(1.0), dps_g3=F(0.05), dps_g5=F(0.05)))

    def test_plain_russian_has_every_required_part_and_no_markup(self):
        txt = self.good_text()
        for bad in ("**", "`", "##", "BUY", "WAIT", "DONT_BUY", "NOT_COMPUTED", "PE_HISTORY"):
            self.assertNotIn(bad, txt)
        for need in ("Расчёт по шагам", "дорого", "очень дорого", "Возраст данных", "История множителя P/E", "Медианы",
                     "Модель не проверена на истории. Ответ верен только при выполнении её допущений", "Пороги цены"):
            self.assertIn(need, txt)

    def test_no_service_strings_in_the_human_block(self):
        """п. 2.7: путь к закону, контрольные суммы, имена полей и коды -- только в JSON."""
        for R in (run(dps0=F(1.0), dps_g3=F(0.05), dps_g5=F(0.05)), run(fcf=F(1.0, unit="USD")), run(eps=F(-1.0)),
                  run(op_income=V.refusal("MISSING_INPUT", "нет")), run(rev_cagr_3y=F(-0.05), rev_cagr_5y=F(-0.02))):
            txt = V.render_text(R)
            for bad in ("sha256", "mailbox/", "DECISION_", ".md", "intrinsic_value", "buy_prices", "pe_points", "eps_per_share",
                        "base_per_share", "price_adjusted", "accn", "steps", "thresholds", "LAW_UNDEFINED", "CASH_NOT_CONFIRMED",
                        "refused", "fy_end", "split_factor"):
                self.assertNotIn(bad, txt, bad)
        j, _ = V.render_outputs(run())
        self.assertIn("sha256", j)      # а в машинном выходе они есть
        self.assertIn(V.LAW_FILE, j)

    def test_decimal_comma_and_currency_sign(self):
        txt = self.good_text()
        self.assertIsNone(re.search(r"(?<![\d.])\d+\.\d+(?![\d.])", txt))      # даты дд.мм.гггг -- не числа
        self.assertIn("$", txt)
        self.assertEqual(V.usd(1234.5), "$1234,50")
        self.assertEqual(V.usd(-3.0), "-$3,00")
        self.assertEqual(V.usd_big(9.76e9), "$9,76 млрд")
        self.assertEqual(V.pct(0.0387, 2), "3,87 %")

    def test_numbers_in_text_are_the_numbers_of_the_output(self):
        R = run()
        txt = V.render_text(R)
        for k in ("1.1", "1.2", "1.3"):
            self.assertIn(V.usd(R["buy_prices"][k]), txt)
        self.assertIn(V.usd(R["intrinsic_value"]), txt)

    def test_steps_do_not_call_a_non_earnings_figure_earnings(self):
        txt = self.good_text()
        self.assertNotIn("прибыль десятого года", txt)
        self.assertIn("прибыль на акцию через 10 лет", txt)

    def test_refused_text_has_the_reason_in_plain_words_and_no_numbers_of_a_valuation(self):
        txt = V.render_text(run(fcf=F(100.0, unit="USD")))
        self.assertTrue(txt.startswith("Не рассчитано: прибыль не подтверждена деньгами"))
        self.assertIn("$100,00", txt)


class TestNoAI(unittest.TestCase):
    def test_module_imports_no_model_client(self):
        with open(os.path.join(REPO, "tools", "valuation.py"), encoding="utf-8") as fh:
            src = fh.read()
        for bad in ("llm_clients", "anthropic", "openai", "gemini"):
            self.assertIsNone(re.search(r"^\s*(import|from)\s+[^\n]*" + bad, src, re.M), bad)


if __name__ == "__main__":
    unittest.main()
