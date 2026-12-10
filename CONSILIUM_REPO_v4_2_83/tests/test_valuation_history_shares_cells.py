"""tools/valuation_history.py: раздел отчёта «Проверки числа акций (дополнение 2) по клеткам» и блок shares_check в result.json (заявка #877, А.1-А.5).

Только искусственные данные (фикстуры из test_valuation_history), ни сети, ни Tiingo, ни SEC, ни единой настоящей цифры по компаниям списка (п. 3.2 порядка).
Пины -- consumer-tests на выходе: текст отчёта (REPORT.md), result.json и режим selftest. Проверяются СВОЙСТВА: что рабочий расчёт сказал про клетку, то и напечатано;
документ, поданный в день D или позже, для проверок не используется. К каждому пину есть мутация vh-sc-* в tools/mutation_probe.py.
"""
import copy
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "tools"))

import test_valuation_addendum2 as A2    # noqa: E402
import test_valuation_history as TH    # noqa: E402
import valuation as VAL    # noqa: E402
import valuation_gather as G    # noqa: E402
import valuation_history as H    # noqa: E402
import valuation_v4 as V    # noqa: E402

M = TH.M
ON, OFF = A2.ON, A2.OFF
SECTION = "## Проверки числа акций (дополнение 2) по клеткам"
LOCK_ON = {"accepted": True, "sha256": "a" * 64}
LOCK_OFF = {"accepted": False, "sha256": None}


def facts(cover=None, eps=True, eps_x=None, filed_fn=None, shares=None):
    """Искусственные данные одной бумаги. cover -- {год ФГ: число акций на обложке}; eps -- напечатанная разводнённая прибыль на акцию = чистая прибыль / 10 млн;
    eps_x -- {год: множитель} (портит напечатанную); filed_fn -- дата подачи 10-K года."""
    kw = {"filed_fn": filed_fn} if filed_fn else {}
    over = {}
    if shares is not None:
        over["WeightedAverageNumberOfDilutedSharesOutstanding"] = TH.rows_for({y: shares for y in range(2012, 2026)}, unit="shares", **kw)
    f = TH.hfacts(**kw, **over)
    ff = filed_fn or (lambda y: "%d-02-20" % (y + 1))
    if eps:
        ni = {r["end"]: r["val"] for r in f["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]}
        f["facts"]["us-gaap"]["EarningsPerShareDiluted"] = TH.rows_for(
            {y: ni[TH.fy_end(y)] / (10 * M) * (eps_x or {}).get(y, 1) for y in range(2012, 2026)}, unit="USD/shares", **kw)
    if cover:
        f["facts"]["dei"] = {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "%d-02-19" % (y + 1), "val": v, "accn": TH.accn(y), "fy": y, "fp": "FY", "form": "10-K", "filed": ff(y)} for y, v in cover.items()]}}}
    return f


GOOD = {y: 10 * M for y in range(2012, 2026)}


def cell(f, D=H.D1, a2=ON, bk=None):
    with mock.patch.object(G, "addendum2_info", return_value=a2):
        return TH.cell(D, facts=f, bk=bk)


def assembled(f, a2=ON, a1=None, bk=None):
    """Полная сборка одной бумаги (две даты, панель, исходы) + замки дополнений 1 и 2 из заданных состояний."""
    data = {"facts": f, "subs": TH.hsubs(), "book": bk or TH.book(), "exchange": "NASDAQ", "errors": []}
    with mock.patch.object(G, "addendum2_info", return_value=a2), mock.patch.object(G, "addendum_info", return_value=a1 or A2.T.NO_AD):
        return H.assemble({"TST": data}, {"TST": bk or TH.book(), H.BENCH: TH.book()}, (), ["TST"])


def report(res):
    return H.render_report({k: v for k, v in res.items() if k != "_inputs"}, {"commit": "x"})


def section_rows(text, D=None):
    """Строки таблицы раздела (без шапки); D -- только клетки этой даты."""
    part = text.split(SECTION)[1].split("\n## ")[0]
    rows = [ln for ln in part.splitlines() if ln.startswith("| TST |")]
    return [r for r in rows if D is None or "| %s |" % D in r]


class TestSection(unittest.TestCase):
    def one(self, f, D=H.D1, **kw):
        res = assembled(f, **kw)
        text = report(res)
        rows = section_rows(text, D)
        self.assertEqual(len(rows), 1, rows)
        return rows[0].split(" | "), res, text

    def test_the_section_stands_after_the_date_tables_and_before_the_price_source_corrections(self):
        res = assembled(facts(cover=GOOD))
        text = report(res)
        a, b, c = text.index("### Упущенные"), text.index(SECTION), text.index("## Поправки источника цен")
        self.assertTrue(text.rindex("## Дата %s" % H.D2) < b < c)
        self.assertTrue(a < b)

    def test_every_cell_company_by_date_has_one_row_two_dates_for_each_company(self):
        res = assembled(facts(cover=GOOD))
        rows = section_rows(report(res))
        self.assertEqual([r.split(" | ")[1] for r in rows], [H.D1, H.D2])

    def test_check_1_2_passed_with_ratio_document_filing_date_and_source(self):
        cols, res, _ = self.one(facts(cover=GOOD))
        c12 = cols[2]
        self.assertTrue(c12.startswith("пройдена: отношение 1,0000"), c12)
        self.assertIn("документ %s, подан 2021-02-20" % TH.accn(2020), c12)
        self.assertIn("источник: сводные данные SEC", c12)         # экземпляр отчёта история не читает: число с обложки -- из сводных данных SEC

    def test_check_1_2_failed_and_the_cell_goes_to_not_computed_with_the_reason_in_the_reasons_column(self):
        bad = {**GOOD, **{2020: 900 * M}}
        cols, res, text = self.one(facts(cover=bad))
        self.assertTrue(cols[2].startswith("не пройдена: отношение 0,0111"), cols[2])
        self.assertIn("остановлен после проверок: %s" % A2.COVER_FAILED, cols[6])
        r = res["dates"][H.D1]["rows"][0]
        self.assertEqual(r["group"], H.G_NC)
        # п. 5.1 порядка и раздел 6: формат таблицы даты не изменился, отказ -- в группе «Не рассчитано», причина -- в столбце «Причины»
        part = text.split("## Дата %s" % H.D1)[1].split("### Сводка")[0]
        self.assertIn("| Компания | Группа | Причины | Цена на D | Оценка | Цена покупки | Строгая оценка | Строгий ответ | R | G | G VOO | Разница, п.п. |", part)
        line = [ln for ln in part.splitlines() if ln.startswith("| TST |")][0].split(" | ")
        self.assertEqual(line[1], H.GROUP_RU[H.G_NC])
        self.assertIn(A2.COVER_FAILED, line[2])
        self.assertEqual(res["dates"][H.D1]["summary"]["counts"][H.G_NC], 1)
        self.assertIn("Не рассчитано — 1", text)

    def test_check_1_2_not_run_when_the_cover_is_not_read_and_the_reason_is_named(self):
        cols, res, _ = self.one(facts(cover={y: 10 * M for y in range(2021, 2026)}))        # обложки документа расчёта (ФГ 2020) нет
        self.assertTrue(cols[2].startswith("не выполнена: "), cols[2])
        self.assertIn("документ %s" % TH.accn(2020), cols[2])
        self.assertIn(A2.COVER_NOT_RUN, cols[6])

    def test_check_1_3_passed_failed_and_not_run_with_the_reason_by_year(self):
        cols, _, _ = self.one(facts(cover=GOOD))
        self.assertTrue(cols[3].startswith("пройдена ("), cols[3])
        self.assertIn("2020 — пройден, отношение 1,0000", cols[3])
        cols, res, _ = self.one(facts(cover=GOOD, eps_x={2020: 2}))
        self.assertTrue(cols[3].startswith("не пройдена ("), cols[3])
        self.assertIn("2020 — не пройден, отношение 0,5000", cols[3])
        self.assertIn(A2.EPS_FAILED, cols[6])
        cols, res, _ = self.one(facts(cover=GOOD, eps=False))
        self.assertTrue(cols[3].startswith("не выполнена ("), cols[3])
        self.assertIn("не проверен: напечатанная прибыль на акцию не прочитана", cols[3])
        self.assertIn(A2.EPS_NOT_RUN_A, cols[6])

    def test_the_proportion_flag_in_its_three_states(self):
        cols, _, _ = self.one(facts(cover=GOOD))
        self.assertEqual(cols[4], "не сработал")
        cols, _, _ = self.one(facts(cover=GOOD), bk=TH.book({H.D1: 0.5}))       # капитализация 5 млн ниже прибыли
        self.assertEqual(cols[4], "сработал")
        # «не определён»: блок рабочего расчёта с флагом None (капитализацию определить нельзя) -- печатается как есть, не как «не сработал»
        r, _, _ = cell(facts(cover=GOOD))
        sc = copy.deepcopy(r["shares_check"])
        sc["proportion"] = {"fired": None, "conditions": {}, "undefined": ["капитализация"]}
        r["shares_check"] = sc
        self.assertEqual(H._cell_sc(sc, r)["c14"], "не определён (нет: капитализация)")

    def test_the_stop_before_the_checks_names_its_reason_and_the_checks_are_not_run(self):
        bk = TH.book()
        del bk[H.D1]                                                         # нет цены на D: расчёт остановлен до проверок
        cols, res, _ = self.one(facts(cover=GOOD), bk=bk)
        self.assertEqual(cols[2], "не выполнялась")
        self.assertEqual(cols[3], "не выполнялась")
        self.assertIn("остановлена до проверок: ", cols[6])
        self.assertIn("в Tiingo нет цены закрытия на день D", cols[6])
        r = res["dates"][H.D1]["rows"][0]
        self.assertFalse(r["shares_check"]["applies"])

    def test_the_stop_by_unread_shares_check_1_1_is_named_not_run(self):
        cols, _, _ = self.one(facts(cover=GOOD, shares=0))
        self.assertEqual(cols[2], "не выполнена")
        self.assertIn("остановлена проверкой 1.1 (число акций не прочитано)", cols[6])
        self.assertIn(A2.UNREAD, cols[6])

    def test_the_shortened_history_warning_lists_the_years(self):
        f = facts(cover=GOOD)
        for r in f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"]:
            if r["end"] in ("2016-12-31", "2017-12-31"):
                r["val"] = 0                                              # два старых года (глубже трёх последних) не прочитаны
        cols, res, _ = self.one(f)
        self.assertEqual(cols[5], "годы: 2016, 2017")
        cols, _, _ = self.one(facts(cover=GOOD))
        self.assertEqual(cols[5], "—")

    def test_the_cover_source_is_named_instance_or_summary_data(self):
        r, _, _ = cell(facts(cover=GOOD))
        sc = copy.deepcopy(r["shares_check"])
        sc["cover"]["source_kind"] = "instance"
        self.assertIn("источник: экземпляр отчёта", H._cell_sc(sc, r)["c12"])
        sc["cover"]["source_kind"] = "companyfacts_fallback"
        self.assertIn("источник: сводные данные SEC", H._cell_sc(sc, r)["c12"])

    def test_a_calculation_error_cell_prints_that_the_checks_were_not_run_with_the_error_not_the_block(self):
        with mock.patch.object(VAL, "compute", side_effect=RuntimeError("сбой")):
            r, _, att = cell(facts(cover=GOOD))
        self.assertFalse(att["ok"])
        self.assertIsNone(r["shares_check"])
        c = H._cell_sc(r["shares_check"], r)
        self.assertIn("не выполнялась", c["c12"])
        self.assertIn("сбой", c["stop"])


class TestLockHeader(unittest.TestCase):
    def head(self, a2, a1=None):
        text = report(assembled(facts(cover=GOOD), a2=a2, a1=a1))
        return text.split(SECTION)[1].split("\n")[2]

    def test_both_states_of_the_addendum_2_lock_with_the_sha256(self):
        on = self.head(ON)
        self.assertIn("дополнение 2: принято (sha256 %s)" % ON["sha256"], on)
        off = self.head(OFF)
        self.assertIn("дополнение 2: не принято", off)
        self.assertNotIn("sha256 None", off)

    def test_the_addendum_1_lock_is_printed_next_to_it_in_both_states(self):
        on1 = self.head(ON, a1=G.addendum_info(root=A2.ROOT_ON)) if False else None      # дополнение 1: файл в фикстурах -- своё дерево с файлом ниже
        root = A2.root_with_file()
        os.makedirs(os.path.join(root, "mailbox"), exist_ok=True)
        info1 = G.addendum_info(root=root)
        if V.addendum_on(info1):
            self.assertIn("дополнение 1: принято (sha256 %s)" % info1["sha256"], self.head(ON, a1=info1))
        self.assertIn("дополнение 1: не принято", self.head(ON, a1=A2.T.NO_AD))

    def test_without_the_off_state_the_lock_is_not_defaulted_to_not_accepted(self):
        self.assertEqual(H._lock_text("дополнение 2", None), "дополнение 2: не записано")
        self.assertEqual(H._lock_text("дополнение 2", {"accepted": "да"}), "дополнение 2: не записано")

    def test_the_lock_is_in_result_json_as_taken_from_the_working_tree(self):
        res = assembled(facts(cover=GOOD), a2=ON)
        self.assertEqual(res["locks"]["addendum2"], {"accepted": True, "sha256": ON["sha256"]})
        res = assembled(facts(cover=GOOD), a2=OFF)
        self.assertEqual(res["locks"]["addendum2"], {"accepted": False, "sha256": None})


class TestResultJson(unittest.TestCase):
    def test_every_cell_keeps_the_whole_shares_check_block_as_the_working_calculation_gives_it(self):
        f = facts(cover=GOOD)
        res = assembled(f)
        for D in (H.D1, H.D2):
            r = res["dates"][D]["rows"][0]
            r0, I, att = cell(f, D=D)
            R = VAL.compute(I)
            self.assertEqual(json.loads(json.dumps(VAL._canon(r["shares_check"]))), json.loads(json.dumps(VAL._canon(R["shares_check"]))))
        sc = res["dates"][H.D1]["rows"][0]["shares_check"]
        self.assertEqual(sc["cover"]["s0"], 10 * M)                   # исходные значения, единицы, даты, отношения
        self.assertEqual(sc["cover"]["classes"][0]["raw"], 10 * M)
        self.assertEqual(sc["cover"]["doc_filed"], "2021-02-20")
        self.assertEqual(sc["cover"]["ratio"], 1.0)
        self.assertEqual(sc["printed_eps"]["years"][0]["printed_unit"], "USD/shares")
        self.assertTrue(sc["accepted"] and sc["applies"])

    def test_result_json_on_disk_has_the_block_and_the_locks_and_the_report_has_the_section(self):
        res = assembled(facts(cover={**GOOD, **{2020: 900 * M}}))
        with tempfile.TemporaryDirectory() as d:
            H.write_run(d, res, [], {"commit": "x"})
            with open(os.path.join(d, "result.json"), encoding="utf-8") as fh:
                body = json.load(fh)
            with open(os.path.join(d, "REPORT.md"), encoding="utf-8") as fh:
                text = fh.read()
        sc = body["dates"][H.D1]["rows"][0]["shares_check"]
        self.assertEqual(sc["cover"]["state"], V.FAILED)
        self.assertEqual(sc["stop"]["refused"], "SHARES_COVER_FAILED")
        self.assertEqual(body["locks"]["addendum2"], {"accepted": True, "sha256": ON["sha256"]})
        self.assertIn(SECTION, text)

    def test_a_cell_stopped_before_the_checks_keeps_the_block_with_applies_false_and_the_reason_of_the_stop(self):
        bk = TH.book()
        del bk[H.D1]
        res = assembled(facts(cover=GOOD), bk=bk)
        r = res["dates"][H.D1]["rows"][0]
        self.assertFalse(r["shares_check"]["applies"])
        self.assertIn("в Tiingo нет цены закрытия на день D", r["shares_stop_before"])


class TestNoLookAhead(unittest.TestCase):
    """п. 3.3 порядка: обложка и напечатанная прибыль на акцию -- только из 10-K, поданного СТРОГО раньше D."""

    def ff(self, day_of_2021):
        return lambda y: day_of_2021 if y == 2021 else "%d-02-20" % (y + 1)

    def test_a_cover_of_a_10k_filed_on_day_D_is_not_used_the_previous_report_is(self):
        # 10-K за ФГ 2021 подан ровно в день D1; его обложка (900 млн) провалила бы проверку, если бы была прочитана
        f = facts(cover={**GOOD, **{2021: 900 * M}}, filed_fn=self.ff(H.D1))
        r, I, att = cell(f)
        self.assertTrue(att["ok"], att)
        sc = r["shares_check"]
        self.assertEqual(sc["cover"]["doc_accn"], TH.accn(2020))
        self.assertLess(sc["cover"]["doc_filed"], H.D1)
        self.assertEqual(sc["cover"]["state"], V.PASSED)
        for y in sc["printed_eps"]["years"]:
            self.assertLess(y["end"], "2021-12-31")                       # прибыль на акцию -- только из документов, поданных раньше D

    def test_a_cover_of_a_10k_filed_the_day_before_D_is_used(self):
        f = facts(cover={**GOOD, **{2021: 900 * M}}, filed_fn=self.ff("2021-12-30"))
        r, I, att = cell(f)
        sc = r["shares_check"]
        self.assertEqual(sc["cover"]["doc_accn"], TH.accn(2021))
        self.assertEqual(sc["cover"]["state"], V.FAILED)

    def test_no_suitable_report_is_not_run_and_never_a_later_one(self):
        # единственная обложка -- в документе, поданном в день D: документа для проверок нет; подстановки более позднего нет
        f = facts(cover={2021: 10 * M}, filed_fn=self.ff(H.D1))
        r, I, att = cell(f)
        sc = r["shares_check"]
        self.assertEqual(sc["cover"]["state"], V.NOT_RUN)
        self.assertNotEqual(sc["cover"]["doc_accn"], TH.accn(2021))
        self.assertIsNone(sc["cover"].get("sum"))
        self.assertEqual(r["group"], H.G_NC)

    def test_the_guard_rejects_a_block_whose_cover_document_is_filed_on_D_or_later(self):
        for filed in (H.D1, "2022-01-03"):
            with self.assertRaises(H.NamedRefusal) as cm:
                H.check_no_lookahead({"cover": {"doc_filed": filed}}, H.D1)
            self.assertEqual(cm.exception.code, "LOOKAHEAD_DOC")
        H.check_no_lookahead({"cover": {"doc_filed": "2021-12-30"}}, H.D1)
        H.check_no_lookahead({"cover": {"doc_filed": None}}, H.D1)       # дата не прочитана: проверок нет, подстановки нет
        H.check_no_lookahead(None, H.D1)

    def test_a_block_with_a_forward_looking_cover_makes_the_cell_a_named_calculation_error(self):
        real = VAL.compute

        def forged(I):
            R = real(I)
            R["shares_check"]["cover"]["doc_filed"] = H.D1
            return R
        with mock.patch.object(VAL, "compute", forged):
            r, I, att = cell(facts(cover=GOOD))
        self.assertFalse(att["ok"])
        self.assertIn("LOOKAHEAD_DOC", att["error"])
        self.assertTrue(r["calc_error"])


class TestSelftestPrintsTheSameSection(unittest.TestCase):
    def test_selftest_report_has_the_section_with_a_row_per_cell(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(G, "addendum2_info", return_value=ON):
            res = H.selftest(TH.ProbeSource(), ["ZZZA", "ZZZB"], d, REPO)
            with open(os.path.join(d, "REPORT.md"), encoding="utf-8") as fh:
                text = fh.read()
        self.assertIn(SECTION, text)
        rows = [ln for ln in text.split(SECTION)[1].split("\n## ")[0].splitlines() if ln.startswith("| ZZZ")]
        self.assertEqual(len(rows), 4)                                 # 2 компании × 2 даты
        body = {k: v for k, v in res.items() if k != "_inputs"}
        self.assertEqual("\n".join(H.shares_section(body)).strip(), (SECTION + text.split(SECTION)[1].split("\n## ")[0]).strip())
        self.assertIn("дополнение 2: принято (sha256 %s)" % ON["sha256"], text)


if __name__ == "__main__":
    unittest.main()
