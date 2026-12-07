"""tools/valuation.py: расчёт оценки, ответа и цен покупки по закону DECISION_2026-12-07_VALUATION_RULES_v2.

Всё на синтетике, без сети, ИИ не вызывается. Пины проверяют СВОЙСТВО (число сходится с независимым ручным расчётом
по закону, отказ вместо подстановки, граница -- ровно), а не форму текста. К каждому пину val-NN есть мутация в
tools/mutation_probe.py.
"""
import copy
import hashlib
import os
import re
import sys
import unittest

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, os.path.join(REPO, "tools", "guards"))

import valuation as V    # noqa: E402

LAW = {"file": V.LAW_FILE, "sha256": "ab" * 32}


def F(v, period="ФГ 2025-12-31"):
    return V.fact(v, "SEC", period, ["0000000000-26-000001"])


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
    I = {"ticker": "TST", "as_of": "2026-12-04", "law": dict(LAW),
         "price": V.fact(100.0, "Tiingo", "2026-12-04"), "price_currency": "USD", "report_currency": "USD",
         "eps": F(5.0), "fcf_per_share": F(4.0), "rev_cagr_3y": F(0.10), "rev_cagr_5y": F(0.12),
         "shares_change": F(-0.01), "dps0": F(0.0), "dps_g3": V.refusal("INSUFFICIENT_HISTORY", "нет"),
         "dps_g5": V.refusal("INSUFFICIENT_HISTORY", "нет"), "pe_5y": pe_pts(20), "pe_10y": pe_pts(20, 8), "pe_price_freshness_days": V.PE_PRICE_MAX_AGE_DAYS}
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


def run(**over):
    return V.compute(base(**over))


def refused(R, code):
    return any(x["refused"] == code for x in R["refusals"])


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
        R = run(rev_cagr_3y=F(0.15), rev_cagr_5y=F(0.15), eps=F(5.0), fcf_per_share=F(9.0))
        steps = R["steps"]["growth_by_year"]
        self.assertEqual(steps[:5], [0.15] * 5)
        self.assertAlmostEqual(steps[9], 0.04)
        self.assertTrue(all(steps[i] > steps[i + 1] for i in range(4, 9)))
        want = ref_iv(5.0, 0.15, 20.0, -0.01, 0.0, 0.0)
        self.assertAlmostEqual(R["intrinsic_value"], want, delta=0.011)

    def test_rate_below_4_percent_is_held_all_10_years(self):
        R = run(rev_cagr_3y=F(0.02), rev_cagr_5y=F(0.03), fcf_per_share=F(9.0))
        self.assertEqual(R["steps"]["growth_by_year"], [0.02] * 10)
        self.assertAlmostEqual(R["intrinsic_value"], ref_iv(5.0, 0.02, 20.0, -0.01, 0.0, 0.0), delta=0.011)

    def test_negative_rate_is_held_and_flagged_revenue_falls(self):
        R = run(rev_cagr_3y=F(-0.05), rev_cagr_5y=F(-0.02), fcf_per_share=F(9.0))
        self.assertEqual(R["steps"]["growth_by_year"], [-0.05] * 10)
        self.assertIn("выручка падает", R["notes"])
        self.assertAlmostEqual(R["intrinsic_value"], ref_iv(5.0, -0.05, 20.0, -0.01, 0.0, 0.0), delta=0.011)


class TestMultiple(unittest.TestCase):
    def test_smaller_of_medians(self):
        m, _, _, _ = V.exit_multiple(pe_pts(20, 5), pe_pts(25, 8))
        self.assertEqual(m, 20)
        m, _, _, _ = V.exit_multiple(pe_pts(26, 5), pe_pts(22, 8))
        self.assertEqual(m, 22)

    def test_cap_30(self):
        self.assertEqual(V.exit_multiple(pe_pts(35, 5), pe_pts(40, 8))[0], 30)

    def test_three_points_in_one_window_only_is_taken_with_note(self):
        m, notes, ref, _ = V.exit_multiple([20.0, 21.0], pe_pts(25, 8))
        self.assertEqual(m, 25)
        self.assertTrue(notes and not ref)

    def test_no_history_is_refusal_not_18(self):
        m, notes, ref, _ = V.exit_multiple([20.0, 21.0], [22.0])
        self.assertIsNone(m)
        self.assertEqual(ref[0]["refused"], "PE_HISTORY_SHORT")
        R = run(pe_5y=[], pe_10y=[])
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
    def test_missing_history_is_refusal_not_zero(self):
        R = run(shares_change=V.refusal("INSUFFICIENT_HISTORY", "нет"))
        self.assertTrue(refused(R, "NO_SHARES_HISTORY"))
        self.assertEqual(R["answer"], "NOT_COMPUTED")

    def test_more_than_20_percent_a_year_is_refusal_either_direction(self):
        for v in (0.2001, -0.2001):
            self.assertTrue(refused(run(shares_change=F(v)), "SHARES_IMPLAUSIBLE"), v)
        self.assertEqual(run(shares_change=F(0.20))["status"], "OK")

    def test_buyback_raises_and_issuance_lowers_value(self):
        a, b, c = (run(shares_change=F(x))["intrinsic_value"] for x in (-0.03, 0.0, 0.03))
        self.assertGreater(a, b)
        self.assertGreater(b, c)


class TestBase(unittest.TestCase):
    def test_smaller_of_two_valuations_decides(self):
        R = run(eps=F(5.0), fcf_per_share=F(3.0))
        both = R["steps"]["both_legs"]
        self.assertEqual(R["steps"]["base_leg"], "fcf_per_share")
        self.assertEqual(R["intrinsic_value"], min(both.values()))
        R2 = run(eps=F(3.0), fcf_per_share=F(5.0))
        self.assertEqual(R2["steps"]["base_leg"], "eps")
        self.assertEqual(R2["intrinsic_value"], min(R2["steps"]["both_legs"].values()))
        self.assertAlmostEqual(R["intrinsic_value"], ref_iv(3.0, 0.10, 20.0, -0.01, 0.0, 0.0), delta=0.011)

    def test_only_positive_leg_is_used_and_noted(self):
        for kw in (dict(eps=F(5.0), fcf_per_share=F(-3.0)), dict(eps=F(-1.0), fcf_per_share=F(5.0))):
            R = run(**kw)
            self.assertEqual(R["status"], "OK")
            self.assertEqual(list(R["steps"]["both_legs"]), [R["steps"]["base_leg"]])
            self.assertTrue(any("только одна" in n for n in R["notes"]))

    def test_neither_positive_is_refusal(self):
        for kw in (dict(eps=F(-1.0), fcf_per_share=F(-3.0)), dict(eps=F(0.0), fcf_per_share=F(0.0))):
            R = run(**kw)
            self.assertTrue(refused(R, "NO_EARNINGS"))
            self.assertEqual(R["answer"], "NOT_COMPUTED")

    def test_unknown_is_not_nonpositive(self):
        R = run(eps=V.refusal("MISSING_INPUT", "нет NI"), fcf_per_share=F(5.0))
        self.assertTrue(refused(R, "BASE_UNKNOWN"))
        self.assertEqual(R["answer"], "NOT_COMPUTED")

    def test_currency_mismatch_is_refusal(self):
        R = run(report_currency="DKK")
        self.assertTrue(refused(R, "DIFFERENT_CURRENCIES"))
        self.assertEqual(R["answer"], "NOT_COMPUTED")


class TestDividends(unittest.TestCase):
    def test_value_does_not_depend_on_price(self):
        a = run(dps0=F(2.0), price=V.fact(50.0, "Tiingo", "2026-12-04"))
        b = run(dps0=F(2.0), price=V.fact(400.0, "Tiingo", "2026-12-04"))
        self.assertEqual(a["intrinsic_value"], b["intrinsic_value"])
        self.assertEqual(a["buy_prices"], b["buy_prices"])
        self.assertNotEqual(a["answer"], b["answer"])      # цена меняет ответ, но не оценку

    def test_dividend_in_money_matches_hand_calculation(self):
        R = run(dps0=F(2.0), dps_g3=F(0.05), dps_g5=F(0.08), fcf_per_share=F(9.0))
        want = ref_iv(5.0, 0.10, 20.0, -0.01, 2.0, 0.05)
        self.assertAlmostEqual(R["intrinsic_value"], want, delta=0.011)
        self.assertGreater(R["intrinsic_value"], run(dps0=F(0.0), fcf_per_share=F(9.0))["intrinsic_value"])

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
    def test_boundaries_are_exact(self):
        self.assertEqual(V.decide(100.0, 120.0), "BUY")          # цена ровно = цене покупки (120 / 1,2)
        self.assertEqual(V.decide(100.01, 120.0), "WAIT")
        self.assertEqual(V.decide(120.0, 120.0), "WAIT")         # цена ровно = оценке
        self.assertEqual(V.decide(120.01, 120.0), "DONT_BUY")
        self.assertEqual(V.decide(50.0, 120.0), "BUY")

    def test_three_steps_divide_by_1_1_1_2_1_3(self):
        lad = V.ladder(132.0)
        self.assertEqual(lad["10"], 120.0)
        self.assertEqual(lad["20"], 110.0)
        self.assertAlmostEqual(lad["30"], 132.0 / 1.3, places=9)

    def test_active_step_is_20_and_cross_check_absence_is_stated(self):
        R = run()
        self.assertEqual(R["active_step_pct"], 20)
        self.assertEqual(R["cross_check"], "перекрёстной проверки не было")
        self.assertIn("перекрёстной проверки не было", V.render_text(R))
        p = R["buy_prices"]["20"]
        self.assertEqual(run(price=V.fact(p, "Tiingo", "2026-12-04"))["answer"], "BUY")

    def test_levels_plus_20_and_plus_40_percent(self):
        lv = V.levels(100.0)
        self.assertEqual(lv["expensive"], 120.0)
        self.assertEqual(lv["very_expensive"], 140.0)
        R = run()
        self.assertEqual(R["thresholds"]["expensive"], V.levels(R["intrinsic_value"])["expensive"])

    def test_every_refusal_removes_answer_prices_and_thresholds(self):
        bad = [dict(report_currency="EUR"), dict(pe_5y=[], pe_10y=[]), dict(shares_change=V.refusal("X", "нет")),
               dict(eps=F(-1.0), fcf_per_share=F(-1.0)), dict(dps0=V.refusal("X", "нет")),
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
            self.assertNotIn("Цены покупки", txt)
            self.assertFalse(V.can_publish(R)[0])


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
        for law in ({}, {"file": V.LAW_FILE}, {"file": "mailbox/OLD.md", "sha256": "a" * 64}, {"file": V.LAW_FILE, "sha256": "short"}):
            R = self.good()
            R["law"] = law
            self.assertFalse(V.can_publish(R)[0], law)

    def test_missing_section1_input_is_blocked(self):
        for k in V.REQUIRED_INPUTS:
            R = self.good()
            del R["inputs"][k]
            self.assertFalse(V.can_publish(R)[0], k)
        R = self.good()
        R["inputs"]["growth_rate"]["source"] = ""
        self.assertFalse(V.can_publish(R)[0])

    def test_answer_that_does_not_follow_from_value_is_blocked(self):
        R = self.good()
        R["answer"] = "BUY" if R["answer"] != "BUY" else "DONT_BUY"
        self.assertFalse(V.can_publish(R)[0])
        R = self.good()
        R["buy_prices"]["20"] += 1
        self.assertFalse(V.can_publish(R)[0])

    def test_text_with_answer_only_when_guard_passes(self):
        R = self.good()
        self.assertTrue(V.render_text(R).startswith("Ответ:"))
        R["refusals"].append(V.refusal("X", "причина"))
        self.assertTrue(V.render_text(R).startswith("Не рассчитано"))

    def test_law_hash_is_the_real_file_hash(self):
        info = V.law_info()
        path = os.path.join(REPO, "mailbox", "DECISION_2026-12-07_VALUATION_RULES_v2.md")
        with open(path, "rb") as fh:
            self.assertEqual(info["sha256"], hashlib.sha256(fh.read()).hexdigest())
        self.assertEqual(info["file"], V.LAW_FILE)


class TestHumanBlock(unittest.TestCase):
    def test_plain_russian_15_to_25_lines_no_markdown_no_codes(self):
        R = run(dps0=F(1.0), dps_g3=F(0.05), dps_g5=F(0.05))
        txt = V.render_text(R)
        lines = txt.rstrip("\n").split("\n")
        self.assertTrue(15 <= len(lines) <= 25, len(lines))
        for bad in ("**", "`", "|", "##", "BUY", "WAIT", "NOT_COMPUTED", "PE_HISTORY"):
            self.assertNotIn(bad, txt)
        for need in ("Расчёт по шагам", "действует", "дорого", "очень дорого", "VOO", "sha256"):
            self.assertIn(need, txt)

    def test_numbers_in_text_are_the_numbers_of_the_output(self):
        R = run()
        txt = V.render_text(R)
        for k in ("10", "20", "30"):
            self.assertIn("%.2f" % R["buy_prices"][k], txt)
        self.assertIn("%.2f" % R["intrinsic_value"], txt)


class TestNoAI(unittest.TestCase):
    def test_module_imports_no_model_client(self):
        with open(os.path.join(REPO, "tools", "valuation.py"), encoding="utf-8") as fh:
            src = fh.read()
        for bad in ("llm_clients", "anthropic", "openai", "gemini"):
            self.assertIsNone(re.search(r"^\s*(import|from)\s+[^\n]*" + bad, src, re.M), bad)


if __name__ == "__main__":
    unittest.main()
