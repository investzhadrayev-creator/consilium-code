"""(#1556 п.4-6) Пометки basis_mismatch / basis_unverified в карточке core2_cards. БЕЗ сети, синтетические файлы.

Свойство (п.5): любое число карточки и сводки, посчитанное хотя бы из одной помеченной ячейки, выходит с пометкой. Список показателей
и их входов берётся из кода (core2_cards.FLAG_INPUTS / FLAG_DEPS / COND_INPUTS), а не пишется здесь руками; тест полноты падает, если в метриках
появилось число, которого нет в реестре. Пометка справочная: числа и итог отбора от неё не меняются.
"""
import os
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_report_pack as TR   # noqa: E402
import test_mixed_composition_1524 as TM   # noqa: E402

C = TR.RP.C
LAST, MISMATCH, RESTATED, mark = TM.LAST, TM.MISMATCH, TM.RESTATED, TM.mark
UNV = {"basis_unverified": True, "basis_unverified_reason": "состав периодов не проверен: нет сведений о первой подаче"}
NOTE_MX, NOTE_UN = C.MIXED_COMPOSITION, C.UNVERIFIED_BASIS
SP = {"ok_fwd": False, "ok_10y": False, "why_fwd": "тест", "why_10y": "тест"}
KINDS = (("mixed", MISMATCH, NOTE_MX), ("unverified", UNV, NOTE_UN))
WINDOW_IDX = {"L4": range(LAST - 3, LAST + 1), "P4": range(LAST - 7, LAST - 3), "L1": (LAST,), "Y1": (LAST - 4,), "Y2": (LAST - 8,)}
SPEC = {"eps_diluted": lambda i, pe: 2.0, "receivables": lambda i, pe: 300}
FLOW_FIELDS = ("revenue", "operating_income", "eps_diluted", "net_income", "ocf", "capex")


def met(t, marks=None, price=100.0):
    return C.metrics(TR.make_file(t, spec=SPEC, extra_cell=mark(marks or {})), price, "тест")


def world(own_marks=None, peer_marks=None):
    m = met("A", own_marks)
    pms = {p: met(p, (peer_marks or {}).get(p), price=60.0 + 40 * i) for i, p in enumerate(("P", "Q", "R"))}
    C.attach_peers(m, pms, {}, "тест")
    return m, pms


def closure(keys):
    """Ключи реестра, помеченные вместе с keys через FLAG_DEPS (транзитивно). Считается по данным реестра."""
    out = set(keys)
    changed = True
    while changed:
        changed = False
        for k, deps in C.FLAG_DEPS.items():
            if k not in out and any(d in out for d in deps):
                out.add(k)
                changed = True
    return out


def expected_flagged(field, idx):
    """Какие ключи реестра должны получить пометку, если помечена ячейка (поле, квартал idx): берётся из FLAG_INPUTS."""
    direct = {k for k, parts in C.FLAG_INPUTS.items() if any(field in fs and idx in WINDOW_IDX[w] for w, fs in parts)}
    return closure(direct)


class TestPropertyEveryRegisteredNumberCarriesTheMark(unittest.TestCase):
    def test_property_flag_maps_equal_the_registry_for_every_cell_and_both_kinds(self):
        checked = 0
        for field in FLOW_FIELDS:
            for idx in (LAST, LAST - 1, LAST - 4, LAST - 6, LAST - 8, LAST - 12):
                for dname, extra, label in KINDS:
                    m = met("A", {idx: {field: extra}})
                    want = expected_flagged(field, idx)
                    self.assertEqual(set(m[dname]), want, (field, idx, dname))
                    self.assertTrue(all(v == label for v in m[dname].values()))
                    other = "unverified" if dname == "mixed" else "mixed"
                    self.assertEqual(m[other], {}, (field, idx, other))          # виды пометок не путаются
                    checked += len(want)
        self.assertGreater(checked, 100)

    def test_property_behavioural_oracle_every_number_that_changes_with_a_cell_is_marked_for_that_cell(self):
        """Не опирается на реестр: меняем ЗНАЧЕНИЕ ячейки и смотрим, какие числа метрик изменились; каждое такое число обязано быть помечено,
        когда помечена именно эта ячейка. Реестр FLAG_INPUTS / FLAG_DEPS проверяется против реального вычисления."""
        def build(marks):
            return C.metrics(TR.make_file("A", spec=SPEC, extra_cell=mark(marks)), 100.0, "тест", 16.0)
        base = build({})
        changed_total = 0
        for field in FLOW_FIELDS:
            for idx in (LAST, LAST - 4, LAST - 8, LAST - 2, LAST - 6):
                orig = base["quarters"][idx]["fields"][field]["value"]
                changed = set()
                for factor in (1.37, -5.0):          # второй множитель меняет знак: переключает «в ядре» и условия
                    pert = build({idx: {field: {"value": orig * factor}}})
                    changed |= {k for k, v in base.items() if k in pert and isinstance(v, (int, float)) and v != pert[k] and k not in C.FLAG_UNPRINTED}
                changed -= {"quarters", "file"}
                for dname, extra, _label in KINDS:
                    got = build({idx: {field: extra}})
                    self.assertEqual(sorted(changed - set(got[dname])), [], (field, idx, dname))
                changed_total += len(changed)
        self.assertGreater(changed_total, 30)

    def test_every_registry_key_is_reachable_by_some_cell_so_none_is_dead(self):
        for k in list(C.FLAG_INPUTS) + list(C.FLAG_DEPS):
            hit = any(k in expected_flagged(f, i) for f in FLOW_FIELDS for i in range(LAST - 9, LAST + 1))
            self.assertTrue(hit, k)

    def test_completeness_every_numeric_metric_is_in_the_registry_or_is_declared_not_a_flow_number(self):
        m = met("A")
        known = set(C.FLAG_INPUTS) | set(C.FLAG_DEPS) | set(C.FLAG_NOT_FLOW) | set(C.FLAG_UNPRINTED) | {"price", "last_q", "core", "loss", "ni_to_oi", "shares_q"}
        nums = {k for k, v in m.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and v is not None}
        self.assertEqual(sorted(nums - known), [], "число метрик без записи в реестре пометок: добавить в FLAG_INPUTS / FLAG_DEPS / FLAG_NOT_FLOW")
        for k in C.FLAG_NOT_FLOW:
            self.assertNotIn(k, C.FLAG_INPUTS)

    def test_clean_file_has_no_mark_of_either_kind(self):
        m = met("A")
        self.assertEqual((m["mixed"], m["unverified"]), ({}, {}))

    def test_unverified_cells_change_neither_numbers_nor_selection(self):
        clean, _ = world()
        marked, _ = world({i: {f: UNV} for i in range(LAST - 7, LAST + 1) for f in FLOW_FIELDS})
        for k in list(C.FLAG_INPUTS) + list(C.FLAG_DEPS):
            self.assertEqual(marked.get(k), clean.get(k), k)
        self.assertEqual(marked["selection"], clean["selection"])

    def test_peers_marks_reach_own_and_peer_multiples_for_both_kinds(self):
        for dname, extra, label in KINDS:
            m, _ = world(None, {"P": {LAST: {"eps_diluted": extra, "operating_income": extra}}})
            for k in ("peer_pe", "peer_mult", "peer_cap_oi", "peer_ev_oi", "disc_peer", "cheaper_than_all", "peer_margin", "proj_peer"):
                self.assertEqual(m[dname].get(k), label, (dname, k))
            for k in ("own_mult", "proj_own", "pe_ttm", "peer_growth"):
                self.assertNotIn(k, m[dname], (dname, k))

    def test_a_peer_outside_the_sample_does_not_mark_the_peer_median(self):
        m, pms = world(None, {"P": {LAST: {"eps_diluted": UNV}}})
        pms["P"]["pe_ttm"] = None
        C.attach_peers(m, pms, {}, "тест")
        self.assertNotIn("peer_pe", m["unverified"])


class TestRenderedSurfaces(unittest.TestCase):
    """Каждая поверхность вывода: пометка стоит рядом с числом, отказанное число без пометки, чистый файл без пометки."""

    def render(self, own_marks=None, peer_marks=None):
        m, pms = world(own_marks, peer_marks)
        return m, pms, C.card(m, "2026-12-30", pms, SP), C.summary([m], "2026-12-30", "2026-12-30", SP, [])

    def line(self, text, start):
        return next(l for l in text.splitlines() if l.startswith(start))

    def test_clean_card_and_summary_have_no_mark_text_of_either_kind(self):
        _, _, card, summ = self.render()
        for t in (NOTE_MX, NOTE_UN):
            self.assertNotIn(t, card)
        self.assertNotIn("⚑ " + NOTE_UN, summ)
        self.assertNotIn(" ⚑ /", summ)

    def test_unverified_eps_and_net_income_mark_pe_profit_condition_and_implied_line(self):
        m, pms, card, summ = self.render({LAST: {"eps_diluted": UNV, "net_income": UNV}})
        self.assertIn(NOTE_UN, C.fw(m, "pe_ttm"))
        self.assertIn(NOTE_UN, self.line(card, "| **A**"))                                       # цена ÷ прибыль в таблице 2
        self.assertIn(NOTE_UN, self.line(card, "- прибыльная"))                                   # условие «прибыльна»: вход помечен
        self.assertIn(NOTE_UN, self.line(card, "- Цена ÷ прибыль за 4 квартала"))
        self.assertIn(NOTE_UN, self.line(summ, "| A |"))
        self.assertIn("да ⚑", self.line(summ, "| A |"))                                           # (а) в сводке
        self.assertEqual(m["core_state"], "да")                                                   # итог условия не изменился

    def test_unverified_ocf_and_capex_mark_free_cash_everywhere_it_is_printed(self):
        for extra_field in ("ocf", "capex"):
            m, pms, card, summ = self.render({LAST - 1: {extra_field: UNV}})
            self.assertIn(NOTE_UN, self.line(card, "- свободные деньги за 4 квартала больше нуля"))      # условие (г)
            self.assertIn(NOTE_UN, self.line(card, "- Свободные деньги и чистая прибыль") if False else next(l for l in card.splitlines() if l.startswith("- Свободные деньги за 4 квартала") and "чистой прибыли (" in l))
            self.assertIn(NOTE_UN, next(l for l in card.splitlines() if l.startswith("- Свободные деньги за 4 квартала — ")))
            self.assertIn(NOTE_UN, next(l for l in card.splitlines() if l.startswith("- Свободные деньги — ")))      # свободные деньги к прибыли
            self.assertEqual(self.line(summ, "| A |").count(NOTE_UN), 1)                              # колонка «свободные деньги»; остальное чистое
            self.assertIn("да ⚑", self.line(summ, "| A |"))

    def test_mismatch_kind_reaches_net_income_eps_ocf_capex_too(self):
        for field in ("net_income", "eps_diluted", "ocf", "capex"):
            m, _, card, summ = self.render({LAST: {field: MISMATCH}})
            self.assertIn(NOTE_MX, card, field)
            self.assertIn(" ⚑", self.line(summ, "| A |"), field)

    def test_quarter_table_row_of_a_marked_quarter_carries_the_mark_and_neighbours_do_not(self):
        _, _, card, _ = self.render({LAST: {"eps_diluted": UNV}})
        rows = [l for l in card.splitlines() if l.startswith("| 20") and l.count("|") == 10]
        self.assertIn(NOTE_UN, rows[-1])
        self.assertTrue(all(NOTE_UN not in r for r in rows[:-1]))

    def test_peer_row_and_peer_median_carry_the_mark_for_pe(self):
        m, pms, card, _ = self.render(None, {"P": {LAST: {"eps_diluted": UNV}}})
        self.assertIn(NOTE_UN, self.line(card, "| P |"))
        self.assertNotIn(NOTE_UN, self.line(card, "| Q |"))
        self.assertIn(NOTE_UN, self.line(card, "| медиана конкурентов"))

    def test_unverified_own_operating_income_marks_projection_own_and_peer_columns(self):
        m, pms, card, _ = self.render({LAST: {"operating_income": UNV}})
        for k in ("proj_oi2", "proj_own", "proj_peer", "own_mult", "disc_peer", "cheaper_than_all"):
            self.assertEqual(m["unverified"].get(k), NOTE_UN, k)
        proj = card.split("Операционная прибыль через 2 года", 1)[1].split("\n")[2:5]
        self.assertTrue(all(r.count(NOTE_UN) == 5 for r in proj), proj)

    def test_notes_derived_from_marked_inputs_carry_the_mark(self):
        m = met("A", {i: {"ocf": UNV} for i in range(LAST - 3, LAST + 1)} | {LAST: {"ocf": UNV}})
        m2 = C.metrics(TR.make_file("A", spec=dict(SPEC, ocf=lambda i, pe: 10), extra_cell=mark({LAST: {"ocf": UNV}})), 100.0, "тест")
        weak = [n for n in m2["notes"] if n.startswith("прибыль слабо подтверждена деньгами")]
        self.assertEqual(len(weak), 1)
        self.assertIn(NOTE_UN, weak[0])
        loss = C.metrics(TR.make_file("A", spec=dict(SPEC, net_income=lambda i, pe: -5), extra_cell=mark({LAST: {"net_income": UNV}})), 100.0, "тест")
        self.assertTrue(any(n.startswith("вне ядра: убыток") and NOTE_UN in n for n in loss["notes"]))
        self.assertIsNotNone(m)

    def test_negative_free_cash_and_weak_ratio_milestones_carry_the_mark(self):
        m = C.metrics(TR.make_file("A", spec=dict(SPEC, ocf=lambda i, pe: 10), extra_cell=mark({LAST: {"ocf": UNV}})), 100.0, "тест")
        self.assertLess(m["fcf_ttm"], 0)
        lines = C.milestones(m)
        self.assertIn(NOTE_UN, next(l for l in lines if l.startswith("Свободные деньги за 4 квартала — выйти выше нуля")))
        self.assertIn(NOTE_UN, next(l for l in lines if l.startswith("Свободные деньги — выйти выше")))

    def test_refused_number_gets_no_mark(self):
        m = met("A", {LAST: {"eps_diluted": UNV}})
        m["pe_ttm"] = None
        self.assertEqual(C.mx(m, "pe_ttm"), "")
        self.assertEqual(C.mx_any(m, "pe_ttm"), "")

    def test_every_printed_registry_key_is_routed_through_the_mark_function_when_rendering(self):
        """Свойство из кода: карточка и сводка запрашивают пометку для каждого ключа реестра, кроме объявленных непечатаемых."""
        asked = set()
        real = C.mark_text

        def spy(m, keys, need_all=True):
            asked.update(keys)
            return real(m, keys, need_all)
        own = {i: {f: UNV} for i in range(LAST - 8, LAST + 1) for f in FLOW_FIELDS}
        sp_ok = {"ok_fwd": True, "ok_10y": True, "fwd": 18.0, "ten": 16.0, "source": "тест", "why_fwd": "", "why_10y": ""}
        pms = {p: met(p, {LAST: {"eps_diluted": UNV}} if p == "P" else None, price=60.0 + 40 * i) for i, p in enumerate(("P", "Q", "R"))}
        with mock.patch.object(C, "mark_text", spy):
            m = C.metrics(TR.make_file("A", spec=dict(SPEC, net_income=lambda i, pe: 50), extra_cell=mark(own)), 100.0, "тест", 16.0)
            C.metrics(TR.make_file("A", spec=dict(SPEC, net_income=lambda i, pe: -5), extra_cell=mark(own)), 100.0, "тест")     # убыток: заметка «вне ядра»
            C.attach_peers(m, pms, {}, "тест")
            C.card(m, "2026-12-30", pms, sp_ok)
            C.summary([m], "2026-12-30", "2026-12-30", sp_ok, [])
        not_printed = {"pe_run", "eps_run", "capex_to_ocf", "fcf_to_cap", "opm_q", "cap_oi_run", "eps_growth", "dso_prev", "eps_ttm_prev", "cash_weak"}
        must = (set(C.FLAG_INPUTS) | set(C.FLAG_DEPS)) - not_printed - {"oi_ttm"}     # oi_ttm печатается только как проекция proj_oi2 (тот же вход)
        self.assertEqual(sorted(must - asked), [], "печатаемый показатель без вызова функции пометки")
        for k in not_printed:
            self.assertIn(k, set(C.FLAG_INPUTS) | set(C.FLAG_DEPS))


class TestYearOnYearBases1556(unittest.TestCase):
    """(п.6) Квартал на первой базе (basis_mismatch) против квартала год назад на другой базе -- с пометкой; число не меняется."""

    def yoy(self, marks):
        m = met("A", marks)
        return m, m["mixed"].get("rev_yoy")

    def test_first_base_quarter_against_a_differently_based_year_ago_quarter_is_marked_and_same_base_is_not(self):
        base = met("A")["rev_yoy"]
        for name, marks, flagged in (
                ("first vs plain", {LAST: {"revenue": MISMATCH}}, True),
                ("plain vs first", {LAST - 4: {"revenue": MISMATCH}}, True),
                ("first vs restated", {LAST: {"revenue": MISMATCH}, LAST - 4: {"revenue": RESTATED}}, True),
                ("restated vs first", {LAST: {"revenue": RESTATED}, LAST - 4: {"revenue": MISMATCH}}, True),
                ("first vs first", {LAST: {"revenue": MISMATCH}, LAST - 4: {"revenue": MISMATCH}}, False),
                ("restated vs restated", {LAST: {"revenue": RESTATED}, LAST - 4: {"revenue": RESTATED}}, False)):
            with self.subTest(name):
                m, got = self.yoy(marks)
                self.assertEqual(got, NOTE_MX if flagged else None)
                self.assertEqual(m["rev_yoy"], base)                       # число то же

    def test_unverified_quarter_in_the_pair_is_marked_with_its_own_kind(self):
        m = met("A", {LAST - 4: {"revenue": UNV}})
        self.assertEqual((m["unverified"].get("rev_yoy"), m["unverified"].get("rev_yoy_prev")), (NOTE_UN, NOTE_UN))
        self.assertNotIn("rev_yoy", m["mixed"])

    def test_rendered_yoy_in_card_and_summary_carries_the_mark(self):
        m, pms = world({LAST: {"revenue": MISMATCH}})
        self.assertIn(NOTE_MX, C.fw(m, "rev_yoy", 1, True, True))
        self.assertIn(NOTE_MX, C.summary([m], "x", "x", SP, []))

    def test_pair_mixed_on_refused_cells_is_false(self):
        a = {"fields": {"revenue": {"refusal": {"reason": "x"}}}}
        b = {"fields": {"revenue": {"value": 1, "unit": "USD", "basis_mismatch": True}}}
        self.assertFalse(C.pair_mixed(a, b, "revenue"))


if __name__ == "__main__":
    unittest.main()
