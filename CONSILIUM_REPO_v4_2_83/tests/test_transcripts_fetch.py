"""tools/transcripts_fetch.py + шаг расшифровок в estimates_snapshot.run + их публикация -- consumer-tests, БЕЗ сети.

Пины проверяют СВОЙСТВА: снимки не теряются при нехватке/сбое шага расшифровок; всего запросов <= лимита; отказ «premium»
останавливает очередь и виден в манифесте; запись append-only (локально и в закрытом хранилище); ключ и токен не
попадают ни в файлы, ни в журнал; текст расшифровки (и текст поставщика) не попадает в журнал; дата звонка -- только из
ответа. Тексты расшифровок в фикстурах ВЫДУМАНЫ (форма ответа как у демо-примера: symbol, quarter, transcript[speaker,
title, content, sentiment]).
"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import estimates_snapshot as E      # noqa: E402
import estimates_publish as P       # noqa: E402
import transcripts_fetch as T       # noqa: E402
import test_estimates_schedule as S  # noqa: E402  (bare-репозиторий вместо consilium-data)

KEY = "TRKEY-5521ab"
TOKEN = "ghp_FAKEtranscripttoken9"
AS_OF = "2026-12-24"                 # первая ночь очереди: срез = первые PER_NIGHT пар
MARK = "ZXQ-FICTIONAL-CALL-TEXT-777"  # выдуманный маркер «текста звонка»: в журнале быть не должен
PMARK = "ZXQ-PROVIDER-WORDS-555"     # выдуманный маркер текста поставщика: тоже не в журнал
SNAP = json.dumps({"symbol": "T", "estimates": [{"date": "2026-12-31", "horizon": "fiscal year",
                                                 "eps_estimate_average": "1.0"}]})
CAL = "symbol,name,reportDate,fiscalDateEnding,estimate,currency\nAAA,A,2030-01-01,2026-11-30,1.1,USD\n"
PREMIUM = json.dumps({"Information": "This is a premium endpoint. %s" % PMARK})
LIMIT = json.dumps({"Information": "Our standard API rate limit is 25 requests per day. %s" % PMARK})
# Выдуманные короткие строки с теми же ПРИЗНАКАМИ, что у сообщений поставщика (не копии):
DAILY_WITH_PLANS = "Fictional notice: the free rate limit is 25 requests per day. See premium plans. %s" % PMARK
FREQ_WITH_PLANS = "Fictional notice: too many requests per minute, slow down. See premium plans. %s" % PMARK
PAID_WITH_PLANS = "Fictional notice: this is a premium endpoint. See premium plans. %s" % PMARK
UNSURE_LIMIT_NO_PERIOD = "Fictional notice: rate limit reached. %s" % PMARK
UNSURE_PLANS_ONLY = "Fictional notice: see premium plans for more. %s" % PMARK
OTHER_INFO = "Fictional notice: service message with nothing special. %s" % PMARK
# Тексты, где признаки ДВУХ причин сразу (выдуманы; тот же состав признаков, что в примерах архитектора) и один без признаков:
PAID_AND_DAILY = "Fictional notice: this endpoint is premium, and a subscription lifts the daily limit. %s" % PMARK
THREE_CAUSES = ("Fictional notice: calls come too often (burst), a subscription lifts the daily cap and opens the premium "
                "feature. %s" % PMARK)
EXTRA_DAY = "Fictional notice: an extra day of maintenance is planned. %s" % PMARK
DAILY_AND_FREQ = "Fictional notice: burst traffic and the daily cap were both hit. %s" % PMARK
PAID_AND_LIMIT = "Fictional notice: this is a premium endpoint and the rate limit applies. %s" % PMARK


def transcript(sym, quarter, **extra):
    d = {"symbol": sym, "quarter": quarter,
         "transcript": [{"speaker": "Fictional Speaker", "title": "CEO", "content": "%s %s" % (MARK, quarter),
                         "sentiment": "0.5"}]}
    d.update(extra)
    return json.dumps(d)


class Net:
    def __init__(self, tr=None, snap=SNAP):
        self.tr, self.snap = tr or {}, snap           # tr: (symbol, quarter) -> текст | Exception | callable
        self.urls, self.sleeps = [], []
        self.t = dt.datetime(2026, 12, 24, 23, 30, 0, tzinfo=dt.timezone.utc)

    def get(self, url):
        self.urls.append(url)
        if "EARNINGS_CALENDAR" in url:
            return CAL
        if "EARNINGS_ESTIMATES" in url:
            return self.snap
        sym = url.split("symbol=")[1].split("&")[0]
        q = url.split("quarter=")[1].split("&")[0]
        v = self.tr.get((sym, q), transcript(sym, q))
        if isinstance(v, Exception):
            raise v
        return v

    def n(self, fn):
        return sum(1 for u in self.urls if "function=%s" % fn in u)

    def deps(self):
        return {"get": self.get, "sleep": self.sleeps.append, "now": lambda: self.t}


def go(net, d, n_tickers=15, max_requests=24, as_of=AS_OF):
    logs = []
    uni = ["S%02d" % i for i in range(n_tickers)]
    with mock.patch.object(E, "load_watchlist", lambda path=None: list(uni)), \
            mock.patch.object(E, "rotation_group", lambda t, d: (list(t), 0)):
        m, code = E.run(as_of, d, None, max_requests, KEY, net.deps(), logs.append)
    return m, code, logs


def all_text(d):
    out = []
    for r, _, fs in os.walk(d):
        for f in fs:
            with open(os.path.join(r, f), encoding="utf-8") as fh:
                out.append(fh.read())
    return "\n".join(out)


def tr_file(d, t, q):
    with open(os.path.join(d, "transcripts", t, q + ".json"), encoding="utf-8") as f:
        return json.load(f)


class TestQueue(unittest.TestCase):
    def test_queue_is_newest_first_from_the_quarter_before_the_run_date_to_2019q3_no_duplicates(self):
        q = T.queue(AS_OF)
        self.assertEqual(q[0], ("MSFT", "2026Q3"))
        self.assertEqual(q[1], ("GOOG", "2026Q3"))
        self.assertEqual(q[-1], ("GOOG", "2019Q3"))
        self.assertEqual(len(q), len(set(q)))
        self.assertEqual(len(q), 2 * 29)
        qs = [p[1] for p in q[::2]]
        self.assertEqual(qs, sorted(qs, reverse=True))                 # от свежих к старым
        self.assertIn(("MSFT", "2026Q1"), q)                           # граница года: Q1 -> предыдущий год Q4
        self.assertLess(q.index(("MSFT", "2026Q1")), q.index(("MSFT", "2025Q4")))
        self.assertEqual({p[0] for p in q}, {"MSFT", "GOOG"})

    def test_newest_quarter_is_computed_from_the_run_date_not_fixed(self):
        cases = {"2026-12-27": (2026, 3), "2026-12-31": (2026, 3), "2027-01-01": (2026, 4), "2027-01-31": (2026, 4),
                 "2027-03-31": (2026, 4), "2027-04-01": (2027, 1), "2027-07-15": (2027, 2), "2027-10-01": (2027, 3)}
        for day, want in cases.items():
            with self.subTest(day=day):
                self.assertEqual(T.newest_quarter(day), want)
        q = T.queue("2027-01-02")
        self.assertEqual(q[0], ("MSFT", "2026Q4"))                      # IV квартал 2026 сам попадает в очередь
        self.assertEqual(q[1], ("GOOG", "2026Q4"))
        self.assertEqual(len(q), 2 * 30)
        self.assertEqual(T.queue("2027-04-02")[0], ("MSFT", "2027Q1"))  # и следующий -- тоже

    def test_nights_walk_the_queue_without_gaps_or_overlaps_and_wrap(self):
        q = T.queue(T.EPOCH.isoformat())
        seen = []
        for k in range(8):
            day = (T.EPOCH + dt.timedelta(days=k)).isoformat()
            seen += T.night_slice(day)
        self.assertEqual(seen[:len(q)], q)                             # подряд, без пропусков и повторов
        self.assertEqual(set(seen), set(q))                            # за круг видна вся очередь
        self.assertEqual(T.night_slice(T.EPOCH.isoformat()), T.night_slice(T.EPOCH.isoformat()))   # детерминировано
        self.assertEqual(len(T.night_slice(AS_OF)), T.PER_NIGHT)

    def test_a_full_circle_requests_every_pair_also_when_a_new_quarter_joins_the_queue_mid_circle(self):
        # Ночи подряд через смену квартала (31.12 -> 01.01 очередь растёт на 2 пары в голове и позиции сдвигаются).
        # Свойство: в любом окне из ceil(len/PER_NIGHT)+1 подряд идущих ночей ПОСЛЕ смены запрошена каждая пара новой очереди,
        # и ни одна пара, существовавшая до смены, не остаётся без запроса дольше круга после смены.
        change = dt.date(2027, 1, 1)
        newq = T.queue(change.isoformat())
        circle = -(-len(newq) // T.PER_NIGHT) + 1
        for shift in range(0, 9):                                     # смена попадает на разные места круга
            start = change + dt.timedelta(days=shift)
            seen = set()
            for k in range(circle):
                seen |= set(T.night_slice((start + dt.timedelta(days=k)).isoformat()))
            with self.subTest(shift=shift):
                self.assertEqual(seen, set(T.queue(start.isoformat())))
        # и через саму границу: окно начинается за 4 ночи ДО смены, пары старой очереди видны не позже круга после смены
        before = set()
        for k in range(-4, circle):
            before |= set(T.night_slice((change + dt.timedelta(days=k)).isoformat()))
        self.assertTrue(set(T.queue("2026-12-31")) <= before)
        self.assertTrue(set(newq) <= before)


class TestBudgetAndSnapshots(unittest.TestCase):
    def test_total_requests_never_exceed_the_limit_and_use_the_remainder(self):
        with tempfile.TemporaryDirectory() as d:
            net = Net()
            m, code, _ = go(net, d, n_tickers=15)
            self.assertEqual(len(net.urls), 24)                        # 1 календарь + 15 снимков + 8 расшифровок
            self.assertEqual(net.n("EARNINGS_ESTIMATES"), 15)
            self.assertEqual(net.n("EARNINGS_CALL_TRANSCRIPT"), 8)
            self.assertEqual(m["requests_made"], 24)
            self.assertEqual(len(m["transcripts"]["saved"]), 8)
            self.assertEqual(len(net.sleeps), 23)                      # пауза перед каждым запросом, кроме первого

    def test_snapshots_are_not_lost_when_the_limit_leaves_no_room_for_transcripts(self):
        with tempfile.TemporaryDirectory() as d:
            net = Net()
            m, code, _ = go(net, d, n_tickers=30)                      # 30 > 23: всё место занято снимками
            self.assertEqual(net.n("EARNINGS_CALL_TRANSCRIPT"), 0)
            self.assertEqual(len(m["snapshots"]), 23)                  # все влезшие в лимит снимки на месте
            self.assertEqual(len(net.urls), 24)
            self.assertIn("refusal", m["transcripts"])                 # именованно, а не молча
            self.assertFalse(os.path.exists(os.path.join(d, "transcripts")))

    def test_fewer_requests_left_than_a_slice_asks_only_for_the_head_and_names_the_rest(self):
        with tempfile.TemporaryDirectory() as d:
            net = Net()
            m, _, _ = go(net, d, n_tickers=20)                         # остаток 3
            self.assertEqual(net.n("EARNINGS_CALL_TRANSCRIPT"), 3)
            self.assertEqual(len(m["transcripts"]["not_requested"]), T.PER_NIGHT - 3)
            self.assertEqual(len(net.urls), 24)

    def test_a_crash_in_the_transcript_step_costs_no_snapshot_and_still_writes_the_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(T, "fetch_transcripts", side_effect=RuntimeError("boom %s" % KEY)):
                m, code, logs = go(Net(), d, n_tickers=5)
            self.assertEqual(code, 0)
            self.assertEqual(len(m["snapshots"]), 5)
            day = os.path.join(d, AS_OF)
            self.assertIn("MANIFEST.json", os.listdir(day))
            self.assertEqual(sorted(f for f in os.listdir(day) if f.startswith("S")), ["S%02d.json" % i for i in range(5)])
            self.assertEqual(m["transcripts"]["refusal"], "сбой шага расшифровок")
            self.assertNotIn(KEY, all_text(d) + "\n".join(logs))

    def test_explicit_tickers_run_does_not_touch_the_transcript_queue(self):
        with tempfile.TemporaryDirectory() as d:
            net = Net()
            logs = []
            m, _ = E.run(AS_OF, d, ["AAA"], 24, KEY, net.deps(), logs.append)
            self.assertEqual(net.n("EARNINGS_CALL_TRANSCRIPT"), 0)
            self.assertNotIn("transcripts", m)

    def test_exit_code_depends_on_snapshots_only(self):
        with tempfile.TemporaryDirectory() as d:
            m, code, _ = go(Net(snap=json.dumps({"Information": "x"})), d, n_tickers=3)
            self.assertEqual(code, 4)                                  # снимков нет -> 4, хотя расшифровки сохранены
            self.assertTrue(m["transcripts"]["saved"])


class TestRefusals(unittest.TestCase):
    def test_paid_section_stops_the_queue_and_is_visible_in_the_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            sl = T.night_slice(AS_OF)
            net = Net(tr={sl[2]: PREMIUM})
            m, _, logs = go(net, d, n_tickers=15)
            self.assertEqual(net.n("EARNINGS_CALL_TRANSCRIPT"), 3)     # 2 сохранены, третий -- premium, дальше нет
            tm = m["transcripts"]
            self.assertEqual(tm["stopped"], T.STOP_PAID)
            self.assertEqual(len(tm["saved"]), 2)
            self.assertEqual(tm["refusals"][0]["refusal"], "поставщик: платный раздел")
            self.assertIn(PMARK, tm["refusals"][0]["provider_text"])   # текст поставщика -- в манифесте (закрытое хранилище)
            self.assertEqual(len(tm["not_requested"]), T.PER_NIGHT - 3)

    def test_rate_limit_also_stops_and_is_named(self):
        with tempfile.TemporaryDirectory() as d:
            sl = T.night_slice(AS_OF)
            net = Net(tr={sl[0]: LIMIT})
            m, _, _ = go(net, d, n_tickers=15)
            self.assertEqual(net.n("EARNINGS_CALL_TRANSCRIPT"), 1)
            self.assertEqual(m["transcripts"]["stopped"], T.STOP_DAILY)
            self.assertEqual(m["transcripts"]["saved"], [])

    def test_the_reason_is_told_apart_by_text_signs_limit_is_checked_before_the_word_premium(self):
        cases = [(DAILY_WITH_PLANS, T.STOP_DAILY, T.STOP_DAILY),   # лимит + приглашение на premium plans -- ЛИМИТ
                 (FREQ_WITH_PLANS, T.STOP_FREQ, T.STOP_FREQ),
                 (PAID_WITH_PLANS, T.STOP_PAID, T.STOP_PAID),
                 (OTHER_INFO, T.STOP_INFO, T.STOP_INFO)]
        for text, want, detail in cases:
            for field in ("Information", "Note"):
                with self.subTest(want=want, field=field):
                    with tempfile.TemporaryDirectory() as d:
                        sl = T.night_slice(AS_OF)
                        m, _, logs = go(Net(tr={sl[0]: json.dumps({field: text})}), d, n_tickers=15)
                        tm = m["transcripts"]
                        self.assertEqual(tm["stopped"], want)
                        self.assertEqual(tm["refusals"][0]["refusal"], "поставщик: %s" % detail)
                        self.assertIn(PMARK, tm["refusals"][0]["provider_text"])      # текст поставщика -- в манифесте
                        tl = [l for l in logs if l.startswith("%s %s:" % sl[0])]
                        self.assertEqual(tl, ["%s %s: отказ: %s" % (sl[0][0], sl[0][1], detail)])   # в журнале только имя
                        self.assertNotIn(PMARK, "\n".join(logs))

    def refuse_with(self, text, field="Information"):
        with tempfile.TemporaryDirectory() as d:
            sl = T.night_slice(AS_OF)
            m, _, logs = go(Net(tr={sl[0]: json.dumps({field: text})}), d, n_tickers=15)
            return m["transcripts"], [l for l in logs if l.startswith("%s %s:" % sl[0])]

    def assertUnsure(self, text, groups):
        for field in ("Information", "Note"):
            with self.subTest(field=field):
                tm, tl = self.refuse_with(text, field)
                self.assertEqual(tm["stopped"], T.STOP_UNSURE)
                self.assertEqual(tm["refusals"][0]["refusal"], "поставщик: %s: %s" % (T.STOP_UNSURE, groups))
                self.assertIn(PMARK, tm["refusals"][0]["provider_text"])
                self.assertEqual(tl[0].split(": отказ: ", 1)[1], "%s: %s" % (T.STOP_UNSURE, groups))
                self.assertNotIn(PMARK, "\n".join(tl))

    def test_a_paid_section_and_a_daily_limit_in_one_text_are_not_told_apart_and_the_journal_names_both_groups(self):
        self.assertUnsure(PAID_AND_DAILY, "дневной лимит + платный раздел")

    def test_signs_of_three_causes_in_one_text_are_not_told_apart_and_the_journal_names_all_groups(self):
        self.assertUnsure(THREE_CAUSES, "дневной лимит + частые запросы + платный раздел")

    def test_a_daily_limit_and_frequency_in_one_text_are_not_told_apart(self):
        self.assertUnsure(DAILY_AND_FREQ, "дневной лимит + частые запросы")

    def test_a_paid_section_and_a_limit_of_any_kind_are_not_told_apart(self):
        self.assertUnsure(PAID_AND_LIMIT, "платный раздел + общий признак лимита")

    def test_a_limit_without_a_period_and_the_bare_word_premium_are_not_told_apart(self):
        self.assertUnsure(UNSURE_LIMIT_NO_PERIOD, "общий признак лимита")
        self.assertUnsure(UNSURE_PLANS_ONLY, "слово premium")

    def test_signs_are_whole_words_a_day_inside_extra_day_is_not_a_daily_limit(self):
        for field in ("Information", "Note"):
            tm, _ = self.refuse_with(EXTRA_DAY, field)
            self.assertEqual(tm["stopped"], T.STOP_INFO)
            self.assertEqual(tm["refusals"][0]["refusal"], "поставщик: %s" % T.STOP_INFO)
        self.assertEqual(T.refusal_groups("an extra day of maintenance"), [])
        self.assertEqual(T.refusal_groups("25 requests a day, plural api calls too"), ["дневной лимит", "общий признак лимита"])

    def test_too_frequent_requests_are_a_separate_named_reason(self):
        tm, tl = self.refuse_with("Fictional notice: too many requests, slow down. %s" % PMARK)
        self.assertEqual(tm["stopped"], T.STOP_FREQ)
        self.assertEqual(tl, ["%s %s: отказ: %s" % (T.night_slice(AS_OF)[0] + (T.STOP_FREQ,))])

    def test_the_log_line_of_a_stop_carries_only_the_reason_name_and_groups_never_provider_text(self):
        for text in (DAILY_WITH_PLANS, PAID_AND_DAILY, EXTRA_DAY):
            tm, tl = self.refuse_with(text)
            self.assertEqual(len(tl), 1)
            self.assertNotIn(PMARK, tl[0])
            self.assertNotIn("Fictional", tl[0])
            self.assertEqual(tl[0].split(": отказ: ", 1)[1].split(":")[0], tm["stopped"])

    def test_a_quarter_without_a_call_yet_is_a_named_refusal_and_does_not_stop_the_step(self):
        # IV квартал 2026 уже в очереди (с 01.01.2027), звонка по нему ещё нет: берём первую ночь, где пара в срезе
        first_night_with_q4 = [dt.date(2027, 1, 1) + dt.timedelta(days=k) for k in range(12)]
        pair = next(p for dd in first_night_with_q4 for p in T.night_slice(dd.isoformat()) if p[1] == "2026Q4")
        d_with = next(dd for dd in first_night_with_q4 if pair in T.night_slice(dd.isoformat()))
        for bad in (json.dumps({"Error Message": "Invalid inputs. %s" % PMARK}),
                    json.dumps({"symbol": pair[0], "quarter": pair[1], "transcript": []})):
            with self.subTest(bad=bad[:20]):
                with tempfile.TemporaryDirectory() as d:
                    t = dt.datetime(d_with.year, d_with.month, d_with.day, 23, 30, tzinfo=dt.timezone.utc)
                    net = Net(tr={pair: bad})
                    net.t = t
                    m, _, logs = go(net, d, n_tickers=15, as_of=d_with.isoformat())
                    tm = m["transcripts"]
                    self.assertIsNone(tm["stopped"])
                    self.assertEqual(len(tm["refusals"]), 1)
                    self.assertEqual((tm["refusals"][0]["ticker"], tm["refusals"][0]["quarter"]), pair)
                    self.assertEqual(len(tm["saved"]), T.PER_NIGHT - 1)   # остальные пары среза запрошены и сохранены
                    self.assertEqual(tm["newest_quarter"], "2026Q4")

    def test_empty_transcript_and_unknown_quarter_are_named_refusals_nothing_is_written_and_queue_goes_on(self):
        with tempfile.TemporaryDirectory() as d:
            sl = T.night_slice(AS_OF)
            net = Net(tr={sl[0]: json.dumps({"symbol": sl[0][0], "quarter": sl[0][1], "transcript": []}),
                          sl[1]: json.dumps({"Error Message": "Invalid inputs. %s" % PMARK})})
            m, _, _ = go(net, d, n_tickers=15)
            tm = m["transcripts"]
            self.assertEqual(len(tm["saved"]), T.PER_NIGHT - 2)
            self.assertIsNone(tm["stopped"])
            self.assertEqual(len(tm["refusals"]), 2)
            self.assertTrue(tm["refusals"][0]["refusal"].startswith("пустая расшифровка"))
            self.assertTrue(tm["refusals"][1]["refusal"].startswith("поставщик вернул Error Message"))
            self.assertFalse(os.path.exists(os.path.join(d, "transcripts", sl[0][0], sl[0][1] + ".json")))
            self.assertFalse(os.path.exists(os.path.join(d, "transcripts", sl[1][0], sl[1][1] + ".json")))

    def test_network_error_on_one_pair_is_named_and_does_not_stop_the_rest_and_key_is_scrubbed(self):
        with tempfile.TemporaryDirectory() as d:
            sl = T.night_slice(AS_OF)
            net = Net(tr={sl[0]: OSError("conn reset ...apikey=%s" % KEY)})
            m, _, logs = go(net, d, n_tickers=15)
            self.assertEqual(m["transcripts"]["refusals"][0]["refusal"], "ошибка сети")
            self.assertEqual(len(m["transcripts"]["saved"]), T.PER_NIGHT - 1)
            self.assertNotIn(KEY, all_text(d) + "\n".join(logs))

    def test_garbage_and_wrong_symbol_are_refusals_not_snapshots(self):
        for bad in ("<html>not json</html>", "[1,2]", transcript("OTHR", "2026Q3")):
            with self.subTest(bad=bad[:12]):
                with tempfile.TemporaryDirectory() as d:
                    sl = T.night_slice(AS_OF)
                    m, _, _ = go(Net(tr={sl[0]: bad}), d, n_tickers=15)
                    self.assertEqual(len(m["transcripts"]["refusals"]), 1)
                    self.assertEqual(len(m["transcripts"]["saved"]), T.PER_NIGHT - 1)


class TestRecord(unittest.TestCase):
    def test_file_has_requested_quarter_raw_sha_fetched_at_and_no_invented_call_date(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            m, _, _ = go(Net(), d)
            t, q = T.night_slice(AS_OF)[0]
            rec = tr_file(d, t, q)
            raw = transcript(t, q)
            self.assertEqual(rec["raw"], raw)
            self.assertEqual(rec["sha256"], hashlib.sha256(raw.encode()).hexdigest())
            self.assertEqual(rec["requested_quarter"], q)
            self.assertEqual(rec["fetched_at_utc"], "2026-12-24T23:30:00Z")
            self.assertIn("apikey=REDACTED", rec["source_url"])
            self.assertIsNone(rec["call_date"])                        # в ответе даты нет -> не выдумываем
            self.assertEqual(rec["call_date_refusal"], "дата звонка не указана")

    def test_call_date_is_taken_only_from_the_response_and_must_be_a_valid_date(self):
        with tempfile.TemporaryDirectory() as d:
            sl = T.night_slice(AS_OF)
            net = Net(tr={sl[0]: transcript(*sl[0], date="2026-10-29"),
                          sl[1]: transcript(*sl[1], date="soon")})
            go(net, d)
            self.assertEqual(tr_file(d, *sl[0])["call_date"], "2026-10-29")
            self.assertIsNone(tr_file(d, *sl[0])["call_date_refusal"])
            self.assertIsNone(tr_file(d, *sl[1])["call_date"])
            self.assertEqual(tr_file(d, *sl[1])["call_date_refusal"], "дата звонка не указана")

    def test_requested_quarter_is_kept_even_when_the_response_names_another(self):
        with tempfile.TemporaryDirectory() as d:
            t, q = T.night_slice(AS_OF)[0]
            go(Net(tr={(t, q): transcript(t, "2099Q1")}), d)
            rec = tr_file(d, t, q)
            self.assertEqual(rec["requested_quarter"], q)
            self.assertEqual(rec["response_quarter"], "2099Q1")        # расхождение видно, ничего не «исправлено»


class TestAppendOnlyLocal(unittest.TestCase):
    def test_an_existing_transcript_file_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            t, q = T.night_slice(AS_OF)[0]
            os.makedirs(os.path.join(d, "transcripts", t))
            p = os.path.join(d, "transcripts", t, q + ".json")
            with open(p, "w", encoding="utf-8") as f:
                f.write("OLD")
            go(Net(), d)
            with open(p, encoding="utf-8") as f:
                self.assertEqual(f.read(), "OLD")
            self.assertTrue(os.path.exists(os.path.join(d, "transcripts", t, q + "__2.json")))


class TestHygiene(unittest.TestCase):
    def test_key_echoed_by_the_provider_is_scrubbed_from_files_and_log(self):
        with tempfile.TemporaryDirectory() as d:
            sl = T.night_slice(AS_OF)
            echo = json.dumps({"symbol": sl[0][0], "quarter": sl[0][1], "note": "apikey=%s" % KEY,
                               "transcript": [{"content": "x"}]})
            err = json.dumps({"Error Message": "bad apikey=%s" % KEY})
            m, _, logs = go(Net(tr={sl[0]: echo, sl[1]: err}), d)
            self.assertNotIn(KEY, all_text(d) + "\n".join(logs))
            self.assertTrue(tr_file(d, *sl[0])["raw_redacted"])

    def test_the_run_log_has_only_ticker_quarter_and_saved_or_refusal_no_text_no_provider_words(self):
        with tempfile.TemporaryDirectory() as d:
            sl = T.night_slice(AS_OF)
            net = Net(tr={sl[1]: json.dumps({"Error Message": "Invalid. %s" % PMARK}), sl[2]: PREMIUM})
            _, _, logs = go(net, d)
            joined = "\n".join(logs)
            self.assertNotIn(MARK, joined)                             # ни текста звонка
            self.assertNotIn(PMARK, joined)                            # ни слов поставщика
            self.assertNotIn("apikey", "\n".join(l for l in logs if "расшифровк" in l or " 20" in l and "Q" in l))
            tl = [l for l in logs if "Q" in l and l.split()[0] in ("MSFT", "GOOG")]
            self.assertEqual(len(tl), 3)
            self.assertEqual(tl[0], "%s %s: сохранено" % sl[0])
            self.assertTrue(tl[1].startswith("%s %s: отказ: " % sl[1]))
            self.assertEqual(tl[2], "%s %s: отказ: платный раздел" % sl[2])
            self.assertIn(MARK, all_text(d))                           # контроль: текст ЕСТЬ в файлах, значит проверка не пуста


class TestPublish(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        self.remote = S.seed_remote(self.tmp)
        old = P.DATA_URL
        P.DATA_URL = self.remote
        self.addCleanup(setattr, P, "DATA_URL", old)
        self.out = os.path.join(self.tmp, "out")
        os.makedirs(self.out)

    def put(self, rel, text):
        p = os.path.join(self.out, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)

    def pub(self, day="2026-12-24"):
        logs = []
        rc = P.publish(day, self.out, "AVKEY-pub-1", TOKEN, out=logs.append)
        return rc, "\n".join(logs)

    def head(self):
        return subprocess.run(["git", "--git-dir", self.remote, "rev-parse", "main"], capture_output=True, text=True).stdout

    def test_transcripts_land_in_the_same_commit_as_the_snapshot_day(self):
        self.put("2026-12-24/MANIFEST.json", "{}")
        self.put("transcripts/MSFT/2026Q3.json", '{"requested_quarter": "2026Q3"}')
        self.put("transcripts/GOOG/2026Q3.json", "{}")
        base = len(subprocess.run(["git", "--git-dir", self.remote, "rev-list", "main"], capture_output=True, text=True).stdout.split())
        rc, _ = self.pub()
        self.assertEqual(rc, 0)
        self.assertEqual(S.remote_files(self.remote), ["README.md", "estimates_snapshots/2026-12-24/MANIFEST.json",
                                                       "transcripts/GOOG/2026Q3.json", "transcripts/MSFT/2026Q3.json"])
        n = len(subprocess.run(["git", "--git-dir", self.remote, "rev-list", "main"], capture_output=True, text=True).stdout.split())
        self.assertEqual(n, base + 1)                                  # один коммит на день и расшифровки

    def test_an_existing_transcript_in_the_closed_repo_is_never_overwritten_and_new_ones_are_added(self):
        self.put("2026-12-24/MANIFEST.json", "{}")
        self.put("transcripts/MSFT/2026Q3.json", '{"v": 1}')
        self.assertEqual(self.pub()[0], 0)
        os.remove(os.path.join(self.out, "transcripts/MSFT/2026Q3.json"))
        self.put("2026-12-25/MANIFEST.json", "{}")
        self.put("transcripts/MSFT/2026Q3.json", '{"v": 2}')            # та же пара повторно: другой ответ
        self.put("transcripts/MSFT/2026Q2.json", '{"v": 3}')
        self.assertEqual(self.pub("2026-12-25")[0], 0)
        self.assertEqual(S.remote_show(self.remote, "transcripts/MSFT/2026Q3.json"), '{"v": 1}')
        self.assertEqual(S.remote_show(self.remote, "transcripts/MSFT/2026Q2.json"), '{"v": 3}')

    def test_key_or_token_in_a_transcript_file_blocks_everything_and_is_not_echoed(self):
        for secret in ("AVKEY-pub-1", TOKEN):
            with self.subTest(secret=secret[:6]):
                self.setUp()
                self.put("2026-12-24/MANIFEST.json", "{}")
                self.put("transcripts/MSFT/2026Q3.json", '{"raw": "x %s y"}' % secret)
                before = self.head()
                rc, log = self.pub()
                self.assertEqual(rc, 1)
                self.assertIn("ничего не публикуется", log)
                self.assertNotIn(secret, log)
                self.assertEqual(before, self.head())                  # и снимки дня тоже не ушли

    def test_apikey_not_redacted_in_a_transcript_file_blocks(self):
        self.put("2026-12-24/MANIFEST.json", "{}")
        self.put("transcripts/GOOG/2026Q3.json", '{"source_url": "https://x/query?apikey=abc"}')
        self.assertEqual(self.pub()[0], 1)

    def test_a_stray_non_json_or_loose_file_in_the_transcripts_dir_blocks(self):
        for rel in ("transcripts/MSFT/2026Q3.txt", "transcripts/loose.json"):
            with self.subTest(rel=rel):
                self.setUp()
                self.put("2026-12-24/MANIFEST.json", "{}")
                self.put(rel, "{}")
                self.assertEqual(self.pub()[0], 1)

    def test_a_day_without_transcripts_publishes_exactly_as_before(self):
        self.put("2026-12-24/MANIFEST.json", "{}")
        self.assertEqual(self.pub()[0], 0)
        self.assertEqual(S.remote_files(self.remote), ["README.md", "estimates_snapshots/2026-12-24/MANIFEST.json"])


if __name__ == "__main__":
    unittest.main()
