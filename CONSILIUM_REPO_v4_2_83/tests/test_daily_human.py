"""Consumer-tests for the human-readable top of the daily report (issue #144).

Properties pinned (not shapes): the streak counts a week only when EVERY condition holds; an
undeterminable condition is a named refusal and never a count; a Saturday still inside its slots is
neither counted nor a miss; numbers in the day's events come from PANEL_LOG / the card, with named
refusals instead of defaults; the verdict/Telegram level follow real alarms and operator PRs; the
technical sections survive below the line. gh/git are in-process fakes; files live in a tmp dir.
"""
import contextlib
import datetime as dt
import io
import os
import sys
import tempfile
import types
import unittest

sys.dont_write_bytecode = True
TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools")
sys.path.insert(0, TOOLS)

import autocommit        # noqa: E402
import daily_report as R  # noqa: E402
import llm_clients as L  # noqa: E402
import schedule_guard as G  # noqa: E402

UTC = dt.timezone.utc
REAL_MANUAL = getattr(R, "REAL_manual_runs_line", R.manual_runs_line)  # other test modules stub the public name
SAT = dt.date(2026, 10, 31)
HDR = ("week_end,eri_value,eri_vote,expectations_source,vix,vix_50dma,vix_vote,vix3m,vol_stress,rsp_spy,"
       "rsp_spy_50dma,participation_vote,hy_oas,hy_oas_20d_ago,credit_vote,cnn_fg,greed_tag,n_valid,R,regime,"
       "size_multiplier,notes\n")


def row(d, regime="MIXED", size="0.75"):
    return f"{d},NA,NA,NA,19,16,-1,20,FALSE,0.28,0.28,1,3,3,-1,NA,,3,-0.33,{regime},{size},auto\n"


def card(b="95.4"):
    return f"**Покрытие (Б), применимое: 660/692 = {b}%** — заполнено\n"


class Fake:
    """Sources with every condition healthy unless a test breaks one: name -> (value, reason)."""
    def __init__(self, **over):
        self.o = over

    def _get(self, name, s):
        v = self.o.get(name, (True, ""))
        return v(s) if callable(v) else v
    panel_row = lambda self, s: self._get("panel_row", s)
    card_exists = lambda self, s: self._get("card_exists", s)
    card_b = lambda self, s: self._get("card_b", s)
    schedule_publish = lambda self, s: self._get("schedule_publish", s)
    validator = lambda self, s: self._get("validator", s)


def put(path, text, mode="w"):
    with open(path, mode, encoding="utf-8") as f:
        f.write(text)


def at(y, m, d, h=9):
    return dt.datetime(y, m, d, h, 0, tzinfo=UTC)


class Base(unittest.TestCase):
    def patch(self, obj, name, val):
        old = getattr(obj, name)
        setattr(obj, name, val)
        self.addCleanup(setattr, obj, name, old)

    def tmp(self):
        old = os.getcwd()
        d = tempfile.mkdtemp()
        os.chdir(d)
        self.addCleanup(os.chdir, old)
        return d


class TestStreak(Base):
    NOW = at(2026, 11, 1)          # Sunday 09:00 UTC: Saturday 10-31 is closed (slots end 08:00)

    def test_all_conditions_healthy_counts_the_week(self):
        r = R.weeks_streak(self.NOW, Fake())
        self.assertEqual((r["n"], r["last"]), (1, SAT))
        self.assertIn("Авто-недели подряд: 1 из 4 (последняя засчитанная — сб 31.10; следующая — сб 07.11)", R.weeks_line(r))

    def test_each_single_broken_condition_means_not_counted(self):
        for cond in ("panel_row", "card_exists", "card_b", "schedule_publish", "validator"):
            with self.subTest(cond=cond):
                r = R.weeks_streak(self.NOW, Fake(**{cond: (False, f"нет {cond}")}))
                self.assertEqual(r["n"], 0)
                self.assertIn(f"нет {cond}", R.weeks_line(r))

    def test_undeterminable_is_named_and_not_counted(self):
        r = R.weeks_streak(self.NOW, Fake(validator=(None, "gh не ответил")))
        self.assertEqual(r["n"], 0)
        self.assertIn("не определено: gh не ответил", R.weeks_line(r))

    def test_saturday_before_sunday_0800_is_pending_not_a_miss_and_not_counted(self):
        r = R.weeks_streak(at(2026, 10, 31, 18), Fake(panel_row=(False, "ещё нет строки")))
        self.assertEqual((r["n"], r["pending"], r["broken"], r["unknown"]), (0, SAT, None, None))
        self.assertIn("следующая — сб 31.10", R.weeks_line(r))

    def test_a_gap_resets_the_streak_going_backwards(self):
        # 11-14 and 11-07 fine, 10-31 missing a card: streak counts only back to the gap
        bad = {"card_exists": lambda s: (s != SAT, "нет карточки")}
        r = R.weeks_streak(at(2026, 11, 15), Fake(**bad))
        self.assertEqual((r["n"], r["last"]), (2, dt.date(2026, 11, 14)))

    def test_weeks_before_the_first_possible_saturday_do_not_exist(self):
        r = R.weeks_streak(at(2026, 10, 30), Fake())
        self.assertEqual(r["n"], 0)

    def test_sources_coverage_threshold_is_95_and_unparsable_card_is_unknown(self):
        d = self.tmp()
        os.makedirs("Reports/floor1")
        src = R.Sources(d)
        for b, want in (("95.0", True), ("94.9", False)):
            put("Reports/floor1/FLOOR1_2026-10-31.md", card(b), "w")
            self.assertEqual(src.card_b(SAT)[0], want, b)
        put("Reports/floor1/FLOOR1_2026-10-31.md", "пусто", "w")
        self.assertIsNone(src.card_b(SAT)[0])

    def test_sources_panel_row_needs_the_exact_week(self):
        d = self.tmp()
        os.makedirs("journal")
        put("journal/PANEL_LOG.csv", HDR + row("2026-10-24"), "w")
        src = R.Sources(d)
        self.assertFalse(src.panel_row(SAT)[0])
        put("journal/PANEL_LOG.csv", row("2026-10-31"), "a")
        self.assertTrue(R.Sources(d).panel_row(SAT)[0])

    def _gh(self, wf_runs, jobs=None, per_page_cap=None, lie_total=None, broken=None):
        """In-process `gh`: `gh api .../workflows/<wf>/runs?created=lo..hi&page=N` honours date range and paging
        (like GitHub); `gh run view <id> --json jobs` -> jobs(id). wf_runs: {wf: [run dicts in API shape]}."""
        calls = []

        def fake(*a):
            calls.append(a)
            if broken:
                return None, broken
            if a[1] == "run":
                return jobs(int(a[3])), None
            wf = a[2].split("/")[-2]
            kw = {x.split("=")[0]: x.split("=", 1)[1] for x in a if "=" in x and not x.startswith("repos")}
            lo, hi = kw["created"].split("..")
            sel = [r for r in wf_runs.get(wf, []) if not isinstance(r, dict) or not isinstance(r.get("created_at"), str) or len(r["created_at"]) != 20
                   or lo <= r["created_at"] <= hi]   # a broken record is still delivered by the "server"
            n = min(int(kw["per_page"]), per_page_cap or 10 ** 9)
            pg = int(kw["page"])
            return {"total_count": lie_total if lie_total is not None else len(sel),
                    "workflow_runs": sel[(pg - 1) * n:pg * n]}, None
        self.patch(R, "_gh_json", fake)
        return calls

    @staticmethod
    def _run(i, event, created, conclusion="success"):
        return {"id": i, "event": event, "conclusion": conclusion, "created_at": created}

    def _src_pub(self, runs):
        self._gh({"panel_weekly.yml": runs})
        return R.Sources(".")

    def test_workflow_dispatch_in_the_window_disqualifies_even_with_a_green_schedule_run(self):
        ok = self._run(1, "schedule", "2026-10-31T10:51:32Z")
        man = self._run(2, "workflow_dispatch", "2026-10-31T09:00:00Z")
        self.assertTrue(self._src_pub([ok]).schedule_publish(SAT)[0])
        self.assertFalse(self._src_pub([ok, man]).schedule_publish(SAT)[0])
        self.assertFalse(self._src_pub([dict(ok, event="workflow_dispatch")]).schedule_publish(SAT)[0])
        self.assertFalse(self._src_pub([dict(ok, conclusion="failure")]).schedule_publish(SAT)[0])

    def _validator_world(self, steps):
        """daily-report runs of 2026-10-31 (ids 1..3) + a flood of newer runs; steps: id -> validator conclusion."""
        runs = [self._run(1, "schedule", "2026-10-31T07:48:36Z"),
                self._run(2, "workflow_dispatch", "2026-10-31T15:45:29Z"),
                self._run(3, "workflow_dispatch", "2026-10-31T17:00:41Z")]
        jobs = lambda i: {"jobs": [{"steps": [{"name": "Валидатор данных на main", "conclusion": steps[i]}]}]}
        return runs, jobs

    def test_validator_step_red_wins_over_green_and_missing_is_unknown(self):
        for per_run, want in (({1: "success", 2: "skipped", 3: "skipped"}, True),
                              ({1: "success", 2: "failure", 3: "skipped"}, False),
                              ({1: "skipped", 2: "skipped", 3: "skipped"}, None)):
            runs, jobs = self._validator_world(per_run)
            self._gh({"daily_report.yml": runs}, jobs=jobs)
            self.assertEqual(R.Sources(".").validator(SAT)[0], want, per_run)

    def test_validator_of_the_publishing_run_counts_whatever_its_event_and_order(self):
        # 2026-12-12 regression: only LATE schedule slots (validator skipped) were looked at; the publishing run
        # came from the clock (workflow_dispatch) with validator=success and was ignored -> "не выполнен/не найден".
        steps = {1: "skipped", 2: "success", 3: "skipped"}   # «уже опубликовано» later in the day
        runs, jobs = self._validator_world(steps)
        late, pub, after = runs
        for order in ([late, pub, after], [after, pub, late], [late, after, pub]):
            self._gh({"daily_report.yml": order}, jobs=jobs)
            self.assertTrue(R.Sources(".").validator(SAT)[0], [r["id"] for r in order])
        self._gh({"daily_report.yml": [late, after]}, jobs=jobs)
        self.assertIsNone(R.Sources(".").validator(SAT)[0])            # nobody ran it: still a refusal, not a pass
        steps[2], steps[3] = "failure", "success"
        self._gh({"daily_report.yml": [late, pub, after]}, jobs=jobs)
        self.assertFalse(R.Sources(".").validator(SAT)[0])             # red of the publishing run is not erased

    # --- #935: runs are asked for by DATE, not "the last 100" -------------------------------------------------
    def test_saturday_older_than_the_last_100_runs_with_green_validator_is_counted(self):
        runs, jobs = self._validator_world({1: "skipped", 2: "success", 3: "skipped"})
        flood = [self._run(1000 + i, "workflow_dispatch", f"2026-12-{1 + i // 7:02d}T{10 + i % 7:02d}:00:00Z")
                 for i in range(150)]                                  # 150 newer runs push 10-31 out of any top-100
        calls = self._gh({"daily_report.yml": flood + runs}, jobs=jobs)
        self.assertTrue(R.Sources(".").validator(SAT)[0])
        self.assertIn("created=2026-10-31T00:00:00Z..2026-10-31T23:59:59Z", calls[0])   # asked for the DATE

    def test_runs_of_other_days_are_not_taken_for_the_saturdays(self):
        runs, jobs = self._validator_world({1: "success", 2: "success", 3: "success"})
        other = [dict(r, created_at=r["created_at"].replace("10-31", "11-01")) for r in runs]
        self._gh({"daily_report.yml": other}, jobs=jobs)
        ok, why = R.Sources(".").validator(SAT)
        self.assertIsNone(ok)
        self.assertIn("нет прогона daily-report за 2026-10-31", why)

    def test_a_day_that_needs_several_pages_is_read_in_full(self):
        steps = {i: "skipped" for i in range(1, 6)}
        steps[5] = "failure"                                           # the red step sits on the LAST page
        runs = [self._run(i, "workflow_dispatch", f"2026-10-31T0{i}:00:00Z") for i in range(1, 6)]
        jobs = lambda i: {"jobs": [{"steps": [{"name": "Валидатор данных на main", "conclusion": steps[i]}]}]}
        self._gh({"daily_report.yml": runs}, jobs=jobs, per_page_cap=2)
        self.assertIs(R.Sources(".").validator(SAT)[0], False)         # False, not merely falsy (None = unknown)

    def test_incomplete_listing_is_a_named_refusal_not_no_runs(self):
        runs, jobs = self._validator_world({1: "success", 2: "success", 3: "success"})
        # (a) total_count says more than is ever delivered (page comes back empty early)
        self._gh({"daily_report.yml": runs}, jobs=jobs, lie_total=7)
        ok, why = R.Sources(".").validator(SAT)
        self.assertIsNone(ok)
        self.assertIn("получено 3 из 7", why)
        self.assertNotIn("прочитано", why)       # stopped on the empty page, did not keep paging to the limit
        self.assertNotIn("нет прогона", why)
        # (b) more pages than the reader will take
        many = [self._run(i, "workflow_dispatch", "2026-10-31T00:00:00Z") for i in range(1, 12)]
        self._gh({"daily_report.yml": many}, jobs=jobs, per_page_cap=1)
        ok, why = R.Sources(".").validator(SAT)
        self.assertIsNone(ok)
        self.assertIn("прочитано", why)
        # (c) beyond GitHub's search ceiling the total itself is untrustworthy
        self._gh({"daily_report.yml": runs}, jobs=jobs, lie_total=R.RUNS_SEARCH_CAP + 1)
        ok, why = R.Sources(".").validator(SAT)
        self.assertIsNone(ok)
        self.assertIn("потолка поиска", why)
        # same for the panel-weekly side
        self._gh({"panel_weekly.yml": [self._run(1, "schedule", "2026-10-31T10:51:32Z")]}, lie_total=3)
        ok, why = R.Sources(".").schedule_publish(SAT)
        self.assertIsNone(ok)
        self.assertIn("неполная", why)

    def test_gh_refusal_and_non_run_payload_are_named_reasons(self):
        self._gh({}, broken="gh api не вернул JSON")
        ok, why = R.Sources(".").validator(SAT)
        self.assertIsNone(ok)
        self.assertIn("не вернул JSON", why)
        self.patch(R, "_gh_json", lambda *a: ({"message": "API rate limit exceeded"}, None))
        ok, why = R.Sources(".").schedule_publish(SAT)
        self.assertIsNone(ok)
        self.assertIn("API rate limit exceeded", why)

    def test_a_malformed_run_record_is_a_named_refusal_never_a_pass_or_a_crash(self):
        # Свойство: запись без нужного поля не выпадает молча из дня (красный запуск не теряется)
        # и не роняет сводку; вся выдача — «не определено» с названной причиной.
        runs, jobs = self._validator_world({1: "success", 2: "failure", 3: "skipped"})   # run 2 is RED
        for field, bad in (("created_at", None), ("created_at", ""), ("created_at", "2026-10-31"), ("created_at", 5),
                           ("id", None), ("id", "2"), ("id", True), ("event", None), ("event", 7),
                           ("conclusion", 1)):
            broken = [dict(runs[0]), dict(runs[1], **{field: bad}), dict(runs[2])]
            self._gh({"daily_report.yml": broken}, jobs=jobs)
            ok, why = R.Sources(".").validator(SAT)
            self.assertIsNone(ok, (field, bad))
            self.assertIn("запись запуска", why, (field, bad))
            self._gh({"panel_weekly.yml": [self._run(1, "schedule", "2026-10-31T10:51:32Z"),
                                           dict(self._run(2, "schedule", "2026-10-31T11:00:00Z"), **{field: bad})]})
            ok, why = R.Sources(".").schedule_publish(SAT)          # must not raise on strptime("")
            self.assertIsNone(ok, (field, bad))
            self.assertIn("запись запуска", why, (field, bad))
        self._gh({"panel_weekly.yml": [self._run(1, "schedule", "2026-10-31T10:51:32Z"), "oops"]})
        self.assertIsNone(R.Sources(".").schedule_publish(SAT)[0])
        # the whole week is then undetermined, not counted
        self._gh({"daily_report.yml": [runs[0], dict(runs[1], created_at=None), runs[2]]}, jobs=jobs)
        st, why = R.week_status(SAT, at(2026, 11, 3), R.Sources("."))
        self.assertNotEqual(st, "OK")
        # a complete record with conclusion=None (run in progress) is still a valid record
        self._gh({"panel_weekly.yml": [dict(self._run(1, "schedule", "2026-10-31T10:51:32Z"), conclusion=None)]})
        self.assertIs(R.Sources(".").schedule_publish(SAT)[0], False)

    def test_streak_depth_is_capped_and_the_cap_is_named_in_the_line(self):
        calls = []
        src = Fake(validator=lambda s: (calls.append(s) or (True, "")))
        r = R.weeks_streak(dt.datetime(2027, 3, 1, 9, 0, tzinfo=UTC), src)
        self.assertEqual((r["n"], len(calls)), (R.MAX_WEEKS_DEPTH, R.MAX_WEEKS_DEPTH))
        self.assertIn(f"счёт ограничен глубиной {R.MAX_WEEKS_DEPTH} недель", R.weeks_line(r))
        self.assertNotIn("ограничен", R.weeks_line(R.weeks_streak(at(2026, 11, 1), Fake())))


class TestEventsAndVerdict(Base):
    def test_panel_event_name_count_comes_from_the_card_not_a_literal(self):
        d = self.tmp()
        os.makedirs("journal"); os.makedirs("Reports/floor1")
        put("journal/PANEL_LOG.csv", HDR + row("2026-10-31"), "w")
        for n in ("35", "41"):
            put("Reports/floor1/FLOOR1_2026-10-31.md", f"Имён: {n}. Бенчмарки RS: VOO\n" + card(), "w")
            self.assertIn(f"карточка {n} компаний", R.panel_event("2026-10-31"))
        put("Reports/floor1/FLOOR1_2026-10-31.md", card(), "w")        # no "Имён:" line -> named refusal
        t = R.panel_event("2026-10-31")
        self.assertIn("число имён не определено", t)
        self.assertNotRegex(t, r"\d+ компаний")

    def test_panel_event_numbers_come_from_panel_log_and_card(self):
        d = self.tmp()
        os.makedirs("journal"); os.makedirs("Reports/floor1")
        put("journal/PANEL_LOG.csv", HDR + row("2026-10-31", "MIXED", "0.75"), "w")
        put("Reports/floor1/FLOOR1_2026-10-31.md", card("95.4"), "w")
        t = R.panel_event("2026-10-31")
        self.assertIn("Рынок: смешанный, размер позиций 75% от обычного", t)
        self.assertIn("Покрытие данных (Б) 95.4%", t)
        put("journal/PANEL_LOG.csv", HDR + row("2026-10-31", "RISK_OFF", "0.5"), "w")
        self.assertIn("риск-офф, размер позиций 50%", R.panel_event("2026-10-31"))

    def test_panel_event_unknown_regime_and_missing_files_are_named_refusals(self):
        self.tmp()
        os.makedirs("journal")
        put("journal/PANEL_LOG.csv", HDR + row("2026-10-31", "REGIME_INSUFFICIENT_DATA", "NA"), "w")
        t = R.panel_event("2026-10-31")
        self.assertIn("режим не определён (REGIME_INSUFFICIENT_DATA)", t)
        self.assertNotIn("смешанный", t)
        self.assertIn("Покрытие данных (Б) не определено", t)
        self.assertIn("режим не определён: нет строки", R.panel_event("2030-01-01"))

    def test_audit_event_takes_verdict_from_the_commit_subject_and_line_from_the_file(self):
        self.tmp()
        os.makedirs("journal/audits")
        put("journal/audits/DAILY_AUDIT_2026-10-30.md", "# x\n\n**Итог:** нарушений нет.\n", "w")
        self.assertEqual(R.audit_event("2026-10-30", False), 'Аудит "сказано—сделано": GREEN — нарушений нет.')
        self.assertIn("RED — нарушений нет.", R.audit_event("2026-10-30", True))
        self.assertIn("вердикта не найдена", R.audit_event("2099-01-01", False))

    def test_bridge_title_is_read_from_the_commit_diff_and_pr_work_is_rephrased(self):
        self.tmp()
        self.patch(R, "sh", lambda *c: "+2026-10-31T19:51:36Z | TASK | [CONSILIUM-TASK] Дневной отчёт | body_sha=1\n" if c[1] == "show" else "")
        ev = R.day_events("- bridge: log architect command [TASK] (#143) (64e20f1, claude[bot])\n"
                          "- Fix thing (#150) (abc1234, claude[bot])\n"
                          "- Human edit (#151) (def5678, operator)\n"
                          "- странный коммит")
        lines = ev.splitlines()
        self.assertEqual(lines[0], "- Архитектор поставил задачу боту: Дневной отчёт")
        self.assertEqual(lines[1], "- Слита работа бота: Fix thing")
        self.assertEqual(lines[2], "- Human edit (#151)")
        self.assertEqual(lines[3], "- странный коммит")

    def test_bridge_without_a_log_line_is_a_named_refusal(self):
        self.patch(R, "sh", lambda *a: "")
        self.assertIn("заголовок не определён", R.day_events("- bridge: log architect command [TASK] (#1) (abc, x)"))

    def test_verdict_and_level(self):
        item = ["1. x — КОД, ждёт 0 дн. — u"]
        self.assertEqual(R.day_verdict([], [])[1], L.INFO)
        self.assertEqual(R.day_verdict([], [])[0], "По плану, от тебя ничего не нужно")
        v, lv = R.day_verdict(item, [])
        self.assertEqual((lv, v.startswith("🔴 Нужно твоё действие")), (L.ACTION, True))
        v, lv = R.day_verdict(item, [("Упало 2", "t", "d")])
        self.assertEqual((lv, v.startswith("🟠 Тревога")), (L.ALARM, True))
        self.assertIn("ждут твоего решения PR: 1", v)

    def test_only_real_alarms_and_each_carries_what_threat_action(self):
        self.assertEqual(R.alarms(0, 0, False, None), [])      # known platform limit is subtracted upstream
        a = R.alarms(1, 2, True, "gh отказал")
        self.assertEqual(len(a), 4)
        self.assertTrue(all(len(x) == 3 and all(x) for x in a))

    def test_operator_items_use_block_type_days_and_link(self):
        now = at(2026, 11, 1)
        prs = [{"number": 7, "title": "bot work", "author": {"login": "github-actions[bot]"}, "body": "", "createdAt": "2026-10-30T09:00:00Z", "url": "u7"},
               {"number": 8, "title": "t8", "author": {"login": "claude"}, "createdAt": "2026-10-29T09:00:00Z", "url": "u8",
                "body": "## ДЛЯ ОПЕРАТОРА\n- Меняет письмо.\n- Тип: ЗАКОН (прочитать)\n- Риск"},
               {"number": 9, "title": "t9", "author": {"login": "claude"}, "createdAt": "2026-11-01T01:00:00Z", "url": "u9", "body": "нет блока"}]
        it = R.operator_items(prs, now)
        self.assertEqual(len(it), 2)                         # the github-actions PR is not the operator's
        self.assertEqual(it[0], "1. Меняет письмо. — ЗАКОН, ждёт 3 дн. — u8")
        self.assertIn("2. t9 — тип не указан, ждёт 0 дн. — u9", it[1])

    def test_manual_runs_count_only_non_bot_dispatches_within_7_days(self):
        runs = [{"event": "workflow_dispatch", "createdAt": "2026-10-30T00:00:00Z", "actor": "investzhadrayev-creator"},
                {"event": "workflow_dispatch", "createdAt": "2026-10-30T00:00:00Z", "actor": "github-actions[bot]"},
                {"event": "workflow_dispatch", "createdAt": "2026-10-01T00:00:00Z", "actor": "investzhadrayev-creator"},
                {"event": "schedule", "createdAt": "2026-10-30T00:00:00Z", "actor": "investzhadrayev-creator"}]
        self.patch(R.F, "_runs_api", lambda n: (runs, 4, ""))
        self.assertIn("за 7 дней: 1 (цель 0", REAL_MANUAL(at(2026, 11, 1)))
        self.patch(R.F, "_runs_api", lambda n: (None, None, "UNAVAILABLE"))
        self.assertIn("не определено (UNAVAILABLE)", REAL_MANUAL(at(2026, 11, 1)))


class TestMainEndToEnd(Base):
    def run_main(self, prs, failed=([], 0, "")):
        self.tmp()
        os.makedirs("journal/digests")
        mails, notes = [], []
        self.patch(L, "send_mail", lambda subj, body, *a, **k: mails.append((subj, body)) or True)
        self.patch(L, "notify", lambda text, level=L.INFO: notes.append((text, level)) or True)
        self.patch(autocommit, "publish", lambda *a, **k: True)
        self.patch(R, "sh", lambda *a: "- коммит (abc, bot)\n")
        self.patch(R.F, "failed_runs", lambda limit=20: failed)
        self.patch(G, "watch_section", lambda *a, **k: ("## Пропущенные запуски\nstub\n", 0))
        self.patch(R.OP, "fetch", lambda: (prs, None))
        self.patch(R.OP, "remind", lambda: (False, None))
        self.patch(R, "Sources", lambda: Fake(panel_row=(False, "нет строки")))
        with contextlib.redirect_stdout(io.StringIO()):
            R.main()
        (name,) = os.listdir("journal/digests")
        with open(os.path.join("journal/digests", name), encoding="utf-8") as f:
            return mails, notes, f.read()

    def test_quiet_day_layout_subject_level_and_technical_part_below_the_line(self):
        mails, notes, md = self.run_main([])
        self.assertTrue(md.startswith("# Консилиум — "))
        head, line, tech = md.partition("\n---\n")
        self.assertEqual(line, "\n---\n")
        for sec in ("## Итог дня: По плану, от тебя ничего не нужно", "## Где мы относительно финиша",
                    "## Что нужно от тебя\nНичего.", "## Что произошло за сутки", "## Тревоги\nНет"):
            self.assertIn(sec, head)
        self.assertNotIn("abc", head)                       # no SHA above the line
        self.assertIn("## Технические подробности", tech)
        self.assertIn("## Сделано", tech)
        self.assertIn("## Впереди", tech)
        self.assertTrue(mails[0][0].startswith("Консилиум "))
        self.assertNotIn("[CONSILIUM]", mails[0][0])
        self.assertTrue(mails[0][0].endswith("По плану, от тебя ничего не нужно"))
        (text, level), = notes
        self.assertEqual(level, L.INFO)
        self.assertIn("Авто-недели подряд", text)
        self.assertNotIn("проблем", text)

    def test_operator_pr_makes_the_day_ACTION_and_alarm_makes_it_ALARM(self):
        pr = [{"number": 8, "title": "t8", "author": {"login": "claude"}, "createdAt": "2026-10-29T09:00:00Z",
               "url": "u8", "body": "## ДЛЯ ОПЕРАТОРА\n- Меняет письмо.\n- Тип: КОД"}]
        mails, notes, md = self.run_main(pr)
        self.assertEqual(notes[-1][1], L.ACTION)
        self.assertIn("1. Меняет письмо. — КОД", md)
        self.assertIn("🔴 Нужно твоё действие", mails[0][0])
        mails, notes, md = self.run_main(pr, failed=(None, None, "UNAVAILABLE"))
        self.assertEqual(notes[-1][1], L.ALARM)
        self.assertIn("🟠 Тревога", mails[0][0])

    def test_unavailable_pr_list_is_not_nothing_needed(self):
        mails, notes, md = self.run_main(None)
        self.assertNotIn("Ничего.", md)
        self.assertNotIn("По плану", mails[0][0])
        self.assertEqual(notes[-1][1], L.ALARM)


if __name__ == "__main__":
    unittest.main()
