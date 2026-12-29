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


if __name__ == "__main__":
    unittest.main()
