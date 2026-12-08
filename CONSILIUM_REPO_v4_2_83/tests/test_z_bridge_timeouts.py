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
        self.assertIn("TIMEOUT: уборка", out)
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


if __name__ == "__main__":
    unittest.main()
