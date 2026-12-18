"""Consumer-tests: tools/review_round.py — пустой ответ = REVIEW_UNAVAILABLE, повтор новым файлом.

Драйвим потребителя review_round.main(); модель, публикация и почта — подмены, сети нет.
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools")
sys.path.insert(0, TOOLS)

import review_round as RR  # noqa: E402

BASE = "ROUNDX_t"
OUT = f"mailbox/{BASE}_REVIEW_CHATGPT_API.md"
RETRY1 = f"mailbox/{BASE}_REVIEW_CHATGPT_API_RETRY1.md"
EMPTY = ("---\nchannel: API\nround_file: x\nround_sha256: abc\n---\n\n"
         "<!-- provider=gemini usage={} -->\n\n")
REAL = EMPTY + "1. ACCEPT — потому что.\n"


class Base(unittest.TestCase):
    def patch(self, obj, name, value):
        old = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(setattr, obj, name, old)

    def setUp(self):
        old = os.getcwd()
        os.chdir(tempfile.mkdtemp())
        self.addCleanup(os.chdir, old)
        os.makedirs("mailbox")
        with open(f"mailbox/{BASE}.md", "w", encoding="utf-8") as f:
            f.write("round")
        self.calls = []
        self.prompts = []
        self.text = "ACCEPT"
        def fake(provider, prompt, **k):
            self.calls.append((provider, k))
            self.prompts.append((provider, prompt, k))
            if provider == "gemini":
                return {"text": "ok", "provider": provider, "model": "m", "usage": {}}
            return {"text": self.text, "provider": provider, "model": "m",
                    "usage": {"thoughtsTokenCount": 8000}}
        self.patch(RR.L, "call", fake)
        self.patch(RR.L, "send_mail", lambda *a, **k: True)
        import autocommit
        self.patch(autocommit, "publish_named", lambda *a, **k: True)
        self.patch(sys, "argv", ["review_round.py", f"mailbox/{BASE}.md"])
        # гемини-файл существует и настоящий => тест смотрит только на openai
        with open(f"mailbox/{BASE}_REVIEW_GEMINI_API.md", "w", encoding="utf-8") as f:
            f.write(REAL)

    def run_round(self):
        with contextlib.redirect_stdout(io.StringIO()):
            RR.main()

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def files(self):
        return sorted(os.listdir("mailbox"))


class T(Base):
    def test_empty_text_is_unavailable(self):
        self.text = "  \n "
        self.run_round()
        body = self.read(OUT).decode()
        self.assertTrue(body.startswith("REVIEW_UNAVAILABLE (openai): "), body)
        self.assertIn("пустой ответ модели", body)
        self.assertIn("thoughtsTokenCount", body)
        self.assertFalse(RR.is_real_answer(body))

    def test_existing_empty_gets_retry_old_bytes_untouched(self):
        self.write(OUT, EMPTY)
        before = self.read(OUT)
        self.run_round()
        self.assertEqual(self.read(OUT), before)
        self.assertIn(f"supersedes: {OUT}\n", self.read(RETRY1).decode())
        self.assertTrue(RR.is_real_answer(self.read(RETRY1).decode()))

    def test_existing_unavailable_gets_retry(self):
        self.write(OUT, "REVIEW_UNAVAILABLE (openai): boom\n")
        self.run_round()
        self.assertTrue(os.path.exists(RETRY1))
        self.assertIn(f"supersedes: {OUT}", self.read(RETRY1).decode())

    def test_existing_real_skips(self):
        self.write(OUT, REAL)
        before = self.files()
        self.run_round()
        self.assertEqual(self.files(), before)
        self.assertEqual([c for c in self.calls if c[0] == "openai"], [])

    def test_real_in_retry1_skips(self):
        self.write(OUT, EMPTY)
        self.write(RETRY1, REAL)
        before = self.files()
        self.run_round()
        self.assertEqual(self.files(), before)

    def test_failed_retry1_chains_to_retry2(self):
        self.write(OUT, EMPTY)
        self.write(RETRY1, "REVIEW_UNAVAILABLE (openai): x\n")
        self.run_round()
        r2 = RETRY1.replace("RETRY1", "RETRY2")
        self.assertIn(f"supersedes: {RETRY1}", self.read(r2).decode())

    def test_all_slots_taken_skips(self):
        self.write(OUT, EMPTY)
        for n in (1, 2, 3):
            self.write(OUT[:-3] + f"_RETRY{n}.md", "REVIEW_UNAVAILABLE (openai): x\n")
        before = self.files()
        self.run_round()
        self.assertEqual(self.files(), before)

    def test_max_tokens_constant_passed(self):
        self.assertEqual(RR.REVIEW_MAX_TOKENS, 24000)
        self.run_round()
        self.assertTrue(self.calls)
        for _, k in self.calls:
            self.assertEqual(k["max_tokens"], RR.REVIEW_MAX_TOKENS)


ANALYST_LINE = "режим: аналитик"


class TAnalyst(Base):
    """Режим «аналитик»: выбор по шапке (первые 30 строк), персона, запрос, след mode."""

    def round_with(self, line_no=None, line=ANALYST_LINE, text="КАРТОЧКА {x} ZZZ"):
        """Файл раунда; `line` стоит на строке номер line_no (1-based), None = строки нет."""
        lines = [f"шапка {i}" for i in range(1, 60)]
        if line_no is not None:
            lines[line_no - 1] = line
        self.write(f"mailbox/{BASE}.md", "\n".join(lines) + "\n" + text)

    def openai_call(self):
        return [c for c in self.prompts if c[0] == "openai"][0]

    def test_analyst_mode(self):
        self.round_with(line_no=5, line=f"  {ANALYST_LINE}  ")
        self.run_round()
        _, prompt, k = self.openai_call()
        self.assertEqual(k["system"], RR.ANALYST_PERSONA)
        self.assertNotIn("ACCEPT/REJECT", prompt)
        self.assertNotIn("CONDITIONAL", prompt)
        self.assertIn("КАРТОЧКА {x} ZZZ", prompt)
        self.assertEqual(k["max_tokens"], RR.REVIEW_MAX_TOKENS)
        head = self.read(OUT).decode().split("\n---", 1)[0]
        self.assertIn("\nmode: analyst", head)

    def test_analyst_line_30_counts(self):
        self.round_with(line_no=30)
        self.run_round()
        self.assertEqual(self.openai_call()[2]["system"], RR.ANALYST_PERSONA)

    def test_regular_mode_without_line(self):
        self.round_with(line_no=None)
        self.run_round()
        _, prompt, k = self.openai_call()
        self.assertEqual(k["system"], RR.L.AUDITOR_PERSONA)
        self.assertIn("ACCEPT/REJECT/CONDITIONAL", prompt)
        body = self.read(OUT).decode()
        self.assertNotIn("mode:", body)
        # шапка байт в байт прежняя
        self.assertTrue(body.startswith(
            f"---\nchannel: API\nround_file: mailbox/{BASE}.md\nround_sha256: "), body)
        self.assertRegex(body.split("\n---", 1)[0].split("round_sha256: ")[1], r"^[0-9a-f]{16}$")

    def test_line_31_and_below_is_regular(self):
        for n in (31, 45):
            with self.subTest(line_no=n):
                self.prompts.clear()
                self.round_with(line_no=n)
                self.write(OUT, "REVIEW_UNAVAILABLE (openai): x\n")
                self.run_round()
                _, prompt, k = self.openai_call()
                self.assertEqual(k["system"], RR.L.AUDITOR_PERSONA)
                self.assertIn("ACCEPT/REJECT/CONDITIONAL", prompt)
                self.assertNotIn("mode:", self.read(RETRY1).decode())
                os.remove(RETRY1)

    def test_substring_is_not_header_line(self):
        self.round_with(line_no=5, line=f"{ANALYST_LINE} (не включать)")
        self.run_round()
        self.assertEqual(self.openai_call()[2]["system"], RR.L.AUDITOR_PERSONA)

    def test_analyst_empty_answer_is_unavailable(self):
        self.round_with(line_no=3)
        self.text = "  \n "
        self.run_round()
        body = self.read(OUT).decode()
        self.assertTrue(body.startswith("REVIEW_UNAVAILABLE (openai): "), body)
        self.assertFalse(RR.is_real_answer(body))

    def test_analyst_retry_chain_keeps_mode_and_supersedes(self):
        self.round_with(line_no=3)
        self.write(OUT, EMPTY)
        self.run_round()
        body = self.read(RETRY1).decode()
        self.assertIn("mode: analyst\n", body)
        self.assertIn(f"supersedes: {OUT}\n", body)

    def test_persona_pinned_verbatim_anchors(self):
        # персона утверждена оператором: ключевые якоря текста не должны уйти
        for frag in ("Ты — старший аналитик крупного хедж-фонда", "горизонт 2–5 лет",
                     "покупать / наблюдать / пропустить",
                     "Не пересказывай карточку."):
            self.assertIn(frag, RR.ANALYST_PERSONA)
        self.assertNotEqual(RR.ANALYST_PERSONA, RR.L.AUDITOR_PERSONA)


ACCEPT_LINE = "режим: приёмка"
# sha256 текста ACCEPTANCE_PERSONA из карточки 1181 (посчитан по тексту карточки, не по модулю)
ACCEPT_PERSONA_SHA = "983e411b894a2b27b0318dbe0b31ec6791bb084ff3a839ddeaef2f4ce3952bcb"


class TAcceptance(TAnalyst):
    """Режим «приёмка»: шапка 30 строк, персона дословно, mode: acceptance, конфликт режимов."""

    def test_acceptance_mode(self):
        self.round_with(line_no=5, line=f"  {ACCEPT_LINE}  ")
        self.run_round()
        _, prompt, k = self.openai_call()
        self.assertEqual(k["system"], RR.ACCEPTANCE_PERSONA)
        self.assertNotIn("ACCEPT/REJECT", prompt)
        self.assertNotIn("CONDITIONAL", prompt)
        self.assertIn("КАРТОЧКА {x} ZZZ", prompt)
        self.assertEqual(k["max_tokens"], RR.REVIEW_MAX_TOKENS)
        head = self.read(OUT).decode().split("\n---", 1)[0]
        self.assertIn("\nmode: acceptance", head)
        self.assertNotIn("mode: analyst", head)

    def test_acceptance_line_30_counts(self):
        self.round_with(line_no=30, line=ACCEPT_LINE)
        self.run_round()
        self.assertEqual(self.openai_call()[2]["system"], RR.ACCEPTANCE_PERSONA)

    def test_line_31_is_regular(self):
        for n in (31, 45):
            with self.subTest(line_no=n):
                self.prompts.clear()
                self.round_with(line_no=n, line=ACCEPT_LINE)
                self.write(OUT, "REVIEW_UNAVAILABLE (openai): x\n")
                self.run_round()
                _, prompt, k = self.openai_call()
                self.assertEqual(k["system"], RR.L.AUDITOR_PERSONA)
                self.assertIn("ACCEPT/REJECT/CONDITIONAL", prompt)
                self.assertNotIn("mode:", self.read(RETRY1).decode())
                os.remove(RETRY1)

    def test_substring_is_not_header_line(self):
        self.round_with(line_no=5, line=f"{ACCEPT_LINE} (не включать)")
        self.run_round()
        self.assertEqual(self.openai_call()[2]["system"], RR.L.AUDITOR_PERSONA)

    def test_both_modes_refuse_named_reason_no_model_call(self):
        lines = [f"шапка {i}" for i in range(1, 60)]
        lines[3], lines[7] = ANALYST_LINE, ACCEPT_LINE
        self.write(f"mailbox/{BASE}.md", "\n".join(lines) + "\nTEXT")
        self.run_round()
        self.assertEqual(self.calls, [])
        body = self.read(OUT).decode()
        self.assertTrue(body.startswith("REVIEW_UNAVAILABLE (openai): "), body)
        self.assertIn("два режима сразу", body)
        self.assertFalse(RR.is_real_answer(body))

    def test_second_mode_beyond_30_lines_is_not_conflict(self):
        lines = [f"шапка {i}" for i in range(1, 60)]
        lines[3], lines[40] = ANALYST_LINE, ACCEPT_LINE
        self.write(f"mailbox/{BASE}.md", "\n".join(lines) + "\nTEXT")
        self.run_round()
        self.assertEqual(self.openai_call()[2]["system"], RR.ANALYST_PERSONA)

    def test_acceptance_retry_chain_keeps_mode_and_supersedes(self):
        self.round_with(line_no=3, line=ACCEPT_LINE)
        self.write(OUT, EMPTY)
        self.run_round()
        body = self.read(RETRY1).decode()
        self.assertIn("mode: acceptance\n", body)
        self.assertIn(f"supersedes: {OUT}\n", body)

    def test_persona_verbatim(self):
        import hashlib
        self.assertEqual(hashlib.sha256(RR.ACCEPTANCE_PERSONA.encode()).hexdigest(),
                         ACCEPT_PERSONA_SHA)
        self.assertNotEqual(RR.ACCEPTANCE_PERSONA, RR.ANALYST_PERSONA)
        self.assertNotEqual(RR.ACCEPTANCE_PERSONA, RR.L.AUDITOR_PERSONA)

    def test_analyst_unchanged_by_acceptance(self):
        self.round_with(line_no=5)
        self.run_round()
        self.assertEqual(self.openai_call()[2]["system"], RR.ANALYST_PERSONA)
        self.assertIn("mode: analyst", self.read(OUT).decode())
        self.assertNotIn("acceptance", self.read(OUT).decode().split("\n---", 1)[0])


if __name__ == "__main__":
    unittest.main()
