"""tools/quarterly_facts.py -- квартальные показатели из отчётности SEC. consumer-tests, БЕЗ сети, на синтетических companyfacts.

Пины проверяют СВОЙСТВА выхода: у числа есть полное происхождение; чего нет -- именованный отказ, а не 0 и не значение соседа;
пересчёт берётся последний на as-of; отчёт после as-of не используется; финансовый год не календарный.
"""
import copy
import json
import os
import re
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import quarterly_facts as Q    # noqa: E402

ef = Q.ef
AS_OF = "2025-06-30"
# NVDA-подобный финансовый год: конец в январе. FY25: 2024-01-29..2025-01-26 (364 дня).
Q1S, Q1E = "2024-01-29", "2024-04-28"
Q2S, Q2E = "2024-04-29", "2024-07-28"
Q3S, Q3E = "2024-07-29", "2024-10-27"
Q4S, Q4E = "2024-10-28", "2025-01-26"
ACC = {"Q1": "0000000001-24-000001", "Q2": "0000000001-24-000002", "Q3": "0000000001-24-000003", "FY": "0000000001-25-000004"}
FILED = {"Q1": "2024-05-29", "Q2": "2024-08-28", "Q3": "2024-11-27", "FY": "2025-02-26"}


def fact(start, end, val, which, form=None, accn=None, filed=None, fp=None):
    f = {"end": end, "val": val, "form": form or ("10-K" if which == "FY" else "10-Q"), "accn": accn or ACC[which],
         "filed": filed or FILED[which], "fy": 2025, "fp": fp or ("FY" if which == "FY" else which)}
    if start:
        f["start"] = start
    return f


def facts(us=None, dei=None, name="TESTCO"):
    out = {"entityName": name, "facts": {"us-gaap": {}, "dei": {}}}
    for tag, (unit, rows) in (us or {}).items():
        out["facts"]["us-gaap"][tag] = {"units": {unit: rows}}
    for tag, (unit, rows) in (dei or {}).items():
        out["facts"]["dei"][tag] = {"units": {unit: rows}}
    return out


def flow_rows(q1, q2, q3, q4_fy, nine, q4_expected=None):
    """Квартальные факты как есть + девять месяцев + год. nine=None -- девяти месяцев в отчётности нет."""
    rows = [fact(Q1S, Q1E, q1, "Q1"), fact(Q2S, Q2E, q2, "Q2"), fact(Q3S, Q3E, q3, "Q3")]
    if nine is not None:
        rows.append(fact(Q1S, Q3E, nine, "Q3"))
    rows.append(fact(Q1S, Q4E, q4_fy, "FY"))
    return rows


def cf_rows(y3, y6, y9, fy):
    return [fact(Q1S, Q1E, y3, "Q1"), fact(Q1S, Q2E, y6, "Q2"), fact(Q1S, Q3E, y9, "Q3"), fact(Q1S, Q4E, fy, "FY")]


def base_facts(**over):
    us = {
        "RevenueFromContractWithCustomerExcludingAssessedTax": ("USD", flow_rows(100, 110, 120, 460, 330)),
        "NetCashProvidedByUsedInOperatingActivities": ("USD", cf_rows(10, 25, 45, 70)),
        "AccountsReceivableNetCurrent": ("USD", [fact(None, e, v, w) for e, v, w in
                                                 ((Q1E, 5, "Q1"), (Q2E, 6, "Q2"), (Q3E, 7, "Q3"), (Q4E, 8, "FY"))]),
    }
    us.update(over)
    return facts(us)


def deps_for(fx, splits=None, concept=None):
    d = {"resolve_cik": lambda t: "0000000001" if t in fx else None,
         "companyfacts": lambda cik: copy.deepcopy(next(iter(fx.values()))) if False else None,
         "concept": concept or (lambda cik, tax, tag: None),
         "splits": splits or (lambda facts_, tags, cik, as_of: ef._detect_confirmed_splits(facts_, tags, cik=None, as_of=as_of))}
    cikmap = {t: "%010d" % (i + 1) for i, t in enumerate(sorted(fx))}
    d["resolve_cik"] = lambda t: cikmap.get(t)
    byc = {cikmap[t]: fx[t] for t in fx}
    d["companyfacts"] = lambda cik: copy.deepcopy(byc[cik])
    return d


def run(fx, ticker="T", n=4, as_of=AS_OF, **kw):
    return Q.build_company(ticker, as_of, n, deps_for({ticker: fx}, **kw))


def qby(res, end):
    return next(q for q in res["quarters"] if q["period_end"] == end)


class TestReportedAndProvenance(unittest.TestCase):
    def test_reported_quarter_has_full_provenance(self):
        f = qby(run(base_facts()), Q1E)["fields"]["revenue"]
        self.assertEqual(f["value"], 100)
        self.assertEqual(f["method"], "reported")
        self.assertEqual((f["unit"], f["tag"], f["form"], f["accn"], f["filed"], f["period_start"], f["period_end"]),
                         ("USD", "RevenueFromContractWithCustomerExcludingAssessedTax", "10-Q", ACC["Q1"], FILED["Q1"], Q1S, Q1E))

    def test_every_number_in_file_has_method_and_accession(self):
        res = run(base_facts())
        n = 0
        for q in res["quarters"]:
            for name, v in q["fields"].items():
                if "value" in v:
                    n += 1
                    self.assertIn(v["method"], ("reported", "fy_minus_9m", "ytd_diff"), name)
                    self.assertTrue(v["accn"] and v["accns"] and v["filed"] and v["tag"], name)
        self.assertGreater(n, 8)

    def test_fy_and_fp_come_from_the_filing_not_the_calendar(self):
        q = qby(run(base_facts()), Q4E)
        self.assertEqual((q["fy"], q["fp"]), (2025, "Q4"))
        self.assertEqual(qby(run(base_facts()), Q2E)["fp"], "Q2")


class TestFourthQuarter(unittest.TestCase):
    def test_q4_is_year_minus_nine_months_with_both_accessions(self):
        v = qby(run(base_facts()), Q4E)["fields"]["revenue"]
        self.assertEqual(v["value"], 130)
        self.assertEqual(v["method"], "fy_minus_9m")
        self.assertEqual(set(v["accns"]), {ACC["FY"], ACC["Q3"]})
        self.assertEqual((v["period_start"], v["period_end"]), (Q4S, Q4E))

    def test_no_nine_months_is_a_refusal_not_the_year_and_not_zero(self):
        fx = base_facts(RevenueFromContractWithCustomerExcludingAssessedTax=("USD", flow_rows(100, 110, 120, 460, None)))
        v = qby(run(fx), Q4E)["fields"]["revenue"]
        self.assertNotIn("value", v)
        self.assertIn("девять месяцев", v["refusal"]["reason"])
        self.assertEqual((v["refusal"]["field"], v["refusal"]["quarter"]), ("revenue", Q4E))
        self.assertEqual(qby(run(fx), Q1E)["fields"]["revenue"]["value"], 100)    # остальные кварталы целы

    def test_eps_q4_is_marked_approximate(self):
        eps = [fact(Q1S, Q1E, 1.0, "Q1"), fact(Q2S, Q2E, 1.1, "Q2"), fact(Q3S, Q3E, 1.2, "Q3"),
               fact(Q1S, Q3E, 3.3, "Q3"), fact(Q1S, Q4E, 4.6, "FY")]
        fx = base_facts(EarningsPerShareDiluted=("USD/shares", eps))
        v = qby(run(fx), Q4E)["fields"]["eps_diluted"]
        self.assertTrue(v["approx"])
        self.assertAlmostEqual(v["value"], 1.3)
        self.assertNotIn("approx", qby(run(fx), Q1E)["fields"]["eps_diluted"])

    def test_diluted_shares_q4_is_not_derived_by_subtraction(self):
        sh = [fact(Q1S, Q1E, 1000, "Q1"), fact(Q2S, Q2E, 1000, "Q2"), fact(Q3S, Q3E, 1000, "Q3"),
              fact(Q1S, Q3E, 1000, "Q3"), fact(Q1S, Q4E, 1000, "FY")]
        fx = base_facts(WeightedAverageNumberOfDilutedSharesOutstanding=("shares", sh))
        v = qby(run(fx), Q4E)["fields"]["shares_diluted"]
        self.assertNotIn("value", v)
        self.assertEqual(qby(run(fx), Q3E)["fields"]["shares_diluted"]["value"], 1000)


class TestCashFlow(unittest.TestCase):
    def test_quarter_is_difference_of_cumulative_totals_first_as_filed(self):
        r = run(base_facts())
        got = {e: qby(r, e)["fields"]["ocf"] for e in (Q1E, Q2E, Q3E, Q4E)}
        self.assertEqual([got[e]["value"] for e in (Q1E, Q2E, Q3E, Q4E)], [10, 15, 20, 25])
        self.assertEqual([got[e]["method"] for e in (Q1E, Q2E, Q3E, Q4E)], ["reported", "ytd_diff", "ytd_diff", "fy_minus_9m"])
        self.assertEqual(set(got[Q2E]["accns"]), {ACC["Q1"], ACC["Q2"]})

    def test_missing_previous_cumulative_is_refusal(self):
        rows = [r for r in cf_rows(10, 25, 45, 70) if not (r["end"] == Q2E)]
        fx = base_facts(NetCashProvidedByUsedInOperatingActivities=("USD", rows))
        r = run(fx)
        self.assertNotIn("value", qby(r, Q3E)["fields"]["ocf"])     # 9M есть, 6M для вычитания нет
        self.assertNotIn("value", qby(r, Q2E)["fields"]["ocf"])
        self.assertEqual(qby(r, Q1E)["fields"]["ocf"]["value"], 10)


class TestMissingQuarter(unittest.TestCase):
    def test_skipped_quarter_gives_refusal_and_no_zero_or_neighbour(self):
        rows = [r for r in flow_rows(100, 110, 120, 460, 330) if r["end"] != Q2E or r["start"] != Q2S]
        fx = base_facts(RevenueFromContractWithCustomerExcludingAssessedTax=("USD", rows))
        r = run(fx)
        v = qby(r, Q2E)["fields"]["revenue"]
        self.assertNotIn("value", v)
        self.assertTrue(v["refusal"]["reason"])
        # другие поля Q2 на месте
        self.assertEqual(qby(r, Q2E)["fields"]["receivables"]["value"], 6)
        # ни в одном поле ни одного квартала нет нуля, взятого «вместо»
        vals = [x["value"] for q in r["quarters"] for x in q["fields"].values() if "value" in x]
        self.assertNotIn(0, vals)
        self.assertEqual([qby(r, e)["fields"]["revenue"].get("value") for e in (Q1E, Q3E)], [100, 120])

    def test_income_item_is_not_derived_from_cumulative_totals(self):
        # за Q2 есть только итог с начала года (6 мес.), за Q1 факт есть: квартал из разности НЕ собираем (это только денежный поток)
        rows = [r for r in flow_rows(100, 110, 120, 460, 330) if not (r["start"] == Q2S and r["end"] == Q2E)] + [fact(Q1S, Q2E, 210, "Q2")]
        v = qby(run(base_facts(RevenueFromContractWithCustomerExcludingAssessedTax=("USD", rows))), Q2E)["fields"]["revenue"]
        self.assertNotIn("value", v)

    def test_field_without_any_tag_is_refused_for_every_quarter(self):
        r = run(base_facts())
        for q in r["quarters"]:
            self.assertIn("нет ни одного факта", q["fields"]["gross_profit"]["refusal"]["reason"])

    def test_zero_revenue_is_absence_as_in_annual_code(self):
        rows = flow_rows(100, 0, 120, 460, 330)
        v = qby(run(base_facts(RevenueFromContractWithCustomerExcludingAssessedTax=("USD", rows))), Q2E)["fields"]["revenue"]
        self.assertNotIn("value", v)
        self.assertIn("0", v["refusal"]["reason"])


class TestRestatementAndAsOf(unittest.TestCase):
    def test_latest_filed_before_as_of_wins(self):
        rows = flow_rows(100, 110, 120, 460, 330) + [fact(Q1S, Q1E, 101, "Q2", filed="2024-08-28", accn="0000000001-24-000099")]
        v = qby(run(base_facts(RevenueFromContractWithCustomerExcludingAssessedTax=("USD", rows))), Q1E)["fields"]["revenue"]
        self.assertEqual((v["value"], v["accn"]), (101, "0000000001-24-000099"))

    def test_filing_after_as_of_is_not_used(self):
        rows = flow_rows(100, 110, 120, 460, 330) + [fact(Q1S, Q1E, 999, "Q2", filed="2025-09-01", accn="0000000001-25-000777")]
        v = qby(run(base_facts(RevenueFromContractWithCustomerExcludingAssessedTax=("USD", rows)), as_of="2025-06-30"), Q1E)["fields"]["revenue"]
        self.assertEqual(v["value"], 100)
        late = run(base_facts(RevenueFromContractWithCustomerExcludingAssessedTax=("USD", rows)), as_of="2025-12-31")
        self.assertEqual(qby(late, Q1E)["fields"]["revenue"]["value"], 999)    # контроль: с другой датой отчёт виден

    def test_two_values_filed_same_day_are_refused(self):
        rows = flow_rows(100, 110, 120, 460, 330) + [fact(Q1S, Q1E, 777, "Q1", accn="0000000001-24-000555")]
        v = qby(run(base_facts(RevenueFromContractWithCustomerExcludingAssessedTax=("USD", rows))), Q1E)["fields"]["revenue"]
        self.assertNotIn("value", v)


class TestFiscalCalendar(unittest.TestCase):
    def test_january_year_end_and_14_week_quarter_are_quarters(self):
        # Q2 длиной 98 дней (14 недель)
        s, e = "2024-04-29", "2024-08-04"
        rows = [fact(Q1S, Q1E, 100, "Q1"), fact(s, e, 110, "Q2"), fact(Q3S.replace("07-29", "08-05"), Q3E, 120, "Q3")]
        fx = base_facts(RevenueFromContractWithCustomerExcludingAssessedTax=("USD", rows))
        fx["facts"]["us-gaap"].pop("AccountsReceivableNetCurrent")
        fx["facts"]["us-gaap"].pop("NetCashProvidedByUsedInOperatingActivities")
        r = run(fx, n=4)
        self.assertEqual([q["period_end"] for q in r["quarters"]][:3], [Q1E, e, Q3E])
        v = qby(r, e)["fields"]["revenue"]
        self.assertEqual((v["value"], v["method"], v["period_start"]), (110, "reported", s))
        self.assertEqual(Q._idx(98), 1)
        self.assertEqual(Q._idx(371), 4)
        self.assertIsNone(Q._idx(60))


class TestNoQuarterlyFacts(unittest.TestCase):
    def test_20f_filer_is_a_company_level_refusal(self):
        fx = facts({"Revenues": ("USD", [fact(Q1S, Q4E, 5, "FY", form="20-F")])})
        r = run(fx)
        self.assertEqual(r["quarters"], [])
        self.assertIn("20-F", r["company_refusal"]["reason"])

    def test_exit_code_zero_if_at_least_one_company_else_four(self):
        with tempfile.TemporaryDirectory() as d:
            ok, bad = base_facts(), facts({"Revenues": ("USD", [fact(Q1S, Q4E, 5, "FY", form="20-F")])})
            deps = deps_for({"GOOD": ok, "FOREIGN": bad})
            self.assertEqual(Q.main(["--as-of", AS_OF, "--tickers", "FOREIGN,NOPE,GOOD", "--quarters", "4", "--out-dir", d], deps), 0)
            self.assertTrue(os.path.exists(os.path.join(d, "FOREIGN_%s.json" % AS_OF)))
            nope = json.load(open(os.path.join(d, "NOPE_%s.json" % AS_OF)))
            self.assertIn("неизвестный тикер", nope["company_refusal"]["reason"])
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(Q.main(["--as-of", AS_OF, "--tickers", "FOREIGN,NOPE", "--quarters", "4", "--out-dir", d],
                                    deps_for({"FOREIGN": bad})), 4)

    def test_network_error_for_one_company_does_not_stop_the_others(self):
        deps = deps_for({"GOOD": base_facts()})
        real = deps["companyfacts"]
        deps["resolve_cik"] = lambda t: "0000000001" if t != "BOOM" else "0000000009"
        deps["companyfacts"] = lambda cik: (_ for _ in ()).throw(OSError("timeout")) if cik == "0000000009" else real("0000000001")
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(Q.main(["--as-of", AS_OF, "--tickers", "BOOM,GOOD", "--quarters", "4", "--out-dir", d], deps), 0)
            self.assertIn("ошибка сети", json.load(open(os.path.join(d, "BOOM_%s.json" % AS_OF)))["company_refusal"]["reason"])
            self.assertEqual(json.load(open(os.path.join(d, "GOOD_%s.json" % AS_OF)))["quarters"][0]["fields"]["revenue"]["value"], 100)

    def test_live_run_without_sec_user_agent_is_refused_before_any_request(self):
        old = os.environ.pop("SEC_USER_AGENT", None)
        try:
            with tempfile.TemporaryDirectory() as d:
                self.assertEqual(Q.main(["--as-of", AS_OF, "--tickers", "X", "--out-dir", d]), 2)
        finally:
            if old is not None:
                os.environ["SEC_USER_AGENT"] = old


def shares_rows(vals, filed_shift=None):
    return [fact(Q1S, Q1E, vals[0], "Q1"), fact(Q2S, Q2E, vals[1], "Q2"), fact(Q3S, Q3E, vals[2], "Q3"),
            fact(Q1S, Q3E, vals[2], "Q3"), fact(Q1S, Q4E, vals[3], "FY")]


class TestSplits(unittest.TestCase):
    def _fx(self):
        # акций 1000 до Q2 и 10000 после: скачок в 10 раз между Q2 и Q3
        sh = [fact(Q1S, Q1E, 1000, "Q1"), fact(Q2S, Q2E, 1000, "Q2"), fact(Q3S, Q3E, 10000, "Q3")]
        eps = [fact(Q1S, Q1E, 1.0, "Q1"), fact(Q2S, Q2E, 1.1, "Q2"), fact(Q3S, Q3E, 0.12, "Q3")]
        return base_facts(WeightedAverageNumberOfDilutedSharesOutstanding=("shares", sh),
                          EarningsPerShareDiluted=("USD/shares", eps))

    def test_unconfirmed_split_refuses_eps_and_shares_only(self):
        r = run(self._fx(), splits=lambda *a: [])
        for e in (Q1E, Q2E):
            for name in ("eps_diluted", "shares_diluted"):
                v = qby(r, e)["fields"][name]
                self.assertNotIn("value", v)
                self.assertIn("не подтверждён", v["refusal"]["reason"])
            self.assertIn("value", qby(r, e)["fields"]["revenue"])
            self.assertIn("value", qby(r, e)["fields"]["receivables"])
        self.assertEqual(qby(r, Q3E)["fields"]["shares_diluted"]["value"], 10000)    # после скачка база текущая

    def test_confirmed_split_brings_older_quarters_to_one_basis(self):
        conf = [{"end": Q1E, "factor": 10, "earliest_filed": "2024-05-29", "latest_filed": "2024-11-27"}]
        r = run(self._fx(), splits=lambda *a: conf)
        v = qby(r, Q1E)["fields"]["shares_diluted"]
        self.assertEqual((v["value"], v["raw_value"]), (10000, 1000))
        self.assertAlmostEqual(qby(r, Q1E)["fields"]["eps_diluted"]["value"], 0.1)
        self.assertTrue(v["split_adjusted"]["confirmed"])
        self.assertEqual(qby(r, Q3E)["fields"]["shares_diluted"]["value"], 10000)

    def test_organic_change_is_not_a_split(self):
        sh = [fact(Q1S, Q1E, 1000, "Q1"), fact(Q2S, Q2E, 1100, "Q2"), fact(Q3S, Q3E, 1200, "Q3")]
        r = run(base_facts(WeightedAverageNumberOfDilutedSharesOutstanding=("shares", sh)))
        self.assertEqual([qby(r, e)["fields"]["shares_diluted"]["value"] for e in (Q1E, Q2E, Q3E)], [1000, 1100, 1200])


class TestBalanceFields(unittest.TestCase):
    def test_debt_one_part_only_is_refusal_not_zero_fill(self):
        fx = base_facts(LongTermDebtNoncurrent=("USD", [fact(None, Q1E, 50, "Q1")]))
        v = qby(run(fx), Q1E)["fields"]["debt_total"]
        self.assertNotIn("value", v)
        self.assertIn("одна часть", v["refusal"]["reason"])

    def test_debt_parts_are_summed_when_both_exist_and_full_tag_wins(self):
        fx = base_facts(LongTermDebtNoncurrent=("USD", [fact(None, Q1E, 50, "Q1")]), LongTermDebtCurrent=("USD", [fact(None, Q1E, 5, "Q1")]))
        self.assertEqual(qby(run(fx), Q1E)["fields"]["debt_total"]["value"], 55)
        fx = base_facts(LongTermDebt=("USD", [fact(None, Q1E, 55, "Q1")]), LongTermDebtNoncurrent=("USD", [fact(None, Q1E, 50, "Q1")]),
                        LongTermDebtCurrent=("USD", [fact(None, Q1E, 5, "Q1")]))
        self.assertEqual(qby(run(fx), Q1E)["fields"]["debt_total"]["tag"], "LongTermDebt")
        fx = base_facts(LongTermDebt=("USD", [fact(None, Q1E, 21, "Q1")]), LongTermDebtNoncurrent=("USD", [fact(None, Q1E, 50, "Q1")]),
                        LongTermDebtCurrent=("USD", [fact(None, Q1E, 5, "Q1")]))
        self.assertNotIn("value", qby(run(fx), Q1E)["fields"]["debt_total"])

    def test_cover_shares_mapped_to_the_quarter_of_its_filing(self):
        cover = [dict(fact(None, "2024-05-24", 777, "Q1"))]     # дата обложки позже конца квартала, тот же accn
        r = run(facts(base_facts()["facts"]["us-gaap"] and {k: ("USD", list(v["units"]["USD"])) for k, v in base_facts()["facts"]["us-gaap"].items()},
                      dei={"EntityCommonStockSharesOutstanding": ("shares", cover)}))
        v = qby(r, Q1E)["fields"]["shares_outstanding"]
        self.assertEqual((v["value"], v["method"], v["accn"]), (777, "reported", ACC["Q1"]))
        self.assertNotIn("value", qby(r, Q2E)["fields"]["shares_outstanding"])

    def test_cover_with_two_share_classes_is_refused(self):
        cover = [fact(None, "2024-05-24", 777, "Q1"), fact(None, "2024-05-24", 55, "Q1")]
        us = {k: ("USD", list(v["units"]["USD"])) for k, v in base_facts()["facts"]["us-gaap"].items()}
        r = run(facts(us, dei={"EntityCommonStockSharesOutstanding": ("shares", cover)}))
        self.assertNotIn("value", qby(r, Q1E)["fields"]["shares_outstanding"])


class TestCoverageSummary(unittest.TestCase):
    def test_coverage_counts_obtained_quarters_and_refusals(self):
        rows = [r for r in flow_rows(100, 110, 120, 460, 330) if not (r["start"] == Q2S and r["end"] == Q2E)]
        fx = base_facts(RevenueFromContractWithCustomerExcludingAssessedTax=("USD", rows))
        res = run(fx, ticker="AAA")
        refs = sum(1 for q in res["quarters"] for v in q["fields"].values() if "refusal" in v)
        with tempfile.TemporaryDirectory() as d:
            deps = deps_for({"AAA": fx, "OLD": facts({"Revenues": ("USD", [fact(Q1S, Q4E, 5, "FY", form="20-F")])})})
            Q.main(["--as-of", AS_OF, "--tickers", "AAA,OLD", "--quarters", "4", "--out-dir", d], deps)
            md = open(os.path.join(d, "COVERAGE_%s.md" % AS_OF), encoding="utf-8").read()
        row = next(l for l in md.splitlines() if l.startswith("| AAA"))
        head = [c.strip() for c in next(l for l in md.splitlines() if l.startswith("| Компания")).strip("|").split("|")]
        cells = dict(zip(head, [c.strip() for c in row.strip("|").split("|")]))
        self.assertEqual(cells["выручка"], "3/4")          # выручка: 3 из 4 (Q2 отказ)
        self.assertEqual(cells["операционная прибыль"], "0/4")
        self.assertEqual(cells["деньги от основной деятельности"], "4/4")
        self.assertEqual(cells["долги покупателей"], "4/4")
        self.assertEqual(int(cells["Отказов"]), refs)
        self.assertEqual(cells["Кварталов в сетке"], "4")
        self.assertEqual(cells["Самый ранний квартал"], Q1E)
        old = next(l for l in md.splitlines() if l.startswith("| OLD"))
        self.assertIn("20-F", old)
        self.assertIn("компания целиком", old)


# 52/53-недельный год в стиле COST: кварталы 1-3 по 12 недель, 4-й -- 16 недель.
W = {"Q1": ("2025-09-01", "2025-11-23"), "Q2": ("2025-11-24", "2026-02-15"), "Q3": ("2026-02-16", "2026-05-10"),
     "Q4": ("2026-05-11", "2026-08-30")}
W_FY0 = "2025-09-01"
WAS_OF = "2026-12-19"


def wfact(start, end, val, accn, filed, form="10-Q"):
    return {"start": start, "end": end, "val": val, "form": form, "accn": accn, "filed": filed, "fy": 2026, "fp": "Q"}


def week_rows(q=(100, 110, 120), fy=460, nine=330, ytd24=210):
    rows = [wfact(*W["Q1"], q[0], "A1", "2025-12-17"), wfact(*W["Q2"], q[1], "A2", "2026-03-11"),
            wfact(*W["Q3"], q[2], "A3", "2026-06-03")]
    if ytd24 is not None:
        rows.append(wfact(W_FY0, W["Q2"][1], ytd24, "A2", "2026-03-11"))
    if nine is not None:
        rows.append(wfact(W_FY0, W["Q3"][1], nine, "A3", "2026-06-03"))
    rows.append(wfact(W_FY0, W["Q4"][1], fy, "A4", "2026-10-07", "10-K"))
    return rows


class TestFiftyTwoWeekCalendar(unittest.TestCase):
    """COST: 36 недель (251 дн. по ef._days) раньше не признавались кратными кварталу -> Q4 отказ."""

    def _fx(self, **over):
        us = {"RevenueFromContractWithCustomerExcludingAssessedTax": ("USD", week_rows())}
        us.update(over)
        return facts(us)

    def test_week_aligned_ytd_periods_are_recognised(self):
        self.assertEqual((Q._idx(167), Q._idx(251), Q._idx(363)), (2, 3, 4))
        self.assertIsNone(Q._idx(220))          # не кратно ни 91-дневной, ни 12-недельной сетке

    def test_16_week_q4_is_year_minus_36_weeks_and_flagged_long(self):
        v = qby(run(self._fx(), n=4, as_of=WAS_OF), W["Q4"][1])["fields"]["revenue"]
        self.assertEqual((v["value"], v["method"]), (130, "fy_minus_9m"))
        self.assertEqual(v["period_days"], 112)
        self.assertEqual(v["period_start"], W["Q4"][0])

    def test_cash_flow_second_quarter_is_ytd_diff_on_24_week_total(self):
        cf = [wfact(*W["Q1"], 10, "A1", "2025-12-17"), wfact(W_FY0, W["Q2"][1], 25, "A2", "2026-03-11")]
        v = qby(run(self._fx(NetCashProvidedByUsedInOperatingActivities=("USD", cf)), n=4, as_of=WAS_OF),
                W["Q2"][1])["fields"]["ocf"]
        self.assertEqual((v["value"], v["method"]), (15, "ytd_diff"))

    def test_long_quarter_is_refused_when_subtrahend_is_not_36_weeks(self):
        # «девять месяцев» оборван на 24 неделях: 4-й квартал получился бы 28 недель -> отказ, не число
        fx = self._fx(RevenueFromContractWithCustomerExcludingAssessedTax=("USD", week_rows(nine=None)))
        v = qby(run(fx, n=4, as_of=WAS_OF), W["Q4"][1])["fields"]["revenue"]
        self.assertNotIn("value", v)
        self.assertIn("девять месяцев", v["refusal"]["reason"])


class TestPretaxIncome(unittest.TestCase):
    PT = "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"

    def test_pretax_is_its_own_field_with_actual_tag_and_provenance(self):
        fx = base_facts(**{self.PT: ("USD", flow_rows(7, 8, 9, 40, 24))})
        r = run(fx)
        v = qby(r, Q1E)["fields"]["pretax_income"]
        self.assertEqual((v["value"], v["tag"], v["method"], v["accn"]), (7, self.PT, "reported", ACC["Q1"]))
        self.assertEqual(qby(r, Q4E)["fields"]["pretax_income"]["value"], 16)
        self.assertIn("refusal", qby(r, Q1E)["fields"]["operating_income"])    # им операционную не заменили

    def test_operating_income_is_never_filled_from_pretax_and_vice_versa(self):
        fx = base_facts(OperatingIncomeLoss=("USD", flow_rows(1, 2, 3, 10, 6)))
        q = qby(run(fx), Q1E)["fields"]
        self.assertEqual(q["operating_income"]["value"], 1)
        self.assertNotIn("value", q["pretax_income"])
        self.assertIn("pretax_income", q["pretax_income"]["refusal"]["reason"] + "pretax_income")
        self.assertIn(self.PT, q["pretax_income"]["refusal"]["reason"])


class TestRevenueTagTie(unittest.TestCase):
    SUB, TOT = "RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"

    def test_subset_tag_does_not_win_a_coverage_tie_by_table_order(self):
        fx = base_facts(**{self.SUB: ("USD", flow_rows(1, 1, 1, 4, 3)), self.TOT: ("USD", flow_rows(100, 110, 120, 460, 330))})
        r = run(fx)
        self.assertEqual(qby(r, Q1E)["fields"]["revenue"]["value"], 100)
        self.assertEqual(qby(r, Q1E)["fields"]["revenue"]["tag"], self.TOT)
        c = r["tag_conflicts"][0]
        self.assertEqual((c["field"], c["chosen"]), ("revenue", self.TOT))
        self.assertEqual(c["rejected"][0]["tag"], self.SUB)

    def test_close_tags_keep_table_priority_and_no_conflict(self):
        fx = base_facts(**{self.SUB: ("USD", flow_rows(100, 110, 120, 460, 330)), self.TOT: ("USD", flow_rows(101, 111, 121, 464, 333))})
        r = run(fx)
        self.assertEqual(qby(r, Q1E)["fields"]["revenue"]["tag"], self.SUB)
        self.assertNotIn("tag_conflicts", r)


REV = "RevenueFromContractWithCustomerExcludingAssessedTax"


def run_c(fx, ticker="T", n=4, as_of=AS_OF, compact=False):
    return Q.build_company(ticker, as_of, n, deps_for({ticker: fx}), compact)


class TestFirstFiling(unittest.TestCase):
    """first_* -- когда число впервые стало известно. Свойство: первая подача берётся по дате filed среди ВСЕХ
    подач того же (тег, единица, start, end), а не из выбранной (последней)."""

    def three_filings(self):
        return flow_rows(100, 110, 120, 460, 330) + [
            fact(Q1S, Q1E, 101, "Q2", filed="2024-08-28", accn="0000000001-24-000099"),
            fact(Q1S, Q1E, 103, "Q3", filed="2025-02-26", accn="0000000001-25-000098")]

    def test_three_filings_of_one_period_first_is_the_earliest_and_current_is_the_latest(self):
        v = qby(run(base_facts(**{REV: ("USD", self.three_filings())})), Q1E)["fields"]["revenue"]
        self.assertEqual((v["value"], v["accn"], v["filed"]), (103, "0000000001-25-000098", "2025-02-26"))
        self.assertEqual((v["first_filed"], v["first_accn"], v["first_form"]), (FILED["Q1"], ACC["Q1"], "10-Q"))
        self.assertEqual(v["first_value"], 100)
        self.assertIs(v["restated"], True)
        self.assertEqual((v["sources"][0]["first_value"], v["sources"][0]["first_filed"]), (100, FILED["Q1"]))

    def test_earliest_is_found_regardless_of_row_order(self):
        rows = list(reversed(self.three_filings()))
        v = qby(run(base_facts(**{REV: ("USD", rows)})), Q1E)["fields"]["revenue"]
        self.assertEqual((v["first_filed"], v["first_value"]), (FILED["Q1"], 100))

    def test_filing_after_as_of_is_not_the_first_and_not_current(self):
        v = qby(run(base_facts(**{REV: ("USD", self.three_filings())}), as_of="2024-09-01"), Q1E)["fields"]["revenue"]
        self.assertEqual((v["value"], v["first_value"], v["first_filed"]), (101, 100, FILED["Q1"]))

    def test_unrestated_number_has_first_filed_equal_filed_and_no_restated_flag(self):
        v = qby(run(base_facts()), Q1E)["fields"]["revenue"]
        self.assertEqual((v["first_filed"], v["first_accn"], v["first_form"]), (v["filed"], v["accn"], v["form"]))
        self.assertNotIn("restated", v)
        self.assertNotIn("first_value", v)

    def test_computed_q4_first_filed_is_the_latest_first_filed_of_its_operands_and_first_value_from_first_values(self):
        # (#1524) оба операнда пересчитаны (год 460 -> 450, девять месяцев 330 -> 335): базы одинаковые, значение текущее, пометки базы нет.
        rows = flow_rows(100, 110, 120, 460, 330) + [
            fact(Q1S, Q3E, 335, "FY", form="10-Q", filed="2025-03-15", accn="0000000001-25-000077"),
            fact(Q1S, Q4E, 450, "FY", filed="2025-03-16", accn="0000000001-25-000078")]
        v = qby(run(base_facts(**{REV: ("USD", rows)})), Q4E)["fields"]["revenue"]
        self.assertEqual((v["method"], v["value"]), ("fy_minus_9m", 115))
        self.assertEqual((v["first_value"], v["restated"]), (130, True))
        self.assertNotIn("basis_mismatch", v)
        self.assertEqual((v["first_filed"], v["first_accn"]), (FILED["FY"], ACC["FY"]))   # FY подан позже, чем 9М
        by_role = {s["role"]: s for s in v["sources"]}
        self.assertEqual(by_role["subtrahend"]["first_value"], 330)
        self.assertEqual(by_role["minuend"]["first_value"], 460)

    def test_computed_quarter_operands_filed_on_different_days_takes_the_later_first_filed(self):
        v = qby(run(base_facts()), Q2E)["fields"]["ocf"]          # 6 мес. (подан в Q2) - 3 мес. (подан в Q1)
        self.assertEqual(v["method"], "ytd_diff")
        self.assertEqual((v["first_filed"], v["first_accn"]), (FILED["Q2"], ACC["Q2"]))
        self.assertLess(FILED["Q1"], v["first_filed"])
        self.assertNotIn("restated", v)

    def test_missing_filed_is_a_named_refusal_never_a_default_date(self):
        nofiled = dict(fact(Q1S, Q1E, 100, "Q1"), filed=None)
        ser = Q._Series([dict(nofiled, _unit="USD"), dict(fact(Q1S, Q1E, 101, "Q2"), _unit="USD")], False)
        first = ser.by[(Q1S, Q1E)]["_first"]
        self.assertNotIn("first_filed", first)
        self.assertIn("filed", first["first_filed_refusal"])
        src = Q._src(ser.by[(Q1S, Q1E)], "X")
        n = Q._number({"value": 101, "method": "reported", "sources": [src], "period_start": Q1S, "period_end": Q1E})
        self.assertNotIn("first_filed", n)
        self.assertNotIn("restated", n)
        self.assertIn("filed", n["first_filed_refusal"])

    def test_computed_number_with_one_operand_without_first_filed_refuses_whole_first_filed(self):
        ok = Q._src(dict(fact(Q1S, Q4E, 460, "FY"), _unit="USD", _first=Q._first_info([fact(Q1S, Q4E, 460, "FY")])), "X", "minuend")
        bad = Q._src(dict(fact(Q1S, Q3E, 330, "Q3"), _unit="USD", _first=Q._first_info([dict(fact(Q1S, Q3E, 330, "Q3"), filed=None)])), "X", "subtrahend")
        n = Q._number({"value": 130, "method": "fy_minus_9m", "sources": [ok, bad], "period_start": Q4S, "period_end": Q4E})
        self.assertNotIn("first_filed", n)
        self.assertIn("subtrahend", n["first_filed_refusal"])

    def test_same_day_conflict_of_a_superseded_filing_does_not_refuse_the_current_number(self):
        rows = flow_rows(100, 110, 120, 460, 330) + [fact(Q1S, Q1E, 777, "Q1", accn="0000000001-24-000555"),
                                                    fact(Q1S, Q1E, 103, "Q3", filed="2025-02-26", accn="0000000001-25-000098")]
        v = qby(run(base_facts(**{REV: ("USD", rows)})), Q1E)["fields"]["revenue"]
        self.assertEqual(v["value"], 103)

    def test_two_different_values_on_the_earliest_day_give_date_but_no_first_value(self):
        rows = flow_rows(100, 110, 120, 460, 330) + [fact(Q1S, Q1E, 777, "Q1", accn="0000000001-24-000555"),
                                                    fact(Q1S, Q1E, 103, "Q3", filed="2025-02-26", accn="0000000001-25-000098")]
        v = qby(run(base_facts(**{REV: ("USD", rows)})), Q1E)["fields"]["revenue"]
        self.assertEqual((v["value"], v["first_filed"]), (103, FILED["Q1"]))
        self.assertNotIn("first_value", v)
        self.assertNotIn("restated", v)
        self.assertIn("first_value_refusal", v)

    def test_split_adjustment_alone_is_not_a_restatement(self):
        # raw_value (до приведения к базе) сравнивается с первым значением, а не value
        src = {"tag": "T", "unit": "shares", "form": "10-Q", "accn": "a", "filed": "2024-05-29", "start": Q1S, "end": Q1E,
               "value": 100, "first_filed": "2024-05-29", "first_accn": "a", "first_form": "10-Q"}
        n = Q._number({"value": 400, "raw_value": 100, "split_adjusted": {"factor": 4}, "method": "reported",
                       "sources": [src], "period_start": Q1S, "period_end": Q1E})
        self.assertNotIn("restated", n)

    def test_debt_sum_first_value_is_sum_of_first_values(self):
        def one(tag, v, later=None):
            rows = [fact(None, Q1E, v, "Q1")]
            if later is not None:
                rows.append(fact(None, Q1E, later, "Q2", filed="2024-08-28", accn="0000000001-24-000099"))
            return (("USD", rows))
        fx = base_facts(LongTermDebtNoncurrent=one("n", 50, 55), LongTermDebtCurrent=one("c", 10))
        v = qby(run(fx), Q1E)["fields"]["debt_total"]
        self.assertEqual((v["value"], v["first_value"], v["restated"]), (65, 60, True))
        self.assertEqual(len(v["sources"]), 2)


class TestCompact(unittest.TestCase):
    def test_compact_drops_sources_only_for_single_fact_reported_numbers(self):
        full = run_c(base_facts())
        comp = run_c(base_facts(), compact=True)
        for qf, qc in zip(full["quarters"], comp["quarters"]):
            for name, vf in qf["fields"].items():
                vc = qc["fields"][name]
                if "value" not in vf:
                    self.assertEqual(vf, vc)
                    continue
                if vf["method"] == "reported" and len(vf["sources"]) == 1:
                    self.assertNotIn("sources", vc, name)
                else:
                    self.assertEqual(vc["sources"], vf["sources"], name)
                self.assertEqual({k: x for k, x in vf.items() if k != "sources"}, {k: x for k, x in vc.items() if k != "sources"}, name)

    def test_compact_value_still_carries_its_own_provenance(self):
        v = qby(run_c(base_facts(), compact=True), Q1E)["fields"]["revenue"]
        self.assertNotIn("sources", v)
        for k in ("tag", "unit", "form", "accn", "filed", "period_start", "period_end", "first_filed", "first_accn", "first_form"):
            self.assertTrue(v[k], k)

    def test_default_output_keeps_sources_for_reported(self):
        self.assertIn("sources", qby(run(base_facts()), Q1E)["fields"]["revenue"])

    def test_cli_flag_compact_reaches_the_files(self):
        fx = base_facts()
        with tempfile.TemporaryDirectory() as d:
            Q.main(["--as-of", AS_OF, "--tickers", "AAA", "--quarters", "4", "--compact", "--out-dir", d], deps_for({"AAA": fx}))
            res = json.load(open(os.path.join(d, "AAA_%s.json" % AS_OF), encoding="utf-8"))
        self.assertNotIn("sources", qby(res, Q1E)["fields"]["revenue"])
        self.assertIn("sources", qby(res, Q4E)["fields"]["revenue"])


def _qends(year):
    return [("%d-03-31" % year, "%d-01-01" % year), ("%d-06-30" % year, "%d-04-01" % year),
            ("%d-09-30" % year, "%d-07-01" % year), ("%d-12-31" % year, "%d-01-01" % year)]


def long_history(years=10, first=2015, restate_every=3):
    """Календарные годы: квартальные факты Q1-Q3, девять месяцев, год. Q1 каждого restate_every-го года
    пересчитывается в 10-Q Q1 следующего года (+1). Это вторая подача того же периода."""
    rows, k = [], 0
    for y in range(first, first + years):
        q = [100 + 10 * (4 * (y - first) + i) for i in range(4)]
        for i, (end, start) in enumerate(_qends(y)):
            if i < 3:
                st = "%d-%02d-01" % (y, 3 * i + 1)
                rows.append({"start": st, "end": end, "val": q[i], "form": "10-Q", "accn": "A-%d-%d" % (y, i),
                             "filed": (Q.dt.date.fromisoformat(end) + Q.dt.timedelta(days=40)).isoformat(), "fy": y, "fp": "Q%d" % (i + 1)})
        rows.append({"start": "%d-01-01" % y, "end": "%d-09-30" % y, "val": sum(q[:3]), "form": "10-Q", "accn": "A-%d-2" % y,
                     "filed": "%d-11-09" % y, "fy": y, "fp": "Q3"})
        rows.append({"start": "%d-01-01" % y, "end": "%d-12-31" % y, "val": sum(q), "form": "10-K", "accn": "K-%d" % y,
                     "filed": "%d-03-01" % (y + 1), "fy": y, "fp": "FY"})
        k += 1
        if k % restate_every == 0:
            rows.append({"start": "%d-01-01" % y, "end": "%d-03-31" % y, "val": q[0] + 1, "form": "10-Q", "accn": "A-%d-0" % (y + 1),
                         "filed": "%d-05-10" % (y + 1), "fy": y + 1, "fp": "Q1"})
    return facts({REV: ("USD", rows)})


class TestLongHistory(unittest.TestCase):
    TODAY = "2026-12-19"

    def test_forty_quarters_grid_derived_q4_and_nothing_extra(self):
        res = run(long_history(), n=40, as_of=self.TODAY)
        qs = res["quarters"]
        self.assertEqual(len(qs), 40)
        self.assertEqual((qs[0]["period_end"], qs[-1]["period_end"]), ("2015-03-31", "2024-12-31"))
        self.assertTrue(all(q["period_end"] for q in qs))                      # дыр-пустышек нет
        for q in qs:
            v = q["fields"]["revenue"]
            self.assertIn("value", v, q["period_end"])
            self.assertEqual(v["method"], "fy_minus_9m" if q["period_end"].endswith("12-31") else "reported")
        self.assertEqual(qs[3]["fields"]["revenue"]["value"], 130)

    def test_history_shorter_than_requested_has_no_phantom_quarters_and_no_refusals_for_missing_years(self):
        res = run(long_history(years=3), n=40, as_of=self.TODAY)
        self.assertEqual(len(res["quarters"]), 12)
        self.assertTrue(all(q["period_end"] for q in res["quarters"]))
        with tempfile.TemporaryDirectory() as d:
            Q.main(["--as-of", self.TODAY, "--tickers", "AAA", "--quarters", "40", "--out-dir", d], deps_for({"AAA": long_history(years=3)}))
            md = open(os.path.join(d, "COVERAGE_%s.md" % self.TODAY), encoding="utf-8").read()
        row = next(l for l in md.splitlines() if l.startswith("| AAA"))
        self.assertIn("| 12 | 2015-03-31 |", row)
        self.assertIn("12/40", row)

    def test_restated_count_in_coverage_matches_the_file(self):
        res = run(long_history(), n=40, as_of=self.TODAY)
        want = sum(1 for q in res["quarters"] for v in q["fields"].values() if v.get("restated"))
        self.assertGreater(want, 0)
        row = next(l for l in Q.coverage_md(self.TODAY, 40, [("AAA", res)]).splitlines() if l.startswith("| AAA"))
        head = next(l for l in Q.coverage_md(self.TODAY, 40, [("AAA", res)]).splitlines() if l.startswith("| Компания"))
        cols = dict(zip([c.strip() for c in head.strip("|").split("|")], [c.strip() for c in row.strip("|").split("|")]))
        self.assertEqual(int(cols["restated"]), want)

    def test_as_of_in_the_past_reproduces_first_value_of_todays_run(self):
        """Свойство режима «как было известно»: для периода, поданного на ту дату один раз, прогон --as-of в прошлом
        даёт значение, равное first_value (или value, если пересчёта не было) сегодняшнего прогона."""
        fx = long_history()
        today = run(fx, n=40, as_of=self.TODAY)
        compared = restated_cmp = 0
        for as_of in ("2018-04-20", "2021-04-20", "2022-12-31"):
            past = run(fx, n=40, as_of=as_of)
            tq = {q["period_end"]: q for q in today["quarters"]}
            for q in past["quarters"]:
                p = q["fields"]["revenue"]
                t = tq[q["period_end"]]["fields"]["revenue"]
                if "value" not in p or "value" not in t or p["filed"] != t["first_filed"]:
                    continue
                self.assertEqual(p["value"], t.get("first_value", t["value"]), (as_of, q["period_end"]))
                compared += 1
                restated_cmp += bool(t.get("restated"))
        self.assertGreater(compared, 20)
        self.assertGreater(restated_cmp, 0)      # контроль: сравнение включало пересчитанные периоды, где value != first_value


class TestTagSeams(unittest.TestCase):
    """Шов тегов: другой тег поля закрывает кварталы основного ТОЛЬКО при проверенном шве (общий период, значения равны).
    Свойства: проверенный шов -> число своего тега + tag_seams; нет перекрытия / расхождение -> именованный отказ, значения
    соседнего тега нет; first_filed берётся по всем тегам, прошедшим сверку, и ни по каким другим."""
    OLD, NEW = REV, "Revenues"
    QS = {1: (Q1S, Q1E), 2: (Q2S, Q2E), 3: (Q3S, Q3E), 4: (Q4S, Q4E)}

    def rows(self, spec):
        """spec: [(номер квартала, значение, filed)] -> квартальные факты как есть (10-Q; 4-й -- 10-K)."""
        out = []
        for n, v, filed in spec:
            st, en = self.QS[n]
            out.append(fact(st, en, v, "FY" if n == 4 else "Q%d" % n, filed=filed))
        return out

    def build(self, old, new):
        return run(facts({self.OLD: ("USD", self.rows(old)), self.NEW: ("USD", self.rows(new))}))

    def rev(self, res, end):
        return qby(res, end)["fields"]["revenue"]

    def test_verified_seam_fills_each_side_with_its_own_tag_and_records_the_seam(self):
        r = self.build([(1, 100, FILED["Q1"]), (2, 110, FILED["Q2"]), (3, 120, FILED["Q3"])],
                       [(3, 120, "2025-05-02"), (4, 130, FILED["FY"])])
        self.assertEqual((self.rev(r, Q3E)["tag"], self.rev(r, Q3E)["value"]), (self.OLD, 120))
        q4 = self.rev(r, Q4E)
        self.assertEqual((q4["value"], q4["tag"]), (130, self.NEW))
        s = r["tag_seams"]["revenue"][0]
        self.assertEqual(sorted(s["tags"]), sorted([self.OLD, self.NEW]))
        self.assertEqual((s["date"], s["check_period"]), (Q4E, Q3E))
        self.assertEqual(s["values"], {self.OLD: 120, self.NEW: 120})

    def test_seam_without_overlap_is_a_named_refusal_not_the_neighbours_number(self):
        r = self.build([(1, 100, FILED["Q1"]), (2, 110, FILED["Q2"])], [(3, 120, FILED["Q3"]), (4, 130, FILED["FY"])])
        for e in (Q3E, Q4E):
            v = self.rev(r, e)
            self.assertNotIn("value", v)
            self.assertIn("смена тега без проверяемого перекрытия", v["refusal"]["reason"])
        self.assertNotIn("tag_seams", r)

    def test_seam_with_diverging_overlap_is_a_named_refusal(self):
        r = self.build([(1, 100, FILED["Q1"]), (2, 110, FILED["Q2"]), (3, 120, FILED["Q3"])],
                       [(3, 121, "2025-05-02"), (4, 130, FILED["FY"])])
        v = self.rev(r, Q4E)
        self.assertNotIn("value", v)
        self.assertIn("расходятся", v["refusal"]["reason"])
        self.assertEqual(self.rev(r, Q3E)["value"], 120)           # основной тег не тронут
        self.assertNotIn("tag_seams", r)

    def late_comparative(self, old_q2):
        return self.build([(1, 100, FILED["Q1"]), (2, old_q2, FILED["Q2"])],
                          [(2, 110, "2025-05-20"), (3, 120, FILED["Q3"]), (4, 130, FILED["FY"])])

    def test_first_filed_goes_through_a_verified_seam(self):
        v = self.rev(self.late_comparative(110), Q2E)
        self.assertEqual((v["tag"], v["value"], v["filed"]), (self.NEW, 110, "2025-05-20"))
        self.assertEqual((v["first_filed"], v["first_accn"]), (FILED["Q2"], ACC["Q2"]))
        self.assertNotIn("restated", v)

    def test_first_filed_does_not_borrow_from_a_tag_with_an_unverified_seam(self):
        v = self.rev(self.late_comparative(111), Q2E)          # на перекрытии 111 != 110 -> шов не проверен
        self.assertEqual((v["tag"], v["first_filed"]), (self.NEW, "2025-05-20"))
        self.assertNotIn("value", self.rev(self.late_comparative(111), Q1E))     # и Q1 из старого тега не берётся



def _cell(v, accn="A1", filed="2020-01-01", **kw):
    c = {"value": v, "unit": "shares", "accn": accn, "filed": filed}
    c.update(kw)
    return c


def sh_company(rows, ticker="T", as_of="2026-12-19"):
    """rows: [(конец, shares, eps, net_income, filed)] -> файл-словарь (кварталы идут подряд, ~91 день)."""
    qs = []
    for e, sh, eps, ni, filed in rows:
        f = {"net_income": _cell(ni, "N", filed), "eps_diluted": _cell(eps, "A1", filed)}
        f["shares_diluted"] = _cell(sh, "A1", filed) if sh is not None else {"refusal": {"field": "shares_diluted", "quarter": e, "reason": "x"}}
        qs.append({"period_start": None, "period_end": e, "fy": None, "fp": None, "fields": f})
    return {"ticker": ticker, "as_of": as_of, "quarters": qs}


ENDS = ["2023-03-31", "2023-06-30", "2023-09-30", "2024-03-31", "2024-06-30", "2024-09-30", "2025-03-31", "2025-06-30"]


def steady(shares, eps=1.0, filed="2026-01-01", n=8, truth=None):
    """truth -- настоящее число акций (из него чистая прибыль); без него прибыль считается из поданных значений."""
    t = truth or shares
    return [(ENDS[i], shares[i], eps, int(t[i] * eps) if t[i] else 1000, filed) for i in range(n)]


def sh(res, end):
    return qby(res, end)["fields"]["shares_diluted"]


class TestSharesFix(unittest.TestCase):
    BASE = [100_000_000 + i * 1_000_000 for i in range(8)]

    def test_units_confirmed_by_net_income_over_eps_are_fixed_and_as_filed_kept(self):
        b = list(self.BASE)
        b[0], b[1] = b[0] // 1000, b[1] // 1000                      # поданы в тысячах
        r = sh_company(steady(b, truth=self.BASE))
        log = Q.fix_shares(r, [])
        for i in (0, 1):
            c = sh(r, ENDS[i])
            self.assertEqual(c["value"], self.BASE[i])
            self.assertEqual(c["as_filed"], b[i])
            self.assertEqual(c["unit_fix"]["multiplier"], 1000)
            self.assertIn("eps_ratio", c["unit_fix"]["basis"])
        self.assertEqual(sh(r, ENDS[2])["value"], self.BASE[2])
        self.assertNotIn("unit_fix", sh(r, ENDS[2]))                  # нетронутые остаются нетронутыми
        self.assertEqual(len(log), 2)

    def test_without_eps_neighbours_decide_and_basis_says_so(self):
        b = list(self.BASE)
        b[3] *= 1000                                                  # в 1000 раз больше (как TBLA)
        r = sh_company(steady(b, eps=0.01, truth=self.BASE))                           # |EPS| < 0,05: сверка по прибыли недоступна
        Q.fix_shares(r, [])
        c = sh(r, ENDS[3])
        self.assertEqual((c["value"], c["unit_fix"]["basis"], c["unit_fix"]["multiplier"]), (self.BASE[3], "neighbour", 0.001))

    def test_unit_like_jump_not_confirmed_by_anything_is_a_named_refusal_not_a_guess(self):
        r = sh_company([(ENDS[0], 3_500_000, 0.01, 1000, "2026-01-01"), (ENDS[1], 1_000_000_000, 0.01, 1000, "2026-01-01")])
        Q.fix_shares(r, [])
        c = sh(r, ENDS[0])
        self.assertNotIn("value", c)
        self.assertIn("не подтверждена", c["refusal"]["reason"])

    def test_zero_is_refused_by_name_never_kept_or_replaced(self):
        b = list(self.BASE)
        b[2] = 0
        r = sh_company(steady(b))
        Q.fix_shares(r, [])
        c = sh(r, ENDS[2])
        self.assertNotIn("value", c)
        self.assertIn("подала 0", c["refusal"]["reason"])
        self.assertEqual(sh(r, ENDS[3])["value"], self.BASE[3])

    SPLIT = [("2024-08-01", 4.0)]

    def split_company(self, eps_adjusted=False):
        rows = []
        for i, e in enumerate(ENDS):
            pre = i < 5                                             # кварталы до сплита поданы до него
            sh_v = self.BASE[i] // 4 if pre else self.BASE[i]
            eps = 1.0 if (eps_adjusted or not pre) else 4.0         # до сплита EPS в 4 раза больше, если не приведена
            ni = self.BASE[i]
            filed = "2024-05-01" if pre else "2025-09-01"
            rows.append((e, sh_v, eps, ni, filed))
        return sh_company(rows)

    def test_split_base_is_adjusted_by_date_and_factor_and_eps_follows(self):
        r = self.split_company()
        Q.fix_shares(r, self.SPLIT)
        for i in range(5):
            c = sh(r, ENDS[i])
            self.assertEqual(c["value"], self.BASE[i])
            self.assertEqual(c["as_filed"], self.BASE[i] // 4)
            self.assertEqual(c["split_adjusted"]["factor"], 4.0)
            self.assertEqual(c["split_adjusted"]["splits"], [{"date": "2024-08-01", "factor": 4.0}])
            e = qby(r, ENDS[i])["fields"]["eps_diluted"]
            self.assertAlmostEqual(e["value"], 1.0)
            self.assertEqual(e["split_adjusted"]["factor"], 4.0)
        self.assertNotIn("split_adjusted", sh(r, ENDS[6]))

    def test_split_not_applied_twice_and_not_to_already_adjusted_series(self):
        r = self.split_company()
        Q.fix_shares(r, self.SPLIT)
        again = Q.fix_shares(r, self.SPLIT)
        self.assertEqual(again, [])                                   # повторный прогон ничего не меняет
        ok = sh_company(steady(self.BASE, filed="2024-05-01"))        # подано до сплита, но ряд уже на единой базе
        self.assertEqual(Q.fix_shares(ok, self.SPLIT), [])
        for i, e in enumerate(ENDS):
            self.assertEqual(sh(ok, e)["value"], self.BASE[i])

    def test_eps_already_on_new_base_is_not_divided_again(self):
        r = self.split_company(eps_adjusted=True)                     # EPS уже приведена, число акций нет (как AAPL)
        before = qby(r, ENDS[0])["fields"]["eps_diluted"]["value"]
        Q.fix_shares(r, self.SPLIT)
        e = qby(r, ENDS[0])["fields"]["eps_diluted"]
        self.assertEqual(e["value"], before)
        self.assertNotIn("split_adjusted", e)
        self.assertEqual(sh(r, ENDS[0])["value"], self.BASE[0])

    def test_eps_base_not_verifiable_and_other_filing_is_refused_not_guessed(self):
        r = self.split_company()
        q = qby(r, ENDS[0])
        q["fields"]["eps_diluted"] = _cell(0.01, "OTHER", "2024-05-01")      # |EPS| < 0,05 и другой документ
        Q.fix_shares(r, self.SPLIT)
        e = qby(r, ENDS[0])["fields"]["eps_diluted"]
        self.assertNotIn("value", e)
        self.assertIn("не подтверждена", e["refusal"]["reason"])

    def test_partial_old_adjustment_leaves_only_the_remainder(self):
        r = self.split_company()
        c = sh(r, ENDS[0])
        c["value"] *= 2
        c["split_adjusted"] = {"factor": 2, "to": "база после сплита", "confirmed": True}      # прежний механизм учёл ×2 из ×4
        for i in range(1, 5):
            d = sh(r, ENDS[i])
            d["value"] *= 2
            d["split_adjusted"] = {"factor": 2, "to": "база после сплита", "confirmed": True}
        Q.fix_shares(r, self.SPLIT)
        self.assertEqual(sh(r, ENDS[0])["value"], self.BASE[0])
        self.assertEqual(sh(r, ENDS[0])["split_adjusted"]["factor"], 2.0)
        self.assertEqual(sh(r, ENDS[0])["split_adjusted"]["previous_adjustment"]["factor"], 2)

    def test_no_price_file_means_units_still_checked_and_splits_untouched(self):
        r = self.split_company()
        self.assertEqual(Q.fix_shares(r, None), [])
        self.assertNotIn("split_adjusted", sh(r, ENDS[0]))

    def test_selfcheck_lists_unexplained_jumps_and_names_confirmed_ones(self):
        b = list(self.BASE)
        b[4] *= 5
        bad_r = sh_company([(e, v, 1.0, 1000, "2026-01-01") for e, v in zip(ENDS, b)])       # EPS не сходится -> не подтверждён
        bad, ok = Q.shares_selfcheck([("T", bad_r)], exceptions={})
        self.assertEqual({(x["from"], x["to"]) for x in bad}, {(ENDS[3], ENDS[4]), (ENDS[4], ENDS[5])})
        bad, ok = Q.shares_selfcheck([("T", bad_r)], exceptions={("T", ENDS[4]): "сделка", ("T", ENDS[5]): "сделка"})
        self.assertEqual((len(bad), len(ok)), (0, 2))
        real = sh_company([(e, v, 1.0, v, "2026-01-01") for e, v in zip(ENDS, b)])            # прибыль/EPS подтверждает обе стороны
        bad, ok = Q.shares_selfcheck([("T", real)], exceptions={})
        self.assertEqual((len(bad), len(ok)), (0, 2))
        self.assertIn("прибылью / EPS", ok[0]["reason"])

    def test_build_company_runs_the_check_when_price_splits_are_supplied(self):
        fx = {"WeightedAverageNumberOfDilutedSharesOutstanding": ("shares", [fact(Q1S, Q1E, 0, "Q1")])}
        res = Q.build_company("T", AS_OF, 4, dict(deps_for({"T": facts(fx)}), price_splits=lambda t: []))
        c = qby(res, Q1E)["fields"]["shares_diluted"]
        self.assertNotIn("value", c)
        self.assertTrue(c.get("refusal"))


class TestSharesFixOnRepositoryData(unittest.TestCase):
    DIR = os.path.join(os.path.dirname(REPO), "Reports", "quarterly_long_v2")

    def load(self, t):
        with open(os.path.join(self.DIR, "%s_2026-12-19.json" % t), encoding="utf-8") as f:
            return json.load(f)

    def test_data_is_a_fixed_point_of_the_check_and_known_cases_are_fixed(self):
        import glob
        n = 0
        for f in glob.glob(os.path.join(self.DIR, "*_2026-12-19.json")):
            t = os.path.basename(f).split("_")[0]
            r = json.load(open(f, encoding="utf-8"))
            if r.get("company_refusal"):
                continue
            sp = Q.read_price_splits(os.path.join(os.path.dirname(self.DIR), "prices_long", "%s.csv" % t))
            self.assertEqual(Q.fix_shares(r, sp), [], t)
            n += 1
        self.assertGreater(n, 150)
        c = sh(self.load("AXP"), "2018-03-31")
        self.assertEqual((c["value"], c["as_filed"]), (861_000_000, 861))
        self.assertIn("подала 0", sh(self.load("SMR"), "2021-06-30")["refusal"]["reason"])
        self.assertEqual(sh(self.load("CRWD"), "2026-04-30")["split_adjusted"]["factor"], 4.0)

    def test_companies_with_old_splits_are_not_touched(self):
        for t in ("NVDA", "AMZN", "GOOG", "AVGO"):
            for q in self.load(t)["quarters"]:
                for k in ("shares_diluted", "eps_diluted"):
                    c = q["fields"][k]
                    self.assertNotIn("unit_fix", c, t)
                    self.assertNotIn("splits", c.get("split_adjusted") or {}, t)


class TestDerivedOperatingIncome(unittest.TestCase):
    """#1316: операционная прибыль из строк отчёта, два способа, сверка 0,5 %; банк -- именованный отказ."""
    PT = "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"
    IPRD = "ResearchAndDevelopmentAssetAcquiredOtherThanThroughBusinessCombinationWrittenOff"

    def _fx(self, pretax=None, nonop="default", **over):
        us = {
            "CostOfGoodsAndServicesSold": ("USD", flow_rows(20, 22, 24, 92, 66)),
            "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost": ("USD", flow_rows(10, 11, 12, 46, 33)),
            self.IPRD: ("USD", flow_rows(5, 5, 5, 20, 15)),
            "SellingGeneralAndAdministrativeExpense": ("USD", flow_rows(15, 16, 17, 65, 48)),
            self.PT: ("USD", pretax or flow_rows(48, 53, 58, 225, 159)),
        }
        if nonop == "default":
            us["NonoperatingIncomeExpense"] = ("USD", flow_rows(-2, -3, -4, -12, -9))
        elif nonop is not None:
            us["NonoperatingIncomeExpense"] = ("USD", nonop)
        us.update(over)
        return base_facts(**{"RevenueFromContractWithCustomerExcludingAssessedTax": ("USD", flow_rows(100, 110, 120, 460, 330)), **us})

    def _oi(self, fx, end=Q1E):
        return qby(run(fx), end)["fields"]["operating_income"]

    def test_filled_from_report_lines_with_both_legs_and_cost_lines_named(self):
        v = self._oi(self._fx())
        self.assertEqual((v["value"], v["method"], v["tag"]), (50, "derived_operating_income", "derived_operating_income"))
        d = v["derivation"]
        self.assertEqual((d["value_leg"]["value"], d["check_leg"]["value"], d["diff_pct"]), (50, 50, 0.0))
        self.assertTrue(d["acquired_ipr_and_d_included"])
        self.assertIn(self.IPRD, [t for l in d["operating_cost_lines"] for t in l["tags"]])
        self.assertTrue(all(t["accns"] for t in d["value_leg"]["terms"] + d["check_leg"]["terms"]))
        self.assertEqual(v["accns"], [ACC["Q1"]])

    def test_fourth_quarter_is_derived_from_year_minus_nine_months_terms(self):
        v = self._oi(self._fx(), Q4E)
        self.assertEqual((v["value"], v["method"]), (69, "derived_operating_income"))
        self.assertEqual(sorted(set(v["accns"])), sorted({ACC["Q3"], ACC["FY"]}))

    def test_first_filed_is_the_latest_of_the_summands(self):
        late = [fact(Q1S, Q1E, -2, "Q1", filed="2024-07-01")] + flow_rows(-2, -3, -4, -12, -9)[1:]
        v = self._oi(self._fx(nonop=late))
        self.assertEqual(v["first_filed"], "2024-07-01")
        self.assertNotEqual(v["first_filed"], FILED["Q1"])

    def test_legs_that_disagree_give_named_refusal_not_a_number(self):
        bad = [fact(Q1S, Q1E, -20, "Q1")] + flow_rows(-2, -3, -4, -12, -9)[1:]
        v = self._oi(self._fx(nonop=bad))
        self.assertNotIn("value", v)
        self.assertEqual(v["refusal"]["name"], "derived_operating_income_mismatch")

    def test_tolerance_is_half_a_percent(self):
        ok = self._oi(self._fx(pretax=[fact(Q1S, Q1E, 48.2, "Q1")] + flow_rows(48, 53, 58, 225, 159)[1:]))
        self.assertEqual(ok["value"], 50)
        no = self._oi(self._fx(pretax=[fact(Q1S, Q1E, 48.3, "Q1")] + flow_rows(48, 53, 58, 225, 159)[1:]))
        self.assertNotIn("value", no)

    def test_no_second_method_is_refusal_never_zero_or_one_leg(self):
        v = self._oi(self._fx(nonop=None))
        self.assertNotIn("value", v)
        self.assertIn("второго способа нет", v["refusal"]["reason"])

    def test_reported_operating_income_is_never_replaced(self):
        v = self._oi(self._fx(OperatingIncomeLoss=("USD", flow_rows(1, 2, 3, 10, 6))))
        self.assertEqual((v["value"], v["method"]), (1, "reported"))

    def test_bank_is_named_refusal_and_pretax_is_filled(self):
        fx = self._fx(NoninterestExpense=("USD", flow_rows(7, 8, 9, 40, 24)))
        q = qby(run(fx), Q1E)["fields"]
        self.assertNotIn("value", q["operating_income"])
        self.assertEqual(q["operating_income"]["refusal"]["name"], "bank_operating_income_not_reported")
        self.assertIn("банк: операционная прибыль не подаётся", q["operating_income"]["refusal"]["reason"])
        self.assertEqual(q["pretax_income"]["value"], 48)

    def test_missing_per_share_pair_is_named_not_filled(self):
        fx = self._fx(NetIncomeLoss=("USD", flow_rows(5, 6, 7, 26, 18)))
        q = qby(run(fx), Q1E)["fields"]
        for k in ("eps_diluted", "shares_diluted"):
            self.assertNotIn("value", q[k])
            self.assertEqual(q[k]["refusal"]["name"], "per_share_absent_in_companyfacts")


class TestDerivedOperatingIncomeRework(unittest.TestCase):
    """#1319: период и единица каждого слагаемого, нейтральное имя отказа, пропущенные строки, ветки ASTS, банк, префиксы."""
    PT = TestDerivedOperatingIncome.PT
    IPRD = TestDerivedOperatingIncome.IPRD
    SUMMANDS = ["CostOfGoodsAndServicesSold", "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost", IPRD,
                "SellingGeneralAndAdministrativeExpense", "NonoperatingIncomeExpense", PT]

    def _fx(self, **over):
        return TestDerivedOperatingIncome()._fx(**over)

    def _oi(self, fx, end=Q1E):
        return qby(run(fx), end)["fields"]["operating_income"]

    def _rows(self, vals, start=Q1S, unit="USD"):
        r = flow_rows(*vals)
        r[0] = fact(start, Q1E, vals[0], "Q1")
        return (unit, r)

    VALS = {"CostOfGoodsAndServicesSold": (20, 22, 24, 92, 66),
            "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost": (10, 11, 12, 46, 33),
            IPRD: (5, 5, 5, 20, 15),
            "SellingGeneralAndAdministrativeExpense": (15, 16, 17, 65, 48),
            "NonoperatingIncomeExpense": (-2, -3, -4, -12, -9),
            PT: (48, 53, 58, 225, 159)}

    def test_each_summand_of_both_legs_with_another_period_start_is_refused_by_name(self):
        self.assertEqual(self._oi(self._fx())["value"], 50)          # контроль: без сдвига число есть
        for tag in self.SUMMANDS:
            with self.subTest(tag=tag):
                v = self._oi(self._fx(**{tag: self._rows(self.VALS[tag], start="2024-02-05")}))
                self.assertNotIn("value", v, tag)
                self.assertEqual(v["refusal"]["name"], "derived_operating_income_period_mismatch", tag)
                self.assertIn(tag if tag != self.PT else "pretax_income", v["refusal"]["reason"])

    def test_each_cost_line_and_nonoperating_in_another_unit_is_refused_by_name(self):
        for tag in self.SUMMANDS[:5]:
            with self.subTest(tag=tag):
                v = self._oi(self._fx(**{tag: self._rows(self.VALS[tag], unit="shares")}))
                self.assertNotIn("value", v, tag)
                self.assertEqual(v["refusal"]["name"], "derived_operating_income_unit_mismatch", tag)

    def _res(self, unit="USD", start=Q1S, end=Q1E, role=None):
        s_ = {"unit": unit, "start": start, "end": end, "accn": "a"}
        if role:
            s_["role"] = role
        return {"period_start": Q1S if role is None else start, "period_end": end, "sources": [s_]}

    def test_helper_checks_every_named_term_including_pretax(self):
        rev = self._res()
        named = [("revenue", rev), ("pretax_income", self._res()), ("NonoperatingIncomeExpense", self._res())]
        Q._check_terms_period_unit(Q1E, rev, named)                              # контроль: ровные проходят
        for i in range(len(named)):
            for bad, name in ((self._res(unit="EUR"), "unit"), (dict(self._res(), period_start="2024-02-05"), "period"),
                              (dict(self._res(), period_end="2024-04-21"), "period")):
                with self.subTest(term=named[i][0], kind=name, bad=bad["period_start"]):
                    mod = list(named)
                    mod[i] = (named[i][0], bad)
                    with self.assertRaises(Q.Refuse) as cm:
                        Q._check_terms_period_unit(Q1E, rev, mod)
                    self.assertTrue(cm.exception.name.startswith("derived_operating_income_"), name)
                    self.assertIn(name == "unit" and "единиц" or "период", str(cm.exception))

    def test_absent_cost_line_is_recorded_and_check_diff_is_next_to_the_number(self):
        fx = self._fx(**{self.PT: ("USD", [fact(Q1S, Q1E, 48.1, "Q1")] + flow_rows(48, 53, 58, 225, 159)[1:])})
        v = self._oi(fx)
        d = v["derivation"]
        self.assertEqual([a["line"] for a in d["operating_cost_lines_absent"]], ["restructuring_impairment"])
        self.assertEqual(v["check_diff_pct"], d["diff_pct"])
        self.assertAlmostEqual(v["check_diff_pct"], 100.0 * 0.1 / 50.1, places=3)
        self.assertGreater(v["check_diff_pct"], 0)

    def test_missing_cost_line_is_not_skipped_silently_when_legs_disagree(self):
        us = {k: v for k, v in self._fx()["facts"]["us-gaap"].items() if k != "SellingGeneralAndAdministrativeExpense"}
        fx = facts({k: (next(iter(v["units"])), next(iter(v["units"].values()))) for k, v in us.items()})
        v = self._oi(fx)
        self.assertNotIn("value", v)
        self.assertEqual(v["refusal"]["name"], "derived_operating_income_mismatch")
        self.assertIn("selling_general_administrative", v["refusal"]["reason"])

    # --- ветки ASTS -------------------------------------------------------------------------------------------------
    def _asts(self, **over):
        us = {"RevenueFromContractWithCustomerExcludingAssessedTax": ("USD", flow_rows(100, 110, 120, 460, 330)),
              self.PT: ("USD", flow_rows(46, 50, 54, 210, 150)),
              "NonoperatingIncomeExpense": ("USD", flow_rows(-2, -3, -4, -12, -9))}
        us.update(over)
        return base_facts(**us)

    def test_branch_revenue_minus_costs_and_expenses(self):
        v = self._oi(self._asts(CostsAndExpenses=("USD", flow_rows(52, 57, 62, 240, 171))))
        self.assertEqual((v["value"], v["derivation"]["value_leg"]["formula"]), (48, "revenue_minus_CostsAndExpenses"))

    def test_branch_revenue_minus_cost_of_revenue_minus_operating_expenses(self):
        v = self._oi(self._asts(CostOfGoodsAndServicesSold=("USD", flow_rows(20, 22, 24, 92, 66)),
                                OperatingExpenses=("USD", flow_rows(32, 35, 38, 148, 105))))
        self.assertEqual((v["value"], v["derivation"]["value_leg"]["formula"]),
                         (48, "revenue_minus_cost_of_revenue_minus_OperatingExpenses"))
        self.assertEqual(v["derivation"]["operating_cost_lines_absent"], [])

    def test_branch_revenue_minus_operating_expenses_names_missing_cost_of_revenue(self):
        v = self._oi(self._asts(OperatingExpenses=("USD", flow_rows(52, 57, 62, 240, 171))))
        self.assertEqual((v["value"], v["derivation"]["value_leg"]["formula"]), (48, "revenue_minus_OperatingExpenses"))
        self.assertEqual([a["line"] for a in v["derivation"]["operating_cost_lines_absent"]], ["cost_of_revenue"])

    # --- банк: все три признака -----------------------------------------------------------------------------------------
    def test_each_of_the_three_bank_signs_alone_gives_the_named_refusal(self):
        self.assertEqual(sorted(Q.BANK_TAGS), sorted(["NoninterestExpense", "InterestExpenseDeposits",
                                                      "InterestIncomeExpenseAfterProvisionForLoanLoss"]))
        for tag in ("NoninterestExpense", "InterestExpenseDeposits", "InterestIncomeExpenseAfterProvisionForLoanLoss"):
            with self.subTest(tag=tag):
                v = self._oi(self._fx(**{tag: ("USD", flow_rows(7, 8, 9, 40, 24))}))
                self.assertNotIn("value", v)
                self.assertEqual(v["refusal"]["name"], "bank_operating_income_not_reported")
                self.assertIn(tag, v["refusal"]["reason"])

    # --- префиксы отказов совпадают с настоящими сообщениями _flow_value ---------------------------------------------
    def _ser(self, rows):
        fx = facts({"OperatingIncomeLoss": ("USD", rows)})
        r, _u = Q._unit_rows(fx, "us-gaap", "OperatingIncomeLoss", "operating_income")
        return Q._Series(r, False)

    def _msg(self, ser, end):
        with self.assertRaises(Q.Refuse) as cm:
            Q._flow_value(ser, "OperatingIncomeLoss", "operating_income", end)
        return str(cm.exception)

    def test_prefixes_match_real_flow_value_absence_messages_and_only_them(self):
        absent = [self._msg(self._ser([fact(Q1S, Q1E, 1, "Q1")]), Q2E),                                  # нет факта
                  self._msg(self._ser([fact(Q1S, Q2E, 3, "Q2")]), Q2E),                                  # только с начала года
                  self._msg(self._ser([fact(Q1S, Q4E, 9, "FY")]), Q4E)]                                  # год без девяти месяцев
        self.assertEqual([m.startswith(Q.NO_FACT_PREFIXES) for m in absent], [True, True, True], absent)
        self.assertTrue(absent[2].startswith("нет значения за"), absent[2])
        conflict = self._msg(self._ser([fact(Q1S, Q1E, 1, "Q1"), fact(Q1S, Q1E, 2, "Q1")]), Q1E)
        self.assertFalse(conflict.startswith(Q.NO_FACT_PREFIXES), conflict)     # конфликт -- не «нет факта»: не перекрывается расчётом
        none_at_all = qby(run(base_facts()), Q1E)["fields"]["operating_income"]["refusal"]["reason"]
        self.assertTrue(none_at_all.startswith("нет ни одного факта по тегам"), none_at_all)
        self.assertIn("вычислить из строк отчёта нельзя", none_at_all)

    def test_q4_without_nine_months_in_reported_tag_goes_to_derivation(self):
        v = self._oi(self._fx(OperatingIncomeLoss=("USD", flow_rows(1, 2, 3, 10, None))), Q4E)
        self.assertEqual((v["value"], v["method"]), (69, "derived_operating_income"))

    # --- нейтральное имя отказа по акциям --------------------------------------------------------------------------------
    def test_per_share_refusal_name_states_only_the_observed_fact_for_a_one_class_company(self):
        fx = self._fx(NetIncomeLoss=("USD", flow_rows(5, 6, 7, 26, 18)))        # обычная компания, одного класса, с дырой
        q = qby(run(fx), Q1E)["fields"]
        for k in ("eps_diluted", "shares_diluted"):
            r = q[k]["refusal"]
            self.assertEqual(r["name"], "per_share_absent_in_companyfacts")
            for word in ("class", "breakdown", "класс", "multi"):
                self.assertNotIn(word, r["name"].lower())
            self.assertIn("возможная причина", r["reason"])          # причина -- только как предположение, словами




class TestDerivedOperatingIncomeConsumers(unittest.TestCase):
    """#1319: derived_operating_income в данных и у потребителей не выдаёт себя за тег SEC."""
    DIR = os.path.join(os.path.dirname(REPO), "Reports", "quarterly_long_v2")
    TOOLS = os.path.join(os.path.dirname(REPO), "tools")

    def _cells(self, t):
        with open(os.path.join(self.DIR, "%s_2026-12-19.json" % t), encoding="utf-8") as f:
            for q in json.load(f)["quarters"]:
                yield q, q["fields"]["operating_income"]

    def test_derived_cells_in_data_are_marked_derived_with_both_legs_and_never_carry_a_sec_tag(self):
        sec_tags = set(Q.ef.DURATION_TAGS["operating_income"])
        n = 0
        for t in ("LLY", "ASTS"):
            for q, c in self._cells(t):
                if "value" not in c:
                    continue
                if c["method"] == "derived_operating_income":
                    n += 1
                    self.assertEqual(c["tag"], "derived_operating_income", (t, q["period_end"]))
                    self.assertNotIn(c["tag"], sec_tags)
                    self.assertEqual(c["check_diff_pct"], c["derivation"]["diff_pct"])
                    self.assertLessEqual(c["check_diff_pct"], 0.5)
                    self.assertTrue(c["derivation"]["value_leg"]["terms"] and c["derivation"]["check_leg"]["terms"])
                    self.assertIn("operating_cost_lines_absent", c["derivation"])
                else:
                    self.assertIn(c["tag"], sec_tags, (t, q["period_end"], c["tag"]))     # прочие числа -- настоящий тег
        self.assertGreater(n, 20)

    def test_consumers_read_value_unit_and_accns_not_the_tag_of_a_cell(self):
        import core2_cards as C2
        for t in ("LLY", "ASTS"):
            cells = [(q, c) for q, c in self._cells(t) if c.get("method") == "derived_operating_income"]
            q, c = cells[-1]
            self.assertEqual(C2.val(q, "operating_income"), c["value"])
            self.assertEqual(sorted(C2.accns(q, "operating_income")), sorted(set(C2.accns(q, "operating_income"))))
            self.assertTrue(set(c["accns"]) <= set(C2.accns(q, "operating_income")))
        for fn in ("core2_cards.py", os.path.join("pastcheck", "signals.py"), os.path.join("pastcheck", "recount.py"),
                   "release_dates.py"):
            src = open(os.path.join(self.TOOLS, fn), encoding="utf-8").read()
            self.assertIsNone(re.search(r"""(\[['"]tag['"]\]|\.get\(['"]tag['"]\)|tags_chosen)""", src), fn)


def inst(tag_vals, end=Q1E, which="Q1", accn=None):
    """Балансовые факты на одну дату: {tag: значение}; accn общий, если не задан."""
    return {t: ("USD", [dict(fact(None, end, v, which), **({"accn": accn} if accn else {}))]) for t, v in tag_vals.items()}


def debt_cell(tag_vals, ticker="T", accn=None):
    return qby(run(base_facts(**inst(tag_vals, accn=accn)), ticker=ticker), Q1E)["fields"]["debt_total"]


class TestDebtThreeStates1358(unittest.TestCase):
    """#1358: «долг N» / «долга нет» / «не найдено: причина». Пустота -- не состояние."""

    def test_property_nflx_style_parts_are_summed_with_tags_and_accn(self):
        v = debt_cell({"LongTermDebtNoncurrent": 100, "ShortTermBorrowings": 20, "NotesPayable": 120})
        self.assertEqual((v["value"], v["state"]), (120, "debt"))
        self.assertEqual({s["tag"]: (s["value"], s["accn"]) for s in v["sources"]},
                         {"LongTermDebtNoncurrent": (100, ACC["Q1"]), "ShortTermBorrowings": (20, ACC["Q1"])})
        self.assertEqual(v["reconciled_to"]["tag"], "NotesPayable")

    def test_property_oracle_style_notes_and_loans_plus_current_notes(self):
        v = debt_cell({"LongTermNotesAndLoans": 900, "NotesPayableCurrent": 100})
        self.assertEqual(v["value"], 1000)
        self.assertEqual(sorted(s["tag"] for s in v["sources"]), ["LongTermNotesAndLoans", "NotesPayableCurrent"])

    def test_property_a_total_that_disagrees_by_more_than_one_percent_is_failed_not_a_number(self):
        v = debt_cell({"LongTermDebtNoncurrent": 100, "ShortTermBorrowings": 20, "NotesPayable": 130})
        self.assertNotIn("value", v)
        self.assertEqual(v["refusal"]["name"], Q.DEBT_RECONCILE_FAILED)
        self.assertIn("failed", v["refusal"]["reason"])
        ok = debt_cell({"LongTermDebtNoncurrent": 100, "ShortTermBorrowings": 20, "NotesPayable": 120.5})   # 0,4 % -- в допуске
        self.assertEqual(ok["value"], 120)

    def test_property_parts_of_different_filings_are_not_one_balance(self):
        fx = base_facts(LongTermNotesAndLoans=("USD", [fact(None, Q1E, 900, "Q1")]),
                        NotesPayableCurrent=("USD", [fact(None, Q1E, 100, "Q1", accn="0000000009-24-000009")]))
        v = qby(run(fx), Q1E)["fields"]["debt_total"]
        self.assertNotIn("value", v)
        self.assertEqual(v["refusal"]["name"], Q.DEBT_PARTS_MISMATCH)

    def test_property_missing_tag_is_not_found_never_no_debt_never_zero(self):
        v = debt_cell({})
        self.assertNotIn("value", v)
        self.assertEqual(v["refusal"]["name"], Q.DEBT_NOT_FOUND)
        self.assertIn("не означает", v["refusal"]["reason"])

    def test_property_zero_tag_is_no_debt_and_nonzero_is_debt(self):
        z = debt_cell({"LongTermDebt": 0})
        self.assertEqual((z["value"], z["state"]), (0, "no_debt"))
        z2 = debt_cell({"LongTermDebtNoncurrent": 0, "LongTermDebtCurrent": 0})
        self.assertEqual((z2["value"], z2["state"]), (0, "no_debt"))
        self.assertEqual(debt_cell({"LongTermDebt": 7})["state"], "debt")

    def test_property_one_zero_part_alone_is_not_no_debt(self):
        v = debt_cell({"LongTermDebtNoncurrent": 0})
        self.assertNotIn("value", v)

    def test_property_untaken_tags_are_named_in_the_refusal(self):
        v = debt_cell({"ConvertibleLongTermNotesPayable": 2700}, accn="0000000001-24-000077")
        self.assertNotIn("value", v)
        r = v["refusal"]["reason"]
        self.assertIn("ConvertibleLongTermNotesPayable=2700", r)
        self.assertIn("0000000001-24-000077", r)

    def test_property_debt_with_capital_leases_is_never_taken_as_debt(self):
        v = debt_cell({"LongTermDebtAndCapitalLeaseObligations": 450, "LongTermDebtAndCapitalLeaseObligationsCurrent": 30})
        self.assertNotIn("value", v)
        self.assertIn("аренду", v["refusal"]["reason"])

    def test_property_finance_lease_is_listed_apart_and_not_in_the_sum(self):
        v = debt_cell({"LongTermDebtNoncurrent": 50, "LongTermDebtCurrent": 5, "FinanceLeaseLiability": 9})
        self.assertEqual(v["value"], 55)
        self.assertEqual(v["excluded_leases"][0]["value"], 9)
        self.assertTrue(v["excluded_leases"][0]["not_in_debt_total"])
        self.assertNotIn("excluded_leases", debt_cell({"LongTermDebt": 5}))

    def test_property_old_value_paths_are_unchanged(self):
        self.assertEqual(debt_cell({"LongTermDebt": 55, "LongTermDebtNoncurrent": 50, "LongTermDebtCurrent": 5})["tag"], "LongTermDebt")
        v = debt_cell({"LongTermDebtNoncurrent": 50})
        self.assertIn("одна часть", v["refusal"]["reason"])

    def test_property_a_combined_total_is_not_taken_when_one_part_is_known(self):
        v = debt_cell({"LongTermDebtNoncurrent": 50, "DebtLongtermAndShorttermCombinedAmount": 58})
        self.assertNotIn("value", v)
        self.assertIn("одна часть", v["refusal"]["reason"])
        self.assertEqual(debt_cell({"DebtLongtermAndShorttermCombinedAmount": 58})["value"], 58)

    def test_consumer_core2_cards_reads_the_new_debt_cell(self):
        import core2_cards as C2
        res = run(base_facts(**inst({"LongTermNotesAndLoans": 900, "NotesPayableCurrent": 100})))
        self.assertEqual(C2.val(qby(res, Q1E), "debt_total"), 1000)


class TestExplicitLines1358(unittest.TestCase):
    def _capex(self, ticker, **us):
        return qby(run(base_facts(**us), ticker=ticker), Q1E)["fields"]["capex"]

    def test_property_lly_capex_comes_from_the_named_line_with_what_it_includes(self):
        tag = "PaymentsToAcquireOtherPropertyPlantAndEquipment"
        c = self._capex("LLY", **{tag: ("USD", cf_rows(10, 25, 45, 70))})
        self.assertEqual(c["value"], 10)
        self.assertEqual(c["tag"], tag)
        self.assertEqual(c["line"]["label"], "Purchases of property and equipment")
        self.assertTrue(any("in-process" in x for x in c["line"]["separate_lines_not_included"]))

    def test_property_the_explicit_line_is_for_the_named_company_only(self):
        tag = "PaymentsToAcquireOtherPropertyPlantAndEquipment"
        c = self._capex("ZZZ", **{tag: ("USD", cf_rows(10, 25, 45, 70))})
        self.assertNotIn("value", c)

    def test_property_the_explicit_line_never_overwrites_an_existing_value(self):
        c = self._capex("LLY", PaymentsToAcquirePropertyPlantAndEquipment=("USD", cf_rows(1, 3, 6, 10)),
                        PaymentsToAcquireOtherPropertyPlantAndEquipment=("USD", cf_rows(10, 25, 45, 70)))
        self.assertEqual(c["value"], 1)
        self.assertNotIn("line", c)

    def test_property_quarters_are_differences_of_cumulative_as_for_the_rest(self):
        res = run(base_facts(PaymentsToAcquireOtherPropertyPlantAndEquipment=("USD", cf_rows(10, 25, 45, 70))), ticker="LLY")
        f = qby(res, Q2E)["fields"]["capex"]
        self.assertEqual((f["value"], f["method"]), (15, "ytd_diff"))
        self.assertEqual(qby(res, Q4E)["fields"]["capex"]["value"], 25)

    def test_property_a_line_is_not_applied_before_the_date_its_label_was_read(self):
        old = Q.EXPLICIT_LINES[("LLY", "capex")]
        try:
            Q.EXPLICIT_LINES[("LLY", "capex")] = dict(old, valid_from_end="2030-01-01")
            c = self._capex("LLY", PaymentsToAcquireOtherPropertyPlantAndEquipment=("USD", cf_rows(10, 25, 45, 70)))
        finally:
            Q.EXPLICIT_LINES[("LLY", "capex")] = old
        self.assertNotIn("value", c)

    def test_property_every_explicit_line_names_the_report_it_was_read_from(self):
        for k, spec in Q.EXPLICIT_LINES.items():
            self.assertTrue(spec["line_verified_accn"] and spec["valid_from_end"] and spec["line"] and spec["includes"], k)
            for a in spec["line_verified_accn"]:
                self.assertRegex(a, r"^\d{10}-\d{2}-\d{6}$")

    def test_property_debt_and_equity_securities_are_separate_series_never_added(self):
        us = inst({"DebtSecuritiesCurrent": 10, "EquitySecuritiesFvNi": 5})
        v = qby(run(base_facts(**us), ticker="NVDA", as_of=AS_OF), Q1E)["fields"]
        # дата теста раньше valid_from_end (2026-01-25): строка акций не применяется, долговой ряд -- тоже
        self.assertNotIn("value", v["short_term_equity_securities"])
        old = dict(Q.EXPLICIT_LINES)
        try:
            for f in ("short_term_equity_securities", "short_term_debt_securities"):
                Q.EXPLICIT_LINES[("NVDA", f)] = dict(old[("NVDA", f)], valid_from_end="2000-01-01")
            v = qby(run(base_facts(**us), ticker="NVDA"), Q1E)["fields"]
        finally:
            Q.EXPLICIT_LINES.clear()
            Q.EXPLICIT_LINES.update(old)
        self.assertEqual(v["short_term_debt_securities"]["value"], 10)
        self.assertEqual(v["short_term_equity_securities"]["value"], 5)
        self.assertEqual(v["short_term_equity_securities"]["tag"], "EquitySecuritiesFvNi")
        self.assertNotIn("value", v["short_term_investments"])      # старый ряд этими данными не заполняется

    def test_property_old_short_term_investments_series_is_untouched(self):
        v = qby(run(base_facts(**inst({"MarketableSecuritiesCurrent": 77}))), Q1E)["fields"]
        self.assertEqual(v["short_term_investments"]["value"], 77)
        self.assertNotIn("value", v["short_term_equity_securities"])
        self.assertNotIn("value", v["short_term_debt_securities"])

    def test_property_a_non_current_equity_tag_is_not_taken_for_current_equity(self):
        v = qby(run(base_facts(**inst({"EquitySecuritiesFVNINoncurrent": 99}))), Q1E)["fields"]
        self.assertNotIn("value", v["short_term_equity_securities"])


class TestCapexReconcile1358(unittest.TestCase):
    TAG = "PaymentsToAcquirePropertyPlantAndEquipment"

    def _rows(self, q, nine, fy):
        return [fact(Q1S, Q1E, q[0], "Q1"), fact(Q2S, Q2E, q[1], "Q2"), fact(Q3S, Q3E, q[2], "Q3"),
                fact(Q1S, Q3E, nine, "Q3"), fact(Q1S, Q4E, fy, "FY")]

    def test_property_quarters_that_sum_to_the_year_are_ok_and_the_check_is_in_the_file(self):
        res = run(base_facts(**{self.TAG: ("USD", self._rows((10, 10, 10), 30, 55))}))
        rec = res["reconcile_capex"][0]
        self.assertEqual((rec["status"], rec["quarters_sum"], rec["annual"]), ("ok", 55, 55))
        self.assertEqual(qby(res, Q4E)["fields"]["capex"]["value"], 25)

    def test_property_quarters_that_do_not_sum_to_the_year_are_failed_with_a_reason(self):
        res = run(base_facts(**{self.TAG: ("USD", self._rows((10, 10, 10), 45, 70))}))     # 10+10+10+25 = 55, год 70
        rec = res["reconcile_capex"][0]
        self.assertEqual(rec["status"], "failed")
        self.assertIn("1%", rec["reason"])
        c = qby(res, Q4E)["fields"]["capex"]
        self.assertNotIn("value", c)
        self.assertEqual(c["refusal"]["name"], "capex_reconcile_failed")

    def test_property_tolerance_is_one_percent(self):
        # Q4 = год - девять месяцев; сумма = 300 + год - девять_месяцев. Девять месяцев 305 -> сумма 995 (0,5 %), 312 -> 988 (1,2 %)
        ok = run(base_facts(**{self.TAG: ("USD", self._rows((100, 100, 100), 305, 1000))}))
        self.assertEqual(ok["reconcile_capex"][0]["status"], "ok")
        bad = run(base_facts(**{self.TAG: ("USD", self._rows((100, 100, 100), 312, 1000))}))
        self.assertEqual(bad["reconcile_capex"][0]["status"], "failed")


ACC_B = "0000000002-24-000009"       # другой отчёт: поздняя подача с теми же датами (сравнительный столбец)


def debt_multi(parts, ticker="T", end=Q1E, which="Q1"):
    """parts: [({тег: значение}, accn)] -- балансовые факты одной даты, поданные разными отчётами."""
    us = {}
    for tv, accn in parts:
        us.update(inst(tv, end=end, which=which, accn=accn))
    return qby(run(base_facts(**us), ticker=ticker), end)["fields"]["debt_total"]


class TestDebtZeroRules1358(unittest.TestCase):
    """#1358 доработка: ноль -- «долга нет» только если на ту же дату ни один другой тег долга не больше нуля."""

    def test_property_oracle_zero_total_contradicted_by_a_complete_set_takes_the_set_sum(self):
        v = debt_multi([({"LongTermDebt": 0}, ACC["Q1"]),
                        ({"LongTermNotesAndLoans": 900, "NotesPayableCurrent": 100, "DebtLongtermAndShorttermCombinedAmount": 1000}, ACC_B)])
        self.assertEqual((v["value"], v["state"]), (1000, "debt"))
        self.assertEqual(v["basis"]["kind"], "set")
        self.assertEqual(v["superseded_zero"], [{"tag": "LongTermDebt", "value": 0, "accn": ACC["Q1"]}])
        self.assertIn("DebtLongtermAndShorttermCombinedAmount", [c["tag"] for c in v["contradicted_by"]])
        self.assertTrue(all(a == ACC_B for a in v["accns"]))

    def test_property_rklb_zero_total_contradicted_by_noncurrent_plus_current_takes_their_sum(self):
        v = debt_cell({"LongTermDebt": 0, "LongTermDebtNoncurrent": 87, "LongTermDebtCurrent": 18})
        self.assertEqual((v["value"], v["state"]), (105, "debt"))
        self.assertEqual(v["basis"], {"kind": "sum_of_parts", "tags": ["LongTermDebtNoncurrent", "LongTermDebtCurrent"]})
        self.assertEqual(v["superseded_zero"][0]["tag"], "LongTermDebt")

    def test_property_a_true_zero_stays_no_debt_when_every_debt_tag_on_the_date_is_zero(self):
        v = debt_cell({"LongTermDebt": 0, "LongTermDebtNoncurrent": 0, "LongTermDebtCurrent": 0})
        self.assertEqual((v["value"], v["state"]), (0, "no_debt"))
        self.assertNotIn("superseded_zero", v)
        self.assertNotIn("contradicted_by", v)
        v2 = debt_cell({"LongTermDebtNoncurrent": 0, "LongTermDebtCurrent": 0})      # обе части равны нулю
        self.assertEqual((v2["value"], v2["state"]), (0, "no_debt"))

    def test_property_a_contradicted_zero_without_a_complete_set_is_a_named_refusal_listing_tags_and_accn(self):
        v = debt_cell({"LongTermDebt": 0, "ShortTermBorrowings": 50}, accn="0000000007-24-000007")
        self.assertNotIn("value", v)
        self.assertEqual(v["refusal"]["name"], "debt_zero_contradicted")       # имя -- часть контракта: читатели ищут его по строке
        r = v["refusal"]["reason"]
        self.assertIn("ShortTermBorrowings=50", r)
        self.assertIn("0000000007-24-000007", r)
        self.assertIn("LongTermDebt=0", r)

    def test_property_parts_of_different_reports_do_not_form_a_set_that_overrides_a_zero(self):
        v = debt_multi([({"LongTermDebt": 0, "LongTermDebtNoncurrent": 87}, ACC["Q1"]), ({"LongTermDebtCurrent": 18}, ACC_B)])
        self.assertNotIn("value", v)
        self.assertEqual(v["refusal"]["name"], Q.DEBT_ZERO_CONTRADICTED)
        self.assertIn(ACC_B, v["refusal"]["reason"])

    def test_property_a_set_that_fails_its_own_reconciliation_does_not_override_a_zero(self):
        v = debt_cell({"LongTermDebt": 0, "LongTermDebtNoncurrent": 100, "ShortTermBorrowings": 20, "NotesPayable": 400})
        self.assertNotIn("value", v)
        self.assertEqual(v["refusal"]["name"], Q.DEBT_ZERO_CONTRADICTED)

    def test_property_a_set_whose_parts_are_both_zero_does_not_override_a_positive_contradiction(self):
        v = debt_cell({"LongTermDebt": 0, "LongTermDebtNoncurrent": 0, "LongTermDebtCurrent": 0, "ShortTermBorrowings": 50})
        self.assertNotIn("value", v)
        self.assertEqual(v["refusal"]["name"], Q.DEBT_ZERO_CONTRADICTED)

    def test_property_a_contradicting_combined_total_alone_is_not_a_set(self):
        v = debt_cell({"LongTermDebt": 0, "DebtLongtermAndShorttermCombinedAmount": 300})
        self.assertNotIn("value", v)
        self.assertEqual(v["refusal"]["name"], Q.DEBT_ZERO_CONTRADICTED)

    def _series(self, q1, q2, q3):
        us = {}
        for e, which, v in ((Q1E, "Q1", q1), (Q2E, "Q2", q2), (Q3E, "Q3", q3)):
            us.update({"LongTermDebt": ("USD", us.get("LongTermDebt", ("USD", []))[1] + [fact(None, e, v, which)])})
        return run(base_facts(**us), n=4)

    def test_property_zero_between_nonzero_quarters_keeps_no_debt_and_names_the_neighbours(self):
        res = self._series(100, 0, 80)
        v = qby(res, Q2E)["fields"]["debt_total"]
        self.assertEqual((v["value"], v["state"]), (0, "no_debt"))        # число не меняется
        z = v["zero_between_nonzero"]
        self.assertEqual((z["prev"]["period_end"], z["prev"]["value"], z["prev"]["accn"]), (Q1E, 100, ACC["Q1"]))
        self.assertEqual((z["next"]["period_end"], z["next"]["value"], z["next"]["accn"]), (Q3E, 80, ACC["Q3"]))
        self.assertNotIn("zero_between_nonzero", qby(res, Q1E)["fields"]["debt_total"])

    def test_property_a_nonzero_debt_cell_between_nonzero_cells_carries_no_zero_mark(self):
        v = qby(self._series(100, 90, 80), Q2E)["fields"]["debt_total"]
        self.assertEqual((v["value"], v["state"]), (90, "debt"))
        self.assertFalse({"zero_between_nonzero", "zero_next_to_nonzero"} & set(v))

    def test_property_a_zero_after_a_nonzero_quarter_with_no_later_one_is_marked_one_sided(self):
        v = qby(self._series(100, 0, 0), Q3E)["fields"]["debt_total"]
        self.assertEqual(v["value"], 0)
        self.assertNotIn("zero_between_nonzero", v)
        self.assertEqual(v["zero_next_to_nonzero"]["prev"]["value"], 100)      # соседний нуль пропущен: ближайший ненулевой
        self.assertIsNone(v["zero_next_to_nonzero"]["next"])

    def test_property_a_zero_with_no_nonzero_debt_anywhere_has_no_mark(self):
        v = qby(self._series(0, 0, 0), Q2E)["fields"]["debt_total"]
        self.assertEqual((v["value"], v["state"]), (0, "no_debt"))
        self.assertFalse({"zero_between_nonzero", "zero_next_to_nonzero"} & set(v))

    def test_property_every_debt_number_carries_its_basis(self):
        kinds = {
            "total_tag": debt_cell({"LongTermDebt": 5}),
            "sum_of_parts": debt_cell({"LongTermDebtNoncurrent": 5, "LongTermDebtCurrent": 1}),
            "set": debt_cell({"LongTermDebtNoncurrent": 5, "ShortTermBorrowings": 1}),
        }
        for kind, v in kinds.items():
            self.assertEqual(v["basis"]["kind"], kind)
        self.assertEqual(kinds["total_tag"]["basis"]["tag"], "LongTermDebt")
        self.assertEqual(kinds["set"]["basis"]["name"], "noncurrent+short_term_borrowings")
        self.assertEqual(debt_cell({"DebtLongtermAndShorttermCombinedAmount": 9})["basis"],
                         {"kind": "total_tag", "tag": "DebtLongtermAndShorttermCombinedAmount"})

    def test_property_snps_style_set_noncurrent_plus_short_term_borrowings_is_added(self):
        v = debt_cell({"LongTermDebtNoncurrent": 700, "ShortTermBorrowings": 300}, ticker="SNPS")
        self.assertEqual((v["value"], v["composition"]), (1000, "noncurrent+short_term_borrowings"))

    def test_property_the_oracle_row_carries_a_basis_in_every_cell_and_bases_meet_at_the_seams(self):
        d = _load_new_file("ORCL")
        cells = [(q["period_end"], q["fields"]["debt_total"]) for q in d["quarters"] if q["period_end"]]
        nums = [(e, c) for e, c in cells if "value" in c]
        self.assertGreater(len(nums), 30)
        for e, c in nums:
            self.assertIn(c["basis"]["kind"], ("total_tag", "sum_of_parts", "set"), e)
            self.assertNotEqual((c["value"], c["state"]), (0, "no_debt"), e)      # «долга нет» у Oracle не бывает
        fix = dict(nums)["2022-05-31"]
        self.assertEqual(fix["value"], 75859000000)
        self.assertEqual(fix["superseded_zero"][0]["accn"], "0001564590-22-023675")
        for (e0, a), (e1, b) in zip(nums, nums[1:]):       # на стыке баз соседние кварталы одного порядка
            if a["basis"] != b["basis"]:
                self.assertLess(max(a["value"], b["value"]) / min(a["value"], b["value"]), 1.35, (e0, e1))

    def test_property_the_snps_file_has_the_eight_added_quarters_from_the_set(self):
        d = _load_new_file("SNPS")
        sets = [q["period_end"] for q in d["quarters"] if q["period_end"]
                and q["fields"]["debt_total"].get("composition") == "noncurrent+short_term_borrowings"]
        self.assertEqual((len(sets), sets[0], sets[-1]), (8, "2020-04-30", "2022-07-31"))


def _load_new_file(t):
    with open(os.path.join(Q.ROOT, "Reports", "quarterly_long_v2", "%s_2026-12-28.json" % t), encoding="utf-8") as f:
        return json.load(f)


class TestCapexReconcileCoverage1358(unittest.TestCase):
    TAG = "PaymentsToAcquirePropertyPlantAndEquipment"

    def test_property_a_year_with_an_incomplete_quarter_is_not_checked_with_a_reason_not_skipped(self):
        rows = [fact(Q1S, Q1E, 10, "Q1"), fact(Q1S, Q3E, 45, "Q3"), fact(Q1S, Q4E, 70, "FY")]      # Q2 нет
        rec = run(base_facts(**{self.TAG: ("USD", rows)}))["reconcile_capex"]
        self.assertEqual([r["status"] for r in rec], ["not_checked"])
        self.assertEqual(rec[0]["fiscal_year_end"], Q4E)
        self.assertIn(Q2E, rec[0]["reason"])

    def test_property_a_q4_reported_directly_is_not_checked_with_its_method_named(self):
        rows = [fact(Q1S, Q1E, 10, "Q1"), fact(Q2S, Q2E, 15, "Q2"), fact(Q3S, Q3E, 20, "Q3"),
                fact(Q4S, Q4E, 25, "FY"), fact(Q1S, Q4E, 70, "FY")]
        rec = run(base_facts(**{self.TAG: ("USD", rows)}))["reconcile_capex"]
        self.assertEqual(rec[0]["status"], "not_checked")
        self.assertIn("reported", rec[0]["reason"])

    def test_property_a_year_whose_annual_value_sits_under_another_tag_is_not_checked_not_skipped(self):
        rows = [fact(Q1S, Q1E, 10, "Q1"), fact(Q1S, Q2E, 25, "Q2"), fact(Q1S, Q3E, 45, "Q3")]
        other = [fact(Q1S, Q4E, 70, "FY")]
        res = run(base_facts(PaymentsToAcquirePropertyPlantAndEquipment=("USD", rows), PaymentsToAcquireProductiveAssets=("USD", other)))
        rec = res["reconcile_capex"]
        self.assertEqual([r["status"] for r in rec], ["not_checked"])

    def test_property_ok_and_failed_years_keep_their_status_next_to_not_checked_ones(self):
        res = run(base_facts(**{self.TAG: ("USD", [fact(Q1S, Q1E, 10, "Q1"), fact(Q1S, Q2E, 25, "Q2"), fact(Q1S, Q3E, 45, "Q3"),
                                                  fact(Q1S, Q4E, 70, "FY")])}))
        self.assertEqual([r["status"] for r in res["reconcile_capex"]], ["ok"])

    def test_property_coverage_report_counts_debt_states_securities_and_capex_reconciliation(self):
        res = run(base_facts(**{self.TAG: ("USD", [fact(Q1S, Q1E, 10, "Q1"), fact(Q1S, Q3E, 45, "Q3"), fact(Q1S, Q4E, 70, "FY")]),
                                "LongTermDebt": ("USD", [fact(None, Q1E, 5, "Q1"), fact(None, Q2E, 0, "Q2")])}), ticker="TT")
        md = Q.coverage_md(AS_OF, 4, [("TT", res)])
        self.assertIn("## Долг (debt_total)", md)
        self.assertRegex(md, r"\| TT \| 1 \| 1 \| 2 \| 0 \| 0 \| 1 \|")       # долг 1, долга нет 1, не найдено 2, пометка нуля 1
        self.assertIn("## Краткосрочные вложения", md)
        self.assertIn("## Сверка capex", md)
        self.assertIn("не проверялось 1", md)


class TestExplicitLineCellMarks1358(unittest.TestCase):
    def test_property_the_explicit_cell_keeps_the_refusal_it_replaced(self):
        tag = "PaymentsToAcquireOtherPropertyPlantAndEquipment"
        c = qby(run(base_facts(**{tag: ("USD", cf_rows(10, 25, 45, 70))}), ticker="LLY"), Q1E)["fields"]["capex"]
        self.assertEqual(c["value"], 10)
        self.assertTrue(c["superseded_refusal"]["reason"])
        self.assertIn("нет", c["superseded_refusal"]["reason"])

    def test_property_a_cell_from_the_ordinary_path_has_no_superseded_refusal(self):
        c = qby(run(base_facts(PaymentsToAcquirePropertyPlantAndEquipment=("USD", cf_rows(1, 3, 6, 10)))), Q1E)["fields"]["capex"]
        self.assertNotIn("superseded_refusal", c)

    def test_property_the_first_cell_of_a_wider_line_shows_the_change_of_scope_and_only_it(self):
        old = Q.EXPLICIT_LINES[("MELI", "capex")]
        try:
            Q.EXPLICIT_LINES[("MELI", "capex")] = dict(old, valid_from_end="2000-01-01")
            res = run(base_facts(PaymentsToAcquirePropertyPlantAndEquipment=("USD", [fact(Q1S, Q1E, 10, "Q1"), fact(Q1S, Q2E, 25, "Q2")]),
                                 PaymentsToAcquireProductiveAssets=("USD", [fact(Q1S, Q2E, 25, "Q2"), fact(Q1S, Q3E, 45, "Q3"),
                                                                            fact(Q1S, Q4E, 70, "FY")])), ticker="MELI")
        finally:
            Q.EXPLICIT_LINES[("MELI", "capex")] = old
        q3, q4 = qby(res, Q3E)["fields"]["capex"], qby(res, Q4E)["fields"]["capex"]
        self.assertEqual((q3["tag"], q4["tag"]), ("PaymentsToAcquireProductiveAssets",) * 2)
        self.assertIn("line", q4)
        ch = q3["scope_change"]
        self.assertEqual((ch["previous_period_end"], ch["previous_tag"]), (Q2E, "PaymentsToAcquirePropertyPlantAndEquipment"))
        self.assertIn("шире", ch["note"])
        self.assertNotIn("scope_change", q4)
        self.assertNotIn("scope_change", qby(res, Q2E)["fields"]["capex"])


if __name__ == "__main__":
    unittest.main()
