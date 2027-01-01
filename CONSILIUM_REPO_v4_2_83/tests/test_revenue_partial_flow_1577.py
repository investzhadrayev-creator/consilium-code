"""(#1577 п.1) Пометка revenue_partial доезжает из tools/quarterly_facts.py до карточки core2_cards и таблиц пакета report_pack. БЕЗ сети.

Свойство: каждое число, сдвинувшееся от изменения ячейки выручки с revenue_partial, выходит с пометкой PARTIAL_REVENUE; число пометкой не меняется.
Список чисел берётся из кода (реестр FLAG_INPUTS / FLAG_DEPS и обход самого JSON пакета), поведенческий оракул меняет ЗНАЧЕНИЕ ячейки.
Пометка ставится только на выручку: у других полей нет revenue_partial, и вид пометки не путается с mixed / unverified.
"""
import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_unverified_basis_1556 as T56   # noqa: E402
import test_unverified_pack_1558 as T58    # noqa: E402
import test_quarterly_revenue_total as TQ  # noqa: E402

C, LAST = T56.C, T56.LAST
PART = {"revenue_partial": {"reason": "выручка не сходится с валовой прибылью + себестоимостью", "revenue": 7506, "gross_profit": 4384,
                            "cost_of_revenue": 2122, "gross_profit_plus_cost_of_revenue": 6506, "diff_pct": -15.37}}
NOTE = C.PARTIAL_REVENUE
IDXS = (LAST, LAST - 1, LAST - 4, LAST - 6, LAST - 8, LAST - 12)


class TestCardRegistry(unittest.TestCase):
    def test_property_partial_map_equals_the_registry_for_every_revenue_cell(self):
        checked = 0
        for idx in IDXS:
            m = T56.met("A", {idx: {"revenue": PART}})
            want = T56.expected_flagged("revenue", idx)
            self.assertEqual(set(m["partial"]), want, idx)
            self.assertTrue(all(v == NOTE for v in m["partial"].values()))
            self.assertEqual((m["mixed"], m["unverified"]), ({}, {}), idx)           # виды пометок не путаются
            checked += len(want)
        self.assertGreater(checked, 10)

    def test_property_behavioural_oracle_every_number_that_moves_with_a_partial_revenue_cell_is_marked(self):
        def build(marks):
            return C.metrics(T56.TR.make_file("A", spec=T56.SPEC, extra_cell=T56.mark(marks)), 100.0, "тест", 16.0)
        base, moved_total = build({}), 0
        for idx in (LAST, LAST - 4, LAST - 8, LAST - 2, LAST - 6):
            orig = base["quarters"][idx]["fields"]["revenue"]["value"]
            moved = set()
            for factor in (1.37, -5.0):
                pert = build({idx: {"revenue": {"value": orig * factor}}})
                moved |= {k for k, v in base.items() if k in pert and isinstance(v, (int, float)) and v != pert[k] and k not in C.FLAG_UNPRINTED}
            moved -= {"quarters", "file"}
            got = build({idx: {"revenue": PART}})
            self.assertEqual(sorted(moved - set(got["partial"])), [], idx)
            moved_total += len(moved)
        self.assertGreater(moved_total, 8)

    def test_clean_file_has_no_partial_mark_and_the_mark_changes_no_number(self):
        clean, marked = T56.met("A"), T56.met("A", {i: {"revenue": PART} for i in range(LAST - 7, LAST + 1)})
        self.assertEqual(clean["partial"], {})
        for k in list(C.FLAG_INPUTS) + list(C.FLAG_DEPS):
            self.assertEqual(marked.get(k), clean.get(k), k)

    def test_peer_partial_revenue_marks_peer_growth_and_margin_medians_but_not_own_numbers(self):
        m, _ = T56.world(None, {"P": {LAST: {"revenue": PART}}})
        for k in ("peer_growth", "peer_margin"):
            self.assertEqual(m["partial"].get(k), NOTE, k)
        for k in ("own_mult", "rev_yoy", "opm_ttm", "peer_pe"):
            self.assertNotIn(k, m["partial"], k)


class TestCardSurfaces(unittest.TestCase):
    def render(self, own=None, peer=None):
        m, pms = T56.world(own, peer)
        return m, C.card(m, "2026-12-30", pms, T56.SP), C.summary([m], "2026-12-30", "2026-12-30", T56.SP, [])

    def line(self, text, start):
        return next(l for l in text.splitlines() if l.startswith(start))

    def test_clean_card_and_summary_carry_no_partial_text(self):
        _, card, summ = self.render()
        self.assertNotIn(NOTE, card)
        self.assertNotIn(NOTE, summ)

    def test_margin_and_growth_printed_from_a_partial_revenue_quarter_carry_the_reason(self):
        m, card, summ = self.render({LAST: {"revenue": PART}})
        self.assertIn(NOTE, C.fw(m, "rev_yoy"))
        self.assertIn(NOTE, C.fw(m, "opm_ttm"))
        self.assertIn(NOTE, self.line(card, "- Рост выручки"))        # строка «что видно»
        rows = [l for l in card.splitlines() if l.startswith("| 20") and l.count("|") == 10]
        self.assertIn(NOTE, rows[-1])                                  # строка квартала
        self.assertTrue(all(NOTE not in r for r in rows[:-5]))            # кварталы до помеченного и его соседи по окну роста чистые
        self.assertIn(NOTE, self.line(summ, "| A |"))                 # сводка: колонки роста / маржи

    def test_year_ago_quarter_partial_marks_the_growth_row_of_the_current_quarter(self):
        m, card, _ = self.render({LAST - 4: {"revenue": PART}})
        self.assertIn(NOTE, C.fw(m, "rev_yoy"))
        rows = [l for l in card.splitlines() if l.startswith("| 20") and l.count("|") == 10]
        self.assertIn(NOTE, rows[-1])          # рост г/г последней строки сравнивает с частичной выручкой год назад

    def test_the_selection_result_is_unchanged_by_the_mark(self):
        clean, _, _ = self.render()
        marked, _, _ = self.render({i: {"revenue": PART} for i in range(LAST - 7, LAST + 1)})
        self.assertEqual(marked["selection"], clean["selection"])


class TestPackProperty(unittest.TestCase):
    """Пакет (tools/report_pack): число, посчитанное из ячейки выручки с revenue_partial, выходит с пометкой ключа partial."""

    def check(self, ticker, idx):
        base = T58.numbers(T58.tables(T58.build()[0]))
        changed = T58.numbers(T58.tables(T58.build({(ticker, idx, "revenue"): 1.37})[0]))
        marked = T58.numbers(T58.tables(T58.build({(ticker, idx, "revenue"): 1.37}, {(ticker, idx, "revenue"): PART})[0]))
        moved = [p for p in changed if p in base and changed[p]["value"] != base[p]["value"]]
        if idx >= LAST - 3:
            self.assertTrue(moved, "изменение ячейки не сдвинуло ни одного числа пакета: проверка ничего не проверила")
        for p in moved:
            self.assertTrue(marked[p].get("partial"), "%s: число %s из помеченной ячейки вышло без пометки" % (p, marked[p]["value"]))
            self.assertEqual(marked[p]["partial"], NOTE)
        self.assertEqual({p: c["value"] for p, c in changed.items()}, {p: c["value"] for p, c in marked.items()})
        return moved

    def test_every_number_from_a_partial_revenue_cell_of_the_company_carries_the_note(self):
        moved = []
        for idx in list(range(LAST - 8, LAST + 1)) + [3, 10, 17]:
            moved += self.check("X", idx)
        self.assertGreater(len(moved), 10)

    def test_every_number_from_a_partial_revenue_cell_of_a_peer_carries_the_note(self):
        for idx in (LAST, LAST - 2, LAST - 4):
            moved = self.check("P", idx)
            self.assertTrue(all(".rows[1]" in p for p in moved), moved)

    def test_printed_pack_shows_the_flag_text_next_to_the_number(self):
        _, md = T58.build(marks={("X", LAST, "revenue"): PART})
        self.assertIn("⚑ " + NOTE, md)
        self.assertNotIn(NOTE, T58.build()[1])


class TestFromQuarterlyFactsToCard(unittest.TestCase):
    """Сквозной путь: файл quarterly_facts (реальный выбор тега) -> core2_cards.metrics -> карточка."""

    def metrics(self, fx):
        return C.metrics(dict(TQ.build(fx), _file="x"), None, None)

    def test_unreconciled_revenue_reaches_margin_and_growth_of_the_card(self):
        m = self.metrics(TQ.company(total=None, cost=[1000] * 7))        # ни один тег не сходится: выбор прежний + revenue_partial
        self.assertNotIn("refusal", m)
        for k in ("opm_q", "rev_yoy", "opm_ttm"):
            self.assertEqual(m["partial"].get(k), NOTE, k)

    def test_reconciled_revenue_has_no_mark(self):
        self.assertEqual(self.metrics(TQ.company())["partial"], {})        # MELI: итоговая строка выбрана и сошлась

    def test_not_reconciled_company_is_not_marked_in_cells_only_in_the_file_line(self):
        res = TQ.build(TQ.company(gp=None, cost=[1000] * 7))
        self.assertEqual(self.metrics(TQ.company(gp=None, cost=[1000] * 7))["partial"], {})
        self.assertEqual(res["revenue_reconciliation"]["status"], TQ.Q.REV_NOT_RECONCILED)


if __name__ == "__main__":
    unittest.main()
