"""Задача #951: tools/eps_numerator_report.py -- ИЗМЕРЕНИЕ числителя прибыли на акцию в проверке 1.3 (А/Б/В). Расчёты и правила не затронуты.

Пины проверяют СВОЙСТВО на искусственных данных (без сети): числитель Б/В берётся только из того же документа, что и число акций;
отсутствие тега -- именованный отказ, а не ноль и не А; границы и знак -- как в расчёте; год без напечатанного -- «не проверен», не «пройден».
К каждому пину есть мутация eps-9xx в tools/mutation_probe.py.
"""
import os
import re
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TOOLS = os.path.join(os.path.dirname(REPO), "tools")
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)

import test_valuation_run as T    # noqa: E402
import eps_numerator_report as R    # noqa: E402

M = T.M
AS_OF = "2026-12-15"
Y3 = (2023, 2024, 2025)
NI = {2023: 13 * M, 2024: 14 * M, 2025: 15 * M}       # make_facts: чистая прибыль; акций 10 млн; значит А-расчёт = 1,3 / 1,4 / 1,5


def facts(printed=None, b=None, v=None, b_other_doc=None, extra=None):
    """printed/b/v -- {год: значение} (None -- тега нет вовсе). b_other_doc -- Б лежит только в документе ДРУГОГО года (не в документе числа акций)."""
    ex = {}
    if printed is not None:
        ex["EarningsPerShareDiluted"] = T.fact_rows(printed, unit="USD/shares")
    if b is not None:
        ex[R.TAG_B] = T.fact_rows(b)
    if v is not None:
        ex[R.TAG_V] = T.fact_rows(v)
    if b_other_doc is not None:
        ex[R.TAG_B] = T.fact_rows(b_other_doc, accn_fn=lambda y: T.accn(y + 7))
    ex.update(extra or {})
    return T.make_facts(extra=ex)


def half(m=0.5):
    return {y: NI[y] * m for y in Y3}


class TestNumeratorSourceAndMissing(unittest.TestCase):
    def test_property_b_and_v_come_only_from_the_document_of_the_share_count(self):
        # Б лежит только в чужом документе: значения у компании есть, в документе числа акций -- нет. Подстановки нет.
        res = R.analyze("TST", facts(printed={y: 1.5 for y in Y3}, b_other_doc=half()), AS_OF)
        for y in res["years"]:
            n = y["num"]["B"]
            self.assertTrue(R.is_ref(n))
            self.assertEqual(n["refused"], "NOT_IN_DOC")
            self.assertFalse(y["checks"]["B"]["checked"])

    def test_missing_tag_is_a_named_refusal_not_zero_and_not_the_current_numerator(self):
        res = R.analyze("TST", facts(printed={y: NI[y] / (10 * M) for y in Y3}), AS_OF)
        for y in res["years"]:
            for k in ("B", "V"):
                self.assertEqual(y["num"][k]["refused"], "NO_TAG")
                self.assertIsNone(y["checks"][k]["computed"])
                self.assertFalse(y["checks"][k]["checked"])
            self.assertTrue(y["checks"]["A"]["checked"])           # А при этом читается как раньше
        self.assertEqual(res["states"]["A"], "пройдена")
        self.assertEqual(res["states"]["B"], "не выполнена")      # «не выполнена» не равно «пройдена»
        self.assertEqual(res["states"]["V"], "не выполнена")

    def test_two_different_values_in_one_document_are_ambiguous_not_the_first(self):
        f = facts(printed={y: 0.75 for y in Y3}, b=half())
        f["facts"]["us-gaap"][R.TAG_B]["units"]["USD"].append(dict(f["facts"]["us-gaap"][R.TAG_B]["units"]["USD"][-1], val=1))
        res = R.analyze("TST", f, AS_OF)
        last = [y for y in res["years"] if y["end"] == T.end(2025)][0]
        self.assertEqual(last["num"]["B"]["refused"], "AMBIGUOUS")
        self.assertFalse(last["checks"]["B"]["checked"])


class TestRatiosAndOutcome(unittest.TestCase):
    def test_property_numerators_change_the_outcome_both_ways(self):
        # напечатано 0,75 = половина А. А не пройдён (отношение 2,0), Б и В (половина прибыли) пройдены.
        res = R.analyze("TST", facts(printed={y: NI[y] / (20 * M) for y in Y3}, b=half(), v=half()), AS_OF)
        self.assertEqual(res["states"], {"A": "не пройдена", "B": "пройдена", "V": "пройдена"})
        y = res["years"][0]
        self.assertAlmostEqual(y["checks"]["A"]["ratio"], 2.0, places=6)
        self.assertAlmostEqual(y["checks"]["B"]["ratio"], 1.0, places=6)
        # обратный случай: напечатано = А, Б вдвое меньше: А пройден, Б не пройден
        res2 = R.analyze("TST", facts(printed={y: NI[y] / (10 * M) for y in Y3}, b=half(), v=half()), AS_OF)
        self.assertEqual(res2["states"], {"A": "пройдена", "B": "не пройдена", "V": "не пройдена"})

    def test_band_edges_and_sign_rule_are_the_ones_of_the_calculation(self):
        # Б вдвое меньше А и знак противоположный в одном году: год не пройден из-за знака
        neg = {2023: NI[2023], 2024: NI[2024], 2025: -NI[2025]}
        res = R.analyze("TST", facts(printed={y: NI[y] / (10 * M) for y in Y3}, b=neg), AS_OF)
        y25 = [y for y in res["years"] if y["end"] == T.end(2025)][0]
        c = y25["checks"]["B"]
        self.assertTrue(c["checked"])
        self.assertFalse(c["ok"])
        self.assertTrue(c["sign_differs"])
        self.assertEqual(res["states"]["B"], "не пройдена")
        # граница включительна: 1,10 проходит
        res_edge = R.analyze("TST", facts(printed={y: 1.0 for y in Y3}, b={y: 11 * M for y in Y3}), AS_OF)
        self.assertEqual(res_edge["states"]["B"], "пройдена")
        res_out = R.analyze("TST", facts(printed={y: 1.0 for y in Y3}, b={y: 12 * M for y in Y3}), AS_OF)       # 1,20 -- вне границы
        self.assertEqual(res_out["states"]["B"], "не пройдена")

    def test_printed_below_five_cents_is_not_checked_not_passed(self):
        res = R.analyze("TST", facts(printed={y: 0.01 for y in Y3}, b=half(), v=half()), AS_OF)
        for k in ("A", "B", "V"):
            self.assertEqual(res["states"][k], "не выполнена")

    def test_company_state_is_the_one_of_the_check(self):
        self.assertEqual(R.company_state([R.PASS, R.FAIL, R.NOTCHK]), "не пройдена")
        self.assertEqual(R.company_state([R.NOTCHK, R.NOTCHK, R.NOTCHK]), "не выполнена")
        self.assertEqual(R.company_state([R.PASS, R.NOTCHK, R.NOTCHK]), "пройдена")


class TestRefusalsAndReport(unittest.TestCase):
    def test_company_without_annual_facts_is_named_not_dropped(self):
        self.assertEqual(R.analyze("TST", None, AS_OF)["refused"]["refused"], "NO_FACTS")
        self.assertEqual(R.analyze("TST", {"facts": {"us-gaap": {}}}, AS_OF)["refused"]["refused"], "NO_10K")
        txt = R.render_skipped([R.analyze("TST", {"facts": {"us-gaap": {}}}, AS_OF)], {"TST": "watch"})
        self.assertIn("TST", txt)
        self.assertIn("NO_10K", txt)

    def test_report_names_provenance_and_unprinted_reason(self):
        res = R.analyze("TST", facts(printed={y: NI[y] / (20 * M) for y in Y3}, b=half()), AS_OF)
        table = R.render_table([res])
        self.assertIn(T.accn(2025), table)
        self.assertIn("us-gaap:NetIncomeLoss", table)
        self.assertIn("us-gaap:" + R.TAG_B, table)
        self.assertIn("| не напечатано: тега us-gaap:" + R.TAG_V, table)       # ячейка числителя, не только пояснение в ячейке отношения

    def test_summary_counts_come_from_the_rows(self):
        good = R.analyze("GOOD", facts(printed={y: NI[y] / (10 * M) for y in Y3}), AS_OF)
        flip = R.analyze("FLIP", facts(printed={y: NI[y] / (20 * M) for y in Y3}, b=half(), v=half()), AS_OF)
        c, fy, fc, comp = R.counts([good, flip])
        self.assertEqual(c["A"], {R.PASS: 3, R.FAIL: 3, R.NOTCHK: 0})
        self.assertEqual(c["B"], {R.PASS: 3, R.FAIL: 0, R.NOTCHK: 3})
        self.assertEqual([x[0] for x in fc["B"]], ["GOOD", "FLIP"])
        self.assertEqual(len(fy["B"]), 6)

    def test_the_script_is_not_wired_into_any_calculation(self):
        for name in os.listdir(TOOLS):
            if not name.endswith(".py") or name == "eps_numerator_report.py":
                continue
            with open(os.path.join(TOOLS, name), encoding="utf-8") as fh:
                self.assertIsNone(re.search(r"\beps_numerator_report\b", fh.read()), name)


if __name__ == "__main__":
    unittest.main()
