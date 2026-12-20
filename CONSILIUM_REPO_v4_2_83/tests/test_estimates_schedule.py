"""Расписание снимков ожиданий аналитиков: выбор дня, защита от опоздавшего слота и повтора, «ключа и токена нет в файлах»,
публикация в ЗАКРЫТОЕ хранилище consilium-data (append-only, токен нигде не светится).

Пины проверяют СВОЙСТВА через потребителей (schedule_guard.main/watch, estimates_publish.publish, estimates_snapshot.run).
Сети и gh нет: закрытое хранилище в тестах — настоящий локальный bare-репозиторий git, API GitHub подменён. Workflow читается из блока mailbox/REPORT_2026-12-19_ESTIMATES_SNAPSHOT_WORKFLOW.md: то, что поставит оператор, и есть предмет теста.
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
TOKEN = "ghp_PRIVATETOKEN-5e1d9"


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
    """Путь МАНИФЕСТА дня в закрытом хранилище."""
    return "estimates_snapshots/%s/MANIFEST.json" % day


class PrivateRepoApi:
    """Фиктивный API GitHub для закрытого хранилища: что видно по токену и какие файлы там лежат."""
    def __init__(self, files=(), access=True, boom=None):
        self.files, self.access, self.boom, self.calls = set(files), access, boom, []

    def get(self, url, token):
        self.calls.append((url, token))
        if self.boom:
            raise self.boom
        if not self.access:
            return 404, ""                     # у GitHub «нет прав» выглядит как 404
        base = "https://api.github.com/repos/%s" % G.DATA_REPO
        if url == base:
            return 200, "{}"
        prefix = base + "/contents/"
        if url.startswith(prefix):
            return (200, "{}") if url[len(prefix):] in self.files else (404, "")
        return 500, ""


class Base(unittest.TestCase):
    def patch(self, obj, name, value):
        old = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(setattr, obj, name, old)

    def world(self, files=(), now=None, token=TOKEN, access=True, boom=None, on_main=()):
        """files — что лежит в ЗАКРЫТОМ хранилище; on_main — что лежит на main ЭТОГО хранилища (не должно считаться)."""
        self.patch(G, "sh", GuardWorld(on_main).sh)
        self.api = PrivateRepoApi(files, access, boom)
        self.patch(G, "_api_get", self.api.get)
        self.setenv("DATA_REPO_TOKEN", token)
        if now is not None:
            self.patch(G, "utcnow", lambda: now)
        wfdir = tempfile.mkdtemp()
        with open(os.path.join(wfdir, "estimates_snapshot.yml"), "w", encoding="utf-8") as f:
            f.write(wf_text())
        self.patch(G, "WF_DIR", wfdir)

    def setenv(self, k, v):
        old = os.environ.get(k)
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
        self.addCleanup(lambda: os.environ.pop(k, None) if old is None else os.environ.__setitem__(k, old))

    def run_check(self, now, files=(), event="schedule", with_rc=False, **world):
        """CLI `schedule_guard.py check estimates-snapshot` в момент now -> флаги, записанные в $GITHUB_ENV."""
        self.world(files, now, **world)
        envf = os.path.join(tempfile.mkdtemp(), "env")
        self.setenv("GITHUB_ENV", envf)
        self.setenv("GITHUB_EVENT_NAME", event)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = G.main(["x", "check", NAME])
        self.printed = buf.getvalue()
        flags = {}
        if os.path.exists(envf):
            with open(envf, encoding="utf-8") as f:
                flags = dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)
        if with_rc:
            return flags, rc
        self.assertEqual(rc, 0)
        return flags


class TestWorkflowFile(unittest.TestCase):
    def test_slots_are_main_2323_and_a_reserve_ninety_minutes_later(self):
        crons = re.findall(r"^\s*-\s*cron:\s*['\"]([^'\"]+)['\"]", wf_text(), re.M)
        self.assertEqual(len(crons), 2)
        self.assertEqual(crons[0], "23 23 * * *")
        c = G.parse_cron(crons[1])
        (h,), (m,) = sorted(c["hour"]), sorted(c["min"])
        self.assertEqual(at(2, h, m) - at(1, 23, 23), dt.timedelta(minutes=90))
        self.assertIn("workflow_dispatch:", wf_text())

    def test_the_workflow_cannot_write_to_this_open_repository(self):
        t = wf_text()
        perms = re.search(r"(?m)^permissions:\n((?:[ ]+.*\n)+)", t).group(1)
        self.assertEqual(re.findall(r"^\s+([\w-]+):\s*(\w+)", perms, re.M), [("contents", "read")])
        self.assertNotIn("write", re.sub(r"(?m)#.*$", "", t))                 # ни permissions, ни шаги
        self.assertNotIn("autocommit", t)
        self.assertNotIn("github.token", t)                                  # токен Actions никому не передаётся

    def test_data_token_is_given_only_to_the_guard_and_the_publish_step(self):
        t = wf_text()
        self.assertEqual(t.count("secrets.DATA_REPO_TOKEN"), 2)
        self.assertNotRegex(t, r"(?m)^env:")
        self.assertNotRegex(t, r"(?m)^    env:")
        for name, body in steps():
            wants = "schedule_guard.py" in body or "estimates_publish.py" in body
            self.assertEqual("DATA_REPO_TOKEN" in body, wants, name)         # шаг поставщика токена не получает
        tool = [b for n, b in steps() if "estimates_snapshot.py" in b][0]
        self.assertNotIn("DATA_REPO_TOKEN", tool)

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
        self.assertNotRegex(wf_text(), r"git (add|commit|push)")      # публикует только tools/estimates_publish.py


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

    def test_a_manifest_on_main_of_THIS_repository_is_not_publication(self):
        f = self.run_check(at(11, 23, 30), on_main={"Reports/estimates_snapshots/2026-12-11/MANIFEST.json",
                                                    manifest("2026-12-11")})
        self.assertNotIn("ALREADY_PUBLISHED", f)

    def test_published_is_decided_by_the_private_repo_through_the_api_with_the_token(self):
        self.run_check(at(11, 23, 30), files={manifest("2026-12-11")})
        urls = [u for u, _ in self.api.calls]
        self.assertTrue(urls[-1].endswith("/contents/" + manifest("2026-12-11")))
        self.assertTrue(all(("repos/%s" % G.DATA_REPO) in u for u in urls))
        self.assertTrue(all(t == TOKEN for _, t in self.api.calls))

    def test_no_token_is_a_named_red_step_not_unpublished_and_no_flags(self):
        for tok in (None, ""):
            f, rc = self.run_check(at(11, 23, 30), with_rc=True, token=tok)
            self.assertEqual(rc, 1)
            self.assertNotIn("LATE_SLOT", f)
            self.assertNotIn("ALREADY_PUBLISHED", f)
            self.assertIn("DATA_REPO_TOKEN не задан", self.printed)
            self.assertEqual(self.api.calls, [])                          # без токена даже не стучимся

    def test_no_access_to_the_private_repo_is_unknown_and_red_not_unpublished(self):
        f, rc = self.run_check(at(11, 23, 30), with_rc=True, access=False)
        self.assertEqual(rc, 1)
        self.assertNotIn("ALREADY_PUBLISHED", f)
        self.assertIn("UNKNOWN", self.printed)
        self.assertIn("нет доступа", self.printed)
        self.assertNotIn("MISSING", self.printed)

    def test_a_network_failure_is_unknown_and_never_echoes_the_token(self):
        f, rc = self.run_check(at(11, 23, 30), with_rc=True, boom=OSError("connect failed Bearer %s" % TOKEN))
        self.assertEqual(rc, 1)
        self.assertIn("UNKNOWN", self.printed)
        self.assertNotIn(TOKEN, self.printed)

    def test_a_late_slot_needs_no_access_at_all(self):
        f, rc = self.run_check(at(11, 10, 0), with_rc=True, token=None)
        self.assertEqual((rc, f.get("LATE_SLOT")), (0, "1"))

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

    def test_watchdog_without_the_token_names_the_reason_not_missing_not_published(self):
        self.world(token=None)
        r = G.watch(at(11, 10, 0), only=NAME)[0]
        self.assertEqual(r["state"], G.UNKNOWN)
        self.assertIn("DATA_REPO_TOKEN не задан", r["detail"])
        self.assertIsNone(r["alert"])

    def test_watchdog_judges_the_private_repo_even_when_main_of_this_repo_is_unreachable(self):
        self.world(files={manifest("2026-12-10")})
        w = GuardWorld()
        self.patch(G, "sh", lambda *c: (1, "", "fetch failed") if c[:2] == ("git", "fetch") else w.sh(*c))
        r = G.watch(at(11, 10, 0), only=NAME)[0]
        self.assertEqual(r["state"], G.PUBLISHED)

    def test_watchdog_without_access_is_unknown_not_missing(self):
        self.world(access=False)
        r = G.watch(at(11, 10, 0), only=NAME)[0]
        self.assertEqual(r["state"], G.UNKNOWN)

    def test_watchdog_does_not_count_a_manifest_on_main_of_this_repository(self):
        self.world(on_main={"Reports/estimates_snapshots/2026-12-10/MANIFEST.json"})
        r = G.watch(at(11, 10, 0), only=NAME)[0]
        self.assertEqual(r["state"], G.MISSING)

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


def git(*args, cwd):
    r = subprocess.run(("git",) + args, cwd=cwd, capture_output=True, text=True,
                       env=dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null"))
    assert r.returncode == 0, (args, r.stderr)
    return r.stdout


def make_private_repo(root, files=None):
    """Закрытое хранилище = настоящий bare-репозиторий с main; files {путь: текст} уже в нём."""
    bare, work = os.path.join(root, "private.git"), os.path.join(root, "seed")
    git("init", "--quiet", "--bare", "--initial-branch=main", bare, cwd=root)
    git("clone", "--quiet", bare, work, cwd=root)
    git("checkout", "-q", "-B", "main", cwd=work)
    for n, t in {"README.md": "private\n", **(files or {})}.items():
        os.makedirs(os.path.dirname(os.path.join(work, n)), exist_ok=True)
        with open(os.path.join(work, n), "w", encoding="utf-8") as f:
            f.write(t)
    git("add", "-A", cwd=work)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "seed", cwd=work)
    git("push", "-q", "origin", "main", cwd=work)
    return bare


def tree(bare, rev="main"):
    return git("ls-tree", "-r", "--name-only", rev, cwd=bare).split()


class TestPublishCheck(unittest.TestCase):
    """Проверка каталога дня и публикация в закрытое хранилище (локальный bare-репозиторий вместо GitHub)."""

    def go(self, base, day="2026-12-10", key=KEY, token=TOKEN, url=None, runner=None, **kw):
        logs, calls = [], []
        real = runner or P._run

        def rec(cmd, cwd, env):
            calls.append((cmd, env))
            return real(cmd, cwd, env)
        rc = P.publish(day, base, key, token, repo_url=url or "file:///nonexistent", runner=rec, out=logs.append, **kw)
        return rc, calls, "\n".join(logs)

    def day(self, base, files=None, day="2026-12-10"):
        return make_day(base, day, files or {"MANIFEST.json": '{"ok": 1}',
                                             "AAA.json": '{"source_url": "x?apikey=REDACTED"}'})

    # --- проверка до сети
    def test_key_or_token_value_in_any_file_blocks_publication_and_is_not_echoed(self):
        for secret in (KEY, TOKEN):
            for planted in ('{"raw": "oops %s"}' % secret, '{"u": "x?apikey=REDACTED&k=%s"}' % secret):
                with tempfile.TemporaryDirectory() as b:
                    make_day(b, "2026-12-10", {"MANIFEST.json": "{}", "AAA.json": planted})
                    rc, calls, log = self.go(b)
                    self.assertEqual((rc, calls), (1, []))                  # до клона не дошли
                    self.assertIn("AAA.json", log)
                    self.assertNotIn(secret, log)

    def test_the_token_in_basic_auth_form_is_caught_too(self):
        enc = base64.b64encode(("x-access-token:" + TOKEN).encode()).decode()
        with tempfile.TemporaryDirectory() as b:
            make_day(b, "2026-12-10", {"MANIFEST.json": '{"h": "Basic %s"}' % enc})
            self.assertEqual(self.go(b)[:2], (1, []))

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
                self.day(b)
                rc, calls, log = self.go(b, key=key)
                self.assertEqual((rc, calls), (1, []))
                self.assertIn("ALPHAVANTAGE_KEY", log)

    def test_empty_token_is_a_named_refusal_and_nothing_is_published(self):
        for tok in (None, ""):
            with tempfile.TemporaryDirectory() as b, tempfile.TemporaryDirectory() as r:
                self.day(b)
                bare = make_private_repo(r)
                before = git("rev-parse", "main", cwd=bare)
                rc, calls, log = self.go(b, token=tok, url="file://" + bare)
                self.assertEqual((rc, calls), (1, []))                      # ни клона, ни сети
                self.assertIn("DATA_REPO_TOKEN", log)
                self.assertEqual(git("rev-parse", "main", cwd=bare), before)

    def test_missing_dir_missing_manifest_and_foreign_files_block_publication(self):
        with tempfile.TemporaryDirectory() as b:
            self.assertEqual(self.go(b)[:2], (1, []))
        with tempfile.TemporaryDirectory() as b:
            make_day(b, "2026-12-10", {"AAA.json": "{}"})
            self.assertEqual(self.go(b)[:2], (1, []))
        with tempfile.TemporaryDirectory() as b:
            make_day(b, "2026-12-10", {"MANIFEST.json": "{}", "notes.txt": "x"})
            self.assertEqual(self.go(b)[:2], (1, []))

    # --- публикация в закрытое хранилище
    def test_a_clean_day_lands_in_the_private_main_under_estimates_snapshots_and_nowhere_else(self):
        with tempfile.TemporaryDirectory() as b, tempfile.TemporaryDirectory() as r:
            self.day(b)
            bare = make_private_repo(r)
            rc, _, log = self.go(b, url="file://" + bare)
            self.assertEqual(rc, 0, log)
            self.assertEqual(sorted(tree(bare)), ["README.md", "estimates_snapshots/2026-12-10/AAA.json",
                                                  "estimates_snapshots/2026-12-10/MANIFEST.json"])
            self.assertEqual(git("log", "--format=%s", "-1", cwd=bare).strip(), "estimates snapshot 2026-12-10")

    def test_append_only_a_day_that_is_already_there_is_left_untouched(self):
        with tempfile.TemporaryDirectory() as b, tempfile.TemporaryDirectory() as r:
            self.day(b)                                                      # в клоне хранилища день уже другой
            bare = make_private_repo(r, {"estimates_snapshots/2026-12-10/MANIFEST.json": "OLD\n"})
            before = git("rev-parse", "main", cwd=bare)
            rc, _, log = self.go(b, url="file://" + bare)
            self.assertEqual(rc, 0)
            self.assertIn("уже есть", log)
            self.assertEqual(git("rev-parse", "main", cwd=bare), before)     # ни коммита, ни перезаписи
            self.assertEqual(git("show", "main:estimates_snapshots/2026-12-10/MANIFEST.json", cwd=bare), "OLD\n")
            self.assertEqual(tree(bare).count("estimates_snapshots/2026-12-10/AAA.json"), 0)

    def test_other_days_and_files_of_the_private_repo_are_never_changed_or_removed(self):
        with tempfile.TemporaryDirectory() as b, tempfile.TemporaryDirectory() as r:
            self.day(b)
            bare = make_private_repo(r, {"estimates_snapshots/2026-12-09/MANIFEST.json": "D9\n", "notes/x.txt": "keep\n"})
            self.assertEqual(self.go(b, url="file://" + bare)[0], 0)
            st = git("diff", "--name-status", "HEAD~1", "HEAD", cwd=bare).split("\n")
            self.assertTrue(st and all(l.startswith("A\testimates_snapshots/2026-12-10/") for l in st if l), st)
            self.assertEqual(git("show", "main:notes/x.txt", cwd=bare), "keep\n")

    def test_the_index_guard_refuses_anything_but_additions_under_the_day(self):
        # попытка записать «мимо» дня: подмена каталога дня так, чтобы copytree положил лишнее — невозможна, но охрана
        # в индексе сама по себе проверяется подменой git: add «добавил» бы файл вне дня
        with tempfile.TemporaryDirectory() as b, tempfile.TemporaryDirectory() as r:
            self.day(b)
            bare = make_private_repo(r)

            def evil(cmd, cwd, env):
                if cmd[1:2] == ["diff"]:
                    return 0, "M\tREADME.md\n", ""
                return P._run(cmd, cwd, env)
            before = git("rev-parse", "main", cwd=bare)
            rc, _, log = self.go(b, url="file://" + bare, runner=evil)
            self.assertEqual(rc, 1)
            self.assertEqual(git("rev-parse", "main", cwd=bare), before)

    def test_the_token_is_never_in_argv_url_remote_config_files_or_output(self):
        seen = {}

        def look(clone):
            seen["config"] = open(os.path.join(clone, ".git", "config"), encoding="utf-8").read()
            seen["remote"] = git("remote", "-v", cwd=clone)
            seen["files"] = "".join(open(os.path.join(d, n), encoding="utf-8", errors="replace").read()
                                    for d, _, ns in os.walk(clone) if ".git" not in d.split(os.sep) for n in ns)
            seen["log"] = git("log", "-p", "--format=%an %ae %s%n%b", cwd=clone)
        with tempfile.TemporaryDirectory() as b, tempfile.TemporaryDirectory() as r:
            self.day(b)
            bare = make_private_repo(r)
            rc, calls, log = self.go(b, url="file://" + bare, on_clone=look)
            self.assertEqual(rc, 0, log)
            enc = base64.b64encode(("x-access-token:" + TOKEN).encode()).decode()
            for cmd, env in calls:
                self.assertFalse(any(TOKEN in a or enc in a for a in cmd), cmd)      # не в аргументах процесса
                self.assertNotIn("TOKEN", " ".join(cmd))
            self.assertTrue(any(enc in env.get("GIT_CONFIG_VALUE_0", "") for _, env in calls))   # а только в окружении
            for what in ("config", "remote", "files", "log"):
                self.assertNotIn(TOKEN, seen[what], what)
                self.assertNotIn(enc, seen[what], what)
            self.assertNotIn(TOKEN, log)

    def test_git_errors_are_scrubbed_of_the_token(self):
        def leaky(cmd, cwd, env):
            return 128, "", "fatal: unable to access 'https://x-access-token:%s@github.com/x/': 403 Basic %s" % (
                TOKEN, base64.b64encode(("x-access-token:" + TOKEN).encode()).decode())
        with tempfile.TemporaryDirectory() as b:
            self.day(b)
            rc, _, log = self.go(b, runner=leaky)
            self.assertEqual(rc, 1)
            self.assertNotIn(TOKEN, log)
            self.assertNotIn("eC1hY2Nlc3MtdG9rZW46", log)                   # base64('x-access-token:')
            self.assertIn("ОТКАЗ публикации", log)

    def test_a_failed_push_is_a_failed_step_and_nothing_is_published(self):
        with tempfile.TemporaryDirectory() as b, tempfile.TemporaryDirectory() as r:
            self.day(b)
            bare = make_private_repo(r)
            before = git("rev-parse", "main", cwd=bare)

            def no_push(cmd, cwd, env):
                return (1, "", "remote: Permission denied") if cmd[1:2] == ["push"] else P._run(cmd, cwd, env)
            rc, _, log = self.go(b, url="file://" + bare, runner=no_push)
            self.assertEqual(rc, 1)
            self.assertIn("git push", log)
            self.assertEqual(git("rev-parse", "main", cwd=bare), before)

    def test_a_failed_clone_is_a_failed_step(self):
        with tempfile.TemporaryDirectory() as b, tempfile.TemporaryDirectory() as r:
            self.day(b)
            self.assertEqual(self.go(b, url="file://" + os.path.join(r, "nope.git"))[0], 1)

    def test_a_concurrent_writer_of_the_same_day_wins_and_we_do_not_overwrite(self):
        with tempfile.TemporaryDirectory() as b, tempfile.TemporaryDirectory() as r:
            self.day(b)
            bare = make_private_repo(r)
            other = os.path.join(r, "other")
            git("clone", "-q", bare, other, cwd=r)
            state = {"n": 0}

            def racing(cmd, cwd, env):
                if cmd[1:2] == ["push"] and not state["n"]:       # пока мы коммитили, тот же день записал другой
                    state["n"] += 1
                    os.makedirs(os.path.join(other, "estimates_snapshots/2026-12-10"))
                    with open(os.path.join(other, "estimates_snapshots/2026-12-10/MANIFEST.json"), "w") as f:
                        f.write("OTHER\n")
                    git("add", "-A", cwd=other)
                    git("-c", "user.name=o", "-c", "user.email=o@o", "commit", "-q", "-m", "other", cwd=other)
                    git("push", "-q", "origin", "HEAD:main", cwd=other)
                return P._run(cmd, cwd, env)
            rc, _, log = self.go(b, url="file://" + bare, runner=racing)
            self.assertEqual(rc, 0, log)
            self.assertEqual(git("show", "main:estimates_snapshots/2026-12-10/MANIFEST.json", cwd=bare), "OTHER\n")

    def test_this_repository_gets_nothing_from_publication(self):
        with tempfile.TemporaryDirectory() as b, tempfile.TemporaryDirectory() as r:
            self.day(b)
            bare = make_private_repo(r)
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout
            self.assertEqual(self.go(b, url="file://" + bare)[0], 0)
            self.assertEqual(subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True,
                                            text=True).stdout, head)
        src = open(os.path.join(REPO, "tools", "estimates_publish.py"), encoding="utf-8").read()
        self.assertNotIn("autocommit", re.sub(r'(?m)^\s*(#.*|""".*)$', "", src.split('"""', 2)[2]))

    def test_the_default_destination_is_the_private_data_repo(self):
        self.assertEqual(P.DATA_URL, "https://github.com/investzhadrayev-creator/consilium-data.git")
        self.assertEqual(G.DATA_REPO, "investzhadrayev-creator/consilium-data")
        self.assertEqual(P.DATA_REPO, G.DATA_REPO)

    def test_open_repo_does_not_track_vendor_data(self):
        ignored = open(os.path.join(REPO, ".gitignore"), encoding="utf-8").read().split()
        self.assertIn("Reports/estimates_snapshots/", ignored)
        tracked = subprocess.run(["git", "ls-files", "Reports/estimates_snapshots"], cwd=REPO,
                                 capture_output=True, text=True).stdout
        self.assertEqual(tracked.strip(), "")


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
            self.assertEqual(P.check_day_dir(os.path.join(b, "2026-12-10"), KEY, TOKEN), [])

    def test_the_run_log_carries_no_vendor_values_only_counts_and_refusals(self):
        for ans in (OK, LIMIT):
            logs = []
            with tempfile.TemporaryDirectory() as b:
                E.run("2026-12-10", b, ["AAA"], 24, KEY, Net(ans).deps(), logs.append)
            text = "\n".join(logs)
            for vendor_value in ("1.5", "eps_estimate_average", "fiscal year", "rate limit", KEY):
                self.assertNotIn(vendor_value, text)
            self.assertRegex(logs[-1], r"запросов \d+, снято \d+, отказов \d+")

    def test_provider_limit_gives_exit_4_with_the_refusal_named_and_the_leaked_key_scrubbed(self):
        with tempfile.TemporaryDirectory() as b:
            _, code = E.run("2026-12-10", b, ["AAA"], 24, KEY, Net(LIMIT).deps(), lambda s: None)
            self.assertEqual(code, 4)             # шаг инструмента красный -> шаг публикации в workflow не стартует
            with open(os.path.join(b, "2026-12-10", "MANIFEST.json"), encoding="utf-8") as f:
                man = json.load(f)
            self.assertEqual(man["snapshots"], [])
            self.assertIn("Information", man["refusals"][0]["refusal"])
            self.assertEqual(P.check_day_dir(os.path.join(b, "2026-12-10"), KEY, TOKEN), [])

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
