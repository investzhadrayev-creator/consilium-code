"""(#1524) tools/quarterly_facts.py -- квартал-разность из двух разных составов компании. consumer-tests, БЕЗ сети.

Свойство: разность (fy_minus_9m / ytd_diff) никогда не складывается из операндов разной базы. Если пересчитан только один
операнд -- квартал берётся из первых опубликованных значений обоих (basis=first_published, basis_mismatch, mixed_value -- след).
Нет первого значения у любого операнда -- именованный отказ. Отрицательная выручка после вычитания -- отказ при любой базе.
"""
import os
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_quarterly_facts as T   # noqa: E402

Q, fact, REV = T.Q, T.fact, T.REV
Q1S, Q3E, Q4E, Q4S = T.Q1S, T.Q3E, T.Q4E, T.Q4S


def nine_recast(v):
    """Девять месяцев пересчитаны позже (отделение бизнеса): новая подача того же периода."""
    return fact(Q1S, Q3E, v, "FY", form="10-Q", filed="2026-10-28", accn="0000000001-26-000058")


def year_recast(v):
    return fact(Q1S, Q4E, v, "FY", filed="2026-10-29", accn="0000000001-26-000059")


def rev(rows, as_of="2026-12-30"):
    return T.qby(T.run(T.base_facts(**{REV: ("USD", rows)}), as_of=as_of), Q4E)["fields"]["revenue"]


class TestBasisMismatch(unittest.TestCase):
    base = T.flow_rows(100, 110, 120, 460, 330)     # первая подача: год 460, девять месяцев 330 -> квартал 130

    def test_spgi_case_only_nine_months_recast_quarter_is_first_published_and_mixed_is_kept_as_trace(self):
        v = rev(self.base + [nine_recast(300)])
        self.assertEqual(v["value"], 130)                       # 460 - 330, а не смесь 460 - 300 = 160
        self.assertEqual((v["quarter_basis"], v["basis_mismatch"], v["mixed_value"]), ("first_published", True, 160))
        self.assertEqual(v["method"], "fy_minus_9m")
        self.assertEqual({s["role"] for s in v["sources"]}, {"minuend", "subtrahend"})     # происхождение обоих операндов сохранено

    def test_reverse_case_only_year_recast(self):
        v = rev(self.base + [year_recast(440)])
        self.assertEqual(v["value"], 130)
        self.assertEqual((v["quarter_basis"], v["basis_mismatch"], v["mixed_value"]), ("first_published", True, 110))

    def test_both_recast_keeps_current_value_and_no_mismatch_mark(self):
        v = rev(self.base + [nine_recast(300), year_recast(440)])
        self.assertEqual(v["value"], 140)
        for k in ("quarter_basis", "basis", "basis_mismatch", "mixed_value"):
            self.assertNotIn(k, v)

    def test_nothing_recast_is_untouched(self):
        v = rev(self.base)
        self.assertEqual(v["value"], 130)
        for k in ("quarter_basis", "basis", "basis_mismatch", "mixed_value"):
            self.assertNotIn(k, v)

    def test_no_magnitude_threshold_a_one_unit_recast_of_one_operand_still_switches_basis(self):
        v = rev(self.base + [nine_recast(329)])
        self.assertEqual((v["value"], v["basis_mismatch"], v["mixed_value"]), (130, True, 131))

    def test_subtrahend_without_first_value_and_minuend_recast_is_a_refusal_with_the_reason(self):
        rows = self.base + [fact(Q1S, Q3E, 331, "Q3", accn="0000000001-24-000555"), nine_recast(300), year_recast(440)]
        v = rev(rows)        # спор в первой подаче девяти месяцев, год пересчитан: базу вычитаемого восстановить нельзя
        self.assertNotIn("value", v)
        self.assertIn("однозначного числа нет", v["refusal"]["reason"])
        self.assertIn("однозначного первого значения нет", v["refusal"]["reason"])      # причина из first_value_refusal
        self.assertNotIn("разной базе", v["refusal"]["reason"])                            # о пересчёте не говорим, когда его нет
        # (#1556 п.2) текст называет операнд без первого значения и говорит, что он не пересчитан; пересчитанный операнд назван отдельно
        self.assertIn("у операнда «девять месяцев» нет первого значения", v["refusal"]["reason"])
        self.assertIn("он не пересчитан", v["refusal"]["reason"])
        self.assertIn("операнд «год» пересчитан", v["refusal"]["reason"])

    def test_minuend_without_first_value_and_subtrahend_recast_is_a_refusal_with_the_reason(self):
        rows = self.base + [fact(Q1S, Q4E, 461, "FY", accn="0000000001-25-000555"), year_recast(440), nine_recast(300)]
        v = rev(rows)
        self.assertNotIn("value", v)
        self.assertIn("однозначного первого значения нет", v["refusal"]["reason"])
        self.assertIn("у операнда «год» нет первого значения", v["refusal"]["reason"])          # (#1556 п.2) назван именно операнд без первого значения
        self.assertIn("операнд «девять месяцев» пересчитан", v["refusal"]["reason"])

    def test_no_first_value_and_no_restated_operand_keeps_the_old_behaviour_without_refusal(self):
        rows = self.base + [fact(Q1S, Q3E, 331, "Q3", accn="0000000001-24-000555"), nine_recast(300)]
        v = rev(rows)        # restated не стоит ни у одного операнда: смешение баз не доказано -- значение из поданных чисел
        self.assertEqual(v["value"], 160)
        for k in ("refusal", "quarter_basis", "basis_mismatch", "mixed_value"):
            self.assertNotIn(k, v)

    def test_quarter_basis_is_not_the_debt_basis_object(self):
        v = rev(self.base + [nine_recast(300)])
        self.assertNotIn("basis", v)
        self.assertEqual(v["quarter_basis"], "first_published")

    def test_negative_revenue_after_subtraction_is_refused_on_a_plain_basis(self):
        v = rev(T.flow_rows(100, 110, 120, 300, 330))
        self.assertNotIn("value", v)
        self.assertIn("отрицательна", v["refusal"]["reason"])

    def test_negative_first_published_basis_is_refused_too(self):
        v = rev(T.flow_rows(100, 110, 120, 300, 330) + [nine_recast(250)])
        self.assertNotIn("value", v)
        self.assertIn("отрицательна", v["refusal"]["reason"])

    def test_negative_mixed_value_with_positive_first_published_basis_gives_the_positive_number_and_keeps_the_trace(self):
        v = rev(T.flow_rows(100, 110, 120, 460, 330) + [nine_recast(500)])      # смесь 460-500 < 0, первые значения дают 130
        self.assertEqual((v["value"], v["mixed_value"], v["basis_mismatch"]), (130, -40, True))

    def test_negative_non_revenue_field_is_not_refused(self):
        rows = T.flow_rows(-5, -5, -5, -20, -15)          # убыток за квартал: net_income = -20 - (-15) = -5; отказ только для выручки
        f = T.qby(T.run(T.base_facts(NetIncomeLoss=("USD", rows))), Q4E)["fields"]["net_income"]
        self.assertEqual(f["value"], -5)

    def test_cashflow_ytd_diff_follows_the_same_rule(self):
        rows = T.cf_rows(10, 25, 45, 70) + [fact(Q1S, T.Q2E, 20, "Q2", form="10-Q", filed="2026-10-28", accn="0000000001-26-000060")]
        v = T.qby(T.run(T.base_facts(NetCashProvidedByUsedInOperatingActivities=("USD", rows), ), as_of="2026-12-30"), T.Q2E)["fields"]["ocf"]
        self.assertEqual((v["method"], v["value"], v["basis_mismatch"], v["mixed_value"]), ("ytd_diff", 15, True, 10))

class TestNoFirstFilingInfo1543(unittest.TestCase):
    """(#1543) Значение берётся как первое только у операнда, про который известно, что он не пересчитывался.
    Нет сведений о первой подаче (операнд вне групп first_sers) -- именованный отказ, не подстановка текущего значения."""
    Q = T.Q

    def _flow(self, rows, first_rows, bare=None):
        """bare -- ключ (start, end), у факта которого нет ни собственной _first, ни группы в first_sers."""
        ser = self.Q._Series(rows, False)
        if bare:
            ser.by[bare] = {k: v for k, v in ser.by[bare].items() if k != "_first"}
        return self.Q._flow_value(ser, REV, "revenue", Q4E, [self.Q._Series(first_rows, False)])

    base = T.flow_rows(100, 110, 120, 460, 330)

    def test_nine_months_recast_and_year_has_no_first_filing_info_is_a_named_refusal(self):
        rows = self.base + [nine_recast(300)]
        first = [r for r in rows if (r.get("start"), r["end"]) == (Q1S, Q3E)]       # групп первых подач года нет
        with self.assertRaises(self.Q.Refuse) as cm:
            self._flow(rows, first, bare=(Q1S, Q4E))
        self.assertEqual(cm.exception.name, "basis_mismatch_no_first_value")
        self.assertIn("нет сведений о первой подаче", str(cm.exception))

    def test_year_recast_and_nine_months_have_no_first_filing_info_is_a_named_refusal(self):
        rows = self.base + [year_recast(440)]
        first = [r for r in rows if (r.get("start"), r["end"]) == (Q1S, Q4E)]
        with self.assertRaises(self.Q.Refuse) as cm:
            self._flow(rows, first, bare=(Q1S, Q3E))
        self.assertEqual(cm.exception.name, "basis_mismatch_no_first_value")

    def test_control_both_first_filings_known_gives_first_published_quarter(self):
        rows = self.base + [nine_recast(300)]
        out, _ = self._flow(rows, rows)
        self.assertEqual((out["value"], out["mixed_value"]), (130, 160))


class TestUnverifiedBasis1556(unittest.TestCase):
    """(#1556 п.1-3) Нет сведений о первом значении операнда и нет пересчёта ни у одного -- число остаётся, ячейка помечена
    basis_unverified + причина словами. Смешение не доказано, отказа нет. restated без first_value -- именованный отказ."""
    base = T.flow_rows(100, 110, 120, 460, 330)
    conflict = fact(Q1S, Q3E, 331, "Q3", accn="0000000001-24-000555")      # спор двух значений в первый день подачи девяти месяцев

    def test_no_first_info_and_nothing_restated_keeps_the_number_and_marks_the_cell(self):
        v = rev(self.base + [self.conflict, nine_recast(300)])
        self.assertEqual(v["value"], 160)
        self.assertIs(v["basis_unverified"], True)
        self.assertIn("состав периодов не проверен: нет сведений о первой подаче", v["basis_unverified_reason"])
        self.assertIn("девять месяцев", v["basis_unverified_reason"])      # какой операнд без сведений
        for k in ("basis_mismatch", "mixed_value", "quarter_basis"):
            self.assertNotIn(k, v)
        self.assertNotIn("refusal", v)

    def test_operand_without_any_first_filing_info_and_nothing_restated_is_marked_not_refused(self):
        Q = T.Q
        ser = Q._Series(self.base, False)
        ser.by[(Q1S, Q3E)] = {k: v for k, v in ser.by[(Q1S, Q3E)].items() if k != "_first"}       # у девяти месяцев нет сведений о подаче
        out, _ = Q._flow_value(ser, REV, "revenue", Q4E, None)
        self.assertEqual(out["value"], 130)
        self.assertIs(out["basis_unverified"], True)
        self.assertIn("девять месяцев", out["basis_unverified_reason"])

    def test_control_all_first_filings_known_is_not_marked(self):
        for rows in (self.base, self.base + [nine_recast(300), year_recast(440)]):
            v = rev(rows)
            self.assertNotIn("basis_unverified", v)
            self.assertNotIn("basis_unverified_reason", v)

    def test_restated_operand_without_first_value_is_a_named_refusal_not_the_current_value(self):
        Q = T.Q
        real = Q._src

        def fake(f, tag, role=None):
            d = real(f, tag, role)
            if role == "minuend":
                d["restated"] = True          # «пересчитан», а первого значения нет
                d.pop("first_value", None)
            return d
        ser = Q._Series(self.base, False)
        with mock.patch.object(Q, "_src", fake):
            with self.assertRaises(Q.Refuse) as cm:
                Q._flow_value(ser, REV, "revenue", Q4E, [ser])
        self.assertEqual(cm.exception.name, "basis_restated_without_first_value")
        self.assertIn("«год»", str(cm.exception))


class TestUnverifiedOperatingIncomeFromLines1556(unittest.TestCase):
    """Слагаемое с basis_unverified переносит пометку на собранную из строк операционную прибыль (как basis_mismatch)."""

    def _oi(self, cost_rows):
        d = T.TestDerivedOperatingIncome()
        fx = d._fx(CostOfGoodsAndServicesSold=("USD", cost_rows))
        return d._oi(fx, Q4E)

    def test_flag_and_reason_are_copied_from_a_term(self):
        rows = T.flow_rows(20, 22, 24, 92, 66) + [fact(Q1S, Q4E, 93, "FY", accn="0000000001-25-000777"),
                                                   fact(Q1S, Q4E, 92, "FY", filed="2025-03-15", accn="0000000001-25-000888")]
        v = self._oi(rows)
        self.assertEqual((v["value"], v["method"]), (69, "derived_operating_income"))       # число остаётся
        self.assertIs(v["basis_unverified"], True)
        self.assertIn("состав периодов не проверен", v["basis_unverified_reason"])

    def test_control_clean_terms_are_not_marked(self):
        v = self._oi(T.flow_rows(20, 22, 24, 92, 66))
        self.assertNotIn("basis_unverified", v)


class TestAllSummandReasons1558(unittest.TestCase):
    """(#1558 п.3) Причины ВСЕХ помеченных слагаемых операционной прибыли из строк, а не первого."""
    dispute_year = [fact(Q1S, Q4E, 93, "FY", accn="0000000001-25-000777"), fact(Q1S, Q4E, 92, "FY", filed="2025-03-15", accn="0000000001-25-000888")]
    dispute_nine = [fact(Q1S, Q3E, 67, "Q3", accn="0000000001-24-000555"), nine_recast(66)]

    def _oi(self, **over):
        d = T.TestDerivedOperatingIncome()
        return T.qby(T.run(d._fx(**over), as_of="2026-12-30"), Q4E)["fields"]["operating_income"]

    def test_reasons_of_every_marked_summand_are_kept(self):
        v = self._oi(CostOfGoodsAndServicesSold=("USD", T.flow_rows(20, 22, 24, 92, 66) + self.dispute_nine),
                     SellingGeneralAndAdministrativeExpense=("USD", T.flow_rows(15, 16, 17, 65, 48) + [
                         fact(Q1S, Q4E, 66, "FY", accn="0000000001-25-000777"), fact(Q1S, Q4E, 65, "FY", filed="2025-03-15", accn="0000000001-25-000888")]))
        self.assertEqual(v["value"], 69)
        self.assertIs(v["basis_unverified"], True)
        self.assertIn("девять месяцев", v["basis_unverified_reason"])
        self.assertIn("«год»", v["basis_unverified_reason"])       # оба операнда названы: причина второго слагаемого не потеряна

    def test_same_reason_twice_is_written_once_and_a_single_marked_summand_keeps_its_reason(self):
        v = self._oi(CostOfGoodsAndServicesSold=("USD", T.flow_rows(20, 22, 24, 92, 66) + self.dispute_year))
        self.assertEqual(v["basis_unverified_reason"].count("«год»"), 1)
        self.assertNotIn("девять месяцев", v["basis_unverified_reason"])


class TestBothRestatedDifferentReports1558(unittest.TestCase):
    """(#1558 п.2) Оба операнда пересчитаны, текущие значения из разных отчётов: число остаётся, пометки basis_unverified НЕТ.
    По данным такое различие штатно (10-K и следующий за ним 10-Q; два 10-Q) -- пометка встала бы почти у каждой ячейки с пересчётом.
    (#1564) Это пин РЕШЕНИЯ ПО ДАННЫМ (на 626 ячейках пометка встала бы у каждой ячейки с пересчётом, и отличить её от шума было бы нельзя), а не
    инварианта: свойство "база одна" тут не доказывается, а принимается. Поменяется решение -- поменяется этот тест, инвариант от этого не страдает."""

    def test_no_mark_no_refusal_and_the_number_is_the_difference_of_current_values(self):
        v = rev(T.flow_rows(100, 110, 120, 460, 330) + [nine_recast(300), year_recast(440)])
        self.assertEqual(v["value"], 140)                                             # 440 - 300: оба пересчитаны, база одна
        self.assertNotEqual({s["accn"] for s in v["sources"]}, {v["sources"][0]["accn"]})     # текущие значения из разных отчётов
        self.assertTrue(all(s.get("restated") for s in v["sources"]))
        for k in ("basis_unverified", "basis_unverified_reason", "basis_mismatch", "mixed_value", "refusal"):
            self.assertNotIn(k, v)


if __name__ == "__main__":
    unittest.main()
