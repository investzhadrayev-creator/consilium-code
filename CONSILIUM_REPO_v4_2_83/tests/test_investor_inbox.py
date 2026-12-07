"""Consumer-tests: запросы инвестора из Telegram (issue #577). Без сети: Telegram, gh и технический
канал заменены подставными; тесты гоняют run_once()/process_update()/main(), а не только parse()."""
import datetime as dt
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))
import investor_inbox as II  # noqa: E402
import llm_clients as L      # noqa: E402

NOW = dt.datetime(2026, 12, 8, 12, 0, tzinfo=dt.timezone.utc)
TICKERS = ["ADBE", "AMZN", "FOUR", "NVDA", "ORCL", "UBER"]
NAMES = {"NVDA": "NVIDIA Corporation", "ORCL": "Oracle Corporation", "ADBE": "Adobe Inc."}
CHAT = "777"

# фраза -> (намерение, тикер или None)
PHRASES = [
    ("напиши список всех рассматриваемых компаний", "list", None),
    ("Список", "list", None),
    ("какие компании у тебя в наблюдении?", "list", None),
    ("что в списке", "list", None),
    ("watchlist", "list", None),
    ("show me the watchlist", "list", None),
    ("я хочу добавить потенциальную компанию для мониторинга", "add", None),
    ("добавь Palantir", "add", None),
    ("добавить компанию TSM", "add", None),
    ("хочу добавить EAT", "add", None),
    ("add TSM to the list", "add", None),
    ("покажи глубокий отчёт по компании Nvidia", "deep", "NVDA"),
    ("глубокий отчёт по NVDA", "deep", "NVDA"),
    ("глубокий разбор ORCL!!!", "deep", "ORCL"),
    ("ПОКАЖИ ОТЧЁТ ПО amzn", "deep", "AMZN"),
    ("отчёт UBER", "deep", "UBER"),
    ("разбор Oracle", "deep", "ORCL"),
    ("show deep report on NVDA", "deep", "NVDA"),
    ("что случилось с AMZN?", "situation", "AMZN"),
    ("почему упала NVDA", "situation", "NVDA"),
    ("почему выросла Adobe", "situation", "ADBE"),
    ("что с ORCL", "situation", "ORCL"),
    ("what happened to UBER", "situation", "UBER"),
    ("обнови отчёт по NVDA", "refresh", "NVDA"),
    ("пересчитай AMZN", "refresh", "AMZN"),
    ("refresh ORCL report", "refresh", "ORCL"),
    ("помощь", "help", None),
    ("что ты умеешь?", "help", None),
    ("/start", "help", None),
    ("/help", "help", None),
    ("расскажи анекдот", "unknown", None),
    ("привет", "unknown", None),
    ("four seasons", "unknown", None),
]


def reports(**kw):
    """{тикер: дата ISO} -> структура scan_reports."""
    return {t: (dt.date.fromisoformat(d), "%s_%s_1000_deep.md" % (t, d)) for t, d in kw.items()}


def ctx(**kw):
    c = {"tickers": TICKERS, "names": NAMES, "reports": {}, "today": NOW.date(), "now": NOW,
         "link_base": "https://example.test/base", "own_chat": CHAT}
    c.update(kw)
    return c


def msg(uid, text="отчёт NVDA", chat=CHAT, age=60, **extra):
    m = {"update_id": uid, "message": {"chat": {"id": int(chat)}, "date": int(NOW.timestamp()) - age}}
    if text is not None:
        m["message"]["text"] = text
    m["message"].update(extra)
    return m


class Rig:
    """Подставной Telegram + gh + технический канал. Запоминает всё, что ушло наружу."""
    def __init__(self, updates, launch_fail=None, send_ok=True, **kw):
        self.updates, self.sent, self.notes, self.launched, self.offsets = updates, [], [], [], []
        self.launch_fail, self.send_ok = launch_fail, send_ok
        self.ctx = ctx(**kw)

    def get(self, offset):
        self.offsets.append(offset)
        return list(self.updates) if offset is None else []

    def io(self):
        def send(t):
            if self.send_ok is True or (callable(self.send_ok) and self.send_ok(t)):
                self.sent.append(t)
                return True
            return False

        def launch(t, k, q):
            self.launched.append((t, k, q))
            return self.launch_fail

        return {"send": send, "notify": lambda t, lv=L.INFO: self.notes.append((t, lv)) or True,
                "launch": launch, "scrub": lambda s: s}

    def run(self):
        return II.run_once(self.ctx, self.io(), self.get)


class TestParse(unittest.TestCase):
    def test_phrase_table(self):
        for phrase, intent, ticker in PHRASES:
            with self.subTest(phrase=phrase):
                p = II.parse(phrase, TICKERS, NAMES)
                self.assertEqual((p["intent"], p["ticker"]), (intent, ticker), p)

    def test_two_tickers_is_unknown_asking_for_one(self):
        for ph in ("сравни отчёт NVDA и ORCL", "что с AMZN и UBER", "обнови NVDA ORCL"):
            p = II.parse(ph, TICKERS, NAMES)
            self.assertEqual((p["intent"], p["reason"]), ("unknown", "many"), ph)
        # тикер и название одной компании — это ОДНА компания
        self.assertEqual(II.parse("отчёт NVDA Nvidia", TICKERS, NAMES)["ticker"], "NVDA")

    def test_ticker_that_is_an_english_word_needs_capitals(self):
        p = II.parse("отчёт по four seasons", TICKERS, NAMES)
        self.assertEqual((p["intent"], p["ticker"]), ("deep", None))
        self.assertEqual(II.parse("отчёт по FOUR", TICKERS, NAMES)["ticker"], "FOUR")

    def test_add_keeps_the_company_the_investor_named(self):
        p = II.parse("добавь Palantir пожалуйста", TICKERS, NAMES)
        self.assertEqual((p["intent"], p["ticker"], p["company"]), ("add", None, "Palantir"))


class TestPlan(unittest.TestCase):
    def acts(self, text, **kw):
        c = ctx(**kw)
        return II.plan(II.parse(text, c["tickers"], c["names"]), text, c)

    def test_list_shows_date_or_no_report_and_index_link(self):
        a = self.acts("список", reports=reports(NVDA="2026-12-07"))
        self.assertEqual(len(a), 1)
        t = a[0]["text"]
        self.assertIn("NVIDIA Corporation (NVDA) — глубокий отчёт от 07.12.2026", t)
        self.assertIn("ORCL", t)
        self.assertEqual(t.count("отчёта ещё нет"), 5)       # остальные 5 из 6
        self.assertTrue(t.rstrip().endswith("https://example.test/base/INDEX.md"))

    def test_fresh_deep_report_is_returned_not_recomputed(self):
        a = self.acts("отчёт по NVDA", reports=reports(NVDA="2026-10-10"))      # 59 дней
        self.assertEqual([x["do"] for x in a], ["reply"])
        self.assertIn("https://example.test/base/NVDA/NVDA_2026-10-10_1000_deep.md", a[0]["text"])
        self.assertIn("Чтобы пересчитать, напиши: обнови отчёт по NVDA", a[0]["text"])

    def test_old_or_missing_deep_report_launches_deep(self):
        for rep in (reports(NVDA="2026-10-09"), {}):                             # 60 дней / нет
            a = self.acts("отчёт по NVDA", reports=rep)
            self.assertEqual([x["do"] for x in a], ["launch"])
            self.assertEqual((a[0]["ticker"], a[0]["kind"]), ("NVDA", "deep"))
            self.assertIn("Принято, готовлю глубокий отчёт по", a[0]["ok_reply"])

    def test_refresh_always_launches_even_with_fresh_report(self):
        a = self.acts("обнови отчёт по NVDA", reports=reports(NVDA="2026-12-07"))
        self.assertEqual([(x["do"], x.get("kind")) for x in a], [("launch", "deep")])

    def test_situation_launches_situation_with_request_text(self):
        a = self.acts("Что случилось с AMZN?")
        self.assertEqual([(x["do"], x["ticker"], x["kind"], x["question"]) for x in a],
                         [("launch", "AMZN", "situation", "Что случилось с AMZN?")])

    def test_company_not_in_list(self):
        for ph in ("отчёт по ZZZZ", "что случилось с Tesla", "обнови TSLA"):
            a = self.acts(ph)
            self.assertEqual([x["do"] for x in a], ["reply"], ph)
            self.assertIn("нет в списке наблюдения. Чтобы добавить, напиши: добавь", a[0]["text"])

    def test_add_never_adds_and_tells_the_project_lead(self):
        a = self.acts("добавь Palantir")
        self.assertEqual([x["do"] for x in a], ["reply", "notify"])
        self.assertIn("Принято: Palantir. Новая компания добавляется после пробной проверки; передал руководителю проекта",
                      a[0]["text"])
        self.assertEqual((a[1]["text"], a[1]["level"]), ("инвестор просит добавить компанию: Palantir", L.ACTION))

    def test_add_without_a_company_asks_and_does_not_notify(self):
        a = self.acts("я хочу добавить потенциальную компанию для мониторинга")
        self.assertEqual([x["do"] for x in a], ["reply"])

    def test_help_and_unknown_give_three_examples(self):
        for ph in ("помощь", "абракадабра"):
            t = self.acts(ph)[0]["text"]
            self.assertGreaterEqual(t.count("•"), 3)

    def test_investor_text_has_no_technical_words(self):
        samples = []
        for ph in ("список", "помощь", "отчёт по NVDA", "обнови NVDA", "что с AMZN", "добавь X", "привет"):
            for a in self.acts(ph, reports=reports(NVDA="2026-12-07")):
                samples.append(a.get("text", "") + a.get("ok_reply", ""))
        samples += [II.FAIL_TEXT, II.QUEUE_TEXT, II.STALE_TEXT, II.NOTEXT_TEXT]
        for s in samples:
            for bad in ("GitHub", "github", "workflow", "заявк", "сбой", "Issue", "PR ", "analyst"):
                if bad == "github" and "https://example.test" in s:
                    continue
                self.assertNotIn(bad, s)


class TestScan(unittest.TestCase):
    def test_latest_deep_report_by_file_name_and_names_from_title(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "NVDA"))
            for fn in ("NVDA_2026-12-07_0058_deep.md", "NVDA_2026-12-07_0931_deep.md",
                       "NVDA_2026-12-09_0001_facts_machine.md", "NVDA_2026-11-01_1000_deep.md"):
                with open(os.path.join(d, "NVDA", fn), "w", encoding="utf-8") as f:
                    f.write("Глубокий отчёт: NVIDIA Corporation (NVDA), 2026-12-07\n")
            r = II.scan_reports(d)
            self.assertEqual(r["NVDA"], (dt.date(2026, 12, 7), "NVDA_2026-12-07_0931_deep.md"))
            self.assertEqual(II.names_from_reports(r, d), {"NVDA": "NVIDIA Corporation"})

    def test_watchlist_excludes_benchmark(self):
        t = II.read_watchlist()
        self.assertIn("NVDA", t)
        self.assertNotIn("VOO", t)


class TestInbox(unittest.TestCase):
    def test_foreign_chat_gets_no_reply_and_alarm_without_text(self):
        r = Rig([msg(1, "секретный текст про NVDA", chat="999")])
        self.assertEqual(r.run(), 0)
        self.assertEqual((r.sent, r.launched), ([], []))
        self.assertEqual(len(r.notes), 1)
        self.assertEqual(r.notes[0][1], L.ALARM)
        self.assertIn("чужого чата", r.notes[0][0])
        self.assertNotIn("секретный", r.notes[0][0])
        self.assertEqual(r.offsets, [None, 2])                   # и подтверждено, чтобы не копилось

    def test_non_text_message(self):
        r = Rig([msg(1, None, photo=[{}])])
        r.run()
        self.assertEqual(r.sent, [II.NOTEXT_TEXT])

    def test_stale_message_not_executed(self):
        r = Rig([msg(1, "что с AMZN", age=6 * 3600 + 1), msg(2, "что с AMZN", age=6 * 3600)])
        r.run()
        self.assertEqual(r.sent[0], II.STALE_TEXT)
        self.assertEqual(len(r.launched), 1)                     # ровно 6 ч — ещё исполняется

    def test_limit_three_launches_rest_get_queue_reply_and_are_confirmed(self):
        r = Rig([msg(i, "что с AMZN") for i in range(1, 6)])
        self.assertEqual(r.run(), 0)
        self.assertEqual(len(r.launched), 3)
        self.assertEqual(r.sent.count(II.QUEUE_TEXT), 2)
        self.assertEqual(r.offsets, [None, 6])

    def test_one_message_one_launch(self):
        r = Rig([msg(1, "что с AMZN")])
        r.run()
        self.assertEqual(len(r.launched), 1)

    def test_gh_failure_is_not_reported_as_accepted(self):
        r = Rig([msg(1, "обнови отчёт NVDA")], launch_fail="gh вернул код 1: boom")
        r.run()
        self.assertEqual(r.sent, [II.FAIL_TEXT])
        self.assertFalse(any("Принято" in s for s in r.sent))
        self.assertTrue(any(lv == L.ALARM and "boom" in t for t, lv in r.notes))

    def test_offset_moves_only_over_processed_messages(self):
        # ответ на второе сообщение не ушёл -> оно и всё после остаются в Telegram
        r = Rig([msg(10, "список"), msg(11, "помощь"), msg(12, "список")],
                send_ok=lambda t: not t.startswith("Я понимаю"))
        self.assertEqual(r.run(), 1)
        self.assertEqual(r.offsets, [None, 11])
        self.assertEqual(len(r.sent), 1)

    def test_nothing_processed_nothing_confirmed(self):
        r = Rig([msg(10, "помощь")], send_ok=lambda t: False)
        self.assertEqual(r.run(), 1)
        self.assertEqual(r.offsets, [None])

    def test_launch_done_but_reply_lost_is_still_processed(self):
        r = Rig([msg(5, "что с AMZN")], send_ok=lambda t: False)
        r.run()
        self.assertEqual(len(r.launched), 1)
        self.assertEqual(r.offsets, [None, 6])                   # иначе запуск повторится

    def test_telegram_down_is_named_alarm(self):
        r = Rig([])
        def boom(offset):
            raise OSError("down")
        self.assertEqual(II.run_once(r.ctx, r.io(), boom), 1)
        self.assertEqual(r.notes[0][1], L.ALARM)
        self.assertIn("не удалось прочитать запросы инвестора", r.notes[0][0])

    def test_missing_secrets_named_alarm_and_nothing_read(self):
        notes = []
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(L, "notify", lambda t, lv=L.INFO: notes.append((t, lv)) or True):
            rc = II.main(["--once"], get_updates=lambda o: self.fail("читать без секретов нельзя"))
        self.assertEqual(rc, 1)
        self.assertEqual(notes[0][1], L.ALARM)
        self.assertIn("TELEGRAM_INVESTOR_BOT_TOKEN", notes[0][0])

    def test_main_end_to_end_with_fakes(self):
        sent, notes, runs = [], [], []
        env = {"TELEGRAM_INVESTOR_BOT_TOKEN": "t", "TELEGRAM_INVESTOR_CHAT_ID": CHAT}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(L, "notify", lambda t, lv=L.INFO: notes.append((t, lv)) or True):
            rc = II.main(["--once"], now=NOW,
                         get_updates=lambda o: [msg(3, "что случилось с NVDA")] if o is None else [],
                         launch=lambda t, k, q: runs.append((t, k, q)),
                         send=lambda t: sent.append(t) or True)
        self.assertEqual(rc, 0)
        self.assertEqual(runs, [("NVDA", "situation", "что случилось с NVDA")])
        self.assertTrue(sent[0].startswith("Принято"))

    def test_usage_without_once(self):
        self.assertEqual(II.main([]), 2)


class TestGh(unittest.TestCase):
    def test_gh_command_shape_and_failure_reason(self):
        calls = []
        def fake(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=1, stderr="HTTP 403", stdout="")
        with mock.patch.object(II.subprocess, "run", fake):
            why = II.gh_launch("NVDA", "deep", "отчёт по NVDA")
        self.assertIn("403", why)
        self.assertEqual(calls[0], ["gh", "workflow", "run", "analyst.yml", "-f", "ticker=NVDA", "-f", "kind=deep",
                                    "-f", "question=отчёт по NVDA", "-f", "delivery=full"])
        with mock.patch.object(II.subprocess, "run", lambda c, **k: mock.Mock(returncode=0, stderr="", stdout="")):
            self.assertIsNone(II.gh_launch("NVDA", "deep", "x"))


if __name__ == "__main__":
    unittest.main()
