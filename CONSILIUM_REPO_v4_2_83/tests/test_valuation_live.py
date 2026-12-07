"""tools/valuation.py -- ЖИВОЙ путь сбора (gather) на записанных фикстурах, без сети (замечание аудита #555, п. 3).

Фикстуры tests/fixtures/valuation/<T>_20261206_{sec,px}.json -- записанные ответы SEC (выход адаптера К2 + факты, урезанные до
тегов, которые читает код) и ряды цен Tiingo на 2026-12-06: NVDA (сплиты 4:1 и 10:1 внутри окна), UBER (нет дивидендов; убыточные
годы), ORCL (отрицательный FCF), IONQ (нет прибыли). Пины проверяют СВОЙСТВО (P/E не зависит от сплита, сплит после отчёта не
меняет ответ, сплит не принят за размывание), а не форму; ожидаемые числа считаются здесь же независимо от valuation.py.
К каждому правилу есть мутация val-31.. в tools/mutation_probe.py.
"""
import copy
import json
import os
import statistics
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, os.path.join(REPO, "tools", "guards"))
FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "valuation")
AS_OF = "2026-12-06"

import valuation as V    # noqa: E402
import floor1_card as fc  # noqa: E402


_REAL_ROOT = V.ROOT
_LAW_TMP = []


def setUpModule():
    """Файла закона редакции 3 в ветке с кодом может не быть: V.ROOT -> временный каталог с пробным файлом закона."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import test_valuation as T
    T.LAW.update(T.install_test_law())
    _LAW_TMP.append(V.ROOT)
    _CACHE.clear()


def tearDownModule():
    import shutil
    V.ROOT = _REAL_ROOT
    for d in _LAW_TMP:
        shutil.rmtree(d, ignore_errors=True)
    del _LAW_TMP[:]
    _CACHE.clear()


class Replay:
    """Источник с интерфейсом fc.LiveSource, но из записанных данных: сети нет."""

    def __init__(self, sec):
        self.ef, self.ad = fc.load_sec_modules()
        self._s = sec

    def read(self, ticker):
        return copy.deepcopy(self._s["out"]), copy.deepcopy(self._s["facts"]), self._s["cik"]

    def listing(self, cik):
        raise RuntimeError("сети нет")


def load(t):
    with open(os.path.join(FIX, "%s_20261206_sec.json" % t), encoding="utf-8") as fh:
        sec = json.load(fh)
    with open(os.path.join(FIX, "%s_20261206_px.json" % t), encoding="utf-8") as fh:
        px = json.load(fh)
    return sec, {d: tuple(v) for d, v in px["rows"].items()}, px["exch"]


def gather(t, mutate_sec=None, mutate_rows=None, exch=None):
    sec, rows, ex = load(t)
    if mutate_sec:
        mutate_sec(sec)
    if mutate_rows:
        rows = mutate_rows(rows)
    return V.gather(t, AS_OF, Replay(sec), rows, ex if exch is None else exch)


_CACHE = {}


def gathered(t):
    if t not in _CACHE:
        I = gather(t)
        _CACHE[t] = (I, V.compute(I))
    return copy.deepcopy(_CACHE[t][0]), copy.deepcopy(_CACHE[t][1])


def codes(R):
    return [x["refused"] for x in R["refusals"]]


def assert_nothing_published(tc, R):
    """Любой отказ убирает ответ, оценку, цены и пороги -- и в машинном файле, и в тексте."""
    tc.assertEqual(R["status"], "NOT_COMPUTED")
    tc.assertEqual(R["answer"], "NOT_COMPUTED")
    for k in ("intrinsic_value", "buy_prices", "levels", "thresholds"):
        tc.assertIsNone(R[k], k)
    jtext, ttext = V.render_outputs(R)
    J = json.loads(jtext)
    tc.assertEqual(J["status"], "NOT_COMPUTED")
    tc.assertEqual(J["answer"], "NOT_COMPUTED")
    tc.assertIsNone(J["buy_prices"])
    tc.assertTrue(ttext.startswith("Не рассчитано"))
    tc.assertNotIn("Цены покупки", ttext)


# ----------------------------------------------------------------------------- окна P/E

class TestPeWindows(unittest.TestCase):
    def test_nvda_split_inside_window_does_not_change_pe(self):
        """Свойство: P/E точки = цена на день / прибыль на акцию, как они были в отчёте ТОГО года (до сплитов) -- от сплита не зависит."""
        sec, _, _ = load("NVDA")
        eps_facts = sec["facts"]["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"]["USD/shares"]
        I, _ = gathered("NVDA")
        by_end = {p["fy_end"]: p for p in I["pe_points"]}
        for end in ("2024-01-28", "2022-01-30"):
            first = min((x for x in eps_facts if x["end"] == end and x["form"] == "10-K"), key=lambda x: x["filed"])
            p = by_end[end]
            self.assertAlmostEqual(p["pe"], p["price_close"] / first["val"], delta=0.02 * p["pe"],
                                   msg="%s: сплит искажает P/E" % end)
        self.assertEqual(by_end["2024-01-28"]["split_factor_after"], 10.0)     # 10:1 после этого ФГ
        self.assertEqual(by_end["2021-01-31"]["split_factor_after"], 40.0)     # 4:1 и 10:1
        self.assertEqual(by_end["2026-01-25"]["split_factor_after"], 1.0)

    def test_window_membership_5y_is_the_five_latest_fiscal_years(self):
        I, _ = gathered("NVDA")
        ends = [p["fy_end"] for p in I["pe_points"]]
        self.assertEqual(ends, sorted(ends, reverse=True))
        five = [p["fy_end"] for p in I["pe_points"] if p["in_5y"]]
        self.assertEqual(five, ends[:5])
        self.assertEqual(five, ["2026-01-25", "2025-01-26", "2024-01-28", "2023-01-29", "2022-01-30"])
        self.assertEqual(len(ends), 10)          # окно 10 лет -- все десять
        self.assertEqual(I["pe_5y"], [p["pe"] for p in I["pe_points"][:5]])
        self.assertEqual(I["pe_10y"], [p["pe"] for p in I["pe_points"]])

    def test_loss_years_are_excluded(self):
        sec, _, _ = load("UBER")
        ni = {r["end"]: r["val"] for r in sec["out"]["net_income_audit"]}
        loss = {e for e, v in ni.items() if v <= 0}
        self.assertTrue(len(loss) >= 3, "фикстура UBER должна содержать убыточные годы")
        I, _ = gathered("UBER")
        got = {p["fy_end"] for p in I["pe_points"]}
        self.assertFalse(got & loss, "год с убытком вошёл в P/E: %s" % sorted(got & loss))
        self.assertEqual(got, {"2023-12-31", "2024-12-31", "2025-12-31"})
        self.assertTrue(all(p["eps_per_share"] > 0 and p["pe"] > 0 for p in I["pe_points"]))

    def test_collection_boundary_is_exactly_the_constant(self):
        """Сбор: цена за 5 дней до конца ФГ годна, за 6 -- точка отброшена (граница задаёт константа, не fc.PRICE_FRESH_DAYS)."""
        end = "2025-12-31"
        def only_at(age):
            def f(rows):
                out = {d: v for d, v in rows.items() if not ("2025-06-01" <= d <= end)}
                src = rows[max(d for d in rows if d <= end)]
                out[(V.dt.date.fromisoformat(end) - V.dt.timedelta(days=age)).isoformat()] = src
                return out
            return f
        for age, kept in ((5, True), (6, False)):
            I = gather("UBER", mutate_rows=only_at(age))
            self.assertEqual(end in [p["fy_end"] for p in I["pe_points"]], kept, age)

    def test_stale_price_point_is_dropped_and_tolerance_is_published(self):
        def cut(rows):      # нет цен за 60 дней до конца ФГ 2025-12-31 -> точка без свежей цены
            return {d: v for d, v in rows.items() if not ("2025-11-01" <= d <= "2025-12-31")}
        I = gather("UBER", mutate_rows=cut)
        self.assertNotIn("2025-12-31", [p["fy_end"] for p in I["pe_points"]])
        self.assertEqual(I["pe_price_freshness_days"], 5)            # закон доп. 1 п. 4, число из задачи #569
        self.assertEqual(I["pe_price_freshness_days"], V.PE_PRICE_MAX_AGE_DAYS)
        for p in gathered("UBER")[0]["pe_points"]:
            self.assertLessEqual((fc._d(p["fy_end"]) - fc._d(p["price_date"])).days, V.PE_PRICE_MAX_AGE_DAYS)

    def test_every_point_carries_provenance(self):
        for t in ("NVDA", "ORCL", "UBER"):
            I, R = gathered(t)
            for p in I["pe_points"]:
                for k in V.PE_POINT_KEYS:
                    self.assertNotIn(p.get(k), (None, "", []), (t, p["fy_end"], k))
                self.assertAlmostEqual(p["price_adjusted"] / p["eps_per_share"], p["pe"], delta=1e-3 * p["pe"])
            self.assertEqual(R["pe_points"]["price_freshness_days"], 5)
            self.assertEqual(R["pe_points"]["price_freshness_days"], V.PE_PRICE_MAX_AGE_DAYS)
            self.assertEqual(len(R["pe_points"]["detail"]), len(I["pe_points"]))

    def test_no_profit_gives_no_points_and_named_refusal(self):
        I, R = gathered("IONQ")
        self.assertEqual(I["pe_points"], [])
        self.assertIn("PE_HISTORY_SHORT", codes(R))
        assert_nothing_published(self, R)


# ----------------------------------------------------------------------------- сплит после подачи отчёта

class TestSplitAfterReport(unittest.TestCase):
    SPLIT_DAY, FACTOR = "2026-06-10", 2.0

    def _split_rows(self, rows):
        out = {}
        for d, (c, sf) in rows.items():
            if d >= self.SPLIT_DAY:
                c = c / self.FACTOR if c is not None else c
            if d == self.SPLIT_DAY:
                sf = self.FACTOR
            out[d] = (c, sf)
        return out

    def test_split_after_the_report_is_the_same_company(self):
        """NVDA + 2:1 сплит ПОСЛЕ подачи отчёта (цены после него вдвое ниже): та же компания -> оценка вдвое меньше на акцию,
        ответ и P/E те же, дивиденд, прибыль и денежный поток на акцию вдвое меньше."""
        I0, R0 = gathered("NVDA")
        I1 = gather("NVDA", mutate_rows=self._split_rows)
        R1 = V.compute(I1)
        self.assertEqual(R1["status"], "OK")
        self.assertEqual(R1["answer"], R0["answer"])
        self.assertAlmostEqual(R1["intrinsic_value"], R0["intrinsic_value"] / self.FACTOR, delta=0.011)
        self.assertAlmostEqual(I1["eps"]["value"], I0["eps"]["value"] / self.FACTOR, places=9)
        self.assertEqual(I1["fcf"]["value"], I0["fcf"]["value"])      # суммы в долларах от сплита не зависят
        self.assertEqual(I1["ni"]["value"], I0["ni"]["value"])
        self.assertAlmostEqual(I1["dps0"]["value"], I0["dps0"]["value"] / self.FACTOR, places=9)
        for a, b in zip(I0["pe_points"], I1["pe_points"]):
            self.assertEqual(a["fy_end"], b["fy_end"])
            self.assertAlmostEqual(a["pe"], b["pe"], delta=1e-3 * a["pe"])
        self.assertEqual(R1["inputs"]["shares_change"]["value"], R0["inputs"]["shares_change"]["value"])

    def test_split_before_the_report_is_not_applied_twice(self):
        """Сплит ДО подачи отчёта (уже учтён в данных) -> коэффициент не применяется."""
        def early(rows):
            return {d: (c, 2.0 if d == "2025-12-15" else sf) for d, (c, sf) in rows.items()}
        I0, _ = gathered("NVDA")
        I1 = gather("NVDA", mutate_rows=early)
        self.assertEqual(I1["eps"]["value"], I0["eps"]["value"])
        self.assertEqual(I1["dps0"]["value"], I0["dps0"]["value"])


# ----------------------------------------------------------------------------- число акций

def shares_series(ends_vals):
    return [{"end": "%d-12-31" % y, "val": v, "accn": "0000000000-%02d-000001" % (y % 100)} for y, v in ends_vals]


class TestSharesWindow(unittest.TestCase):
    def test_nvda_split_is_not_taken_for_dilution(self):
        """В окне сплиты 4:1 и 10:1. Независимый расчёт: акции ФГ2021 из отчёта (после 4:1) x10, последние -- из отчёта."""
        I, R = gathered("NVDA")
        sec, _, _ = load("NVDA")
        rows = {r["end"]: r["val"] for r in sec["out"]["shares_diluted_audit"]}
        first = rows["2021-01-31"] * 10          # 2 510 000 000 (в отчёте после 4:1) -> на базе после 10:1
        want = (rows["2026-01-25"] / first) ** (1 / 5) - 1
        got = I["shares_window"]
        self.assertAlmostEqual(got["value"], want, places=9)
        self.assertLess(abs(got["value"]), 0.02)
        self.assertIn("2021-01-31..2026-01-25", got["period"])
        self.assertEqual(R["status"], "OK")

    def test_window_is_five_latest_fiscal_years_when_history_allows(self):
        s = shares_series([(2018, 90.0), (2019, 95.0), (2020, 100.0), (2021, 110.0), (2022, 130.0), (2023, 120.0), (2024, 118.0), (2025, 121.0)])
        f = V._shares_change(s, {})
        self.assertAlmostEqual(f["value"], (121.0 / 100.0) ** (1 / 5) - 1, places=12)
        self.assertIn("2020-12-31..2025-12-31 (5 лет)", f["period"])
        self.assertEqual(f["note"], "окно 5 последних ФГ")

    def test_shorter_history_takes_longest_available_not_below_3_years(self):
        s = shares_series([(2022, 100.0), (2023, 104.0), (2024, 109.0), (2025, 112.0)])    # ровно 3 интервала
        f = V._shares_change(s, {})
        self.assertAlmostEqual(f["value"], (112.0 / 100.0) ** (1 / 3) - 1, places=12)
        self.assertIn("(3 лет)", f["period"])
        s4 = shares_series([(2021, 90.0)] + [(2022, 100.0), (2023, 104.0), (2024, 109.0), (2025, 112.0)])
        self.assertIn("(4 лет)", V._shares_change(s4, {})["period"])

    def test_less_than_3_years_is_a_named_refusal_through_compute(self):
        for s in (shares_series([(2023, 100.0), (2024, 104.0), (2025, 112.0)]), shares_series([(2024, 100.0), (2025, 112.0)])):
            f = V._shares_change(s, {})
            self.assertEqual(f["refused"], "SHARES_HISTORY_SHORT")
            self.assertIn("мало истории числа акций", f["reason"])
            R = V.compute(base_for_tests(shares_window=f))
            self.assertEqual(codes(R), ["SHARES_HISTORY_SHORT"])
            assert_nothing_published(self, R)

    def test_nonpositive_count_is_refusal_not_a_number(self):
        f = V._shares_change(shares_series([(2020, 0.0), (2021, 100.0), (2022, 100.0), (2023, 100.0), (2024, 100.0), (2025, 100.0)]), {})
        self.assertTrue(V.is_ref(f))


class ReplayWithListing(Replay):
    """Replay со списком документов SEC: 10-K с номером годового отчёта карточки и заданные 10-Q."""

    def __init__(self, sec, extra, with_annual=True):
        super().__init__(sec)
        self.extra, self.with_annual = extra, with_annual

    def listing(self, cik):
        accn = self._s["out"]["net_income_audit"][-1]["accn"]
        base = [{"accession": accn, "form": "10-K", "filing_date": self._s["out"]["net_income_audit"][-1]["filed"], "period_of_report": "x"}] if self.with_annual else []
        return base + [{"accession": a, "form": f, "filing_date": d, "period_of_report": "x"} for a, f, d in self.extra]


class TestQuarterlyCount(unittest.TestCase):
    """п. 2.1: число 10-Q после годового отчёта и не позже дня расчёта; не определить -- именованная строка, а не ноль."""

    def gather_with(self, extra, with_annual=True):
        sec, rows, ex = load("UBER")
        return V.gather("UBER", AS_OF, ReplayWithListing(sec, extra, with_annual), rows, ex)

    def test_counts_only_10q_between_the_annual_filing_and_the_calculation_day(self):
        sec, _, _ = load("UBER")
        filed = sec["out"]["net_income_audit"][-1]["filed"]
        extra = [("q-before", "10-Q", "2025-11-01"), ("q-same-day-as-annual", "10-Q", filed), ("q1", "10-Q", "2026-05-06"),
                 ("q2", "10-Q", "2026-08-06"), ("q-after-asof", "10-Q", "2026-12-07"), ("8k", "8-K", "2026-09-01"), ("amend", "10-K/A", "2026-06-01")]
        q = self.gather_with(extra)["quarterlies"]
        self.assertEqual(q["count"], 2)
        self.assertEqual(q["accn"], ["q1", "q2"])

    def test_zero_after_the_annual_report_is_a_determined_zero(self):
        q = self.gather_with([])["quarterlies"]
        self.assertEqual(q["count"], 0)
        R = V.compute(self.gather_with([]))
        self.assertIsNone(R["data_age"]["quarterly_line"])

    def test_a_listing_that_lacks_the_annual_report_is_not_a_zero(self):
        q = self.gather_with([("q1", "10-Q", "2026-05-06")], with_annual=False)["quarterlies"]
        self.assertEqual(q["refused"], "QUARTERS_UNKNOWN")
        R = V.compute(self.gather_with([("q1", "10-Q", "2026-05-06")], with_annual=False))
        self.assertEqual(R["status"], "OK")
        self.assertIsNone(R["data_age"]["quarterlies"])
        self.assertIn("число квартальных отчётов после годового определить не удалось", V.render_text(R).lower())

    def test_no_network_listing_is_not_a_zero(self):
        I = gather("UBER")        # Replay.listing бросает «сети нет»
        self.assertEqual(I["quarterlies"]["refused"], "QUARTERS_UNKNOWN")

    def test_the_count_reaches_the_machine_output_and_the_text(self):
        R = V.compute(self.gather_with([("q1", "10-Q", "2026-05-06"), ("q2", "10-Q", "2026-08-06")]))
        self.assertEqual(R["data_age"]["quarterlies"], 2)
        self.assertEqual(R["data_age"]["quarterly_accn"], ["q1", "q2"])
        self.assertIn("после годового отчёта вышло 2 квартальных; в оценке они не учтены", V.render_text(R).replace("После", "после"))


class TestSharesLastYearAndOperatingIncome(unittest.TestCase):
    def test_last_year_change_is_the_last_two_split_adjusted_counts(self):
        I, R = gathered("UBER")
        sec, _, _ = load("UBER")
        rows = sec["out"]["shares_diluted_audit"]
        want = rows[-1]["val"] / rows[-2]["val"] - 1
        self.assertAlmostEqual(I["shares_last_year"]["value"], want, places=12)
        self.assertTrue(I["shares_last_year"]["accn"])

    def test_the_taken_value_is_the_one_with_more_shares_on_every_recorded_name(self):
        for t in ("UBER", "NVDA"):
            I, R = gathered(t)
            w, l = I["shares_window"]["value"], I["shares_last_year"]["value"]
            self.assertEqual(R["steps"]["shares_change_per_year"], max(w, l), t)

    def test_operating_income_of_another_year_is_unread_not_used(self):
        def stale(sec):
            sec["out"]["operating_income_audit"] = sec["out"]["operating_income_audit"][:-1]
            sec["out"]["operating_income"] = sec["out"]["operating_income"][:-1]
        I = gather("UBER", mutate_sec=stale)
        self.assertTrue(V.is_ref(I["op_income"]))
        R = V.compute(I)
        self.assertEqual(R["one_offs"]["status"], "not_checked")

    def test_uber_net_income_above_1_3_operating_income_gives_the_warning_as_first_line_after_the_answer(self):
        I, R = gathered("UBER")
        self.assertGreater(I["ni"]["value"], 1.3 * I["op_income"]["value"])
        self.assertEqual(R["one_offs"]["status"], "warning")
        self.assertIn("разовые статьи", V.render_text(R).split("\n")[1])


class TestFiscalYearAndNewerAnnual(unittest.TestCase):
    """аудит 3, пп. 1-2: прибыль на акцию и чистая прибыль -- за один ФГ; вышедший позже годовой отчёт -- отказ."""

    def test_eps_and_net_income_of_different_fiscal_years_are_a_named_refusal(self):
        # адаптер сам отбивает часть расхождений (STALE_SERIES); пин -- на собственную проверку gather для рядов,
        # которые адаптер пропустил: подменяем конец ряда чистой прибыли уже ПОСЛЕ чтения карточки.
        real = V.fc.sec_fields

        def shifted(out, facts, ef, as_of):
            F_, raw = real(out, facts, ef, as_of)
            raw["ni"][-1]["end"] = "2024-12-31"
            return F_, raw
        with mock.patch.object(V.fc, "sec_fields", shifted):
            I = gather("UBER")
        self.assertEqual(I["eps"]["refused"], "FY_MISMATCH")
        R = V.compute(I)
        assert_nothing_published(self, R)
        self.assertIn("EARNINGS_UNREAD", codes(R))
        want = "прибыль не прочитана: финансовый год прибыли на акцию (%s) и чистой прибыли (2024-12-31) не совпадают" % I["fy_end"]
        self.assertIn(want, V.render_text(R))

    def test_matching_fiscal_years_are_not_refused(self):
        I, R = gathered("UBER")
        self.assertTrue(V.ok_fact(I["eps"]))
        self.assertEqual(R["status"], "OK")

    def gather_with(self, extra):
        sec, rows, ex = load("UBER")
        return V.gather("UBER", AS_OF, ReplayWithListing(sec, extra), rows, ex)

    def test_a_newer_10k_filed_before_the_calculation_day_is_a_named_refusal_with_number_and_date(self):
        I = self.gather_with([("0000000000-26-999999", "10-K", "2026-11-20")])
        self.assertEqual(I["eps"]["refused"], "NEWER_ANNUAL")
        R = V.compute(I)
        assert_nothing_published(self, R)
        self.assertIn("прибыль не прочитана: вышел более новый годовой отчёт (0000000000-26-999999, подан 2026-11-20), в данных его ещё нет",
                      V.render_text(R))

    def test_the_latest_of_several_newer_annual_reports_is_named(self):
        I = self.gather_with([("k-a", "10-K", "2026-06-01"), ("k-b", "10-K", "2026-11-20")])
        self.assertIn("k-b", I["eps"]["reason"])

    def test_amendments_the_same_day_and_future_filings_are_not_a_newer_annual_report(self):
        sec, _, _ = load("UBER")
        filed = sec["out"]["net_income_audit"][-1]["filed"]
        for extra in ([("a", "10-K/A", "2026-11-20")], [("b", "10-K", filed)], [("c", "10-K", "2026-12-07")], [("d", "10-K", "2025-02-01")]):
            I = self.gather_with(extra)
            self.assertTrue(V.ok_fact(I["eps"]), extra)
            self.assertEqual(V.compute(I)["status"], "OK", extra)

    def test_without_a_listing_the_calculation_goes_on_and_quarterlies_are_named_unknown(self):
        I = gather("UBER")
        self.assertTrue(V.ok_fact(I["eps"]))
        R = V.compute(I)
        self.assertEqual(R["status"], "OK")
        self.assertIn("число квартальных отчётов после годового определить не удалось", V.render_text(R).lower())


class TestLawFileThroughGather(unittest.TestCase):
    def test_without_the_law_file_gather_does_not_crash_and_compute_refuses_by_name(self):
        import tempfile as _t
        old = V.ROOT
        try:
            V.ROOT = _t.mkdtemp()
            I = gather("UBER")
            self.assertIsNone(I["law"]["sha256"])
            R = V.compute(I)
            self.assertEqual(R["status"], "NOT_COMPUTED")
            self.assertIn("LAW_NOT_ACCEPTED", codes(R))
            assert_nothing_published(self, R)
        finally:
            V.ROOT = old


def base_for_tests(**over):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import test_valuation as T
    return T.base(**over)


# ----------------------------------------------------------------------------- дивиденды

class TestDividends(unittest.TestCase):
    def test_orcl_dividend_and_growth_from_the_filing(self):
        sec, _, _ = load("ORCL")
        rows = {r["end"]: r for r in sec["out"]["dps_audit"]}
        I, _ = gathered("ORCL")
        self.assertEqual(I["dps0"]["value"], rows["2026-05-31"]["val"])
        self.assertEqual(I["dps0"]["accn"], [rows["2026-05-31"]["accn"]])
        self.assertAlmostEqual(I["dps_g3"]["value"], (rows["2026-05-31"]["val"] / rows["2023-05-31"]["val"]) ** (1 / 3) - 1, places=9)
        self.assertAlmostEqual(I["dps_g5"]["value"], (rows["2026-05-31"]["val"] / rows["2021-05-31"]["val"]) ** (1 / 5) - 1, places=9)

    def test_nvda_dividend_growth_after_split_is_positive_and_matches_hand_calculation(self):
        """Адаптерный dps_series читал 0,16 -> 0,04 как спад (сплит 10:1 в окне). Свой пересчёт: ряд на базе после сплита."""
        sec, _, _ = load("NVDA")
        raw = {r["end"]: r["val"] for r in sec["out"]["dps_audit"]}
        self.assertGreater(raw["2021-01-31"], raw["2026-01-25"], "фикстура должна показывать дефект: 0,16 до сплита против 0,04 после")
        I, _ = gathered("NVDA")
        self.assertAlmostEqual(I["dps_g3"]["value"], (raw["2026-01-25"] / raw["2023-01-29"]) ** (1 / 3) - 1, places=9)
        want5 = (raw["2026-01-25"] / (raw["2021-01-31"] / 10)) ** (1 / 5) - 1
        self.assertAlmostEqual(I["dps_g5"]["value"], want5, places=9)
        self.assertGreater(I["dps_g5"]["value"], 0)

    def test_uber_reported_zero_dividend_is_a_fact_with_document(self):
        I, R = gathered("UBER")
        self.assertEqual(I["dps0"]["value"], 0.0)
        self.assertTrue(I["dps0"]["accn"])
        self.assertNotIn("origin", I["dps0"])
        self.assertEqual([a["code"] for a in R["assumptions"]], ["DIVIDEND_GROWTH_ZERO"])

    def test_no_dividend_facts_at_all_is_a_listed_assumption(self):
        def strip(sec):
            for k in ("dps", "dps_audit", "dps_series", "dividends_paid", "dividends_paid_audit"):
                sec["out"].pop(k, None)
        I = gather("UBER", mutate_sec=strip)
        self.assertEqual(I["dps0"]["origin"], "assumption")
        R = V.compute(I)
        self.assertEqual(R["status"], "OK")
        self.assertEqual(sorted(a["code"] for a in R["assumptions"]), ["DIVIDEND_GROWTH_ZERO", "DIVIDEND_ZERO_NO_FACTS"])
        for a in R["assumptions"]:
            self.assertTrue(a["text"])
        self.assertIn("Допущения", V.render_text(R))
        self.assertEqual(R["inputs"]["dividend_per_share"]["origin"], "assumption")

    def test_dividends_paid_without_per_share_fact_is_refusal_not_zero(self):
        def strip(sec):
            for k in ("dps", "dps_audit", "dps_series"):
                sec["out"].pop(k, None)
        I = gather("ORCL", mutate_sec=strip)
        self.assertEqual(I["dps0"]["refused"], "DIVIDEND_PER_SHARE_UNREAD")
        R = V.compute(I)
        self.assertIn("NO_DIVIDEND_FACT", codes(R))
        assert_nothing_published(self, R)


# ----------------------------------------------------------------------------- валюта

class TestCurrency(unittest.TestCase):
    def test_us_exchange_gives_usd_and_case_does_not_matter(self):
        for ex in ("NASDAQ", "nyse", "NYSE ARCA"):
            self.assertEqual(gather("UBER", exch=ex)["price_currency"], "USD", ex)
        I, _ = gathered("UBER")
        self.assertEqual(I["report_currency"], "USD")

    def test_foreign_or_unknown_exchange_is_refusal(self):
        for ex in ("TSE", "", "LSE"):
            I = gather("UBER", exch=ex)
            self.assertEqual(I["price_currency"]["refused"], "PRICE_CURRENCY_UNKNOWN", ex)
            R = V.compute(I)
            self.assertIn("CURRENCY_UNKNOWN", codes(R))
            assert_nothing_published(self, R)

    def test_report_currency_is_read_from_the_units_of_the_filing(self):
        def eur(sec):
            for k in ("revenue_audit", "net_income_audit"):
                for r in sec["out"][k]:
                    r["unit"] = "EUR"
        I = gather("UBER", mutate_sec=eur)
        self.assertEqual(I["report_currency"], "EUR")
        R = V.compute(I)
        self.assertIn("DIFFERENT_CURRENCIES", codes(R))

    def test_mixed_units_are_unknown_currency_with_a_reason(self):
        def mixed(sec):
            sec["out"]["revenue_audit"][-1]["unit"] = "EUR"
        I = gather("UBER", mutate_sec=mixed)
        self.assertTrue(V.is_ref(I["report_currency"]))
        self.assertEqual(I["report_currency"]["refused"], "CURRENCY_UNKNOWN")
        R = V.compute(I)
        self.assertIn("CURRENCY_UNKNOWN", codes(R))


# ----------------------------------------------------------------------------- профили тикеров

class TestTickerProfiles(unittest.TestCase):
    def test_orcl_negative_fcf_is_refused_by_the_cash_check_with_both_sums_and_their_documents(self):
        """ORCL: прибыль положительна, свободный денежный поток отрицателен -> «не рассчитано: прибыль не подтверждена деньгами»."""
        I, R = gathered("ORCL")
        self.assertLess(I["fcf"]["value"], 0)
        self.assertGreater(I["ni"]["value"], 0)
        self.assertEqual(codes(R), ["CASH_NOT_CONFIRMED"])
        reason = R["refusals"][0]["reason"]
        self.assertIn(V.usd_big(I["fcf"]["value"]), reason)
        self.assertIn(V.usd_big(I["ni"]["value"]), reason)
        self.assertTrue(I["fcf"]["accn"] and I["ni"]["accn"])
        assert_nothing_published(self, R)
        self.assertTrue(V.render_text(R).startswith("Не рассчитано: прибыль не подтверждена деньгами"))

    def test_uber_is_valued_from_earnings_only_and_the_cash_flow_is_a_check(self):
        I, R = gathered("UBER")
        self.assertEqual(R["status"], "OK", R["refusals"])
        self.assertNotIn("both_legs", R["steps"])
        self.assertGreaterEqual(R["steps"]["free_cash_flow"] * 2, R["steps"]["net_income"])
        self.assertEqual(R["inputs"]["base_per_share"]["value"], I["eps"]["value"])
        self.assertEqual(R["inputs"]["base_per_share"]["accn"], I["eps"]["accn"])

    def test_nvda_and_uber_read_operating_income_from_the_filing(self):
        for t in ("UBER", "NVDA"):
            I, R = gathered(t)
            sec, _, _ = load(t)
            self.assertEqual(I["op_income"]["value"], sec["out"]["operating_income"][-1]["val"])
            self.assertTrue(I["op_income"]["accn"], t)

    def test_ionq_without_profit_is_named_refusals_no_answer_no_prices(self):
        I, R = gathered("IONQ")
        self.assertIn("NO_EARNINGS", codes(R))
        assert_nothing_published(self, R)

    def test_gather_is_deterministic_and_offline(self):
        import socket
        with mock.patch.object(socket, "socket", side_effect=AssertionError("сеть вызвана")):
            a = gather("NVDA")
            b = gather("NVDA")
            self.assertEqual(V._hash(a), V._hash(b))
            V.compute(a)


# ----------------------------------------------------------------------------- коды отказов: каждый -- отдельный тест

class TestEachRefusalRemovesAnswer(unittest.TestCase):
    def check(self, code, **over):
        R = V.compute(base_for_tests(**over))
        self.assertIn(code, codes(R))
        assert_nothing_published(self, R)
        return R

    def test_no_price(self):
        self.check("NO_PRICE", price=V.fact(0.0, "Tiingo", "2026-12-04"))
        self.check("NO_PRICE", price=V.fact(-5.0, "Tiingo", "2026-12-04"))

    def test_price_refusal_passes_through(self):
        self.check("NO_PRICES", price=V.refusal("NO_PRICES", "Tiingo не вернул цены"))

    def test_dividend_negative(self):
        self.check("DIVIDEND_NEGATIVE", dps0=V.fact(-0.5, "SEC", "ФГ 2025-12-31", ["0000000000-26-000001"]))

    def test_currency_unknown_has_a_reason(self):
        R = self.check("CURRENCY_UNKNOWN", report_currency=None, price_currency=None)
        reason = next(x["reason"] for x in R["refusals"] if x["refused"] == "CURRENCY_UNKNOWN")
        self.assertGreater(len(reason.split(":", 1)[1].strip()), 10, reason)
        R = self.check("CURRENCY_UNKNOWN", report_currency=V.refusal("CURRENCY_UNKNOWN", "единицы разные"))
        self.assertIn("единицы разные", " ".join(x["reason"] for x in R["refusals"]))

    def test_selftest_failed(self):
        real = V.dos.load_ivc()

        def broken(inp):
            r = real(inp)
            r["intrinsic_value"] = r["intrinsic_value"] + 5.0        # итог не сходится с суммой частей
            return r
        R = V.compute(base_for_tests(), ivc=broken)
        self.assertEqual(codes(R), ["SELFTEST_FAILED"])
        assert_nothing_published(self, R)

    def test_ivc_flags(self):
        real = V.dos.load_ivc()

        def flagged(inp):
            r = real(inp)
            r["flags"] = ["SOME_FLAG"]
            return r
        R = V.compute(base_for_tests(), ivc=flagged)
        self.assertIn("IVC_FLAGS", codes(R))
        assert_nothing_published(self, R)

        def failed_selftest(inp):
            r = real(inp)
            r["self_tests"] = dict(r["self_tests"], iv_recompute_ok=False)
            return r
        R = V.compute(base_for_tests(), ivc=failed_selftest)
        self.assertIn("IVC_FLAGS", codes(R))
        assert_nothing_published(self, R)

    def test_sec_refusal_is_one_reason_not_one_per_input(self):
        bad = V.refusal("SEC_UNAVAILABLE", "SEC не прочитан")
        I = base_for_tests(sec_refusal=bad, eps=bad, ni=bad, fcf=bad, rev_cagr_3y=bad, rev_cagr_5y=bad, shares_window=bad, shares_last_year=bad, dps0=bad,
                           dps_g3=bad, dps_g5=bad, report_currency=bad, pe_5y=[], pe_10y=[])
        R = V.compute(I)
        self.assertEqual(codes(R), ["SEC_UNAVAILABLE"])
        assert_nothing_published(self, R)

    def test_sec_refusal_from_gather_when_adapter_fails(self):
        def boom(sec):
            sec["out"] = {"_errors": {"adapter": "нет связи"}}
            sec["facts"] = None
        I = gather("UBER", mutate_sec=boom)
        self.assertTrue(V.is_ref(I.get("sec_refusal")))
        R = V.compute(I)
        self.assertEqual(len(R["refusals"]), 1)
        assert_nothing_published(self, R)

    def test_no_shares_history(self):
        self.check("NO_SHARES_HISTORY", shares_window=V.refusal("MISSING_INPUT", "нет ряда"))

    def test_short_shares_history_keeps_its_own_code(self):
        self.check("SHARES_HISTORY_SHORT", shares_window=V.refusal("SHARES_HISTORY_SHORT", "мало истории числа акций"))


# ----------------------------------------------------------------------------- защита п. 0.5 на JSON и провенанс

class TestJsonGuardAndProvenance(unittest.TestCase):
    def test_output_without_document_numbers_is_blocked_in_compute_itself(self):
        R = V.compute(base_for_tests(eps=V.fact(5.0, "SEC", "ФГ 2025-12-31", [])))
        self.assertIn("PUBLISH_GUARD_BLOCKED", codes(R))
        assert_nothing_published(self, R)

    def test_tampered_ok_result_cannot_reach_json_with_an_answer(self):
        I, R = gathered("UBER")
        self.assertEqual(R["status"], "OK")
        R["inputs"]["growth_rate"]["accn"] = []          # потерян номер документа
        jtext, ttext = V.render_outputs(R)
        J = json.loads(jtext)
        self.assertEqual(J["status"], "NOT_COMPUTED")
        self.assertIsNone(J["buy_prices"])
        self.assertTrue(any(x["refused"] == "PUBLISH_GUARD_BLOCKED" for x in J["refusals"]))
        self.assertTrue(ttext.startswith("Не рассчитано"))

    def test_non_ok_result_with_leftover_answer_is_cleaned(self):
        I, R = gathered("UBER")
        R["status"] = "NOT_COMPUTED"                      # статус «не рассчитано», но ответ и цены остались
        J = json.loads(V.render_outputs(R)[0])
        self.assertEqual(J["answer"], "NOT_COMPUTED")
        self.assertIsNone(J["buy_prices"])
        self.assertIsNone(J["thresholds"])

    def test_derived_inputs_carry_the_documents_of_their_source_facts(self):
        for t in ("NVDA", "UBER"):
            I, R = gathered(t)
            inp = R["inputs"]
            self.assertEqual(inp["base_per_share"]["accn"], I["eps"]["accn"], t)
            self.assertEqual(inp["net_income"]["accn"], I["ni"]["accn"], t)
            self.assertEqual(inp["free_cash_flow"]["accn"], I["fcf"]["accn"], t)
            self.assertEqual(set(inp["growth_rate"]["accn"]), set(I["rev_cagr_3y"]["accn"]) | set(I["rev_cagr_5y"]["accn"]), t)
            pe_acc = set()
            for p in I["pe_points"]:
                pe_acc |= set(p["accn"])
            self.assertEqual(set(inp["exit_multiple"]["accn"]), pe_acc, t)
            for k in V.REPORT_INPUTS:
                x = inp[k]
                self.assertTrue(x["accn"] or x.get("origin") == "assumption", (t, k))

    def test_dividend_growth_documents_come_from_the_dividend_facts(self):
        I, R = gathered("NVDA")
        want = set(I["dps_g3"]["accn"]) | set(I["dps_g5"]["accn"])
        self.assertEqual(set(R["inputs"]["dividend_growth"]["accn"]), want)
        self.assertEqual(R["inputs"]["dividend_growth"]["origin"], "derived")

    def test_assumption_input_is_labelled_not_passed_as_a_measurement(self):
        I, R = gathered("UBER")
        x = R["inputs"]["dividend_growth"]
        self.assertEqual(x["origin"], "assumption")
        self.assertEqual(x["value"], 0.0)
        self.assertTrue(x["note"])
        self.assertEqual(x["accn"], [])
        self.assertTrue(V.can_publish(R)[0])
        R["assumptions"] = []                              # допущение не названо в выходе -> защита не пускает
        self.assertFalse(V.can_publish(R)[0])

    def test_guard_requires_a_document_for_every_reported_number(self):
        I, R = gathered("NVDA")
        for k in V.REPORT_INPUTS:
            R2 = copy.deepcopy(R)
            R2["inputs"][k]["accn"] = []
            self.assertFalse(V.can_publish(R2)[0], k)

    def test_guard_requires_every_pe_point_document_and_freshness(self):
        I, R = gathered("NVDA")
        for mut in (lambda r: r["pe_points"]["detail"][0].update(accn=[]),
                    lambda r: r["pe_points"]["detail"][0].update(price_date=None),
                    lambda r: r["pe_points"].update(price_freshness_days=None),
                    lambda r: r["pe_points"]["detail"][0].update(pe=r["pe_points"]["detail"][0]["pe"] * 2)):
            R2 = copy.deepcopy(R)
            mut(R2)
            self.assertFalse(V.can_publish(R2)[0])
        R2 = copy.deepcopy(R)       # отсутствие допуска -- своя причина, а не только «не равен закону»
        R2["pe_points"]["price_freshness_days"] = None
        self.assertTrue(any("нет допуска свежести" in w for w in V.can_publish(R2)[1]))

    def test_published_tolerance_differing_from_the_constant_blocks_publication(self):
        """В выходе 10 при константе 5 (и любое другое число, и строка) -- защита не пропускает."""
        I, R = gathered("NVDA")
        self.assertTrue(V.can_publish(R)[0])
        for bad in (10, 4, 6, 0, V.PE_PRICE_MAX_AGE_DAYS + 1):
            R2 = copy.deepcopy(R)
            R2["pe_points"]["price_freshness_days"] = bad
            ok, why = V.can_publish(R2)
            self.assertFalse(ok, bad)
            self.assertTrue(any("не равен закону" in w for w in why), (bad, why))
        J = json.loads(V.render_outputs(R)[0])
        self.assertEqual(J["pe_points"]["price_freshness_days"], 5)

    def test_guard_recomputes_exit_multiple_from_points(self):
        I, R = gathered("NVDA")
        self.assertTrue(V.can_publish(R)[0])
        R["inputs"]["exit_multiple"]["value"] = 25.0       # множитель не из медиан точек
        self.assertFalse(V.can_publish(R)[0])


# ----------------------------------------------------------------------------- запись файлов

class TestWriteOrder(unittest.TestCase):
    def run_main(self, out_dir, ticker="UBER"):
        sec, rows, exch = load(ticker)
        env = {"TIINGO_TOKEN": "x", "SEC_USER_AGENT": "test test@example.com"}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(V, "tiingo_rows", return_value=rows), mock.patch.object(V, "tiingo_exchange", return_value=exch), \
                mock.patch.object(fc, "LiveSource", side_effect=lambda as_of: Replay(sec)):
            return V.main([ticker, "--as-of", AS_OF, "--out-dir", out_dir])

    def names(self, d):
        return sorted(os.listdir(d))

    def test_both_files_appear_and_json_matches_text(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_main(d), 0)
            self.assertEqual(self.names(d), ["UBER_2026-12-06_valuation.json", "UBER_2026-12-06_valuation.txt"])
            J = json.load(open(os.path.join(d, "UBER_2026-12-06_valuation.json"), encoding="utf-8"))
            T = open(os.path.join(d, "UBER_2026-12-06_valuation.txt"), encoding="utf-8").read()
            self.assertEqual(J["status"], "OK")
            self.assertIn(V.usd(J["intrinsic_value"]), T)

    def test_finished_pair_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            self.run_main(d)
            before = {n: open(os.path.join(d, n), "rb").read() for n in self.names(d)}
            self.assertEqual(self.run_main(d), 3)
            self.assertEqual(before, {n: open(os.path.join(d, n), "rb").read() for n in self.names(d)})

    def test_rerun_after_a_broken_run_replaces_the_orphan(self):
        for orphan in ("json", "txt"):
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "UBER_2026-12-06_valuation." + orphan)
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write("остаток сорванного прогона")
                self.assertEqual(self.run_main(d), 0)
                self.assertEqual(self.names(d), ["UBER_2026-12-06_valuation.json", "UBER_2026-12-06_valuation.txt"])
                with open(p, encoding="utf-8") as fh:
                    self.assertNotIn("остаток", fh.read())

    def test_text_that_fails_to_render_leaves_no_files(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(V, "render_text", side_effect=ValueError("блок длиннее 25 строк")):
                with self.assertRaises(ValueError):
                    self.run_main(d)
            self.assertEqual(self.names(d), [])

    def test_failure_while_writing_the_second_file_leaves_neither(self):
        with tempfile.TemporaryDirectory() as d:
            jp, tp = os.path.join(d, "a.json"), os.path.join(d, "a.txt")
            os.mkdir(tp + ".tmp")                          # запись второго файла невозможна
            with self.assertRaises(OSError):
                V.write_pair(jp, tp, "{}", "текст")
            os.rmdir(tp + ".tmp")
            self.assertEqual(self.names(d), [])

    def test_refused_result_is_written_as_not_computed_in_both_files(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_main(d, "IONQ"), V.EXIT_NOT_COMPUTED)
            J = json.load(open(os.path.join(d, "IONQ_2026-12-06_valuation.json"), encoding="utf-8"))
            self.assertEqual(J["answer"], "NOT_COMPUTED")
            self.assertIsNone(J["buy_prices"])
            self.assertTrue(open(os.path.join(d, "IONQ_2026-12-06_valuation.txt"), encoding="utf-8").read().startswith("Не рассчитано"))


# ----------------------------------------------------------------------------- аудит #563: лазейка допущений, свежесть цены, коды, единственный путь

def uber_with_both_assumptions():
    """UBER без всех фактов о дивидендах: оба допущения (DIVIDEND_ZERO_NO_FACTS и DIVIDEND_GROWTH_ZERO) в выходе."""
    def strip(sec):
        for k in ("dps", "dps_audit", "dps_series", "dividends_paid", "dividends_paid_audit"):
            sec["out"].pop(k, None)
    return V.compute(gather("UBER", mutate_sec=strip))


def assumption_entry(code):
    return {"code": code, "text": "допущение, названное словами"}


class TestAssumptionLoophole(unittest.TestCase):
    """Допущение допустимо ровно для двух входов и только под их точным кодом; всё остальное из отчётности требует номер документа."""
    FOREIGN = ("base_per_share", "growth_rate", "exit_multiple", "shares_change")

    def test_each_of_the_two_pairs_passes_with_its_exact_code(self):
        R = uber_with_both_assumptions()
        self.assertEqual(R["status"], "OK")
        self.assertEqual(R["inputs"]["dividend_per_share"]["origin"], "assumption")
        self.assertEqual(R["inputs"]["dividend_growth"]["origin"], "assumption")
        self.assertEqual(V.can_publish(R), (True, []))
        I, R1 = gathered("UBER")                       # только рост дивиденда -- допущение (дивиденд -- факт с документом)
        self.assertEqual(R1["inputs"]["dividend_growth"]["origin"], "assumption")
        self.assertEqual(V.can_publish(R1), (True, []))

    def test_every_other_report_input_marked_assumption_is_never_accepted(self):
        """Ни с каким кодом из закона, ни с номером документа, ни без, ни с нулевым значением: пометка «допущение» на чужом входе не принимается."""
        for t in ("UBER", "NVDA"):
            I, R = gathered(t)
            for k in self.FOREIGN:
                for keep_accn in (True, False):
                    for zero in (True, False):
                        for code in ("DIVIDEND_GROWTH_ZERO", "DIVIDEND_ZERO_NO_FACTS", "ANY_CODE"):
                            R2 = copy.deepcopy(R)
                            R2["inputs"][k]["origin"] = "assumption"
                            R2["inputs"][k]["note"] = "названо словами"
                            if zero:
                                R2["inputs"][k]["value"] = 0.0      # чтобы запрет держала именно проверка входа и кода, а не значение
                            if not keep_accn:
                                R2["inputs"][k]["accn"] = []
                            R2["assumptions"] = [assumption_entry(code)]
                            ok, why = V.can_publish(R2)
                            self.assertFalse(ok, (t, k, keep_accn, zero, code))
                            if zero and k != "exit_multiple":       # у exit_multiple значение ещё и не сходится с медианами точек
                                self.assertTrue(any("допущение разрешено только" in w for w in why), (t, k, why))

    def test_inputs_outside_the_report_list_cannot_be_assumptions_either(self):
        I, R = gathered("UBER")
        for k in ("price", "hurdle"):
            R2 = copy.deepcopy(R)
            R2["inputs"][k]["origin"] = "assumption"
            R2["inputs"][k]["note"] = "названо словами"
            R2["assumptions"] = [assumption_entry("DIVIDEND_GROWTH_ZERO"), assumption_entry("DIVIDEND_ZERO_NO_FACTS")]
            self.assertFalse(V.can_publish(R2)[0], k)

    def test_the_other_pairs_code_does_not_unlock_an_input(self):
        R = uber_with_both_assumptions()
        for k, only in (("dividend_per_share", "DIVIDEND_GROWTH_ZERO"), ("dividend_growth", "DIVIDEND_ZERO_NO_FACTS")):
            self.assertEqual(R["inputs"][k]["origin"], "assumption")
            R2 = copy.deepcopy(R)
            R2["assumptions"] = [assumption_entry(only)]      # коды записаны буквами, а не из V.ALLOWED_ASSUMPTIONS: карта не проверяет сама себя
            ok, why = V.can_publish(R2)
            self.assertFalse(ok, k)
            self.assertTrue(any("допущение во входе %s" % k in w for w in why), (k, why))

    def test_an_assumption_without_its_code_text_or_note_or_with_a_nonzero_value_is_blocked(self):
        R = uber_with_both_assumptions()
        for k in ("dividend_per_share", "dividend_growth"):
            for mut in (lambda r: r["assumptions"].clear(),
                        lambda r: [a.update(code="") for a in r["assumptions"]],
                        lambda r: [a.update(text="") for a in r["assumptions"]],
                        lambda r: r["inputs"][k].update(note=""),
                        lambda r: r["inputs"][k].update(value=0.5)):
                R2 = copy.deepcopy(R)
                mut(R2)
                self.assertFalse(V.can_publish(R2)[0], k)

    def test_foreign_assumption_cannot_reach_the_json_through_compute_or_render(self):
        I, R = gathered("NVDA")
        R["inputs"]["growth_rate"].update(origin="assumption", accn=[], note="допущение")
        R["assumptions"] = [assumption_entry("DIVIDEND_GROWTH_ZERO")]
        J = json.loads(V.render_outputs(R)[0])
        self.assertEqual(J["answer"], "NOT_COMPUTED")
        self.assertIsNone(J["buy_prices"])


class TestPriceFreshnessGuard(unittest.TestCase):
    """Цена точки P/E: не позже конца ФГ и не раньше чем за 5 календарных дней до него -- проверяет защита, а не сбор."""

    def with_age(self, days):
        I, R = gathered("NVDA")
        pt = R["pe_points"]["detail"][0]
        end = V.dt.date.fromisoformat(pt["fy_end"])
        pt["price_date"] = (end - V.dt.timedelta(days=days)).isoformat()
        return R

    def test_ages_0_to_5_days_pass_6_and_after_the_year_end_do_not(self):
        for age in (0, 1, 5):
            self.assertTrue(V.can_publish(self.with_age(age))[0], age)
        for age in (6, 30, -1, -400):
            ok, why = V.can_publish(self.with_age(age))
            self.assertFalse(ok, age)
            self.assertTrue(any("не свежая" in w for w in why), (age, why))

    def test_unreadable_dates_are_blocked_not_treated_as_fresh(self):
        for bad in ("вчера", "2026-13-45", 20261231):
            R = self.with_age(0)
            R["pe_points"]["detail"][0]["price_date"] = bad
            self.assertFalse(V.can_publish(R)[0], bad)

    def test_a_stale_point_cannot_reach_the_json_with_an_answer(self):
        J = json.loads(V.render_outputs(self.with_age(6))[0])
        self.assertEqual(J["answer"], "NOT_COMPUTED")
        self.assertTrue(any(x["refused"] == "PUBLISH_GUARD_BLOCKED" for x in J["refusals"]))

    def test_all_recorded_points_of_the_four_tickers_satisfy_the_rule(self):
        for t in ("NVDA", "UBER", "ORCL", "IONQ"):
            I, _ = gathered(t)
            for pt in I["pe_points"]:
                age = (V.dt.date.fromisoformat(pt["fy_end"]) - V.dt.date.fromisoformat(pt["price_date"])).days
                self.assertTrue(0 <= age <= 5, (t, pt["fy_end"], age))


class TestExitCodesAndHelp(unittest.TestCase):
    def test_not_computed_has_its_own_code_distinct_from_launch_errors(self):
        launch_errors = {V.EXIT_NO_ENV, V.EXIT_PAIR_EXISTS, 2}       # 2 -- и ошибка аргументов argparse
        self.assertNotIn(V.EXIT_NOT_COMPUTED, launch_errors)
        self.assertNotEqual(V.EXIT_NOT_COMPUTED, V.EXIT_OK)
        self.assertEqual(len({V.EXIT_OK, V.EXIT_NOT_COMPUTED, V.EXIT_NO_ENV, V.EXIT_PAIR_EXISTS}), 4)

    def test_main_returns_that_code_for_not_computed_and_ok_for_computed(self):
        t = TestWriteOrder()
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(t.run_main(d, "IONQ"), V.EXIT_NOT_COMPUTED)
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(t.run_main(d, "UBER"), V.EXIT_OK)
            self.assertEqual(t.run_main(d, "UBER"), V.EXIT_PAIR_EXISTS)
        with mock.patch.dict(os.environ, {"TIINGO_TOKEN": "", "SEC_USER_AGENT": ""}), tempfile.TemporaryDirectory() as d:
            self.assertEqual(V.main(["UBER", "--as-of", AS_OF, "--out-dir", d]), V.EXIT_NO_ENV)
            self.assertEqual(os.listdir(d), [])

    def test_help_describes_every_exit_code(self):
        p = subprocess.run([sys.executable, os.path.join(REPO, "tools", "valuation.py"), "--help"], capture_output=True, text=True,
                           cwd=tempfile.gettempdir(), timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr[-300:])
        for code in (V.EXIT_OK, V.EXIT_NOT_COMPUTED, V.EXIT_NO_ENV, V.EXIT_PAIR_EXISTS):
            self.assertRegex(p.stdout, r"(?m)^\s+%d\s" % code)
        self.assertIn("НЕ РАССЧИТАНО", p.stdout)
        self.assertIn("не ошибка запуска", p.stdout)

    def test_failure_to_place_the_second_file_leaves_neither(self):
        with tempfile.TemporaryDirectory() as d:
            jp, tp = os.path.join(d, "a.json"), os.path.join(d, "a.txt")
            real, calls = os.replace, []

            def flaky(src, dst):
                calls.append(dst)
                if len(calls) == 2:
                    raise OSError("диск")
                return real(src, dst)
            with mock.patch.object(V.os, "replace", side_effect=flaky):
                with self.assertRaises(OSError):
                    V.write_pair(jp, tp, "{}", "текст")
            self.assertEqual(os.listdir(d), [])


class TestOnlyPublicationPath(unittest.TestCase):
    """JSON с ответом и ценами нельзя получить в обход compute() и защиты (аудит #563, п. 10)."""

    def test_json_text_is_built_in_exactly_one_function_and_compute_returns_only_guarded_results(self):
        import ast
        with open(os.path.join(REPO, "tools", "valuation.py"), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        callers = {}
        for fn in [n for n in tree.body if isinstance(n, ast.FunctionDef)]:
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("dumps", "dump"):
                    callers.setdefault(fn.name, []).append(n)
        self.assertEqual(sorted(callers), ["_hash", "compute", "render_outputs"], sorted(callers))
        for n in callers["compute"]:      # в compute json.dumps только собирает пометки к фактам (gd, md), не сам результат R
            self.assertTrue(isinstance(n.args[0], ast.Name) and n.args[0].id in ("gd", "md"), ast.dump(n)[:100])
        self.assertTrue(all(n.func.attr == "dumps" for v in callers.values() for n in v))
        comp = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "compute")
        for r in [n for n in ast.walk(comp) if isinstance(n, ast.Return)]:
            self.assertTrue(isinstance(r.value, ast.Call) and r.value.func.id in ("guarded", "_finish_refused"), ast.dump(r)[:120])
        ro = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "render_outputs")
        self.assertIn("guarded", [n.func.id for n in ast.walk(ro) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)])

    def test_every_tampering_of_a_good_result_either_stays_blocked_or_passes_the_guard_itself(self):
        """Свойство: если в JSON есть ответ и цены -- результат, прочитанный из этого JSON, проходит can_publish."""
        I, R0 = gathered("NVDA")
        tamperings = [lambda r: r["inputs"].pop(k) for k in V.REQUIRED_INPUTS]
        tamperings += [lambda r, k=k: r["inputs"][k].update(accn=[]) for k in V.REPORT_INPUTS]
        tamperings += [lambda r: r.update(refusals=[V.refusal("X", "y")]), lambda r: r.update(law={}), lambda r: r.update(answer="BUY"),
                       lambda r: r.update(buy_prices={"10": 1.0, "20": 1.0, "30": 1.0}), lambda r: r["pe_points"].update(detail=[]),
                       lambda r: r["pe_points"]["detail"][1].update(price_date="2000-01-01"),
                       lambda r: r["inputs"]["shares_change"].update(origin="assumption"),
                       lambda r: r["inputs"]["growth_rate"].update(origin="assumption")]
        blocked = 0
        for mut in tamperings:
            R = copy.deepcopy(R0)
            mut(R)
            J = json.loads(V.render_outputs(R)[0])
            if J["answer"] != "NOT_COMPUTED" or J["buy_prices"] is not None:
                self.assertTrue(V.can_publish(J)[0])
            else:
                blocked += 1
                self.assertIsNone(J["intrinsic_value"])
                self.assertIsNone(J["thresholds"])
        self.assertGreater(blocked, len(V.REQUIRED_INPUTS))     # проверка не вырождена: большинство подделок действительно заблокировано

    def test_main_writes_not_computed_when_compute_returns_an_unguarded_looking_result(self):
        """Что бы ни вернул расчёт, файл на диск идёт только через render_outputs: ответ без документов в JSON не попадёт."""
        I, R = gathered("UBER")
        R["inputs"]["base_per_share"]["accn"] = []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(V, "compute", return_value=R):
            code = TestWriteOrder().run_main(d, "UBER")
            J = json.load(open(os.path.join(d, "UBER_2026-12-06_valuation.json"), encoding="utf-8"))
            T = open(os.path.join(d, "UBER_2026-12-06_valuation.txt"), encoding="utf-8").read()
        self.assertEqual(code, V.EXIT_NOT_COMPUTED)
        self.assertEqual(J["answer"], "NOT_COMPUTED")
        self.assertIsNone(J["buy_prices"])
        self.assertTrue(T.startswith("Не рассчитано"))

    def test_guard_that_says_no_leaves_no_answer_anywhere(self):
        I, R = gathered("UBER")
        with mock.patch.object(V, "can_publish", return_value=(False, ["запрет"])):
            R2 = V.compute(copy.deepcopy(I))
            J = json.loads(V.render_outputs(copy.deepcopy(R))[0])
        for X in (R2, J):
            self.assertEqual(X["answer"], "NOT_COMPUTED")
            self.assertIsNone(X["buy_prices"])


class TestFixtureRecorder(unittest.TestCase):
    """tests/fixtures/valuation/record_fixtures.py лежит рядом с фикстурами и проверяет их офлайн (аудит #563, п. 3)."""
    SCRIPT = os.path.join(FIX, "record_fixtures.py")

    def run_script(self, *args, env=None):
        e = {k: v for k, v in os.environ.items() if k not in ("TIINGO_TOKEN", "SEC_USER_AGENT")}
        e.update(env or {})
        return subprocess.run([sys.executable, self.SCRIPT] + list(args), capture_output=True, text=True, env=e, cwd=tempfile.gettempdir(), timeout=300)

    def test_the_committed_fixtures_pass_the_offline_check(self):
        p = self.run_script("--check")
        self.assertEqual(p.returncode, 0, p.stderr[-600:])
        for t in ("IONQ", "NVDA", "ORCL", "UBER"):
            self.assertIn("%s_20261206: прошёл" % t, p.stdout)
        self.assertIn("комплектов проверено: 4", p.stdout)

    def test_a_directory_without_fixtures_is_a_refusal_not_a_pass(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.run_script("--check", "--dir", d)
        self.assertEqual(p.returncode, 2)
        self.assertNotIn("прошёл", p.stdout)

    def test_a_broken_price_row_fails_the_check_by_name(self):
        with tempfile.TemporaryDirectory() as d:
            for k in ("sec", "px"):
                with open(os.path.join(FIX, "UBER_20261206_%s.json" % k), encoding="utf-8") as fh:
                    data = json.load(fh)
                if k == "px":
                    data["rows"]["2019-05-10"] = [None, 1.0]
                with open(os.path.join(d, "UBER_20261206_%s.json" % k), "w", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False)
            p = self.run_script("--check", "--dir", d)
        self.assertEqual(p.returncode, 1)
        self.assertIn("2019-05-10", p.stderr)

    def test_trim_keeps_tags_named_in_the_code_and_drops_the_rest(self):
        sys.path.insert(0, FIX)
        try:
            import record_fixtures as RF
        finally:
            sys.path.remove(FIX)
        facts = {"cik": 1, "facts": {"us-gaap": {"NetIncomeLoss": {"units": {}}, "TagNobodyReads": {"units": {}}}, "dei": {}}}
        out = RF.trim(facts)
        self.assertEqual(sorted(out["facts"]["us-gaap"]), ["NetIncomeLoss"])
        self.assertIn("TagNobodyReads", facts["facts"]["us-gaap"], "исходный объект не меняется")

    def test_recording_without_credentials_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.run_script("NVDA", "--as-of", AS_OF, "--out-dir", d)
            self.assertEqual(os.listdir(d), [])
        self.assertEqual(p.returncode, 2)


# ----------------------------------------------------------------------------- ИИ не вызывается

MODEL_CLIENTS = ("anthropic", "openai", "google.generativeai", "google.genai", "genai", "mistralai", "cohere", "ollama", "langchain",
                 "llm_clients")


class TestNoAI(unittest.TestCase):
    def test_importing_and_running_loads_no_model_client_module(self):
        """Не по строкам импорта, а по тому, что реально загружено: импорт модуля и расчёт на фикстуре в чистом процессе."""
        code = ("import sys, json; sys.path[:0] = [%r, %r]\n"
                "import valuation as V\n"
                "import test_valuation_live as T\n"
                "I = T.gather('UBER'); V.compute(I)\n"
                "print(json.dumps(sorted(sys.modules)))\n") % (os.path.join(REPO, "tools"), os.path.dirname(os.path.abspath(__file__)))
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tempfile.gettempdir(), timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr[-500:])
        mods = json.loads(p.stdout.strip().splitlines()[-1])
        bad = [m for m in mods if any(m == c or m.startswith(c + ".") for c in MODEL_CLIENTS)]
        self.assertEqual(bad, [])

    def test_only_the_price_host_is_ever_addressed(self):
        import ast
        with open(os.path.join(REPO, "tools", "valuation.py"), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        urls = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and "://" in n.value]
        self.assertTrue(urls)
        for u in urls:
            self.assertTrue(u.startswith("https://api.tiingo.com/"), u)


if __name__ == "__main__":
    unittest.main()
