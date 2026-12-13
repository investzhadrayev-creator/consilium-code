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


def block(cover_filed="2021-02-20", years=()):
    """Блок shares_check в минимальном виде (только поля, которые читает охрана и раздел)."""
    return {"accepted": True, "applies": True, "unread": False, "cover": {"doc_accn": "COV", "doc_filed": cover_filed, "state": V.PASSED, "ratio": 1.0},
            "printed_eps": {"state": V.PASSED, "years": [dict(y) for y in years]}, "proportion": {"fired": False}, "early_unread": [], "stop": None}


def subs_for(filed_fn=None):
    """Список подач SEC, согласованный с данными: дата подачи 10-K года y -- та же, что в facts(filed_fn=...)."""
    sb = TH.hsubs()
    if filed_fn:
        rec = sb["filings"]["recent"]
        rec["filingDate"] = [filed_fn(y) for y in range(2012, 2026)]
    return sb


def cell(f, D=H.D1, a2=ON, bk=None, subs=None):
    with mock.patch.object(G, "addendum2_info", return_value=a2):
        return TH.cell(D, facts=f, bk=bk, subs=subs)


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
        self.assertFalse(res["dates"][H.D1]["rows"][0]["calc_error"])      # даты подачи всех документов прочитаны: проверка выполнена
        c12 = cols[2]
        self.assertTrue(c12.startswith("пройдена: отношение (%s) 1,0000" % H.RATIO_12), c12)
        self.assertIn("документ %s, подан 2021-02-20" % TH.accn(2020), c12)
        self.assertIn("источник: сводные данные SEC", c12)         # экземпляр отчёта история не читает: число с обложки -- из сводных данных SEC

    def test_check_1_2_failed_and_the_cell_goes_to_not_computed_with_the_reason_in_the_reasons_column(self):
        bad = {**GOOD, **{2020: 900 * M}}
        cols, res, text = self.one(facts(cover=bad))
        self.assertTrue(cols[2].startswith("не пройдена: отношение (%s) 0,0111" % H.RATIO_12), cols[2])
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
        self.assertIn("2020 — пройден, отношение (%s) 1,0000" % H.RATIO_13, cols[3])
        cols, res, _ = self.one(facts(cover=GOOD, eps_x={2020: 2}))
        self.assertTrue(cols[3].startswith("не пройдена ("), cols[3])
        self.assertIn("2020 — не пройден, отношение (%s) 0,5000" % H.RATIO_13, cols[3])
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
        lines = [ln for ln in text.split(SECTION)[1].split("\n## ")[0].splitlines() if ln.startswith("Замок:")]      # по содержанию (строка «Замок:»), не по номеру строки
        self.assertEqual(len(lines), 1, lines)
        return lines[0]

    def test_both_states_of_the_addendum_2_lock_with_the_sha256(self):
        on = self.head(ON)
        self.assertIn("дополнение 2: принято (sha256 %s)" % ON["sha256"], on)
        off = self.head(OFF)
        self.assertIn("дополнение 2: не принято", off)
        self.assertNotIn("sha256 None", off)

    def test_the_addendum_1_lock_is_printed_next_to_it_in_both_states(self):
        root = A2.root_with_file()
        with open(os.path.join(root, V.ADDENDUM1_FILE), "w", encoding="utf-8") as fh:
            fh.write("тестовый файл дополнения 1 (в репозиторий не входит)\n")
        info1 = G.addendum_info(root=root)
        self.assertTrue(V.addendum_on(info1), info1)                       # утверждение безусловное: фикстура обязана дать состояние «принято»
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
        r, I, att = cell(f, subs=subs_for(self.ff(H.D1)))
        self.assertTrue(att["ok"], att)
        sc = r["shares_check"]
        self.assertEqual(sc["cover"]["doc_accn"], TH.accn(2020))
        self.assertLess(sc["cover"]["doc_filed"], H.D1)
        self.assertEqual(sc["cover"]["state"], V.PASSED)
        known = H.filed_dates(f, TH.hsubs())                             # дата ПОДАЧИ (не конец периода) каждого документа блока строго раньше D
        docs = [sc["cover"]["doc_accn"]] + [y[k] for y in sc["printed_eps"]["years"] for k in ("accn", "ni_accn", "shares_accn") if y.get(k)]
        self.assertTrue(len(docs) >= 4, docs)
        for accn in docs:
            self.assertTrue(known.get(accn), accn)
            self.assertTrue(all(d < H.D1 for d in known[accn]), (accn, known[accn]))

    def test_a_cover_of_a_10k_filed_the_day_before_D_is_used(self):
        f = facts(cover={**GOOD, **{2021: 900 * M}}, filed_fn=self.ff("2021-12-30"))
        r, I, att = cell(f, subs=subs_for(self.ff("2021-12-30")))
        self.assertTrue(att["ok"], att)
        sc = r["shares_check"]
        self.assertEqual(sc["cover"]["doc_accn"], TH.accn(2021))
        self.assertEqual(sc["cover"]["state"], V.FAILED)

    def test_no_suitable_report_is_not_run_and_never_a_later_one(self):
        # единственная обложка -- в документе, поданном в день D: документа для проверок нет; подстановки более позднего нет
        f = facts(cover={2021: 10 * M}, filed_fn=self.ff(H.D1))
        r, I, att = cell(f, subs=subs_for(self.ff(H.D1)))
        sc = r["shares_check"]
        self.assertEqual(sc["cover"]["state"], V.NOT_RUN)
        self.assertNotEqual(sc["cover"]["doc_accn"], TH.accn(2021))
        self.assertIsNone(sc["cover"].get("sum"))
        self.assertEqual(r["group"], H.G_NC)

    def test_the_guard_rejects_a_block_whose_cover_document_is_filed_on_D_or_later(self):
        for filed in (H.D1, "2022-01-03"):
            with self.assertRaises(H.NamedRefusal) as cm:
                H.check_no_lookahead(block(cover_filed=filed), H.D1)
            self.assertEqual(cm.exception.code, "LOOKAHEAD_DOC")
        self.assertIsNone(H.check_no_lookahead(block(cover_filed="2021-12-30"), H.D1))
        self.assertIsNone(H.check_no_lookahead(None, H.D1))

    def test_every_year_document_of_check_1_3_is_filed_strictly_before_D_day_D_and_the_next_day_are_refused_the_previous_day_is_used(self):
        for key in ("accn", "ni_accn", "shares_accn"):
            for filed, bad in (("2021-12-30", False), (H.D1, True), ("2022-01-01", True)):
                sc = block(years=[{"end": "2020-12-31", "accn": "A1", "ni_accn": "A1", "shares_accn": "A1", **{key: "Y1"}}])
                known = {"A1": {"2021-02-20"}, "Y1": {filed}, "COV": {"2021-02-20"}}
                if bad:
                    with self.assertRaises(H.NamedRefusal, msg=(key, filed)) as cm:
                        H.check_no_lookahead(sc, H.D1, known)
                    self.assertEqual(cm.exception.code, "LOOKAHEAD_DOC")
                    self.assertIn("Y1", cm.exception.reason)
                else:
                    self.assertIsNone(H.check_no_lookahead(sc, H.D1, known), (key, filed))

    def test_the_filing_date_is_compared_not_the_period_end(self):
        # конец периода раньше D, а документ подан в день D: заглядывание вперёд; конец периода позже D, а подан раньше -- не нарушение
        sc = block(years=[{"end": "2020-12-31", "accn": "Y1", "ni_accn": "Y1", "shares_accn": "Y1"}])
        with self.assertRaises(H.NamedRefusal):
            H.check_no_lookahead(sc, H.D1, {"Y1": {H.D1}, "COV": {"2021-02-20"}})
        sc = block(years=[{"end": "2022-06-30", "accn": "Y1", "ni_accn": "Y1", "shares_accn": "Y1"}])
        self.assertIsNone(H.check_no_lookahead(sc, H.D1, {"Y1": {"2021-02-20"}, "COV": {"2021-02-20"}}))

    def _unread(self, sc, known, D=None):
        with self.assertRaises(H.NamedRefusal) as cm:
            H.check_no_lookahead(sc, D or H.D1, known)
        self.assertEqual(cm.exception.code, "FILED_DATE_UNREAD")
        self.assertIn(H.FILED_UNREAD, cm.exception.reason)
        return cm.exception.reason

    def test_a_document_whose_filing_date_is_not_read_is_a_named_error_for_the_cover_and_for_each_of_the_three_year_documents(self):
        ok = {"COV": {"2021-02-20"}, "A1": {"2021-02-20"}, "Y1": {"2021-02-20"}}
        for key in ("accn", "ni_accn", "shares_accn"):
            sc = block(years=[{"end": "2020-12-31", "accn": "A1", "ni_accn": "A1", "shares_accn": "A1", **{key: "Y1"}}])
            self.assertIsNone(H.check_no_lookahead(sc, H.D1, ok), key)
            why = self._unread(sc, {k: v for k, v in ok.items() if k != "Y1"})              # Y1 нет ни в списке подач, ни в данных SEC
            self.assertIn("Y1", why, key)
        why = self._unread(block(cover_filed=None), {"A1": {"2021-02-20"}})
        self.assertIn("обложка", why)
        self.assertIn("COV", why)

    def test_an_unreadable_filing_date_format_is_a_named_error_for_the_cover_and_for_each_of_the_three_year_documents(self):
        for bad in ("2021-9-5", "2021/12/30", "30.12.2021", "2021-13-40", "", "99999999"):
            reason = self._unread(block(cover_filed=bad), {})
            self.assertIn("формат", reason, bad)
            for key in ("accn", "ni_accn", "shares_accn"):
                sc = block(years=[{"end": "2020-12-31", "accn": "A1", "ni_accn": "A1", "shares_accn": "A1", **{key: "Y1"}}])
                reason = self._unread(sc, {"COV": {"2021-02-20"}, "A1": {"2021-02-20"}, "Y1": {bad}})
                self.assertIn("Y1", reason, (key, bad))
                self.assertIn("формат", reason, (key, bad))

    def _forged_cell(self, mutate):
        real = VAL.compute

        def forged(I):
            R = real(I)
            mutate(R["shares_check"])
            return R
        with mock.patch.object(VAL, "compute", forged):
            return assembled(facts(cover=GOOD))

    def test_end_to_end_an_unread_filing_date_is_a_calculation_error_cell_in_not_computed_without_value_or_price_and_the_section_names_it(self):
        ghost = "0000000000-00-000000"                       # документ, которого нет ни в списке подач, ни в данных SEC
        cases = [("cover", lambda sc: sc["cover"].update(doc_accn=ghost, doc_filed=None))]
        for key in ("accn", "ni_accn", "shares_accn"):
            cases.append((key, lambda sc, key=key: sc["printed_eps"]["years"][0].update({key: ghost})))
        for name, mutate in cases:
            res = self._forged_cell(mutate)
            r = res["dates"][H.D1]["rows"][0]
            self.assertTrue(r["calc_error"], name)
            self.assertEqual(r["group"], H.G_NC, name)
            for k in ("value", "buy_price", "strict_value", "strict_buy_price", "strict_answer", "price"):
                self.assertIsNone(r[k], (name, k))
            self.assertIn("FILED_DATE_UNREAD", r["reasons"][0]["reason"], name)
            self.assertIn(H.FILED_UNREAD, r["reasons"][0]["reason"], name)
            self.assertIn(ghost, r["reasons"][0]["reason"], name)
            self.assertIn("проверка числа акций не выполнена", r["reasons"][0]["reason"], name)      # «не выполнена» не равно «пройдена»
            att = [a for a in res["attempts"] if a["date"] == H.D1 and a["kind"] == "compute"]
            self.assertTrue(att, name)
            for a in att:
                self.assertFalse(a["ok"], name)
                self.assertIn("FILED_DATE_UNREAD", a["error"], name)
            cols = section_rows(report(res), H.D1)[0].split(" | ")
            self.assertTrue(cols[2].startswith("не выполнялась: "), cols[2])
            self.assertIn("FILED_DATE_UNREAD", cols[2], name)
            self.assertIn(H.FILED_UNREAD, cols[2], name)
            self.assertEqual(cols[4], H.FLAG_NOT_DEFINED)
            js = json.dumps(res, ensure_ascii=False, default=str)
            self.assertIn("FILED_DATE_UNREAD", js, name)
            self.assertTrue(any("FILED_DATE_UNREAD" in d for d in res["deviations"]), name)      # прогон помечен так же, как при любой ошибке клетки

    def test_a_10k_filed_the_next_day_after_D_is_not_used_and_the_day_before_the_second_date_is(self):
        f = facts(cover={**GOOD, **{2021: 900 * M}}, filed_fn=self.ff("2022-01-01"))
        r, I, att = cell(f, subs=subs_for(self.ff("2022-01-01")))
        self.assertEqual(r["shares_check"]["cover"]["doc_accn"], TH.accn(2020))
        self.assertEqual(r["shares_check"]["cover"]["state"], V.PASSED)
        ff2 = lambda y: "2022-12-29" if y == 2021 else "%d-02-20" % (y + 1)           # 10-K за ФГ 2021 подан накануне D2
        f = facts(cover={**GOOD, **{2021: 900 * M}}, filed_fn=ff2)
        r, I, att = cell(f, D=H.D2, subs=subs_for(ff2))
        self.assertEqual(r["shares_check"]["cover"]["doc_accn"], TH.accn(2021))
        self.assertEqual(r["shares_check"]["cover"]["state"], V.FAILED)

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


class TestHonestAbsence(unittest.TestCase):
    """Отсутствие не равно «нет»: «нет» -- прочерк, «не определено» / «не записано» / «не принято» -- слова."""

    def row(self, **kw):
        return {"calc_error": False, "ticker": "TST", "date": H.D1, **kw}

    def test_the_cell_branch_addendum_2_not_accepted_says_so_and_the_unknown_flag_says_not_recorded(self):
        c = H._cell_sc({"accepted": False}, self.row())
        self.assertEqual(c["c12"], "не выполнялась: дополнение 2 не принято")
        self.assertEqual(c["c13"], "не выполнялась: дополнение 2 не принято")
        for key in ("accepted missing", "accepted None"):
            sc = {} if key == "accepted missing" else {"accepted": None}
            c = H._cell_sc(sc, self.row())
            self.assertIn("не записано", c["c12"], key)
            self.assertNotIn("не принято", c["c12"] + c["c13"] + c["stop"], key)

    def test_no_and_not_defined_are_different_words_in_the_short_history_and_stop_columns(self):
        # «нет»: дошла до проверок, предупреждения нет, остановки нет -- прочерк
        c = H._cell_sc(block(), self.row())
        self.assertEqual((c["early"], c["stop"]), ("—", "—"))
        # «не определено»: до проверок не дошла (дополнение не принято / остановка до проверок / ошибка расчёта / нет блока) -- слово, не прочерк
        cases = [H._cell_sc({"accepted": False}, self.row()), H._cell_sc({"accepted": True, "applies": False}, self.row(shares_stop_before="х")),
                 H._cell_sc({"accepted": True, "applies": True, "unread": True, "stop": {"reason": "х"}}, self.row()),
                 H._cell_sc(None, self.row()), H._cell_sc(None, self.row(calc_error=True, reasons=[{"reason": "сбой"}]))]
        for c in cases:
            self.assertEqual(c["early"], H.NOT_DEFINED, c)
            self.assertNotEqual(c["stop"], "—", c)
            self.assertNotEqual(c["c14"], "не сработал", c)

    def test_a_missing_check_state_is_a_named_refusal_not_the_string_None(self):
        sc = block()
        sc["cover"]["state"] = None
        sc["printed_eps"]["state"] = "что-то странное"
        c = H._cell_sc(sc, self.row())
        self.assertIn(H.STATE_NOT_RECORDED, c["c12"])
        self.assertIn(H.STATE_NOT_RECORDED, c["c13"])
        self.assertNotIn("None", "".join(c.values()))

    def test_a_number_that_is_not_a_number_is_printed_as_not_defined_in_the_section_not_a_dash(self):
        self.assertEqual(H.ru_n(None, 4), "не определено")
        self.assertEqual(H.ru_n("x"), "не определено")
        self.assertEqual(H.ru_n(1.5, 4), "1,5000")
        sc = block(years=[{"end": "2020-12-31", "checked": True, "ok": True, "ratio": None, "printed": None, "printed_unit": None}])
        c = H._cell_sc(sc, self.row())
        self.assertIn("отношение (%s) не определено" % H.RATIO_13, c["c13"])
        self.assertNotIn("—", c["c13"].replace("2020 — ", ""))

    def test_a_cell_without_a_block_and_without_an_error_says_the_block_was_not_received(self):
        c = H._cell_sc(None, self.row())
        self.assertIn(H.NO_BLOCK, c["c12"])
        self.assertEqual(c["stop"], H.NO_BLOCK)

    def test_a_calculation_error_cell_names_the_error_in_every_column_it_touches(self):
        c = H._cell_sc(None, self.row(calc_error=True, reasons=[{"reason": "ошибка расчёта: сбой"}]))
        self.assertIn("ошибка расчёта: сбой", c["c12"])
        self.assertEqual(c["stop"], "ошибка расчёта: сбой")

    def test_the_pipe_and_the_newline_in_a_cell_text_do_not_break_the_table_row(self):
        res = assembled(facts(cover=GOOD))
        row = res["dates"][H.D1]["rows"][0]
        row["shares_check"]["cover"].update(ratio=None, why_text=None, refusal={"reason": "причина а|б\nв"})
        body = {k: v for k, v in res.items() if k != "_inputs"}
        lines = [ln for ln in H.shares_section(body) if ln.startswith("| TST |")]
        self.assertEqual(len(lines), 2)
        for ln in lines:
            self.assertNotIn("\n", ln)
            self.assertEqual(ln.count(" | "), 6, ln)                        # 7 столбцов: лишний « | » из текста клетки столбцов не добавляет
        self.assertIn("причина а/б в", lines[0])

    def test_the_basis_of_each_ratio_and_the_unit_of_the_printed_value_stand_next_to_the_number(self):
        cols = section_rows(report(assembled(facts(cover=GOOD))), H.D1)[0].split(" | ")
        self.assertIn("отношение (%s) 1,0000" % H.RATIO_12, cols[2])
        self.assertIn("отношение (%s) 1,0000" % H.RATIO_13, cols[3])
        self.assertIn("в единице USD/shares", cols[3])
        self.assertEqual(H.RATIO_12, "число акций расчёта / сумма по обложке")
        self.assertEqual(H.RATIO_13, "расчётная прибыль на акцию / напечатанная")


class TestProbeMode(unittest.TestCase):
    def test_the_probe_report_has_the_section_and_no_operator_block_nor_check_banner(self):
        res = assembled(facts(cover=GOOD))
        text = H.render_report({k: v for k, v in res.items() if k != "_inputs"}, {"commit": "x"}, probe=True)
        self.assertIn(SECTION, text)
        self.assertNotIn("## ДЛЯ ОПЕРАТОРА", text)
        self.assertEqual(len(section_rows(text)), 2)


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
        self.assertNotIn("## ДЛЯ ОПЕРАТОРА", text)                     # selftest -- проба: отчёт без блока оператора (режим пробы включён именно в selftest)


if __name__ == "__main__":
    unittest.main()
