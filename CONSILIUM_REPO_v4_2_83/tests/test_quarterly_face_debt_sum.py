"""#1372 tools/quarterly_facts.py -- сумма строк долга лицевой страницы (face_lines_sum), пометка неполноты, читатель в карточке. БЕЗ сети.

Образцы -- настоящие R-страницы SEC: AVGO 10-Q 2024-08-04 (обе строки с «lease» только в теге) и MELI 10-Q 2020-06-30 (клиентские деньги рядом).
Пины проверяют СВОЙСТВА: число = сумма строк одного столбца одной страницы; расхождение с фактом или итогом -- именованный отказ;
сомнение (одинаковый тег, итог вместо части) -- отказ; клиентские деньги не долг; подпись «net of current portion» ставит пометку.
"""
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_quarterly_face_debt as F    # noqa: E402

Q, T = F.Q, F.T
sample, page, debt = F.sample, F.page, F.debt
AP, TOTAL_CUR, LTD, ACN = F.AP, F.TOTAL_CUR, F.LTD, F.ACN
STB = ("Revolving line of credit", "LineOfCredit", [10, 10])
LT_FACT = {"LongTermDebtNoncurrent": 300_000_000}
AVGO_ACCN, AVGO_END = "0001730168-24-000099", "2024-08-04"
MELI_ACCN, MELI_END = "0001562762-20-000324", "2020-06-30"


class TestRealPages(unittest.TestCase):
    def test_property_avgo_two_lines_sum_with_every_line_named(self):
        r = debt({"LongTermDebtAndCapitalLeaseObligations": 66_798_000_000, "LongTermDebtAndCapitalLeaseObligationsCurrent": 3_161_000_000,
                  "LongTermDebtCurrent": 3_117_000_000}, {AVGO_ACCN: sample("AVGO_10Q_2024-08-04.htm")}, end=AVGO_END, accn=AVGO_ACCN)
        self.assertEqual((r["value"], r["state"], r["basis"]["kind"]), (69_959_000_000, "debt", "face_lines_sum"))
        lines = {x["tag"]: x for x in r["basis"]["lines"]}
        self.assertEqual(lines["LongTermDebtAndCapitalLeaseObligations"]["line"], "Long-term debt")
        self.assertEqual(lines["LongTermDebtAndCapitalLeaseObligationsCurrent"]["value"], 3_161_000_000)
        self.assertTrue(all(x["accn"] == AVGO_ACCN and x["fact_checked"] and x["lease_in_tag"] for x in lines.values()))

    def test_property_meli_takes_loans_lines_and_drops_client_money(self):
        r = debt({"LongTermLoansPayable": 610_899_000, "LoansPayableCurrent": 591_683_000}, {MELI_ACCN: sample("MELI_10Q_2020-06-30.htm")},
                 end=MELI_END, accn=MELI_ACCN)
        self.assertEqual(r["value"], 1_202_582_000)
        self.assertEqual({x["tag"] for x in r["basis"]["lines"]}, {"LongTermLoansPayable", "LoansPayableCurrent"})
        shown = {x["tag"] for x in r["face_page"]["liability_lines"]}
        self.assertIn("PayablesToCustomers", shown)       # строка клиентских денег на странице есть, в сумму не вошла
        self.assertNotIn("PayablesToCustomers", {x["tag"] for x in r["basis"]["lines"]})

    def test_property_meli_total_in_the_same_report_that_disagrees_refuses(self):
        r = debt({"LongTermLoansPayable": 610_899_000, "LoansPayableCurrent": 591_683_000, "LongTermDebtCurrent": 591_683_000, "DebtLongtermAndShorttermCombinedAmount": 1_500_000_000},
                 {MELI_ACCN: sample("MELI_10Q_2020-06-30.htm")}, end=MELI_END, accn=MELI_ACCN)
        self.assertEqual(r.name, Q.FACE_SUM_TOTAL)

    def test_property_meli_fact_that_disagrees_with_the_page_refuses(self):
        r = debt({"LongTermLoansPayable": 610_899_000, "LoansPayableCurrent": 500_000_000}, {MELI_ACCN: sample("MELI_10Q_2020-06-30.htm")},
                 end=MELI_END, accn=MELI_ACCN)
        self.assertEqual(r.name, Q.FACE_LINE_MISMATCH)


class TestSumRule(unittest.TestCase):
    def test_property_lt_plus_current_line_is_summed_and_page_only_line_is_marked(self):
        r = debt(LT_FACT, {ACN: page(AP, STB, TOTAL_CUR, LTD)})
        self.assertEqual((r["value"], r["basis"]["kind"]), (310_000_000, "face_lines_sum"))
        self.assertEqual([x["fact_checked"] for x in r["basis"]["lines"]], [True, False])     # у LineOfCredit факта нет -- число со страницы

    def test_property_total_within_one_percent_passes_and_is_recorded(self):
        r = debt(dict(LT_FACT, DebtLongtermAndShorttermCombinedAmount=311_000_000), {ACN: page(AP, STB, TOTAL_CUR, LTD)})
        self.assertEqual(r["basis"]["total_checked"][0]["tag"], "DebtLongtermAndShorttermCombinedAmount")

    def test_property_total_off_by_more_than_one_percent_refuses_with_name(self):
        r = debt(dict(LT_FACT, DebtLongtermAndShorttermCombinedAmount=330_000_000), {ACN: page(AP, STB, TOTAL_CUR, LTD)})
        self.assertEqual(r.name, Q.FACE_SUM_TOTAL)

    def test_property_fact_matching_within_half_a_unit_passes_beyond_refuses(self):
        r = debt(dict(LT_FACT, LineOfCredit=10_000_000), {ACN: page(AP, STB, TOTAL_CUR, LTD)})
        self.assertEqual(r["value"], 310_000_000)
        r = debt(dict(LT_FACT, LineOfCredit=10_600_000), {ACN: page(AP, STB, TOTAL_CUR, LTD)})
        self.assertEqual(r.name, Q.FACE_LINE_MISMATCH)

    def test_property_several_current_lines_are_summed(self):
        r = debt(LT_FACT, {ACN: page(AP, STB, ("Notes payable", "NotesPayableCurrent", [5, 5]), TOTAL_CUR, LTD)})
        self.assertEqual(r["value"], 315_000_000)

    def test_property_two_lt_lines_with_different_tags_are_summed(self):
        lt2 = ("Convertible notes, net", "ConvertibleNotesPayableNoncurrent", [100, 90])
        r = debt(LT_FACT, {ACN: page(AP, STB, TOTAL_CUR, LTD, lt2)})
        self.assertEqual(r["value"], 410_000_000)

    def test_property_two_lt_lines_with_the_same_tag_refuse(self):
        lt2 = ("Long-term debt (other)", "LongTermDebtNoncurrent", [100, 90])
        r = debt(LT_FACT, {ACN: page(AP, STB, TOTAL_CUR, LTD, lt2)})
        self.assertEqual(r.name, Q.FACE_LT_AMBIG)

    def test_property_a_line_equal_to_the_sum_of_the_others_is_a_possible_total_and_refuses(self):
        lt2 = ("Senior notes", "SeniorNotesNoncurrent", [100, 90])
        lt3 = ("Term loan", "LongTermLoansPayable", [200, 200])
        r = debt(LT_FACT, {ACN: page(AP, STB, TOTAL_CUR, lt2, lt3, LTD)})
        self.assertEqual(r.name, Q.FACE_LT_AMBIG)

    def test_property_a_total_tag_is_not_a_part(self):
        lt2 = ("Debt, all instruments", "LongTermDebt", [5, 5])
        r = debt(LT_FACT, {ACN: page(AP, STB, TOTAL_CUR, LTD, lt2)})
        self.assertEqual(r.name, Q.FACE_LT_AMBIG)

    def test_property_all_zero_lines_do_not_assert_no_debt(self):
        z = ("Short-term borrowings", "ShortTermBorrowings", [0, 0])
        r = debt({"LongTermDebtNoncurrent": 0}, {ACN: page(AP, z, TOTAL_CUR, ("Long-term debt", "LongTermDebtNoncurrent", [0, 0]))})
        self.assertIsInstance(r, Q.Refuse)
        self.assertEqual(r.name, Q.FACE_ZERO_SINGLE)

    def test_property_no_current_line_keeps_the_single_line_rule(self):
        r = debt(LT_FACT, {ACN: F.GOOD})
        self.assertEqual(r["basis"]["kind"], "single_balance_line")

    def test_property_finance_lease_named_in_the_label_is_never_summed(self):
        r = debt(LT_FACT, {ACN: page(AP, ("Current debt and finance leases", "LongTermDebtCurrent", [10, 10]), TOTAL_CUR, LTD)})
        self.assertEqual(r.name, Q.FACE_CUR_LINE)


class TestMayBeInOther(unittest.TestCase):
    def test_property_label_net_of_current_portion_sets_the_flag_with_reason(self):
        for label in ("Long-term debt, net of current portion", "Long-term debt, less current maturities", "Long-term debt, excluding current portion"):
            r = debt(LT_FACT, {ACN: page(AP, TOTAL_CUR, ("%s" % label, "LongTermDebtNoncurrent", [300, 290]))})
            self.assertEqual(r[Q.MAY_BE_IN_OTHER][0]["reason"], "label_says_current_portion_exists", label)
            self.assertEqual(r[Q.MAY_BE_IN_OTHER][0]["line"], label)

    def test_property_plain_label_without_other_current_line_has_no_flag(self):
        r = debt(LT_FACT, {ACN: page(AP, TOTAL_CUR, LTD)})
        self.assertNotIn(Q.MAY_BE_IN_OTHER, r)

    def test_property_accounts_payable_and_accrued_liabilities_sets_the_flag_like_accrued_other(self):
        mixed = ("Accounts payable and accrued liabilities", "AccountsPayableAndAccruedLiabilitiesCurrent", [50, 40])
        r = debt(LT_FACT, {ACN: page(mixed, TOTAL_CUR, LTD)})
        self.assertEqual([x["line"] for x in r[Q.MAY_BE_IN_OTHER]], ["Accounts payable and accrued liabilities"])
        self.assertEqual(r[Q.MAY_BE_IN_OTHER][0]["reason"], "other_current_liabilities_line_on_balance")

    def test_property_plain_accounts_payable_is_not_flagged(self):
        r = debt(LT_FACT, {ACN: page(AP, TOTAL_CUR, LTD)})
        self.assertNotIn(Q.MAY_BE_IN_OTHER, r)


class TestSumReachesTheFile(unittest.TestCase):
    def test_property_basis_lines_and_lease_inside_reach_the_cell(self):
        r = debt({"LongTermDebtAndCapitalLeaseObligations": 66_798_000_000, "LongTermDebtAndCapitalLeaseObligationsCurrent": 3_161_000_000,
                  "FinanceLeaseLiabilityCurrent": 44_000_000}, {AVGO_ACCN: sample("AVGO_10Q_2024-08-04.htm")}, end=AVGO_END, accn=AVGO_ACCN)
        out = Q._number(r)
        self.assertEqual(out["basis"]["kind"], "face_lines_sum")
        self.assertEqual(out["finance_lease_inside_lines"][0]["included_in_lines"], True)
        self.assertNotIn("excluded_leases", out)


class TestParValueTotalMinusDiscount(unittest.TestCase):
    """(#1384) Итог отчёта -- по номиналу, строки баланса -- по балансовой стоимости. Образец: AVGO 10-Q 2025-02-02 (числа из XBRL того отчёта;
    страница собрана по этим числам, настоящей R-страницы этой даты в tests/fixtures нет)."""
    ACN2, END2 = "0001730168-25-000021", "2025-02-02"
    DISC = "DebtInstrumentUnamortizedDiscountPremiumAndDebtIssuanceCostsNet"
    PAGE = staticmethod(lambda: F.make_page(
        F.ASSETS + [("Current liabilities:", "LiabilitiesCurrentAbstract", [None, None]), AP, ("Short-term debt", "DebtCurrent", [5653, 5000]),
                    TOTAL_CUR, ("Long-term debt", "LongTermDebtAndCapitalLeaseObligations", [60926, 60000])] + F.EQUITY,
        dates=("Feb. 2, 2025", "Nov. 3, 2024")))

    def run_it(self, total, disc, **kw):
        tags = {"LongTermDebtAndCapitalLeaseObligations": 60_926_000_000, "DebtCurrent": 5_653_000_000,
                "DebtLongtermAndShorttermCombinedAmount": total}
        if disc is not None:
            tags[self.DISC] = disc
        return debt(tags, {self.ACN2: self.PAGE()}, end=self.END2, accn=self.ACN2)

    def test_property_page_sum_matches_total_less_discount_and_both_are_recorded(self):
        r = self.run_it(68_757_000_000, -2_192_000_000)
        self.assertEqual((r["value"], r["state"]), (66_579_000_000, "debt"))     # число -- сумма строк страницы, не подставленный итог
        c = r["basis"]["total_checked"][0]
        self.assertEqual((c["value"], c["discount_value"], c["total_less_discount"]), (68_757_000_000, -2_192_000_000, 66_565_000_000))

    def test_property_discount_sign_does_not_matter_it_always_lowers_par(self):
        self.assertEqual(self.run_it(68_757_000_000, 2_192_000_000)["value"], 66_579_000_000)

    def test_property_no_discount_tag_in_the_report_refuses_as_before(self):
        self.assertEqual(self.run_it(68_757_000_000, None).name, Q.FACE_SUM_TOTAL)

    def test_property_discount_that_does_not_close_the_gap_refuses(self):
        self.assertEqual(self.run_it(68_757_000_000, -500_000_000).name, Q.FACE_SUM_TOTAL)

    def test_property_total_matching_without_discount_does_not_need_the_discount(self):
        r = self.run_it(66_600_000_000, None)
        self.assertNotIn("discount_tag", r["basis"]["total_checked"][0])

    def test_property_discount_from_another_report_is_not_used(self):
        tags = {"LongTermDebtAndCapitalLeaseObligations": 60_926_000_000, "DebtCurrent": 5_653_000_000, "DebtLongtermAndShorttermCombinedAmount": 68_757_000_000}
        f = T.facts(dict({t: ("USD", [dict(T.fact(None, self.END2, v, "Q1"), accn=self.ACN2)]) for t, v in tags.items()},
                         **{self.DISC: ("USD", [dict(T.fact(None, self.END2, -2_192_000_000, "Q1"), accn="0000000000-25-000001")])}))
        try:
            r = Q._debt(f, self.END2, F.face_of({self.ACN2: self.PAGE()}, hint=self.ACN2))
        except Q.Refuse as e:
            r = e
        self.assertEqual(r.name, Q.FACE_SUM_TOTAL)


if __name__ == "__main__":
    unittest.main()
