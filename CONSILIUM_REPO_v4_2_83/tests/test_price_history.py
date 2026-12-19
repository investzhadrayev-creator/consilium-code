"""Consumer-tests: tools/price_history.py (issue #1212). Без сети: Tiingo заменён подставным fetch_raw;
тесты гоняют main() и читают записанные файлы, а не только помощники."""
import datetime as dt
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest import mock

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))
import price_history as PH  # noqa: E402
import price_watch as PW    # noqa: E402

NOW = dt.datetime(2026, 12, 19, 12, 0, tzinfo=dt.timezone.utc)
TOKEN = "SECRET_TOKEN_abc123"


def day(d, close=10.0, adj=10.0, split=1.0, div=0.0, **kw):
    r = {"date": d + "T00:00:00.000Z", "close": close, "adjClose": adj, "splitFactor": split, "divCash": div}
    r.update(kw)
    return r


def good(n=5, last="2026-12-18"):
    end = dt.date.fromisoformat(last)
    return [day((end - dt.timedelta(days=n - 1 - i)).isoformat(), 10 + i, 10 + i) for i in range(n)]


def run(fetch_raw, tickers, extra=(), out_dir=None, env=None):
    out_dir = out_dir or tempfile.mkdtemp()
    buf = io.StringIO()
    e = {"TIINGO_TOKEN": TOKEN}
    e.update(env or {})
    with mock.patch.dict(os.environ, e, clear=False), redirect_stdout(buf):
        rc = PH.main(list(tickers) + ["--as-of", "2026-12-19"] + list(extra), now=NOW,
                     fetch_raw=fetch_raw, sleep=lambda s: None, out_dir=out_dir)
    man = json.load(open(os.path.join(out_dir, "MANIFEST_2026-12-19.json"), encoding="utf-8"))
    return rc, man, out_dir, buf.getvalue()


def read(out_dir, name):
    return open(os.path.join(out_dir, name), encoding="utf-8").read()


class TestNormal(unittest.TestCase):
    def test_csv_manifest_coverage_written_with_provenance(self):
        rc, man, d, _ = run(lambda t, k, s, e=None: good(), ["AAA"])
        self.assertEqual(rc, 0)
        lines = read(d, "AAA.csv").splitlines()
        self.assertEqual(lines[0], "date,close,adjClose,splitFactor,divCash")
        self.assertEqual(lines[1], "2026-12-14,10,10,1.0,0.0".replace("10,10", "10,10"))
        dates = [l.split(",")[0] for l in lines[1:]]
        self.assertEqual(dates, sorted(dates))
        e = man["tickers"]["AAA"]
        self.assertEqual((e["rows"], e["first_date"], e["last_date"]), (5, "2026-12-14", "2026-12-18"))
        self.assertEqual(e["sha256"], hashlib.sha256(open(os.path.join(d, "AAA.csv"), "rb").read()).hexdigest())
        self.assertEqual(man["fetched_utc"], "2026-12-19T12:00:00Z")
        self.assertIn("Tiingo", man["source"])
        cov = read(d, "COVERAGE_2026-12-19.md")
        self.assertIn("| AAA | 2026-12-14 | 2026-12-18 | 5 |", cov)

    def test_rows_sorted_ascending_even_if_source_is_not(self):
        rc, man, d, _ = run(lambda t, k, s, e=None: list(reversed(good())), ["AAA"])
        dates = [l.split(",")[0] for l in read(d, "AAA.csv").splitlines()[1:]]
        self.assertEqual(dates, sorted(dates))

    def test_start_and_as_of_passed_to_source(self):
        seen = []
        run(lambda t, k, s, e=None: seen.append((s, e)) or good(), ["AAA"])
        self.assertEqual(seen, [("2016-01-01", "2026-12-19")])


class TestRefusals(unittest.TestCase):
    def test_empty_response_is_named_refusal_and_others_continue(self):
        def f(t, k, s, e=None):
            return [] if t == "AAA" else good()
        rc, man, d, _ = run(f, ["AAA", "BBB"])
        self.assertEqual(man["tickers"]["AAA"]["refusal"], "EMPTY_RESPONSE")
        self.assertNotIn("rows", man["tickers"]["AAA"])
        self.assertFalse(os.path.exists(os.path.join(d, "AAA.csv")))
        self.assertEqual(man["tickers"]["BBB"]["rows"], 5)
        self.assertNotEqual(rc, 0)

    def test_unknown_ticker_404_named(self):
        def f(t, k, s, e=None):
            if t == "AAA":
                raise PW.PriceError(PW.NO_RESPONSE, "HTTP 404")
            return good()
        rc, man, _, _ = run(f, ["AAA", "BBB"])
        self.assertEqual(man["tickers"]["AAA"]["refusal"], "UNKNOWN_TICKER")
        self.assertEqual(man["tickers"]["BBB"]["rows"], 5)

    def test_network_failure_named_and_others_continue(self):
        def f(t, k, s, e=None):
            if t == "AAA":
                raise PW.PriceError(PW.NO_RESPONSE, "timeout")
            return good()
        rc, man, _, _ = run(f, ["AAA", "BBB"])
        self.assertEqual(man["tickers"]["AAA"]["refusal"], "NO_RESPONSE")
        self.assertEqual(man["tickers"]["BBB"]["rows"], 5)

    def test_429_stops_requests_writes_manifest_names_remaining(self):
        calls = []

        def f(t, k, s, e=None):
            calls.append(t)
            if t == "BBB":
                raise PW.PriceError(PW.LIMIT, "HTTP 429")
            return good()
        rc, man, d, out = run(f, ["AAA", "BBB", "CCC", "DDD"])
        self.assertEqual(calls, ["AAA", "BBB"])
        self.assertEqual(man["tickers"]["AAA"]["rows"], 5)
        for t in ("BBB", "CCC", "DDD"):
            self.assertEqual(man["tickers"][t]["refusal"], PW.LIMIT)
        self.assertIn("осталось тикеров: 3", out)
        self.assertNotEqual(rc, 0)

    def test_no_token_is_refusal_not_request(self):
        calls = []
        rc, man, _, _ = run(lambda *a, **k: calls.append(1) or good(), ["AAA"], env={"TIINGO_TOKEN": ""})
        self.assertEqual(calls, [])
        self.assertEqual(man["tickers"]["AAA"]["refusal"], PW.NO_TOKEN)


class TestMissingAdjClose(unittest.TestCase):
    def test_missing_adjclose_is_empty_cell_and_counted_not_zero(self):
        raw = good()
        raw[2]["adjClose"] = None
        del raw[3]["divCash"]            # поля нет в ответе -> пустая ячейка, не 0
        rc, man, d, _ = run(lambda t, k, s, e=None: raw, ["AAA"])
        lines = read(d, "AAA.csv").splitlines()
        self.assertEqual(lines[3].split(",")[2], "")
        self.assertEqual(lines[4].split(",")[4], "")
        self.assertEqual(man["tickers"]["AAA"]["empty_adjclose_days"], 1)
        self.assertEqual(man["tickers"]["AAA"]["rows"], 5)


class TestJumpFlag(unittest.TestCase):
    def test_jump_over_40pct_flagged_boundary_and_data_untouched(self):
        raw = [day("2026-12-10", adj=100), day("2026-12-11", adj=141),   # +41 % -> флаг
               day("2026-12-12", adj=141 * 0.6), day("2026-12-15", adj=141 * 0.6 * 1.4)]   # -40 % и +40 % ровно -> нет
        rc, man, d, _ = run(lambda t, k, s, e=None: raw, ["AAA"])
        self.assertEqual(man["tickers"]["AAA"]["adjclose_jump_gt_40pct_dates"], ["2026-12-11"])
        self.assertEqual(read(d, "AAA.csv").splitlines()[2].split(",")[2], "141")   # цена не исправлена

    def test_jump_not_computed_across_gap_of_missing_values_as_zero(self):
        raw = [day("2026-12-10", adj=100), day("2026-12-11", adj=None), day("2026-12-14", adj=101)]
        rc, man, _, _ = run(lambda t, k, s, e=None: raw, ["AAA"])
        self.assertEqual(man["tickers"]["AAA"]["adjclose_jump_gt_40pct_dates"], [])


class TestResume(unittest.TestCase):
    def test_fresh_file_not_requested_stale_or_missing_requested(self):
        d = tempfile.mkdtemp()
        run(lambda t, k, s, e=None: good(last="2026-12-18"), ["AAA"], out_dir=d)           # свежий
        run(lambda t, k, s, e=None: good(last="2026-12-10"), ["BBB"], out_dir=d)           # старше 7 дней
        calls = []
        rc, man, _, _ = run(lambda t, k, s, e=None: calls.append(t) or good(), ["AAA", "BBB", "CCC"],
                            extra=["--resume"], out_dir=d)
        self.assertEqual(calls, ["BBB", "CCC"])
        self.assertEqual(man["tickers"]["AAA"]["origin"], "existing_file")
        self.assertEqual(man["tickers"]["AAA"]["rows"], 5)
        self.assertEqual(man["tickers"]["BBB"]["last_date"], "2026-12-18")

    def test_boundary_exactly_7_days_is_fresh_8_is_not(self):
        d = tempfile.mkdtemp()
        run(lambda t, k, s, e=None: good(last="2026-12-12"), ["AAA"], out_dir=d)           # 7 дней до 19.12
        run(lambda t, k, s, e=None: good(last="2026-12-11"), ["BBB"], out_dir=d)           # 8 дней
        calls = []
        run(lambda t, k, s, e=None: calls.append(t) or good(), ["AAA", "BBB"], extra=["--resume"], out_dir=d)
        self.assertEqual(calls, ["BBB"])

    def test_without_resume_everything_requested(self):
        d = tempfile.mkdtemp()
        run(lambda t, k, s, e=None: good(), ["AAA"], out_dir=d)
        calls = []
        run(lambda t, k, s, e=None: calls.append(t) or good(), ["AAA"], out_dir=d)
        self.assertEqual(calls, ["AAA"])


class TestTokenNeverLeaks(unittest.TestCase):
    def test_token_absent_from_files_stdout_and_error_details(self):
        def f(t, k, s, e=None):
            raise PW.PriceError(PW.NO_RESPONSE, "boom https://api.tiingo.com/x?token=%s" % k)
        rc, man, d, out = run(f, ["AAA", "BBB"])
        blob = out + "".join(read(d, n) for n in os.listdir(d))
        self.assertNotIn(TOKEN, blob)

    def test_real_network_layer_scrubs_token_from_url_error(self):
        err = urllib.error.URLError("failed https://api.tiingo.com/tiingo/daily/A/prices?token=%s" % TOKEN)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(PW.PriceError) as cm:
                PW.fetch_tiingo_raw("AAA", TOKEN, "2016-01-01", "2026-12-19")
        self.assertNotIn(TOKEN, str(cm.exception))
        self.assertNotIn(TOKEN, cm.exception.detail)

    def test_unexpected_exception_from_source_scrubbed(self):
        def f(t, k, s, e=None):
            raise RuntimeError("url had token=%s" % k)
        rc, man, d, out = run(f, ["AAA"])
        self.assertNotIn(TOKEN, out + json.dumps(man) + read(d, "COVERAGE_2026-12-19.md"))


class TestFetchHistoryLayer(unittest.TestCase):
    def test_unexpected_exception_detail_has_no_token_at_source(self):
        def f(t, k, s, e=None):
            raise RuntimeError("url had token=%s" % k)
        with self.assertRaises(PW.PriceError) as cm:
            PH.fetch_history("AAA", TOKEN, "2016-01-01", "2026-12-19", f)
        self.assertNotIn(TOKEN, cm.exception.detail)
        self.assertNotIn(TOKEN, str(cm.exception))


class TestPriceWatchUnchanged(unittest.TestCase):
    def test_price_watch_fetch_url_and_result_same_as_before(self):
        seen = {}

        class R:
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def read(s): return json.dumps([{"date": "2026-12-02T00:00:00Z", "adjClose": 5}, {"date": "2026-12-01T00:00:00Z"}]).encode()

        def uo(req, timeout=0):
            seen["url"] = req.full_url
            return R()
        with mock.patch("urllib.request.urlopen", uo):
            rows = PW.fetch_tiingo("AAA", "T", dt.date(2026, 12, 19))
        self.assertEqual(seen["url"], "https://api.tiingo.com/tiingo/daily/AAA/prices?startDate=2026-11-24&token=T")
        self.assertEqual(rows, [("2026-12-01", None), ("2026-12-02", 5.0)])


if __name__ == "__main__":
    unittest.main()
