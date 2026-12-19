"""Расписание снимков ожиданий аналитиков: выбор дня, защита от опоздавшего слота и повтора, «ключа нет в файлах».

Пины проверяют СВОЙСТВА через потребителей (schedule_guard.main/watch, estimates_publish.publish, estimates_snapshot.run),
без сети, git и gh: мир подменён. Workflow читается из блока mailbox/REPORT_2026-12-19_ESTIMATES_SNAPSHOT_WORKFLOW.md: то, что поставит оператор, и есть предмет теста.
"""
import contextlib
import datetime as dt
import io
import json
import os
import re
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))

import schedule_guard as G          # noqa: E402
import estimates_publish as P       # noqa: E402
import estimates_snapshot as E      # noqa: E402

UTC = dt.timezone.utc
WF = os.path.join(REPO, "mailbox", "REPORT_2026-12-19_ESTIMATES_SNAPSHOT_WORKFLOW.md")
NAME = "estimates-snapshot"
KEY = "AVKEY-9f3a77c1"


def at(d, hh, mm):
    return dt.datetime(2026, 12, d, hh, mm, tzinfo=UTC)


def wf_text():
    """Содержимое .github/workflows/estimates_snapshot.yml из блока отчёта (бот не может писать в .github/workflows)."""
    with open(WF, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"### `\.github/workflows/estimates_snapshot\.yml`[^\n]*\n\s*```yaml\n(.*?)```", text, re.S)
    assert m, "в отчёте нет блока estimates_snapshot.yml"
    return m.group(1)


def steps():
    """-> [(имя, текст шага)] из реального workflow."""
    parts = re.split(r"(?m)^      - ", wf_text())[1:]
    return [(re.search(r"name:\s*(.*)", p).group(1) if "name:" in p else "", p) for p in parts]


class GuardWorld:
    """Фиктивные git/gh: на main лежат только перечисленные файлы."""
    def __init__(self, files=()):
        self.files = set(files)

    def sh(self, *cmd):
        if cmd[:3] == ("git", "fetch", "--quiet"):
            return 0, "", ""
        if cmd[:3] == ("git", "ls-tree", "--name-only"):
            p = cmd[-1]
            return 0, (p + "\n" if p in self.files else ""), ""
        if cmd[:2] == ("git", "log"):
            return 0, "abc\n", ""
        if cmd[:3] == ("gh", "run", "list"):
            return 0, "[]", ""
        return 1, "", "unexpected %r" % (cmd,)


def manifest(day):
    return "Reports/estimates_snapshots/%s/MANIFEST.json" % day


class Base(unittest.TestCase):
    def patch(self, obj, name, value):
        old = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(setattr, obj, name, old)

    def world(self, files=(), now=None):
        self.patch(G, "sh", GuardWorld(files).sh)
        if now is not None:
            self.patch(G, "utcnow", lambda: now)
        wfdir = tempfile.mkdtemp()
        with open(os.path.join(wfdir, "estimates_snapshot.yml"), "w", encoding="utf-8") as f:
            f.write(wf_text())
        self.patch(G, "WF_DIR", wfdir)

    def run_check(self, now, files=(), event="schedule"):
        """CLI `schedule_guard.py check estimates-snapshot` в момент now -> флаги, записанные в $GITHUB_ENV."""
        self.world(files, now)
        envf = os.path.join(tempfile.mkdtemp(), "env")
        for k, v in (("GITHUB_ENV", envf), ("GITHUB_EVENT_NAME", event)):
            old = os.environ.get(k)
            os.environ[k] = v
            self.addCleanup(lambda k=k, old=old: os.environ.pop(k, None) if old is None
                            else os.environ.__setitem__(k, old))
        with contextlib.redirect_stdout(io.StringIO()):
            rc = G.main(["x", "check", NAME])
        self.assertEqual(rc, 0)
        if not os.path.exists(envf):
            return {}
        with open(envf, encoding="utf-8") as f:
            return dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)


class TestWorkflowFile(unittest.TestCase):
    def test_slots_are_main_2323_and_a_reserve_ninety_minutes_later(self):
        crons = re.findall(r"^\s*-\s*cron:\s*['\"]([^'\"]+)['\"]", wf_text(), re.M)
        self.assertEqual(len(crons), 2)
        self.assertEqual(crons[0], "23 23 * * *")
        c = G.parse_cron(crons[1])
        (h,), (m,) = sorted(c["hour"]), sorted(c["min"])
        self.assertEqual(at(2, h, m) - at(1, 23, 23), dt.timedelta(minutes=90))
        self.assertIn("workflow_dispatch:", wf_text())

    def test_key_is_scoped_to_the_tool_and_publish_steps_only(self):
        text = wf_text()
        self.assertEqual(text.count("secrets.ALPHAVANTAGE_KEY"), 2)
        self.assertNotRegex(text, r"(?m)^env:")                      # не на уровне workflow
        self.assertNotRegex(text, r"(?m)^    env:")                  # не на уровне job
        for name, body in steps():
            runs_key_tool = "estimates_snapshot.py" in body or "estimates_publish.py" in body
            self.assertEqual("ALPHAVANTAGE_KEY" in body, runs_key_tool, name)
        guard = [b for n, b in steps() if "schedule_guard.py" in b][0]
        self.assertNotIn("ALPHAVANTAGE_KEY", guard)

    def test_order_guard_then_tool_then_publish_and_both_gated(self):
        t = wf_text()
        g, s, p = (t.index(x) for x in ("schedule_guard.py check estimates-snapshot",
                                         "tools/estimates_snapshot.py", "tools/estimates_publish.py"))
        self.assertLess(g, s)
        self.assertLess(s, p)
        for name, body in steps()[2:]:
            self.assertIn("env.ALREADY_PUBLISHED != '1'", body, name)
            self.assertIn("env.LATE_SLOT != '1'", body, name)
        self.assertNotIn("continue-on-error", t)                      # красный шаг не должен проходить в публикацию
        self.assertIn('--as-of "$AS_OF" --out-dir Reports/estimates_snapshots', t)

    def test_there_is_no_direct_git_write_in_the_workflow(self):
        self.assertNotRegex(wf_text(), r"git (add|commit|push)")      # публикует только autocommit (PR + слияние)


class TestSnapshotDay(Base):
    def test_main_and_reserve_slots_are_the_same_snapshot_day(self):
        self.assertEqual(G.snapshot_day(NAME, at(10, 23, 23)), dt.date(2026, 12, 10))
        self.assertEqual(G.snapshot_day(NAME, at(11, 0, 53)), dt.date(2026, 12, 10))   # резерв — вчерашний день
        self.assertEqual(G.snapshot_day(NAME, at(11, 2, 59)), dt.date(2026, 12, 10))
        self.assertEqual(G.snapshot_day(NAME, at(11, 23, 23)), dt.date(2026, 12, 11))

    def test_manual_run_snapshots_the_date_of_the_run(self):
        self.assertEqual(G.snapshot_day(NAME, at(11, 10, 0), "workflow_dispatch"), dt.date(2026, 12, 11))

    def test_a_schedule_run_outside_the_evening_window_is_late(self):
        for hh in (3, 10, 15, 22):
            self.assertTrue(G.late_slot(NAME, at(11, hh, 0), "schedule"), hh)
        for hh, mm in ((23, 0), (23, 23), (0, 53), (2, 59)):
            self.assertFalse(G.late_slot(NAME, at(11, hh, mm), "schedule"), (hh, mm))
        self.assertFalse(G.late_slot(NAME, at(11, 10, 0), "workflow_dispatch"))

    def test_late_schedule_slot_sets_late_flag_and_no_date(self):
        f = self.run_check(at(11, 10, 0))
        self.assertEqual(f.get("LATE_SLOT"), "1")
        self.assertNotIn("AS_OF", f)

    def test_main_slot_runs_with_its_own_date(self):
        self.assertEqual(self.run_check(at(10, 23, 30)), {"AS_OF": "2026-12-10"})

    def test_reserve_runs_for_the_previous_day_when_main_was_missed(self):
        self.assertEqual(self.run_check(at(11, 0, 55)), {"AS_OF": "2026-12-10"})        # а не 2026-12-11

    def test_reserve_after_a_published_main_slot_does_nothing(self):
        f = self.run_check(at(11, 0, 55), files={manifest("2026-12-10")})
        self.assertEqual(f.get("ALREADY_PUBLISHED"), "1")

    def test_second_manual_run_the_same_day_is_refused(self):
        f = self.run_check(at(11, 10, 0), files={manifest("2026-12-11")}, event="workflow_dispatch")
        self.assertEqual(f.get("ALREADY_PUBLISHED"), "1")             # лимит поставщика 25 запросов/сутки

    def test_yesterdays_snapshot_does_not_block_todays(self):
        f = self.run_check(at(11, 23, 30), files={manifest("2026-12-10")})
        self.assertNotIn("ALREADY_PUBLISHED", f)
        self.assertEqual(f["AS_OF"], "2026-12-11")


class TestWatchdog(Base):
    def row(self, now, files=()):
        self.world(files)
        return G.watch(now, only=NAME)[0]

    def test_reserve_slot_belongs_to_the_previous_day_in_the_watchdog(self):
        self.world()
        self.assertEqual(G.period_slots(NAME, dt.date(2026, 12, 10)), [at(10, 23, 23), at(11, 0, 53)])

    def test_missed_day_is_missing_after_the_reserve_not_hidden(self):
        r = self.row(at(11, 10, 0))
        self.assertEqual((r["state"], r["period"]), (G.MISSING, "2026-12-10"))
        self.assertIsNotNone(r["alert"])

    def test_workflow_not_installed_yet_is_named_not_unknown_and_silent(self):
        self.world()
        os.remove(os.path.join(G.WF_DIR, "estimates_snapshot.yml"))
        r = G.watch(at(11, 10, 0), only=NAME)[0]
        self.assertEqual(r["state"], G.NOT_REQUIRED)
        self.assertIn("не установлен", r["detail"])
        self.assertIsNone(r["alert"])

    def test_installed_workflow_is_watched_even_with_the_flag(self):
        r = self.row(at(11, 10, 0))                 # файл есть, день не опубликован -> не молчим
        self.assertNotEqual(r["state"], G.NOT_REQUIRED)

    def test_published_day_is_quiet(self):
        r = self.row(at(11, 10, 0), files={manifest("2026-12-10")})
        self.assertEqual(r["state"], G.PUBLISHED)
        self.assertIsNone(r["alert"])


# ---------------------------------------------------------------------------------------------
# проверка «ключа нет в файлах» и путь публикации
# ---------------------------------------------------------------------------------------------
def make_day(base, day, files):
    d = os.path.join(base, day)
    os.makedirs(d)
    for n, t in files.items():
        with open(os.path.join(d, n), "w", encoding="utf-8") as f:
            f.write(t)
    return d


class TestPublishCheck(unittest.TestCase):
    def go(self, base, day="2026-12-10", key=KEY):
        calls, logs = [], []
        rc = P.publish(day, base, key, publisher=lambda *a, **k: calls.append((a, k)), out=logs.append)
        return rc, calls, "\n".join(logs)

    def test_clean_day_is_published_through_autocommit_with_only_the_day_dir(self):
        with tempfile.TemporaryDirectory() as b:
            make_day(b, "2026-12-10", {"MANIFEST.json": "{}", "AAA.json": '{"source_url": "x?apikey=REDACTED"}'})
            rc, calls, _ = self.go(b)
            self.assertEqual(rc, 0)
            (args, _), = calls
            self.assertEqual(args[0], [os.path.join(b, "2026-12-10")])
            self.assertEqual(args[1], "estimates snapshot 2026-12-10")

    def test_key_value_in_any_file_blocks_publication_and_is_not_echoed(self):
        for planted in ('{"raw": "oops %s"}' % KEY, '{"u": "x?apikey=REDACTED&k=%s"}' % KEY):
            with tempfile.TemporaryDirectory() as b:
                make_day(b, "2026-12-10", {"MANIFEST.json": "{}", "AAA.json": planted})
                rc, calls, log = self.go(b)
                self.assertEqual((rc, calls), (1, []))
                self.assertIn("AAA.json", log)
                self.assertNotIn(KEY, log)

    def test_url_encoded_key_is_caught(self):
        with tempfile.TemporaryDirectory() as b:
            make_day(b, "2026-12-10", {"MANIFEST.json": '{"x": "a%2Bb%2Fc%3Dd"}'})
            self.assertEqual(self.go(b, key="a+b/c=d")[:2], (1, []))

    def test_an_apikey_that_is_not_redacted_blocks_publication(self):
        with tempfile.TemporaryDirectory() as b:
            make_day(b, "2026-12-10", {"MANIFEST.json": '{"u": "https://a/q?apikey=OTHERVALUE"}'})
            self.assertEqual(self.go(b)[:2], (1, []))

    def test_no_key_to_check_against_is_a_refusal_not_a_pass(self):
        for key in (None, ""):
            with tempfile.TemporaryDirectory() as b:
                make_day(b, "2026-12-10", {"MANIFEST.json": "{}"})
                rc, calls, log = self.go(b, key=key)
                self.assertEqual((rc, calls), (1, []))
                self.assertIn("ALPHAVANTAGE_KEY", log)

    def test_missing_dir_missing_manifest_and_foreign_files_block_publication(self):
        with tempfile.TemporaryDirectory() as b:
            self.assertEqual(self.go(b)[:2], (1, []))
        with tempfile.TemporaryDirectory() as b:
            make_day(b, "2026-12-10", {"AAA.json": "{}"})
            self.assertEqual(self.go(b)[:2], (1, []))
        with tempfile.TemporaryDirectory() as b:
            make_day(b, "2026-12-10", {"MANIFEST.json": "{}", "notes.txt": "x"})
            self.assertEqual(self.go(b)[:2], (1, []))

    def test_a_failed_publication_is_a_failed_step(self):
        def fail(*a, **k):
            raise SystemExit(1)
        with tempfile.TemporaryDirectory() as b:
            make_day(b, "2026-12-10", {"MANIFEST.json": "{}"})
            self.assertEqual(P.publish("2026-12-10", b, KEY, publisher=fail, out=lambda s: None), 1)

    def test_the_default_publisher_is_autocommit_publish_or_exit(self):
        import autocommit
        seen = []
        orig = autocommit.publish_or_exit
        autocommit.publish_or_exit = lambda *a, **k: seen.append((a, k))
        try:
            with tempfile.TemporaryDirectory() as b:
                make_day(b, "2026-12-10", {"MANIFEST.json": "{}"})
                self.assertEqual(P.publish("2026-12-10", b, KEY, out=lambda s: None), 0)
        finally:
            autocommit.publish_or_exit = orig
        self.assertEqual(len(seen), 1)


# ---------------------------------------------------------------------------------------------
# сквозной: инструмент (фейковая сеть) -> проверка; пустой секрет и ответ-лимит
# ---------------------------------------------------------------------------------------------
CAL = "symbol,name,reportDate,fiscalDateEnding,estimate,currency\nAAA,A,2026-12-10,2026-11-30,1.1,USD\n"
OK = json.dumps({"symbol": "AAA", "estimates": [{"date": "2026-12-31", "horizon": "fiscal year",
                                                  "eps_estimate_average": "1.5"}]})
LIMIT = json.dumps({"Information": "standard API rate limit is 25 requests per day. key=%s" % KEY})


class Net:
    def __init__(self, ticker_answer):
        self.urls, self.ans = [], ticker_answer

    def get(self, url):
        self.urls.append(url)
        return CAL if "EARNINGS_CALENDAR" in url else self.ans

    def deps(self):
        return {"get": self.get, "sleep": lambda s: None, "now": lambda: at(10, 23, 30)}


class TestEndToEnd(unittest.TestCase):
    def test_a_normal_day_passes_the_check_and_carries_the_number_as_given(self):
        with tempfile.TemporaryDirectory() as b:
            _, code = E.run("2026-12-10", b, ["AAA"], 24, KEY, Net(OK).deps(), lambda s: None)
            self.assertEqual(code, 0)
            self.assertEqual(P.check_day_dir(os.path.join(b, "2026-12-10"), KEY), [])

    def test_provider_limit_gives_exit_4_with_the_refusal_named_and_the_leaked_key_scrubbed(self):
        with tempfile.TemporaryDirectory() as b:
            _, code = E.run("2026-12-10", b, ["AAA"], 24, KEY, Net(LIMIT).deps(), lambda s: None)
            self.assertEqual(code, 4)             # шаг инструмента красный -> шаг публикации в workflow не стартует
            with open(os.path.join(b, "2026-12-10", "MANIFEST.json"), encoding="utf-8") as f:
                man = json.load(f)
            self.assertEqual(man["snapshots"], [])
            self.assertIn("Information", man["refusals"][0]["refusal"])
            self.assertEqual(P.check_day_dir(os.path.join(b, "2026-12-10"), KEY), [])

    def test_empty_secret_is_a_named_refusal_without_any_network_request(self):
        net = Net(OK)
        old = os.environ.get("ALPHAVANTAGE_KEY")
        os.environ["ALPHAVANTAGE_KEY"] = ""
        self.addCleanup(lambda: os.environ.pop("ALPHAVANTAGE_KEY", None) if old is None
                        else os.environ.__setitem__("ALPHAVANTAGE_KEY", old))
        with tempfile.TemporaryDirectory() as b:
            lines = []
            code = E.main(["--as-of", "2026-12-10", "--out-dir", b], deps=net.deps(), out=lines.append)
            self.assertEqual(code, 2)
            self.assertEqual(net.urls, [])
            self.assertIn("ALPHAVANTAGE_KEY", "\n".join(lines))
            self.assertEqual(os.listdir(b), [])


if __name__ == "__main__":
    unittest.main()
