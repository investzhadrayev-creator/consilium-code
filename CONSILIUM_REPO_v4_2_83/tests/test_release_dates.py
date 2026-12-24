"""tools/release_dates.py -- даты и время публикации результатов по СПИСКУ подач SEC. consumer-tests, БЕЗ сети, офлайн-фикстуры.

Пины проверяют СВОЙСТВА выхода: самая ранняя подача квартала определяется по времени приёма, а не по порядку в списке; квартал без
подачи -- именованный пропуск без даты (дата 10-Q не подставляется); нет времени приёма -- отказ, а не чужое время; подача, которую нельзя
привязать к кварталу, в квартал не попадает; тексты не запрашиваются; старые страницы списка читаются, когда в них могут быть подачи
не раньше пола, и не читаются, когда SEC сам говорит, что они старше.
"""
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))
sys.path.insert(0, HERE)

import release_dates as D            # noqa: E402
from test_earnings_releases import cfacts, filing, block, ENDS, CIK   # noqa: E402

AS_OF = "2026-12-19"
FLOOR = "2025-01-01"


class Deps:
    """Поддельный SEC: recent -- список подач, pages -- {имя: список подач}. Любой запрос текста -- фиксируется и роняет тест."""
    def __init__(self, recent, pages=None, files=None, ends=ENDS):
        self.recent, self.pages, self.files = recent, pages or {}, files
        self.ends, self.page_calls, self.text_calls = ends, [], []

    def deps(self):
        def sub(cik):
            files = self.files if self.files is not None else [{"name": n} for n in self.pages]
            return {"filings": {"recent": block(self.recent) if self.recent else {}, "files": files}}

        def page(name):
            self.page_calls.append(name)
            return block(self.pages[name])

        def text(url):
            self.text_calls.append(url)
            raise AssertionError("текст запрошен: %s" % url)
        return {"resolve_cik": lambda t: CIK, "companyfacts": lambda c: cfacts(self.ends), "submissions": sub,
                "submissions_page": page, "text": text}


def build(recent, pages=None, files=None, floor=FLOOR, as_of=AS_OF, ends=ENDS):
    d = Deps(recent, pages, files, ends)
    return D.build_company("T", as_of, floor, d.deps()), d


def q_of(m, pe):
    return next(q for q in m["quarters"] if q["period_end"] == pe)


class TestFirstFiling(unittest.TestCase):
    def test_earliest_is_by_acceptance_time_not_list_order_and_amendment_is_never_first(self):
        a = filing("0000000007-26-000001", "2026-02-10", acc="2026-02-10T21:00:00.000Z")
        b = filing("0000000007-26-000002", "2026-02-10", acc="2026-02-10T13:00:00.000Z")     # позже в списке подач по accn, раньше по времени
        c = filing("0000000007-26-000003", "2026-02-09", form="8-K/A", acc="2026-02-09T10:00:00.000Z")
        m, _ = build([a, b, c])
        q = q_of(m, "2025-12-31")
        self.assertEqual(q["first_acceptance_datetime"], "2026-02-10T13:00:00.000Z")
        self.assertEqual(q["accn"], "0000000007-26-000002")
        self.assertEqual((q["n_filings"], q["n_amendments"]), (2, 1))
        self.assertEqual(sorted(e["accn"] for e in q["other_filings"]), ["0000000007-26-000001", "0000000007-26-000003"])

    def test_single_filing_has_n_filings_one_and_exact_time_and_items(self):
        m, _ = build([filing("0000000007-26-000001", "2026-02-10", items="2.02,9.01")])
        q = q_of(m, "2025-12-31")
        self.assertEqual((q["n_filings"], q["other_filings"], q["items"]), (1, [], "2.02,9.01"))
        self.assertEqual(q["first_acceptance_datetime"], "2026-02-10T21:20:51.000Z")
        self.assertEqual(q["first_filed"], "2026-02-10")

    def test_missing_acceptance_time_is_refusal_not_another_filings_time_or_the_filing_date(self):
        a = filing("0000000007-26-000001", "2026-02-10", acc=None)
        b = filing("0000000007-26-000002", "2026-02-12", acc="2026-02-12T13:00:00.000Z")
        m, _ = build([a, b])
        q = q_of(m, "2025-12-31")
        self.assertIsInstance(q["first_acceptance_datetime"], dict)
        self.assertIn("refusal", q["first_acceptance_datetime"])
        for k in ("first_filed", "accn", "items"):
            self.assertIsInstance(q[k], dict, k)
        self.assertNotIn("2026-02-12T13:00:00.000Z", json.dumps(q["first_acceptance_datetime"]))
        self.assertTrue(any(r["field"] == "first_acceptance_datetime:2025-12-31" for r in m["refusals"]))

    def test_unreadable_time_format_is_refusal(self):
        m, _ = build([filing("0000000007-26-000001", "2026-02-10", acc="yesterday evening")])
        self.assertIn("refusal", q_of(m, "2025-12-31")["first_acceptance_datetime"])


class TestGapsAndBinding(unittest.TestCase):
    def test_quarter_without_filing_is_a_named_gap_with_no_date_even_though_a_10q_exists(self):
        m, _ = build([filing("0000000007-26-000001", "2026-02-10"), filing("0000000007-26-000009", "2026-08-05")])
        self.assertNotIn("2026-03-31", [q["period_end"] for q in m["quarters"]])
        g = next(g for g in m["quarter_gaps"] if g["quarter_end"] == "2026-03-31")
        self.assertIn("не подставлена", g["refusal"])
        self.assertFalse([k for k in g if k.startswith("first_") or k in ("accn", "acceptance_datetime", "filed")])
        # cfacts кладёт 10-Q на end+30 дней: именно эта дата не должна появиться нигде в записи квартала
        self.assertNotIn("2026-04-30", json.dumps(g, ensure_ascii=False))
        self.assertTrue(any(r["field"] == "quarter:2026-03-31" for r in m["refusals"]))

    def test_quarters_before_first_and_after_last_filing_are_gaps_too(self):
        m, _ = build([filing("0000000007-26-000001", "2026-02-10")])
        ends = {g["quarter_end"] for g in m["quarter_gaps"]}
        self.assertEqual(ends, {"2025-09-30", "2026-03-31", "2026-06-30", "2026-09-30"})

    def test_quarter_ending_before_the_floor_is_not_a_gap(self):
        m, _ = build([filing("0000000007-26-000001", "2026-02-10")], ends=["2024-12-31"] + ENDS)
        self.assertNotIn("2024-12-31", [g["quarter_end"] for g in m["quarter_gaps"]])

    def test_gap_inside_100_days_of_as_of_says_the_filing_may_not_exist_yet_without_inventing_it(self):
        m, _ = build([filing("0000000007-26-000001", "2026-02-10")], as_of="2026-12-19")
        g = {g["quarter_end"]: g for g in m["quarter_gaps"]}
        self.assertTrue(g["2026-09-30"].get("within_bind_window"))
        self.assertFalse(g["2026-03-31"].get("within_bind_window"))

    def test_other_8k_without_item_202_is_listed_not_read_and_gives_no_date(self):
        other = filing("0000000007-26-000008", "2026-05-06", items="7.01")
        m, d = build([filing("0000000007-26-000001", "2026-02-10"), other])
        g = next(g for g in m["quarter_gaps"] if g["quarter_end"] == "2026-03-31")
        self.assertEqual([o["accn"] for o in g["other_8k_in_window"]], ["0000000007-26-000008"])
        self.assertEqual(d.text_calls, [])
        self.assertNotIn("2026-05-06T", json.dumps(g))
        self.assertNotIn("other_8k_in_window", next(x for x in m["quarter_gaps"] if x["quarter_end"] == "2025-09-30"))

    def test_filing_that_cannot_be_bound_is_a_refusal_and_not_in_any_quarter(self):
        far = filing("0000000007-26-000002", "2026-08-30")      # ближайший конец 2026-06-30 -- 61 день: привяжется
        late = filing("0000000007-26-000003", "2026-10-30")     # 2026-09-30 + 30
        too_late = filing("0000000007-26-000004", "2026-12-18")  # от 2026-09-30 79 дней -- привяжется; нужен случай > 100 дней
        m, _ = build([filing("0000000007-26-000001", "2025-12-30"), far, late, too_late], ends=ENDS[:3] + ["2026-03-31"])
        # сетка кончается 2026-03-31: подачи от 2026-08-30 дальше 100 дней от последнего конца
        refused = [r for r in m["refusals"] if r["field"] == "period_end"]
        self.assertEqual(sorted(r["accn"] for r in refused), ["0000000007-26-000002", "0000000007-26-000003", "0000000007-26-000004"])
        self.assertTrue(all(r["reason"] for r in refused))
        in_quarters = {e["accn"] for q in m["quarters"] for e in [q] + q["other_filings"]}
        self.assertFalse(in_quarters & {r["accn"] for r in refused})

    def test_only_amendment_in_quarter_gives_no_quarter_and_a_refusal_naming_it(self):
        m, _ = build([filing("0000000007-26-000001", "2026-02-10", form="8-K/A")])
        self.assertNotIn("company_refusal", m)
        self.assertNotIn("2025-12-31", [q["period_end"] for q in m["quarters"]])
        self.assertTrue(any("только 8-K/A" in r["reason"] and "0000000007-26-000001" in r["reason"] for r in m["refusals"]))

    def test_binding_is_the_same_function_as_earnings_releases(self):
        m, _ = build([filing("0000000007-26-000001", "2026-01-05")])        # 5 дней после конца -- тот же квартал, что у bind_quarter
        self.assertEqual(q_of(m, D.R.bind_quarter("2026-01-05", ENDS))["accn"], "0000000007-26-000001")


class TestSelectionAndPages(unittest.TestCase):
    def test_only_item_202_and_8k_forms_and_not_after_as_of(self):
        rows = [filing("0000000007-26-000001", "2026-02-10", items="7.01"),
                filing("0000000007-26-000002", "2026-02-11", form="10-Q", items="2.02"),
                filing("0000000007-26-000003", "2026-12-20"),
                filing("0000000007-26-000004", "2026-02-12")]
        m, _ = build(rows)
        self.assertEqual([q["accn"] for q in m["quarters"]], ["0000000007-26-000004"])
        self.assertEqual((m["quarters"][0]["other_filings"], m["quarters"][0]["n_amendments"]), ([], 0))
        self.assertEqual((m["quarters"][0]["other_filings"], m["quarters"][0]["n_amendments"]), ([], 0))

    def test_floor_day_is_included_and_day_before_is_not(self):
        m, _ = build([filing("0000000007-25-000001", "2025-01-01"), filing("0000000007-24-000001", "2024-12-31")],
                     floor="2025-01-01", ends=["2024-09-30", "2024-12-31", "2025-03-31"])
        self.assertEqual([q["accn"] for q in m["quarters"]], ["0000000007-25-000001"])

    def test_old_page_is_read_when_it_reaches_the_floor_and_skipped_when_older(self):
        old = [filing("0000000007-25-000005", "2025-11-05")]
        m, d = build([filing("0000000007-26-000001", "2026-02-10")], pages={"new.json": old, "old.json": [filing("0000000007-17-000001", "2017-01-01")]},
                     files=[{"name": "new.json", "filingTo": "2025-12-01"}, {"name": "old.json", "filingTo": "2018-06-30"}])
        self.assertEqual(d.page_calls, ["new.json"])
        self.assertIn("0000000007-25-000005", [q["accn"] for q in m["quarters"]])

    def test_page_without_filingTo_is_read_not_assumed_old(self):
        _m, d = build([filing("0000000007-26-000001", "2026-02-10")], pages={"p.json": []}, files=[{"name": "p.json"}])
        self.assertEqual(d.page_calls, ["p.json"])

    def test_no_text_or_exhibit_is_requested(self):
        _m, d = build([filing("0000000007-26-000001", "2026-02-10"), filing("0000000007-26-000002", "2026-05-06")])
        self.assertEqual(d.text_calls, [])

    def test_desynced_list_row_is_named_not_silently_lost(self):
        recent = [filing("0000000007-26-000001", "2026-02-10"), filing("0000000007-26-000002", "2026-05-06")]
        d = Deps(recent)
        sub = d.deps()["submissions"]("x")
        sub["filings"]["recent"]["form"] = sub["filings"]["recent"]["form"][:1]        # массив формы короче остальных
        deps = d.deps()
        deps["submissions"] = lambda cik: sub
        m = D.build_company("T", AS_OF, FLOOR, deps)
        self.assertTrue(m["undetermined"])
        self.assertTrue(any("рассинхрон" in r["reason"] for r in m["refusals"]))

    def test_network_error_on_page_is_a_company_refusal_not_a_partial_series(self):
        d = Deps([filing("0000000007-26-000001", "2026-02-10")], pages={"p.json": []})
        deps = d.deps()

        def boom(name):
            raise OSError("timeout")
        deps["submissions_page"] = boom
        m = D.build_company("T", AS_OF, FLOOR, deps)
        self.assertIn("company_refusal", m)
        self.assertEqual(m["quarters"], [])

    def test_unknown_ticker_and_no_filings_are_named_company_refusals(self):
        d = Deps([]).deps()
        self.assertIn("нет 8-K", D.build_company("T", AS_OF, FLOOR, d)["company_refusal"]["reason"])
        d["resolve_cik"] = lambda t: None
        self.assertIn("неизвестный тикер", D.build_company("T", AS_OF, FLOOR, d)["company_refusal"]["reason"])


class TestRevenueGapAndCoverage(unittest.TestCase):
    MAN = {"quarters": [{"period_end": "2025-12-31", "first_filed": "2026-02-10"}, {"period_end": "2026-03-31", "first_filed": "2026-05-06"},
                        {"period_end": "2026-06-30", "first_filed": {"refusal": "x"}}, {"period_end": "2025-09-30", "first_filed": "2025-11-05"}]}

    def qd(self, **kw):
        rev = {"2025-12-31": "2026-02-20", "2026-03-31": "2026-05-01", "2025-09-30": None}
        rev.update(kw)
        return {"quarters": [{"period_end": pe, "fields": {"revenue": ({"first_filed": v} if v else {"refusal": "нет"})}} for pe, v in rev.items()]}

    def test_gap_is_revenue_first_filed_minus_release_date_and_unknowns_are_listed_not_zero(self):
        g, skipped = D.revenue_gaps(self.MAN, self.qd())
        self.assertEqual({x["period_end"]: x["gap_days"] for x in g}, {"2025-12-31": 10, "2026-03-31": -5})
        self.assertEqual({s["period_end"] for s in skipped}, {"2025-09-30", "2026-06-30"})
        self.assertTrue(all(s["reason"] for s in skipped))

    def test_check_section_negative_and_over_45_days_exactly(self):
        gaps = [{"gap_days": d} for d in (-1, 0, 45, 46)]
        self.assertEqual([g["gap_days"] for g in D.suspicious(gaps)], [-1, 46])

    def test_coverage_median_and_check_rows_come_from_the_manifest(self):
        man = {"quarters": [{"period_end": "2025-12-31", "first_acceptance_datetime": "x"}] * 3, "quarter_gaps": [{"quarter_end": "q", "within_bind_window": True}],
               "refusals": [{}]}
        gaps = [{"period_end": "a", "release_filed": "r", "revenue_first_filed": "f", "gap_days": g} for g in (2, 10, 60)]
        md = D.coverage_md(AS_OF, [("ZZZ", man, gaps, [], False)])
        self.assertIn("| ZZZ | 3 | 1 | 1 | 0 | 3 | 10 | ", md)
        self.assertIn("| ZZZ | a | r | f | 60 |", md)
        self.assertNotIn("| ZZZ | a | r | f | 10 |", md)

    def test_company_refusal_is_in_the_table_not_dropped(self):
        md = D.coverage_md(AS_OF, [("QQQ", {"company_refusal": {"reason": "неизвестный тикер"}}, None, None, True)])
        self.assertIn("| QQQ | - |", md)
        self.assertIn("неизвестный тикер", md)


class TestControlAndMain(unittest.TestCase):
    def test_compare_detects_time_difference_and_missing_quarter_and_ignores_amendments(self):
        mine = {"quarters": [{"period_end": "2025-12-31", "first_acceptance_datetime": "2026-02-10T13:00:00.000Z"}]}
        theirs = {"releases": [
            {"period_end": "2025-12-31", "filed": "2026-02-10", "acceptance_datetime": "2026-02-10T13:00:00.000Z"},
            {"period_end": "2025-12-31", "filed": "2026-02-09", "acceptance_datetime": "2026-02-09T01:00:00.000Z", "amendment": True},
            {"period_end": "2026-03-31", "filed": "2026-05-06", "acceptance_datetime": "2026-05-06T13:00:00.000Z"},
            {"period_end": "2018-12-01", "filed": "2018-12-13", "acceptance_datetime": "2018-12-13T21:06:11.000Z"}]}
        n, diff = D.compare_with_releases(mine, theirs)
        self.assertEqual((n, [x["period_end"] for x in diff]), (2, ["2026-03-31"]))
        theirs["releases"][0]["acceptance_datetime"] = "2026-02-10T12:00:00.000Z"
        n, diff = D.compare_with_releases(mine, theirs)
        self.assertEqual([x["period_end"] for x in diff], ["2025-12-31", "2026-03-31"])

    def test_default_tickers_are_quarterly_minus_releases(self):
        with tempfile.TemporaryDirectory() as q, tempfile.TemporaryDirectory() as r:
            for t in ("AAA", "BBB", "CCC"):
                open(os.path.join(q, "%s_2026-12-19.json" % t), "w").close()
            open(os.path.join(r, "BBB_releases_2026-12-19.json"), "w").close()
            open(os.path.join(r, "COVERAGE_2026-12-19.md"), "w").close()
            self.assertEqual(D.default_tickers(q, r), ["AAA", "CCC"])

    def test_no_user_agent_means_no_network(self):
        old = os.environ.pop("SEC_USER_AGENT", None)
        try:
            with tempfile.TemporaryDirectory() as o:
                self.assertEqual(D.main(["--as-of", AS_OF, "--tickers", "AAA", "--out-dir", o]), 2)
        finally:
            if old is not None:
                os.environ["SEC_USER_AGENT"] = old

    def test_one_company_down_other_ok_exit_0_and_all_down_exit_4_and_files_written(self):
        d = Deps([filing("0000000007-26-000001", "2026-02-10")])
        deps = d.deps()
        deps["resolve_cik"] = lambda t: CIK if t == "AAA" else None
        with tempfile.TemporaryDirectory() as o, tempfile.TemporaryDirectory() as empty:
            args = ["--as-of", AS_OF, "--floor", FLOOR, "--out-dir", o, "--quarterly-dir", empty, "--releases-dir", empty]
            self.assertEqual(D.main(args + ["--tickers", "AAA,BBB"], deps), 0)
            self.assertTrue(os.path.exists(os.path.join(o, "AAA_%s.json" % AS_OF)))
            with open(os.path.join(o, "BBB_%s.json" % AS_OF), encoding="utf-8") as f:
                self.assertIn("company_refusal", json.load(f))
            self.assertTrue(os.path.exists(os.path.join(o, "COVERAGE_%s.md" % AS_OF)))
            self.assertEqual(D.main(args + ["--tickers", "BBB"], deps), 4)

    def test_coverage_only_refuses_when_a_company_file_is_missing(self):
        with tempfile.TemporaryDirectory() as o:
            self.assertEqual(D.main(["--as-of", AS_OF, "--tickers", "AAA", "--out-dir", o, "--coverage-only"]), 4)
            self.assertFalse(os.path.exists(os.path.join(o, "COVERAGE_%s.md" % AS_OF)))


if __name__ == "__main__":
    unittest.main()
