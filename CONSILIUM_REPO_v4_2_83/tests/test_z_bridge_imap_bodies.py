"""Issue #695 (измерение 10:23-10:30): recent_commands() грузил тело КАЖДОГО письма с тегом в теме (сотни писем,
6 мин 45 с). Теперь: заголовки пакетом, тело — только письму-команде, не исполненной по журналу.
Consumer-tests: драйвер — mail_bridge.main() на FakeIMAP, который считает загрузки тел и пакетов заголовков."""
import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_automation_tools as T   # noqa: E402
import test_z_bridge_retry as R     # noqa: E402
import test_z_bridge_timeouts as TO  # noqa: E402

B = T.B
FI = T.FakeIMAP


class ImapBase(TO.TimeoutBase):
    def setUp(self):
        super().setUp()
        FI.mails = {}
        FI.headers_fetches, FI.body_fetches, FI.fetch_log = [], [], []

    def noise(self, n, start=100):
        """Письма проекта с тегом в теме, которые НЕ команды (уведомления: тег не в начале темы)."""
        for k in range(n):
            FI.mails[str(start + k).encode()] = (
                f"From: bot@example.com\r\nSubject: Re: [CONSILIUM-TASK] отчёт {k}\r\nMessage-ID: <n{k}@x>\r\n\r\ntext\r\n").encode()

    def done_commands(self, n, start=200):
        lines = []
        for k in range(n):
            mid = f"<d{k}@x>"
            FI.mails[str(start + k).encode()] = self.mail(R.SUBJ, msgid=mid)
            lines += [R.cmd_line(msgid=mid), R.res_line(msgid=mid)]
        self.seed(*lines)


class TestBodiesAreLoadedOnlyForCommandsToRun(ImapBase):
    def bodies_with_noise(self, n):
        FI.mails = {b"1": self.mail(R.SUBJ, msgid=R.MID)}
        FI.headers_fetches, FI.body_fetches = [], []
        with open(B.LOG, "w", encoding="utf-8") as f:
            f.write("# header\n")
        self.noise(n)
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.runs, [R.SUBJ])
        return len(FI.body_fetches), out

    def test_body_loads_do_not_grow_with_non_command_letters(self):
        one, _ = self.bodies_with_noise(1)
        self.runs.clear()
        many, _ = self.bodies_with_noise(40)
        self.assertEqual(one, 1)
        self.assertEqual(many, one, "тела писем-не-команд загружались")

    def test_body_loads_do_not_grow_with_already_executed_commands(self):
        self.done_commands(1)
        self.run_main()
        self.assertEqual(FI.body_fetches, [])
        FI.headers_fetches, FI.body_fetches = [], []
        self.done_commands(12, start=300)
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertEqual(FI.body_fetches, [], "тело исполненной команды загружено")
        self.assertEqual(out.count("SKIP (уже исполнено)"), 13)

    def test_new_command_body_is_loaded_exactly_once_and_runs(self):
        FI.mails = {b"1": self.mail(R.SUBJ, msgid=R.MID)}
        code, out = self.run_main()
        self.assertEqual((code, self.runs, FI.body_fetches), (0, [R.SUBJ], [b"1"]), out)

    def test_command_without_message_id_still_gets_its_body_and_runs(self):
        raw = f"From: op@example.com\r\nSubject: {R.SUBJ}\r\n\r\nAUTH: TOK\r\nтело\r\n".encode()
        FI.mails = {b"1": raw}
        code, out = self.run_main()
        self.assertEqual((code, self.runs, FI.body_fetches), (0, [R.SUBJ], [b"1"]), out)

    def test_legacy_executed_command_without_message_id_is_skipped_by_body_key(self):
        # старый ключ (вид, тема, body_sha) требует тела: письмо без Message-ID грузится и пропускается как раньше
        raw = f"From: op@example.com\r\nSubject: {R.SUBJ}\r\n\r\nAUTH: TOK\r\nтело\r\n".encode()
        FI.mails = {b"1": raw}
        import email
        r_, _, _ = B.body_parts(email.message_from_bytes(raw))
        self.seed(f"{R.AFTER} | MERGE | {R.SUBJ} | body_sha={B.body_sha(r_, 'TOK')} | msgid=НЕТ")
        code, out = self.run_main()
        self.assertEqual((code, self.runs), (0, []), out)
        self.assertEqual(FI.body_fetches, [b"1"])

    def test_retry_command_gets_its_body(self):
        FI.mails = {b"1": self.mail(R.SUBJ, msgid=R.MID)}
        self.seed(R.cmd_line())            # COMMAND без RESULT -> повтор, нужно тело
        code, out = self.run_main()
        self.assertEqual((code, self.runs, FI.body_fetches), (0, [R.SUBJ], [b"1"]), out)
        self.assertIn("RETRY (нет RESULT)", out)


class TestHeadersAndCounts(ImapBase):
    def test_headers_come_in_batches_with_peek_and_bodies_never_in_a_header_query(self):
        self.patch(B, "HDR_BATCH", 3)
        self.noise(7)
        FI.mails[b"1"] = self.mail(R.SUBJ, msgid=R.MID)
        FI.mails = dict(sorted(FI.mails.items()))
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertEqual([len(c) for c in FI.headers_fetches], [3, 3, 2])   # 8 писем в пакетах по 3
        self.assertTrue(FI.fetch_log and all("PEEK" in w for w in FI.fetch_log), FI.fetch_log)
        self.assertTrue(any("HEADER.FIELDS" in w for w in FI.fetch_log))
        self.assertEqual(FI.stored, [], "флаги менялись")

    def test_counts_are_printed(self):
        self.noise(4)
        FI.mails[b"1"] = self.mail(R.SUBJ, msgid=R.MID)
        code, out = self.run_main()
        self.assertIn("IMAP: найдено поиском 5 писем, команд 1", out)
        self.assertIn("найдено 5, команд 1, тел загружено 1", out)

    def test_header_missing_in_the_batch_answer_falls_back_to_the_full_letter_named(self):
        real = FI.fetch

        def fetch(self_, i, what):
            code, data = real(self_, i, what)
            if "HEADER.FIELDS" in what:   # сервер «потерял» заголовок письма 1
                data = [d for d in data if not (isinstance(d, tuple) and d[0].startswith(b"1 "))]
            return code, data
        self.patch(FI, "fetch", fetch)
        FI.mails = {b"1": self.mail(R.SUBJ, msgid=R.MID)}
        code, out = self.run_main()
        self.assertEqual((code, self.runs), (0, [R.SUBJ]), out)
        self.assertIn("не вернул заголовок", out)

    def test_sender_and_token_are_still_checked_on_the_loaded_letter(self):
        FI.mails = {b"1": self.mail(R.SUBJ, msgid=R.MID).replace(b"AUTH: TOK", b"AUTH: WRONG")}
        code, out = self.run_main()
        self.assertEqual(self.runs, [])
        self.assertIn("REJECT (no auth token)", out)
        FI.mails = {b"1": self.mail(R.SUBJ, msgid=R.MID).replace(b"From: op@example.com", b"From: evil@example.com")}
        code, out = self.run_main()
        self.assertEqual(self.runs, [])
        self.assertIn("REJECT (from=", out)


class TestBodyLoadFailure(ImapBase):
    def test_failed_body_load_is_a_named_red_failure_and_the_next_command_still_runs(self):
        FI.mails = {b"1": self.mail(R.SUBJ, msgid="<a@x>"),
                    b"2": self.mail("[CONSILIUM-MERGE] PR#401", msgid="<b@x>")}
        real = FI.fetch

        def fetch(self_, i, what):
            if i == b"1" and "HEADER" not in what:
                raise OSError("imap: connection reset")
            return real(self_, i, what)
        self.patch(FI, "fetch", fetch)
        code, out = self.run_main()
        self.assertEqual(code, 1, out)
        self.assertIn("IMAP BODY FAILED", out)
        self.assertEqual(self.runs, ["[CONSILIUM-MERGE] PR#401"])
        self.assertEqual([r for r in self.results() if "<a@x>" in r], [], "RESULT записан для письма без тела")


if __name__ == "__main__":
    unittest.main()
