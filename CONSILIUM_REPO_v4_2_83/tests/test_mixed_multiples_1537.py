"""(#1537) Пометка «кварталы в разном составе компании» доезжает от oi_ttm до «дёшево / дорого». БЕЗ сети, синтетические файлы.

Свойство: всё, что считается из операционной прибыли за 4 квартала (cap_oi, ev_oi, собственный и конкурентный множитель, разница, «дешевле каждого»,
проекция на 2 года) и медианы конкурентов несут пометку, если помечен хоть один участник; числа и отбор от пометки не меняются.
report_pack: ratio() и производные строки (свободные деньги к прибыли, отдача на капитал, маржа без разовых, собственный множитель) переносят пометку.
"""
import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_report_pack as TR   # noqa: E402
import test_mixed_composition_1524 as TM   # noqa: E402

RP, C = TR.RP, TR.RP.C
NOTE = C.MIXED_COMPOSITION
LAST, MISMATCH, RESTATED, mark = TM.LAST, TM.MISMATCH, TM.RESTATED, TM.mark
SP = {"ok_fwd": False, "ok_10y": False, "why_fwd": "тест", "why_10y": "тест"}


def met(t, marks=None, price=100.0):
    return C.metrics(TR.make_file(t, extra_cell=mark(marks or {})), price, "тест")


def world(own_marks=None, peer_marks=None):
    """-> (компания, {тикер: метрики}) с тремя конкурентами; peer_marks = {тикер: marks}."""
    m = met("A", own_marks)
    pms = {p: met(p, (peer_marks or {}).get(p), price=60.0 + 40 * i) for i, p in enumerate(("P", "Q", "R"))}
    C.attach_peers(m, pms, {}, "тест")
    return m, pms


OI = {LAST: {"operating_income": MISMATCH}}


class TestOwnOiMarked(unittest.TestCase):
    def test_own_oi_mismatch_marks_every_number_built_from_oi_ttm(self):
        m, _ = world(OI)
        for k in ("cap_oi", "ev_oi", "oi_ttm", "own_mult", "disc_peer", "cheaper_than_all", "proj_oi2", "proj_own", "proj_peer"):
            self.assertEqual(m["mixed"].get(k), NOTE, k)
        for k in ("peer_mult", "peer_cap_oi", "peer_ev_oi", "peer_growth", "peer_margin"):
            self.assertNotIn(k, m["mixed"], k)           # конкуренты чистые

    def test_rendered_card_and_summary_carry_the_note_and_numbers_and_selection_are_unchanged(self):
        clean, _ = world()
        m, pms = world(OI)
        for k in ("cap_oi", "ev_oi", "own_mult", "peer_mult", "disc_peer", "cheaper_than_all", "oi_ttm"):
            self.assertEqual(m.get(k), clean.get(k), k)
        self.assertEqual(m["selection"], clean["selection"])
        card, clean_card = C.card(m, "2026-12-30", pms, SP), C.card(clean, "2026-12-30", pms, SP)
        self.assertNotIn(NOTE, clean_card)
        self.assertIn(NOTE, C.fw(m, "cap_oi"))
        self.assertIn(NOTE, C.fw(m, "ev_oi"))
        own_row = next(l for l in card.splitlines() if l.startswith("| **A**"))
        self.assertEqual(own_row.count(NOTE), 3)         # маржа за 4 кв. (из той же операционной прибыли), cap_oi и ev_oi; рост чистый
        cond = next(l for l in card.splitlines() if l.startswith("- показатель цены минимум"))
        self.assertEqual(cond.count(NOTE), 2)             # разница и свой множитель; медиана конкурентов чистая
        proj = card.split("Операционная прибыль через 2 года", 1)[1].split("\n")[2:5]
        self.assertTrue(all(NOTE in r for r in proj), proj)
        summ = C.summary([m], "2026-12-30", "2026-12-30", SP, [])
        row = next(l for l in summ.splitlines() if l.startswith("| A |"))
        self.assertGreaterEqual(row.count(NOTE), 4)       # множитель, медиана, разница, «дешевле каждого»

    def test_clean_company_and_clean_peers_have_no_note_anywhere(self):
        m, pms = world()
        self.assertNotIn(NOTE, C.card(m, "2026-12-30", pms, SP))
        self.assertNotIn(NOTE, C.summary([m], "2026-12-30", "2026-12-30", SP, []))

    def test_restated_only_in_some_quarters_also_marks_oi(self):
        m, _ = world({LAST: {"operating_income": RESTATED}})
        self.assertEqual(m["mixed"].get("ev_oi"), NOTE)


class TestPeerMediansMarked(unittest.TestCase):
    def test_a_marked_peer_marks_the_medians_it_contributes_to_and_its_own_row(self):
        m, pms = world(None, {"P": OI})
        for k in ("peer_mult", "peer_cap_oi", "peer_ev_oi", "disc_peer", "cheaper_than_all", "proj_peer"):
            self.assertEqual(m["mixed"].get(k), NOTE, k)
        self.assertEqual(m["mixed"].get("peer_margin"), NOTE)      # маржа конкурента тоже считается из его операционной прибыли
        for k in ("own_mult", "peer_growth", "proj_own", "proj_oi2"):
            self.assertNotIn(k, m["mixed"], k)
        card = C.card(m, "2026-12-30", pms, SP)
        self.assertEqual(next(l for l in card.splitlines() if l.startswith("| P |")).count(NOTE), 3)     # маржа, cap_oi, ev_oi
        cond = next(l for l in card.splitlines() if l.startswith("- показатель цены минимум"))
        self.assertEqual(cond.count(NOTE), 2)             # разница и медиана конкурентов; свой множитель чистый
        self.assertNotIn(NOTE, next(l for l in card.splitlines() if l.startswith("| Q |")))
        med = next(l for l in card.splitlines() if l.startswith("| медиана конкурентов"))
        self.assertEqual(med.count(NOTE), 3)              # peer_margin, peer_cap_oi и peer_ev_oi

    def test_peer_growth_and_margin_medians_marked_by_their_own_peer_flags(self):
        m, _ = world(None, {"Q": {LAST: {"revenue": MISMATCH}}})
        self.assertEqual((m["mixed"].get("peer_growth"), m["mixed"].get("peer_margin")), (NOTE, NOTE))   # (#1556 п.6) квартал на первой базе против квартала год назад на другой базе -- помечен; маржа за 4 кв. -- тоже
        m, _ = world(None, {"Q": {LAST: {"revenue": RESTATED}}})
        self.assertEqual(m["mixed"].get("peer_growth"), NOTE)

    def test_peer_dropped_from_the_sample_does_not_mark_the_median(self):
        m, pms = world(None, {"P": OI})
        pms["P"]["ev_oi"] = None          # P выпал из выборки (нет цены с учётом долга), Q и R остались
        C.attach_peers(m, pms, {}, "тест")
        self.assertEqual([d["ticker"] for d in m["peer_dropped"]], ["P"])
        for k in ("peer_mult", "peer_cap_oi", "peer_margin", "cheaper_than_all", "disc_peer"):
            self.assertNotIn(k, m["mixed"], k)

    def test_cheaper_than_all_is_marked_by_any_peer_even_if_its_number_is_not_the_median(self):
        m, _ = world(None, {"R": OI})
        self.assertEqual(m["mixed"].get("cheaper_than_all"), NOTE)


class TestReportPack1537(TM.Pack):
    def rows3(self, pack):
        return {r["metric"]: r for r in pack["table3_last4_vs_prev4"]["rows"]}

    def test_ratio_carries_the_note_from_either_part(self):
        a, b = RP.ok(10.0, []), RP.ok(5.0, [], mixed=NOTE)
        self.assertEqual(RP.ratio(a, b, "a", "b")["mixed"], NOTE)
        self.assertEqual(RP.ratio(b, a, "a", "b")["mixed"], NOTE)
        self.assertNotIn("mixed", RP.ratio(a, RP.ok(5.0, []), "a", "b"))

    def test_fcf_to_ni_capex_to_ocf_and_roic_are_marked_from_their_sums(self):
        pack, md = self.pack({LAST: {"ocf": MISMATCH}})
        rows = self.rows3(pack)
        self.assertEqual(rows["Свободные деньги ÷ чистая прибыль"]["last4"]["mixed"], NOTE)
        self.assertEqual(rows["Траты на стройку и оборудование ÷ деньги от работы"]["last4"]["mixed"], NOTE)
        self.assertNotIn("mixed", rows["Свободные деньги ÷ чистая прибыль"]["prev4"])
        pack, _ = self.pack({LAST: {"capex": MISMATCH}})
        self.assertEqual(self.rows3(pack)["Траты на стройку и оборудование ÷ деньги от работы"]["last4"]["mixed"], NOTE)     # через |capex|

    def test_roic_is_marked_from_operating_income(self):
        j = TR.make_file("A", spec={"equity": lambda i, pe: 1e9}, extra_cell=mark(OI))
        qs = j["quarters"]
        pre, post = RP.roic_cells(qs, RP.sum_cells(qs[-4:], "operating_income"), 0.2, "тест")
        self.assertEqual((pre.get("mixed"), post.get("mixed")), (NOTE, NOTE), (pre, post))
        j = TR.make_file("A", spec={"equity": lambda i, pe: 1e9})
        qs = j["quarters"]
        pre, post = RP.roic_cells(qs, RP.sum_cells(qs[-4:], "operating_income"), 0.2, "тест")
        self.assertNotIn("mixed", pre)

    def test_margin_ex_oneoff_is_marked_from_oi_and_revenue(self):
        cell = RP.margin_ex_oneoff_cell([{"period_end": "2026-03-31"}], [], ["2026-03-31"], RP.ok(10.0, [], mixed=NOTE), RP.ok(100.0, []))
        self.assertEqual(cell["mixed"], NOTE)
        cell = RP.margin_ex_oneoff_cell([{"period_end": "2026-03-31"}], [], ["2026-03-31"], RP.ok(10.0, []), RP.ok(100.0, []))
        self.assertNotIn("mixed", cell)

    def test_own_multiple_pe_is_marked_from_net_income_windows_and_series_stats(self):
        pack, md = self.pack({LAST: {"net_income": MISMATCH}})
        self.assertEqual(pack["table5_own_multiple"]["today"]["mixed"], NOTE)
        self.assertEqual(pack["table5_own_multiple"]["series"]["all"]["median"]["mixed"], NOTE)
        self.assertIn(NOTE, md.split("## 5.", 1)[1])
        row = next(l for l in md.split("## 5.", 1)[1].splitlines() if l.startswith("| весь ряд"))
        self.assertIn(NOTE, row.split("|")[3])             # колонка «Медиана»
        rc, pack2, _md2, err = self.basic(extra_cell=mark({LAST: {"net_income": MISMATCH}}), spec={"eps_diluted": lambda i, pe: 1.0})
        self.assertEqual(rc, 0, err)
        diff = pack2["table5_own_multiple"]["pe_two_ways"]["diff"]
        self.assertTrue("value" in diff, diff)
        self.assertEqual(diff.get("mixed"), NOTE)
        clean, md2 = self.pack({})
        self.assertNotIn("mixed", clean["table5_own_multiple"]["today"])
        self.assertNotIn(NOTE, md2.split("## 5.", 1)[1])

    def test_no_debt_multiple_is_marked_from_oi(self):
        qs = TR.make_file("A")["quarters"]
        m = {"cap": 1e9, "oi_ttm": 1e8, "why": {}, "sources": {"cap": [], "oi_ttm": []}}
        base = RP.no_debt_multiple(m, qs)
        self.assertTrue(RP.is_ok(base), base)
        self.assertNotIn("mixed", base)
        self.assertEqual(RP.no_debt_multiple(dict(m, mixed={"oi_ttm": NOTE}), qs)["mixed"], NOTE)

    def test_peer_table_ev_oi_is_marked_from_oi(self):
        pack, _ = self.pack({LAST: {"operating_income": MISMATCH}})
        own = pack["table4_peers"]["rows"][0]
        self.assertTrue(own["own"])
        self.assertEqual(own["ev_oi"].get("mixed"), NOTE)


if __name__ == "__main__":
    unittest.main()
