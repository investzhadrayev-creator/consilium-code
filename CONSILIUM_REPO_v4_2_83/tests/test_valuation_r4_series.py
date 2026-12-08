"""Оценка ред. 4, правки по задаче #709: (1) слово-вывод денежной проверки берётся из РЕЗУЛЬТАТА проверки, а не из ветки печати;
(2) шов двух показателей одного входа (GOOG: выручка 2022 лежала под другим названием); (3) утилита полноты рядов.

Пины проверяют СВОЙСТВО. К каждому пину есть мутация v4-3xx в tools/mutation_probe.py.
"""
import copy
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import test_valuation_run as T    # noqa: E402
import valuation as VAL    # noqa: E402
import valuation_gather as G    # noqa: E402
import valuation_v4 as V    # noqa: E402
import series_coverage as SC    # noqa: E402

M = T.M
END = [T.end(y) for y in reversed(T.YEARS)]
NEW, OLD = "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"


def rev(vals):
    return T.fact_rows({y: v * M for y, v in vals.items()})


def goog_like(new_years=(2025, 2024, 2023, 2021, 2020), old_years=(2024, 2023, 2022, 2021, 2020), old_vals=None):
    """Два названия одной выручки, каждое покрывает свои годы (как у GOOG): новое -- без 2022, старое -- без 2025."""
    base = {2020: 100, 2021: 110, 2022: 121, 2023: 133, 2024: 146, 2025: 161}
    ov = dict(base)
    ov.update(old_vals or {})
    return T.make_facts(**{NEW: rev({y: base[y] for y in new_years}), OLD: rev({y: ov[y] for y in old_years})})


def rows(ni, ocf, cx):
    return [{"net_income": a, "ocf": b, "capex": c, "fcf": V.free_cash_flow(b, c)} for a, b, c in zip(ni, ocf, cx)]


class TestCashVerdictWordFollowsTheCheck(unittest.TestCase):
    CASES = {"pass": ([10 * M] * 3, [18 * M] * 3, [3 * M] * 3),
             "exactly_half": ([10 * M] * 3, [8 * M] * 3, [3 * M] * 3),       # 15 из 30: ровно половина проходит
             "fail": ([10 * M] * 3, [4 * M] * 3, [3 * M] * 3),
             "undefined": ([10 * M] * 3, [18 * M, None, 18 * M], [3 * M] * 3),
             "loss_sum_pass": ([-5 * M] * 3, [1 * M] * 3, [0] * 3)}

    def test_word_equals_result_of_the_check_in_every_branch(self):
        want = {"pass": "проверка пройдена", "exactly_half": "проверка пройдена", "fail": "проверка не пройдена",
                "undefined": "проверка не определена", "loss_sum_pass": "проверка пройдена"}
        for name, (ni, ocf, cx) in self.CASES.items():
            r = rows(ni, ocf, cx)
            ref, _ = V.cash_check(ni, ocf, cx)
            lines = VAL._cash_check_lines({"ends": END}, r)
            self.assertTrue(lines[-1].endswith(want[name]), (name, lines[-1]))
            self.assertEqual(ref is None, want[name] == "проверка пройдена", name)

    def test_not_computed_for_another_reason_does_not_say_failed_when_cash_passed(self):
        # GOOG 08.12: поток 70 % прибыли (проверка пройдена), расчёт стоит из-за «нет истории роста»
        f = T.make_facts(**{OLD: rev({2025: 161, 2024: 146})})
        R = T.A(facts=f)
        self.assertEqual(R["answer"], "NOT_COMPUTED")
        self.assertEqual(R["refusal"]["refused"], "NO_GROWTH_HISTORY")
        t = VAL.render_text(R)
        self.assertIn("свободный поток составил", t)
        self.assertIn("— проверка пройдена", t)
        self.assertNotIn("не пройдена", t)

    def test_not_computed_by_the_cash_check_itself_says_failed(self):
        t = VAL.render_text(T.A(facts=T.make_facts(NetCashProvidedByUsedInOperatingActivities=T.fact_rows({y: 4 * M for y in T.YEARS}))))
        self.assertIn("— проверка не пройдена", t)
        self.assertNotIn("проверка пройдена", t)

    def test_computed_answer_prints_passed(self):
        t = VAL.render_text(T.A())
        self.assertIn("— проверка пройдена", t)


class TestSeamBetweenTwoTagsOfOneInput(unittest.TestCase):
    def series(self, f):
        return G.series(f, "revenue", END, T.AS_OF)

    def test_gap_is_filled_from_the_other_tag_when_the_seam_is_proven(self):
        s = self.series(goog_like())
        y22 = s[END.index(T.end(2022))]
        self.assertEqual(y22["value"], 121 * M)
        self.assertEqual(y22["tag"], "us-gaap:" + OLD)
        self.assertIn("шов показателей", y22["note"])
        self.assertTrue(y22["accn"] and y22["filed"])                    # происхождение числа не потеряно
        self.assertEqual(s[0]["tag"], "us-gaap:" + NEW)                  # прочие годы остались за выбранным показателем

    def test_filled_year_makes_growth_defined_and_the_answer_computed(self):
        # без шва: 2022 пуст -> рост за 3 года не определён; с швом выручка на акцию за 3 года есть
        R = T.A(facts=goog_like())
        self.assertNotEqual((R.get("refusal") or {}).get("refused"), "NO_GROWTH_HISTORY")
        self.assertIsNotNone(R["steps"]["growth"]["rev_g3"])

    def test_seam_with_different_values_in_a_common_year_is_not_taken(self):
        s = self.series(goog_like(old_vals={2021: 111}))
        self.assertNotIn("value", s[END.index(T.end(2022))])

    def test_seam_with_one_common_year_is_not_taken(self):
        s = self.series(goog_like(new_years=(2025, 2024, 2023, 2021), old_years=(2022, 2021)))
        self.assertNotIn("value", s[END.index(T.end(2022))])

    def test_gap_not_next_to_a_common_year_is_not_taken(self):
        # общие годы 2024, 2025; пустой 2021 стоит далеко от них
        f = T.make_facts(**{NEW: rev({2025: 161, 2024: 146, 2023: 133, 2022: 121}), OLD: rev({2025: 161, 2024: 146, 2021: 110})})
        s = self.series(f)
        self.assertNotIn("value", s[END.index(T.end(2021))])

    def test_no_other_tag_has_the_year_stays_a_named_refusal_not_zero(self):
        s = self.series(goog_like(old_years=(2024, 2023, 2021, 2020)))
        x = s[END.index(T.end(2022))]
        self.assertEqual(x["refused"], "NOT_READ")
        self.assertNotIn("value", x)

    def test_missing_shares_for_old_years_are_not_invented(self):
        f = T.make_facts(WeightedAverageNumberOfDilutedSharesOutstanding=T.fact_rows({y: 10 * M for y in (2022, 2023, 2024, 2025)}, unit="shares"))
        sh = T.inputs(facts=f)["series"]["shares_diluted"]
        self.assertEqual([("value" in x) for x in sh], [True, True, True, True, False, False])
        self.assertEqual(sh[4]["refused"], "NOT_READ")


class TestCoverageTool(unittest.TestCase):
    def test_goog_like_gap_is_reported_before_and_closed_after(self):
        f = goog_like()
        out = SC.analyse("TST", f, T.make_subs(), T.AS_OF)
        self.assertTrue(all(out["series"]["revenue"]["have"]))
        f2 = goog_like(old_years=(2024, 2023, 2021, 2020))
        out2 = SC.analyse("TST", f2, T.make_subs(), T.AS_OF)
        gaps = [g for g in out2["gaps"] if g["series"] == "revenue"]
        self.assertEqual([g["end"] for g in gaps], [T.end(2022)])
        self.assertEqual(gaps[0]["kind"], "дыра внутри ряда")
        self.assertIn("записей нет", gaps[0]["why"])

    def test_gap_whose_record_exists_but_failed_selection_is_named(self):
        f = goog_like(old_years=(2024, 2023, 2021, 2020))
        f = copy.deepcopy(f)
        f["facts"]["us-gaap"][OLD]["units"]["USD"].append({"end": T.end(2022), "start": "2022-10-01", "val": 5, "accn": "x", "fy": 2022, "fp": "Q4", "form": "10-K", "filed": "2023-02-20"})
        out = SC.analyse("TST", f, T.make_subs(), T.AS_OF)
        why = [g["why"] for g in out["gaps"] if g["series"] == "revenue"][0]
        self.assertIn("не прошли отбор", why)


if __name__ == "__main__":
    unittest.main()
