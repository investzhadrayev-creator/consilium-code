"""tools/estimates_snapshot.py -- consumer-tests, БЕЗ сети, на офлайн-фикстурах.

Пины проверяют СВОЙСТВА: ключ не попадает ни в один файл и лог; null остаётся null (не 0); ответ-лимит/неверный
ключ -- именованный отказ с текстом поставщика, без подстановки; план не выходит за лимит и отдаёт приоритет
компаниям с отчётом; повторный запуск не перезаписывает; функции потребителя отказывают, а не выдумывают число.
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import estimates_snapshot as E    # noqa: E402

KEY = "SECRETKEY123"
AS_OF = "2026-12-19"


def rec(date, horizon="fiscal year", avg="10.0", ago="9.0", cnt="12", **kw):
    r = {"date": date, "horizon": horizon, "eps_estimate_average": avg, "eps_estimate_high": "11.0",
         "eps_estimate_low": "8.5", "eps_estimate_analyst_count": cnt, "eps_estimate_average_7_days_ago": "9.9",
         "eps_estimate_average_30_days_ago": "9.8", "eps_estimate_average_60_days_ago": "9.5",
         "eps_estimate_average_90_days_ago": ago, "eps_estimate_revision_up_trailing_7_days": "1",
         "eps_estimate_revision_up_trailing_30_days": "2", "eps_estimate_revision_down_trailing_7_days": "0",
         "eps_estimate_revision_down_trailing_30_days": "null", "revenue_estimate_average": "1000000",
         "revenue_estimate_high": "1100000", "revenue_estimate_low": "900000", "revenue_estimate_analyst_count": "8"}
    r.update(kw)
    return r


def body(*recs, sym="T"):
    return json.dumps({"symbol": sym, "estimates": list(recs)})


NORMAL = body(rec("2026-12-31"), rec("2027-12-31", avg="12.0", ago="10.0"), rec("2027-03-31", "fiscal quarter", "2.5", "2.4", "9"))
LIMIT = json.dumps({"Information": "Thank you for using Alpha Vantage! standard API rate limit is 25 requests per day."})
BADKEY = json.dumps({"Error Message": "the parameter apikey is invalid or missing: %s" % KEY})
CAL = "symbol,name,reportDate,fiscalDateEnding,estimate,currency\nAAA,A,2026-12-19,2026-11-30,1.1,USD\nBBB,B,2026-12-20,2026-11-30,2,USD\nCCC,C,2026-12-30,2026-11-30,3,USD\n"


class Net:
    """Фиктивная сеть: ответы по function/symbol; записывает адреса и паузы."""
    def __init__(self, answers=None, cal=CAL, default=NORMAL):
        self.answers, self.cal, self.default = answers or {}, cal, default
        self.urls, self.sleeps = [], []
        self.t = dt.datetime(2026, 12, 19, 12, 0, 0, tzinfo=dt.timezone.utc)

    def get(self, url):
        self.urls.append(url)
        if "EARNINGS_CALENDAR" in url:
            return self.cal
        sym = url.split("symbol=")[1].split("&")[0]
        v = self.answers.get(sym, self.default)
        if isinstance(v, Exception):
            raise v
        return v

    def deps(self):
        return {"get": self.get, "sleep": self.sleeps.append, "now": lambda: self.t}


def go(net, d, tickers=None, max_requests=24, as_of=AS_OF):
    logs = []
    m, code = E.run(as_of, d, tickers, max_requests, KEY, net.deps(), logs.append)
    return m, code, logs


def load(d, name, as_of=AS_OF):
    with open(os.path.join(d, as_of, name), encoding="utf-8") as f:
        return json.load(f)


def read(d, name):
    with open(os.path.join(d, AS_OF, name), encoding="utf-8") as f:
        return f.read()


def all_text(d):
    out = []
    for r, _, fs in os.walk(d):
        for f in fs:
            with open(os.path.join(r, f), encoding="utf-8") as fh:
                out.append(fh.read())
    return "\n".join(out)


class TestSnapshot(unittest.TestCase):
    def test_normal_snapshot_has_raw_sha_url_and_numbers_as_numbers(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            go(Net(), d, ["T"])
            s = load(d, "T.json")
            self.assertEqual(s["raw"], NORMAL)
            self.assertEqual(s["sha256"], hashlib.sha256(NORMAL.encode()).hexdigest())
            self.assertEqual(s["as_of"], AS_OF)
            self.assertEqual(s["fetched_at_utc"], "2026-12-19T12:00:00Z")
            self.assertIn("apikey=REDACTED", s["source_url"])
            self.assertEqual(s["estimates"][0]["eps_estimate_average"], 10.0)
            self.assertIsInstance(s["estimates"][0]["eps_estimate_analyst_count"], int)

    def test_null_stays_null_not_zero(self):
        with tempfile.TemporaryDirectory() as d:
            go(Net(default=body(rec("2026-12-31", avg=None, ago="null", cnt="None", revenue_estimate_low=""))), d, ["T"])
            e = load(d, "T.json")["estimates"][0]
            for f in ("eps_estimate_average", "eps_estimate_average_90_days_ago", "eps_estimate_analyst_count",
                      "revenue_estimate_low", "eps_estimate_revision_down_trailing_30_days"):
                self.assertIsNone(e[f], f)

    def test_unparseable_value_is_null_and_named(self):
        with tempfile.TemporaryDirectory() as d:
            go(Net(default=body(rec("2026-12-31", avg="abc"))), d, ["T"])
            e = load(d, "T.json")["estimates"][0]
            self.assertIsNone(e["eps_estimate_average"])
            self.assertEqual(e["unparsed"], {"eps_estimate_average": "abc"})

    def test_limit_answer_is_named_refusal_with_provider_text_and_no_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            m, code, _ = go(Net(default=LIMIT), d, ["T"])
            self.assertEqual(code, 4)
            self.assertFalse(os.path.exists(os.path.join(d, AS_OF, "T.json")))
            r = m["refusals"][0]
            self.assertIn("Information", r["refusal"])
            self.assertIn("rate limit", r["provider_text"])

    def test_previous_day_value_is_never_substituted(self):
        with tempfile.TemporaryDirectory() as d:
            go(Net(), d, ["T"], as_of="2026-12-18")
            m, _, _ = go(Net(default=LIMIT), d, ["T"], as_of="2026-12-19")
            self.assertEqual(m["snapshots"], [])
            self.assertEqual(len(m["refusals"]), 1)

    def test_invalid_key_answer_is_refusal_and_key_is_scrubbed_from_provider_text(self):
        with tempfile.TemporaryDirectory() as d:
            m, _, _ = go(Net(default=BADKEY), d, ["T"])
            self.assertIn("Error Message", m["refusals"][0]["refusal"])
            self.assertNotIn(KEY, all_text(d))

    def test_empty_estimates_is_written_as_empty_and_consumers_refuse(self):
        with tempfile.TemporaryDirectory() as d:
            m, code, _ = go(Net(default=body()), d, ["T"])
            s = load(d, "T.json")
            self.assertEqual(s["status"], "empty")
            self.assertEqual(m["snapshots"][0]["status"], "empty")
            self.assertIn("refusal", E.analyst_revision(s, "2026-12-31"))
            self.assertIn("refusal", E.nearest_unreported_fiscal_year(s, AS_OF))

    def test_no_estimates_key_and_non_json_are_refusals(self):
        with tempfile.TemporaryDirectory() as d:
            m, _, _ = go(Net(answers={"A": "{}", "B": "<html>"}), d, ["A", "B"])
            self.assertEqual([r["ticker"] for r in m["refusals"]], ["A", "B"])
            self.assertEqual(m["snapshots"], [])

    def test_network_error_on_one_ticker_does_not_stop_others_and_key_is_scrubbed(self):
        with tempfile.TemporaryDirectory() as d:
            net = Net(answers={"A": OSError("boom https://x/query?apikey=%s" % KEY)})
            m, code, _ = go(net, d, ["A", "B"])
            self.assertEqual(code, 0)
            self.assertEqual([s["ticker"] for s in m["snapshots"]], ["B"])
            self.assertNotIn(KEY, all_text(d))

    def test_key_echoed_in_calendar_is_scrubbed(self):
        with tempfile.TemporaryDirectory() as d:
            go(Net(cal="symbol,reportDate\nAAA,2026-12-19\n# %s\n" % KEY), d, ["T"])
            self.assertNotIn(KEY, all_text(d))

    def test_status_empty_with_records_still_refuses(self):
        s = snap(rec("2026-12-31"), status="empty")
        self.assertIn("refusal", E.analyst_revision(s, "2026-12-31"))
        self.assertIn("refusal", E.consensus_for_period(s, "2026-12-31", "eps", "year"))

    def test_calendar_failure_is_named_and_tickers_still_run(self):
        with tempfile.TemporaryDirectory() as d:
            m, code, _ = go(Net(cal=LIMIT), d, ["T"])
            self.assertEqual(code, 0)
            self.assertIn("Information", m["calendar"]["refusal"]["refusal"])
            self.assertEqual(load(d, "CALENDAR.json")["raw"], LIMIT)


class TestKeyHygiene(unittest.TestCase):
    def test_key_is_in_no_file_and_no_log_line(self):
        with tempfile.TemporaryDirectory() as d:
            net = Net(answers={"B": BADKEY, "C": OSError("x?apikey=" + KEY)})
            m, code, logs = go(net, d, ["T", "B", "C"])
            self.assertTrue(any(KEY in u for u in net.urls))      # ключ в запросах есть (иначе тест пуст)
            self.assertNotIn(KEY, all_text(d))
            self.assertNotIn(KEY, "\n".join(logs))
            self.assertTrue(any("apikey=REDACTED" in l for l in logs))

    def test_key_echoed_inside_raw_response_is_scrubbed_before_hash(self):
        with tempfile.TemporaryDirectory() as d:
            go(Net(default=body(rec("2026-12-31"), sym=KEY)), d, ["T"])
            s = load(d, "T.json")
            self.assertNotIn(KEY, s["raw"])
            self.assertTrue(s["raw_redacted"])

    def test_no_key_means_no_network_and_reason(self):
        net = Net()
        os.environ.pop(E.KEY_ENV, None)
        lines = []
        with tempfile.TemporaryDirectory() as d:
            code = E.main(["--as-of", AS_OF, "--out-dir", d, "--tickers", "T"], deps=net.deps(), out=lines.append)
            self.assertEqual(code, 2)
            self.assertEqual(net.urls, [])
            self.assertIn(E.KEY_ENV, " ".join(lines))
            self.assertEqual(os.listdir(d), [])


class TestPlan(unittest.TestCase):
    UNI = ["T%02d" % i for i in range(35)]

    def test_rotation_is_three_ordered_groups_by_day_of_year_mod_3(self):
        got = []
        for doy in (3, 4, 5):
            g, n = E.rotation_group(self.UNI, doy)
            got.append((n, g))
        self.assertEqual([n for n, _ in got], [0, 1, 2])
        self.assertEqual(sum((g for _, g in got), []), self.UNI)       # порядок и полнота: без пропусков и повторов
        self.assertEqual(got[0][1], self.UNI[:12])

    def test_reporters_today_and_tomorrow_only_and_come_before_rotation(self):
        rows = [{"symbol": "T34", "reportDate": "2026-12-19"}, {"symbol": "T33", "reportDate": "2026-12-20"},
                {"symbol": "T32", "reportDate": "2026-12-21"}, {"symbol": "ZZZ", "reportDate": "2026-12-19"}]
        p = E.make_plan("2026-12-19", self.UNI, rows, 24)
        self.assertEqual(p["reporters"], ["T34", "T33"])
        self.assertEqual(p["tickers"][:2], ["T34", "T33"])

    def test_overflow_drops_rotation_first_and_names_them(self):
        rows = [{"symbol": "T34", "reportDate": "2026-12-19"}, {"symbol": "T33", "reportDate": "2026-12-19"}]
        p = E.make_plan("2026-12-19", self.UNI, rows, 4)          # 1 календарь + 3 тикера
        self.assertEqual(len(p["tickers"]), 3)
        self.assertEqual(p["tickers"][:2], ["T34", "T33"])
        self.assertEqual(p["requests_planned"], 4)
        self.assertTrue(p["not_taken_limit"])
        self.assertFalse(set(p["tickers"]) & set(p["not_taken_limit"]))

    def test_overflow_by_reporters_alone_names_reporters_not_taken(self):
        rows = [{"symbol": t, "reportDate": "2026-12-19"} for t in self.UNI[:6]]
        p = E.make_plan("2026-12-19", self.UNI, rows, 3)
        self.assertEqual(p["tickers"], self.UNI[:2])
        self.assertEqual(p["not_taken_limit"][:4], self.UNI[2:6])

    def test_run_never_exceeds_max_requests_and_manifest_lists_limit(self):
        with tempfile.TemporaryDirectory() as d:
            net = Net()
            m, _, _ = go(net, d, None, max_requests=5)
            self.assertEqual(len(net.urls), 5)
            self.assertEqual(m["requests_made"], 5)
            self.assertTrue(any("не снято сегодня: лимит" in x for x in m["not_taken_limit"]))

    def test_pause_between_requests_at_least_15s_and_none_before_first(self):
        with tempfile.TemporaryDirectory() as d:
            net = Net()
            go(net, d, ["A", "B"])
            self.assertEqual(net.sleeps, [15, 15])
            self.assertGreaterEqual(min(net.sleeps), 15)

    def test_plan_flag_makes_no_request_and_needs_no_key(self):
        os.environ.pop(E.KEY_ENV, None)
        net, lines = Net(), []
        with tempfile.TemporaryDirectory() as d:
            code = E.main(["--as-of", AS_OF, "--out-dir", d, "--plan"], deps=net.deps(), out=lines.append)
            self.assertEqual(code, 0)
            self.assertEqual(net.urls, [])
            self.assertEqual(os.listdir(d), [])
            plan = json.loads(lines[0])
            wl = E.load_watchlist()
            self.assertEqual(plan["rotation"], E.rotation_group(wl, dt.date(2026, 12, 19).timetuple().tm_yday)[0])

    def test_watchlist_is_read_from_config_and_excludes_benchmark(self):
        wl = E.load_watchlist()
        self.assertGreater(len(wl), 0)
        self.assertNotIn("VOO", wl)
        self.assertEqual(len(wl), len(set(wl)))


class TestAppendOnly(unittest.TestCase):
    def test_second_run_same_day_writes_suffixed_files_and_keeps_originals(self):
        with tempfile.TemporaryDirectory() as d:
            go(Net(), d, ["T"])
            first = read(d, "T.json")
            go(Net(default=body(rec("2026-12-31", avg="99"))), d, ["T"])
            go(Net(), d, ["T"])
            self.assertEqual(read(d, "T.json"), first)
            names = sorted(os.listdir(os.path.join(d, AS_OF)))
            for n in ("T__2.json", "T__3.json", "MANIFEST__2.json", "CALENDAR__2.json"):
                self.assertIn(n, names)
            self.assertEqual(load(d, "T__2.json")["estimates"][0]["eps_estimate_average"], 99.0)


def snap(*recs, status="ok"):
    return {"ticker": "T", "as_of": AS_OF, "sha256": "abc", "status": status, "estimates": E.normalize(list(recs))}


class TestConsumers(unittest.TestCase):
    def test_revision_values_and_percent(self):
        r = E.analyst_revision(snap(rec("2026-12-31", avg="10.0", ago="8.0")), "2026-12-31")
        self.assertEqual((r["eps_now"], r["eps_90d_ago"], r["analyst_count"]), (10.0, 8.0, 12))
        self.assertAlmostEqual(r["change_pct"], 25.0)
        self.assertEqual(r["sha256"], "abc")

    def test_revision_down_is_negative(self):
        r = E.analyst_revision(snap(rec("2026-12-31", avg="9.0", ago="10.0")), "2026-12-31")
        self.assertAlmostEqual(r["change_pct"], -10.0)

    def test_revision_negative_base_uses_abs_denominator(self):
        r = E.analyst_revision(snap(rec("2026-12-31", avg="-1.0", ago="-2.0")), "2026-12-31")
        self.assertAlmostEqual(r["change_pct"], 50.0)       # убыток сократился -- ожидание выросло

    def test_revision_refuses_instead_of_number(self):
        cases = {
            "нет записи": snap(rec("2027-12-31")),
            "null now": snap(rec("2026-12-31", avg=None)),
            "null ago": snap(rec("2026-12-31", ago=None)),
            "null count": snap(rec("2026-12-31", cnt=None)),
            "2 аналитика": snap(rec("2026-12-31", cnt="2")),
            "ago=0": snap(rec("2026-12-31", ago="0")),
            "empty": snap(status="empty"),
            "квартал, не год": snap(rec("2026-12-31", horizon="fiscal quarter")),
            "дубль": snap(rec("2026-12-31"), rec("2026-12-31")),
        }
        for name, s in cases.items():
            r = E.analyst_revision(s, "2026-12-31")
            self.assertIn("refusal", r, name)
            self.assertEqual(r["status"], "не проверено", name)
            self.assertNotIn("change_pct", r, name)

    def test_revision_exactly_three_analysts_is_enough(self):
        self.assertIn("change_pct", E.analyst_revision(snap(rec("2026-12-31", cnt="3")), "2026-12-31"))

    def test_nearest_unreported_is_strictly_after_as_of_and_minimal(self):
        s = snap(rec("2027-12-31"), rec("2026-12-19"), rec("2026-12-31"), rec("2027-03-31", "fiscal quarter"))
        self.assertEqual(E.nearest_unreported_fiscal_year(s, AS_OF)["fiscal_year_end"], "2026-12-31")
        self.assertEqual(E.nearest_unreported_fiscal_year(s, "2026-12-31")["fiscal_year_end"], "2027-12-31")

    def test_nearest_unreported_refuses_without_guess(self):
        for s, a in ((snap(rec("2026-12-19")), AS_OF), (snap(rec("2027-03-31", "fiscal quarter")), AS_OF),
                     (snap(rec("2027-12-31")), "bad")):
            self.assertIn("refusal", E.nearest_unreported_fiscal_year(s, a))

    def test_consensus_eps_and_revenue_year_and_quarter(self):
        s = snap(rec("2026-12-31"), rec("2027-03-31", "fiscal quarter", avg="2.5"))
        y = E.consensus_for_period(s, "2026-12-31", "eps", "year")
        self.assertEqual((y["average"], y["low"], y["high"], y["analyst_count"]), (10.0, 8.5, 11.0, 12))
        rv = E.consensus_for_period(s, "2026-12-31", "revenue", "year")
        self.assertEqual((rv["average"], rv["low"], rv["high"], rv["analyst_count"]), (1000000, 900000, 1100000, 8))
        q = E.consensus_for_period(s, "2027-03-31", "eps", "quarter")
        self.assertEqual(q["average"], 2.5)

    def test_consensus_horizon_is_respected(self):
        s = snap(rec("2027-03-31", "fiscal quarter"))
        self.assertIn("refusal", E.consensus_for_period(s, "2027-03-31", "eps", "year"))

    def test_consensus_null_average_refuses_other_null_is_named_not_zero(self):
        self.assertIn("refusal", E.consensus_for_period(snap(rec("2026-12-31", avg=None)), "2026-12-31", "eps", "year"))
        r = E.consensus_for_period(snap(rec("2026-12-31", revenue_estimate_low=None)), "2026-12-31", "revenue", "year")
        self.assertIsNone(r["low"])
        self.assertEqual(r["missing"], ["low"])

    def test_consensus_bad_args_and_missing_period_refuse(self):
        s = snap(rec("2026-12-31"))
        self.assertIn("refusal", E.consensus_for_period(s, "2026-12-31", "ebitda", "year"))
        self.assertIn("refusal", E.consensus_for_period(s, "2026-12-31", "eps", "month"))
        self.assertIn("refusal", E.consensus_for_period(s, "2030-12-31", "eps", "year"))

    def test_consumers_work_on_the_file_the_tool_wrote(self):
        with tempfile.TemporaryDirectory() as d:
            go(Net(), d, ["T"])
            s = load(d, "T.json")
            self.assertAlmostEqual(E.analyst_revision(s, "2026-12-31")["change_pct"], (10.0 - 9.0) / 9.0 * 100)
            self.assertEqual(E.nearest_unreported_fiscal_year(s, AS_OF)["fiscal_year_end"], "2026-12-31")


class TestCalendarAndMain(unittest.TestCase):
    def test_calendar_csv_parsed_and_json_error_is_refusal(self):
        rows, ref = E.parse_calendar(CAL, KEY)
        self.assertIsNone(ref)
        self.assertEqual(rows[0]["symbol"], "AAA")
        self.assertIn("refusal", E.parse_calendar(LIMIT, KEY)[1])
        self.assertIn("refusal", E.parse_calendar("a,b\n1,2\n", KEY)[1])
        self.assertIn("refusal", E.parse_calendar('{"foo": 1}', KEY)[1])
        self.assertIsNone(E.parse_calendar('{"foo": 1}', KEY)[0])

    def test_exit_codes(self):
        os.environ[E.KEY_ENV] = KEY
        try:
            with tempfile.TemporaryDirectory() as d:
                ok = E.main(["--as-of", AS_OF, "--out-dir", d, "--tickers", "T"], deps=Net().deps(), out=lambda *_: None)
                none = E.main(["--as-of", AS_OF, "--out-dir", d, "--tickers", "T"], deps=Net(default=LIMIT).deps(), out=lambda *_: None)
                bad = E.main(["--as-of", "x", "--out-dir", d], deps=Net().deps(), out=lambda *_: None)
            self.assertEqual((ok, none, bad), (0, 4, 2))
        finally:
            os.environ.pop(E.KEY_ENV, None)


if __name__ == "__main__":
    unittest.main()
