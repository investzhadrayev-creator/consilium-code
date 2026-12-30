"""Таблицы для глубокого отчёта (issue #1401): tools/report_pack.py.

Без сети, на синтетических файлах. Ожидаемые числа -- арифметика от значений, напечатанных в фикстуре ниже
(не вывод самого инструмента). Каждый тест защищает СВОЙСТВО (например «множитель не прыгает на сплите»), а не форму;
каждому пину соответствует мутация в tools/mutation_probe.py (серия rp-*).

Эталонная компания X (31 квартал, 2019-03-31 .. 2026-09-30, календарный год, fy = год):
  выручка 1000 + 10*i, операционная прибыль 300, чистая прибыль 200, деньги от работы 400, траты 100 (положительным числом),
  деньги 500, краткосрочные вложения 100, долг 300, акции 1000, first_filed = конец квартала + 30 дней.
  Чистая прибыль за 4 квартала = 800 -> при цене 100: капитализация 100 * 1000 = 100000, множитель 125.
"""
import contextlib
import datetime
import io
import json
import os
import statistics
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))

import report_pack as RP   # noqa: E402

AS_OF = "2026-12-28"
M = 1.0


class Refuse:
    def __init__(self, reason):
        self.reason = reason


def quarter_ends(last="2026-09-30"):
    out = []
    for y in range(2019, 2027):
        for m, d in ((3, 31), (6, 30), (9, 30), (12, 31)):
            s = "%d-%02d-%02d" % (y, m, d)
            if s <= last:
                out.append(s)
    return out


def iso_plus(s, days):
    return (datetime.date.fromisoformat(s) + datetime.timedelta(days=days)).isoformat()


def default_spec():
    return {"revenue": lambda i, pe: 1000 + 10 * i, "operating_income": lambda i, pe: 300, "net_income": lambda i, pe: 200,
            "ocf": lambda i, pe: 400, "capex": lambda i, pe: 100, "cash": lambda i, pe: 500, "short_term_investments": lambda i, pe: 100,
            "debt_total": lambda i, pe: 300, "shares_diluted": lambda i, pe: 1000}


def make_file(ticker, as_of=AS_OF, spec=None, ends=None, drop=(), unit="USD", first_filed_lag=30, extra_cell=None):
    """drop -- концы кварталов, строк которых в файле нет совсем. spec[поле](i, pe) -> число | Refuse | None (поля нет)."""
    sp = dict(default_spec())
    sp.update(spec or {})
    ends = ends or quarter_ends()
    qs = []
    base = sum(map(ord, ticker))
    for i, pe in enumerate(ends):
        if pe in drop:
            continue
        accn = "%010d-%02d-%06d" % (base, int(pe[2:4]), i)
        ff = iso_plus(pe, first_filed_lag)
        fields = {}
        for f, fn in sp.items():
            v = fn(i, pe)
            if v is None:
                continue
            if isinstance(v, Refuse):
                fields[f] = {"refusal": {"field": f, "quarter": pe, "reason": v.reason}}
                continue
            u = "shares" if f.startswith("shares") else ("USD/shares" if f.startswith("eps") else unit)
            fields[f] = {"value": v, "unit": u, "accn": accn, "accns": [accn], "filed": ff, "first_filed": ff, "first_accn": accn,
                         "period_end": pe, "method": "reported"}
        if extra_cell:
            extra_cell(fields, i, pe)
        qs.append({"period_start": iso_plus(pe, -89), "period_end": pe, "fy": int(pe[:4]), "fp": "Q%d" % ((int(pe[5:7]) - 1) // 3 + 1), "fields": fields})
    return {"ticker": ticker, "as_of": as_of, "quarters": qs}


def weekly_prices(path, price=lambda d: 100.0, start="2019-01-04", end=AS_OF, splits=None):
    """CSV как в Reports/prices_long: date,close,adjClose,splitFactor,divCash. splits = {дата: коэффициент}."""
    d = datetime.date.fromisoformat(start)
    stop = datetime.date.fromisoformat(end)
    lines = ["date,close,adjClose,splitFactor,divCash"]
    splits = dict(splits or {})
    while d <= stop:
        s = d.isoformat()
        lines.append("%s,%s,%s,%s,0.0" % (s, price(s), price(s), splits.pop(s, 1.0)))
        d += datetime.timedelta(days=7)
    for s, f in sorted(splits.items()):       # сплит в день, не попавший в недельную сетку, -- отдельной строкой
        lines.append("%s,%s,%s,%s,0.0" % (s, price(s), price(s), f))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join([lines[0]] + sorted(lines[1:], key=lambda r: r.split(",")[0])) + "\n")


class World:
    def __init__(self, tmp):
        self.tmp = tmp
        self.v2, self.v1, self.px, self.peers, self.out = (os.path.join(tmp, n) for n in ("v2", "v1", "prices", "peers", "out"))
        for p in (self.v2, self.v1, self.px, self.peers):
            os.makedirs(p)
        self.override = os.path.join(tmp, "override.csv")
        self.oneoff = os.path.join(tmp, "oneoff.json")

    def company(self, ticker, name=None, v1=False, **kw):
        j = make_file(ticker, **kw)
        with open(os.path.join(self.v1 if v1 else self.v2, name or "%s_%s.json" % (ticker, AS_OF)), "w", encoding="utf-8") as fh:
            json.dump(j, fh)
        return j

    def prices(self, ticker, **kw):
        weekly_prices(os.path.join(self.px, "%s.csv" % ticker), **kw)

    def peers_layer(self, mapping, date="2026-12-18"):
        comp = [{"ticker": t, "peers": [{"ticker": p, "source": {"label": "SIC"}} for p in ps]} for t, ps in mapping.items()]
        with open(os.path.join(self.peers, "PEERS_%s.json" % date), "w", encoding="utf-8") as fh:
            json.dump({"as_of": date, "companies": comp}, fh)

    def override_csv(self, rows):
        with open(self.override, "w", encoding="utf-8") as fh:
            fh.write("ticker,add,remove,set,missing\n" + "\n".join(rows) + "\n")

    def run(self, ticker="X", prices=None, source="тест: цены заданы вручную", extra=(), as_of=AS_OF):
        args = ["--ticker", ticker, "--as-of", as_of, "--out-dir", self.out, "--quarterly-dir", self.v2, "--quarterly-dir-v1", self.v1,
                "--prices-dir", self.px, "--peers-dir", self.peers, "--override", self.override, "--price-source", source]
        for t, v in (prices if prices is not None else {ticker: 100.0}).items():
            args += ["--price", "%s=%s" % (t, v)]
        args += list(extra)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = RP.main(args)
        pj = os.path.join(self.out, "%s_%s_pack.json" % (ticker, as_of))
        pack = json.load(open(pj, encoding="utf-8")) if os.path.exists(pj) else None
        md = open(pj[:-5] + ".md", encoding="utf-8").read() if pack else None
        return rc, pack, md, err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.w = World(self._t.name)

    def basic(self, **kw):
        self.w.company("X", **kw)
        self.w.prices("X")
        self.w.peers_layer({"X": []})
        return self.w.run()


def ok_(c):
    return isinstance(c, dict) and "value" in c and "refusal" not in c


# ====================================================================================== выбор файла
class TestFileSelection(Base):
    def put(self, name, marker, v1=False):
        j = make_file("X")
        j["marker"] = marker
        with open(os.path.join(self.w.v1 if v1 else self.w.v2, name), "w", encoding="utf-8") as fh:
            json.dump(j, fh)

    def test_newest_revision_wins_on_equal_date_and_numeric_not_text_order(self):
        for n, mk in (("X_2026-12-28.json", "base"), ("X_2026-12-28_r2.json", "r2"), ("X_2026-12-28_r3.json", "r3"), ("X_2026-12-28_r10.json", "r10"),
                      ("X_2026-12-28_r9.json", "r9")):
            self.put(n, mk)
        j, src, why = RP.pick_quarterly("X", AS_OF, self.w.v2, self.w.v1)
        self.assertEqual((j["marker"], why), ("r10", None), "_r10 старше _r9 по числу, а не по тексту; _r3 > _r2 > без суффикса")
        self.assertIn("X_2026-12-28_r10.json", src)

    def test_revision_order_r3_over_r2_over_plain(self):
        for n, mk in (("X_2026-12-28.json", "base"), ("X_2026-12-28_r2.json", "r2"), ("X_2026-12-28_r3.json", "r3")):
            self.put(n, mk)
        self.assertEqual(RP.pick_quarterly("X", AS_OF, self.w.v2, self.w.v1)[0]["marker"], "r3")

    def test_newer_date_beats_older_revision_but_a_file_after_as_of_is_never_taken(self):
        self.put("X_2026-12-19_r9.json", "old_r9")
        self.put("X_2026-12-28.json", "new_plain")
        self.put("X_2027-01-05_r3.json", "future")
        self.assertEqual(RP.pick_quarterly("X", AS_OF, self.w.v2, self.w.v1)[0]["marker"], "new_plain")

    def test_only_later_files_means_refusal_with_reason_not_a_substitution(self):
        self.put("X_2027-01-05.json", "future")
        j, src, why = RP.pick_quarterly("X", AS_OF, self.w.v2, self.w.v1)
        self.assertIsNone(j)
        self.assertIn("более поздние", why)

    def test_absent_in_v2_falls_back_to_v1_and_says_where_it_came_from(self):
        self.put("X_2026-12-19.json", "v1file", v1=True)
        j, src, why = RP.pick_quarterly("X", AS_OF, self.w.v2, self.w.v1)
        self.assertEqual(j["marker"], "v1file")
        self.assertIn("взято из quarterly_long", src)
        self.assertIn("в quarterly_long_v2 нет файла", src)

    def test_v2_is_preferred_over_v1_when_both_exist(self):
        self.put("X_2026-12-19.json", "v1file", v1=True)
        self.put("X_2026-12-19.json", "v2file")
        self.assertEqual(RP.pick_quarterly("X", AS_OF, self.w.v2, self.w.v1)[0]["marker"], "v2file")

    def test_a_file_of_another_ticker_inside_is_a_refusal(self):
        j = make_file("Y")
        with open(os.path.join(self.w.v2, "X_2026-12-28.json"), "w", encoding="utf-8") as fh:
            json.dump(j, fh)
        self.assertIsNone(RP.pick_quarterly("X", AS_OF, self.w.v2, self.w.v1)[0])


# ====================================================================================== пропуски и отказы в суммах
class TestGapsAndRefusalsInSums(Base):
    def test_a_missing_quarter_row_refuses_every_sum_over_it_and_is_never_zero_filled(self):
        rc, pack, md, err = self.basic(drop=("2026-03-31",))          # строки квартала нет совсем
        self.assertEqual(rc, 0)
        t3 = {r["metric"]: r for r in pack["table3_last4_vs_prev4"]["rows"]}
        rev = t3["Выручка за 4 квартала и её рост"]
        self.assertFalse(ok_(rev["last4"]), "последние 4 квартала содержат разрыв")
        self.assertIn("не подряд", rev["last4"]["refusal"])
        self.assertIn("между 2025-12-31 и 2026-06-30", rev["last4"]["refusal"], "в отказе названы кварталы по обе стороны разрыва")
        self.assertFalse(ok_(rev["change"]), "рост по суммам с разрывом не считается")
        y26 = [r for r in pack["table1_fiscal_years"]["rows"] if r["fy"] == 2026][0]
        self.assertFalse(ok_(y26["cells"]["revenue"]), "неполный год с пропуском: сумма не считается")
        y25 = [r for r in pack["table1_fiscal_years"]["rows"] if r["fy"] == 2025][0]
        self.assertTrue(ok_(y25["cells"]["revenue"]), "год без пропуска не страдает")

    def test_a_gap_before_the_previous_window_refuses_only_the_previous_window(self):
        rc, pack, md, err = self.basic(drop=("2025-03-31",))          # внутри предыдущих 4 кварталов
        rev = [r for r in pack["table3_last4_vs_prev4"]["rows"] if r["metric"].startswith("Выручка")][0]
        self.assertTrue(ok_(rev["last4"]))
        self.assertFalse(ok_(rev["prev4"]))
        self.assertFalse(ok_(rev["change"]))

    def test_one_refused_quarter_in_four_refuses_the_whole_sum_and_names_the_quarter(self):
        spec = {"ocf": lambda i, pe: Refuse("нет факта за период") if pe == "2026-06-30" else 400}
        rc, pack, md, err = self.basic(spec=spec)
        t3 = {r["metric"]: r for r in pack["table3_last4_vs_prev4"]["rows"]}
        fcf = t3["Свободные деньги ÷ чистая прибыль"]
        self.assertFalse(ok_(fcf["last4"]))
        self.assertIn("2026-06-30", fcf["last4"]["refusal"])
        self.assertIn("нет факта за период", fcf["last4"]["refusal"])
        self.assertTrue(ok_(fcf["prev4"]), "предыдущие 4 квартала без отказа считаются")
        rev = t3["Выручка за 4 квартала и её рост"]
        self.assertTrue(ok_(rev["last4"]), "отказ в одном поле не трогает другие поля")
        y26 = [r for r in pack["table1_fiscal_years"]["rows"] if r["fy"] == 2026][0]
        self.assertFalse(ok_(y26["cells"]["ocf"]))
        self.assertFalse(ok_(y26["cells"]["fcf"]), "свободные деньги без денег от работы не существуют")
        self.assertTrue(ok_(y26["cells"]["net_income"]))

    def test_a_missing_year_ago_quarter_refuses_growth_cell_only(self):
        rc, pack, md, err = self.basic(drop=("2025-09-30",))
        rows = {r["period_end"]: r for r in pack["table2_quarters"]["rows"]}
        self.assertFalse(ok_(rows["2026-09-30"]["yoy"]))
        self.assertIn("нет квартала годом раньше", rows["2026-09-30"]["yoy"]["refusal"])
        self.assertTrue(ok_(rows["2026-09-30"]["revenue"]))
        self.assertTrue(ok_(rows["2026-06-30"]["yoy"]))

    def test_table_two_growth_and_margin_arithmetic(self):
        rc, pack, md, err = self.basic()
        last = pack["table2_quarters"]["rows"][-1]
        i = 30                                              # 2026-09-30 -- 31-й квартал
        self.assertAlmostEqual(last["revenue"]["value"], 1000 + 10 * i)
        self.assertAlmostEqual(last["yoy"]["value"], (1000 + 10 * i) / (1000 + 10 * (i - 4)) - 1, places=12)
        self.assertAlmostEqual(last["margin"]["value"], 300 / (1000 + 10 * i), places=12)
        self.assertEqual(len(pack["table2_quarters"]["rows"]), 8)


# ====================================================================================== таблицы 1 и 3: арифметика
class TestFiscalYearsAndFourVsFour(Base):
    def test_six_complete_years_then_the_incomplete_one_labelled_with_quarter_count(self):
        rc, pack, md, err = self.basic()
        rows = pack["table1_fiscal_years"]["rows"]
        self.assertEqual([r["fy"] for r in rows], [2020, 2021, 2022, 2023, 2024, 2025, 2026])
        self.assertEqual(rows[-1]["label"], "ФГ 2026 (3 квартала)")
        self.assertFalse(rows[-1]["complete"])
        self.assertTrue(all(r["complete"] for r in rows[:-1]))
        i0 = 4 * 6                                           # 2025 = кварталы 24..27
        self.assertAlmostEqual(rows[5]["cells"]["revenue"]["value"], sum(1000 + 10 * i for i in range(i0, i0 + 4)))
        self.assertAlmostEqual(rows[-1]["cells"]["revenue"]["value"], sum(1000 + 10 * i for i in range(28, 31)))
        self.assertAlmostEqual(rows[5]["cells"]["fcf"]["value"], 4 * (400 - 100))

    def test_a_shifted_fy_label_in_the_store_does_not_break_the_fiscal_year_NVDA_case(self):
        """В хранилище NVDA квартал на 2020-04-26 помечен ФГ2020 Q1, хотя он ФГ2021: год собирается по цепочке Q1→Q4."""
        j = make_file("X")
        for q in j["quarters"]:
            if q["period_end"] in ("2024-03-31", "2024-06-30"):
                q["fy"] = 2023                                   # метка сдвинута на год назад
        t = RP.table_fy(RP.quarters_of(j, AS_OF))
        row = [r for r in t["rows"] if r["fy"] == 2024][0]
        self.assertTrue(ok_(row["cells"]["revenue"]), row["cells"]["revenue"])
        self.assertAlmostEqual(row["cells"]["revenue"]["value"], sum(1000 + 10 * i for i in range(20, 24)))
        self.assertIn("метки fy у кварталов в файле расходятся", row["fy_label_note"])
        prev = [r for r in t["rows"] if r["fy"] == 2023][0]
        self.assertAlmostEqual(prev["cells"]["revenue"]["value"], sum(1000 + 10 * i for i in range(16, 20)), msg="соседний год не потерял и не получил чужие кварталы")

    def test_capex_is_subtracted_by_absolute_value_whatever_its_sign(self):
        for sign in (1, -1):
            with self.subTest(sign=sign):
                self.setUp()
                rc, pack, md, err = self.basic(spec={"capex": lambda i, pe, s=sign: s * 100})
                y = [r for r in pack["table1_fiscal_years"]["rows"] if r["fy"] == 2025][0]
                self.assertAlmostEqual(y["cells"]["fcf"]["value"], 4 * 300)

    def test_when_the_last_year_is_complete_there_is_no_incomplete_row(self):
        ends = quarter_ends("2025-12-31")
        self.w.company("X", ends=ends)
        self.w.prices("X")
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run()
        rows = pack["table1_fiscal_years"]["rows"]
        self.assertEqual([r["fy"] for r in rows], [2020, 2021, 2022, 2023, 2024, 2025])
        self.assertTrue(all(r["complete"] for r in rows))

    def test_table_three_numbers_from_independent_arithmetic(self):
        spec = {"revenue": lambda i, pe: 1000 + 10 * i, "operating_income": lambda i, pe: 100 + 2 * i, "net_income": lambda i, pe: 50 + i,
                "ocf": lambda i, pe: 200 + i, "capex": lambda i, pe: 60, "shares_diluted": lambda i, pe: 1000 - i}
        rc, pack, md, err = self.basic(spec=spec)
        t3 = {r["metric"]: r for r in pack["table3_last4_vs_prev4"]["rows"]}
        L, P = range(27, 31), range(23, 27)
        rev = lambda r: sum(1000 + 10 * i for i in r)      # noqa: E731
        oi = lambda r: sum(100 + 2 * i for i in r)             # noqa: E731
        ni = lambda r: sum(50 + i for i in r)              # noqa: E731
        ocf = lambda r: sum(200 + i for i in r)            # noqa: E731
        r = t3["Выручка за 4 квартала и её рост"]
        self.assertAlmostEqual(r["change"]["value"], rev(L) / rev(P) - 1, places=12)
        r = t3["Операционная маржа за 4 квартала"]
        self.assertAlmostEqual(r["last4"]["value"], oi(L) / rev(L), places=12)
        self.assertAlmostEqual(r["change"]["value"], oi(L) / rev(L) - oi(P) / rev(P), places=12, msg="изменение маржи = новая − старая (в долях; п.п. при показе)")
        r = t3["Свободные деньги ÷ чистая прибыль"]
        self.assertAlmostEqual(r["last4"]["value"], (ocf(L) - 4 * 60) / ni(L), places=12)
        self.assertAlmostEqual(r["prev4"]["value"], (ocf(P) - 4 * 60) / ni(P), places=12)
        r = t3["Траты на стройку и оборудование ÷ деньги от работы"]
        self.assertAlmostEqual(r["last4"]["value"], 4 * 60 / ocf(L), places=12)
        r = t3["Деньги с краткосрочными вложениями"]
        self.assertAlmostEqual(r["last4"]["value"], 600)
        r = t3["Число разводнённых акций (среднее за квартал) и изменение за год"]
        self.assertAlmostEqual(r["last4"]["value"], 1000 - 30)
        self.assertAlmostEqual(r["change"]["value"], (1000 - 30) / (1000 - 26) - 1, places=12, msg="число акций сейчас ÷ год назад − 1, не наоборот")

    def test_missing_short_term_investments_do_not_become_zero_in_cash(self):
        rc, pack, md, err = self.basic(spec={"short_term_investments": lambda i, pe: Refuse("нет значения") if pe == "2026-09-30" else 100})
        r = [x for x in pack["table3_last4_vs_prev4"]["rows"] if x["metric"] == "Деньги с краткосрочными вложениями"][0]
        self.assertFalse(ok_(r["last4"]))
        self.assertTrue(ok_(r["prev4"]))

    def test_loss_in_denominator_is_the_word_loss_not_a_negative_ratio(self):
        rc, pack, md, err = self.basic(spec={"net_income": lambda i, pe: -50 if i >= 27 else 200})
        r = [x for x in pack["table3_last4_vs_prev4"]["rows"] if x["metric"] == "Свободные деньги ÷ чистая прибыль"][0]
        self.assertTrue(r["last4"].get("loss"))
        self.assertNotIn("value", r["last4"])
        self.assertIn("убыток", md)

    def test_shares_use_the_latest_quarter_with_data_and_the_quarter_a_year_before_it(self):
        spec = {"shares_diluted": lambda i, pe: Refuse("среднее число акций за квартал нельзя получить вычитанием") if pe == "2026-09-30" else 2000 - i}
        rc, pack, md, err = self.basic(spec=spec)
        r = [x for x in pack["table3_last4_vs_prev4"]["rows"] if x["metric"].startswith("Число")][0]
        self.assertAlmostEqual(r["last4"]["value"], 2000 - 29)
        self.assertEqual(r["last4"]["quarter"], "2026-06-30")
        self.assertAlmostEqual(r["prev4"]["value"], 2000 - 25)

    def test_return_on_capital_is_a_named_refusal_when_the_store_has_no_capital_and_no_cash_is_subtracted_when_it_has(self):
        rc, pack, md, err = self.basic()
        r = [x for x in pack["table3_last4_vs_prev4"]["rows"] if x["metric"] == "Отдача на капитал"][0]
        self.assertFalse(ok_(r["last4"]))
        self.assertIn("нет полей", r["last4"]["refusal"])
        self.assertIn("деньги из капитала НЕ вычитаются", r["formula"])
        self.setUp()
        spec = {"total_assets": lambda i, pe: 5000, "current_liabilities": lambda i, pe: 1000}
        rc, pack, md, err = self.basic(spec=spec)
        r = [x for x in pack["table3_last4_vs_prev4"]["rows"] if x["metric"] == "Отдача на капитал"][0]
        self.assertAlmostEqual(r["last4"]["value"], 4 * 300 / (5000 - 1000), places=12, msg="деньги (500+100) из капитала не вычитаются")

    def test_every_number_in_tables_one_to_three_carries_accession_of_its_source_cells(self):
        rc, pack, md, err = self.basic()
        bad = []

        def walk(n, path):
            if isinstance(n, dict):
                if ok_(n) and not n.get("accns"):
                    bad.append(path)
                for k, v in n.items():
                    walk(v, path + "." + k)
            elif isinstance(n, list):
                for i, v in enumerate(n):
                    walk(v, "%s[%d]" % (path, i))
        for t in ("table1_fiscal_years", "table2_quarters", "table3_last4_vs_prev4", "table5_own_multiple"):
            walk(pack[t], t)
        self.assertEqual(bad, [], "число без accession исходных ячеек")
        y = pack["table1_fiscal_years"]["rows"][-1]["cells"]["revenue"]
        self.assertEqual(len(y["accns"]), 3, "по accession на каждый из 3 кварталов неполного года")


# ====================================================================================== деньги в другой валюте, флаги долга
class TestCurrencyAndDebtFlags(Base):
    def test_non_dollar_reporting_currency_refuses_with_its_name_everywhere_money_is_summed(self):
        rc, pack, md, err = self.basic(unit="EUR")
        self.assertEqual(rc, 0)
        y = pack["table1_fiscal_years"]["rows"][-1]["cells"]["revenue"]
        self.assertFalse(ok_(y))
        self.assertIn("валюта отчётности EUR", y["refusal"])
        self.assertFalse(ok_(pack["table5_own_multiple"]["today"]))
        self.assertIn("EUR", pack["table5_own_multiple"]["today"]["refusal"] + str(pack["table5_own_multiple"]["series"]["5y"]))
        row = pack["table4_peers"]["rows"][0]
        self.assertFalse(ok_(row["ev_oi"]))
        self.assertFalse(ok_(row["pe"]))

    def test_debt_completeness_flag_from_debt_reading_is_shown_beside_the_number(self):
        def flag(fields, i, pe):
            if pe == "2026-09-30":
                fields["debt_total"]["current_part_may_be_in_other"] = [{"line": "Long-term debt", "reason": "label_says_current_portion_exists"}]
        rc, pack, md, err = self.basic(extra_cell=flag)
        r = [x for x in pack["table3_last4_vs_prev4"]["rows"] if x["metric"].startswith("Долг")][0]
        self.assertTrue(ok_(r["last4"]))
        self.assertIn("текущая часть могла остаться в прочих обязательствах", r["flag_last4"])
        self.assertEqual(r["flag_last4_case"], "current_may_be_in_other")
        self.assertIsNone(r["flag_prev4"], "год назад флага не было")
        self.assertIn("⚑ долг — только долгосрочная часть", md)
        own = pack["table4_peers"]["rows"][0]
        self.assertIn("долгосрочная часть", own["debt_flag"], "флаг показан и у множителя с долгом в таблице 4")

    def test_a_full_debt_reading_has_no_flag(self):
        rc, pack, md, err = self.basic()
        r = [x for x in pack["table3_last4_vs_prev4"]["rows"] if x["metric"].startswith("Долг")][0]
        self.assertIsNone(r["flag_last4"])
        self.assertNotIn("⚑", md)


# ====================================================================================== таблица 4: конкуренты и цены
class TestPeersTable(Base):
    def world(self, override=None, layer=None):
        self.w.company("X")
        self.w.prices("X")
        for p in ("P1", "P2", "P3"):
            self.w.company(p, spec={"eps_diluted": lambda i, pe: 0.5})
        self.w.peers_layer(layer or {"X": ["P1", "P2"]})
        if override is not None:
            self.w.override_csv(override)

    def test_override_pins_the_list_and_beats_the_peers_layer(self):
        self.world(override=["X,,,P3;P1,"])
        rc, pack, md, err = self.w.run(prices={"X": 100, "P1": 50, "P2": 50, "P3": 50})
        names = [r["ticker"] for r in pack["table4_peers"]["rows"]]
        self.assertEqual(names, ["X", "P3", "P1"], "закреплённый список, слой peers (P1;P2) не примешивается")
        self.assertIn("закреплено оператором", pack["table4_peers"]["peers_source"])

    def test_company_absent_from_override_takes_the_peers_layer(self):
        self.world(override=["Z,,,P3,"])
        rc, pack, md, err = self.w.run(prices={"X": 100, "P1": 50, "P2": 50})
        self.assertEqual([r["ticker"] for r in pack["table4_peers"]["rows"]], ["X", "P1", "P2"])
        self.assertIn("слой peers PEERS_2026-12-18.json", pack["table4_peers"]["peers_source"])

    def test_the_newest_peers_layer_not_after_as_of_is_used(self):
        self.world()
        self.w.peers_layer({"X": ["P3"]}, date="2026-12-20")
        self.w.peers_layer({"X": ["P1"]}, date="2027-01-09")
        rc, pack, md, err = self.w.run(prices={"X": 100, "P3": 50})
        self.assertEqual([r["ticker"] for r in pack["table4_peers"]["rows"]], ["X", "P3"])

    def test_no_peers_anywhere_is_a_named_refusal_not_an_empty_success(self):
        self.w.company("X")
        self.w.prices("X")
        self.w.peers_layer({"Q": ["P1"]})
        rc, pack, md, err = self.w.run()
        self.assertEqual(rc, 0)
        self.assertIn("компании нет в слое", pack["table4_peers"]["peers_refusal"])
        self.assertEqual(len(pack["table4_peers"]["rows"]), 1)

    def test_a_peer_without_a_price_is_refused_by_name_and_the_file_price_is_not_used(self):
        self.world()
        self.w.prices("P1", price=lambda d: 77.0)             # цена в файле есть -- брать её нельзя
        rc, pack, md, err = self.w.run(prices={"X": 100, "P2": 50})
        p1 = [r for r in pack["table4_peers"]["rows"] if r["ticker"] == "P1"][0]
        for k in ("ev_oi", "pe"):
            self.assertFalse(ok_(p1[k]), k)
            self.assertIn("P1", p1[k]["refusal"])
            self.assertIn("--price", p1[k]["refusal"])
        p2 = [r for r in pack["table4_peers"]["rows"] if r["ticker"] == "P2"][0]
        self.assertTrue(ok_(p2["ev_oi"]) and ok_(p2["pe"]))
        self.assertTrue(ok_(p1["growth_4q"]), "цена не нужна для роста: он считается")

    def test_a_loss_is_the_word_not_a_negative_multiple(self):
        self.world()
        self.w.company("P1", spec={"operating_income": lambda i, pe: -10, "net_income": lambda i, pe: -20})
        rc, pack, md, err = self.w.run(prices={"X": 100, "P1": 50, "P2": 50})
        p1 = [r for r in pack["table4_peers"]["rows"] if r["ticker"] == "P1"][0]
        for k in ("ev_oi", "pe"):
            self.assertTrue(p1[k].get("loss"), k)
            self.assertNotIn("value", p1[k], k)
        line = [x for x in md.splitlines() if x.startswith("| P1 ")][0]
        self.assertGreaterEqual(line.count("убыток"), 2)
        self.assertNotIn("-", line.split("|")[7].replace("убыток", ""), "в ячейке множителя нет отрицательного числа")

    def test_multiples_arithmetic_for_a_peer(self):
        self.world()
        rc, pack, md, err = self.w.run(prices={"X": 100, "P1": 50, "P2": 50})
        p1 = [r for r in pack["table4_peers"]["rows"] if r["ticker"] == "P1"][0]
        cap = 50 * 1000
        self.assertAlmostEqual(p1["ev_oi"]["value"], (cap + 300 - 600) / (4 * 300), places=12)
        self.assertAlmostEqual(p1["pe"]["value"], 50 / 2.0, places=12, msg="цена ÷ сумма EPS 4 кварталов")
        for k in ("growth_q", "growth_4q", "margin_q", "margin_4q"):
            self.assertTrue(ok_(p1[k]), k)
        self.assertAlmostEqual(p1["growth_4q"]["value"], sum(1000 + 10 * i for i in range(27, 31)) / sum(1000 + 10 * i for i in range(23, 27)) - 1, places=12)

    def test_missing_eps_is_a_refusal_for_pe_not_zero_and_not_a_loss(self):
        self.world()
        self.w.company("P1")
        rc, pack, md, err = self.w.run(prices={"X": 100, "P1": 50, "P2": 50})
        p1 = [r for r in pack["table4_peers"]["rows"] if r["ticker"] == "P1"][0]
        self.assertFalse(ok_(p1["pe"]))
        self.assertFalse(p1["pe"].get("loss"))
        self.assertTrue(ok_(p1["ev_oi"]))

    def test_a_peer_with_another_fiscal_year_shows_its_own_last_quarter_date(self):
        self.world()
        self.w.company("P1", ends=quarter_ends("2026-06-30"))
        rc, pack, md, err = self.w.run(prices={"X": 100, "P1": 50, "P2": 50})
        dates = {r["ticker"]: r["last_quarter"] for r in pack["table4_peers"]["rows"]}
        self.assertEqual((dates["X"], dates["P1"]), ("2026-09-30", "2026-06-30"))

    def test_a_peer_with_a_missing_quarter_is_refused_not_summed_over_the_gap(self):
        self.world()
        self.w.company("P1", drop=("2026-03-31",))
        rc, pack, md, err = self.w.run(prices={"X": 100, "P1": 50, "P2": 50})
        p1 = [r for r in pack["table4_peers"]["rows"] if r["ticker"] == "P1"][0]
        self.assertFalse(ok_(p1["growth_4q"]))
        self.assertFalse(ok_(p1["ev_oi"]))
        self.assertIn("не подряд", p1["ev_oi"]["refusal"])

    def test_a_peer_with_no_quarterly_file_stays_in_the_table_with_the_reason(self):
        self.world(layer={"X": ["P1", "NOFILE"]})
        rc, pack, md, err = self.w.run(prices={"X": 100, "P1": 50, "NOFILE": 5})
        r = [x for x in pack["table4_peers"]["rows"] if x["ticker"] == "NOFILE"][0]
        self.assertFalse(ok_(r["ev_oi"]))
        self.assertIn("NOFILE", r["ev_oi"]["refusal"])

    def test_named_missing_from_override_is_shown_with_its_reason_and_not_replaced(self):
        self.world(override=['X,,,P1;P2,"P3: ряд цен обрывается"'])
        rc, pack, md, err = self.w.run(prices={"X": 100, "P1": 50, "P2": 50, "P3": 50})
        names = [r["ticker"] for r in pack["table4_peers"]["rows"]]
        self.assertEqual(names, ["X", "P1", "P2", "P3"])
        r3 = pack["table4_peers"]["rows"][-1]
        self.assertIn("ряд цен обрывается", r3["ev_oi"]["refusal"])

    def test_own_row_without_own_price_names_the_company(self):
        self.world()
        rc, pack, md, err = self.w.run(prices={"P1": 50, "P2": 50})
        own = pack["table4_peers"]["rows"][0]
        self.assertFalse(ok_(own["ev_oi"]))
        self.assertIn("нет цены X в --price", own["ev_oi"]["refusal"])


# ====================================================================================== таблица 5: собственный множитель
class TestOwnMultiple(Base):
    def stats5(self, pack):
        return pack["table5_own_multiple"]["series"]["5y"]

    def test_flat_world_all_stats_equal_the_hand_number(self):
        rc, pack, md, err = self.basic()
        s = self.stats5(pack)
        self.assertAlmostEqual(s["min"]["value"], 125.0)
        self.assertAlmostEqual(s["max"]["value"], 125.0)
        self.assertAlmostEqual(s["median"]["value"], 125.0)
        self.assertAlmostEqual(pack["table5_own_multiple"]["today"]["value"], 125.0, msg="100 * 1000 / 800")

    def test_split_inside_five_years_does_not_move_the_multiple_NVDA_like_ten_to_one(self):
        """Файл держит акции в базе своей даты (после сплита 10:1 в 2024-06-10): 10000. Цена до сплита в 10 раз выше."""
        split = "2024-06-10"
        self.w.company("X", spec={"shares_diluted": lambda i, pe: 10000})
        self.w.prices("X", price=lambda d: 1000.0 if d < split else 100.0, splits={split: 10.0})
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run(prices={"X": 100.0})
        for key in ("5y", "all"):
            s = pack["table5_own_multiple"]["series"][key]
            self.assertAlmostEqual(s["min"]["value"], 1250.0, places=9, msg=key)
            self.assertAlmostEqual(s["max"]["value"], 1250.0, places=9, msg=key)
        self.assertAlmostEqual(pack["table5_own_multiple"]["today"]["value"], 1250.0, places=9)

    def test_split_inside_five_years_GOOGL_like_twenty_to_one_and_a_later_second_split(self):
        s1, s2 = "2022-07-18", "2025-03-03"
        price = lambda d: 2000.0 if d < s1 else (100.0 if d < s2 else 50.0)       # noqa: E731
        self.w.company("X", spec={"shares_diluted": lambda i, pe: 40000})        # база после обоих сплитов (20:1 и 2:1)
        self.w.prices("X", price=price, splits={s1: 20.0, s2: 2.0})
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run(prices={"X": 50.0})
        cap = 2000.0 * 1000.0
        for key in ("5y", "all"):
            s = pack["table5_own_multiple"]["series"][key]
            self.assertAlmostEqual(s["min"]["value"], cap / 800, places=9, msg=key)
            self.assertAlmostEqual(s["max"]["value"], cap / 800, places=9, msg=key)
        self.assertAlmostEqual(pack["table5_own_multiple"]["today"]["value"], cap / 800, places=9)

    def test_split_after_the_file_date_but_before_the_price_date_is_applied_to_shares(self):
        """Файл на 2026-12-19, сплит 2:1 22-го, цена на 28-е уже после сплита: акций в базе цены в 2 раза больше."""
        self.w.company("X", as_of="2026-12-19", name="X_2026-12-19.json")
        self.w.prices("X", price=lambda d: 200.0 if d < "2026-12-22" else 100.0, splits={"2026-12-22": 2.0})
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run(prices={"X": 100.0})
        self.assertAlmostEqual(pack["table5_own_multiple"]["today"]["value"], 100.0 * 2000 / 800, places=9)
        self.assertAlmostEqual(pack["table5_own_multiple"]["today"]["split_ratio"], 2.0)

    def test_no_look_ahead_a_quarter_is_not_used_before_its_first_filed_date(self):
        ni = lambda i, pe: 1000 if pe == "2026-09-30" else 200      # noqa: E731
        j = self.w.company("X", spec={"net_income": ni})
        qs = RP.quarters_of(j, AS_OF)
        win = RP.ttm_windows(qs)
        ff = qs[-1]["fields"]["net_income"]["first_filed"]
        self.assertEqual(ff, "2026-10-30")
        before = RP.multiple_at(iso_plus(ff, -1), 100.0, win, [], AS_OF)
        after = RP.multiple_at(iso_plus(ff, 1), 100.0, win, [], AS_OF)
        self.assertAlmostEqual(before["value"], 100.0 * 1000 / 800)
        self.assertEqual(before["window_end"], "2026-06-30")
        self.assertAlmostEqual(after["value"], 100.0 * 1000 / (3 * 200 + 1000))
        self.assertEqual(after["window_end"], "2026-09-30")

    def test_no_look_ahead_property_over_every_day_of_the_series(self):
        import random
        rnd = random.Random(7)
        j = self.w.company("X", spec={"net_income": lambda i, pe: 100 + (i * 37) % 90})
        for q in j["quarters"]:     # у каждого квартала своя дата первой публикации
            c = q["fields"]["net_income"]
            c["first_filed"] = iso_plus(q["period_end"], rnd.randint(20, 75))
        qs = RP.quarters_of(j, AS_OF)
        win = RP.ttm_windows(qs)
        d = datetime.date(2019, 12, 1)
        n = 0
        while d <= datetime.date(2026, 12, 28):
            c = RP.multiple_at(d.isoformat(), 100.0, win, [], AS_OF)
            if RP.is_ok(c):
                n += 1
                self.assertLessEqual(c["window_known"], d.isoformat(), "на %s использована прибыль, известная только с %s" % (d, c["window_known"]))
                self.assertLessEqual(c["window_end"], d.isoformat())
            d += datetime.timedelta(days=3)
        self.assertGreater(n, 500)

    def test_a_quarter_without_first_filed_is_a_refusal_not_a_guess(self):
        def strip(fields, i, pe):
            if pe == "2026-09-30":
                del fields["net_income"]["first_filed"]
        j = self.w.company("X", extra_cell=strip)
        win = RP.ttm_windows(RP.quarters_of(j, AS_OF))
        self.assertIsNone(win[-1][0])
        self.assertIn("first_filed", win[-1][1])

    def test_loss_days_are_counted_shown_and_excluded_from_min_median_max(self):
        ni = lambda i, pe: -300 if 12 <= i <= 17 else 200      # noqa: E731   2022-03..2023-06
        self.w.company("X", spec={"net_income": ni})
        self.w.prices("X", price=lambda d: 100.0)
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run()
        s = pack["table5_own_multiple"]["series"]["all"]
        self.assertGreater(s["days_loss"], 0)
        self.assertGreater(s["loss_windows_count"], 0)
        self.assertEqual(s["days_with_multiple"] + s["days_loss"] + s["days_refused"], s["days_total"])
        self.assertGreater(s["min"]["value"], 0, "отрицательного множителя нет")
        self.assertAlmostEqual(s["min"]["value"], 125.0)
        self.assertAlmostEqual(s["max"]["value"], 100.0 * 1000 / 300, msg="окно из трёх обычных кварталов и одного убыточного: 3*200-300 = 300 > 0, это не убыток")
        self.assertAlmostEqual(s["median"]["value"], 125.0, msg="убыточные дни в медиану не входят")
        self.assertIn("дн. /", md)

    def test_today_in_a_loss_is_the_word(self):
        self.w.company("X", spec={"net_income": lambda i, pe: -10 if i >= 27 else 200})
        self.w.prices("X")
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run()
        td = pack["table5_own_multiple"]["today"]
        self.assertTrue(td.get("loss"))
        self.assertNotIn("value", td)
        self.assertIn("убыток", md)

    def test_stats_min_median_max_with_dates_against_independent_computation(self):
        price = lambda d: round(100 + ((datetime.date.fromisoformat(d) - datetime.date(2019, 1, 4)).days / 7) ** 2 / 50, 4)   # noqa: E731
        self.w.company("X")
        self.w.prices("X", price=price)
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run(prices={"X": 100.0})
        j = json.load(open(os.path.join(self.w.v2, "X_%s.json" % AS_OF)))
        win = RP.ttm_windows(RP.quarters_of(j, AS_OF))
        rows, spl, _ = RP.read_prices(os.path.join(self.w.px, "X.csv"))
        start5 = "2021-12-28"
        exp = [(c["value"], d) for d, p in rows if d >= start5 and RP.is_ok(c := RP.multiple_at(d, p, win, spl, AS_OF))]
        s = pack["table5_own_multiple"]["series"]["5y"]
        self.assertEqual(s["days_with_multiple"], len(exp))
        self.assertAlmostEqual(s["min"]["value"], min(exp)[0])
        self.assertEqual(s["min"]["date"], min(exp)[1])
        self.assertAlmostEqual(s["max"]["value"], max(e[0] for e in exp))
        self.assertEqual(s["max"]["date"], [d for v, d in exp if v == max(e[0] for e in exp)][0])
        self.assertAlmostEqual(s["median"]["value"], statistics.median(e[0] for e in exp))
        self.assertNotAlmostEqual(statistics.median(e[0] for e in exp), statistics.mean(e[0] for e in exp), places=3)

    def test_five_years_window_starts_exactly_five_years_before_as_of(self):
        self.w.company("X")
        self.w.prices("X", price=lambda d: 1000.0 if d < "2021-12-28" else 100.0)
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run(prices={"X": 100.0})
        s5, sa = pack["table5_own_multiple"]["series"]["5y"], pack["table5_own_multiple"]["series"]["all"]
        self.assertAlmostEqual(s5["max"]["value"], 125.0, msg="цены до 2021-12-28 в окно 5 лет не входят")
        self.assertGreaterEqual(s5["first_date"], "2021-12-28")
        self.assertAlmostEqual(sa["max"]["value"], 1250.0)
        self.assertLess(sa["first_date"], "2021-12-28")

    def test_a_stale_window_is_refused_when_the_latest_quarter_net_income_is_unreadable(self):
        self.w.company("X", spec={"net_income": lambda i, pe: Refuse("нет факта") if pe == "2026-09-30" else 200})
        self.w.prices("X")
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run()
        td = pack["table5_own_multiple"]["today"]
        self.assertFalse(ok_(td))
        self.assertIn("не прочитан", td["refusal"])
        self.assertEqual(td["kind"], "stale")

    def test_own_price_missing_refuses_with_the_ticker_and_never_uses_the_file(self):
        self.w.company("X")
        self.w.prices("X", price=lambda d: 321.0)
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run(prices={"GOOGL": 290.16})
        td = pack["table5_own_multiple"]["today"]
        self.assertFalse(ok_(td))
        self.assertIn("нет цены X в --price", td["refusal"])
        self.assertNotIn("321", json.dumps(pack["table5_own_multiple"]["today"]))
        self.assertTrue(ok_(pack["table5_own_multiple"]["series"]["5y"]["median"]), "история от цены на дату отчёта не зависит")

    def test_price_without_a_source_is_refused(self):
        self.w.company("X")
        self.w.prices("X")
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run(source="")
        self.assertFalse(ok_(pack["table5_own_multiple"]["today"]))
        self.assertIn("источника", pack["table5_own_multiple"]["today"]["refusal"])

    def test_missing_price_file_refuses_history_not_today(self):
        self.w.company("X")
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run()
        self.assertTrue(ok_(pack["table5_own_multiple"]["today"]))
        self.assertFalse(ok_(pack["table5_own_multiple"]["series"]["5y"]))
        self.assertIn("нет файла цен", pack["table5_own_multiple"]["series"]["5y"]["refusal"])


# ====================================================================================== --oneoff и вход
class TestOneoffAndInput(Base):
    def write_oneoff(self, items):
        with open(self.w.oneoff, "w", encoding="utf-8") as fh:
            json.dump({"items": items}, fh)

    def prep(self):
        self.w.company("X")
        self.w.prices("X")
        self.w.peers_layer({"X": []})

    def good(self, **kw):
        d = {"quarter": "2026-09-30", "field": "operating_income", "amount_pretax": 150, "source": "0000000001-26-000123", "note": "разовая"}
        d.update(kw)
        return d

    def test_oneoff_without_a_source_is_a_refusal_and_nothing_is_written(self):
        for bad in (self.good(source=""), self.good(source="  "), self.good(source="письмо архитектора"), {k: v for k, v in self.good().items() if k != "source"}):
            with self.subTest(bad=bad.get("source")):
                self.setUp()
                self.prep()
                self.write_oneoff([bad])
                rc, pack, md, err = self.w.run(extra=["--oneoff", self.w.oneoff])
                self.assertEqual(rc, 2)
                self.assertIsNone(pack, "при отказе файлы не пишутся")
                self.assertIn("нет источника", err)

    def test_oneoff_missing_amount_field_or_quarter_is_a_refusal(self):
        for bad in ({k: v for k, v in self.good().items() if k != "amount_pretax"}, self.good(field="bogus"), self.good(quarter="Q3 2026"), self.good(amount_pretax="150")):
            with self.subTest(bad=str(bad)[:60]):
                self.setUp()
                self.prep()
                self.write_oneoff([bad])
                rc, pack, md, err = self.w.run(extra=["--oneoff", self.w.oneoff])
                self.assertEqual(rc, 2)
                self.assertIsNone(pack)

    def test_an_empty_oneoff_file_is_not_the_same_as_no_oneoff(self):
        self.prep()
        self.write_oneoff([])
        self.assertEqual(self.w.run(extra=["--oneoff", self.w.oneoff])[0], 2)

    def test_oneoff_column_is_reported_minus_the_amount_and_the_plain_columns_are_untouched(self):
        self.prep()
        self.write_oneoff([self.good(), self.good(amount_pretax=-20, source="https://www.sec.gov/Archives/x"), self.good(quarter="2026-06-30", amount_pretax=40)])
        rc, pack, md, err = self.w.run(extra=["--oneoff", self.w.oneoff])
        self.assertEqual(rc, 0)
        rows = {r["period_end"]: r for r in pack["table2_quarters"]["rows"]}
        r = rows["2026-09-30"]
        self.assertAlmostEqual(r["operating_income"]["value"], 300)
        self.assertAlmostEqual(r["oi_ex_oneoff"]["value"], 300 - (150 - 20), msg="без разовых = отчётная − сумма разовых")
        self.assertAlmostEqual(r["margin_ex_oneoff"]["value"], (300 - 130) / (1000 + 300))
        self.assertAlmostEqual(r["margin"]["value"], 300 / 1300)
        self.assertAlmostEqual(rows["2026-06-30"]["oi_ex_oneoff"]["value"], 260)
        self.assertAlmostEqual(rows["2026-03-31"]["oi_ex_oneoff"]["value"], 300, msg="кварталу без разовых нечего вычитать")
        self.assertIn("0000000001-26-000123", r["oi_ex_oneoff"]["accns"])
        self.assertIn("Операционная прибыль без разовых", md)

    def test_no_oneoff_means_no_extra_column(self):
        self.prep()
        rc, pack, md, err = self.w.run()
        self.assertFalse(pack["table2_quarters"]["has_oneoff"])
        self.assertNotIn("Маржа без разовых", md)

    def test_bad_arguments_are_exit_two_and_write_nothing(self):
        self.prep()
        base = ["--out-dir", self.w.out, "--quarterly-dir", self.w.v2, "--quarterly-dir-v1", self.w.v1, "--prices-dir", self.w.px,
                "--peers-dir", self.w.peers, "--override", self.w.override]
        for args in (["--ticker", "X", "--as-of", "x"], ["--ticker", "X", "--as-of", "2026-02-30"], ["--ticker", "X", "--as-of", AS_OF, "--price", "X=abc"],
                     ["--ticker", "X", "--as-of", AS_OF, "--price", "X=-5"], ["--ticker", "X", "--as-of", AS_OF, "--price", "X=0"],
                     ["--ticker", "X", "--as-of", AS_OF, "--price", "X"]):
            with self.subTest(args=args):
                with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                    rc = RP.main(args + base)
                self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(os.path.join(self.w.out, "X_%s_pack.json" % AS_OF)))

    def test_duplicate_price_is_refused(self):
        self.prep()
        args = ["--ticker", "X", "--as-of", AS_OF, "--out-dir", self.w.out, "--quarterly-dir", self.w.v2, "--price", "X=1", "--price", "X=2"]
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(RP.main(args), 2)

    def test_no_file_for_the_company_is_exit_two(self):
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run()
        self.assertEqual(rc, 2)
        self.assertIsNone(pack)

    def test_a_broken_override_file_is_a_refusal_not_no_overrides(self):
        self.prep()
        with open(self.w.override, "w", encoding="utf-8") as fh:
            fh.write("")
        rc, pack, md, err = self.w.run()
        self.assertEqual(rc, 2)
        self.assertIn("файл поправок", err)

    def test_output_names_and_no_judgment_words(self):
        self.prep()
        rc, pack, md, err = self.w.run()
        self.assertEqual(rc, 0)
        for ext in ("json", "md"):
            self.assertTrue(os.path.exists(os.path.join(self.w.out, "X_%s_pack.%s" % (AS_OF, ext))))
        low = md.lower()
        for w in ("дёшево", "дешево", "дорого", "недооцен", "переоцен", "рекоменд", "покупать"):
            self.assertNotIn(w, low)
        self.assertIn("python3 tools/report_pack.py --ticker X", pack["meta"]["command"])
        self.assertEqual(pack["meta"]["price_source"], "тест: цены заданы вручную")

    def test_every_refusal_is_listed_with_its_place(self):
        self.w.company("X", spec={"ocf": lambda i, pe: Refuse("нет факта") if pe == "2026-06-30" else 400})
        self.w.prices("X")
        self.w.peers_layer({"X": []})
        rc, pack, md, err = self.w.run()
        reasons = [r["reason"] for r in pack["refusals"]]
        self.assertTrue(any("нет факта" in r for r in reasons))
        self.assertTrue(all(r["where"] for r in pack["refusals"]))
        self.assertIn("## Отказы (%d)" % len(pack["refusals"]), md)


if __name__ == "__main__":
    unittest.main()
