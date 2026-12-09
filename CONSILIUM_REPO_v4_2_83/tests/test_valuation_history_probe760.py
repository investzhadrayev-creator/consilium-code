"""tools/valuation_history.py -- доработка по карточке #760: остаток аудита #706, ключи --print-report / --from-raw / --tiingo-max, ленивый meta,
слова причин в отчёте пробы. Всё на искусственных данных (ни сети, ни единой настоящей цифры). К каждому пину есть мутация vh760-* в tools/mutation_probe.py.
"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_valuation_history import COMPANIES, FakeSource, ProbeSource, book, cell, hfacts, hsubs  # noqa: E402
import valuation_history as H  # noqa: E402
import valuation_v4 as V  # noqa: E402


def probe_main(extra, src=None, env=None):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(H, "LiveSource", return_value=src or ProbeSource()), redirect_stdout(out), redirect_stderr(err):
        rc = H.main(["selftest", "--tickers", "ZZZA,ZZZB"] + extra)
    return rc, out.getvalue(), err.getvalue()


class TestPanelAndCellSurviveToolErrors(unittest.TestCase):
    def test_a_failing_filter_in_the_panel_is_an_error_of_that_row_not_a_crash_and_reports_stay_unknown(self):
        with mock.patch.object(H, "filter_facts", side_effect=RuntimeError("сломан фильтр")):
            rec, att = H.panel_for("T", hfacts(), hsubs(), book(), "NASDAQ", [])
        self.assertFalse(att["ok"])
        self.assertIn("сломан фильтр", att["error"])
        self.assertIsNone(rec["reports"])                 # неизвестно, не 0
        self.assertIn("ошибка расчёта", rec["why"])

    def test_a_failing_report_count_in_the_panel_is_an_error_of_that_row(self):
        with mock.patch.object(H, "count_10k_reports", side_effect=RuntimeError("сломан счёт")):
            rec, att = H.panel_for("T", hfacts(), hsubs(), book(), "NASDAQ", [])
        self.assertFalse(att["ok"])
        self.assertIsNone(rec["reports"])

    def test_a_company_with_unknown_report_count_is_excluded_from_the_lists_and_printed_without_crash(self):
        with mock.patch.object(H, "count_10k_reports", side_effect=RuntimeError("x")):
            res, _ = H.run_check(FakeSource(), {c["ticker"]: c for c in COMPANIES})
        self.assertEqual(sorted(res["lists"]["excluded_7_5"]), sorted(H.TICKERS))
        self.assertEqual(sum(1 for a in res["attempts"] if not a["ok"]), 34)
        text = H.render_report({k: v for k, v in res.items() if k != "_inputs"}, {"commit": "x"})
        self.assertIn("не определено | ошибка расчёта", text)

    def test_a_failing_undated_count_is_a_calc_error_of_the_row_and_the_run_goes_on(self):
        with mock.patch.object(H, "count_undated", side_effect=RuntimeError("сломан счёт без дат")):
            r, _, att = cell()
        self.assertFalse(att["ok"])
        self.assertTrue(r["calc_error"])
        self.assertEqual(r["group"], H.G_NC)
        self.assertIsNone(r["undated"])                   # неизвестно, не {facts: 0}
        with mock.patch.object(H, "count_undated", side_effect=RuntimeError("x")):
            res, _ = H.run_check(FakeSource(), {c["ticker"]: c for c in COMPANIES})
        self.assertEqual(len(res["dates"][H.D1]["rows"]), 34)
        self.assertTrue(any("сломан" in d or "x" in d for d in res["deviations"]))


class TestPrintReportKey(unittest.TestCase):
    def test_the_whole_report_goes_to_stdout_after_it_is_written(self):
        with tempfile.TemporaryDirectory() as d:
            rc, out, _ = probe_main(["--out", d, "--print-report"])
            written = open(os.path.join(d, "REPORT.md"), encoding="utf-8").read()
        self.assertEqual(rc, 0)
        self.assertGreater(written.count("\n"), 60)       # длиннее первых 60 строк, которые печатал рабочий процесс
        self.assertIn(written, out)
        self.assertIn(written.splitlines()[-1], out)

    def test_without_the_key_the_report_is_not_printed(self):
        with tempfile.TemporaryDirectory() as d:
            _, out, _ = probe_main(["--out", d])
        self.assertNotIn("## Вывод", out)


class TestFromRawKey(unittest.TestCase):
    def two_runs(self, tamper=None, drop=None, nosum=None):
        a, b = tempfile.mkdtemp(), tempfile.mkdtemp()
        probe_main(["--out", a])
        mp = os.path.join(a, "fetch_manifest.json")
        man = json.load(open(mp, encoding="utf-8"))
        for f in man["fetched"]:
            f["fetched_at"] = "2020-01-01T00:00:00+00:00"          # метка прошлого запуска: воспроизведение обязано сохранить её, а не писать «сейчас»
            if f["name"] == nosum:
                f.pop("sha256", None)                                # описью без контрольной суммы файла
        json.dump(man, open(mp, "w", encoding="utf-8"))
        if tamper:
            with open(os.path.join(a, "raw", tamper + ".json"), "ab") as fh:
                fh.write(b" ")
        if drop:
            os.remove(os.path.join(a, "raw", drop + ".json"))
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("сеть")), mock.patch.dict(os.environ, {}, clear=True), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            rc = H.main(["selftest", "--tickers", "ZZZA,ZZZB", "--out", b, "--from-raw", a])
        return a, b, rc, err.getvalue()

    def test_a_run_from_saved_answers_gives_the_same_result_without_network_or_tokens(self):
        a, b, rc, _ = self.two_runs()
        self.assertEqual(rc, 0)
        ra, rb = (json.load(open(os.path.join(x, "result.json"), encoding="utf-8")) for x in (a, b))
        self.assertEqual(ra, rb)
        ma, mb = (json.load(open(os.path.join(x, "fetch_manifest.json"), encoding="utf-8"))["fetched"] for x in (a, b))
        self.assertEqual([(f["name"], f["sha256"], f["fetched_at"]) for f in ma], [(f["name"], f["sha256"], f["fetched_at"]) for f in mb])

    def test_a_tampered_saved_answer_is_an_error_not_a_silent_read(self):
        _, b, _, _ = self.two_runs(tamper="tiingo_prices_ZZZA")
        res = json.load(open(os.path.join(b, "result.json"), encoding="utf-8"))
        self.assertTrue(any("контрольная сумма" in d for d in res["deviations"]))

    def test_a_missing_saved_answer_is_an_error_naming_it_not_an_empty_answer(self):
        _, b, _, _ = self.two_runs(drop="sec_facts_7001")
        res = json.load(open(os.path.join(b, "result.json"), encoding="utf-8"))
        self.assertTrue(any("sec_facts_7001" in d for d in res["deviations"]))

    def test_a_saved_answer_without_a_checksum_is_a_named_error_for_that_file_not_a_silent_read(self):
        _, b, rc, _ = self.two_runs(nosum="tiingo_prices_ZZZA")
        res = json.load(open(os.path.join(b, "result.json"), encoding="utf-8"))
        self.assertEqual(rc, 4)                                     # прогон завершён, отклонение названо
        self.assertTrue(any("RAW_NO_CHECKSUM" in d and "tiingo_prices_ZZZA" in d for d in res["deviations"]))

    def test_a_missing_checksum_of_the_benchmark_or_of_a_submissions_list_stops_the_run(self):
        for name in ("tiingo_prices_VOO", "sec_subs_7001"):
            _, _, rc, err = self.two_runs(nosum=name)
            self.assertEqual(rc, 2, name)
            self.assertIn("RAW_NO_CHECKSUM", err, name)

    def test_a_tampered_benchmark_or_submissions_list_stops_the_run(self):
        for name in ("tiingo_prices_VOO", "sec_subs_7001"):
            _, _, rc, err = self.two_runs(tamper=name)
            self.assertEqual(rc, 2, name)
            self.assertIn("RAW_CHECKSUM_MISMATCH", err, name)

    def test_the_output_folder_cannot_be_the_source_folder(self):
        a = tempfile.mkdtemp()
        probe_main(["--out", a])
        with redirect_stderr(io.StringIO()) as err:
            rc = H.main(["selftest", "--tickers", "ZZZA,ZZZB", "--out", a, "--from-raw", a])
        self.assertEqual(rc, 2)
        self.assertIn("RAW_OUT_SAME", err.getvalue())

    def test_a_folder_without_a_manifest_refuses(self):
        with self.assertRaises(H.NamedRefusal) as cm:
            H.RawSource(tempfile.mkdtemp())
        self.assertEqual(cm.exception.code, "RAW_MANIFEST_MISSING")


class TestTiingoCap(unittest.TestCase):
    def live(self, cap):
        return H.LiveSource(sec_ua="x y@z.org", token="TOK", pause=0, tiingo_max=cap)

    def test_over_the_cap_no_request_leaves_and_the_reason_is_named(self):
        s = self.live(2)
        with mock.patch("urllib.request.urlopen", side_effect=OSError("boom")) as u, mock.patch("time.sleep"):
            fs = [s.fetch("tiingo_prices", "A"), s.fetch("tiingo_meta", "A"), s.fetch("tiingo_prices", "B")]
        self.assertEqual(u.call_count, 2)
        self.assertIn("лимит обращений к Tiingo (2) исчерпан", fs[2].error)
        self.assertEqual(s.tiingo_calls, 2)

    def test_with_a_cap_a_refusal_is_not_repeated_but_without_one_it_is_retried(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("boom")) as u, mock.patch("time.sleep"):
            self.live(5).fetch("tiingo_prices", "A")
            self.assertEqual(u.call_count, 1)
            u.reset_mock()
            self.live(None).fetch("tiingo_prices", "A")
            self.assertEqual(u.call_count, 3)

    def test_the_cap_does_not_touch_sec_requests(self):
        s = self.live(0)
        with mock.patch("urllib.request.urlopen", side_effect=OSError("boom")) as u, mock.patch("time.sleep"):
            s.fetch("sec_facts", "1000")
        self.assertEqual(u.call_count, 3)
        self.assertEqual(s.tiingo_calls, 0)


class TestLazyExchangeRequest(unittest.TestCase):
    def test_the_benchmark_never_asks_for_meta_and_a_company_with_prices_on_the_dates_does(self):
        src = FakeSource()
        H.run_check(src, {c["ticker"]: c for c in COMPANIES})
        self.assertNotIn(("tiingo_meta", "VOO"), src.calls)
        self.assertEqual(sum(1 for k, _ in src.calls if k == "tiingo_meta"), 34)

    def test_a_company_without_any_price_on_D1_D2_or_the_panel_date_asks_no_meta(self):
        class LateSource(FakeSource):
            def fetch(self, kind, key):
                if kind == "tiingo_prices" and key == "ADBE":
                    self.calls.append((kind, key))
                    return H.Fetched("tiingo_prices_ADBE", "fake://p", json.dumps([{"date": H.END + "T00:00:00+00:00", "close": 1.0, "adjClose": 1.0, "splitFactor": 1.0}]).encode())
                return super().fetch(kind, key)
        src = LateSource()
        res, _ = H.run_check(src, {c["ticker"]: c for c in COMPANIES})
        self.assertNotIn(("tiingo_meta", "ADBE"), src.calls)
        self.assertEqual(res["dates"][H.D1]["rows"][0]["group"], H.G_NODATA)        # группа 1 и без биржи


class TestWordsOfTheReport(unittest.TestCase):
    def probe_text(self):
        with tempfile.TemporaryDirectory() as d:
            probe_main(["--out", d])
            return open(os.path.join(d, "REPORT.md"), encoding="utf-8").read()

    def test_a_probe_report_has_no_machine_none_in_the_reproducibility_block(self):
        t = self.probe_text()
        block = t.split("## Воспроизводимость")[1].split("###")[0]
        self.assertNotIn("None", block)
        self.assertIn("Хеш коммита: не записано (проба)", block)
        self.assertNotIn("только стандартная библиотека", block)          # список зависимостей пробой не записан -- это не «зависимостей нет»

    def test_a_basis_note_is_not_printed_as_a_reason(self):
        t = self.probe_text()
        rows = [ln for ln in t.splitlines() if ln.startswith("| ZZZA")]
        self.assertTrue(rows)
        self.assertTrue(all("примечание: код SIC" in r for r in rows[:1]))

    def test_k5_is_printed_in_years_in_the_lists_never_as_a_percentage(self):
        self.assertEqual(H.list_value_text("K5", 4.85), "4,85 лет потока")
        self.assertEqual(H.list_value_text("K1", 0.1420), "14,20 %")
        self.assertEqual(H.list_value_text("K5", "чистого долга нет"), "чистого долга нет")

    def test_an_undefined_k2_prints_its_reason_instead_of_two_bare_not_defined(self):
        res, _ = H.run_check(FakeSource(), {c["ticker"]: c for c in COMPANIES})
        res["panel"][0]["panel"]["K2"] = {"last": {"value": None}, "median": None, "why": "не определено: тест-причина К2"}
        text = H.render_report({k: v for k, v in res.items() if k != "_inputs"}, {"commit": "x"})
        row = [ln for ln in text.splitlines() if ln.startswith("| ADBE | ") and "тест-причина К2" in ln]
        self.assertEqual(len(row), 1)

    def test_two_rulers_with_no_papers_at_all_are_not_called_equal(self):
        z = {"papers": 0}
        self.assertEqual(H.rulers_winner_text({"more_buy_wait": "equal", "main": z, "strict": z}), "ни одна (в обеих линейках таких бумаг нет)")
        self.assertEqual(H.rulers_winner_text({"more_buy_wait": "equal", "main": {"papers": 2}, "strict": {"papers": 2}}), "поровну")
        self.assertEqual(H.rulers_winner_text({"more_buy_wait": "strict", "main": {"papers": 1}, "strict": {"papers": 2}}), "строгая")


class TestUnreadInputIsNotShortHistory(unittest.TestCase):
    def series(self, absent_from):
        """Пять лет: годы до absent_from -- отчёт есть; годы с него -- отчёта нет (ABSENT). Выручка не прочитана во всех годах с отчётом."""
        def col(read):
            return [(V.refusal("ABSENT", "нет") if i >= absent_from else (1000 if read else V.refusal("NOT_READ", "нет тега"))) for i in range(5)]
        rev = [V.refusal("NOT_READ", "нет тега")] * 5          # выручка не прочитана и в годах без отчёта: считать их непрочитанными нельзя (отчёта нет -- читать нечего)
        return {"net_income": col(True), "operating_income": col(True), "assets": col(True), "current_liabilities": col(True), "revenue": rev, "cost_of_revenue": col(True)}

    def panel(self):
        why = H.SHORT_WHY
        return {"K1": {"why": why}, "K2": {"why": why}, "K3": {"why": why}}

    def test_years_with_a_report_but_unread_input_are_named_unread(self):
        P = self.panel()
        H.relabel_unread_as_short(P, {"series": self.series(absent_from=5)})
        self.assertIn("вход не прочитан", P["K2"]["why"])
        self.assertIn("5 из 5", P["K2"]["why"])
        self.assertTrue(P["K1"]["why"].startswith(H.SHORT_WHY))       # входы К1 прочитаны: «не прочитан» не пишется
        self.assertNotIn("вход не прочитан", P["K1"]["why"])

    def test_a_really_short_history_stays_short_history(self):
        P = self.panel()
        H.relabel_unread_as_short(P, {"series": self.series(absent_from=0)})      # отчётов нет вовсе: неизвестно ничего, кроме короткой истории
        self.assertTrue(P["K2"]["why"].startswith(H.SHORT_WHY))
        self.assertIn("лет с числом по входам: 0 из 3 нужных", P["K2"]["why"])

    def test_short_history_names_the_count_of_years_and_of_reports(self):
        P = self.panel()
        H.relabel_unread_as_short(P, {"series": self.series(absent_from=2)}, reports=2)
        self.assertEqual(P["K1"]["why"], "не определено: мало истории (лет с числом по входам: 2 из 3 нужных; годовых отчётов найдено: 2)")
        P = self.panel()
        H.relabel_unread_as_short(P, {"series": self.series(absent_from=5)}, reports=None)
        self.assertEqual(P["K1"]["why"], "не определено: мало истории (лет с числом по входам: 5 из 3 нужных; лет с числом достаточно, а причину рабочий расчёт не назвал)")

    def test_only_years_with_a_report_are_counted(self):
        P = self.panel()
        H.relabel_unread_as_short(P, {"series": self.series(absent_from=2)})
        self.assertIn("2 из 5", P["K2"]["why"])

    def test_a_defined_indicator_is_never_relabelled(self):
        P = {"K2": {"median": 0.3, "why": None}}
        H.relabel_unread_as_short(P, {"series": self.series(absent_from=5)})
        self.assertIsNone(P["K2"]["why"])


if __name__ == "__main__":
    unittest.main()


class NoLiveSource:
    """Живой источник, которого с --from-raw быть не должно: любое обращение -- провал теста."""
    def fetch(self, kind, key):
        raise AssertionError("живой источник вызван при --from-raw: %s %s" % (kind, key))


class TestRunModeWithFromRaw(unittest.TestCase):
    """Режим run (а не только selftest) с --from-raw: замок и опись подменены, сети и токенов нет, результат совпадает с исходным прогоном."""

    def run_mode(self, extra, src=None):
        comp = {c["ticker"]: c for c in COMPANIES}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(H, "check_lock", return_value=({}, comp)), mock.patch.object(H, "git_runner", return_value=lambda a: (0, "")), \
                mock.patch.object(H, "run_meta", return_value={"commit": "0" * 40, "dependencies": [], "python": "3"}), \
                mock.patch.object(H, "LiveSource", return_value=src or FakeSource()), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("сеть")), \
                redirect_stdout(out), redirect_stderr(err):
            rc = H.main(["run"] + extra)
        return rc, out.getvalue(), err.getvalue()

    def test_run_from_saved_answers_repeats_the_result_with_no_network_or_tokens(self):
        a, b = tempfile.mkdtemp(), tempfile.mkdtemp()
        rc1, _, e1 = self.run_mode(["--out", a])
        self.assertIn(rc1, (0, 4), e1)
        with mock.patch.dict(os.environ, {}, clear=True):
            rc2, out2, e2 = self.run_mode(["--out", b, "--from-raw", a], src=NoLiveSource())
        self.assertEqual(rc1, rc2, e2)
        ra, rb = (json.load(open(os.path.join(x, "result.json"), encoding="utf-8")) for x in (a, b))
        self.assertEqual(ra, rb)
        self.assertNotIn("обращений к Tiingo", out2)               # сети не было -- и счётчика нет

    def test_run_with_from_raw_refuses_the_same_folder_for_out(self):
        a = tempfile.mkdtemp()
        self.run_mode(["--out", a])
        rc, _, err = self.run_mode(["--out", a, "--from-raw", a])
        self.assertEqual(rc, 2)
        self.assertIn("RAW_OUT_SAME", err)


class TestExchangeNotRequestedIsNamed(unittest.TestCase):
    def test_a_company_without_prices_on_the_dates_has_exchange_none_not_empty_string(self):
        class NoPrices(ProbeSource):
            def fetch(self, kind, key):
                if kind == "tiingo_prices" and key != "VOO":
                    return H.Fetched("tiingo_prices_%s" % key, "fake://p", b"[]")
                return super().fetch(kind, key)
        c = H.load_company(NoPrices(), "7001", "ZZZA")
        self.assertIsNone(c["exchange"])

    def test_the_reason_says_not_requested_and_never_prints_an_empty_quoted_exchange(self):
        row, I, _ = H.compute_cell("T", H.D1, hfacts(), hsubs(), book(), None, [])
        text = json.dumps(I["price_currency"], ensure_ascii=False)
        self.assertIn("не запрашивалась", text)
        self.assertNotIn("биржа ''", text)

    def test_an_asked_exchange_with_an_empty_answer_keeps_the_old_wording(self):
        _, I, _ = H.compute_cell("T", H.D1, hfacts(), hsubs(), book(), "", [])
        self.assertNotIn("не запрашивалась", json.dumps(I["price_currency"], ensure_ascii=False))
