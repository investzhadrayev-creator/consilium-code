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
        self.sleeps = []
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
                "launch": launch, "scrub": lambda s: s,
                "sleep": lambda sec: self.sleeps.append(sec)}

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
        self.assertIn("NVIDIA Corporation (NVDA) — отчёт от 07.12.2026", t)
        self.assertIn("ORCL", t)
        self.assertEqual(t.count("отчёта ещё нет"), 5)       # остальные 5 из 6
        self.assertTrue(t.rstrip().endswith("https://example.test/base/INDEX.md"))

    # --- новые правила (#1433): kind=deep из бота не запускается; отчёты готовит архитектор
    def kinds(self, a):
        return [(x["do"], x.get("level")) for x in a]

    def test_fresh_new_report_gives_link_and_no_old_rules_line_and_no_request(self):
        a = self.acts("отчёт по NVDA", reports=reports(NVDA="2026-12-28"), today=dt.date(2026, 12, 30))
        self.assertEqual(self.kinds(a), [("reply", None)])
        t = a[0]["text"]
        self.assertIn("от 28.12.2026", t)
        self.assertIn("https://example.test/base/NVDA/NVDA_2026-12-28_1000_deep.md", t)
        self.assertNotIn(II.OLD_RULES_MARK, t)
        self.assertNotIn(II.ARCHITECT_LINE, t)
        self.assertIn("Чтобы запросить новый, напиши: обнови отчёт по NVDA", t)

    def test_fresh_old_report_gets_old_rules_line_but_no_request(self):
        a = self.acts("отчёт по NVDA", reports=reports(NVDA="2026-12-27"), today=dt.date(2026, 12, 30))
        self.assertEqual(self.kinds(a), [("reply", None)])
        self.assertIn(II.OLD_RULES_LINE, a[0]["text"])
        self.assertIn("«покупать / не покупать»", a[0]["text"])
        self.assertNotIn(II.ARCHITECT_LINE, a[0]["text"])

    def test_expired_report_gives_link_date_architect_phrase_and_action(self):
        today = dt.date(2026, 12, 28) + dt.timedelta(days=II.FRESH_DAYS)
        rep = reports(NVDA="2026-12-28")                                  # новый, но ровно FRESH_DAYS назад
        a = self.acts("отчёт по NVDA", reports=rep, today=today)
        self.assertEqual(self.kinds(a), [("reply", None), ("notify", L.ACTION)])
        self.assertIn("28.12.2026", a[0]["text"])
        self.assertIn("NVDA_2026-12-28_1000_deep.md", a[0]["text"])
        self.assertIn("Новый отчёт готовит архитектор, запрос передан", a[0]["text"])
        self.assertNotIn(II.OLD_RULES_MARK, a[0]["text"])
        self.assertEqual(a[1]["text"], "инвестор просит отчёт по NVDA")
        # день до границы — ещё свежий
        a = self.acts("отчёт по NVDA", reports=rep, today=today - dt.timedelta(days=1))
        self.assertEqual(self.kinds(a), [("reply", None)])

    def test_expired_old_report_has_both_lines(self):
        a = self.acts("отчёт по NVDA", reports=reports(NVDA="2026-10-09"))
        self.assertEqual(self.kinds(a), [("reply", None), ("notify", L.ACTION)])
        self.assertIn(II.OLD_RULES_LINE, a[0]["text"])
        self.assertIn(II.ARCHITECT_LINE, a[0]["text"])

    def test_no_report_says_so_and_asks_architect_without_inventing_a_link(self):
        a = self.acts("отчёт по NVDA", reports={})
        self.assertEqual(self.kinds(a), [("reply", None), ("notify", L.ACTION)])
        self.assertIn("Отчёта по NVIDIA Corporation (NVDA) пока нет.", a[0]["text"])
        self.assertIn(II.ARCHITECT_LINE, a[0]["text"])
        self.assertNotIn("http", a[0]["text"])
        self.assertNotIn(II.OLD_RULES_MARK, a[0]["text"])
        self.assertEqual(a[1]["text"], "инвестор просит отчёт по NVDA")

    def test_refresh_even_with_fresh_report_asks_architect_and_never_launches(self):
        a = self.acts("обнови отчёт по NVDA", reports=reports(NVDA="2026-12-07"))
        self.assertEqual(self.kinds(a), [("reply", None), ("notify", L.ACTION)])
        self.assertIn("07.12.2026", a[0]["text"])
        self.assertIn("NVDA_2026-12-07_1000_deep.md", a[0]["text"])
        self.assertIn(II.ARCHITECT_LINE, a[0]["text"])
        self.assertIn(II.OLD_RULES_LINE, a[0]["text"])
        self.assertEqual(a[1]["text"], "инвестор просит отчёт по NVDA")

    def test_refresh_with_fresh_new_report_has_no_old_rules_line(self):
        a = self.acts("обнови отчёт по NVDA", reports=reports(NVDA="2026-12-29"), today=dt.date(2026, 12, 30))
        self.assertNotIn(II.OLD_RULES_MARK, a[0]["text"])
        self.assertIn(II.ARCHITECT_LINE, a[0]["text"])

    def test_missing_link_base_is_named_alarm_not_invented(self):
        a = self.acts("отчёт по NVDA", reports=reports(NVDA="2026-12-07"), link_base=None)
        self.assertIn("ссылку сейчас дать не могу", a[0]["text"])
        self.assertTrue(any(x["do"] == "notify" and x["level"] == L.ALARM for x in a))

    def test_list_marks_old_rules_companies_only(self):
        t = self.acts("список", reports=reports(NVDA="2026-12-07", ORCL="2026-12-28"), today=dt.date(2026, 12, 30))[0]["text"]
        lines = {ln.split(" — ")[0]: ln for ln in t.splitlines() if " — " in ln}
        self.assertIn(II.OLD_RULES_MARK, lines["• NVIDIA Corporation (NVDA)"])
        self.assertNotIn(II.OLD_RULES_MARK, lines["• Oracle Corporation (ORCL)"])
        self.assertNotIn(II.OLD_RULES_MARK, lines["• AMZN"])
        self.assertEqual(t.count(II.OLD_RULES_MARK), 1)

    def test_no_phrase_ever_plans_launch_with_kind_deep(self):
        phrases = [ph for ph, _i, _t in PHRASES] + ["отчёт по NVDA", "обнови отчёт по NVDA", "пересчитай AMZN",
                  "разбор Oracle", "deep report NVDA", "что с NVDA", "список", "добавь X", "отчёт по ZZZ"]
        for rep in ({}, reports(NVDA="2026-12-07"), reports(NVDA="2026-10-01"), reports(NVDA="2026-12-29")):
            for ph in phrases:
                for x in self.acts(ph, reports=rep):
                    self.assertFalse(x["do"] == "launch" and x.get("kind") == "deep", (ph, x))

    def test_help_texts_do_not_promise_a_recalculation(self):
        self.assertNotIn("пересчит", II.HELP_TEXT)
        self.assertNotIn("глубок", II.HELP_TEXT)
        self.assertIn("архитектор", II.HELP_TEXT)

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

    def test_report_requests_launch_nothing_and_notify_project_lead(self):
        for ph in ("отчёт по NVDA", "обнови отчёт по NVDA", "пересчитай AMZN", "deep report ORCL"):
            r = Rig([msg(1, ph)])
            self.assertEqual(r.run(), 0, ph)
            self.assertEqual(r.launched, [], ph)
            self.assertTrue(any(lv == L.ACTION and t.startswith("инвестор просит отчёт по") for t, lv in r.notes), ph)

    def test_situation_still_launches_situation_end_to_end(self):
        r = Rig([msg(1, "что случилось с AMZN")])
        self.assertEqual(r.run(), 0)
        self.assertEqual([(t, k) for t, k, _q in r.launched], [("AMZN", "situation")])

    def test_one_message_one_launch(self):
        r = Rig([msg(1, "что с AMZN")])
        r.run()
        self.assertEqual(len(r.launched), 1)

    def test_gh_failure_is_not_reported_as_accepted(self):
        r = Rig([msg(1, "что с NVDA")], launch_fail="gh вернул код 1: boom")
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

    def test_telegram_down_is_alarm_and_code_one_after_retries(self):
        # сбой ЧТЕНИЯ, который не проходит, не бывает зелёным (issue #926, записка архитектора)
        r = Rig([])
        def boom(offset):
            r.offsets.append(offset)
            raise OSError("down")
        self.assertEqual(II.run_once(r.ctx, r.io(), boom), 1)
        self.assertEqual(r.offsets, [None] * 3)
        self.assertEqual(len(r.sleeps), 2)
        self.assertEqual(r.notes[-1][1], L.ALARM)
        self.assertIn("не удалось прочитать запросы инвестора", r.notes[-1][0])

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


# ----------------------------------------------------------------------------- issue #926
import contextlib  # noqa: E402
import io as _io   # noqa: E402
import json        # noqa: E402
import urllib.error  # noqa: E402

TOKEN, TG_CHAT = "123456789:AAH-secretTOKENvalue_xyz", "-1009876543210"
ENV = {II.IC.TOKEN_ENV: TOKEN, II.IC.CHAT_ENV: TG_CHAT, "TELEGRAM_BOT_TOKEN": "555:techTOKEN",
       "TELEGRAM_CHAT_ID": "424242424", "GH_TOKEN": "ghs_ghSECRET"}
SECRETS = [TOKEN, TG_CHAT, TG_CHAT.lstrip("-"), "555:techTOKEN", "424242424", "ghs_ghSECRET", "techTOKEN"]


def mm(uid, text="отчёт NVDA", chat=TG_CHAT, **kw):
    return msg(uid, text, chat=chat, **kw)


def run_main(get, send=lambda t: True, launch=lambda t, k, q: None, env=ENV, now=NOW):
    """main() целиком, без сети: возвращает (код, журнал stdout+stderr, [(текст, уровень)] в тех. канал)."""
    notes, out = [], _io.StringIO()
    def fake_notify(t, lv=L.INFO):
        notes.append((t, lv))
        return True
    with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(L, "notify", fake_notify), \
            mock.patch.object(II.time, "sleep", lambda s: None), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        rc = II.main(["--once"], now=now, get_updates=get, launch=launch, send=send)
    return rc, out.getvalue(), notes


def getter(updates, fail_on=None):
    """fail_on: {номер вызова (0 = чтение): исключение}. calls — смещения всех вызовов."""
    calls = []
    def get(offset):
        n = len(calls)
        calls.append(offset)
        if fail_on and n in fail_on:
            raise fail_on[n]
        return list(updates) if offset is None else []
    get.calls = calls
    return get


def http_error(code):
    return urllib.error.HTTPError("https://api.telegram.org/bot%s/getUpdates" % TOKEN, code, "x", {}, None)


class TestNoSilentExit(unittest.TestCase):
    """Любой ненулевой выход --once печатает названную причину; секреты в вывод не попадают."""

    TRANSIENT = [OSError("down"), TimeoutError("timed out"), urllib.error.URLError("dns"), http_error(502),
                 http_error(429), json.JSONDecodeError("Expecting value", "", 0), II.ReadError("ok=false 502", True),
                 II.ReadError("в ответе нет поля result", True), II.ReadError("ответ не объект JSON", True)]

    def test_transient_read_failure_that_never_passes_is_code_one_alarm_not_confirmed(self):
        for exc in self.TRANSIENT:
            with self.subTest(exc=repr(exc)):
                get = getter([mm(1)], fail_on={i: exc for i in range(3)})
                rc, log, notes = run_main(get)
                self.assertEqual(rc, 1)                              # никогда не зелёный
                self.assertEqual(get.calls, [None] * 3)  # повторено, ничего не подтверждено
                self.assertIn("getUpdates", log)
                self.assertTrue(notes and notes[-1][1] == L.ALARM)

    def test_transient_read_failure_that_a_retry_cures_is_named_and_work_goes_on(self):
        for exc in self.TRANSIENT:
            for fails in range(1, 3):
                with self.subTest(exc=repr(exc), fails=fails):
                    get = getter([mm(1, "помощь")], fail_on={i: exc for i in range(fails)})
                    sent = []
                    rc, log, notes = run_main(get, send=lambda t: sent.append(t) or True)
                    self.assertEqual(rc, 0)
                    self.assertIn("чтение удалось с %d-й попытки" % (fails + 1), log)
                    self.assertEqual(len(sent), 1)                   # обычная работа после повтора
                    self.assertEqual(get.calls, [None] * (fails + 1) + [2])

    def test_read_retry_pauses_between_attempts_and_fits_the_workflow_timeout(self):
        pauses = []
        get = getter([], fail_on={i: OSError("x") for i in range(3)})
        out = _io.StringIO()
        with mock.patch.dict(os.environ, ENV, clear=True), mock.patch.object(L, "notify", lambda t, lv=L.INFO: True), \
                mock.patch.object(II.time, "sleep", pauses.append), contextlib.redirect_stdout(out):
            II.main(["--once"], now=NOW, get_updates=get)
        self.assertEqual(len(pauses), 2)
        self.assertTrue(all(p > 0 for p in pauses))
        # худший случай: каждое чтение 30 с (таймаут _post) + паузы — в пределах 5 минут с запасом
        self.assertLess(3 * 30 + sum(pauses) + 3 * 30, 5 * 60)

    def test_permanent_failure_is_not_retried(self):
        get = getter([], fail_on={0: http_error(401)})
        rc, _log, _n = run_main(get)
        self.assertEqual((rc, get.calls), (1, [None]))

    def test_permanent_read_failures_stay_code_one_with_reason_and_code(self):
        for exc, frag in [(http_error(401), "HTTP 401"), (http_error(409), "HTTP 409"),
                          (http_error(404), "HTTP 404"), (II.ReadError("ok=false, код 401", False), "код 401"),
                          (RuntimeError("странное"), "RuntimeError")]:
            with self.subTest(exc=repr(exc)):
                rc, log, notes = run_main(getter([], fail_on={0: exc}))
                self.assertEqual(rc, 1)
                self.assertIn(frag, log)
                self.assertIn("getUpdates", log)
                self.assertEqual(notes[0][1], L.ALARM)

    def test_every_nonzero_exit_prints_a_reason(self):
        two = [mm(1, "помощь"), mm(2, "помощь")]
        def boom_scan(*a, **k):
            raise PermissionError("Reports/base закрыт")
        def boom_parse(*a, **k):
            raise ValueError("сломан разбор")
        scenarios = {
            "нет секретов": lambda: run_main(getter([]), env={}),
            "watchlist": lambda: self._with(II, "read_watchlist", lambda: (_ for _ in ()).throw(OSError("нет файла")),
                                            lambda: run_main(getter([]))),
            "scan_reports": lambda: self._with(II, "scan_reports", boom_scan, lambda: run_main(getter([]))),
            "ответ инвестору не ушёл": lambda: run_main(getter(two), send=lambda t: False),
            "подтверждение": lambda: run_main(getter(two, fail_on={1: OSError("x"), 2: OSError("x"), 3: OSError("x")})),
            "не тот формат": lambda: run_main(getter([{"message": {}}])),
            "result не список": lambda: run_main(lambda off: {"a": 1}),
            "ошибка разбора": lambda: self._with(II, "parse", boom_parse, lambda: run_main(getter(two))),
            "постоянный отказ чтения": lambda: run_main(getter([], fail_on={0: http_error(401)})),
        }
        for name, fn in scenarios.items():
            with self.subTest(name):
                rc, log, notes = fn()
                self.assertNotEqual(rc, 0, name)
                self.assertGreater(len(log.strip()), 20, "журнал пуст: " + name)
                self.assertTrue(any(lv == L.ALARM for _t, lv in notes) or "не обработан" in log, name)

    @staticmethod
    def _with(mod, attr, repl, fn):
        with mock.patch.object(mod, attr, repl):
            return fn()

    def test_exception_in_one_update_still_confirms_the_ones_before(self):
        # раньше: traceback, подтверждения нет -> уже исполненные запросы выполнялись бы заново
        real_parse = II.parse
        def parse(text, *a):
            if "ломает" in text:
                raise ValueError("сломан разбор")
            return real_parse(text, *a)
        get = getter([mm(1, "что с AMZN"), mm(2, "это ломает"), mm(3, "список")])
        launched = []
        with mock.patch.object(II, "parse", parse):
            rc, log, notes = run_main(get, launch=lambda t, k, q: launched.append(t))
        self.assertEqual(rc, 1)
        self.assertEqual(get.calls, [None, 2])                      # 1 подтверждён; 2 и 3 остались
        self.assertEqual(launched, ["AMZN"])
        self.assertIn("ValueError", log)
        self.assertIn("update_id 2", log)

    def test_ack_is_retried_and_double_processing_is_named_if_it_never_passes(self):
        get = getter([mm(1, "помощь")], fail_on={1: OSError("a"), 2: OSError("b")})
        rc, log, _n = run_main(get)
        self.assertEqual((rc, get.calls), (0, [None, 2, 2, 2]))     # третья попытка прошла
        get = getter([mm(1, "помощь")], fail_on={1: OSError("a"), 2: OSError("b"), 3: OSError("c")})
        rc, log, notes = run_main(get)
        self.assertEqual((rc, get.calls), (1, [None, 2, 2, 2]))
        self.assertIn("update_id 1", log)
        self.assertIn("повтор", log)
        self.assertEqual(notes[-1][1], L.ALARM)

    def test_notify_text_is_in_the_log_even_if_technical_channel_is_down(self):
        # «добавь» -> просьба инвестора уходит только в тех. канал; если он не принял — текст остаётся в журнале
        out = _io.StringIO()
        # база отчётов подменена пустой: тест не зависит от того, какие компании лежат в Reports/base
        with mock.patch.dict(os.environ, ENV, clear=True), mock.patch.object(L, "notify", lambda t, lv=L.INFO: False), \
                mock.patch.object(II, "scan_reports", lambda *a, **k: {}), \
                contextlib.redirect_stdout(out):
            II.main(["--once"], now=NOW, get_updates=getter([mm(1, "добавь Palantir")]), send=lambda t: True)
        self.assertIn("добавить компанию: Palantir", out.getvalue())

    def test_secrets_never_reach_log_or_technical_channel(self):
        leak = "%s %s %s %s %s" % (TOKEN, TG_CHAT, "555:techTOKEN", "424242424", "ghs_ghSECRET")
        updates = [mm(1, "что с AMZN"), mm(2, "текст", chat=TG_CHAT.lstrip("-"))]
        scenarios = [
            run_main(getter([], fail_on={0: RuntimeError(leak)})),
            run_main(getter([], fail_on={0: OSError(leak)})),
            run_main(getter([], fail_on={0: II.ReadError(leak, False)})),
            run_main(getter([], fail_on={0: urllib.error.URLError("https://api.telegram.org/bot%s/getUpdates" % TOKEN)})),
            run_main(getter(updates), launch=lambda t, k, q: "gh вернул код 1: " + leak),
            run_main(getter(updates, fail_on={1: RuntimeError(leak), 2: RuntimeError(leak), 3: RuntimeError(leak)})),
            run_main(getter([mm(1, "помощь")]), send=lambda t: False),
        ]
        with mock.patch.object(II, "parse", lambda *a: (_ for _ in ()).throw(RuntimeError(leak))):
            scenarios.append(run_main(getter([mm(1, "помощь")])))
        with mock.patch.object(II, "scan_reports", lambda: (_ for _ in ()).throw(RuntimeError(leak))):
            scenarios.append(run_main(getter([])))
        for i, (rc, log, notes) in enumerate(scenarios):
            blob = log + "\n".join(t for t, _lv in notes)
            for sec in SECRETS:
                self.assertNotIn(sec, blob, "сценарий %d: утёк %r" % (i, sec))
        # сторож не пустой: без очистки утечка в этих сценариях была бы видна
        self.assertTrue(any("***" in log for _rc, log, _n in scenarios))

    def test_numeric_secret_is_scrubbed_alone_but_not_inside_a_longer_number(self):
        scrub = II._make_scrub(ENV)
        self.assertEqual(scrub("чат 424242424 тут"), "чат *** тут")
        self.assertEqual(scrub("чат 1009876543210."), "чат ***.")
        for longer in ("update_id 1424242424", "run 4242424249", "id 14242424249", "19424242427"):
            self.assertEqual(scrub(longer), longer, longer)        # чужое число не портится

    def test_scrub_is_applied_to_the_token_even_when_only_in_url(self):
        scrub = II._make_scrub(ENV)
        self.assertNotIn("1009876543210", scrub("chat id 1009876543210 без минуса"))
        self.assertNotIn("987654", scrub("chat -1009876543210, bot123456789:AAH-secretTOKENvalue_xyz/getUpdates"))
        self.assertNotIn("AAH", scrub("https://api.telegram.org/bot999999:AAAA-bbbb/getUpdates"))


class TestTelegramReader(unittest.TestCase):
    """_telegram_get_updates с подставным L._post: что считается сбоем и какого рода."""

    def get(self, reply, offset=None):
        with mock.patch.object(L, "_post", lambda *a, **k: reply):
            return II._telegram_get_updates(TOKEN)(offset)

    def test_ok_with_empty_list_is_not_an_error(self):
        self.assertEqual(self.get({"ok": True, "result": []}), [])

    def test_ok_without_result_is_named_not_silently_empty(self):
        with self.assertRaises(II.ReadError) as c:
            self.get({"ok": True})
        self.assertTrue(c.exception.transient)

    def test_not_ok_transient_only_for_429_and_5xx(self):
        for code, tr in [(429, True), (500, True), (502, True), (401, False), (409, False), (None, False)]:
            with self.subTest(code=code):
                with self.assertRaises(II.ReadError) as c:
                    self.get({"ok": False, "error_code": code, "description": "d"})
                self.assertEqual(c.exception.transient, tr)
                self.assertIn(str(code), str(c.exception))

    def test_non_object_reply_is_a_named_failure(self):
        with self.assertRaises(II.ReadError):
            self.get([1, 2])

    def test_offset_goes_into_the_request_only_when_given(self):
        seen = []
        def post(url, headers, body, timeout=0):
            seen.append(body)
            return {"ok": True, "result": []}
        with mock.patch.object(L, "_post", post):
            g = II._telegram_get_updates(TOKEN)
            g(None)
            g(77)
        self.assertNotIn("offset", seen[0])
        self.assertEqual(seen[1]["offset"], 77)

    def test_malformed_updates_list_is_refused_before_any_processing(self):
        get = getter([])
        for bad in ([{"message": {}}], ["x"], [{"update_id": "7"}], [{"update_id": True}]):
            with self.subTest(bad=bad):
                sent = []
                rc, log, notes = run_main(lambda off, b=bad: b if off is None else [], send=lambda t: sent.append(t) or True)
                self.assertEqual((rc, sent), (1, []))
                self.assertIn("не разобран", log)
