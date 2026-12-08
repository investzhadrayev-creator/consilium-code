"""tools/valuation_v4.py: чистые правила редакции 4 (DECISION_2026-12-08_VALUATION_RULES_v4), часть 1 задачи #669.
Без сети. Пины проверяют СВОЙСТВО (число сходится с ручным расчётом по закону, отказ вместо подстановки, граница -- ровно).
К каждому пину есть мутация в tools/mutation_probe.py (v4-NN)."""
import os
import sys
import unittest

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))
import valuation_v4 as V   # noqa: E402

A = V.ABSENT


class TestConstants(unittest.TestCase):          # п. 0.12
    def test_exact_constants(self):
        self.assertAlmostEqual(V.T_A, 3.105848208, 8)
        self.assertAlmostEqual(V.A_A, (1 - 1 / 1.12 ** 10) / 0.12, 12)
        self.assertAlmostEqual(V.C_A, 15 / 1.12 ** 10, 12)
        self.assertAlmostEqual(V.T_B, 6.191736422, 8)
        self.assertNotEqual(V.A_A, 5.65)         # не округлённое значение из текста


class TestRounding(unittest.TestCase):           # п. 0.13
    def test_half_up(self):
        self.assertEqual(V.cents(0.125), 0.13)
        self.assertEqual(V.cents(2.675), 2.68)   # float 2.675 < 2.675 точно; закон -- по записи числа
        self.assertEqual(V.cents(1.004), 1.0)


class TestPerShareAndGrowth(unittest.TestCase):  # пп. 0.4, 0.10
    def test_split_after_year_divides(self):
        self.assertAlmostEqual(V.per_share(1000, 100, (4, 2)), 1000 / 800)

    def test_missing_input_is_none_not_zero(self):
        self.assertIsNone(V.per_share(None, 100))
        self.assertIsNone(V.per_share(10, 0))

    def test_growth_uses_k_th_root_between_T_and_T_minus_K(self):
        self.assertAlmostEqual(V.growth_k(200, 100, 5), 2 ** 0.2 - 1)

    def test_growth_undefined_when_not_positive(self):
        self.assertIsNone(V.growth_k(100, 0, 3))
        self.assertIsNone(V.growth_k(-1, 5, 3))


class TestSelectEngine(unittest.TestCase):       # пп. 1.2–1.5
    def sel(self, eps, sic=3571, k=True):
        return V.select_engine(sic, k, eps)

    def test_three_profitable_years_engine_A(self):
        self.assertEqual(self.sel([3, 2, 1]), "A")

    def test_loss_in_one_of_three_years_engine_B(self):
        for eps in ([3, -1, 2], [3, 2, -1], [-1, 2, 3], [3, 2, 0]):
            self.assertEqual(self.sel(eps), "B", eps)

    def test_less_than_three_years_loss_last_is_B(self):
        self.assertEqual(self.sel([-1, A, A]), "B")
        self.assertEqual(self.sel([-1, 2, A]), "B")

    def test_less_than_three_years_profit_is_refusal(self):
        for eps in ([1, A, A], [1, 2, A]):
            r = self.sel(eps)
            self.assertTrue(V.is_ref(r), eps)
            self.assertEqual(r["refused"], "HISTORY_SHORT")

    def test_unread_earnings(self):
        self.assertEqual(self.sel([None, 1, 1])["refused"], "EARNINGS_UNREAD")
        self.assertEqual(self.sel([1, None, 1])["refused"], "EARNINGS_UNREAD")      # отчёт есть, прибыли нет
        self.assertEqual(self.sel([1, 1, None])["refused"], "EARNINGS_UNREAD")

    def test_financial_sic_ranges_are_inclusive(self):
        for sic in (6000, 6499, 6700, 6799):
            self.assertEqual(self.sel([1, 1, 1], sic)["refused"], "FINANCIAL", sic)
        for sic in (5999, 6500, 6699, 6800):
            self.assertEqual(self.sel([1, 1, 1], sic), "A", sic)

    def test_no_sic_and_no_10k_refused_before_anything(self):
        self.assertEqual(self.sel([1, 1, 1], None)["refused"], "SIC_UNKNOWN")
        self.assertEqual(self.sel([-1, -1, -1], 3571, False)["refused"], "NO_10K")


class TestBase(unittest.TestCase):               # п. 2.2, 3.5
    OK = {"fires_base": False, "line": None}

    def test_e1_over_1_5_e3_strict(self):
        e0, why = V.base_e0(15, 10, 100, 100, self.OK)
        self.assertEqual((e0, why), (15, []))                       # ровно 1,5 -- условие не срабатывает
        e0, why = V.base_e0(15.01, 10, 100, 100, self.OK)
        self.assertEqual(e0, 10)
        self.assertEqual(len(why), 1)

    def test_fcf_below_half_net_income_strict(self):
        self.assertEqual(V.base_e0(9, 8, 50, 100, self.OK)[0], 9)   # ровно половина -- база E1
        e0, why = V.base_e0(10, 9, 49, 100, self.OK)
        self.assertEqual(e0, 9)
        self.assertTrue(why)

    def test_one_off_warning_forces_min(self):
        w = V.one_off_check(131, 100)
        e0, why = V.base_e0(5, 9, 100, 100, w)
        self.assertEqual(e0, 5)                                     # min(5, 9) = 5
        e0, why = V.base_e0(6, 5, 100, 100, w)                      # 6 не больше 1,5×5 -- сработало только (в)
        self.assertEqual(e0, 5)
        self.assertEqual(len(why), 1)

    def test_base_is_e1_when_no_condition(self):
        self.assertEqual(V.base_e0(9, 10, 100, 100, self.OK)[0], 9)

    def test_missing_input_refuses(self):
        self.assertTrue(V.is_ref(V.base_e0(None, 1, 1, 1, self.OK)[0]))
        self.assertTrue(V.is_ref(V.base_e0(1, 1, None, 1, self.OK)[0]))

    def test_one_off_boundaries(self):
        self.assertEqual(V.one_off_check(130, 100)["status"], "ok")                 # ровно 1,3 -- нет
        self.assertEqual(V.one_off_check(131, 100)["status"], "warning")
        self.assertEqual(V.one_off_check(5, -1)["status"], "loss")
        self.assertEqual(V.one_off_check(5, 0)["status"], "loss")                   # операционная прибыль ровно ноль -- не положительна
        self.assertEqual(V.one_off_check(0, -1)["status"], "ok")                    # чистая прибыль не положительна -- предупреждения нет
        self.assertEqual(V.one_off_check(-5, -1)["status"], "ok")
        nc = V.one_off_check(5, None)
        self.assertEqual(nc["status"], "not_checked")
        self.assertTrue(nc["fires_base"])                                           # не прочитано -- условие (в) сработало


class TestCashCheck(unittest.TestCase):          # п. 2.3, 0.11
    def test_exactly_half_passes_below_refuses(self):
        r, rows = V.cash_check([100, 100, 100], [60, 60, 60], [10, 10, 10])      # поток 150, прибыль 300
        self.assertIsNone(r)
        r, rows = V.cash_check([100, 100, 100], [59, 60, 60], [10, 10, 10])
        self.assertEqual(r["refused"], "CASH_NOT_CONFIRMED")
        self.assertEqual(len(rows), 3)                                           # печатается по годам

    def test_undefined_flow_any_year_refuses_by_name(self):
        r, _ = V.cash_check([100, 100, 100], [90, None, 90], [1, 1, 1])
        self.assertEqual(r["refused"], "FCF_UNDEFINED")
        r, _ = V.cash_check([100, 100, 100], [90, 90, 90], [1, 1, None])
        self.assertEqual(r["refused"], "FCF_UNDEFINED")

    def test_capex_taken_as_positive_outflow(self):
        self.assertEqual(V.free_cash_flow(100, -30), 70)
        self.assertEqual(V.free_cash_flow(100, 30), 70)
        self.assertIsNone(V.free_cash_flow(100, None))


class TestGrowth(unittest.TestCase):             # п. 2.5
    def test_smallest_of_four(self):
        r = V.growth_g(0.10, 0.08, 0.12, 0.06)
        self.assertEqual(r["g"], 0.06)
        r = V.growth_g(0.10, 0.02, 0.12, 0.06)
        self.assertEqual(r["g"], 0.02)

    def test_no_revenue_rate_refuses_even_with_eps_rates(self):
        self.assertEqual(V.growth_g(0.1, 0.1, None, None)["refused"], "NO_GROWTH_HISTORY")

    def test_revenue_only_note(self):
        r = V.growth_g(None, None, 0.1, 0.2)
        self.assertTrue(r["revenue_only"])
        self.assertIn("только по выручке", r["line"])

    def test_cap_15(self):
        r = V.growth_g(0.4, 0.5, 0.3, 0.2)
        self.assertEqual(r["g"], 0.15)
        self.assertTrue(r["capped"])

    def test_negative_goes_zero_with_fact_and_flag(self):
        r = V.growth_g(0.1, -0.03, 0.1, 0.1)
        self.assertEqual(r["g"], 0.0)
        self.assertTrue(r["negative"])
        self.assertIn("-3.0", r["line"])                                         # фактическое значение напечатано

    def test_eps_negative_alone_makes_buy_impossible(self):
        r = V.growth_g(-0.5, 0.1, 0.1, 0.1)
        res = V.answer_a(1.0, 100.0, 76.92, 50.0, r["negative"], False, False)
        self.assertNotEqual(res["answer"], "BUY")


class TestDividend(unittest.TestCase):           # п. 2.6
    def test_branches(self):
        self.assertEqual(V.dividend_d(1.0, None, 5.0), (1.0, None))                # выплата
        self.assertEqual(V.dividend_d(None, 0.8, 5.0), (0.8, None))                # объявленный
        self.assertEqual(V.dividend_d(1.0, 0.8, 5.0), (1.0, None))                 # выплата приоритетнее
        self.assertEqual(V.dividend_d(2.0, None, 1.5)[0], 1.5)                     # не больше потока
        self.assertEqual(V.dividend_d(2.0, None, -1.0)[0], 0.0)                    # не ниже нуля
        d, note = V.dividend_d(None, None, 5.0)
        self.assertEqual(d, 0.0)
        self.assertIn("не включён", note)                                          # исключение из п. 0.8 помечено

    def test_dividend_without_fcf_is_refusal_not_zero(self):
        self.assertTrue(V.is_ref(V.dividend_d(1.0, None, None)[0]))


class TestValuation(unittest.TestCase):          # пп. 2.4, 2.7, 2.8
    def test_v1(self):
        self.assertAlmostEqual(V.v1(1.2), 10.0)

    def test_v2_hand_calc(self):
        e0, g, d = 2.0, 0.10, 0.5
        want = 2.0 * 1.1 ** 10 * 15 / 1.12 ** 10 + 0.5 * (1 - 1 / 1.12 ** 10) / 0.12
        self.assertAlmostEqual(V.v2(e0, g, d), want, 9)

    def test_valuation_is_larger_and_buy_price_over_1_3(self):
        v, buy = V.valuation(10.0, 20.0)
        self.assertEqual((v, buy), (20.0, 15.38))
        v, buy = V.valuation(30.0, 20.0)
        self.assertEqual(v, 30.0)


class TestAnswerA(unittest.TestCase):            # п. 2.9
    def ans(self, price, g_neg=False, dw=False, du=False, oo=None):
        return V.answer_a(price, 13.0, 10.0, 8.0, g_neg, dw, du, oo)

    def test_boundaries_equal_to_rounded(self):
        self.assertEqual(self.ans(10.0)["answer"], "BUY")
        self.assertEqual(self.ans(10.004)["answer"], "BUY")      # округлённая цена 10,00
        self.assertEqual(self.ans(10.01)["answer"], "WAIT")
        self.assertEqual(self.ans(13.0)["answer"], "WAIT")
        self.assertEqual(self.ans(13.01)["answer"], "DONT_BUY")

    def test_negative_growth_below_buy_price_is_wait_with_line(self):
        r = self.ans(9.0, g_neg=True)
        self.assertEqual(r["answer"], "WAIT")
        self.assertTrue(any("падение прекратится" in x for x in r["lines"]))

    def test_no_growth_line_only_for_buy_at_or_below_v1(self):
        self.assertTrue(any("за рост вы не платите" in x for x in self.ans(8.0)["lines"]))
        self.assertFalse(any("за рост вы не платите" in x for x in self.ans(8.01)["lines"]))

    def test_caveats_only_on_buy(self):
        r = self.ans(9.0, dw=True, du=True)
        self.assertIn("внимание: высокий долг, в расчётной цене он не вычтен", r["lines"])
        self.assertIn("внимание: долг не определён", r["lines"])
        r = self.ans(11.0, dw=True, du=True)
        self.assertFalse(any(x.startswith("внимание") for x in r["lines"]))

    def test_order_one_off_first_then_caveats(self):
        r = self.ans(9.0, dw=True, du=True, oo="предупреждение")
        self.assertEqual(r["lines"][0], "предупреждение")
        i_dw = r["lines"].index("внимание: высокий долг, в расчётной цене он не вычтен")
        self.assertGreater(i_dw, 0)


class TestRecalc(unittest.TestCase):             # п. 2.13
    def test_engine_B_always_refuses(self):
        r = V.recalc_allowed("B", 0, False, False, True)
        self.assertEqual(r["refused"], "NEED_NEW_CALC")
        self.assertIn("движка Б", r["reason"])                       # отказ именно по движку, а не по другой причине

    def test_engine_A_conditions(self):
        self.assertIsNone(V.recalc_allowed("A", 30, False, False, True))
        self.assertTrue(V.is_ref(V.recalc_allowed("A", 31, False, False, True)))
        self.assertTrue(V.is_ref(V.recalc_allowed("A", 1, True, False, True)))
        self.assertTrue(V.is_ref(V.recalc_allowed("A", 1, False, True, True)))
        self.assertTrue(V.is_ref(V.recalc_allowed("A", 1, False, False, False)))


class TestReference(unittest.TestCase):          # раздел 3
    def test_implied_growth_roundtrip(self):
        e0, g, d = 2.0, 0.07, 0.4
        price = e0 * (1 + g) ** 10 * V.C_A + d * V.A_A
        got, line = V.implied_growth(price, d, e0)
        self.assertAlmostEqual(got, g, 9)

    def test_implied_growth_dividends_only(self):
        got, line = V.implied_growth(1.0, 1.0, 1.0)
        self.assertIsNone(got)
        self.assertIn("одни дивиденды", line)

    def test_strict_ruler_min_of_two_over_0_12(self):
        v, label = V.strict_ruler([1, 1, 1, 1, 1], [2, 2, 2, 2, 2])
        self.assertAlmostEqual(v, 1 / 0.12)
        v, _ = V.strict_ruler([2] * 5, [1] * 5)
        self.assertAlmostEqual(v, 1 / 0.12)
        self.assertEqual(V.strict_ruler([1] * 4, [1] * 4)[0], None)
        self.assertEqual(V.strict_ruler([1] * 5, [-1] * 5)[0], None)

    def test_data_age_threshold(self):
        self.assertIsNone(V.data_age(300)["line"])
        self.assertIn("почти год", V.data_age(301)["line"])
        self.assertIsNone(V.data_age(-1)["days"])


class TestQualityPanel(unittest.TestCase):       # п. 3.6
    def test_k1_median_and_short_history(self):
        r = V.k1_roic([10, 20, 30, 40, 50], [150] * 5, [50] * 5)
        self.assertAlmostEqual(r["median"], 0.30)
        self.assertEqual(V.k1_roic([10, 10], [100, 100], [0, 0])["why"], "не определено: мало истории")

    def test_k1_nonpositive_denominator_is_undefined_not_zero(self):
        r = V.k1_roic([10, 10, 10, 10, 10], [100, 100, 100, 100, 100], [100, 0, 0, 0, 0])
        self.assertIsNone(r["rows"][0]["value"])
        self.assertEqual(r["years"], 4)

    def test_k2_last_and_median(self):
        r = V.k2_gross_profit_to_assets([100, 90, 60], [50, 50, 50], [200, 200, 200])
        self.assertAlmostEqual(r["last"]["value"], 0.25)
        self.assertAlmostEqual(r["median"], 0.20)                    # значения .25, .20, .05: медиана .20, среднее .167

    def test_k3_loss_years_warning(self):
        r = V.k3_operating_margin([10, -5, 20, 30, 40], [100] * 5)
        self.assertEqual((r["min"], r["max"], r["loss_years"]), (-0.05, 0.4, 1))
        self.assertTrue(r["warn_loss"])

    def test_k4(self):
        self.assertAlmostEqual(V.k4_cash_share([5, 5, 5], [10, 10, 10])["value"], 0.5)
        self.assertIsNone(V.k4_cash_share([5, 5, 5], [-10, 1, 1])["value"])

    def test_k5_branches(self):
        self.assertTrue(V.k5_debt(None, 5, [1, 1, 1])["undefined"])
        self.assertEqual(V.k5_debt(5, 5, [1, 1, 1])["text"], "чистого долга нет")
        r = V.k5_debt(60, 0, [10, 10, 10])
        self.assertAlmostEqual(r["years"], 6.0)
        self.assertTrue(r["warn"])
        self.assertFalse(V.k5_debt(50, 0, [10, 10, 10])["warn"])               # ровно 5 лет -- не больше
        r = V.k5_debt(10, 0, [-1, -1, 1])
        self.assertTrue(r["warn"])
        self.assertIn("не покрывает", r["text"])

    def test_k6_and_warning(self):
        sh = [110, 105, 104, 103, 102, 100]
        r = V.k6_dilution(sh)
        self.assertAlmostEqual(r["last_year"], 110 / 105 - 1)
        self.assertAlmostEqual(r["g5"], 1.1 ** 0.2 - 1)
        self.assertTrue(r["warn"])
        self.assertFalse(V.k6_dilution([90, 91, 92, 93, 94, 100])["warn"])

    def test_no_one_word_quality_verdict(self):
        P = V.quality_panel([10] * 5, [100] * 5, [50] * 5, [100] * 5, [10] * 5, [1] * 3, [1] * 3, 0, 5, [100] * 6)
        self.assertIsNone(P["verdict_word"])


def rec(t, op, cap, debt, cash, k1, d="2026-12-01"):
    return {"ticker": t, "op_income": op, "market_cap": cap, "debt": debt, "cash": cash, "k1": k1, "calc_date": d}


class TestRankList(unittest.TestCase):           # п. 3.7
    def test_sum_of_places_and_tie_breaks(self):
        rs = [rec("B", 10, 100, 0, 0, 0.2), rec("A", 10, 100, 0, 0, 0.2), rec("C", 5, 100, 0, 0, 0.3)]
        r = V.rank_list(rs, "2026-12-08")
        order = [x["ticker"] for x in r["ranked"]]
        self.assertEqual(order, ["A", "B", "C"])                       # A и B равны по всему -- по тикеру; C: места 3 и 1 (сумма 4)
        self.assertEqual(r["ranked"][0]["places"], (1, 2))
        self.assertEqual(r["ranked"][2]["places"], (3, 1))

    def test_equal_values_share_place_and_skip(self):
        rs = [rec("A", 10, 100, 0, 0, 0.2), rec("B", 10, 100, 0, 0, 0.2), rec("C", 1, 100, 0, 0, 0.1)]
        r = V.rank_list(rs, "2026-12-08")
        self.assertEqual({x["ticker"]: x["places"][0] for x in r["ranked"]}, {"A": 1, "B": 1, "C": 3})

    def test_exclusions_named(self):
        rs = [rec("A", 10, 100, 0, 0, 0.2), rec("N", -1, 100, 0, 0, 0.2), rec("D", 1, 10, 50, 0, 0.2),
              rec("Z", 1, 10, 0, 50, 0.2), rec("U", 1, None, 0, 0, 0.2), rec("K", 1, 10, 0, 0, -0.1)]
        r = V.rank_list(rs, "2026-12-08")
        why = {x["ticker"]: x["reason"] for x in r["excluded"]}
        self.assertIn("знаменатель", why["Z"])
        self.assertEqual(set(why), {"N", "Z", "U", "K"})
        self.assertEqual(r["M"], 2)

    def test_tie_on_sum_goes_to_earn_yield_then_ticker(self):
        rs = [rec("Z", 10, 100, 0, 0, 0.1), rec("A", 5, 100, 0, 0, 0.2)]     # у Z лучше доходность, у A лучше отдача: суммы равны
        r = V.rank_list(rs, "2026-12-08")
        self.assertEqual([x["ticker"] for x in r["ranked"]], ["Z", "A"])

    def test_stale_record_not_entered(self):
        r = V.rank_list([rec("A", 10, 100, 0, 0, 0.2, "2026-11-08"), rec("B", 10, 100, 0, 0, 0.2, "2026-11-07")], "2026-12-08")
        self.assertEqual([x["ticker"] for x in r["ranked"]], ["A"])
        self.assertEqual(r["excluded"][0]["reason"], "не вошла: расчёт устарел")

    def test_place_line_without_list_is_named(self):
        self.assertEqual(V.place_line(None, "A", 2025), V.NO_RANK_LINE)
        r = V.rank_list([rec("A", 10, 100, 0, 0, 0.2)], "2026-12-08")
        self.assertIn("место 1 из 1", V.place_line(r, "A", 2025))


class TestEngineBParts(unittest.TestCase):       # раздел 4
    def test_subtype(self):
        self.assertEqual(V.subtype([5, 5, 5], 100), "WITH_REVENUE")                   # ровно 5 % капитализации
        self.assertEqual(V.subtype([4.99, 5, 5], 100), "LOW_REVENUE")
        self.assertEqual(V.subtype([50, 50, 0], 100), "LOW_REVENUE")                  # не положительна в одном из трёх
        self.assertEqual(V.subtype([50, 50], 100), "LOW_REVENUE")                     # мало истории
        self.assertEqual(V.subtype([None, 5, 5], 100)["refused"], "REVENUE_UNREAD")

    def test_net_cash(self):
        self.assertEqual(V.net_cash_per_share(100, 40, 10), 6.0)
        self.assertIsNone(V.net_cash_per_share(100, None, 10))

    def test_burn_larger_of_year_and_three_year_average(self):
        b = V.burn([-10, -40, -40], [20, 20, 20], 90)               # расходы: 30, 60, 60 -> среднее 50 > 30
        self.assertEqual(b["burn"], 50)
        self.assertEqual(b["life_years"], 90 / 50)
        b = V.burn([-100, -10, -10], [0, 0, 0], 90)                 # 100, 10, 10 -> среднее 40 < 100
        self.assertEqual(b["burn"], 100)

    def test_burn_negative_year_clamped_to_zero_and_no_burn_line(self):
        b = V.burn([50, 50, 50], [10, 10, 10], 90)
        self.assertEqual(b["burn"], 0)
        self.assertIsNone(b["life_years"])
        self.assertIn("срок жизни не считается", b["life_line"])

    def test_burn_fewer_than_three_years_noted_and_undefined_refuses(self):
        b = V.burn([-10, None, None], [0, None, None], 90)
        self.assertEqual(b["burn"], 10)
        self.assertIn("три года", b["note"])
        self.assertEqual(V.burn([None, 1, 1], [1, 1, 1], 9)["refused"], "FCF_UNDEFINED")
        self.assertEqual(V.burn([1, 1, 1], [None, 1, 1], 9)["refused"], "FCF_UNDEFINED")

    def test_dilution_takes_larger_and_floors_a_at_zero(self):
        r = V.dilution([100, 90, 90, 80], 5, 100)                    # (а) рост за 3 года, (б) 5 %
        self.assertAlmostEqual(r["a"], (100 / 80) ** (1 / 3) - 1)
        self.assertEqual(r["d"], max(r["a"], 0.05))
        r = V.dilution([80, 90, 90, 100], 5, 100)                    # акции сокращаются: (а) = 0, берётся (б)
        self.assertEqual(r["a"], 0.0)
        self.assertEqual(r["d"], 0.05)

    def test_dilution_longest_available_and_no_history_note(self):
        r = V.dilution([121, 110, 100], 0, 100)                      # 2 года
        self.assertAlmostEqual(r["a"], 0.1)
        r = V.dilution([100], 5, 100)
        self.assertIsNone(r["a"])
        self.assertIn("истории числа акций нет", r["note"])
        self.assertEqual(r["d"], 0.05)

    def test_margin_branches(self):
        M = lambda sub, gm, read=True: V.target_margin(sub, gm, read)["M"]
        F = V.Fraction
        self.assertEqual(M("LOW_REVENUE", None, False), F(10, 100))
        self.assertEqual(M("WITH_REVENUE", 0.199), F(10, 100))
        self.assertEqual(M("WITH_REVENUE", 0.20), F(15, 100))
        self.assertEqual(M("WITH_REVENUE", 0.499), F(15, 100))
        self.assertEqual(M("WITH_REVENUE", 0.50), F(20, 100))

    def test_margin_not_selected_cases(self):
        T = V.target_margin
        self.assertIsNone(T("WITH_REVENUE", None, False)["M"])
        self.assertIsNone(T("WITH_REVENUE", 0.0, True)["M"])
        self.assertIn("не положительна", T("WITH_REVENUE", 0.0, True)["why"])
        self.assertIsNone(T("WITH_REVENUE", -0.1, True)["M"])
        self.assertIsNone(T("WITH_REVENUE", 0.10, True)["M"])        # M = 10 % не меньше валовой 10 %
        self.assertIsNone(T("WITH_REVENUE", 0.05, True)["M"])        # M = 10 % > 5 %
        self.assertIsNotNone(T("WITH_REVENUE", 0.1001, True)["M"])
        self.assertIn("не меньше", T("WITH_REVENUE", 0.10, True)["why"])

    def test_required_revenue_formula(self):
        self.assertAlmostEqual(V.required_revenue(10.0, 100.0, V.Fraction(10, 100)), 10.0 * 1.2 ** 10 * 100.0 / (15 * 0.1))
        n, x = V.required_growth(1000.0, 100.0)
        self.assertEqual(n, 10.0)
        self.assertAlmostEqual(x, 10 ** 0.1 - 1)

    def test_inverse_table_four_margins(self):
        t = V.inverse_table(10.0, 100.0, 50.0, "WITH_REVENUE")
        self.assertEqual([r["M"] for r in t], [0.10, 0.15, 0.20, 0.30])
        self.assertIn("N", t[0])
        self.assertNotIn("N", V.inverse_table(10.0, 100.0, 50.0, "LOW_REVENUE")[0])

    def test_compare_growth(self):
        self.assertIsNone(V.compare_growth(10, 9, None, 0.5))
        self.assertEqual(V.compare_growth(10, 9, 0.9, 0.5)["g"], 0.25)       # потолок 25 %
        self.assertEqual(V.compare_growth(10, 9, -0.2, 0.5)["g"], 0.0)       # не ниже нуля
        self.assertEqual(V.compare_growth(8, 9, 0.2, 0.5)["g"], 0.0)         # выручка упала -- 0
        self.assertFalse(V.compare_growth(10, 9, 0.2, 0.2)["x_gt_g"])        # X = g -- не выше
        self.assertTrue(V.compare_growth(10, 9, 0.2, 0.21)["x_gt_g"])

    def test_high_risk_each_condition_alone(self):
        ok = dict(life_years=5, debt=0, cash=100, burn_amt=10, d=0.05, gross_margin=0.4, sub="WITH_REVENUE")
        self.assertEqual(V.high_risk(**ok), [])
        for ch in ({"life_years": 1.99}, {"debt": None}, {"debt": 101}, {"d": 0.1501}, {"gross_margin": 0.0},
                   {"gross_margin": -0.1}, {"sub": "LOW_REVENUE"}):
            self.assertEqual(len(V.high_risk(**dict(ok, **ch))), 1, ch)
        self.assertEqual(V.high_risk(**dict(ok, gross_margin=None)), [])     # маржа не прочитана -- не риск (п. 4.11)
        self.assertEqual(V.high_risk(**dict(ok, life_years=2)), [])          # ровно 2 года -- не риск
        self.assertEqual(V.high_risk(**dict(ok, d=0.15)), [])                # ровно 15 % -- не риск
        self.assertEqual(V.high_risk(**dict(ok, debt=101, burn_amt=0)), [])  # долг больше денег, но расхода нет

    def test_answer_order_and_no_buy_word(self):
        M = {"M": V.Fraction(15, 100), "why": None}
        none = {"M": None, "why": "валовая маржа не положительна"}
        cmp_hi, cmp_lo = {"g": 0.1, "x_gt_g": True}, {"g": 0.1, "x_gt_g": False}
        self.assertEqual(V.answer_b(["риск"], none, None)["answer"], "SPEC_HIGH_RISK")            # риск раньше остального
        self.assertEqual(V.answer_b([], none, None)["answer"], "SPEC_NO_COMPARISON")
        self.assertEqual(V.answer_b([], M, None)["answer"], "SPEC_NO_COMPARISON")
        self.assertEqual(V.answer_b([], M, cmp_hi)["answer"], "SPEC_REQUIRED_ABOVE")
        self.assertEqual(V.answer_b([], M, cmp_lo)["answer"], "SPEC_REQUIRED_NOT_ABOVE")

    def test_special_line(self):
        self.assertIsNotNone(V.special_line_b(11.0, 10.0, 0))
        self.assertIsNone(V.special_line_b(10.0, 10.0, 0))
        self.assertIsNone(V.special_line_b(11.0, 10.0, 1))
        self.assertIsNone(V.special_line_b(None, 10.0, 0))


class TestEngineBWhole(unittest.TestCase):
    def run_b(self, **kw):
        a = dict(price=10.0, s0=100.0, rev3=[200.0, 150.0, 100.0, 60.0], cogs_t=100.0, ocf3=[-10.0, -10.0, -10.0],
                 capex3=[5.0, 5.0, 5.0], cash=500.0, debt=0.0, shares=[100.0, 98.0, 96.0, 94.0])
        a.update(kw)
        return V.engine_b(**a)

    def walk(self, o):
        if isinstance(o, dict):
            for k, v in o.items():
                yield k
                yield from self.walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                yield from self.walk(v)
        elif isinstance(o, str):
            yield o

    def test_no_buy_word_and_no_buy_price_anywhere_in_output(self):
        for kw in ({}, {"cogs_t": None}, {"debt": None}, {"rev3": [1.0, 1.0, 1.0, 1.0]}, {"cash": 1.0}):
            o = self.run_b(**kw)
            texts = [str(x) for x in self.walk(o)]
            self.assertFalse(any("покупать" in t.lower() for t in texts if t not in V.LINE_B_PERMANENT), kw)
            self.assertFalse(any(k in ("buy_price", "buy_prices", "buy") for k in texts), kw)

    def test_with_revenue_full_path(self):
        o = self.run_b()
        self.assertEqual(o["status"], "OK")
        self.assertEqual(o["subtype"], "WITH_REVENUE")
        self.assertAlmostEqual(o["gross_margin"], 0.5)
        self.assertEqual(o["margin"]["M"], V.Fraction(20, 100))
        self.assertGreater(o["dilution"]["d"], 0)
        self.assertAlmostEqual(o["s10"], 100.0 * (1 + o["dilution"]["d"]) ** 10)
        self.assertAlmostEqual(o["r10"], 10.0 * V.T_B * o["s10"] / (15 * 0.2))
        self.assertIsNotNone(o["cmp"])

    def test_high_risk_skips_comparison(self):
        o = self.run_b(cash=1.0)
        self.assertTrue(o["risk"])
        self.assertIsNone(o["cmp"])
        self.assertEqual(o["answer"]["answer"], "SPEC_HIGH_RISK")

    def test_unread_cogs_is_not_high_risk(self):
        o = self.run_b(cogs_t=None)
        self.assertEqual(o["status"], "OK")
        self.assertIsNone(o["gross_margin"])
        self.assertEqual(o["risk"], [])
        self.assertEqual(o["answer"]["answer"], "SPEC_NO_COMPARISON")
        self.assertIn("себестоимость не прочитана", o["answer"]["text"])

    def test_unread_revenue_not_computed(self):
        o = self.run_b(rev3=[None, 1.0, 1.0, 1.0])
        self.assertEqual(o["status"], "NOT_COMPUTED")
        self.assertNotIn("answer", o)

    def test_permanent_lines_present(self):
        o = self.run_b()
        self.assertEqual(len(o["permanent_lines"]), 4)
        self.assertEqual(o["permanent_lines"][-1], V.LINE_P39)


class TestPublicationGuardPieces(unittest.TestCase):   # пп. 0.7, 7.1
    def test_law_file_absent_refuses_and_present_with_hash_accepts(self):
        import hashlib
        import shutil
        import tempfile
        d = tempfile.mkdtemp()
        try:
            law = {"file": V.LAW_V4_FILE, "sha256": "x"}
            self.assertFalse(V.law_accepted(law, d))                      # файла нет -- отказ
            os.makedirs(os.path.join(d, "mailbox"))
            with open(os.path.join(d, V.LAW_V4_FILE), "wb") as fh:
                fh.write(b"law")
            self.assertFalse(V.law_accepted(law, d))                      # хэш не тот
            law["sha256"] = hashlib.sha256(b"law").hexdigest()
            self.assertTrue(V.law_accepted(law, d))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_real_repo_has_no_v4_law_file_yet_or_it_is_the_one_named(self):
        self.assertEqual(V.LAW_V4_FILE, "mailbox/DECISION_2026-12-08_VALUATION_RULES_v4.md")

    def test_no_price_thresholds_for_daily_check(self):
        t = V.daily_check_thresholds()
        self.assertIsNone(t["value"])
        self.assertEqual(t["reason"], "редакция опытная, п. 7.1")


if __name__ == "__main__":
    unittest.main()
