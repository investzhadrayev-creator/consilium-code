"""Consumer-tests: канал инвестора + ежедневная проверка цен (issue #525). Без сети: Tiingo, Telegram,
gh заменены подставными; тесты гоняют main() / send_investor(), а не только помощники."""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))
import investor_channel as IC  # noqa: E402
import llm_clients as L        # noqa: E402
import price_watch as PW       # noqa: E402

NOW = dt.datetime(2026, 12, 5, 1, 7, tzinfo=dt.timezone.utc)


def rows(last, prev=100.0, d5=100.0, n=8):
    """n дней: D-5 = d5, D-1 = prev, D = last, остальное 100."""
    vals = [100.0] * (n - 6) + [d5, 100.0, 100.0, 100.0, prev, last]
    return [("2026-11-%02d" % (20 + i), v) for i, v in enumerate(vals)]


def run_main(fetch, tickers, lister=lambda n: [], env=None):
    sent, alarms = [], []
    out = os.path.join(tempfile.mkdtemp(), "r.json")
    e = {"TIINGO_TOKEN": "tok"}
    e.update(env or {})
    with mock.patch.dict(os.environ, e, clear=False), \
         mock.patch.object(L, "notify", lambda t, lv=L.INFO: alarms.append((t, lv)) or True):
        rc = PW.main(["--out", out], now=NOW, fetch=fetch, sleep=lambda s: None,
                     send=lambda t, silent=False: sent.append((t, silent)) or True,
                     lister=lister, tickers=tickers)
    return rc, sent, alarms, (json.load(open(out, encoding="utf-8")) if os.path.exists(out) else None)


class TestThresholds(unittest.TestCase):
    def sig(self, last, prev=100.0, d5=100.0):
        return PW.analyze(rows(last, prev, d5))["signals"]

    def test_day_boundary_up(self):
        self.assertEqual(self.sig(109.99, d5=109.99), [])
        self.assertEqual(self.sig(110.0, d5=110.0), ["1d"])

    def test_day_boundary_down(self):
        self.assertEqual(self.sig(90.01, d5=90.01), [])
        self.assertEqual(self.sig(90.0, d5=90.0), ["1d"])

    def test_week_boundary(self):
        self.assertEqual(self.sig(114.99, prev=114.99, d5=100.0), [])
        self.assertEqual(self.sig(115.0, prev=115.0, d5=100.0), ["5d"])
        self.assertEqual(self.sig(85.0, prev=85.0, d5=100.0), ["5d"])


class TestRefusalsNeverCalm(unittest.TestCase):
    def test_ticker_without_price_is_named_refusal_not_calm(self):
        def fetch(t, tok, today):
            if t == "IONQ":
                raise PW.PriceError(PW.NO_RESPONSE, "x")
            return rows(100.0)
        rc, sent, alarms, js = run_main(fetch, ["AAA", "IONQ", "BBB"])
        text, silent = sent[0]
        self.assertIn("Не удалось проверить: IONQ — источник цен не ответил", text)
        self.assertIn("Остальные 2 компании: без резких движений", text)
        self.assertFalse(silent)
        self.assertIn("IONQ", js["refusals"])
        self.assertEqual(len(alarms), 1)
        self.assertEqual(alarms[0][1], L.ALARM)
        self.assertIn("проверено 2 из 3, не проверено 1", alarms[0][0])

    def test_short_history_and_stale_are_refused(self):
        def fetch(t, tok, today):
            if t == "SHORT":
                return rows(100.0)[-4:]
            if t == "OLD":
                return rows(100.0)[:-1]
            return rows(100.0)
        _, sent, _, js = run_main(fetch, ["OK", "SHORT", "OLD"])
        self.assertEqual(js["refusals"]["SHORT"]["code"], PW.SHORT_HISTORY)
        self.assertEqual(js["refusals"]["OLD"]["code"], PW.STALE)
        self.assertNotIn("Остальные 2", sent[0][0])

    def test_quota_stops_requests_and_names_every_remaining_ticker(self):
        calls = []

        def fetch(t, tok, today):
            calls.append(t)
            raise PW.PriceError(PW.LIMIT, "HTTP 429")
        _, sent, _, js = run_main(fetch, ["A", "B", "C"])
        self.assertEqual(calls, ["A"])
        self.assertEqual(set(js["refusals"]), {"A", "B", "C"})
        self.assertIn("A — лимит", sent[0][0])
        self.assertIn("C — лимит", sent[0][0])

    def test_no_token_refuses_all(self):
        with mock.patch.dict(os.environ, {"TIINGO_TOKEN": ""}):
            r, ref = PW.collect(["A", "B"], os.environ["TIINGO_TOKEN"], NOW.date(), fetch=None)
        self.assertEqual(r, {})
        self.assertEqual({c for c, _ in ref.values()}, {PW.NO_TOKEN})

    def test_all_calm_is_one_silent_line(self):
        rc, sent, alarms, _ = run_main(lambda t, k, d: rows(100.0), ["A", "B"])
        self.assertEqual(sent, [("Цены на 27.11.2026: проверено 2 из 2, резких движений нет.", True)])
        self.assertEqual(alarms, [])
        self.assertEqual(rc, 0)

    def test_signal_message_format(self):
        def fetch(t, k, d):
            return rows(124.48, prev=142.10, d5=142.10) if t == "NVDA" else rows(100.0)
        _, sent, _, _ = run_main(fetch, ["NVDA", "X"])
        self.assertIn("• NVDA: −12,4 % за день (142,10 → 124,48 $)", sent[0][0])
        self.assertIn("Остальные 1 компания: без резких движений.", sent[0][0])


class TestInvestorChannel(unittest.TestCase):
    def test_missing_secrets_alarm_technical_and_text_not_leaked(self):
        alarms, posts = [], []
        env = {k: "" for k in (IC.TOKEN_ENV, IC.CHAT_ENV)}
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(L, "notify", lambda t, lv=L.INFO: alarms.append((t, lv)) or True), \
             mock.patch.object(L, "_post", lambda *a, **k: posts.append(a) or {"ok": True}):
            ok = IC.send_investor("СЕКРЕТНЫЙ ТЕКСТ ИНВЕСТОРУ")
        self.assertFalse(ok)
        self.assertEqual(posts, [])
        self.assertEqual(len(alarms), 1)
        self.assertEqual(alarms[0][1], L.ALARM)
        self.assertTrue(alarms[0][0].startswith("канал инвестора:"))
        self.assertNotIn("СЕКРЕТНЫЙ", alarms[0][0])

    def test_telegram_error_alarms_without_token(self):
        alarms = []
        with mock.patch.dict(os.environ, {IC.TOKEN_ENV: "123:SECRETTOKEN", IC.CHAT_ENV: "1"}), \
             mock.patch.object(L, "notify", lambda t, lv=L.INFO: alarms.append((t, lv)) or True), \
             mock.patch.object(L, "_post", side_effect=RuntimeError("boom 123:SECRETTOKEN")):
            ok = IC.send_investor("текст")
        self.assertFalse(ok)
        self.assertEqual(len(alarms), 1)
        self.assertNotIn("SECRETTOKEN", alarms[0][0])

    def test_plain_text_no_prefix_and_silent_flag(self):
        posts = []
        with mock.patch.dict(os.environ, {IC.TOKEN_ENV: "t", IC.CHAT_ENV: "1"}), \
             mock.patch.object(L, "_post", lambda u, h, b, timeout=0: posts.append(b) or {"ok": True}):
            self.assertTrue(IC.send_investor("Канал инвестора работает.", silent=True))
        self.assertEqual(posts[0]["text"], "Канал инвестора работает.")
        self.assertTrue(posts[0]["disable_notification"])
        self.assertNotIn("parse_mode", posts[0])

    def test_long_text_split_by_lines_nothing_lost(self):
        text = "\n".join("строка %04d " % i + "x" * 90 for i in range(200))
        posts = []
        with mock.patch.dict(os.environ, {IC.TOKEN_ENV: "t", IC.CHAT_ENV: "1"}), \
             mock.patch.object(L, "_post", lambda u, h, b, timeout=0: posts.append(b["text"]) or {"ok": True}):
            self.assertTrue(IC.send_investor(text))
        self.assertGreater(len(posts), 1)
        self.assertTrue(all(len(p) <= IC.LIMIT for p in posts))
        self.assertEqual("".join(posts), text)
        self.assertTrue(all(p.endswith("\n") for p in posts[:-1]))   # граница — конец строки

    def test_single_overlong_line_is_hard_split_not_dropped(self):
        parts = IC.split_text("y" * (IC.LIMIT * 2 + 5))
        self.assertEqual(sum(map(len, parts)), IC.LIMIT * 2 + 5)

    def test_failure_on_later_part_returns_false(self):
        n = []

        def post(u, h, b, timeout=0):
            n.append(1)
            return {"ok": len(n) < 2}
        with mock.patch.dict(os.environ, {IC.TOKEN_ENV: "t", IC.CHAT_ENV: "1"}), \
             mock.patch.object(L, "_post", post), mock.patch.object(L, "notify", lambda *a, **k: True):
            self.assertFalse(IC.send_investor("a" * IC.LIMIT + "\n" + "b" * IC.LIMIT))


class TestIdempotence(unittest.TestCase):
    def test_second_run_same_day_sends_nothing(self):
        fetched = []
        rc, sent, alarms, _ = run_main(lambda t, k, d: fetched.append(t) or rows(100.0), ["A"],
                                       lister=lambda name: [{"expired": False, "name": name}])
        self.assertEqual((rc, sent, alarms, fetched), (0, [], [], []))

    def test_marker_is_keyed_by_the_run_day(self):
        names = []
        run_main(lambda t, k, d: rows(100.0), ["A"], lister=lambda n: names.append(n) or [])
        self.assertEqual(names, ["price-watch-2026-12-05"])

    def test_expired_marker_does_not_block(self):
        _, sent, _, _ = run_main(lambda t, k, d: rows(100.0), ["A"], lister=lambda n: [{"expired": True}])
        self.assertEqual(len(sent), 1)

    def test_unknown_marker_state_runs_with_warning(self):
        def boom(n):
            raise RuntimeError("gh down")
        _, sent, _, _ = run_main(lambda t, k, d: rows(100.0), ["A"], lister=boom)
        self.assertEqual(len(sent), 1)

    def test_failed_send_gives_nonzero_exit(self):
        with mock.patch.dict(os.environ, {"TIINGO_TOKEN": "t"}):
            rc = PW.main(["--out", os.path.join(tempfile.mkdtemp(), "r.json")], now=NOW,
                         fetch=lambda t, k, d: rows(100.0), sleep=lambda s: None,
                         send=lambda t, silent=False: False, lister=lambda n: [], tickers=["A"])
        self.assertEqual(rc, 1)


class TestWatchlist(unittest.TestCase):
    def test_all_tickers_incl_benchmark_loaded(self):
        t = PW.load_tickers()
        self.assertIn("VOO", t)
        self.assertIn("NVDA", t)
        self.assertEqual(len(t), len(set(t)))


if __name__ == "__main__":
    unittest.main()
