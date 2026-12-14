"""tools/valuation_history.py -- прогон переживает часовой предел источника цен (Tiingo, HTTP 429) и новое имя файла закрепления.
Всё на поддельных часах, поддельном сне и поддельном urlopen: никто не спит на самом деле, сети нет, расчётов по компаниям списка нет.
Пины проверяют СВОЙСТВО (сколько секунд ждали, сколько запросов ушло, что записано), а не форму. К каждому пину есть мутация vh-rl-* в tools/mutation_probe.py.
"""
import datetime as dt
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
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_valuation_history as TH  # noqa: E402
import valuation_gather as G  # noqa: E402
import valuation_history as H  # noqa: E402

_patchers = []


def setUpModule():
    for p in (mock.patch.object(G, "build_inputs", TH._build_inputs_addendum2_off),
              mock.patch("urllib.request.urlopen", TH._no_real_source),
              mock.patch("socket.socket.connect", TH._no_real_socket)):
        p.start()
        _patchers.append(p)


def tearDownModule():
    while _patchers:
        _patchers.pop().stop()


def utc(h, m, s, us=0, day=14, hour_month=12):
    return dt.datetime(2026, hour_month, day, h, m, s, us, tzinfo=dt.timezone.utc)


def http(code, url="https://api.tiingo.com/x"):
    return urllib.error.HTTPError(url, code, "x", {}, None)


class Reply:
    def __init__(self, raw):
        self.raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.raw


class Net:
    """Поддельный urlopen по сценарию: элемент -- исключение (бросается) или bytes (ответ). Запоминает адреса."""

    def __init__(self, script):
        self.script, self.urls = list(script), []

    def __call__(self, req, timeout=None):
        self.urls.append(req.full_url)
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return Reply(step)


class Clock:
    def __init__(self, now):
        self.now, self.sleeps = now, []

    def __call__(self):
        return self.now

    def sleep(self, sec):
        self.sleeps.append(sec)
        self.now += dt.timedelta(seconds=sec)

    def waits(self):
        return [s for s in self.sleeps if s >= 60]            # паузы между запросами и 1-3 секунды повторов -- не ожидание предела


def live(clock, cap=None):
    return H.LiveSource(sec_ua="x y@z.org", token="TOK", pause=0, tiingo_max=cap, clock=clock, sleep=clock.sleep)


def fetch_with(script, now, cap=None, kinds=("tiingo_prices",) * 3, keys="ABC"):
    clock, src, net, out = Clock(now), None, Net(script), io.StringIO()
    src = live(clock, cap)
    with mock.patch("urllib.request.urlopen", net), redirect_stdout(out):
        fs = [src.fetch(k, key) for k, key in zip(kinds, keys)]
    return src, clock, net, fs, out.getvalue()


OK = b'[{"date": "2020-01-01T00:00:00+00:00", "close": 1.0}]'


class TestWaitForThePriceLimit(unittest.TestCase):
    def test_a_429_waits_until_the_next_hour_plus_90_seconds_and_repeats_the_same_request(self):
        src, clock, net, fs, out = fetch_with([OK, OK, http(429), OK], utc(10, 20, 0))
        self.assertEqual(clock.waits(), [40 * 60 + 90])                      # 10:20 -> 11:00 + 90 с
        self.assertEqual(len(net.urls), 4)
        self.assertEqual(net.urls[2], net.urls[3])                           # тот же запрос
        self.assertIsNone(fs[2].error)
        self.assertEqual(fs[2].data[0]["close"], 1.0)                         # данные получены
        self.assertIn("лимит источника цен: жду до 11:01 UTC", out)
        self.assertEqual(len(src.rate_waits), 1)

    def test_the_wait_is_counted_correctly_on_the_hour_boundaries(self):
        for now, sec, until in ((utc(10, 59, 59), 91, "11:01"), (utc(11, 0, 0), 3690, "12:01"), (utc(11, 0, 1), 3689, "12:01"),
                                (utc(11, 1, 0), 3630, "12:01"), (utc(23, 59, 59), 91, "00:01"), (utc(23, 30, 0), 1890, "00:01")):
            _, clock, _, _, out = fetch_with([http(429), OK], now, kinds=("tiingo_prices",), keys="A")
            self.assertEqual(clock.waits(), [sec], now)
            self.assertIn("жду до %s UTC" % until, out, now)

    def test_a_second_429_after_the_wait_is_a_named_failure_without_a_second_wait_or_more_attempts(self):
        src, clock, net, fs, _ = fetch_with([http(429), http(429)], utc(10, 20, 0), kinds=("tiingo_prices",), keys="A")
        self.assertEqual(clock.waits(), [40 * 60 + 90])
        self.assertEqual(len(net.urls), 2)                                    # после второго 429 третьей попытки нет
        self.assertIn("лимит источника цен исчерпан повторно", fs[0].error)
        self.assertIsNone(fs[0].data)

    def test_only_one_wait_per_run_a_later_429_on_another_request_fails_at_once(self):
        src, clock, net, fs, _ = fetch_with([http(429), OK, http(429), OK], utc(10, 20, 0), kinds=("tiingo_prices",) * 2, keys="AB")
        self.assertEqual(len(clock.waits()), 1)
        self.assertIsNone(fs[0].error)
        self.assertIn("лимит источника цен исчерпан повторно", fs[1].error)
        self.assertEqual(len(net.urls), 3)                                    # одно обращение, без повторов и без ожидания
        self.assertEqual(len(src.rate_waits), 1)

    def test_with_the_tiingo_cap_a_429_is_not_waited_for(self):
        src, clock, net, fs, out = fetch_with([http(429)], utc(10, 20, 0), cap=5, kinds=("tiingo_prices",), keys="A")
        self.assertEqual(clock.waits(), [])
        self.assertEqual(len(net.urls), 1)
        self.assertIn("429", fs[0].error)
        self.assertEqual(src.rate_waits, [])
        self.assertNotIn("лимит источника цен", out)

    def test_any_other_error_keeps_three_attempts_and_the_old_pauses(self):
        for err in (http(500), OSError("boom"), http(403)):
            src, clock, net, fs, out = fetch_with([err, err, err], utc(10, 20, 0), kinds=("tiingo_prices",), keys="A")
            self.assertEqual(len(net.urls), 3, err)
            self.assertEqual(clock.sleeps, [0, 1, 0, 2, 0, 3], err)           # пауза между запросами и 1, 2, 3 с -- как до правки
            self.assertEqual(src.rate_waits, [])
            self.assertNotIn("лимит источника цен", out + (fs[0].error or ""))

    def test_a_429_from_sec_is_not_waited_for(self):
        e = http(429, "https://data.sec.gov/api/xbrl/companyfacts/CIK0000001000.json")
        src, clock, net, fs, out = fetch_with([e, e, e], utc(10, 20, 0), kinds=("sec_facts",), keys=("1000",))
        self.assertEqual(clock.waits(), [])
        self.assertEqual(len(net.urls), 3)
        self.assertEqual(src.rate_waits, [])
        self.assertNotIn("лимит источника цен", out)

    def test_the_repeat_after_the_wait_does_not_spend_one_of_the_three_attempts(self):
        src, clock, net, fs, _ = fetch_with([http(429), OSError("x"), OSError("y"), OK], utc(10, 20, 0), kinds=("tiingo_prices",), keys="A")
        self.assertEqual(len(clock.waits()), 1)
        self.assertEqual(len(net.urls), 4)
        self.assertIsNone(fs[0].error)

    def test_the_wait_record_names_start_end_and_the_request(self):
        src, clock, _, _, _ = fetch_with([OK, http(429), OK], utc(10, 20, 0), kinds=("tiingo_prices", "tiingo_meta"), keys="AB")
        (w,) = src.rate_waits
        self.assertEqual((w["started"], w["ended"]), ("2026-12-14T10:20:00+00:00", "2026-12-14T11:01:30+00:00"))
        self.assertEqual(w["request"], "tiingo_meta_B")
        self.assertEqual(w["tiingo_request_number"], 2)                       # второе обращение к Tiingo за запуск

    def test_the_real_clock_and_sleep_are_used_when_none_are_given(self):
        s = H.LiveSource(sec_ua="x y@z.org", token="TOK", pause=0)
        with mock.patch("time.sleep") as sl, mock.patch("urllib.request.urlopen", Net([http(429), OK])), redirect_stdout(io.StringIO()):
            f = s.fetch("tiingo_prices", "A")
        self.assertIsNone(f.error)
        self.assertTrue(any(c.args[0] >= 90 for c in sl.call_args_list))
        self.assertEqual(len(s.rate_waits), 1)


class WaitedSource(TH.FakeSource):
    """Искусственные данные + запись ожидания, как у живого источника."""

    def __init__(self, waits):
        super().__init__()
        self.rate_waits = waits


W = {"started": "2026-12-14T10:20:00+00:00", "ended": "2026-12-14T11:01:30+00:00", "until": "2026-12-14T11:01:30+00:00",
     "request": "tiingo_meta_B", "tiingo_request_number": 51}


def read_run(d):
    with open(os.path.join(d, "run_info.json"), encoding="utf-8") as fh:
        info = json.load(fh)
    with open(os.path.join(d, "REPORT.md"), encoding="utf-8") as fh:
        return info, fh.read()


class TestWaitIsRecorded(unittest.TestCase):
    def run_main(self, src):
        with TH.FixtureTree(self, True), mock.patch.object(H, "make_source", lambda a: src), tempfile.TemporaryDirectory() as d, redirect_stdout(io.StringIO()):
            self.assertEqual(H.main(["run", "--out", d]), 0)
            info, report = read_run(d)
        return info, report

    def test_the_wait_is_in_run_info_and_in_one_report_line_next_to_the_run_data_saying_it_is_not_a_deviation(self):
        info, report = self.run_main(WaitedSource([W]))
        self.assertEqual(info["meta"]["price_limit_waits"], [W])
        lines = [ln for ln in report.splitlines() if "Ожидание сброса часового предела" in ln]
        self.assertEqual(len(lines), 1)
        self.assertIn("2026-12-14T10:20:00+00:00", lines[0])
        self.assertIn("2026-12-14T11:01:30+00:00", lines[0])
        self.assertIn("tiingo_meta_B", lines[0])
        self.assertIn("Это не отклонение по п. 8.3", lines[0])
        i = report.splitlines().index(lines[0])
        self.assertTrue(report.splitlines()[i - 1].startswith("- Выгрузок:"))        # рядом со сведениями о запуске
        dev = report.split("## Отклонения (п. 8.3)")[1]
        self.assertNotIn("предел", dev.split("## Толкования")[0])                    # в отклонения не попало

    def test_without_a_wait_there_is_no_report_line_and_the_live_source_records_an_empty_list(self):
        info, report = self.run_main(WaitedSource([]))
        self.assertEqual(info["meta"]["price_limit_waits"], [])
        self.assertNotIn("Ожидание сброса", report)
        info, report = self.run_main(TH.FakeSource())                                 # источник без записи (как сохранённые ответы): ключа нет, а не «0»
        self.assertNotIn("price_limit_waits", info["meta"])
        self.assertNotIn("Ожидание сброса", report)


    def test_a_probe_run_records_the_wait_too(self):
        src = TH.ProbeSource()
        src.rate_waits = [W]
        with mock.patch.object(H, "LiveSource", return_value=src), redirect_stdout(io.StringIO()), tempfile.TemporaryDirectory() as d:
            H.main(["selftest", "--tickers", "ZZZA,ZZZB", "--out", os.path.join(d, "o")])
            info, report = read_run(os.path.join(d, "o"))
        self.assertEqual(info["meta"]["price_limit_waits"], [W])
        self.assertEqual(sum(1 for ln in report.splitlines() if "Ожидание сброса часового предела" in ln), 1)


class TestNewPinName(unittest.TestCase):
    def test_the_pin_name_is_the_second_file_and_the_first_one_is_only_named_as_superseded(self):
        self.assertEqual(H.PIN_FILE, "mailbox/PREREG_2026-12-08_VALUATION_HISTORY_CHECK_PIN_2.md")
        self.assertEqual(H.PIN_SUPERSEDED, "mailbox/PREREG_2026-12-08_VALUATION_HISTORY_CHECK_PIN.md")

    def test_make_pin_starts_after_the_operator_block_with_supersedes_and_the_paragraph(self):
        text = H.make_pin(TH.fake_git(), TH.NO_TREE)
        lines = text.splitlines()
        self.assertEqual(lines[0], "## ДЛЯ ОПЕРАТОРА")
        i = lines.index("") + 0
        rest = [ln for ln in lines[i:] if ln.strip()]
        self.assertEqual(rest[0], "supersedes: mailbox/PREREG_2026-12-08_VALUATION_HISTORY_CHECK_PIN.md")
        self.assertEqual(rest[1], "Первое закрепление (коммит f53bcce207fd4cb68c87af78c172be3f72a6b054, слито 14.12.2026) не использовано: прогон по нему не запускался и "
                                  "расчётов на прошлых датах не было. Перед запуском архитектор посчитал, что прогону нужно около 65 обращений к источнику цен при пределе "
                                  "50 в час; инструмент научен ждать сброса предела, код изменился, поэтому закрепление выпущено заново. Прежний файл остаётся в репозитории без изменений.")
        self.assertEqual(H.parse_pin(text)["companies"][0]["cik"], "")           # машинная часть по-прежнему читается

    def pin_git(self, store):
        base = TH.fake_git()

        def run(args):
            if args[0] == "show":                                                  # файл «лежит в коммите» только под своим путём
                body = store.get(args[1][len("HEAD:"):])
                return (0, body) if body else (128, "")
            return base(args)
        return run

    def valid_pin_text(self):
        exp = H.pin_content_expected(TH.fake_git(), TH.NO_TREE)
        exp["companies"] = [dict(c) for c in TH.COMPANIES]
        return "## ДЛЯ ОПЕРАТОРА\n\n```json\n%s\n```\n" % json.dumps(exp, ensure_ascii=False)

    def test_the_lock_reads_only_the_new_name_three_states_of_the_commit(self):
        text = self.valid_pin_text()
        for store, code in (({}, "PIN_MISSING"), ({H.PIN_SUPERSEDED: text}, "PIN_MISSING"), ({H.PIN_FILE: text}, None), ({H.PIN_FILE: text, H.PIN_SUPERSEDED: "x"}, None)):
            git = self.pin_git(store)
            if code:
                with self.assertRaises(H.NamedRefusal) as cm:
                    H.check_lock(TH.NO_TREE, git)
                self.assertEqual(cm.exception.code, code, sorted(store))
            else:
                pin, comp = H.check_lock(TH.NO_TREE, git)
                self.assertEqual(len(comp), len(H.TICKERS), sorted(store))

    def test_run_with_only_the_old_file_refuses_pin_missing_before_any_network(self):
        text = self.valid_pin_text()
        with TH.FixtureTree(self, False) as fx, mock.patch.object(H, "git_runner", lambda root=None: self.pin_git({H.PIN_SUPERSEDED: text})):
            with mock.patch("urllib.request.urlopen", side_effect=AssertionError("сеть")), tempfile.TemporaryDirectory() as d, \
                    mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                self.assertEqual(H.main(["run", "--out", d]), 2)
        self.assertIn("PIN_MISSING", err.getvalue())


if __name__ == "__main__":
    unittest.main()
