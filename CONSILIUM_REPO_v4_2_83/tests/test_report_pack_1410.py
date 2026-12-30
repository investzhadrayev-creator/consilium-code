"""#1410 tools/report_pack.py -- отдача на капитал (до/после налога), no_line вложений, маржа без разовых за 4 кв., база сплита на дату цены.
Ожидаемые числа -- арифметика от значений фикстуры (test_report_pack.py): операционная прибыль 300 за квартал -> 1200 за 4; выручка 1000+10*i.
"""
import json
import sys
import os
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_report_pack as TP   # noqa: E402

RP, Refuse, ok_ = TP.RP, TP.Refuse, TP.ok_


def row(pack, name):
    return [x for x in pack["table3_last4_vs_prev4"]["rows"] if x["metric"] == name][0]


class Roic(TP.Base):
    def go(self, equity=1000, extra=(), spec=None, **kw):
        sp = {"equity": (lambda i, pe: equity)} if equity is not None else {}
        sp.update(spec or {})
        self.w.company("X", spec=sp, **kw)
        self.w.prices("X")
        self.w.peers_layer({"X": []})
        return self.w.run(extra=list(extra))

    def test_pre_and_post_tax_values_are_arithmetic_and_cash_is_not_subtracted(self):
        rc, pack, md, err = self.go(extra=["--tax", "X=0.16", "--tax-source", "ставка из теста"])
        pre, post = row(pack, "Отдача на капитал до налога")["last4"], row(pack, "Отдача на капитал после налога")["last4"]
        self.assertAlmostEqual(pre["value"], 1200 / 1300)            # деньги 500 + вложения 100 в знаменателе не участвуют
        self.assertAlmostEqual(post["value"], 1200 * 0.84 / 1300)
        self.assertEqual(post["tax_source"], "ставка из теста")
        self.assertTrue(pre["accns"] and post["accns"])

    def test_no_tax_or_no_tax_source_refuses_only_the_after_tax_row(self):
        for extra in ([], ["--tax", "X=0.16"], ["--tax-source", "т"]):
            self.setUp()
            rc, pack, md, err = self.go(extra=extra)
            self.assertTrue(ok_(row(pack, "Отдача на капитал до налога")["last4"]))
            post = row(pack, "Отдача на капитал после налога")["last4"]
            self.assertFalse(ok_(post))
            self.assertIn("налог", post["refusal"])

    def test_capital_plus_debt_not_positive_is_a_refusal_with_the_numbers(self):
        rc, pack, md, err = self.go(equity=-400, spec={"debt_total": lambda i, pe: 300}, extra=["--tax", "X=0.2", "--tax-source", "т"])
        for k in ("Отдача на капитал до налога", "Отдача на капитал после налога"):
            c = row(pack, k)["last4"]
            self.assertFalse(ok_(c))
            self.assertIn("не больше нуля", c["refusal"])
            self.assertIn("-100", c["refusal"])

    def test_negative_equity_with_positive_capital_is_a_number(self):
        rc, pack, md, err = self.go(equity=-100)
        self.assertAlmostEqual(row(pack, "Отдача на капитал до налога")["last4"]["value"], 1200 / 200)

    def test_noncontrolling_flag_and_incomplete_debt_flag_are_printed_next_to_the_number(self):
        def extra(fields, i, pe):
            fields["equity"]["flag"] = "вместе с долей меньшинства"
            fields["debt_total"]["current_part_may_be_in_other"] = [{"line": "Accrued liabilities", "reason": "x"}]
        rc, pack, md, err = self.go(extra_cell=extra)
        fl = row(pack, "Отдача на капитал до налога")["last4"]["flags"]
        self.assertTrue(any("вместе с долей меньшинства" in x for x in fl))
        self.assertTrue(any("долг неполон" in x for x in fl))
        self.assertIn("вместе с долей меньшинства", md)

    def test_refused_equity_cell_refuses_the_row_with_its_reason(self):
        rc, pack, md, err = self.go(equity=None, spec={"equity": lambda i, pe: Refuse("нет факта капитала")})
        c = row(pack, "Отдача на капитал до налога")["last4"]
        self.assertFalse(ok_(c))
        self.assertIn("нет факта капитала", c["refusal"])

    def test_bad_tax_input_is_rejected(self):
        for bad in ("X=1.2", "X=abc", "X"):
            self.setUp()
            self.w.company("X")
            self.w.prices("X")
            self.w.peers_layer({"X": []})
            rc, pack, md, err = self.w.run(extra=["--tax", bad])
            self.assertEqual(rc, 2)


class NoLine(TP.Base):
    def go(self, state):
        def extra(fields, i, pe):
            fields["short_term_investments"] = {"refusal": {"field": "short_term_investments", "quarter": pe, "reason": "нет факта; строки нет", "state": state,
                                                            "accn": "0000000001-26-000001"}}
        self.w.company("X", extra_cell=extra)
        self.w.prices("X")
        self.w.peers_layer({"X": []})
        return self.w.run()

    def test_no_line_gives_cash_only_with_the_flag_and_the_page_accession(self):
        rc, pack, md, err = self.go("no_line")
        c = row(pack, "Деньги с краткосрочными вложениями")["last4"]
        self.assertEqual(c["value"], 500)                           # деньги без вложений; ноль вложений не прибавлялся молча, флаг назван
        self.assertEqual(c["flag"], "строки краткосрочных вложений на балансе нет")
        self.assertIn("0000000001-26-000001", c["accns"])

    def test_line_not_read_stays_a_refusal(self):
        rc, pack, md, err = self.go("line_not_read")
        self.assertFalse(ok_(row(pack, "Деньги с краткосрочными вложениями")["last4"]))

    def test_core2_net_debt_uses_cash_only_for_no_line_and_refuses_otherwise(self):
        import core2_cards as C
        for state, want in (("no_line", 300 - 500), ("line_not_read", None)):
            self.setUp()
            self.go(state)
            j = json.load(open(os.path.join(self.w.v2, "X_%s.json" % TP.AS_OF), encoding="utf-8"))
            m = C.metrics(j, 100.0, "тест")
            self.assertEqual(m["net_debt"], want)
            if want is not None:
                self.assertEqual(m["net_debt_flag"], C.STI_NO_LINE_FLAG)


class OneOffMargin(TP.Base):
    NAME = "Операционная маржа за 4 квартала без разовых сумм"

    def go(self, covered=None, items=(), use=True):
        self.w.company("X")
        self.w.prices("X")
        self.w.peers_layer({"X": []})
        if use:
            json.dump({"covered_quarters": covered, "items": list(items)}, open(self.w.oneoff, "w", encoding="utf-8"))
        return self.w.run(extra=["--oneoff", self.w.oneoff] if use else [])

    LAST4 = ["2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]

    def test_value_is_arithmetic_with_the_oneoff_sum_removed(self):
        it = {"quarter": "2026-06-30", "field": "operating_income", "amount_pretax": 100, "source": "0000000001-26-000009"}
        rc, pack, md, err = self.go(self.LAST4 + ["2025-09-30"], [it])
        c = row(pack, self.NAME)["last4"]
        rev = sum(1000 + 10 * i for i in range(27, 31))             # квартал i: 2019-03-31 = 0 ... 2026-09-30 = 30
        self.assertAlmostEqual(c["value"], (1200 - 100) / rev)
        self.assertIn("0000000001-26-000009", c["accns"])

    def test_one_unchecked_quarter_of_four_refuses(self):
        rc, pack, md, err = self.go(self.LAST4[1:])
        c = row(pack, self.NAME)["last4"]
        self.assertFalse(ok_(c))
        self.assertIn("2025-12-31", c["refusal"])

    def test_without_oneoff_the_row_says_so(self):
        rc, pack, md, err = self.go(use=False)
        c = row(pack, self.NAME)["last4"]
        self.assertFalse(ok_(c))
        self.assertIn("разовые суммы не вычтены", c["refusal"])
        self.assertIn("разовые суммы не вычтены", md)


class SplitOnPriceDate(TP.Base):
    def test_split_between_price_date_and_report_date_enters_the_coefficient(self):
        self.w.company("X")
        self.w.prices("X", splits={"2026-12-22": 2.0})
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run(prices={"X": 100.0}, price_date="2026-12-18")
        t = pack["table5_own_multiple"]["today"]
        self.assertEqual(t["split_date"], "2026-12-18")
        self.assertAlmostEqual(t["split_ratio"], 0.5)
        self.assertAlmostEqual(t["value"], 100 * 1000 * 0.5 / 800)   # акции файла (после сплита) приведены к базе до сплита

    def test_price_on_the_report_date_keeps_ratio_one(self):
        self.w.company("X")
        self.w.prices("X", splits={"2026-12-22": 2.0})
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run()
        self.assertAlmostEqual(pack["table5_own_multiple"]["today"]["split_ratio"], 1.0)


if __name__ == "__main__":
    unittest.main()
