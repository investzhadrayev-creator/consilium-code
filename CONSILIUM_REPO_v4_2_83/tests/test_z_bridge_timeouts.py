"""Consumer-tests for issue #695: the mail bridge must not hang. Every external call has a time limit;
an expired limit is a NAMED refusal (log line, red job, ALARM), never RESULT ok, and the command is
retried by the existing journal logic. A whole-main() watchdog prints where it stands and exits non-zero.

Every test drives a CONSUMER (mail_bridge.main()). A "hung call" is a fake that never returns on its own.
"""
import os
import subprocess
import sys
import threading
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_automation_tools as T   # noqa: E402
import test_z_direct_journal as D   # noqa: E402
import test_z_bridge_retry as R     # noqa: E402

B = T.B
A = T.autocommit
MID, SUBJ = R.MID, R.SUBJ


class TimeoutBase(R.RetryBase):
    def hang_merge(self):
        """do_merge reaches a gh call that never returns: the REAL run_limited expires it."""
        def merge(subject, body):
            self.runs.append(subject)
            B.run_limited(["sleep", "8"], timeout=0.3, capture_output=True, text=True)
        self.patch(B, "do_merge", merge)


class TestRunLimited(unittest.TestCase):
    def test_real_hung_process_is_killed_and_named(self):
        import contextlib, io, time
        t0 = time.time()
        with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(A.CallTimeout) as cm:
            A.run_limited(["sleep", "8"], timeout=0.3, capture_output=True, text=True)
        self.assertLess(time.time() - t0, 10)
        self.assertIn("TIMEOUT", str(cm.exception))
        self.assertIn("sleep", out.getvalue())     # the run log says WHICH call and how long

    def test_sh_with_check_false_still_raises_on_timeout(self):
        # check=False means "ignore a non-zero exit", never "ignore a hang"
        def hung(cmd, **k):
            raise subprocess.TimeoutExpired(cmd, k["timeout"])
        old, subprocess.run = subprocess.run, hung
        try:
            import contextlib, io
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(A.CallTimeout):
                B.sh("git", "pull", check=False)
        finally:
            subprocess.run = old

    def test_every_bridge_and_autocommit_call_carries_a_timeout(self):
        seen = []
        def rec(cmd, **k):
            seen.append((tuple(cmd), k.get("timeout")))
            return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        old, subprocess.run = subprocess.run, rec
        try:
            B.sh("git", "status")
            A.sh("git", "status")
            B.do_task("t", "b")
        finally:
            subprocess.run = old
        self.assertTrue(seen and all(t and t > 0 for _, t in seen), seen)

    def test_no_bare_subprocess_run_left_in_bridge_path(self):
        import re
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools")
        for name in ("mail_bridge.py", "autocommit.py"):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                src = f.read()
            bare = [m.start() for m in re.finditer(r"subprocess\.run\(", src)]
            # the single legitimate site is inside run_limited itself (which passes timeout=)
            self.assertLessEqual(len(bare), 1 if name == "autocommit.py" else 0, name)
        with open(os.path.join(root, "autocommit.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("subprocess.run(cmd, timeout=timeout", src)


class TestHungCommand(TimeoutBase):
    def test_hung_call_is_a_named_timeout_not_ok_red_and_alarm(self):
        self.hang_merge()
        code, out = self.run_main()
        self.assertEqual(code, 1, "a hung command must make the run RED")
        self.assertIn("TIMEOUT", out)
        self.assertEqual(self.results(), [], "a hung command must not get ANY RESULT line (never ok)")
        self.assertEqual(len(self.commands()), 1, "COMMAND is logged before execution")
        self.assertIn(B.L.ALARM, self.levels)
        self.assertTrue(any("TIMEOUT" in s for s in self.sent), self.sent)

    def test_command_after_timeout_is_retried_next_run_and_can_finish(self):
        self.hang_merge()
        self.run_main()
        self.assertEqual(self.runs, [SUBJ])
        # next hourly run: the call answers this time
        self.patch(B, "do_merge", lambda s, b: self.runs.append(s) or "PR #400 слит")
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("RETRY (нет RESULT)", out)
        self.assertEqual(self.runs, [SUBJ, SUBJ])
        self.assertEqual(len(self.results()), 1)
        self.assertIn("| ok |", self.results()[0])

    def test_repeated_timeouts_end_in_exhausted_refusal_not_endless_retry(self):
        self.hang_merge()
        tick = iter(range(100))     # distinct second per journal line (identical lines collapse in command_state)
        self.patch(B.time, "strftime", lambda f, t=None: "2026-12-08T07:%02d:00Z" % next(tick))
        for _ in range(B.MAX_RETRIES + 1):
            self.run_main()
        code, out = self.run_main()
        self.assertIn("EXHAUSTED", out)
        self.assertEqual(len(self.results()), 1)
        self.assertIn("| refused |", self.results()[0])


class TestOutsideTheCommandLoop(TimeoutBase):
    def test_timeout_outside_every_try_block_is_named_red_and_alarm_not_a_bare_traceback(self):
        def sh(*cmd, inp=None, check=True):
            if cmd[:2] == ("git", "config"):
                raise A.CallTimeout("TIMEOUT 180s: git config user.name")
            return ""
        self.patch(B, "sh", sh)
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("TIMEOUT", out)
        self.assertIn(B.L.ALARM, self.levels)

    def test_hung_cleanup_of_stale_log_prs_is_not_swallowed_as_a_warning(self):
        def stale(now=None):
            raise A.CallTimeout("TIMEOUT 180s: gh pr list")
        self.patch(B, "close_stale_log_prs", stale)
        T.FakeIMAP.mails = {}
        code, out = self.run_main()
        self.assertEqual(code, 1, "a hang in the service cleanup must still turn the run red")
        self.assertIn("TIMEOUT [уборка", out)
        self.assertIn(B.L.ALARM, self.levels)


class TestImapTimeout(TimeoutBase):
    def test_imap_socket_has_a_timeout_and_silence_is_named_and_red(self):
        seen = {}
        class Silent(T.FakeIMAP):
            def __init__(self, *a, **k):
                seen.update(k)
            def login(self, *a):
                raise TimeoutError("timed out")
        self.patch(B.imaplib, "IMAP4_SSL", Silent)
        code, out = self.run_main()
        self.assertGreater(seen.get("timeout") or 0, 0, "IMAP4_SSL must be created with a socket timeout")
        self.assertEqual(code, 1)
        self.assertIn("TIMEOUT: IMAP", out)
        self.assertIn(B.L.ALARM, self.levels)
        self.assertEqual(self.runs, [], "no mail read -> no command executed")


class TestWatchdog(TimeoutBase):
    def test_main_over_the_limit_prints_where_it_stands_and_exits_nonzero(self):
        release = threading.Event()
        exits = []
        def hard_exit(code):
            exits.append(code)
            release.set()            # the test stands in for os._exit: free the "hung" main thread
        self.patch(B, "_hard_exit", hard_exit)
        self.patch(B, "MAIN_LIMIT", 0.3)

        def stuck_sh(*cmd, inp=None, check=True):
            if cmd[:2] == ("git", "show"):
                return ""
            if cmd[:2] == ("gh", "issue"):
                release.wait(20)     # a call with no limit of its own (e.g. a hang the limits do not cover)
            return ""
        self.patch(B, "sh", stuck_sh)
        code, out = self.run_main()
        self.assertEqual(exits, [2])
        self.assertIn("WATCHDOG", out)
        self.assertIn("log_direct_tasks", out, "the dump must name the function main() is standing in")
        self.assertIn(B.L.ALARM, self.levels)

    def test_fast_main_does_not_trip_the_watchdog(self):
        exits = []
        self.patch(B, "_hard_exit", exits.append)
        self.patch(B, "MAIN_LIMIT", 1.0)
        code, _ = self.run_main()
        self.assertEqual(code, 0)
        import time
        time.sleep(1.5)     # past the limit: a timer left armed by a finished main() would fire now
        self.assertEqual(exits, [])


class TestNoSwallowedTimeout(TimeoutBase):
    """Issue #695 п.1 (audit): every `except Exception` site that a CallTimeout can reach."""
    def test_hung_task_direct_block_is_a_named_timeout_red_alarm(self):
        def hung():
            raise A.CallTimeout("TIMEOUT 180s: gh issue list")
        self.patch(B, "log_direct_tasks", hung)
        T.FakeIMAP.mails = {}
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("TIMEOUT [TASK-DIRECT", out)
        self.assertIn(B.L.ALARM, self.levels)

    def test_hung_command_log_publication_is_red_and_command_not_executed(self):
        real = A.publish
        def publish(paths, msg, author="x"):
            raise A.CallTimeout("TIMEOUT 180s: git push")
        self.patch(A, "publish", publish)
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("TIMEOUT [", out)
        self.assertEqual(self.runs, [], "command executed although its log step hung")
        self.assertIn(B.L.ALARM, self.levels)

    def test_hung_result_write_after_exec_error_is_still_named_and_red(self):
        def merge(subject, body):
            raise B.CommandFailed("MERGE: отказ по существу")
        self.patch(B, "do_merge", merge)
        def log_result(*a, **k):
            raise A.CallTimeout("TIMEOUT 180s: git push (RESULT)")
        self.patch(B, "log_result", log_result)
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("TIMEOUT [RESULT refused", out)
        self.assertTrue(any("RESULT (refused) не записан" in s for s in self.sent), self.sent)

    def test_hung_exhausted_result_write_is_red_not_warn(self):
        self.seed(*[R.cmd_line(ts=f"2026-12-08T06:0{i}:00Z") for i in range(B.MAX_RETRIES + 1)])
        def log_result(*a, **k):
            raise A.CallTimeout("TIMEOUT 180s: git push")
        self.patch(B, "log_result", log_result)
        code, out = self.run_main()
        self.assertIn("EXHAUSTED", out)
        self.assertEqual(code, 1)
        self.assertIn("TIMEOUT [", out)

    def test_hung_fresh_journal_read_before_command_is_red_and_not_executed(self):
        reads = []
        def origin():
            reads.append(1)
            if len(reads) >= 3:      # 1 TASK-DIRECT, 2 snapshot, 3 fresh read before the command
                raise A.CallTimeout("TIMEOUT 180s: git fetch origin main")
            return ""
        self.patch(B, "origin_journal_text", origin)
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertEqual(self.runs, [])
        self.assertIn("TIMEOUT [", out)


class TestJournalSnapshot(TimeoutBase):
    """Issue #695 п.4: one origin read before the loop; fresh read only for letters that will run."""
    def run_with_skips(self, n):
        T.FakeIMAP.mails = {}
        lines = []
        for i in range(n):
            mid = f"<s{i}@x>"
            T.FakeIMAP.mails[str(i + 1).encode()] = self.mail(SUBJ, msgid=mid)
            lines += [R.cmd_line(msgid=mid), R.res_line(msgid=mid)]
        self.seed(*lines)
        reads = []
        self.patch(B, "origin_journal_text", lambda: reads.append(1) or "")
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("SKIP (уже исполнено)"), n)
        return len(reads)

    def test_origin_reads_do_not_grow_with_the_number_of_skipped_letters(self):
        self.assertEqual(self.run_with_skips(1), self.run_with_skips(8))

    def test_command_absent_from_snapshot_but_present_in_fresh_journal_is_not_run_twice(self):
        reads = []
        def origin():
            reads.append(1)       # 1 TASK-DIRECT, 2 snapshot (empty), 3 fresh read: parallel run finished it
            return (R.cmd_line() + "\n" + R.res_line() + "\n") if len(reads) >= 3 else ""
        self.patch(B, "origin_journal_text", origin)
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.runs, [], "executed a command that the fresh journal already shows as done")
        self.assertIn("по свежему журналу", out)

    def test_letter_not_executed_by_snapshot_is_executed_once_with_a_fresh_read_before(self):
        reads = []
        self.patch(B, "origin_journal_text", lambda: reads.append(1) or "")
        code, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(self.runs, [SUBJ])
        self.assertGreaterEqual(len(reads), 3)


class TestStagesAndSlowCalls(TimeoutBase):
    def test_every_stage_prints_its_duration(self):
        code, out = self.run_main()
        for name in ("TASK-DIRECT", "уборка висячих PR лога", "IMAP", "снимок журнала origin",
                     "цикл по письмам", "команда MERGE", "весь запуск"):
            self.assertRegex(out, r"STAGE " + name + r": \d+\.\ds", name)

    def test_external_call_over_the_threshold_gets_its_own_line(self):
        import contextlib, io
        self.patch(A, "SLOW_CALL", 0.1)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            A.run_limited(["sleep", "0.4"], timeout=5, capture_output=True, text=True)
            A.run_limited(["true"], timeout=5, capture_output=True, text=True)
        self.assertEqual(out.getvalue().count("SLOW-CALL"), 1)
        self.assertIn("sleep 0.4", out.getvalue())


class TestWatchdogContract(TimeoutBase):
    def test_limit_is_20_min_and_grace_covers_the_watchdog_own_work_twice(self):
        self.assertEqual(B.MAIN_LIMIT, 20 * 60)
        own = 2 * B.WD_DIAG_TIMEOUT + B.WD_NOTIFY_BUDGET
        self.assertGreaterEqual(B.WD_GRACE, 2 * own)

    def test_watchdog_reports_stage_and_unfinished_state(self):
        release = threading.Event()
        def hard_exit(code):
            release.set()
        self.patch(B, "_hard_exit", hard_exit)
        self.patch(B, "MAIN_LIMIT", 0.3)
        base = B.run_limited
        def rl(cmd, **k):
            if cmd[:3] == ["git", "branch", "--show-current"]:
                return type("R", (), {"returncode": 0, "stdout": "auto/bridge-log-1\n", "stderr": ""})()
            if cmd[:3] == ["gh", "pr", "list"]:
                return type("R", (), {"returncode": 0, "stderr": "",
                                      "stdout": '[{"number": 7, "headRefName": "auto/bridge-log-x"}]'})()
            return base(cmd, **k)
        self.patch(B, "run_limited", rl)
        def stuck_sh(*cmd, inp=None, check=True):
            if cmd[:2] == ("gh", "issue"):
                release.wait(20)
            return ""
        self.patch(B, "sh", stuck_sh)
        code, out = self.run_main()
        self.assertIn("Этап: TASK-DIRECT", out)
        self.assertIn("ветка=auto/bridge-log-1", out)
        self.assertIn("#7 auto/bridge-log-x", out)
        self.assertTrue(any("TASK-DIRECT" in s and "#7" in s for s in self.sent), self.sent)


class TestRetryAfterDoneButTimedOut(TimeoutBase):
    """Issue #695 п.5."""
    def test_merge_already_merged_gets_ok_without_a_second_merge(self):
        import json
        self.undo_merge_patch()
        calls = []
        self.patch(B, "rest_pr_state", lambda n: (True, None))
        self.patch(B, "run_limited", lambda *a, **k: calls.append(a) or None)
        r = B.do_merge(SUBJ, "")
        self.assertIn("уже", r)
        self.assertEqual(calls, [], "merge repeated for a PR that is already merged")

    def undo_merge_patch(self):
        self.patch(B, "do_merge", _REAL_MERGE)   # RetryBase replaced it with a fake; this test needs the real one

    # --- TASK retry: listing of issues since (first COMMAND - 1h), all pages; no search (index lag) ---
    FIRST = "2026-12-08T06:00:00Z"

    def _cards(self, n, with_mark=None, start=0):
        items = [{"number": start + i, "html_url": f"https://x/issues/{start + i}", "body": "other"} for i in range(n)]
        if with_mark:
            items.append({"number": 999, "html_url": "https://x/issues/999", "body": "t\n" + B.task_marker(with_mark)})
        return items

    def _gh(self, pages, seen=None, created=None, rc=0, stderr=""):
        """run_limited fake: `gh api .../issues?...&page=N` answers pages[N-1] (empty past the end);
        `gh issue create` is recorded in `created`."""
        import json, re
        def rl(cmd, **k):
            R_ = lambda out, code=0, err="": type("R", (), {"returncode": code, "stdout": out, "stderr": err})()
            if cmd[:2] == ["gh", "api"]:
                if seen is not None:
                    seen.append(cmd[2])
                n = int(re.search(r"[?&]page=(\d+)", cmd[2]).group(1))
                if rc:
                    return R_("", rc, stderr)
                body = pages[n - 1] if n - 1 < len(pages) else []
                return R_(body if isinstance(body, str) else json.dumps(body))
            if cmd[:3] == ["gh", "issue", "create"]:
                if created is not None:
                    created.append(cmd)
                return R_("https://x/issues/9\n")
            return R_("")
        return rl

    def test_outcome_found_on_a_later_page_returns_the_card_and_nothing_is_created(self):
        created, seen = [], []
        self.patch(B, "run_limited", self._gh([self._cards(100), self._cards(3, with_mark="<t1@x>", start=100)], seen, created))
        r = B.do_task("T", "body", "<t1@x>", retry=True, first_ts=self.FIRST)
        self.assertIn("https://x/issues/999", r)
        self.assertEqual(created, [])
        self.assertEqual(len(seen), 2)

    def test_outcome_not_found_on_the_full_listing_creates_the_card_with_the_marker(self):
        created, seen = [], []
        self.patch(B, "run_limited", self._gh([self._cards(100), self._cards(5, start=100)], seen, created))
        r = B.do_task("T", "body", "<t1@x>", retry=True, first_ts=self.FIRST)
        self.assertEqual(len(created), 1)
        self.assertIn("https://x/issues/9", r)
        self.assertIn(B.task_marker("<t1@x>"), created[0][created[0].index("--body") + 1])
        self.assertEqual(len(seen), 2, "the walk must stop at the first short page")

    def test_listing_is_by_since_first_command_minus_one_hour_state_all_per_page_100(self):
        seen = []
        self.patch(B, "run_limited", self._gh([[]], seen))
        self.assertIsNone(B.find_task_issue("<t1@x>", self.FIRST))
        (q,) = seen
        self.assertIn("since=2026-12-08T05:00:00Z", q)
        self.assertIn("state=all", q)
        self.assertIn("per_page=100", q)
        self.assertNotIn("search", q)

    def test_an_issue_with_a_similar_but_not_exact_marker_is_not_a_match(self):
        mention = [{"number": 7, "html_url": "u", "body": "see the letter <t1@x> in the mailbox"}]
        self.patch(B, "run_limited", self._gh([mention + self._cards(3, with_mark="<t1@x.evil>")]))
        self.assertIsNone(B.find_task_issue("<t1@x>", self.FIRST))

    def test_a_pull_request_in_the_listing_is_not_a_card(self):
        pr = [{"number": 1, "pull_request": {}, "html_url": "u", "body": B.task_marker("<t1@x>")}]
        self.patch(B, "run_limited", self._gh([pr]))
        self.assertIsNone(B.find_task_issue("<t1@x>", self.FIRST))

    def test_outcome_page_limit_reached_is_a_named_refusal_and_nothing_is_created(self):
        created, seen = [], []
        pages = [self._cards(100, start=100 * i) for i in range(B.TASK_LIST_PAGES + 3)]
        self.patch(B, "run_limited", self._gh(pages, seen, created))
        with self.assertRaises(B.TaskListTruncated) as cm:
            B.do_task("T", "body", "<t1@x>", retry=True, first_ts=self.FIRST)
        self.assertIn("усечён", str(cm.exception))
        self.assertEqual(len(seen), B.TASK_LIST_PAGES, "the walk exceeded the page limit")
        self.assertEqual(created, [], "a card was created although absence of the marker is unproven")

    def test_marker_on_the_last_allowed_page_is_still_found(self):
        pages = [self._cards(100, start=100 * i) for i in range(B.TASK_LIST_PAGES - 1)]
        pages.append(self._cards(100, start=5000)[:99] + self._cards(0, with_mark="<t1@x>") +
                     [{"number": 999, "html_url": "https://x/issues/999", "body": B.task_marker("<t1@x>")}])
        self.patch(B, "run_limited", self._gh(pages))
        self.assertIn("999", B.find_task_issue("<t1@x>", self.FIRST))

    def test_outcome_listing_error_is_a_named_refusal_not_a_blind_create(self):
        for label, kw in (("rc", dict(pages=[[]], rc=1, stderr="HTTP 502")),
                          ("not json", dict(pages=["not json"])),
                          ("not a list", dict(pages=['{"a": 1}']))):
            created = []
            self.patch(B, "run_limited", self._gh(kw["pages"], None, created, kw.get("rc", 0), kw.get("stderr", "")))
            with self.assertRaises(B.TaskListUnknown, msg=label):
                B.do_task("T", "body", "<t1@x>", retry=True, first_ts=self.FIRST)
            self.assertEqual(created, [], label)

    def test_retry_without_a_known_command_time_is_a_named_refusal(self):
        created = []
        self.patch(B, "run_limited", self._gh([[]], None, created))
        for bad in (None, "", "yesterday"):
            with self.assertRaises(B.TaskListUnknown):
                B.do_task("T", "body", "<t1@x>", retry=True, first_ts=bad)
        self.assertEqual(created, [])

    def test_first_attempt_does_not_pay_for_the_lookup(self):
        seen, created = [], []
        self.patch(B, "run_limited", self._gh([[]], seen, created))
        B.do_task("T", "body", "<t1@x>", retry=False)
        self.assertEqual(seen, [])
        self.assertEqual(len(created), 1)

    def test_first_command_ts_reads_the_earliest_command_of_the_letter(self):
        self.seed(R.cmd_line(ts="2026-12-08T06:00:00Z", kind="TASK", subject="a"),
                  R.cmd_line(ts="2026-12-08T07:00:00Z", kind="TASK", subject="a"))
        self.assertEqual(B.first_command_ts(MID), "2026-12-08T06:00:00Z")
        self.assertIsNone(B.first_command_ts("<unknown@x>"))

    # --- through main() ---
    def _main_task(self, subject, pages, seed=True, rc=0):
        T.FakeIMAP.mails[b"1"] = self.mail(f"[CONSILIUM-TASK] {subject}", msgid=MID)
        if seed:
            self.seed(R.cmd_line(ts=self.FIRST, kind="TASK", subject=f"[CONSILIUM-TASK] {subject}"))
        created, seen = [], []
        self.patch(B, "run_limited", self._gh(pages, seen, created, rc))
        self.patch(B, "do_task", _REAL_TASK)
        code, out = self.run_main()
        return code, out, created, seen

    def test_ordinary_first_task_executes_without_any_listing_however_many_cards_exist(self):
        code, out, created, seen = self._main_task("ordinary", [self._cards(100)] * 20, seed=False)
        self.assertEqual(code, 0, out)
        self.assertEqual(seen, [], "the first attempt listed issues")
        self.assertEqual(len(created), 1)
        self.assertTrue([r for r in self.results() if "| ok |" in r])

    def test_retry_found_in_main_writes_ok_with_the_link_and_creates_nothing(self):
        code, out, created, seen = self._main_task("dup", [self._cards(2, with_mark=MID)])
        self.assertEqual(code, 0, out)
        self.assertEqual(created, [])
        ok = [r for r in self.results() if "| ok |" in r]
        self.assertTrue(ok and "https://x/issues/999" in ok[0], ok)

    def test_retry_not_found_in_main_creates_the_card(self):
        code, out, created, seen = self._main_task("fresh", [self._cards(3)])
        self.assertEqual(code, 0, out)
        self.assertEqual(len(created), 1)

    def test_retry_with_unknown_listing_in_main_is_red_alarm_and_leaves_no_result(self):
        for pages, rc in (([self._cards(100, start=100 * i) for i in range(B.TASK_LIST_PAGES)], 0), ([[]], 1)):
            self.levels.clear()
            code, out, created, seen = self._main_task("unknown", pages, rc=rc)
            self.assertEqual(code, 1, out)
            self.assertIn("TASK-LIST-UNKNOWN", out)
            self.assertEqual([r for r in self.results() if "TASK" in r], [], "RESULT written for an unproven TASK")
            self.assertEqual(created, [])
            self.assertIn(B.L.ALARM, self.levels)
            T.FakeIMAP.mails.clear()
            open(B.LOG, "w").close()

    def test_timeout_of_the_listing_in_main_is_red_alarm_and_leaves_no_result(self):
        T.FakeIMAP.mails[b"1"] = self.mail("[CONSILIUM-TASK] slow", msgid=MID)
        self.seed(R.cmd_line(ts=self.FIRST, kind="TASK", subject="[CONSILIUM-TASK] slow"))
        base = self._gh([[]])
        def rl(cmd, **k):
            if cmd[:2] == ["gh", "api"]:
                raise B.CallTimeout("TIMEOUT 180s: gh api issues")
            return base(cmd, **k)
        self.patch(B, "run_limited", rl)
        self.patch(B, "do_task", _REAL_TASK)
        code, out = self.run_main()
        self.assertEqual(code, 1, out)
        self.assertIn("TIMEOUT", out)
        self.assertEqual([r for r in self.results() if "TASK" in r], [])
        self.assertIn(B.L.ALARM, self.levels)

    def test_exhausted_notify_failure_is_logged_and_the_loop_continues(self):
        # 4 attempts without RESULT -> EXHAUSTED; Telegram is down; the NEXT command must still run
        self.seed(*[R.cmd_line(ts=f"2026-11-04T1{i}:30:00Z") for i in (3, 4, 5, 6)])
        second = "[CONSILIUM-MERGE] second PR #401"
        T.FakeIMAP.mails[b"2"] = self.mail(second, msgid="<second@x>")
        def notify(text, level=B.L.INFO):
            if level == B.L.ACTION:
                raise OSError("telegram down")
            self.levels.append(level)
            return True
        self.patch(B.L, "notify", notify)
        code, out = self.run_main()
        self.assertEqual(code, 1, out)
        self.assertIn("NOTIFY FAILED", out)
        self.assertIn("EXHAUSTED", out)
        self.assertIn(second, self.runs, "the loop stopped at the failed notification")


_REAL_MERGE = B.do_merge
_REAL_TASK = B.do_task


class TestOtherPublishCallers(unittest.TestCase):
    """Issue #695 п.6: a CallTimeout in autocommit.publish outside the bridge is a named refusal."""
    def test_publish_named_turns_timeout_into_false_named_and_alarm(self):
        import contextlib, io
        levels = []
        import llm_clients
        old_n, old_p = llm_clients.notify, A.publish
        llm_clients.notify = lambda t, lv=llm_clients.INFO: levels.append(lv) or True
        def hung(*a, **k):
            raise A.CallTimeout("TIMEOUT 180s: git push")
        A.publish = hung
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                ok = A.publish_named(["x"], "msg")
                with self.assertRaises(SystemExit) as se:
                    A.publish_or_exit(["x"], "msg")
        finally:
            llm_clients.notify, A.publish = old_n, old_p
        self.assertIs(ok, False)
        self.assertEqual(se.exception.code, 1)
        self.assertIn("TIMEOUT: публикация", out.getvalue())
        self.assertIn(llm_clients.ALARM, levels)

    def test_no_caller_outside_the_bridge_uses_the_raw_publish(self):
        import re
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools")
        for n in ("calibrate_auditor", "daily_audit", "daily_report", "review_round", "monthly_audit"):
            with open(os.path.join(root, n + ".py"), encoding="utf-8") as f:
                src = f.read()
            self.assertIsNone(re.search(r"autocommit\.publish\(", src), n)
            self.assertIn("autocommit.publish_named(", src, n)


if __name__ == "__main__":
    unittest.main()
