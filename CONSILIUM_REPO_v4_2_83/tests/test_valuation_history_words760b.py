"""Карточка #760, доработка архитектора 09.12, пп. 6-9: слова отчёта. Пины проверяют свойства текста, не форму. Мутации vh760b-* в tools/mutation_probe.py."""
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_valuation_history import COMPANIES, FakeSource, hfacts  # noqa: E402
from test_valuation_history_probe760 import probe_main  # noqa: E402
import valuation_history as H  # noqa: E402


def read(d):
    with open(os.path.join(d, "REPORT.md"), encoding="utf-8") as fh:
        return fh.read()


class TestOutcomeReasons(unittest.TestCase):
    def test_an_undefined_flag_always_names_the_input_and_the_count_of_years(self):
        r = H.flag_positive([1, None, 3, None, 5], "операционная прибыль")
        self.assertTrue(r.startswith(H.UNK))
        self.assertIn("операционная прибыль", r)
        self.assertIn("2 из 5", r)

    def test_yes_and_no_stay_plain_words_and_a_known_loss_beats_a_gap(self):
        self.assertEqual(H.flag_positive([1, 2, 3, 4, 5], "x"), H.YES)
        self.assertEqual(H.flag_positive([1, None, -3, 4, 5], "x"), H.NO)

    def test_outcome_for_gives_a_reason_for_every_undefined_flag_and_the_margin_one_names_both_inputs(self):
        f = hfacts()
        del f["facts"]["us-gaap"]["OperatingIncomeLoss"]          # как у JNJ: операционная прибыль не прочитана ни в одном году
        o = H.outcome_for("T", f, 0.1)
        self.assertEqual(o["profit"], H.YES)
        self.assertTrue(o["no_op_loss"].startswith(H.UNK) and "операционная прибыль" in o["no_op_loss"] and "5 из 5" in o["no_op_loss"], o["no_op_loss"])
        self.assertTrue(o["margin_kept"].startswith(H.UNK), o["margin_kept"])
        self.assertIn("«операционная прибыль» (5 из 5 лет)", o["margin_kept"])
        self.assertIn("«выручка» (0 из 5 лет)", o["margin_kept"])


class TestProbeHeader(unittest.TestCase):
    def test_probe_report_has_no_operator_block_banner_or_survivors_phrase_and_a_real_report_still_has_them(self):
        with tempfile.TemporaryDirectory() as d:
            probe_main(["--out", d])
            t = read(d)
        self.assertNotIn("ДЛЯ ОПЕРАТОРА", t)
        self.assertNotIn("ПРОБА ФОРМАТА", t)
        self.assertNotIn("выживших", t)
        res, _ = H.run_check(FakeSource(), {c["ticker"]: c for c in COMPANIES})
        real = H.render_report(res, {"commit": "x"}, probe=False)
        self.assertTrue(real.startswith("## ДЛЯ ОПЕРАТОРА"))
        self.assertIn("выживших", real)


class TestPriceCorrectionsSection(unittest.TestCase):
    def test_section_names_fields_and_date_says_the_method_description_was_not_received_and_does_not_describe_it(self):
        with tempfile.TemporaryDirectory() as d:
            probe_main(["--out", d])
            t = read(d)
        sec = t.split("## Поправки источника цен")[1].split("\n## ")[0]
        for w in ("adjClose", "close", "splitFactor", "не пересчитывает", "Описание метода поправок у источника не получено; используются поля adjClose, close, splitFactor как есть", "Дата выгрузки цен"):
            self.assertIn(w, sec.lower() if w == "не пересчитывает" else sec, w)
        self.assertNotIn("http", sec)                                   # ссылки на непрочитанную страницу нет
        self.assertNotIn("с поправкой на сплиты и дивиденды", t)       # метод своими словами не описывается

    def test_the_fetch_date_is_a_real_date_when_prices_were_fetched(self):
        with tempfile.TemporaryDirectory() as d:
            probe_main(["--out", d])
            t = read(d)
        line = [ln for ln in t.splitlines() if ln.startswith("- Дата выгрузки цен")][0]
        self.assertRegex(line, r"\d{4}-\d{2}-\d{2}")


class TestExcludedFromListsMark(unittest.TestCase):
    def test_a_company_with_outcomes_but_outside_the_lists_says_so_in_its_row(self):
        res, _ = H.run_check(FakeSource(), {c["ticker"]: c for c in COMPANIES})
        t = next(p["ticker"] for p in res["panel"] if p["panel"] is not None)
        res["lists"]["excluded_7_5"] = [t]
        res["outcomes"][t]["periods"] = H.OUTCOME_PERIODS
        text = H.render_report(res, {"commit": "x"})
        row = [ln for ln in text.splitlines() if ln.startswith("| %s | " % t) and ln.count("|") > 10][-1]
        self.assertIn("в списки п. 7.3 не входит (п. 7.5)", row)
        res["lists"]["excluded_7_5"] = []
        self.assertNotIn("в списки п. 7.3 не входит", H.render_report(res, {"commit": "x"}))


class TestForeignAnnualFormIsNamed(unittest.TestCase):
    NO10K = "нет годового отчёта 10-K, поданного раньше D"

    def reasons(self, forms, dates):
        subs = {"sic": "3571", "filings": {"recent": {"form": forms, "filingDate": dates, "accessionNumber": ["a%d" % i for i in range(len(forms))],
                                                      "reportDate": dates}}}
        row, _, att = H.compute_cell("X", "2021-12-31", {"facts": {}}, subs, {}, "NYSE", [])
        self.assertTrue(att["ok"], att)
        return [r["reason"] for r in row["reasons"] if r["reason"].startswith(self.NO10K)]

    def test_a_20f_filed_before_D_is_named_in_the_reason(self):
        self.assertEqual(self.reasons(["20-F"], ["2020-03-01"]), [self.NO10K + "; у компании найдены годовые отчёты другой формы: 20-F"])

    def test_a_20f_filed_on_or_after_D_is_not_named(self):
        self.assertEqual(self.reasons(["20-F", "20-F"], ["2021-12-31", "2022-03-01"]), [self.NO10K])

    def test_without_a_foreign_annual_form_the_reason_is_the_old_one(self):
        self.assertEqual(self.reasons(["10-Q"], ["2020-03-01"]), [self.NO10K])
        self.assertEqual(self.reasons([], []), [self.NO10K])


if __name__ == "__main__":
    unittest.main()
