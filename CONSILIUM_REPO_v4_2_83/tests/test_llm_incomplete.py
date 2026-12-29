"""Consumer-tests: an empty or cut-off model answer is not an answer (issue #1352).

2026-12-27: Gemini spent the whole maxOutputTokens (6000) on thinking, returned no text; the daily
audit read "" as "no РАСХОЖДЕНИЕ" and published an empty audit as clean. Missing != zero.

All answers below are INVENTED; the network is replaced by a fake L._post. Nothing leaves the box.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools")
sys.path.insert(0, TOOLS)

import calibrate_auditor as C  # noqa: E402
import daily_audit as D  # noqa: E402
import llm_clients as L  # noqa: E402
import monthly_audit as M  # noqa: E402
from test_auditor_unavailable import Base  # noqa: E402

KEY = "SECRETKEY123456"


def gem(parts, finish="STOP", thoughts=None, cand=None):
    u = {"promptTokenCount": 100}
    if thoughts is not None:
        u["thoughtsTokenCount"] = thoughts
    if cand is not None:
        u["candidatesTokenCount"] = cand
    c = {"content": {"parts": parts, "role": "model"}} if parts is not None else {"content": {"role": "model"}}
    if finish is not None:
        c["finishReason"] = finish
    return {"candidates": [c], "usageMetadata": u}


def oai(content, finish="stop", reasoning=None, completion=None):
    u = {"prompt_tokens": 100}
    if completion is not None:
        u["completion_tokens"] = completion
    if reasoning is not None:
        u["completion_tokens_details"] = {"reasoning_tokens": reasoning}
    return {"model": "m", "choices": [{"message": {"content": content}, "finish_reason": finish}], "usage": u}


class Net(Base):
    """Fake network: replies from a queue; every request body is kept."""
    def feed(self, *replies):
        self.bodies, q = [], list(replies)
        def post(url, headers, body, timeout=120):
            self.bodies.append(json.loads(json.dumps(body)))
            return q.pop(0)
        self.patch(L, "_post", post)
        self.patch(L.time, "sleep", lambda s: None)
        for k, v in (("GEMINI_API_KEY", KEY), ("GEMINI_MODEL", "g-x"),
                     ("OPENAI_API_KEY", KEY), ("OPENAI_MODEL", "o-x")):
            old = os.environ.get(k)
            os.environ[k] = v
            self.addCleanup(lambda k=k, old=old: os.environ.pop(k, None) if old is None else os.environ.__setitem__(k, old))

    def limits(self):
        return [b["generationConfig"]["maxOutputTokens"] if "generationConfig" in b
                else b.get("max_completion_tokens", b.get("max_tokens")) for b in self.bodies]


class TestGeminiAnswer(Net):
    def test_normal_answer_one_request_and_complete(self):
        self.feed(gem([{"text": "ПОДТВЕРЖДЕНО: а"}], thoughts=10, cand=5))
        r = L.call_gemini("p")
        self.assertEqual(r["text"], "ПОДТВЕРЖДЕНО: а")
        self.assertIs(r["complete"], True)
        self.assertEqual(len(self.bodies), 1)

    def test_empty_answer_all_budget_on_thinking_is_refused_by_name_with_numbers(self):
        full = gem(None, finish="MAX_TOKENS", thoughts=6000)
        self.feed(full, full)
        with self.assertRaises(L.Incomplete) as cm:
            L.call_gemini("p")
        msg = str(cm.exception)
        self.assertIn("ответ пуст: лимит ушёл на размышления", msg)
        self.assertIn("размышления 6000", msg)
        self.assertIn("ответ нет", msg)           # candidatesTokenCount absent -> «нет», not 0
        self.assertIn("MAX_TOKENS", msg)
        self.assertNotIn(KEY, msg)
        self.assertEqual(len(self.bodies), 2, "exactly one retry")

    def test_whitespace_only_is_empty(self):
        self.feed(gem([{"text": " \n\t "}], cand=2), gem([{"text": "  "}], cand=2))
        with self.assertRaises(L.Incomplete) as cm:
            L.call_gemini("p")
        self.assertIn("ответ пуст", str(cm.exception))

    def test_only_thinking_parts_is_empty(self):
        t = gem([{"text": "рассуждение", "thought": True}], thoughts=50)
        self.feed(t, t)
        with self.assertRaises(L.Incomplete):
            L.call_gemini("p")

    def test_cut_off_by_limit_is_refused_even_though_text_is_there(self):
        cut = gem([{"text": "начало отве"}], finish="MAX_TOKENS", thoughts=5167, cand=833)
        self.feed(cut, cut)
        with self.assertRaises(L.Incomplete) as cm:
            L.call_gemini("p")
        self.assertIn("ответ обрезан по лимиту", str(cm.exception))
        self.assertIn("размышления 5167", str(cm.exception))
        self.assertIn("ответ 833", str(cm.exception))

    def test_retry_helped_returns_the_second_answer_with_a_bigger_limit(self):
        self.feed(gem(None, finish="MAX_TOKENS", thoughts=16000),
                  gem([{"text": "полный ответ"}], thoughts=9000, cand=40))
        r = L.call_gemini("p")
        self.assertEqual(r["text"], "полный ответ")
        self.assertEqual(r["attempts"], 2)
        lim = self.limits()
        self.assertEqual(len(lim), 2)
        self.assertGreater(lim[1], lim[0])
        self.assertEqual(r["max_tokens_used"], lim[1])
        self.assertIn("attempts=2", L.meta_block(r, "p"))

    def test_retry_did_not_help_names_both_attempts(self):
        self.feed(gem(None, finish="MAX_TOKENS", thoughts=16000), gem([{"text": "обор"}], finish="MAX_TOKENS", thoughts=1, cand=9))
        with self.assertRaises(L.Incomplete) as cm:
            L.call_gemini("p")
        self.assertIn("попытка 1:", str(cm.exception))
        self.assertIn("попытка 2:", str(cm.exception))

    def test_several_parts_are_joined_and_thinking_is_dropped(self):
        self.feed(gem([{"text": "один "}, {"text": "скрыто", "thought": True}, {"text": "два"}], cand=3))
        self.assertEqual(L.call_gemini("p")["text"], "один два")

    def test_text_without_finish_reason_is_not_proven_complete(self):
        self.feed(gem([{"text": "что-то"}], finish=None))
        with self.assertRaises(L.Incomplete) as cm:
            L.call_gemini("p")
        self.assertIn("не подтверждён как полный", str(cm.exception))
        self.assertEqual(len(self.bodies), 1, "no retry for a reason a bigger limit cannot fix")

    def test_other_stop_reason_is_not_retried_and_is_named(self):
        self.feed(gem([{"text": "часть"}], finish="SAFETY"))
        with self.assertRaises(L.Incomplete) as cm:
            L.call_gemini("p")
        self.assertIn("SAFETY", str(cm.exception))
        self.assertEqual(len(self.bodies), 1)

    def test_default_limit_is_above_the_ceiling_that_was_eaten(self):
        # 2026-12-23 / 2026-12-27: 6000 was spent on thinking; the longest published answer is 3964
        self.assertGreaterEqual(L.DEFAULT_MAX_TOKENS, 6000 + 3964)
        self.feed(gem([{"text": "x"}], cand=1))
        L.call_gemini("p")
        self.assertEqual(self.limits()[0], L.DEFAULT_MAX_TOKENS)

    def test_no_retry_when_the_limit_cannot_be_raised(self):
        self.feed(gem(None, finish="MAX_TOKENS", thoughts=1))
        with self.assertRaises(L.Incomplete):
            L.call_gemini("p", max_tokens=L.RETRY_LIMIT_CAP)
        self.assertEqual(len(self.bodies), 1)


class TestOpenAIAnswer(Net):
    def test_normal(self):
        self.feed(oai("ответ", completion=5))
        r = L.call_openai("p")
        self.assertEqual((r["text"], r["complete"]), ("ответ", True))

    def test_empty_with_length_and_reasoning(self):
        full = oai("", finish="length", reasoning=16000, completion=16000)
        self.feed(full, full)
        with self.assertRaises(L.Incomplete) as cm:
            L.call_openai("p")
        self.assertIn("ответ пуст: лимит ушёл на размышления", str(cm.exception))
        self.assertIn("размышления 16000", str(cm.exception))
        self.assertEqual(len(self.bodies), 2)

    def test_content_none_is_empty_not_a_crash(self):
        self.feed(oai(None, finish="stop"), oai(None, finish="stop"))
        with self.assertRaises(L.Incomplete):
            L.call_openai("p")

    def test_cut_off(self):
        self.feed(oai("начало", finish="length", completion=9), oai("начало", finish="length", completion=9))
        with self.assertRaises(L.Incomplete) as cm:
            L.call_openai("p")
        self.assertIn("ответ обрезан по лимиту", str(cm.exception))

    def test_retry_helped(self):
        self.feed(oai("", finish="length", reasoning=16000), oai("готово", completion=3, reasoning=9000))
        r = L.call_openai("p")
        self.assertEqual((r["text"], r["attempts"]), ("готово", 2))
        lim = self.limits()
        self.assertGreater(lim[1], lim[0])


class TestEveryCallerStillCatchesIt(Net):
    def test_incomplete_is_unavailable_so_every_existing_except_catches_it(self):
        self.assertTrue(issubclass(L.Incomplete, L.Unavailable))

    def test_calibration_item_fails_with_a_named_reason(self):
        full = gem(None, finish="MAX_TOKENS", thoughts=16000)
        self.feed(full, full)
        self.patch(C, "OUT_DIR", "calib_out")
        self.patch(C.D, "gather", lambda end=None: {"commits": "", "cmds": "", "prev": ""})
        self.patch(C.D, "build_packet", lambda day, g: "packet")
        import datetime as dt
        with self.assertRaises(L.Unavailable) as cm:
            C.run_one("req", dt.date(2026, 12, 1), "g-x", "g-x", ["g-x"])
        self.assertIn("ответ пуст", str(cm.exception))

    def test_monthly_audit_never_reads_an_empty_answer_as_no_red(self):
        self.patch(L, "call", lambda *a, **k: {"text": "  ", "complete": True, "provider": "x", "model": "m", "usage": {}})
        with contextlib.redirect_stdout(io.StringIO()):
            M.main()
        out = [f for f in os.listdir("journal/audits") if f.startswith("MONTHLY")]
        self.assertEqual(len(out), 1)
        with open(os.path.join("journal/audits", out[0]), encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(text.count("REVIEW_UNAVAILABLE"), 2, text)


class TestDailyAuditEmptyIsNotClean(Net):
    def audit_text(self):
        names = [f for f in os.listdir("journal/audits") if f.startswith("DAILY_AUDIT_")]
        self.assertEqual(len(names), 1, names)
        with open(os.path.join("journal/audits", names[0]), encoding="utf-8") as f:
            return f.read()

    def test_the_2026_12_27_shape_end_to_end_is_review_unavailable(self):
        full = gem(None, finish="MAX_TOKENS", thoughts=6000)
        self.feed(full, full)
        self.run_daily("gemini")
        t = self.audit_text()
        self.assertIn("REVIEW_UNAVAILABLE", t)
        self.assertNotIn("## Проход 1", t, "an empty pass must not be published as a pass")
        self.assertIn("ответ пуст: лимит ушёл на размышления", t)
        self.assertEqual(len(self.sent), 1, self.sent)
        self.assertEqual(self.sent[0][0], L.ALARM)
        self.assertNotIn(KEY, t)
        self.assertNotIn(KEY, self.sent[0][1])

    def test_token_numbers_are_not_mistaken_for_a_billing_code(self):
        full = gem(None, finish="MAX_TOKENS", thoughts=14402)
        self.feed(full, full)
        self.run_daily("gemini")
        self.assertEqual(self.sent[0][0], L.ALARM)
        self.assertNotIn("кредит", self.sent[0][1])

    def test_client_that_does_not_confirm_completeness_is_not_clean_either(self):
        for resp in ({"text": "ВСЁ ХОРОШО", "provider": "gemini", "model": "m", "usage": {}},           # no flag
                     {"text": "   ", "complete": True, "provider": "gemini", "model": "m", "usage": {}},  # blanks
                     {"text": "", "complete": True, "provider": "gemini", "model": "m", "usage": {}}):
            with self.subTest(resp=resp):
                for f in os.listdir("journal/audits"):
                    os.remove(os.path.join("journal/audits", f))
                self.sent.clear()
                self.patch(L, "call", lambda *a, _r=resp, **k: _r)
                self.run_daily("gemini")
                t = self.audit_text()
                self.assertIn("REVIEW_UNAVAILABLE", t)
                self.assertNotIn("## Проход 1", t)
                self.assertEqual(len(self.sent), 1)

    def test_control_a_full_answer_is_a_pass_and_clean(self):
        self.feed(gem([{"text": "ПОДТВЕРЖДЕНО: всё"}], thoughts=1, cand=4))
        self.run_daily("gemini")
        t = self.audit_text()
        self.assertIn("## Проход 1", t)
        self.assertIn("ПОДТВЕРЖДЕНО: всё", t)
        self.assertNotIn("REVIEW_UNAVAILABLE", t)
        self.assertEqual(self.sent, [])

    def test_pass2_cut_off_is_unresolved_like_unavailable(self):
        p1 = gem([{"text": "РАСХОЖДЕНИЕ: заявлено X, факт Y"}], cand=9)
        cut = gem([{"text": "ПОДТВЕРЖДАЮ НАРУШЕ"}], finish="MAX_TOKENS", cand=9)
        self.feed(p1, cut, cut)
        self.run_daily("gemini")
        t = self.audit_text()
        self.assertIn("## Проход 1", t)
        self.assertIn("## Проход 2: REVIEW_UNAVAILABLE", t)
        self.assertIn("UNRESOLVED: доследование не выполнено", t)
        self.assertIn("ответ обрезан по лимиту", t)
        self.assertNotIn("ПОДТВЕРЖДАЮ НАРУШЕ\n", t, "the cut text must not be published as a verdict")

    def test_pass2_blank_text_from_a_client_is_unresolved_not_a_withdrawal(self):
        seq = [{"text": "РАСХОЖДЕНИЕ: заявлено X, факт Y", "complete": True, "provider": "gemini", "model": "m", "usage": {}},
               {"text": " \n", "complete": True, "provider": "gemini", "model": "m", "usage": {}}]
        self.patch(L, "call", lambda *a, **k: seq.pop(0))
        self.run_daily("gemini")
        t = self.audit_text()
        self.assertIn("UNRESOLVED", t)
        self.assertIn("## Проход 2: REVIEW_UNAVAILABLE", t)

    def test_pass2_empty_is_unresolved(self):
        p1 = gem([{"text": "РАСХОЖДЕНИЕ: заявлено X, факт Y"}], cand=9)
        e = gem(None, finish="MAX_TOKENS", thoughts=16000)
        self.feed(p1, e, e)
        self.run_daily("gemini")
        t = self.audit_text()
        self.assertIn("UNRESOLVED", t)
        self.assertIn("ответ пуст: лимит ушёл на размышления", t)


if __name__ == "__main__":
    unittest.main()
