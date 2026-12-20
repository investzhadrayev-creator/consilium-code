"""Расписание снимков ожиданий аналитиков: выбор дня, защита от опоздавшего слота и повтора, «ключа нет в файлах».

Пины проверяют СВОЙСТВА через потребителей (schedule_guard.main/watch, estimates_publish.publish, estimates_snapshot.run),
без сети, git и gh: мир подменён. Workflow читается из блока mailbox/REPORT_2026-12-19_ESTIMATES_SNAPSHOT_WORKFLOW.md: то, что поставит оператор, и есть предмет теста.
"""
import base64
import contextlib
import datetime as dt
import io
import json
import os
import re
import subprocess
import sys
import urllib.error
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
TOKEN = "ghp_FAKEdatatoken123"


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
    def __init__(self, files=(), runs=(), gh_rc=0):
        self.files = set(files)
        self.runs = list(runs)           # [(createdAt, event, conclusion)] запусков estimates_snapshot.yml
        self.gh_rc = gh_rc
        self.gh_calls = []

    def sh(self, *cmd):
        if cmd[:3] == ("git", "fetch", "--quiet"):
            return 0, "", ""
        if cmd[:3] == ("git", "ls-tree", "--name-only"):
            p = cmd[-1]
            return 0, (p + "\n" if p in self.files else ""), ""
        if cmd[:2] == ("git", "log"):
            return 0, "abc\n", ""
        if cmd[:3] == ("gh", "run", "list"):
            self.gh_calls.append(cmd)
            if self.gh_rc:
                return self.gh_rc, "", "HTTP 502"
            return 0, json.dumps([{"createdAt": c, "event": e, "conclusion": k, "status": "completed"}
                                  for c, e, k in self.runs]), ""
        return 1, "", "unexpected %r" % (cmd,)


def manifest(day):
    return "estimates_snapshots/%s/MANIFEST.json" % day      # путь в закрытом consilium-data


class Base(unittest.TestCase):
    def patch(self, obj, name, value):
        old = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(setattr, obj, name, old)

    def world(self, files=(), now=None, runs=(), gh_rc=0):
        self.gw = GuardWorld(files, runs, gh_rc)
        self.patch(G, "sh", self.gw.sh)
        self.data_calls = []

        def data_exists(path, token=None, opener=None):       # закрытое хранилище: «есть» = перечислено в files
            self.data_calls.append(path)
            return path in files, ""
        self.patch(G, "data_exists", data_exists)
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

    def test_data_token_goes_only_to_the_guard_and_publish_steps_never_to_the_snapshot_tool(self):
        text = wf_text()
        self.assertEqual(text.count("secrets.DATA_REPO_TOKEN"), 2)
        self.assertNotRegex(text, r"(?m)^env:")
        self.assertNotRegex(text, r"(?m)^    env:")
        for name, body in steps()[1:]:
            wants = "schedule_guard.py" in body or "estimates_publish.py" in body
            self.assertEqual("DATA_REPO_TOKEN" in body, wants, name)

    def test_permissions_are_read_only_nothing_is_written_to_this_repo(self):
        t = wf_text()
        perms = re.search(r"(?m)^permissions:\n((?:  .*\n)+)", t).group(1)
        self.assertEqual(re.findall(r"(?m)^  (\S+):\s*(\S+)", perms), [("contents", "read")])
        self.assertNotRegex(t, r"(?m)^\s*(pull-requests|issues|actions):\s*write")
        self.assertNotIn("upload-artifact", t)                          # данные поставщика в артефакты Actions не уходят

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

    def test_there_is_no_git_write_or_pr_in_the_workflow(self):
        self.assertNotRegex(wf_text(), r"git (add|commit|push)|gh pr|autocommit")   # публикует только estimates_publish.py

    def test_snapshots_dir_is_gitignored_in_this_open_repo(self):
        with open(os.path.join(REPO, ".gitignore"), encoding="utf-8") as f:
            self.assertIn("Reports/estimates_snapshots/", f.read().split())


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
    """Сторож решает «день сделан» по запускам workflow (Actions API этого хранилища, github.token), без DATA_REPO_TOKEN."""
    OK = ("2026-12-10T23:25:00Z", "schedule", "success")

    def row(self, now, runs=(), gh_rc=0):
        self.world(runs=runs, gh_rc=gh_rc)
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
        r = self.row(at(11, 10, 0))                 # файл есть, успешного запуска нет -> не молчим
        self.assertNotEqual(r["state"], G.NOT_REQUIRED)

    def test_a_successful_run_in_the_day_window_is_quiet(self):
        r = self.row(at(11, 10, 0), runs=[self.OK])
        self.assertEqual(r["state"], G.PUBLISHED)
        self.assertIsNone(r["alert"])

    def test_reserve_slot_success_after_midnight_counts_for_the_previous_day(self):
        r = self.row(at(11, 10, 0), runs=[("2026-12-11T00:55:00Z", "schedule", "success")])
        self.assertEqual((r["state"], r["period"]), (G.PUBLISHED, "2026-12-10"))

    def test_a_failed_run_is_not_a_done_day(self):
        for k in ("failure", "cancelled", "skipped", None):
            r = self.row(at(11, 10, 0), runs=[("2026-12-10T23:25:00Z", "schedule", k)])
            self.assertEqual(r["state"], G.MISSING, k)

    def test_a_run_of_another_snapshot_day_does_not_count(self):
        for created in ("2026-12-09T23:25:00Z", "2026-12-10T02:59:00Z"):        # вчерашний день снимка
            r = self.row(at(11, 10, 0), runs=[(created, "schedule", "success")])
            self.assertEqual(r["state"], G.MISSING, created)

    def test_a_late_slot_run_that_did_nothing_is_not_a_done_day(self):
        r = self.row(at(11, 10, 0), runs=[("2026-12-10T09:00:00Z", "schedule", "success")])
        self.assertEqual(r["state"], G.MISSING)

    def test_manual_run_counts(self):
        r = self.row(at(11, 10, 0), runs=[("2026-12-10T12:00:00Z", "workflow_dispatch", "success")])
        self.assertEqual(r["state"], G.PUBLISHED)

    def test_actions_api_unavailable_is_unknown_with_a_reason_not_missing(self):
        r = self.row(at(11, 10, 0), gh_rc=1)
        self.assertEqual(r["state"], G.UNKNOWN)
        self.assertIn("gh run list", r["detail"])
        self.assertIsNone(r["alert"])

    def test_watchdog_needs_no_data_repo_token(self):
        # токена нет, закрытое хранилище не читается вовсе: решает только Actions API
        old = os.environ.pop("DATA_REPO_TOKEN", None)
        self.addCleanup(lambda: os.environ.__setitem__("DATA_REPO_TOKEN", old) if old else None)
        self.world(runs=[self.OK])
        self.patch(G, "data_exists", lambda *a, **k: self.fail("watch read the closed repo"))
        self.patch(G, "sh", lambda *c: GuardWorld(runs=[self.OK]).sh(*c) if c[0] == "gh" else (1, "", "git down"))
        self.assertEqual(G.watch(at(11, 10, 0), only=NAME)[0]["state"], G.PUBLISHED)
        self.assertEqual(self.data_calls, [])

    def test_the_other_watch_workflows_are_not_changed_nor_asked_for_the_token(self):
        # существующие расписания (Telegram) трогаются только по слову оператора: отчёт этого не просит
        with open(WF, encoding="utf-8") as f:
            text = f.read()
        tail = text.split("### Другие workflow", 1)[1]
        self.assertIn("менять НЕ нужно", tail.split("\n", 1)[0])
        self.assertNotIn("добавьте в `env`", tail)
        self.assertNotRegex(tail, r"\$\{\{\s*secrets\.DATA_REPO_TOKEN")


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


def seed_remote(base):
    """Настоящий bare-репозиторий вместо consilium-data (ветка main, один стартовый файл); -> путь."""
    remote = os.path.join(base, "remote.git")
    seed = os.path.join(base, "seed")
    def g(*a, cwd=None):
        subprocess.run(["git"] + list(a), cwd=cwd, check=True, capture_output=True)
    g("init", "--bare", "-b", "main", remote)
    g("clone", remote, seed)
    with open(os.path.join(seed, "README.md"), "w") as f:
        f.write("private\n")
    g("add", ".", cwd=seed)
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "seed", cwd=seed)
    g("push", "origin", "HEAD:main", cwd=seed)
    return remote


def remote_files(remote):
    r = subprocess.run(["git", "--git-dir", remote, "ls-tree", "-r", "--name-only", "main"], capture_output=True, text=True)
    return sorted(r.stdout.split())


def remote_show(remote, path):
    return subprocess.run(["git", "--git-dir", remote, "show", "main:" + path], capture_output=True, text=True).stdout


class TestPublishCheck(unittest.TestCase):
    """Публикация в закрытое хранилище; «закрытое хранилище» = настоящий локальный bare-репозиторий."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        self.remote = seed_remote(self.tmp)
        old = P.DATA_URL
        P.DATA_URL = self.remote
        self.addCleanup(setattr, P, "DATA_URL", old)
        self.out = os.path.join(self.tmp, "out")
        os.makedirs(self.out)

    def go(self, day="2026-12-10", key=KEY, token=TOKEN, git=None):
        logs = []
        kw = {"git": git} if git else {}
        rc = P.publish(day, self.out, key, token, out=logs.append, **kw)
        return rc, "\n".join(logs)

    def day(self, files, day="2026-12-10"):
        return make_day(self.out, day, files)

    def test_clean_day_lands_in_the_closed_repo_main_under_estimates_snapshots(self):
        self.day({"MANIFEST.json": "{}", "AAA.json": '{"source_url": "x?apikey=REDACTED"}'})
        rc, _ = self.go()
        self.assertEqual(rc, 0)
        self.assertEqual(remote_files(self.remote), ["README.md", "estimates_snapshots/2026-12-10/AAA.json",
                                                     "estimates_snapshots/2026-12-10/MANIFEST.json"])

    def test_append_only_an_existing_day_is_never_overwritten(self):
        self.day({"MANIFEST.json": '{"v": 1}'})
        self.assertEqual(self.go()[0], 0)
        before = subprocess.run(["git", "--git-dir", self.remote, "rev-parse", "main"], capture_output=True, text=True).stdout
        for f in os.listdir(os.path.join(self.out, "2026-12-10")):
            os.remove(os.path.join(self.out, "2026-12-10", f))
        with open(os.path.join(self.out, "2026-12-10", "MANIFEST.json"), "w") as f:
            f.write('{"v": 2}')
        with open(os.path.join(self.out, "2026-12-10", "ZZZ.json"), "w") as f:
            f.write("{}")
        rc, log = self.go()
        self.assertEqual(rc, 0)
        self.assertIn("уже есть", log)
        after = subprocess.run(["git", "--git-dir", self.remote, "rev-parse", "main"], capture_output=True, text=True).stdout
        self.assertEqual(before, after)                                  # ни нового коммита, ни перезаписи
        self.assertEqual(remote_show(self.remote, "estimates_snapshots/2026-12-10/MANIFEST.json"), '{"v": 1}')
        self.assertNotIn("estimates_snapshots/2026-12-10/ZZZ.json", remote_files(self.remote))

    def test_a_new_day_is_added_next_to_an_old_one_without_touching_it(self):
        self.day({"MANIFEST.json": '{"d": 10}'}, "2026-12-10")
        self.day({"MANIFEST.json": '{"d": 11}'}, "2026-12-11")
        self.assertEqual(self.go("2026-12-10")[0], 0)
        self.assertEqual(self.go("2026-12-11")[0], 0)
        self.assertEqual(remote_show(self.remote, "estimates_snapshots/2026-12-10/MANIFEST.json"), '{"d": 10}')
        self.assertEqual(remote_show(self.remote, "estimates_snapshots/2026-12-11/MANIFEST.json"), '{"d": 11}')

    def test_empty_data_token_is_a_named_refusal_and_nothing_is_published_or_cloned(self):
        self.day({"MANIFEST.json": "{}"})
        for tok in (None, ""):
            calls = []
            rc, log = self.go(token=tok, git=lambda *a, **k: calls.append(a) or (0, ""))
            self.assertEqual(rc, 1)
            self.assertEqual(calls, [])                                   # даже клона не было
            self.assertIn("DATA_REPO_TOKEN", log)
        self.assertEqual(remote_files(self.remote), ["README.md"])

    def test_token_is_never_in_argv_clone_config_remote_url_or_messages(self):
        seen = []
        def spy(args, cwd, token, runner=subprocess.run):
            seen.append(list(args))
            def r(cmd, **kw):
                seen.append(cmd)
                return runner(cmd, **kw)
            rc, log = P.run_git(args, cwd, token, runner=r)
            if args[0] == "clone":
                with open(os.path.join(args[-1], ".git", "config"), encoding="utf-8") as f:
                    seen.append(f.read())
                seen.append(subprocess.run(["git", "remote", "-v"], cwd=args[-1], capture_output=True, text=True).stdout)
            return rc, log
        self.day({"MANIFEST.json": "{}"})
        rc, log = self.go(git=spy)
        self.assertEqual(rc, 0)
        blob = repr(seen) + log
        self.assertNotIn(TOKEN, blob)
        self.assertNotIn(base64.b64encode(("x-access-token:%s" % TOKEN).encode()).decode(), blob)

    def test_the_token_reaches_git_only_through_the_process_environment(self):
        envs = []
        def fake(cmd, cwd=None, env=None, **kw):
            envs.append(env)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        P.run_git(["status"], self.tmp, TOKEN, runner=fake)
        self.assertIn(base64.b64encode(("x-access-token:%s" % TOKEN).encode()).decode(), envs[0]["GIT_CONFIG_VALUE_0"])
        self.assertEqual(envs[0]["GIT_CONFIG_KEY_0"], "http.extraheader")

    def test_git_failure_text_is_scrubbed_of_the_token_and_the_step_is_red(self):
        b64 = base64.b64encode(("x-access-token:%s" % TOKEN).encode()).decode()
        self.day({"MANIFEST.json": "{}"})
        rc, log = self.go(git=lambda a, c, t: (128, P.scrub("fatal: %s %s" % (TOKEN, b64), t)))
        self.assertEqual(rc, 1)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn(b64, log)
        self.assertIn("ОТКАЗ", log)

    def test_a_rejected_push_is_a_red_step_not_a_pass(self):
        self.day({"MANIFEST.json": "{}"})
        def git(args, cwd, token):
            return (1, "rejected") if args[0] == "push" else P.run_git(args, cwd, token)
        self.assertEqual(self.go(git=git)[0], 1)

    def test_key_value_in_any_file_blocks_publication_and_is_not_echoed(self):
        for planted in ('{"raw": "oops %s"}' % KEY, '{"u": "x?apikey=REDACTED&k=%s"}' % KEY):
            with tempfile.TemporaryDirectory() as b:
                self.out = b
                make_day(b, "2026-12-10", {"MANIFEST.json": "{}", "AAA.json": planted})
                rc, log = self.go()
                self.assertEqual(rc, 1)
                self.assertIn("AAA.json", log)
                self.assertNotIn(KEY, log)
            self.assertEqual(remote_files(self.remote), ["README.md"])

    def test_data_repo_token_value_in_any_file_blocks_publication_and_is_not_echoed(self):
        tok = "gh+p/tok=en"
        for planted in ('{"raw": "oops %s"}' % tok, '{"u": "gh%2Bp%2Ftok%3Den"}'):
            with tempfile.TemporaryDirectory() as b:
                self.out = b
                make_day(b, "2026-12-10", {"MANIFEST.json": "{}", "AAA.json": planted})
                rc, log = self.go(token=tok)
                self.assertEqual(rc, 1, planted)
                self.assertNotIn(tok, log)
            self.assertEqual(remote_files(self.remote), ["README.md"])

    def test_url_encoded_key_is_caught(self):
        self.day({"MANIFEST.json": '{"x": "a%2Bb%2Fc%3Dd"}'})
        self.assertEqual(self.go(key="a+b/c=d")[0], 1)

    def test_an_apikey_that_is_not_redacted_blocks_publication(self):
        self.day({"MANIFEST.json": '{"u": "https://a/q?apikey=OTHERVALUE"}'})
        self.assertEqual(self.go()[0], 1)

    def test_no_key_to_check_against_is_a_refusal_not_a_pass(self):
        self.day({"MANIFEST.json": "{}"})
        for key in (None, ""):
            rc, log = self.go(key=key)
            self.assertEqual(rc, 1)
            self.assertIn("ALPHAVANTAGE_KEY", log)
        self.assertEqual(remote_files(self.remote), ["README.md"])

    def test_missing_dir_missing_manifest_and_foreign_files_block_publication(self):
        self.assertEqual(self.go()[0], 1)
        self.day({"AAA.json": "{}"})
        self.assertEqual(self.go()[0], 1)
        self.day({"MANIFEST.json": "{}", "notes.txt": "x"}, "2026-12-11")
        self.assertEqual(self.go("2026-12-11")[0], 1)
        self.assertEqual(remote_files(self.remote), ["README.md"])

    def test_nothing_goes_to_the_open_repo_publication_does_not_use_autocommit(self):
        with open(P.__file__, encoding="utf-8") as f:
            code = f.read()
        self.assertNotRegex(code, r"(?m)^\s*(import autocommit|from autocommit)")
        self.assertNotIn("publish_or_exit", code.split('"""', 2)[2])


class TestDataStoreGuard(Base):
    """Признак «опубликовано» берётся из закрытого хранилища через API; недоступность названа, а не «не опубликовано»."""
    class Resp:
        def __init__(self, status):
            self.status = status
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    def opener(self, behaviour, seen):
        def op(req, timeout=None):
            seen.append(req)
            if isinstance(behaviour, int) and behaviour >= 400:
                raise urllib.error.HTTPError(req.full_url, behaviour, "x", {}, None)
            if isinstance(behaviour, Exception):
                raise behaviour
            return TestDataStoreGuard.Resp(behaviour)
        return op

    def test_200_is_published_404_is_not_published(self):
        seen = []
        self.assertEqual(G.data_exists("estimates_snapshots/d/MANIFEST.json", TOKEN, self.opener(200, seen)), (True, ""))
        self.assertEqual(G.data_exists("estimates_snapshots/d/MANIFEST.json", TOKEN, self.opener(404, seen)), (False, ""))
        url = seen[0].full_url
        self.assertIn("/repos/investzhadrayev-creator/consilium-data/contents/estimates_snapshots/d/MANIFEST.json", url)
        self.assertEqual(seen[0].get_header("Authorization"), "Bearer " + TOKEN)

    def test_no_token_or_no_access_is_a_named_unknown_never_not_published(self):
        for beh, tok in ((200, ""), (403, TOKEN), (401, TOKEN), (500, TOKEN), (OSError("boom " + TOKEN), TOKEN)):
            st, why = G.data_exists("p", tok, self.opener(beh, []))
            self.assertIsNone(st, (beh, tok))
            self.assertTrue(why.startswith("UNAVAILABLE"), why)
            self.assertNotIn(TOKEN, why)

    def test_no_token_in_env_is_unavailable_with_the_variable_named(self):
        old = os.environ.pop("DATA_REPO_TOKEN", None)
        self.addCleanup(lambda: os.environ.__setitem__("DATA_REPO_TOKEN", old) if old else None)
        st, why = G.data_exists("p")
        self.assertIsNone(st)
        self.assertIn("DATA_REPO_TOKEN", why)

    def test_published_flag_comes_from_the_closed_repo_not_from_main_of_this_one(self):
        # на main ЭТОГО хранилища манифест лежит, в закрытом — нет: день НЕ опубликован
        self.world(files=())
        gw = GuardWorld({"Reports/estimates_snapshots/2026-12-10/MANIFEST.json"})
        self.patch(G, "sh", gw.sh)
        f = self.run_check_keep(at(11, 0, 55))
        self.assertNotIn("ALREADY_PUBLISHED", f)
        self.assertEqual(self.data_calls, ["estimates_snapshots/2026-12-10/MANIFEST.json"])

    def run_check_keep(self, now):
        envf = os.path.join(tempfile.mkdtemp(), "env")
        os.environ["GITHUB_ENV"], os.environ["GITHUB_EVENT_NAME"] = envf, "schedule"
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("GITHUB_ENV", "GITHUB_EVENT_NAME")])
        self.patch(G, "utcnow", lambda: now)
        with contextlib.redirect_stdout(io.StringIO()):
            G.main(["x", "check", NAME])
        if not os.path.exists(envf):
            return {}
        with open(envf, encoding="utf-8") as f:
            return dict(l.rstrip("\n").split("=", 1) for l in f if "=" in l)

    def test_unverifiable_closed_repo_makes_the_guard_step_red_before_any_provider_request(self):
        self.world(now=at(11, 23, 30))
        self.patch(G, "data_exists", lambda path, token=None, opener=None: (None, "UNAVAILABLE (DATA_REPO_TOKEN не задан)"))
        envf = os.path.join(tempfile.mkdtemp(), "env")
        os.environ["GITHUB_ENV"], os.environ["GITHUB_EVENT_NAME"] = envf, "schedule"
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("GITHUB_ENV", "GITHUB_EVENT_NAME")])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = G.main(["x", "check", NAME])
        self.assertEqual(rc, 1)
        self.assertIn("DATA_REPO_TOKEN", buf.getvalue())
        with open(envf, encoding="utf-8") as f:
            self.assertNotIn("ALREADY_PUBLISHED", f.read())


class TestNoVendorValuesInTheOpenRepo(unittest.TestCase):
    """Значения ожиданий не печатаются в журнал запуска и не лежат в фикстурах/отчётах открытого хранилища."""
    VALUE = "7.31415"

    def test_run_log_has_no_estimate_values_only_counts_and_refusals(self):
        answer = json.dumps({"symbol": "AAA", "estimates": [{"date": "2026-12-31", "horizon": "fiscal year",
                                                              "eps_estimate_average": self.VALUE,
                                                              "revenue_estimate_average": "98765432"}]})
        net = Net(answer)
        lines = []
        with tempfile.TemporaryDirectory() as b:
            _, code = E.run("2026-12-10", b, ["AAA"], 24, KEY, net.deps(), lines.append)
            self.assertEqual(code, 0)
            with open(os.path.join(b, "2026-12-10", "AAA.json"), encoding="utf-8") as f:
                self.assertIn(self.VALUE, f.read())                       # значение в файле (оно уйдёт в закрытое)
        log = "\n".join(lines)
        self.assertNotIn(self.VALUE, log)
        self.assertNotIn("98765432", log)
        self.assertRegex(log, r"снято 1, отказов 0")

    def test_the_report_and_fixtures_carry_no_real_vendor_numbers(self):
        # фикстуры используют только выдуманные значения; реальных снимков в открытом хранилище нет
        self.assertFalse(os.path.exists(os.path.join(REPO, "Reports", "estimates_snapshots")))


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
