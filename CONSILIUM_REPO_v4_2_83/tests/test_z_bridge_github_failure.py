"""Controlled failure test for the mail bridge (ROUND10C PR-C, issue #511).

Scenario: the command is written to the journal -> the GitHub call fails (GITHUB_TRANSIENT / HTTP 502)
-> the NEXT bridge run.  Property under test: the action is performed EXACTLY ONCE on the GitHub side --
no loss and no duplicate.

Unlike test_z_bridge_retry.py (which stubs do_merge), this fakes the GitHub API itself: the REAL
mail_bridge.do_task runs and its `gh issue create` is answered by an in-process fake that keeps a
server-side list of issues.  "Exactly once" is read from that server-side list, not from a call counter.

tools/mail_bridge.py is NOT modified (operator control plane).  A test that exposes a defect is left as
expectedFailure under an explicit KNOWN_DEFECT name; fixing the bridge is the operator's decision.
"""
import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_z_direct_journal as D   # noqa: E402

B, T = D.B, D.T
SUBJ = "[CONSILIUM-TASK] Контрольная задача сбоя"
MID = "<fail1@x>"


class GithubIssueApi:
    """In-process fake of `gh issue create`. The server-side effect and the HTTP answer are separate knobs."""
    def __init__(self):
        self.server_issues = []     # what GitHub really holds
        self.answers = []           # per create call: "ok" | "502_before_effect" | "502_after_effect"
        self.calls = 0

    def create(self, title):
        self.calls += 1
        mode = self.answers.pop(0) if self.answers else "ok"
        if mode == "502_before_effect":
            return 1, "", "gh: HTTP 502 Bad Gateway"
        self.server_issues.append(title)
        if mode == "502_after_effect":      # issue exists, but the response was lost on the way back
            return 1, "", "gh: HTTP 502 Bad Gateway"
        return 0, f"https://github.com/o/r/issues/{900 + len(self.server_issues)}\n", ""


class BridgeGithubFailure(D.BridgeBase):
    def setUp(self):
        super().setUp()
        self.api = GithubIssueApi()
        real_run = B.subprocess.run

        def run(cmd, *a, **k):
            if list(cmd[:3]) == ["gh", "issue", "create"]:
                title = cmd[cmd.index("--title") + 1]
                rc, out, err = self.api.create(title)
                return type("R", (), {"returncode": rc, "stdout": out, "stderr": err})()
            return real_run(cmd, *a, **k)
        self.patch(B.subprocess, "run", run)
        # Real runs are minutes apart; command_state() folds identical journal lines, so give every
        # journal write its own timestamp (after RETRY_SINCE) instead of the same wall-clock second.
        self.tick = 0

        def strftime(fmt, *a):
            self.tick += 1
            return "2026-11-05T10:%02d:%02dZ" % (self.tick // 60, self.tick % 60)
        self.patch(B.time, "strftime", strftime)
        T.FakeIMAP.mails[b"1"] = self.mail(SUBJ, msgid=MID)

    def kinds(self, kind):
        return [l for l in self.journal() if f" | {kind} | " in l]


class TestBridgeGithubFailure(BridgeGithubFailure):
    def test_502_before_the_effect_then_next_run_executes_exactly_once(self):
        self.api.answers = ["502_before_effect", "ok"]
        code, out = self.run_main()
        self.assertEqual(code, 0, "a transient GitHub failure must not make the job red")
        self.assertIn("GITHUB_TRANSIENT", out)
        self.assertEqual(len(self.kinds("TASK")), 1, "the command is journalled BEFORE execution")
        self.assertEqual(self.kinds("RESULT"), [], "no RESULT: its absence is the retry signal")
        self.assertEqual(self.api.server_issues, [], "nothing created yet")

        code, _ = self.run_main()                      # the next run
        self.assertEqual(code, 0)
        self.assertEqual(len(self.api.server_issues), 1, "LOSS or DUPLICATE: expected exactly one issue")
        (r,) = self.kinds("RESULT")
        self.assertIn("| ok |", r)

        self.run_main()                                # and a third run is a no-op
        self.assertEqual(len(self.api.server_issues), 1)
        self.assertEqual(len(self.kinds("RESULT")), 1)

    def test_persistent_502_never_creates_a_duplicate_and_ends_in_a_named_refusal(self):
        self.api.answers = ["502_before_effect"] * 10
        for _ in range(8):                      # more runs than the contract allows attempts
            self.run_main()
        self.assertEqual(self.api.server_issues, [])
        self.assertEqual(self.api.calls, 4, "contract of issue #404: 1 attempt + 3 retries, no more")
        (r,) = self.kinds("RESULT")
        self.assertIn("| refused | исчерпаны повторы", r)

    @unittest.expectedFailure
    def test_KNOWN_DEFECT_duplicate_issue_when_github_created_it_but_the_502_response_was_lost(self):
        # GitHub performed the action, the client saw HTTP 502 -> classified GITHUB_TRANSIENT -> retried
        # with no check for an already-created issue -> second issue.  Left red-by-design (operator decision).
        self.api.answers = ["502_after_effect", "ok"]
        self.run_main()
        self.run_main()
        self.assertEqual(len(self.api.server_issues), 1,
                         "DUPLICATE: %d issues created for one command" % len(self.api.server_issues))


if __name__ == "__main__":
    unittest.main()
