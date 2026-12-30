"""#1410 tools/quarterly_facts.py -- собственный капитал (equity) и краткосрочные вложения по лицевой странице баланса. БЕЗ сети.

Образцы: настоящие R-страницы SEC (tests/fixtures/balance_pages: AVGO, MRVL -- строки вложений на балансе нет; INTU -- строка есть, тег иной)
и придуманные (make_page). Пины проверяют СВОЙСТВА: отрицательный капитал -- число; капитал с долей меньшинства не выдаётся за капитал
акционеров без флага; «строки на балансе нет» (no_line) и «строка есть, тег не прочитан» -- РАЗНЫЕ состояния; ни одно из них не число и не ноль.
"""
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_quarterly_facts as T            # noqa: E402
import test_quarterly_face_debt as D        # noqa: E402

Q = T.Q
END = "2025-03-31"
ACN = "0000000009-25-000001"
AVGO_ACCN, AVGO_END = "0001730168-26-000094", "2026-11-01"
INTU_ACCN, INTU_END = "0000896878-26-000045", "2026-10-31"
MRVL_ACCN, MRVL_END = "0001835632-26-000034", "2026-10-31"


def eq(tags, end=END):
    try:
        return Q._equity(D.fx(tags, end), end)
    except Q.Refuse as r:
        return r


def asset_page(*assets, cur_total=True, dates=("Mar. 31, 2025", "Dec. 31, 2024")):
    rows = [("Current assets:", "AssetsCurrentAbstract", [None, None])] + list(assets)
    if cur_total:
        rows.append(("Total current assets", "AssetsCurrent", [500, 450]))
    rows += [("Property and equipment, net", "PropertyPlantAndEquipmentNet", [400, 380]), D.ASSETS[0]]
    return D.make_page(rows + [("Current liabilities:", "LiabilitiesCurrentAbstract", [None, None]), D.AP, D.TOTAL_CUR] + D.EQUITY, dates=dates)


CASH = ("Cash and cash equivalents", "CashAndCashEquivalentsAtCarryingValue", [200, 150])
AR = ("Accounts receivable", "AccountsReceivableNetCurrent", [100, 90])


def sti(pages, end=END, accn=ACN, old="нет факта на конец периода"):
    try:
        Q._sti_face_refusal(D.face_of(pages, hint=accn), accn, end, old)
    except Q.Refuse as r:
        return r
    raise AssertionError("отказ обязан быть: число вложений из страницы не берётся")


class TestEquity(unittest.TestCase):
    def test_property_parent_equity_is_taken_without_flag(self):
        r = eq({"StockholdersEquity": 400})
        self.assertEqual((r["value"], r["basis"]["kind"], "flag" in r), (400, "parent", False))

    def test_property_negative_equity_is_a_number_not_a_refusal(self):
        r = eq({"StockholdersEquity": -1250})
        self.assertNotIsInstance(r, Q.Refuse)
        self.assertEqual(r["value"], -1250)

    def test_property_with_noncontrolling_interest_only_is_taken_with_a_visible_flag(self):
        r = eq({"StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest": 777})
        self.assertEqual(r["value"], 777)
        self.assertEqual(r["flag"], "вместе с долей меньшинства")
        self.assertEqual(r["basis"]["kind"], "including_noncontrolling_interest")

    def test_property_both_tags_present_parent_wins_and_no_flag(self):
        r = eq({"StockholdersEquity": 400, "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest": 450})
        self.assertEqual((r["value"], "flag" in r), (400, False))

    def test_property_no_fact_is_a_named_refusal_never_zero(self):
        r = eq({"Liabilities": 5})
        self.assertIsInstance(r, Q.Refuse)
        self.assertEqual(r.name, "equity_not_found")

    def test_property_zero_equity_reported_by_the_filer_is_kept_as_a_number(self):
        self.assertEqual(eq({"StockholdersEquity": 0})["value"], 0)

    def test_property_two_values_filed_the_same_day_are_a_refusal(self):
        rows = [dict(T.fact(None, END, 1, "Q1")), dict(T.fact(None, END, 2, "Q1"))]
        try:
            r = Q._equity(T.facts({"StockholdersEquity": ("USD", rows)}), END)
        except Q.Refuse as e:
            r = e
        self.assertIsInstance(r, Q.Refuse)

    def test_property_end_to_end_the_field_is_in_every_quarter_with_provenance_and_flag_in_the_file(self):
        fx = T.base_facts(StockholdersEquity=("USD", [T.fact(None, e, v, w) for e, v, w in
                                                      ((T.Q1E, -5, "Q1"), (T.Q2E, 6, "Q2"))]),
                          StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest=("USD", [T.fact(None, T.Q3E, 7, "Q3")]))
        res = T.run(fx)
        by = {q["period_end"]: q["fields"]["equity"] for q in res["quarters"]}
        self.assertEqual((by[T.Q1E]["value"], by[T.Q1E]["accn"], by[T.Q1E]["tag"]), (-5, T.ACC["Q1"], "StockholdersEquity"))
        self.assertEqual((by[T.Q3E]["value"], by[T.Q3E]["flag"]), (7, "вместе с долей меньшинства"))
        self.assertEqual(by[T.Q4E]["refusal"]["name"], "equity_not_found")
        self.assertNotIn("flag", by[T.Q2E])


class TestShortTermInvestmentsFace(unittest.TestCase):
    def test_property_real_avgo_page_without_the_line_is_no_line_with_the_page_accession_and_no_number(self):
        r = sti({AVGO_ACCN: D.sample("AVGO_10Q_2026-11-01.htm")}, end=AVGO_END, accn=AVGO_ACCN)
        self.assertEqual((r.name, r.extra["state"], r.extra["accn"]), (Q.STI_NO_LINE, "no_line", AVGO_ACCN))
        self.assertEqual(r.extra["face_page"]["accn"], AVGO_ACCN)
        self.assertIn("НЕ ноль", str(r))
        self.assertIn("Cash and cash equivalents", [x["label"] for x in r.extra["face_page"]["current_asset_lines"]])

    def test_property_real_mrvl_page_without_the_line_is_no_line(self):
        r = sti({MRVL_ACCN: D.sample("MRVL_10Q_2026-10-31.htm")}, end=MRVL_END, accn=MRVL_ACCN)
        self.assertEqual((r.name, r.extra["state"]), (Q.STI_NO_LINE, "no_line"))

    def test_property_real_intu_page_with_an_unread_tag_is_line_not_read_with_the_label(self):
        r = sti({INTU_ACCN: D.sample("INTU_10Q_2026-10-31.htm")}, end=INTU_END, accn=INTU_ACCN)
        self.assertEqual((r.name, r.extra["state"]), (Q.STI_LINE_NOT_READ, "line_not_read"))
        self.assertNotEqual(r.extra["state"], "no_line")
        self.assertEqual([x["label"] for x in r.extra["lines"]][:1], ["Investments"])
        self.assertIn("«Investments»", str(r))

    def test_property_a_line_with_an_unusual_label_is_never_declared_missing(self):
        # «Short-term deposits» -- подпись не из списка слов про вложения целиком, но слово deposit есть: строка есть, отказ line_not_read
        r = sti({ACN: asset_page(CASH, ("Short-term deposits", "OtherAssetsCurrent", [30, 20]), AR)})
        self.assertEqual(r.extra["state"], "line_not_read")

    def test_property_a_noncurrent_investment_line_does_not_count_as_a_short_term_line(self):
        page = D.make_page([("Current assets:", "AssetsCurrentAbstract", [None, None]), CASH, AR, ("Total current assets", "AssetsCurrent", [500, 450]),
                            ("Long-term investments", "LongTermInvestments", [60, 50]), D.ASSETS[0]]
                           + [("Current liabilities:", "LiabilitiesCurrentAbstract", [None, None]), D.AP, D.TOTAL_CUR] + D.EQUITY)
        r = sti({ACN: page})
        self.assertEqual(r.extra["state"], "no_line")

    def test_property_combined_cash_and_investments_line_is_a_line_that_cannot_be_split(self):
        r = sti({ACN: asset_page(("Cash, cash equivalents and marketable securities", "CashCashEquivalentsAndShortTermInvestments", [230, 170]), AR)})
        self.assertEqual(r.extra["state"], "line_not_read")

    def test_property_unreadable_page_is_not_read_state_never_no_line(self):
        r = sti({ACN: "<html>нет таблицы</html>"})
        self.assertEqual(r.name, "debt_face_page_unreadable")
        self.assertNotEqual((r.extra or {}).get("state"), "no_line")

    def test_property_missing_page_reader_error_is_not_read_state(self):
        r = sti({})            # KeyError при чтении страницы
        self.assertNotEqual((r.extra or {}).get("state"), "no_line")

    def test_property_no_accession_for_the_date_is_not_read_state(self):
        try:
            Q._sti_face_refusal(D.face_of({}, hint=None), None, END, "нет факта на конец периода")
        except Q.Refuse as r:
            self.assertNotEqual((r.extra or {}).get("state"), "no_line")
        else:
            self.fail("ждали отказ")

    def test_property_end_to_end_pass_replaces_only_no_fact_refusals_and_never_touches_numbers(self):
        calls = []     # страницы читаются и для долга; здесь важно только, что клетка с числом осталась числом
        fx = T.base_facts(MarketableSecuritiesCurrent=("USD", [T.fact(None, T.Q2E, 42, "Q2")]))
        deps = T.deps_for({"T": fx})
        col = {"Q1": "Apr. 28, 2024", "Q2": "Jul. 28, 2024", "Q3": "Oct. 27, 2024", "FY": "Jan. 26, 2025"}
        pages = {T.ACC[k]: asset_page(CASH, AR, dates=(col[k], "Jan. 28, 2024")) for k in col}
        deps["face_page"] = lambda cik, accn: (calls.append(accn), (Q.parse_face_page(pages[accn]), "fixture://" + accn))[1]
        res = Q.build_company("T", T.AS_OF, 4, deps)
        by = {q["period_end"]: q["fields"]["short_term_investments"] for q in res["quarters"]}
        self.assertEqual(by[T.Q2E]["value"], 42)                                    # число не тронуто
        self.assertNotIn("refusal", by[T.Q2E])
        self.assertEqual(by[T.Q1E]["refusal"]["name"], Q.STI_NO_LINE)
        self.assertEqual(by[T.Q1E]["refusal"]["accn"], T.ACC["Q1"])
        for q in res["quarters"]:
            self.assertNotEqual(q["fields"]["short_term_investments"].get("value"), 0)

    def test_property_without_a_page_reader_the_old_refusal_stays_unnamed(self):
        res = T.run(T.base_facts())
        r = qby_ref(res, T.Q1E)
        self.assertNotIn("name", r)
        self.assertNotIn("state", r)


def qby_ref(res, end):
    return T.qby(res, end)["fields"]["short_term_investments"]["refusal"]


if __name__ == "__main__":
    unittest.main()
