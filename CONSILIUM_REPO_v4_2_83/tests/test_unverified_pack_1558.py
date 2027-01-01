"""(#1558) Пометка «состав периодов не проверен» (basis_unverified) в таблицах пакета tools/report_pack.py. БЕЗ сети, синтетические файлы.

Свойство: любое число пакета, посчитанное хотя бы из одной помеченной ячейки, выходит с пометкой UNVERIFIED_BASIS (текст из core2_cards).
Список чисел берётся из самого пакета (обход JSON), а не пишется руками: поведенческий оракул меняет значение одной ячейки, и каждая
ячейка пакета, чьё число изменилось, обязана нести пометку, когда помечена именно эта ячейка. Пометка не меняет числа.
Если у числа обе пометки (mixed и unverified) -- печатаются обе.
"""
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_report_pack as TR   # noqa: E402
import test_mixed_composition_1524 as TM   # noqa: E402

RP, C = TR.RP, TR.RP.C
LAST, MISMATCH, mark = TM.LAST, TM.MISMATCH, TM.mark
UNV = {"basis_unverified": True, "basis_unverified_reason": "состав периодов не проверен: нет сведений о первой подаче"}
NOTE_UN, NOTE_MX = C.UNVERIFIED_BASIS, C.MIXED_COMPOSITION
FLOW = ("revenue", "operating_income", "eps_diluted", "net_income", "ocf", "capex")
BASE_SPEC = dict(TR.default_spec(), eps_diluted=lambda i, pe: 2.0)
PRICES = {"X": 100.0, "P": 60.0, "Q": 90.0}


def build(changes=None, marks=None, extra=()):
    """Пакет для X с конкурентами P и Q. changes = {(тикер, индекс квартала, поле): множитель значения}; marks = {(тикер, индекс, поле): ключи ячейки}."""
    changes, marks = changes or {}, marks or {}
    with tempfile.TemporaryDirectory() as tmp:
        w = TR.World(tmp)
        for t in ("X", "P", "Q"):
            spec = dict(BASE_SPEC)
            for (tk, i0, f), k in changes.items():
                if tk == t:
                    spec[f] = (lambda base, i0, k: (lambda i, pe: base(i, pe) * (k if i == i0 else 1)))(BASE_SPEC[f], i0, k)
            mk = {}
            for (tk, i0, f), cell in marks.items():
                if tk == t:
                    mk.setdefault(i0, {})[f] = cell
            w.company(t, spec=spec, extra_cell=mark(mk))
            w.prices(t)
        w.peers_layer({"X": ["P", "Q"]})
        rc, pack, md, err = w.run("X", prices=PRICES, extra=extra)
        assert rc == 0, err
        return pack, md


def numbers(node, path=""):
    """Все числа-ячейки таблиц пакета: {путь: ячейка}. Обход самого JSON, а не список в тесте."""
    out = {}
    if isinstance(node, dict):
        if isinstance(node.get("value"), (int, float)) and not isinstance(node.get("value"), bool) and "refusal" not in node:
            out[path] = node
        for k, v in node.items():
            if k != "refusal":
                out.update(numbers(v, "%s.%s" % (path, k) if path else k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out.update(numbers(v, "%s[%d]" % (path, i)))
    return out


def tables(pack):
    return {k: v for k, v in pack.items() if k.startswith("table")}


class TestPackProperty(unittest.TestCase):
    def check_cell(self, ticker, idx, field, kind_cell=UNV, key="unverified"):
        base = numbers(tables(build()[0]))
        changed = numbers(tables(build({(ticker, idx, field): 1.37})[0]))
        marked = numbers(tables(build({(ticker, idx, field): 1.37}, {(ticker, idx, field): kind_cell})[0]))
        moved = [p for p in changed if p in base and changed[p]["value"] != base[p]["value"]]
        if idx >= LAST - 3:       # ячейка последних 4 кварталов обязана сдвинуть хоть одно число пакета, иначе проверка пуста
            self.assertTrue(moved, "изменение ячейки %s не сдвинуло ни одного числа пакета: проверка ничего не проверила" % ((ticker, idx, field),))
        for p in moved:
            self.assertTrue(marked[p].get(key), "%s: число %s посчитано из помеченной ячейки %s, но вышло без пометки" % (p, marked[p]["value"], (ticker, idx, field)))
        self.assertEqual({p: c["value"] for p, c in changed.items()}, {p: c["value"] for p, c in marked.items()}, "пометка не должна менять числа")
        return moved

    def test_every_number_from_a_marked_cell_of_the_company_carries_the_note(self):
        for field in FLOW:
            moved = []
            for idx in list(range(LAST - 8, LAST + 1)) + [3, 10, 17]:
                moved += self.check_cell("X", idx, field)
            self.assertTrue(moved, field)

    def test_every_number_from_a_basis_mismatch_cell_of_the_company_carries_the_mixed_note(self):
        """(#1564) Второй вид пометки: число пакета, посчитанное хотя бы из одной ячейки с basis_mismatch, выходит с mixed.
        Ячейка с basis_mismatch меняет и ЗНАЧЕНИЕ пометкой не затрагивая (mixed_value -- след, не подстановка)."""
        for field in FLOW:
            moved = []
            for idx in list(range(LAST - 8, LAST + 1)) + [3, 10, 17]:
                moved += self.check_cell("X", idx, field, MISMATCH, "mixed")
            self.assertTrue(moved, field)

    def test_every_number_from_a_marked_cell_of_a_peer_carries_the_note(self):
        for field in ("revenue", "operating_income", "eps_diluted"):       # чистая прибыль конкурента в его строке не участвует (P/E по прибыли на акцию)
            for idx in (LAST, LAST - 2, LAST - 4):
                moved = self.check_cell("P", idx, field)
                self.assertTrue(all(".rows[1]" in p for p in moved), moved)       # число конкурента лежит только в его строке


def rows3(pack):
    return {r["metric"]: r for r in pack["table3_last4_vs_prev4"]["rows"]}


class TestSurfaces(unittest.TestCase):
    """Каждая поверхность пакета отдельно: помечена ячейка -- помечены её таблица, строка и текст рядом с числом."""

    def test_sums_years_eight_quarters_and_four_against_four(self):
        pack, md = build(marks={("X", LAST, "revenue"): UNV, ("X", LAST, "ocf"): UNV, ("X", LAST, "capex"): UNV})
        t1 = pack["table1_fiscal_years"]["rows"][-1]["cells"]
        self.assertEqual([k for k in ("revenue", "operating_income", "net_income", "ocf", "capex", "fcf") if t1[k].get("unverified")],
                         ["revenue", "ocf", "capex", "fcf"])                                       # годы: только помеченные поля и свободные деньги
        r8 = pack["table2_quarters"]["rows"][-1]
        self.assertEqual((r8["revenue"].get("unverified"), r8["margin"].get("unverified"), r8["operating_income"].get("unverified")), (NOTE_UN, NOTE_UN, None))
        r3 = rows3(pack)
        self.assertEqual(r3["Выручка за 4 квартала и её рост"]["last4"]["unverified"], NOTE_UN)
        self.assertEqual(r3["Выручка за 4 квартала и её рост"]["change"]["unverified"], NOTE_UN)        # рост: последние 4 против предыдущих
        self.assertNotIn("unverified", r3["Выручка за 4 квартала и её рост"]["prev4"])
        self.assertEqual(r3["Свободные деньги ÷ чистая прибыль"]["last4"]["unverified"], NOTE_UN)
        self.assertEqual(r3["Операционная маржа за 4 квартала"]["change"]["unverified"], NOTE_UN)
        self.assertIn(NOTE_UN, md)
        clean, md0 = build()
        self.assertNotIn(NOTE_UN, md0)
        self.assertFalse([p for p, c in numbers(tables(clean)).items() if c.get("unverified")])

    def test_growth_against_the_year_ago_quarter_is_marked_by_either_side(self):
        for idx in (LAST, LAST - 4):
            pack, _ = build(marks={("X", idx, "revenue"): UNV})
            self.assertEqual(pack["table2_quarters"]["rows"][-1]["yoy"].get("unverified"), NOTE_UN, idx)

    def test_peers_own_multiple_both_ways_and_median(self):
        pack, md = build(marks={("X", LAST, "net_income"): UNV})
        t5 = pack["table5_own_multiple"]
        self.assertEqual((t5["today"].get("unverified"), t5["series"]["all"]["median"].get("unverified")), (NOTE_UN, NOTE_UN))
        self.assertIn(NOTE_UN, md.split("## 5.", 1)[1])
        pack, _ = build(marks={("X", LAST, "eps_diluted"): UNV})
        t5 = pack["table5_own_multiple"]
        self.assertEqual(t5["pe_two_ways"]["by_eps"].get("unverified"), NOTE_UN)
        self.assertEqual(t5["pe_two_ways"]["diff"].get("unverified"), NOTE_UN)                   # расхождение двух способов
        self.assertNotIn("unverified", t5["pe_two_ways"]["by_shares"])
        self.assertEqual(pack["table4_peers"]["rows"][0]["pe"].get("unverified"), NOTE_UN)
        pack, _ = build(marks={("X", LAST, "operating_income"): UNV})
        own = pack["table4_peers"]["rows"][0]
        self.assertTrue(own["own"])
        self.assertEqual((own["ev_oi"].get("unverified"), own["margin_4q"].get("unverified")), (NOTE_UN, NOTE_UN))

    def test_a_number_with_both_marks_prints_both(self):
        both = dict(MISMATCH, **UNV)
        pack, md = build(marks={("X", LAST, "revenue"): both})
        cell = pack["table2_quarters"]["rows"][-1]["margin"]
        self.assertEqual((cell.get("mixed"), cell.get("unverified")), (NOTE_MX, NOTE_UN))         # (#1564) квартал на первой базе несёт mixed, как в карточке
        cell = rows3(pack)["Выручка за 4 квартала и её рост"]["last4"]
        self.assertEqual((cell.get("mixed"), cell.get("unverified")), (NOTE_MX, NOTE_UN))
        line = next(l for l in md.splitlines() if l.startswith("| Выручка за 4 квартала и её рост"))
        self.assertIn("⚑ " + NOTE_MX + " ⚑ " + NOTE_UN, line)
        self.assertEqual(RP.show(RP.ok(1.0, [], mixed=NOTE_MX, unverified=NOTE_UN), RP.f_ratio), "1.00 ⚑ %s ⚑ %s" % (NOTE_MX, NOTE_UN))
        self.assertEqual(RP.show(RP.ok(1.0, [], unverified=NOTE_UN), RP.f_ratio), "1.00 ⚑ " + NOTE_UN)

    def test_transfer_helpers_carry_each_kind_separately(self):
        a, b = RP.ok(10.0, [], unverified=NOTE_UN), RP.ok(5.0, [], mixed=NOTE_MX)
        r = RP.ratio(a, RP.ok(5.0, []), "a", "b")
        self.assertEqual((r.get("unverified"), r.get("mixed")), (NOTE_UN, None))
        r = RP.ratio(a, b, "a", "b")
        self.assertEqual((r.get("unverified"), r.get("mixed")), (NOTE_UN, NOTE_MX))
        self.assertEqual(RP.fcf_cell(a, b).get("unverified"), NOTE_UN)
        self.assertNotIn("unverified", RP.fcf_cell(b, b))

    def test_own_margin_without_oneoff_roic_and_no_debt_multiple(self):
        cell = RP.margin_ex_oneoff_cell([{"period_end": "2026-03-31"}], [], ["2026-03-31"], RP.ok(10.0, [], unverified=NOTE_UN), RP.ok(100.0, []))
        self.assertEqual(cell["unverified"], NOTE_UN)
        cell = RP.margin_ex_oneoff_cell([{"period_end": "2026-03-31"}], [], ["2026-03-31"], RP.ok(10.0, []), RP.ok(100.0, [], unverified=NOTE_UN))
        self.assertEqual(cell["unverified"], NOTE_UN)
        self.assertNotIn("unverified", RP.margin_ex_oneoff_cell([{"period_end": "2026-03-31"}], [], ["2026-03-31"], RP.ok(10.0, []), RP.ok(100.0, [])))
        j = TR.make_file("A", spec={"equity": lambda i, pe: 1e9})
        qs = j["quarters"]
        pre, post = RP.roic_cells(qs, RP.ok(1e8, [], unverified=NOTE_UN), 0.2, "тест")
        self.assertEqual((pre.get("unverified"), post.get("unverified")), (NOTE_UN, NOTE_UN))
        m = {"cap": 1e9, "oi_ttm": 1e8, "why": {}, "sources": {"cap": [], "oi_ttm": []}}
        self.assertNotIn("unverified", RP.no_debt_multiple(m, qs))
        self.assertEqual(RP.no_debt_multiple(dict(m, unverified={"oi_ttm": NOTE_UN}), qs)["unverified"], NOTE_UN)
        ex = RP.mixed_note(RP.ok(1.0, [], unverified=NOTE_UN), RP.ok(1.0, [], mixed=NOTE_MX))
        self.assertEqual(ex, {"mixed": NOTE_MX, "unverified": NOTE_UN})


class TestOneoffRows(TR.Base):
    def test_table2_without_oneoff_rows_keep_the_mark(self):
        oneoff = os.path.join(self._t.name, "oneoff.json")
        with open(oneoff, "w", encoding="utf-8") as fh:
            json.dump({"ticker": "X", "covered_quarters": [TR.quarter_ends()[-1]], "items": []}, fh)
        self.w.company("X", extra_cell=mark({LAST: {"operating_income": UNV}}))
        self.w.prices("X")
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run(extra=["--oneoff", oneoff])
        self.assertEqual(rc, 0, err)
        row = pack["table2_quarters"]["rows"][-1]
        self.assertEqual((row["oi_ex_oneoff"].get("unverified"), row["margin_ex_oneoff"].get("unverified")), (NOTE_UN, NOTE_UN))


if __name__ == "__main__":
    unittest.main()
