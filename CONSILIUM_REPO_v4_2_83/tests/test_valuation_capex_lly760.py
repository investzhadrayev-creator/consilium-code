"""Карточка #760, решение 3 архитектора (09.12): капекс LLY лежит под показателем PaymentsToAcquireOtherPropertyPlantAndEquipment
(строка «Purchases of property and equipment», 10-K 0000059478-26-000013). Показатель добавлен последним в перечень капекса.
Пины проверяют свойства: читается, когда основных названий нет; никогда не перебивает основной показатель; снимки не меняются;
операционная прибыль не достраивается; выручка по-прежнему только по общим названиям (частичных нет).
К каждому пину есть мутация lly760-* в tools/mutation_probe.py.
"""
import copy
import os
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "tools"))
import test_valuation_run as T  # noqa: E402
import test_valuation_followup as F  # noqa: E402
import valuation_gather as G  # noqa: E402

M = T.M
NEW = "PaymentsToAcquireOtherPropertyPlantAndEquipment"
MAIN = "PaymentsToAcquirePropertyPlantAndEquipment"
ENDS = [T.end(y) for y in reversed(T.YEARS)]


def capex(facts):
    return G.series(facts, "capex", ENDS, T.AS_OF)


class TestCapexLLY(unittest.TestCase):
    def test_capex_is_read_from_the_other_ppe_tag_when_no_main_tag_exists(self):
        f = T.make_facts(drop=(MAIN,), extra={NEW: T.fact_rows({y: 5 * M for y in T.YEARS})})
        s = capex(f)
        self.assertTrue(all(not G.is_ref(x) for x in s), s)
        self.assertEqual({x["tag"] for x in s}, {"us-gaap:" + NEW})
        self.assertEqual([x["value"] for x in s], [5 * M] * 6)
        self.assertTrue(all(x["accn"] and x["filed"] for x in s))      # provenance едет с числом

    def test_the_new_tag_never_overrides_the_main_tag(self):
        f = T.make_facts(extra={NEW: T.fact_rows({y: 99 * M for y in T.YEARS})})
        s = capex(f)
        self.assertEqual({x["tag"] for x in s}, {"us-gaap:" + MAIN})
        self.assertEqual([x["value"] for x in s], [3 * M] * 6)

    def test_without_any_capex_tag_it_is_a_named_refusal_not_zero(self):
        s = capex(T.make_facts(drop=(MAIN,)))
        self.assertTrue(all(G.is_ref(x) and x["refused"] == "NOT_READ" for x in s), s)

    def test_operating_income_is_not_built_from_other_rows(self):
        f = T.make_facts(drop=("OperatingIncomeLoss",))
        s = G.series(f, "operating_income", ENDS, T.AS_OF)
        self.assertTrue(all(G.is_ref(x) for x in s), s)
        self.assertEqual(G.INPUT_TABLE["operating_income"]["tags"], [("us-gaap", "OperatingIncomeLoss")])

    def test_revenue_list_has_only_total_names_and_the_old_total_is_last(self):
        tags = [t for _, t in G.INPUT_TABLE["revenue"]["tags"]]
        self.assertEqual(tags[-1], "SalesRevenueNet")
        self.assertFalse([t for t in tags if t in ("SalesRevenueGoodsNet", "SalesRevenueServicesNet")], tags)

    def test_recorded_snapshots_are_unchanged_by_the_new_tag(self):
        old = copy.deepcopy(G.INPUT_TABLE)
        old["capex"]["tags"] = [t for t in old["capex"]["tags"] if t[1] != NEW]
        self.assertNotEqual(old["capex"]["tags"], G.INPUT_TABLE["capex"]["tags"])
        for t in ("UBER", "NVDA", "ORCL", "IONQ"):
            now = F.Snap.inputs(t)
            with mock.patch.object(G, "INPUT_TABLE", old):
                before = F.Snap.inputs(t)
            now.pop("table", None), before.pop("table", None)
            self.assertEqual(now, before, t)


class TestCapexCompareMode(unittest.TestCase):
    """tools/series_coverage.py --capex-compare: воспроизводимая таблица «было → стало» (только SEC)."""

    def setUp(self):
        import series_coverage as SC
        self.SC = SC

    def cmp(self, facts):
        return self.SC.capex_compare(facts, T.make_subs(), "TST", T.AS_OF, NEW)

    def test_inputs_change_when_the_new_tag_is_the_only_capex_source(self):
        changed, before, after = self.cmp(T.make_facts(drop=(MAIN,), extra={NEW: T.fact_rows({y: 5 * M for y in T.YEARS})}))
        self.assertTrue(changed)
        self.assertTrue(all(x == "отказ" for x in before), before)           # было: отказ, не ноль
        self.assertTrue(all(x[1] == 5 * M for x in after), after)

    def test_inputs_are_byte_identical_when_the_main_tag_exists(self):
        changed, before, after = self.cmp(T.make_facts(extra={NEW: T.fact_rows({y: 99 * M for y in T.YEARS})}))
        self.assertFalse(changed)
        self.assertEqual(before, after)

    def test_the_table_is_restored_after_the_comparison_even_when_it_fails(self):
        tags = list(G.INPUT_TABLE["capex"]["tags"])
        self.cmp(T.make_facts())
        self.assertEqual(G.INPUT_TABLE["capex"]["tags"], tags)
        with mock.patch.object(G, "build_inputs", side_effect=[{"series": {}}, RuntimeError("x")]):
            with self.assertRaises(RuntimeError):
                self.cmp(T.make_facts())
        self.assertEqual(G.INPUT_TABLE["capex"]["tags"], tags)


class TestOneListOfCapexTags(unittest.TestCase):
    def test_the_floor1_card_fallback_is_a_member_of_the_valuation_list(self):
        import floor1_card as fc
        valuation = {t for _, t in G.INPUT_TABLE["capex"]["tags"]}
        for t in fc.CAPEX_FALLBACK_TAGS:
            self.assertIn(t, valuation, "запасной тег floor1_card разошёлся с перечнем valuation_gather")


if __name__ == "__main__":
    unittest.main()
