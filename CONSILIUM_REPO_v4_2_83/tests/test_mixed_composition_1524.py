"""(#1524) Потребители: tools/report_pack.py и tools/core2_cards.py. БЕЗ сети, на синтетических файлах.

Свойство: сумма четырёх кварталов (и рост/маржа из неё), в которой есть квартал basis_mismatch либо часть кварталов пересчитана,
а часть нет, несёт пометку «кварталы в разном составе компании». Чистые кварталы и окно, где пересчитаны ВСЕ кварталы, -- без пометки.
Рост квартала к тому же кварталу год назад: число не меняется; пометка -- только если базы двух кварталов разные (ровно один пересчитан).
"""
import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_report_pack as TR   # noqa: E402

RP, C = TR.RP, TR.RP.C
NOTE = C.MIXED_COMPOSITION
LAST = 30          # индекс 2026-09-30 среди 31 квартала эталонной компании; последние 4: 27..30, предыдущие 4: 23..26


def mark(fields_by_idx):
    """extra_cell: {индекс квартала: {поле: {ключи для ячейки}}}."""
    def fn(fields, i, pe):
        for f, extra in (fields_by_idx.get(i) or {}).items():
            fields[f].update(extra)
    return fn


MISMATCH = {"quarter_basis": "first_published", "basis_mismatch": True, "mixed_value": 999}
RESTATED = {"restated": True, "first_value": 1}


class Pack(TR.Base):
    def pack(self, marks):
        rc, pack, md, err = self.basic(extra_cell=mark(marks))
        self.assertEqual(rc, 0, err)
        return pack, md

    def t3(self, pack, start):
        return next(r for r in pack["table3_last4_vs_prev4"]["rows"] if r["metric"].startswith(start))


class TestReportPack(Pack):
    def test_clean_file_has_no_mixed_note_anywhere(self):
        pack, md = self.pack({})
        self.assertNotIn(NOTE, md)
        self.assertNotIn("mixed", str(pack))

    def test_mismatch_quarter_in_last4_marks_the_sum_the_growth_and_the_margin_but_not_the_clean_prev4_sum(self):
        pack, md = self.pack({LAST: {"revenue": MISMATCH}})
        rev = self.t3(pack, "Выручка")
        self.assertEqual(rev["last4"]["mixed"], NOTE)
        self.assertNotIn("mixed", rev["prev4"])
        self.assertEqual(rev["change"]["mixed"], NOTE)
        marg = self.t3(pack, "Операционная маржа")
        self.assertEqual((marg["last4"]["mixed"], marg["change"]["mixed"]), (NOTE, NOTE))
        self.assertNotIn("mixed", marg["prev4"])
        self.assertIn(NOTE, md)

    def test_mismatch_in_prev4_marks_growth_and_margin_change_but_not_the_last4_sum(self):
        pack, _md = self.pack({25: {"revenue": MISMATCH}})
        rev = self.t3(pack, "Выручка")
        self.assertNotIn("mixed", rev["last4"])
        self.assertEqual((rev["prev4"]["mixed"], rev["change"]["mixed"]), (NOTE, NOTE))

    def test_some_restated_some_not_is_marked_all_restated_is_not(self):
        pack, _ = self.pack({LAST: {"revenue": RESTATED}})
        self.assertEqual(self.t3(pack, "Выручка")["last4"]["mixed"], NOTE)
        pack, _ = self.pack({i: {"revenue": RESTATED} for i in range(27, 31)})
        self.assertNotIn("mixed", self.t3(pack, "Выручка")["last4"])

    def test_mark_is_per_field_an_operating_income_mismatch_does_not_mark_the_revenue_sum(self):
        pack, _ = self.pack({LAST: {"operating_income": MISMATCH}})
        self.assertNotIn("mixed", self.t3(pack, "Выручка")["last4"])
        self.assertEqual(self.t3(pack, "Операционная маржа")["last4"]["mixed"], NOTE)

    def test_fiscal_year_sum_is_marked(self):
        pack, _ = self.pack({LAST - 1: {"revenue": MISMATCH}})         # 2026-06-30 входит в неполный ФГ 2026
        rows = pack["table1_fiscal_years"]["rows"]
        self.assertTrue(any(r["cells"]["revenue"].get("mixed") == NOTE for r in rows if "revenue" in r["cells"]))

    def test_yoy_number_is_not_changed_and_marked_only_when_the_two_quarters_stand_on_different_bases(self):
        base, _ = self.pack({})
        want = base["table2_quarters"]["rows"][-1]["yoy"]["value"]
        cases = (("one restated", {LAST: {"revenue": RESTATED}}, True), ("both restated", {LAST: {"revenue": RESTATED}, LAST - 4: {"revenue": RESTATED}}, False),
                 ("mismatch vs plain year-ago (#1556 п.6)", {LAST: {"revenue": MISMATCH}}, True),
                 ("mismatch both quarters: same first base", {LAST: {"revenue": MISMATCH}, LAST - 4: {"revenue": MISMATCH}}, True),   # (#1564) число посчитано из ячейки basis_mismatch: с пометкой, как строка карточки
                 ("mismatch vs restated year-ago", {LAST: {"revenue": MISMATCH}, LAST - 4: {"revenue": RESTATED}}, True), ("prior-year restated only", {LAST - 4: {"revenue": RESTATED}}, True))
        for name, marks, flagged in cases:
            with self.subTest(name):
                pack, _ = self.pack(marks)
                y = pack["table2_quarters"]["rows"][-1]["yoy"]
                self.assertEqual(y["value"], want)
                self.assertEqual(y.get("mixed"), NOTE if flagged else None)


class TestCore2Cards(unittest.TestCase):
    def metrics(self, marks):
        j = TR.make_file("A", extra_cell=mark(marks))
        return C.metrics(j, 100.0, "тест")

    def test_clean_file_has_no_note(self):
        m = self.metrics({})
        self.assertEqual(m["mixed"], {})
        self.assertNotIn(NOTE, C.fw(m, "rev_growth_ttm", 1, True, True))

    def test_mismatch_marks_growth_and_margin_and_the_rendered_text_and_dead_keys_are_gone(self):
        m = self.metrics({LAST: {"revenue": MISMATCH}})
        for k in ("rev_growth_ttm", "opm_ttm"):
            self.assertEqual(m["mixed"][k], NOTE, k)
        for k in ("rev_ttm", "rev_ttm_prev", "oi_growth", "oi_ttm", "cap_oi", "ev_oi"):
            self.assertNotIn(k, m["mixed"], k)               # мёртвые ключи удалены; операционная прибыль сама чистая
        self.assertIn(NOTE, C.fw(m, "rev_growth_ttm", 1, True, True))
        self.assertIn(NOTE, C.fw(m, "opm_ttm", 1, True))

    def test_partial_restatement_marks_and_full_restatement_does_not(self):
        self.assertIn("rev_growth_ttm", self.metrics({LAST: {"revenue": RESTATED}})["mixed"])
        self.assertNotIn("rev_growth_ttm", self.metrics({i: {"revenue": RESTATED} for i in range(27, 31)})["mixed"])

    def test_yoy_growth_value_unchanged_and_marked_only_for_differing_bases(self):
        clean = self.metrics({})["rev_yoy"]
        m = self.metrics({LAST: {"revenue": RESTATED}})
        self.assertEqual(m["rev_yoy"], clean)
        self.assertEqual(m["mixed"].get("rev_yoy"), NOTE)
        m2 = self.metrics({LAST: {"revenue": RESTATED}, LAST - 4: {"revenue": RESTATED}})
        self.assertNotIn("rev_yoy", m2["mixed"])

    def test_refused_number_gets_no_note(self):
        m = self.metrics({LAST: {"revenue": MISMATCH}})
        m["rev_growth_ttm"] = None
        self.assertNotIn(NOTE, C.fw(m, "rev_growth_ttm", 1, True, True))
        self.assertEqual(C.mx(m, "rev_growth_ttm"), "")       # и сама пометка не выдаётся для отказанного числа


if __name__ == "__main__":
    unittest.main()
