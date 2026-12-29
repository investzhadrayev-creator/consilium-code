"""#1365 tools/quarterly_facts.py -- долг по лицевой странице баланса того же отчёта. consumer-tests, БЕЗ сети.

Образцы страниц -- настоящие R-страницы SEC (tests/fixtures/balance_pages: META 10-Q 2025-03-31, DASH 10-Q 2025-06-30,
PLTR 10-Q 2025-06-30) и придуманные (make_page) для отрицательных случаев. Пины проверяют СВОЙСТВА: число выдаётся только когда на
странице есть строка долгосрочного долга и нет НИ ОДНОЙ строки краткосрочного долга; недостающая часть нулём не подставляется;
«на странице нет строки долга» -- отдельное состояние, не no_debt; страница не прочиталась -- отказ с именем.
"""
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_quarterly_facts as T    # noqa: E402

Q = T.Q
FIX = os.path.join(HERE, "fixtures", "balance_pages")
META_ACCN, META_END = "0001326801-25-000054", "2025-03-31"
DASH_ACCN, DASH_END = "0001792789-25-000012", "2025-06-30"
PLTR_ACCN, PLTR_END = "0001321655-25-000106", "2025-06-30"


def sample(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


def make_page(rows, dates=("Mar. 31, 2025", "Dec. 31, 2024"), title="BALANCE SHEETS - USD ($)", units="$ in Millions", footnote_td=False):
    """Придуманная R-страница в формате SEC. rows: (label, tag|None, [значения по столбцам, None -- пусто])."""
    h = ['<table class="report"><tr><th class="tl"><div><strong>%s<br> %s</strong></div></th>' % (title, units)]
    h += ['<th class="th"><div>%s</div></th>' % d for d in dates] + ["</tr>"]
    for label, tag, vals in rows:
        a = ('<a class="a" onclick="Show.showAR( this, \'defref_us-gaap_%s\', window );">%s</a>' % (tag, label)) if tag else label
        h.append('<tr class="re"><td class="pl " valign="top">%s</td>' % a)
        if footnote_td:
            h.append('<td class="th"><sup></sup></td>')
        for v in vals:
            h.append('<td class="nump">%s<span></span></td>' % ("&#160;" if v is None else "{:,}".format(v)))
        h.append("</tr>")
    return "\n".join(h) + "</table>"


ASSETS = [("Total assets", "Assets", [1000, 900])]
EQUITY = [("Stockholders' equity:", "StockholdersEquityAbstract", [None, None]), ("Total equity", "StockholdersEquity", [400, 380])]


def page(*liab):
    return make_page(ASSETS + [("Current liabilities:", "LiabilitiesCurrentAbstract", [None, None])] + list(liab) + EQUITY)


AP = ("Accounts payable", "AccountsPayableCurrent", [50, 40])
TOTAL_CUR = ("Total current liabilities", "LiabilitiesCurrent", [70, 60])
LTD = ("Long-term debt", "LongTermDebtNoncurrent", [300, 290])
LEASE = ("Operating lease liabilities, non-current", "OperatingLeaseLiabilityNoncurrent", [20, 20])
OTHER_CUR = ("Accrued expenses and other current liabilities", "AccruedLiabilitiesCurrent", [20, 20])
OTHER_NC = ("Other liabilities", "OtherLiabilitiesNoncurrent", [9, 9])
GOOD = page(AP, OTHER_CUR, TOTAL_CUR, LTD, LEASE, OTHER_NC)
END = "2025-03-31"
ACN = "0000000009-25-000001"


def face_of(pages, calls=None, hint=None):
    def read(accn):
        if calls is not None:
            calls.append(accn)
        return Q.parse_face_page(pages[accn]), "fixture://" + accn      # KeyError -- страницы нет
    return {"read": read, "cache": {}, "hint": hint}


def fx(tags, end=END, accn=ACN):
    return T.facts({t: ("USD", [dict(T.fact(None, end, v, "Q1"), accn=accn)]) for t, v in tags.items()})


def debt(tags, pages, end=END, accn=ACN, face=True):
    try:
        return Q._debt(fx(tags, end, accn), end, face_of(pages, hint=accn) if face else None)
    except Q.Refuse as r:
        return r


class TestRealPages(unittest.TestCase):
    def test_property_meta_lt_only_takes_the_noncurrent_line_and_names_the_lines(self):
        r = Q._debt(fx({"LongTermDebtNoncurrent": 28829000000}, META_END, META_ACCN), META_END,
                    face_of({META_ACCN: sample("META_10Q_2025-03-31.htm")}))
        self.assertEqual((r["value"], r["state"]), (28829000000, "debt"))
        self.assertEqual(r["basis"]["kind"], "single_balance_line")
        self.assertEqual(r["face_page"]["accn"], META_ACCN)
        lines = {(x["label"], x["tag"]) for x in r["face_page"]["liability_lines"]}
        self.assertIn(("Long-term debt", "LongTermDebtNoncurrent"), lines)
        self.assertIn(("Accounts payable", "AccountsPayableTradeCurrent"), lines)
        # недостающая часть НЕ подставлена нулём: источник один, роли «current» нет
        self.assertEqual([s_["tag"] for s_ in r["sources"]], ["LongTermDebtNoncurrent"])

    def test_property_meta_current_part_may_be_in_other_is_flagged_with_the_line_name_and_number_still_given(self):
        r = Q._debt(fx({"LongTermDebtNoncurrent": 28829000000}, META_END, META_ACCN), META_END,
                    face_of({META_ACCN: sample("META_10Q_2025-03-31.htm")}))
        names = [x["line"] for x in r[Q.MAY_BE_IN_OTHER]]
        self.assertEqual(names, ["Accrued expenses and other current liabilities"])      # «Other liabilities» не краткосрочная -- не помечена
        self.assertEqual(r["value"], 28829000000)

    def test_property_meta_comparative_column_is_read_by_date_not_by_position(self):
        r = Q._debt(fx({"LongTermDebtNoncurrent": 28826000000}, "2024-12-31", META_ACCN), "2024-12-31",
                    face_of({META_ACCN: sample("META_10Q_2025-03-31.htm")}))
        self.assertEqual(r["value"], 28826000000)
        self.assertEqual(r["face_page"]["column_date"], "2024-12-31")

    def test_property_dash_convertible_notes_noncurrent_line(self):
        r = Q._debt(fx({"ConvertibleLongTermNotesPayable": 2721000000}, DASH_END, DASH_ACCN), DASH_END,
                    face_of({DASH_ACCN: sample("DASH_10Q_2025-06-30.htm")}))
        self.assertEqual((r["value"], r["basis"]["kind"], r["basis"]["tag"]), (2721000000, "single_balance_line", "ConvertibleLongTermNotesPayable"))
        self.assertIn("Convertible notes, net", [x["label"] for x in r["face_page"]["liability_lines"]])

    def test_property_pltr_without_any_debt_line_is_its_own_state_never_no_debt_never_a_number(self):
        r = debt({}, {ACN: sample("PLTR_10Q_2025-06-30.htm")}, end=PLTR_END)
        self.assertIsInstance(r, Q.Refuse)
        self.assertEqual((r.name, r.extra["state"]), ("no_debt_line_on_balance", "no_debt_line_on_balance"))
        self.assertNotEqual(r.extra["state"], "no_debt")
        self.assertIn("НЕ «долга нет»", str(r))
        names = [x["label"] for x in r.extra["face_page"]["liability_lines"]]
        self.assertIn("Accounts payable", names)             # перечень строк обязательств приложен

    def test_property_pltr_page_does_not_claim_no_debt_line_when_a_debt_tag_exists_for_the_date(self):
        r = debt({"NotesPayableCurrent": 0}, {ACN: sample("PLTR_10Q_2025-06-30.htm")}, end=PLTR_END)
        self.assertIsInstance(r, Q.Refuse)
        self.assertNotEqual(r.name, Q.FACE_NO_DEBT_LINE)


class TestRuleSingleLine(unittest.TestCase):
    def test_property_a_current_debt_line_with_lease_in_its_label_blocks_the_number(self):
        # (#1372) обычная строка краткосрочного долга теперь даёт сумму строк (см. test_quarterly_face_debt_sum); долг с арендой в ПОДПИСИ -- по-прежнему отказ
        for cur in (("Current portion of long-term debt and finance leases", "LongTermDebtCurrent", [10, 10]),
                    ("Short-term borrowings and finance lease obligations", "ShortTermBorrowings", [10, 10])):
            r = debt({"LongTermDebtNoncurrent": 300_000_000}, {ACN: page(AP, cur, TOTAL_CUR, LTD)})
            self.assertIsInstance(r, Q.Refuse, cur[0])
            self.assertEqual(r.name, Q.FACE_CUR_LINE, cur[0])
            self.assertIn(cur[0], str(r))

    def test_property_two_long_term_debt_lines_are_ambiguous_not_summed_not_picked(self):
        r = debt({"LongTermDebtNoncurrent": 300_000_000},
                 {ACN: page(AP, TOTAL_CUR, LTD, ("Convertible notes", "ConvertibleNotesPayableNoncurrent", [50, 50]))})
        self.assertEqual(r.name, Q.FACE_LT_AMBIG)

    def test_property_page_value_must_match_the_fact_else_refusal(self):
        r = debt({"LongTermDebtNoncurrent": 777_000_000}, {ACN: GOOD})
        self.assertEqual(r.name, Q.FACE_LINE_MISMATCH)
        # округление страницы (миллионы) в пределах половины единицы страницы -- совпадение
        ok = debt({"LongTermDebtNoncurrent": 300_400_000}, {ACN: GOOD})
        self.assertEqual(ok["value"], 300_400_000)

    def test_property_no_lt_debt_line_on_page_but_tag_exists_is_refusal(self):
        r = debt({"LongTermDebtNoncurrent": 300_000_000}, {ACN: page(AP, TOTAL_CUR, LEASE)})
        self.assertEqual(r.name, Q.FACE_LINE_MISMATCH)

    def test_property_operating_lease_and_other_noncurrent_are_not_debt_lines(self):
        r = debt({"LongTermDebtNoncurrent": 300_000_000}, {ACN: GOOD})
        self.assertEqual(r["basis"]["kind"], "single_balance_line")
        self.assertEqual(r[Q.MAY_BE_IN_OTHER][0]["line"], OTHER_CUR[0])

    def test_property_no_other_current_line_means_no_flag(self):
        r = debt({"LongTermDebtNoncurrent": 300_000_000}, {ACN: page(AP, TOTAL_CUR, LTD)})
        self.assertNotIn(Q.MAY_BE_IN_OTHER, r)

    def test_property_single_zero_part_is_not_asserted_as_no_debt(self):
        r = debt({"LongTermDebtNoncurrent": 0}, {ACN: page(AP, OTHER_CUR, TOTAL_CUR, ("Long-term debt", "LongTermDebtNoncurrent", [0, 290]))})
        self.assertIsInstance(r, Q.Refuse)
        self.assertEqual(r.name, Q.FACE_ZERO_SINGLE)


class TestNoteCheck(unittest.TestCase):
    def test_property_total_in_same_report_diverging_more_than_one_percent_refuses(self):
        r = debt({"LongTermDebtNoncurrent": 300_000_000, "DebtLongtermAndShorttermCombinedAmount": 306_000_000}, {ACN: GOOD})
        self.assertEqual(r.name, Q.FACE_NOTE_DIVERGES)

    def test_property_total_within_one_percent_keeps_the_number_and_records_the_check(self):
        r = debt({"LongTermDebtNoncurrent": 300_000_000, "DebtLongtermAndShorttermCombinedAmount": 302_000_000}, {ACN: GOOD})
        self.assertEqual(r["value"], 300_000_000)
        self.assertEqual(r["basis"]["note_checked"][0]["tag"], "DebtLongtermAndShorttermCombinedAmount")

    def test_property_current_part_in_note_of_same_report_refuses(self):
        r = debt({"LongTermDebtNoncurrent": 300_000_000, "NotesPayableCurrent": 30_000_000}, {ACN: GOOD})
        self.assertEqual(r.name, Q.FACE_NOTE_DIVERGES)

    def test_property_small_current_part_under_one_percent_passes(self):
        r = debt({"LongTermDebtNoncurrent": 300_000_000, "NotesPayableCurrent": 2_000_000}, {ACN: GOOD})
        self.assertEqual(r["value"], 300_000_000)

    def test_property_note_in_another_report_is_not_this_reports_note(self):
        f = fx({"LongTermDebtNoncurrent": 300_000_000})
        f["facts"]["us-gaap"]["NotesPayableCurrent"] = {"units": {"USD": [dict(T.fact(None, END, 99_000_000, "Q1"), accn="0000000009-25-000777")]}}
        r = Q._debt(f, END, face_of({ACN: GOOD}))
        self.assertEqual(r["value"], 300_000_000)


class TestNeverSilent(unittest.TestCase):
    def test_property_unreadable_page_is_a_named_refusal_with_accn_and_old_reason(self):
        r = debt({"LongTermDebtNoncurrent": 300_000_000}, {})
        self.assertEqual((r.name, r.extra["state"]), ("debt_face_page_unreadable", "debt_face_page_unreadable"))   # литерал: имя -- часть контракта
        self.assertIn(ACN, str(r))
        self.assertIn("есть только одна часть долга", str(r))

    def test_property_page_without_the_date_column_is_a_named_refusal(self):
        r = debt({"LongTermDebtNoncurrent": 300_000_000}, {ACN: make_page(ASSETS + [AP, LTD] + EQUITY, dates=("Jun. 30, 2026", "Dec. 31, 2025"))})
        self.assertEqual(r.name, Q.FACE_NOT_READ)
        self.assertIn("нет столбца", str(r))

    def test_property_page_without_units_is_a_named_refusal_not_a_guess(self):
        r = debt({"LongTermDebtNoncurrent": 300_000_000}, {ACN: make_page(ASSETS + [AP, LTD] + EQUITY, title="BALANCE SHEETS", units="")})
        self.assertEqual(r.name, Q.FACE_NOT_READ)

    def test_property_without_a_reader_the_old_refusal_is_unchanged(self):
        r = debt({"LongTermDebtNoncurrent": 300_000_000}, {}, face=False)
        self.assertEqual(r.name, Q.DEBT_NOT_FOUND)
        self.assertEqual(str(r), "есть только одна часть долга (LongTermDebtNoncurrent); недостающую часть нулём не подставляем")

    def test_property_existing_numbers_do_not_change_when_the_reader_is_present(self):
        for tags in ({"LongTermDebt": 55}, {"LongTermDebtNoncurrent": 50, "LongTermDebtCurrent": 5}, {"LongTermDebt": 0}):
            a, b = Q._debt(fx(tags), END, None), Q._debt(fx(tags), END, face_of({}))
            self.assertEqual(a, b)


class TestCombinedWithLease(unittest.TestCase):
    def test_property_debt_and_finance_lease_in_one_tag_is_named_and_never_subtracted(self):
        eat = page(AP, TOTAL_CUR, ("Long-term debt and finance leases, less current installments", "LongTermDebtAndCapitalLeaseObligations", [918, 1200]))
        r = debt({"LongTermDebtAndCapitalLeaseObligations": 918_000_000}, {ACN: eat})
        self.assertIsInstance(r, Q.Refuse)
        self.assertIn("долг и финансовая аренда одним тегом, не вычитается", str(r))
        self.assertIn("Long-term debt and finance leases", str(r))
        self.assertIsInstance(r.extra["face_page"]["liability_lines"], list)


class TestParser(unittest.TestCase):
    def test_property_footnote_cell_does_not_shift_the_columns(self):
        p = Q.parse_face_page(make_page(ASSETS + [LTD], footnote_td=True))
        row = next(r for r in p["rows"] if r["tag"] == "LongTermDebtNoncurrent")
        self.assertEqual(row["values"], [300.0, 290.0])

    def test_property_dates_scale_and_tags_are_read(self):
        p = Q.parse_face_page(GOOD)
        self.assertEqual((p["dates"], p["scale"]), (["2025-03-31", "2024-12-31"], 1e6))
        self.assertIn("LongTermDebtNoncurrent", [r["tag"] for r in p["rows"]])


class TestLiabilitiesHeaderWithEquityInItsName(unittest.TestCase):
    def test_property_a_header_Liabilities_and_equity_does_not_cut_the_liabilities_section_short(self):
        pg = make_page(ASSETS + [("Liabilities, redeemable non-controlling interests and equity", "LiabilitiesAndStockholdersEquityAbstract", [None, None]),
                                 ("Current liabilities:", "LiabilitiesCurrentAbstract", [None, None]), AP, TOTAL_CUR, LTD] + EQUITY)
        r = debt({"LongTermDebtNoncurrent": 300_000_000}, {ACN: pg})
        self.assertEqual((r["value"], r["basis"]["kind"]), (300_000_000, "single_balance_line"))


class TestInFile(unittest.TestCase):
    """Через build_company: подсказка отчёта даты и то, что доходит до файла."""
    ACC_ORIG = T.ACC["Q1"]

    def run_file(self, tags, pages, cash_rows=None):
        us = {"RevenueFromContractWithCustomerExcludingAssessedTax": ("USD", T.flow_rows(100, 110, 120, 460, 330)),
              "CashAndCashEquivalentsAtCarryingValue": ("USD", cash_rows or [T.fact(None, T.Q1E, 7, "Q1")])}
        us.update({t: ("USD", [T.fact(None, T.Q1E, v, "Q1")]) for t, v in tags.items()})
        deps = T.deps_for({"T": T.facts(us)})
        deps["face_page"] = lambda cik, accn: (Q.parse_face_page(pages[accn]), "fixture://" + accn)
        return T.qby(Q.build_company("T", T.AS_OF, 4, deps), T.Q1E)["fields"]["debt_total"]

    def test_property_number_reaches_the_file_with_basis_page_and_other_flag(self):
        v = self.run_file({"LongTermDebtNoncurrent": 300_000_000}, {self.ACC_ORIG: GOOD.replace("Mar. 31, 2025", "Apr. 28, 2024")})
        self.assertEqual((v["value"], v["state"], v["basis"]["kind"]), (300_000_000, "debt", "single_balance_line"))
        self.assertEqual(v["face_page"]["accn"], self.ACC_ORIG)
        self.assertEqual(v[Q.MAY_BE_IN_OTHER][0]["line"], OTHER_CUR[0])

    def test_property_no_debt_line_reaches_the_file_as_refusal_with_state_and_page(self):
        pg = page(AP, TOTAL_CUR).replace("Mar. 31, 2025", "Apr. 28, 2024")
        v = self.run_file({}, {self.ACC_ORIG: pg})
        self.assertNotIn("value", v)
        self.assertEqual((v["refusal"]["name"], v["refusal"]["state"]), (Q.FACE_NO_DEBT_LINE, "no_debt_line_on_balance"))
        self.assertEqual(v["refusal"]["face_page"]["accn"], self.ACC_ORIG)

    def test_property_page_is_opened_by_the_first_filing_of_the_date_not_by_a_later_republication(self):
        rows = [T.fact(None, T.Q1E, 7, "Q1"), dict(T.fact(None, T.Q1E, 7, "FY"), accn="0000000001-26-000099", filed="2025-03-01")]
        pg = page(AP, TOTAL_CUR).replace("Mar. 31, 2025", "Apr. 28, 2024")
        v = self.run_file({}, {self.ACC_ORIG: pg}, cash_rows=rows)         # страница есть только у первой подачи
        self.assertEqual(v["refusal"]["name"], Q.FACE_NO_DEBT_LINE)

    def test_property_date_without_any_balance_fact_has_no_report_to_open_and_says_so(self):
        us = {"RevenueFromContractWithCustomerExcludingAssessedTax": ("USD", T.flow_rows(100, 110, 120, 460, 330))}
        deps = T.deps_for({"T": T.facts(us)})
        deps["face_page"] = lambda cik, accn: (_ for _ in ()).throw(AssertionError("страницу открывать нечем"))
        v = T.qby(Q.build_company("T", T.AS_OF, 4, deps), T.Q1E)["fields"]["debt_total"]
        self.assertEqual(v["refusal"]["name"], Q.FACE_NOT_READ)


if __name__ == "__main__":
    unittest.main()
