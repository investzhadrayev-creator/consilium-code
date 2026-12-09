"""Задача #771: tools/shares_sanity.py -- измерение правдоподобия числа акций S0 (ТОЛЬКО измерение; правила и расчёт не меняются).

Пины проверяют СВОЙСТВО на искусственных данных (без сети): отношение на единой базе после сплитов, все значения обложки (а не первое),
отказ вместо нуля, счёт «в пределах / вне / не определено» без смешения. К каждому пину есть мутация sh-7xx в tools/mutation_probe.py.
"""
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import test_valuation_run as T    # noqa: E402
import shares_sanity as SS    # noqa: E402

M = T.M
ACCN = T.accn(2025)


def facts_with(cover=(10 * M,), eps=1.5, balance=(10 * M,), shares=10 * M, ni=15 * M, dei_accn=ACCN, extra=None):
    """companyfacts для тикера: обычная отчётность + обложка, баланс и напечатанная прибыль на акцию в документе последнего ФГ."""
    f = T.make_facts(
        WeightedAverageNumberOfDilutedSharesOutstanding=T.fact_rows({y: shares for y in T.YEARS}, unit="shares"),
        NetIncomeLoss=T.fact_rows({y: ni for y in T.YEARS}))
    us = f["facts"]["us-gaap"]
    if eps is not None:
        us["EarningsPerShareDiluted"] = T.fact_rows({2025: eps}, unit="USD/shares")
    if balance:
        rows = [dict(r, val=v) for v in balance for r in T.fact_rows({2025: 0}, unit="shares", duration=False)["units"]["shares"]]
        us["CommonStockSharesOutstanding"] = {"units": {"shares": rows}}
    if cover:
        f["facts"]["dei"] = {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2026-02-19", "val": v, "accn": dei_accn, "fy": 2025, "fp": "FY", "form": "10-K", "filed": "2026-02-27"} for v in cover]}}}
    if extra:
        us.update(extra)
    return f


def row(price=15.0, facts=None, inst=None, splits=(), **kw):
    I = T.inputs(price, facts=facts if facts is not None else facts_with(**kw), splits=splits)
    return SS.measure("TST", I, facts if facts is not None else facts_with(**kw), inst)


class TestRatios(unittest.TestCase):
    def test_plausible_company_is_in_every_band(self):
        r = row()
        self.assertAlmostEqual(r["s0_over_sum"], 1.0)
        self.assertAlmostEqual(r["s0_over_max"], 1.0)
        self.assertAlmostEqual(r["balance_over_s0"], 1.0)
        self.assertAlmostEqual(r["eps_check"], 1.0)
        self.assertTrue(all(SS.in_band(r[k]) for k in ("s0_over_sum", "s0_over_max", "balance_over_s0", "eps_check")))
        self.assertLess(r["ni_over_cap"], 1)

    def test_property_four_shape_input_is_outside_every_share_check(self):
        """Один класс из нескольких в разводнённом числе акций (FOUR): S0 в десятки раз меньше обложки, прибыль больше капитализации."""
        r = row(shares=1_333_686, ni=119 * M, cover=(81_239_315,), balance=(), eps=None, price=41.5)
        self.assertFalse(SS.in_band(r["s0_over_sum"]))
        self.assertLess(r["s0_over_sum"], 0.05)
        self.assertGreater(r["ni_over_cap"], 1)
        summ = SS.summarize([r, row()])
        self.assertEqual(len(summ["a_s0_over_sum"]["out"]), 1)
        self.assertEqual(len(summ["c_ni_over_cap"]["out"]), 1)

    def test_property_all_cover_values_are_summed_not_the_first(self):
        r = row(cover=(6 * M, 4 * M, 2 * M), shares=12 * M)
        self.assertEqual(r["cover_sum"], 12 * M)
        self.assertEqual(r["cover_max"], 6 * M)
        self.assertAlmostEqual(r["s0_over_sum"], 1.0)
        self.assertAlmostEqual(r["s0_over_max"], 2.0)

    def test_property_ratio_does_not_change_when_a_split_happens_after_the_filing(self):
        plain = row()
        split = row(splits=[("2026-06-01", 4.0)])
        self.assertAlmostEqual(split["s0"], 4 * plain["s0"])
        self.assertAlmostEqual(split["cover_sum"], 4 * plain["cover_sum"])
        self.assertAlmostEqual(split["s0_over_sum"], plain["s0_over_sum"])
        self.assertAlmostEqual(split["cap"], 4 * plain["cap"])      # цена из базы × S0 уже после сплита
        self.assertAlmostEqual(split["balance_over_s0"], plain["balance_over_s0"])
        self.assertAlmostEqual(split["eps_check"], plain["eps_check"])

    def test_property_year_over_year_is_on_the_post_split_base(self):
        """Сплит 4:1 после всех годов не должен выглядеть как изменение числа акций."""
        r = row(splits=[("2026-06-01", 4.0)])
        self.assertTrue(all(abs(y - 1.0) < 1e-9 for y in r["yoy"]))
        facts = facts_with()
        facts["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"] = T.fact_rows(
            {2020: 10 * M, 2021: 10 * M, 2022: 10 * M, 2023: 10 * M, 2024: 10 * M, 2025: 30 * M}, unit="shares")
        r2 = row(facts=facts)
        self.assertAlmostEqual(r2["yoy"][0], 3.0)
        self.assertEqual(SS.summarize([r2])["d_yoy_2.0"]["out"], ["TST"])

    def test_capitalization_is_price_times_s0_from_the_database_price(self):
        r = row(price=20.0)
        self.assertEqual(r["cap"], 20.0 * r["s0"])
        self.assertAlmostEqual(r["ni_over_cap"], 15 * M / (20.0 * 10 * M))

    def test_printed_eps_ratio_uses_net_income_over_diluted_shares(self):
        r = row(eps=3.0)               # 15 млн / 10 млн = 1,5 -> 1,5 / 3,0
        self.assertAlmostEqual(r["eps_check"], 0.5)
        self.assertTrue(SS.in_band(r["eps_check"]))
        self.assertFalse(SS.in_band(row(eps=0.5)["eps_check"]))      # 1,5 / 0,5 = 3,0


class TestMissingIsNamedRefusal(unittest.TestCase):
    def test_no_cover_is_refusal_not_zero_and_counted_as_undefined(self):
        r = row(cover=())
        for k in ("cover", "cover_sum", "s0_over_sum", "s0_over_max"):
            self.assertTrue(SS.is_ref(r[k]), k)
            self.assertEqual(r[k]["refused"], "NOT_READ")
        s = SS.summarize([r])["a_s0_over_sum"]
        self.assertEqual((s["in"], s["out"], s["undefined"]), ([], [], ["TST"]))

    def test_cover_of_another_document_is_not_used(self):
        self.assertTrue(SS.is_ref(row(dei_accn="0000000001-99-000001")["cover"]))

    def test_no_printed_eps_and_no_balance_row_are_refusals(self):
        r = row(eps=None, balance=())
        self.assertTrue(SS.is_ref(r["eps_printed"]) and SS.is_ref(r["eps_check"]))
        self.assertTrue(SS.is_ref(r["balance"]) and SS.is_ref(r["balance_over_s0"]))
        self.assertEqual(SS.summarize([r])["b_eps_check"]["undefined"], ["TST"])

    def test_several_printed_eps_values_are_ambiguous_not_first(self):
        f = facts_with()
        rows = f["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"]["USD/shares"]
        rows.append(dict(rows[0], val=2.0))
        r = row(facts=f)
        self.assertEqual(r["eps_check"]["refused"], "AMBIGUOUS")

    def test_no_companyfacts_is_refusal_but_s0_and_capitalization_remain(self):
        I = T.inputs()
        r = SS.measure("TST", I, None)
        self.assertEqual(r["cover"]["refused"], "NO_FACTS")
        self.assertEqual(r["s0"], 10 * M)
        self.assertEqual(r["cap"], 15.0 * 10 * M)

    def test_no_price_is_refusal_for_capitalization(self):
        I = T.inputs(rows={})
        r = SS.measure("TST", I, facts_with())
        self.assertTrue(SS.is_ref(r["cap"]) and SS.is_ref(r["ni_over_cap"]))

    def test_band_edges_are_inclusive_and_refusal_is_not_in_band(self):
        self.assertTrue(SS.in_band(0.5) and SS.in_band(2.0))
        self.assertFalse(SS.in_band(0.499) or SS.in_band(2.001))
        self.assertIsNone(SS.in_band(SS.refusal("X", "y")))
        self.assertIsNone(SS.in_band(None))


INSTANCE = """<?xml version="1.0"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:dei="http://xbrl.org/dei">
 <xbrli:context id="c-1"><xbrli:entity><xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassAMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2026-02-19</xbrli:instant></xbrli:period></xbrli:context>
 <xbrli:context id="c-2"><xbrli:entity><xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassBMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2026-02-19</xbrli:instant></xbrli:period></xbrli:context>
 <dei:DocumentType contextRef="c-1">10-K</dei:DocumentType>
 <dei:DocumentPeriodEndDate contextRef="c-1">2025-12-31</dei:DocumentPeriodEndDate>
 <dei:EntityCommonStockSharesOutstanding contextRef="c-1" unitRef="shares">7000000</dei:EntityCommonStockSharesOutstanding>
 <dei:EntityCommonStockSharesOutstanding contextRef="c-2" unitRef="shares">3000000</dei:EntityCommonStockSharesOutstanding>
</xbrli:xbrl>"""


def inst_of(xml, accn=ACCN):
    return SS.parse_instance(xml, accn)


class TestInstanceCover(unittest.TestCase):
    def test_instance_cover_lists_every_class_with_its_name(self):
        c = SS.parse_instance_cover(INSTANCE)
        self.assertEqual([x["val"] for x in c], [7e6, 3e6])
        self.assertEqual([x["class"] for x in c], ["us-gaap:CommonClassAMember", "us-gaap:CommonClassBMember"])

    def test_broken_or_empty_instance_is_refusal(self):
        self.assertTrue(SS.is_ref(SS.parse_instance_cover("<a>")))
        self.assertTrue(SS.is_ref(SS.parse_instance_cover("<xbrl/>")))

    def test_instance_of_the_calculation_document_is_the_cover_source(self):
        r = row(cover=(10 * M,), inst=inst_of(INSTANCE))
        self.assertEqual(r["cover_sum"], 10e6)
        self.assertEqual([c["class"] for c in r["cover"]], ["us-gaap:CommonClassAMember", "us-gaap:CommonClassBMember"])
        self.assertIn("экземпляр XBRL", r["cover_source"])

    def test_companyfacts_is_fallback_only_without_instance_and_says_so(self):
        r = row(cover=(10 * M,))
        self.assertEqual(r["cover_sum"], 10 * M)
        self.assertIn("companyfacts", r["cover_source"])
        self.assertIn("класс не назван", r["cover_source"])

    def test_property_two_classes_with_equal_count_are_not_collapsed(self):
        same = INSTANCE.replace("3000000", "7000000")
        r = row(inst=inst_of(same))
        self.assertEqual([c["val"] for c in r["cover"]], [7e6, 7e6])
        self.assertEqual(r["cover_sum"], 14e6)
        self.assertEqual(len(SS.parse_instance_cover(same)), 2)

    def test_same_class_repeated_fact_is_collapsed(self):
        dup = INSTANCE.replace(" <dei:EntityCommonStockSharesOutstanding contextRef=\"c-2\"", " <dei:EntityCommonStockSharesOutstanding contextRef=\"c-1\" unitRef=\"shares\">7000000</dei:EntityCommonStockSharesOutstanding>\n <dei:EntityCommonStockSharesOutstanding contextRef=\"c-2\"")
        self.assertEqual([c["val"] for c in SS.parse_instance_cover(dup)], [7e6, 3e6])

    def test_companyfacts_rows_with_equal_value_are_not_collapsed_by_value(self):
        f = facts_with(cover=(5 * M, 5 * M))
        rows = f["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"]
        rows[1]["filed"] = "2026-02-28"        # другая сырая строка того же значения
        self.assertEqual(len(SS.cover_values(f, ACCN)), 2)


class TestInstanceBelongsToCalculationDocument(unittest.TestCase):
    def test_property_instance_of_another_accession_is_named_refusal_not_substitution(self):
        r = row(cover=(10 * M,), inst=inst_of(INSTANCE, accn="0000000000-26-000099"))
        self.assertEqual(r["cover"]["refused"], "ACCN_MISMATCH")
        self.assertIn("0000000000-26-000099", r["cover"]["reason"])
        self.assertTrue(SS.is_ref(r["cover_sum"]) and SS.is_ref(r["s0_over_sum"]))     # companyfacts НЕ подставлен, хотя он есть

    def test_instance_of_other_document_type_or_period_is_named_refusal(self):
        r = row(inst=inst_of(INSTANCE.replace(">10-K<", ">10-Q<")))
        self.assertEqual(r["cover"]["refused"], "DOC_MISMATCH")
        r = row(inst=inst_of(INSTANCE.replace("2025-12-31", "2024-12-31")))
        self.assertEqual(r["cover"]["refused"], "DOC_MISMATCH")


class TestPublishedTable(unittest.TestCase):
    def test_price_basis_and_every_refusal_reach_the_published_text(self):
        r = row(cover=(), inst=None)
        r["file"] = "Reports/base/TST/TST_x_valuation.json"
        basis = SS.render_price_basis([r])
        self.assertIn(r["price_basis"], basis)
        self.assertIn("Tiingo", basis)
        self.assertIn("Reports/base/TST/TST_x_valuation.json", basis)
        ref = SS.render_refusals([r])
        self.assertIn("NOT_READ", ref)
        self.assertIn(r["cover"]["reason"], ref)

    def test_refusals_from_series_entries_are_listed(self):
        r = row()
        r["yoy"] = [1.0, SS.refusal("NOT_COMPUTED", "причина-ряда")]
        self.assertIn("причина-ряда", SS.render_refusals([r]))
        self.assertIn("yoy[1]", SS.render_refusals([r]))

    def test_cover_class_is_shown_next_to_the_number(self):
        r = row(inst=inst_of(INSTANCE))
        self.assertIn("7000000 [CommonClassA]", SS.render_table([r]))


class TestSummary(unittest.TestCase):
    def test_counts_are_in_out_undefined_and_add_up(self):
        rows = [row(), row(cover=(80 * M,)), row(cover=())]
        s = SS.summarize(rows)["a_s0_over_sum"]
        self.assertEqual((len(s["in"]), len(s["out"]), len(s["undefined"])), (1, 1, 1))
        self.assertEqual(len(s["in"]) + len(s["out"]) + len(s["undefined"]), len(rows))

    def test_loss_is_not_net_income_above_capitalization(self):
        f = facts_with(ni=-50 * M)
        r = row(facts=f)
        self.assertLess(r["ni_over_cap"], 0)
        self.assertEqual(SS.summarize([r])["c_ni_over_cap"]["out"], [])


class TestReadOnly(unittest.TestCase):
    def test_measure_does_not_change_its_inputs(self):
        import copy
        I, f = T.inputs(), facts_with()
        I0, f0 = copy.deepcopy(I), copy.deepcopy(f)
        SS.measure("TST", I, f)
        self.assertEqual(I, I0)
        self.assertEqual(f, f0)

    def test_the_tool_has_no_tiingo_and_no_publishing(self):
        with open(os.path.join(os.path.dirname(REPO), "tools", "shares_sanity.py"), encoding="utf-8") as fh:
            src = fh.read()
        for bad in ("tiingo_rows", "api.tiingo", "TIINGO_TOKEN", "gh issue", "open(p, \"w\"", "git push"):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main()
