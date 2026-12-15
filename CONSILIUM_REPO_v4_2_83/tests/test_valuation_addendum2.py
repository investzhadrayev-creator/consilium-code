"""Дополнение 2 к правилам оценки ред. 4 (mailbox/DECISION_2026-12-10_VALUATION_RULES_v4_ADDENDUM_2.md, разделы 1 и 3; задача #799):
проверки числа акций -- «обложка», «напечатанная прибыль на акцию», признак «несоразмерно капитализации», остановка расчёта, замок по файлу.

Файл дополнения в этот репозиторий НЕ входит (его сливает оператор, PR #796): состояние замка задаётся каталогом с файлом (ON) или без него (OFF).
Тексты отказов и строк записаны ЗДЕСЬ дословно из закона, а не берутся из кода: опечатка в коде не пройдёт вместе со сверкой по тому же коду.
Пины -- consumer-tests: на выходе compute(), render_text(), valuation_rank и valuation_history, свойства (границы, знаки, состояния), а не тикеры.
Случаи FOUR (обложка, 0,016) и CELH (напечатанная прибыль, 1,69) -- фикстуры из реальных чисел отчётов 10-K, как защита от повторения ошибки.
К каждому пину есть мутация v4-3xx в tools/mutation_probe.py.
"""
import contextlib
import copy
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import test_valuation_run as T    # noqa: E402
import test_valuation_history as TH    # noqa: E402
import valuation as VAL    # noqa: E402
import valuation_gather as G    # noqa: E402
import valuation_history as H    # noqa: E402
import valuation_rank as RANK    # noqa: E402
import shares_sanity as SS    # noqa: E402
import valuation_v4 as V    # noqa: E402

M = T.M
FILE2 = "mailbox/DECISION_2026-12-10_VALUATION_RULES_v4_ADDENDUM_2.md"

# --- дословные тексты закона (дополнение 2) --------------------------------------------------------------------------------------------
UNREAD = "не рассчитано: число акций не прочитано"                                                                              # п. 1.1
COVER_FAILED = "не рассчитано: число акций в расчёте не согласуется с числом акций на обложке отчёта"                           # п. 1.2
COVER_NOT_RUN = "не рассчитано: число акций нечем проверить (обложка не прочитана)"                                             # п. 1.2
EPS_FAILED = "не рассчитано: прибыль на акцию по расчёту не совпадает с напечатанной в отчёте"                                  # п. 1.3
EPS_NOT_RUN_A = "не рассчитано: прибыль на акцию нечем проверить (нет ни одного года с сопоставимой напечатанной прибылью на акцию)"   # п. 1.3, А
WARNING = ("внимание: показатели отчёта несоразмерны капитализации по расчёту; число акций подтверждено обложкой и напечатанной прибылью "
           "на акцию — проверьте цену, новости и разовые статьи")                                                              # п. 1.4
B_PROPORTION = "не рассчитано: показатели отчёта несоразмерны капитализации, а прибыль на акцию нечем проверить"               # п. 1.4, Б
OFF_LINE = "дополнение 2: не принято"
TITLE = "Проверка числа акций"

_tmp = []


def root_with_file(text="тестовый файл дополнения 2 (в репозиторий не входит)\n"):
    d = tempfile.mkdtemp()
    _tmp.append(d)
    os.makedirs(os.path.join(d, "mailbox"))
    with open(os.path.join(d, FILE2), "w", encoding="utf-8") as fh:
        fh.write(text)
    return d


ROOT_ON = root_with_file()
ROOT_OFF = os.path.join(tempfile.gettempdir(), "consilium_addendum2_off_root_does_not_exist")
ON = G.addendum2_info(root=ROOT_ON)
OFF = G.addendum2_info(root=ROOT_OFF)


def tearDownModule():
    for d in _tmp:
        shutil.rmtree(d, ignore_errors=True)


# ----------------------------------------------------------------------------- сборка входов

def decorate(f, cover=(10 * M,), eps_years=(2023, 2024, 2025), eps_override=None, cover_filed=None):
    """К фактам добавляется напечатанная прибыль на акцию (по умолчанию -- как по расчёту, то есть сходится) и обложка документа последнего ФГ."""
    us = f["facts"]["us-gaap"]
    ni = {r["end"]: r["val"] for r in us["NetIncomeLoss"]["units"]["USD"]}
    sd = {r["end"]: r["val"] for r in us["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"]}
    printed = {y: ni[T.end(y)] / sd[T.end(y)] for y in eps_years}
    printed.update(eps_override or {})
    printed = {y: v for y, v in printed.items() if v is not None}
    if printed:
        us["EarningsPerShareDiluted"] = T.fact_rows(printed, unit="USD/shares")
    if cover:
        f["facts"]["dei"] = {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2026-02-19", "val": v, "accn": T.accn(2025), "fy": 2025, "fp": "FY", "form": "10-K", "filed": cover_filed or T.filed(2025)} for v in cover]}}}
    return f


def facts_a(ni_last=None, shares=10 * M, **kw):
    ni = dict(zip(T.YEARS, [10 * M, 11 * M, 12 * M, 13 * M, 14 * M, 15 * M]))
    if ni_last is not None:
        ni[2025] = ni_last
    f = T.make_facts(NetIncomeLoss=T.fact_rows(ni),
                     WeightedAverageNumberOfDilutedSharesOutstanding=T.fact_rows({y: shares for y in T.YEARS}, unit="shares"))
    return decorate(f, **kw)


def facts_b(**kw):
    return decorate(T.loss_facts(), **kw)


def build(facts, a2=ON, price=15.0, splits=(), inst=None):
    return G.build_inputs("TST", T.AS_OF, facts, T.make_subs(), T.make_rows(price, splits), "NASDAQ", addendum=T.NO_AD, addendum2=copy.deepcopy(a2), addendum3=T.NO_AD3, cover_instance=inst)


def calc(facts, **kw):
    return VAL.compute(build(facts, **kw))


def states(R):
    sc = R["shares_check"]
    return sc["cover"]["state"], sc["printed_eps"]["state"]


def xml_instance(classes, accn=None, doc_type="10-K", end="2025-12-31"):
    """Экземпляр XBRL с обложкой по классам (как *_htm.xml на EDGAR)."""
    ctx = "".join('<xbrli:context id="c%d"><xbrli:entity><xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">%s</xbrldi:explicitMember>'
                  '</xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2026-02-19</xbrli:instant></xbrli:period></xbrli:context>' % (i, c)
                  for i, (c, _) in enumerate(classes))
    facts = "".join('<dei:EntityCommonStockSharesOutstanding contextRef="c%d" unitRef="shares">%s</dei:EntityCommonStockSharesOutstanding>' % (i, v)
                    for i, (_, v) in enumerate(classes))
    xml = ('<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" '
           'xmlns:dei="http://xbrl.sec.gov/dei/2025">%s<dei:DocumentType>%s</dei:DocumentType><dei:DocumentPeriodEndDate>%s</dei:DocumentPeriodEndDate>%s</xbrli:xbrl>'
           % (ctx, doc_type, end, facts))
    return G.parse_instance(xml, accn or T.accn(2025))


# ----------------------------------------------------------------------------- замок по файлу (раздел 3 и порядок дополнения 1)

class TestLock(unittest.TestCase):
    def test_addendum2_info_reads_the_file_like_the_other_locks(self):
        self.assertEqual(OFF, {"file": FILE2, "sha256": None, "accepted": False})
        self.assertTrue(ON["accepted"] and len(ON["sha256"]) == 64 and ON["file"] == FILE2)
        self.assertEqual(G.addendum2_info(), G.addendum2_info(root=G.ROOT))

    def test_state_off_keeps_the_old_behaviour_and_says_not_accepted_in_machine_output(self):
        R = calc(facts_a(cover=(10 * M * 50,)), a2=OFF)          # обложка явно «не сходится», но без файла проверок нет
        self.assertEqual((R["status"], R["answer"] != "NOT_COMPUTED"), ("OK", True))
        self.assertEqual((R["shares_check"]["accepted"], R["shares_check"]["line"], R["shares_check"]["applies"]), (False, OFF_LINE, False))
        self.assertNotIn("shares_check", R["inputs"])                       # входы дополнения не собираются без файла
        self.assertNotIn(TITLE, VAL.render_text(R))                          # текст блока прежний, байт в байт (дополнение 1: тот же порядок)

    def test_state_on_runs_the_checks_and_prints_the_line(self):
        R = calc(facts_a())
        self.assertEqual((R["shares_check"]["accepted"], R["shares_check"]["line"]), (True, "дополнение 2: принято"))
        self.assertEqual(R["shares_check"]["addendum2"]["sha256"], ON["sha256"])
        self.assertEqual(states(R), ("passed", "passed"))
        self.assertIn(TITLE, VAL.render_text(R))

    def test_a_calculation_claiming_the_addendum_without_the_file_is_not_published_and_the_reverse(self):
        R = calc(facts_a())
        self.assertEqual(VAL.can_publish(R, VAL.render_text(R), root=ROOT_ON), (True, []))
        ok, why = VAL.can_publish(R, VAL.render_text(R), root=ROOT_OFF)
        self.assertFalse(ok)
        self.assertIn(VAL.ADDENDUM2_NOT_ACCEPTED, why)
        self.assertEqual(VAL.guarded(R, root=ROOT_OFF)["answer"], "NOT_COMPUTED")
        R0 = calc(facts_a(), a2=OFF)                                          # файл есть, а выход читал «не принято»
        ok, why = VAL.can_publish(R0, VAL.render_text(R0), root=ROOT_ON)
        self.assertIn(VAL.ADDENDUM2_FILE_IGNORED, why)
        I2 = build(facts_a())
        I2["addendum2"]["sha256"] = "0" * 64                                  # sha256 не от файла
        R2 = VAL.compute(I2)
        self.assertIn(VAL.ADDENDUM2_NOT_ACCEPTED, VAL.can_publish(R2, VAL.render_text(R2), root=ROOT_ON)[1])

    def test_property_a_forged_stop_state_in_the_output_does_not_pass_the_guard(self):
        R = calc(facts_a(cover=(10 * M * 50,)))
        self.assertEqual(R["answer"], "NOT_COMPUTED")
        forged = copy.deepcopy(R)
        forged["shares_check"]["stop"] = None
        forged["status"], forged["answer"] = "OK", "BUY"
        ok, why = VAL.can_publish(forged, root=ROOT_ON)
        self.assertFalse(ok)
        self.assertTrue(any("напечатанное не совпадает с пересчётом" in w for w in why))


# ----------------------------------------------------------------------------- п. 1.1: число акций не положительно или не число

class TestSharesRead(unittest.TestCase):
    def refused(self, facts):
        R = calc(facts)
        self.assertEqual((R["status"], R["answer"]), ("NOT_COMPUTED", "NOT_COMPUTED"))
        return R

    def set_shares(self, f, year, val):
        rows = f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"]
        next(r for r in rows if r["end"] == T.end(year))["val"] = val

    def test_property_a_non_positive_share_count_of_any_of_the_newest_three_years_stops_before_any_division_for_both_engines(self):
        for mk in (facts_a, facts_b):
            for year in (2025, 2024, 2023):
                for bad in (0, -5 * M, float("nan")):
                    f = mk()
                    self.set_shares(f, year, bad)
                    R = self.refused(f)
                    self.assertTrue(R["refusal"]["reason"].startswith(UNREAD), (mk.__name__, year, bad, R["refusal"]))
                    self.assertEqual(R["refusal"]["refused"], "SHARES_UNREAD")
                    self.assertIsNone(R["shares_check"]["cover"])             # проверки обложки и прибыли даже не начинались: деления не было

    def test_property_an_older_year_with_non_positive_or_non_numeric_shares_is_not_a_refusal_and_is_printed_and_never_divided_by(self):
        for mk in (facts_a, facts_b):
            for year in (2022, 2021, 2020):
                for bad, kind in ((0, "ноль"), (-5 * M, "отрицательное"), (float("nan"), "не число")):
                    f = mk()
                    self.set_shares(f, year, bad)
                    R = calc(f)
                    sc = R["shares_check"]
                    self.assertNotEqual((R["refusal"] or {}).get("refused"), "SHARES_UNREAD", (mk.__name__, year, bad))
                    self.assertEqual([(x["fy_end"], x["kind"]) for x in sc["early_unread"]], [(T.end(year), kind)])
                    if bad == bad:
                        self.assertEqual(sc["early_unread"][0]["value"], bad)         # в машинном выходе -- исходное значение
                    self.assertIn("число акций за %s год не прочитано" % year, VAL.render_text(R))
                    self.assertIn("величины на акцию за эти годы не определены", VAL.render_text(R))
                    i = 2025 - year
                    ctx = VAL._context(build(f))
                    self.assertIsNone(ctx["eps"][i])                                  # величины на акцию этого года не определены
                    self.assertIsNone(ctx["rev_ps"][i])
                    self.assertIsNone(ctx["s_adj"][i])                                # год не участвует ни в одном темпе и ни в п. 4.7

    def test_the_older_unread_years_are_listed_together_with_the_raw_values(self):
        f = facts_a()
        self.set_shares(f, 2021, 0)
        self.set_shares(f, 2020, 0)
        R = calc(f)
        self.assertEqual([(x["fy_end"], x["value"]) for x in R["shares_check"]["early_unread"]], [(T.end(2021), 0), (T.end(2020), 0)])
        self.assertIn("число акций за 2021, 2020 годы не прочитано (в данных ноль): величины на акцию за эти годы не определены", VAL.render_text(R))

    def test_the_year_three_back_is_the_first_of_the_older_years(self):
        f = facts_a()
        self.set_shares(f, 2022, 0)
        R = calc(f)
        self.assertEqual([x["fy_end"] for x in R["shares_check"]["early_unread"]], [T.end(2022)])

    def test_clean_shares_print_no_early_line_and_without_the_file_nothing_is_printed(self):
        R = calc(facts_a())
        self.assertEqual(R["shares_check"]["early_unread"], [])
        self.assertNotIn("не прочитано (", VAL.render_text(R))
        f = facts_a()
        self.set_shares(f, 2021, 0)
        R = calc(f, a2=OFF)
        self.assertNotIn("величины на акцию за эти годы не определены", VAL.render_text(R))

    def test_a_share_count_that_is_not_a_number_in_a_calculation_year_stops_with_the_same_words(self):
        f = facts_a()
        rows = f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"]
        next(r for r in rows if r["end"] == T.end(2024))["val"] = float("nan")
        R = calc(f)
        self.assertTrue(R["refusal"]["reason"].startswith(UNREAD))

    def test_shares_of_the_newest_three_years_missing_are_unread_too(self):
        f = facts_a()
        us = f["facts"]["us-gaap"]
        us["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"] = [
            r for r in us["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"] if r["end"] != T.end(2024)]
        R = calc(f)
        self.assertTrue(R["refusal"]["reason"].startswith(UNREAD))

    def test_without_the_addendum_the_old_reading_is_kept(self):
        f = facts_a()
        rows = f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"]
        next(r for r in rows if r["end"] == T.end(2024))["val"] = 0
        R = calc(f, a2=OFF)
        self.assertNotEqual(R["refusal"] and R["refusal"].get("refused"), "SHARES_UNREAD")


# ----------------------------------------------------------------------------- п. 1.2: «обложка»

class TestCover(unittest.TestCase):
    def check(self, mk, cover, **kw):
        return calc(mk(cover=cover, **kw))

    def test_property_the_limits_one_third_and_three_are_inclusive_and_just_outside_fails_for_both_engines(self):
        # S0 = 10 млн. Отношение S0 / сумма обложки
        for mk in (facts_a, facts_b):
            for cover, want in ((3_333_334, "passed"), (3_333_333, "failed"),       # 10 / 3 333 334 < 3 ... граница сверху: 3 333 333,33
                                (30 * M, "passed"), (30 * M + 1, "failed")):          # граница снизу: ровно 1/3
                R = self.check(mk, (cover,))
                self.assertEqual(R["shares_check"]["cover"]["state"], want, (mk.__name__, cover, R["shares_check"]["cover"]["ratio"]))
                if want == "failed":
                    self.assertEqual((R["answer"], R["refusal"]["reason"]), ("NOT_COMPUTED", COVER_FAILED))

    def test_exactly_three_and_exactly_one_third_pass(self):
        R = calc(facts_a(shares=9 * M, cover=(3 * M,)))           # 9 млн / 3 млн = ровно 3
        self.assertEqual(R["shares_check"]["cover"]["state"], "passed")
        self.assertEqual(R["shares_check"]["cover"]["ratio"], 3.0)
        R = calc(facts_a(shares=9 * M, cover=(3 * M - 1,)))
        self.assertEqual(R["shares_check"]["cover"]["state"], "failed")
        R = calc(facts_a(shares=9 * M, cover=(27 * M,)))          # 9 / 27 = ровно 1/3
        self.assertEqual(R["shares_check"]["cover"]["state"], "passed")
        R = calc(facts_a(shares=9 * M, cover=(27 * M + 1,)))
        self.assertEqual(R["shares_check"]["cover"]["state"], "failed")

    def test_the_sum_of_all_classes_is_used_not_the_largest_or_the_first(self):
        inst = xml_instance([("us-gaap:CommonClassAMember", 6 * M), ("us-gaap:CommonClassBMember", 6 * M), ("us-gaap:CommonClassCMember", 6 * M)])
        R = calc(facts_a(cover=None), inst=inst)             # сумма 18 млн: 10/18 -- в пределах; наибольший класс 6 млн дал бы 1,67 -- тоже в пределах, поэтому сверяем само отношение
        ck = R["shares_check"]["cover"]
        self.assertAlmostEqual(ck["ratio"], 10 / 18)
        self.assertEqual(ck["sum"], 18 * M)
        self.assertEqual([(c["class"].split(":")[-1], c["raw"]) for c in ck["classes"]],
                         [("CommonClassAMember", 6 * M), ("CommonClassBMember", 6 * M), ("CommonClassCMember", 6 * M)])    # два равных класса не схлопнулись

    def test_a_class_with_zero_shares_on_the_cover_is_a_read_value_not_a_missing_cover(self):
        inst = xml_instance([("us-gaap:CommonClassAMember", 10 * M), ("us-gaap:CommonClassCMember", 0)])
        R = calc(facts_a(cover=None), inst=inst)
        self.assertEqual(R["shares_check"]["cover"]["state"], "passed")

    def test_cover_not_read_is_not_executed_and_not_executed_is_not_passed_for_both_engines(self):
        for mk in (facts_a, facts_b):
            R = calc(mk(cover=None))
            self.assertEqual(R["shares_check"]["cover"]["state"], "not_run")
            self.assertNotEqual(R["shares_check"]["cover"]["state"], "passed")
            self.assertEqual((R["answer"], R["refusal"]["reason"], R["refusal"]["refused"]), ("NOT_COMPUTED", COVER_NOT_RUN, "SHARES_COVER_NOT_RUN"))

    def test_a_cover_of_another_document_is_not_the_cover_of_the_calculation(self):
        inst = xml_instance([("us-gaap:CommonClassAMember", 10 * M)], accn=T.accn(2024))       # экземпляр прошлого документа
        R = calc(facts_a(cover=None), inst=inst)
        self.assertEqual(R["shares_check"]["cover"]["state"], "not_run")
        self.assertEqual(R["shares_check"]["cover"]["refusal"]["refused"], "ACCN_MISMATCH")
        self.assertEqual(R["refusal"]["reason"], COVER_NOT_RUN)

    def test_companyfacts_rows_of_another_document_are_not_the_cover(self):
        f = facts_a()
        for r in f["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"]:
            r["accn"] = T.accn(2024)
        self.assertEqual(calc(f)["shares_check"]["cover"]["state"], "not_run")

    def test_both_values_are_brought_to_one_split_basis(self):
        # сплит 10:1 ПОСЛЕ подачи отчёта: S0 = 100 млн; на обложке (до сплита) 10 млн -> 100 млн; отношение 1, а не 10
        R = calc(facts_a(), splits=(("2026-06-01", 10.0),))
        ck = R["shares_check"]["cover"]
        self.assertEqual((ck["state"], ck["split_factor"], ck["s0"]), ("passed", 10.0, 100 * M))
        self.assertAlmostEqual(ck["ratio"], 1.0)
        self.assertEqual(ck["classes"][0]["raw"], 10 * M)
        self.assertEqual(ck["classes"][0]["adjusted"], 100 * M)
        R = calc(facts_a(cover=(100 * M,)), splits=(("2026-06-01", 10.0),))     # на обложке уже 100 млн (до сплита): после сплита 1 млрд, отношение 0,1
        self.assertEqual(R["shares_check"]["cover"]["state"], "failed")

    def test_case_FOUR_the_cover_catches_a_single_class_in_the_diluted_count(self):
        """FOUR (10-K 0001794669-26-000010): в «разводнённом числе акций» стоит малый класс C (1 333 686), на обложке всего 81 239 315 акций."""
        ni = {2020: 20 * M, 2021: 40 * M, 2022: 60 * M, 2023: 86 * M, 2024: 230 * M, 2025: 119 * M}
        sh = {2020: 2_000_000, 2021: 2_000_000, 2022: 2_000_000, 2023: 1_942_054, 2024: 1_668_826, 2025: 1_333_686}
        f = T.make_facts(NetIncomeLoss=T.fact_rows(ni), WeightedAverageNumberOfDilutedSharesOutstanding=T.fact_rows(sh, unit="shares"),
                         NetCashProvidedByUsedInOperatingActivities=T.fact_rows({y: 300 * M for y in T.YEARS}))
        decorate(f, cover=(81_239_315,), eps_years=())          # напечатанной прибыли без разреза по классам в отчёте FOUR нет
        R = calc(f, price=41.5)
        self.assertEqual(R["answer"], "NOT_COMPUTED")
        self.assertEqual(R["refusal"]["reason"], COVER_FAILED)
        self.assertAlmostEqual(R["shares_check"]["cover"]["ratio"], 1_333_686 / 81_239_315)
        self.assertLess(R["shares_check"]["cover"]["ratio"], 0.017)
        self.assertNotIn("цена покупки", VAL.render_text(R).split("\n")[2])
        self.assertTrue(R["shares_check"]["proportion"]["fired"])    # NI 119 млн против капитализации 41,5 × 1 333 686 ≈ 55 млн (п. 1.4): признак есть, но расчёт остановлен проверкой 1.2
        R0 = calc(f, price=41.5, a2=OFF)                              # без файла дополнения -- прежнее поведение: оценка печатается (это и есть дефект, которого дополнение не допускает)
        self.assertNotEqual(R0["answer"], "NOT_COMPUTED")


# ----------------------------------------------------------------------------- п. 1.3: «напечатанная прибыль на акцию»

class TestPrintedEps(unittest.TestCase):
    """Расчётная прибыль на акцию последнего года = ni_last / 10 млн; напечатанная задаётся явно."""
    def run_case(self, ni_last, printed, mk=facts_a, years=(2025,)):
        f = mk(ni_last=ni_last, eps_override={y: printed for y in years}) if mk is facts_a else None
        return calc(f)

    def test_property_limits_0_90_and_1_10_are_inclusive_and_just_outside_fails(self):
        for ni_last, want in ((9 * M, "passed"), (9 * M - 1, "failed"), (11 * M, "passed"), (11 * M + 1, "failed")):      # напечатанная 1,00; расчёт ni/10 млн
            R = self.run_case(ni_last, 1.0)
            self.assertEqual(R["shares_check"]["printed_eps"]["state"], want, (ni_last, R["shares_check"]["printed_eps"]["years"][0]["ratio"]))
            if want == "failed":
                self.assertEqual((R["answer"], R["refusal"]["reason"], R["refusal"]["refused"]), ("NOT_COMPUTED", EPS_FAILED, "SHARES_EPS_FAILED"))

    def test_each_of_the_three_last_years_is_checked_and_one_failing_year_is_enough(self):
        for year in (2025, 2024, 2023):
            f = facts_a(eps_override={year: 5.0})             # в этом году напечатано 5,00 при расчётных 1,3…1,5
            R = calc(f)
            self.assertEqual(R["shares_check"]["printed_eps"]["state"], "failed", year)
            bad = [y["end"] for y in R["shares_check"]["printed_eps"]["years"] if y["checked"] and not y["ok"]]
            self.assertEqual(bad, [T.end(year)])
        R = calc(facts_a(eps_override={2022: 9.0}))           # четвёртый год назад -- вне трёх последних
        self.assertEqual(R["shares_check"]["printed_eps"]["state"], "passed")

    def test_different_signs_fail_in_both_directions(self):
        R = calc(facts_a(eps_override={2025: -1.5}))          # расчёт +1,5, напечатано −1,5
        self.assertEqual((R["shares_check"]["printed_eps"]["state"], R["shares_check"]["printed_eps"]["years"][0]["sign_differs"]), ("failed", True))
        R = calc(facts_b(eps_override={2025: 1.0}))           # расчёт −1,0, напечатано +1,0
        self.assertEqual((R["shares_check"]["printed_eps"]["state"], R["refusal"]["reason"]), ("failed", EPS_FAILED))

    def test_a_year_with_printed_below_0_05_in_absolute_value_is_not_checked_and_0_05_is(self):
        R = calc(facts_a(eps_override={2025: 0.0499}))
        ep = R["shares_check"]["printed_eps"]
        self.assertEqual([y["checked"] for y in ep["years"]], [False, True, True])
        self.assertEqual(ep["state"], "passed")               # непроверенный год не краснеет, остальные сходятся
        R = calc(facts_a(eps_override={2025: 0.05}))
        self.assertEqual([y["checked"] for y in R["shares_check"]["printed_eps"]["years"]], [True, True, True])
        self.assertEqual(R["shares_check"]["printed_eps"]["state"], "failed")      # 1,5 / 0,05 = 30
        R = calc(facts_a(eps_override={2025: -0.0499}))
        self.assertFalse(R["shares_check"]["printed_eps"]["years"][0]["checked"])

    def test_no_checked_year_is_not_executed_engine_a_stops_with_its_words_engine_b_goes_on_and_says_so(self):
        for printed in ({}, {2025: 0.01, 2024: 0.02, 2023: 0.03}):          # нет вовсе / все по модулю меньше 0,05
            ra = calc(facts_a(eps_years=(), eps_override=printed))
            self.assertEqual(ra["shares_check"]["printed_eps"]["state"], "not_run")
            self.assertEqual((ra["answer"], ra["refusal"]["reason"], ra["refusal"]["refused"]), ("NOT_COMPUTED", EPS_NOT_RUN_A, "SHARES_EPS_NOT_RUN"))
            rb = calc(facts_b(eps_years=(), eps_override=printed))
            self.assertEqual(rb["shares_check"]["printed_eps"]["state"], "not_run")
            self.assertEqual(rb["status"], "OK")                                   # движок Б продолжает
            self.assertIn(V.SH_EPS_NOT_RUN_B_NOTE, VAL.render_text(rb))            # и это печатается
            self.assertIn("не выполнена", [l for l in VAL.render_text(rb).split("\n") if l.startswith(TITLE)][0])

    def test_not_executed_and_failed_are_distinguishable_in_machine_output_and_text(self):
        nr = calc(facts_a(eps_years=()))
        fl = calc(facts_a(eps_override={2025: 5.0}))
        self.assertNotEqual(nr["shares_check"]["printed_eps"]["state"], fl["shares_check"]["printed_eps"]["state"])
        self.assertNotEqual(nr["refusal"]["reason"], fl["refusal"]["reason"])
        line = lambda R: [l for l in VAL.render_text(R).split("\n") if l.startswith(TITLE)][0]     # noqa: E731
        self.assertIn("напечатанная прибыль на акцию — не выполнена", line(nr))
        self.assertIn("напечатанная прибыль на акцию — не пройдена", line(fl))

    def test_several_printed_values_for_one_year_are_not_guessed_the_year_is_not_checked_the_candidates_are_kept(self):
        """п. 1.1: расходящиеся значения без правила выбора -- «не прочитано»: год не проверен, кандидаты в машинном выходе; остальные годы проверяются."""
        f = facts_a()
        rows = f["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"]["USD/shares"]
        rows.append(dict(next(r for r in rows if r["end"] == T.end(2025)), val=99.0))
        R = calc(f)
        y = R["shares_check"]["printed_eps"]["years"]
        self.assertTrue(y[0]["ambiguous"])
        self.assertFalse(y[0]["checked"])
        self.assertEqual(len(y[0]["printed_all"]), 2)                          # кандидаты сохранены
        self.assertIn("99.0", [str(v) for v in y[0]["printed_all"]])
        self.assertTrue(y[1]["checked"] and y[2]["checked"])                    # остальные годы проверены
        self.assertEqual(R["shares_check"]["printed_eps"]["state"], "passed")
        self.assertIn("правила выбора", [l for l in VAL.render_text(R).split("\n") if l.startswith(TITLE)][0])   # причина года печатается

    def test_case_CELH_the_computed_eps_is_1_69_times_the_printed_one(self):
        """CELH (10-K 0001341766-26-000024): прибыль 107 999 000 $ делится на 254 911 000 акций; напечатано 0,25 (после дивидендов по привилегированным)."""
        ni = {2020: 50 * M, 2021: 80 * M, 2022: 100 * M, 2023: 226_801_000, 2024: 145_074_000, 2025: 107_999_000}
        sh = {2020: 230 * M, 2021: 232 * M, 2022: 234 * M, 2023: 236_964_000, 2024: 237_404_000, 2025: 254_911_000}
        f = T.make_facts(NetIncomeLoss=T.fact_rows(ni), WeightedAverageNumberOfDilutedSharesOutstanding=T.fact_rows(sh, unit="shares"),
                         NetCashProvidedByUsedInOperatingActivities=T.fact_rows({y: 300 * M for y in T.YEARS}))
        decorate(f, cover=(256_975_993,), eps_years=(), eps_override={2025: 0.25, 2024: 0.45, 2023: 0.77})
        R = calc(f, price=35.1)
        self.assertEqual((R["answer"], R["refusal"]["reason"]), ("NOT_COMPUTED", EPS_FAILED))
        self.assertAlmostEqual(R["shares_check"]["printed_eps"]["years"][0]["ratio"], (107_999_000 / 254_911_000) / 0.25)
        self.assertAlmostEqual(R["shares_check"]["printed_eps"]["years"][0]["ratio"], 1.69, places=2)
        self.assertEqual(R["shares_check"]["cover"]["state"], "passed")          # обложка у CELH в порядке: остановка именно по п. 1.3
        self.assertEqual(calc(f, price=35.1, a2=OFF)["status"], "OK")             # без файла -- прежний ответ


# ----------------------------------------------------------------------------- п. 1.4: «несоразмерно капитализации»

class TestProportion(unittest.TestCase):
    """Капитализация = цена × S0 = цена × 10 млн. Движок А: чистая прибыль года -- ni_last, поток -- ocf − 3 млн, выручка -- rev."""
    def case(self, price=1.0, ni_last=9 * M, ocf=11 * M, rev=161 * M, mk=facts_a):
        ni = dict(zip(T.YEARS, [10 * M, 11 * M, 12 * M, 13 * M, 14 * M, ni_last]))
        f = T.make_facts(NetIncomeLoss=T.fact_rows(ni),
                         NetCashProvidedByUsedInOperatingActivities=T.fact_rows({y: ocf for y in T.YEARS}),
                         RevenueFromContractWithCustomerExcludingAssessedTax=T.fact_rows(dict(zip(T.YEARS, [100 * M, 110 * M, 121 * M, 133 * M, 146 * M, rev]))))
        return calc(decorate(f), price=price)

    def test_each_of_the_three_conditions_alone_fires_and_the_warning_stands_next_to_the_answer(self):
        # кап. = 10 млн. Прибыль 9, поток 8, выручка 161 -- ничего не срабатывает
        R = self.case()
        self.assertEqual((R["shares_check"]["proportion"]["fired"], R["status"]), (False, "OK"))
        self.assertNotIn(WARNING, VAL.render_text(R))
        for name, kw in (("net_income", dict(ni_last=10 * M + 1)),                     # прибыль 10 000 001 > 10 000 000
                         ("fcf", dict(ocf=13 * M + 1)),                                 # поток 10 000 001 > 10 000 000
                         ("revenue", dict(rev=200 * M + 1))):                           # выручка > 20 × 10 млн
            R = self.case(**kw)
            conds = R["shares_check"]["proportion"]["conditions"]
            self.assertTrue(R["shares_check"]["proportion"]["fired"], name)
            self.assertEqual([k for k, v in conds.items() if v], [name], name)
            self.assertEqual(R["status"], "OK")                                          # п. 1.4: не отказ, расчёт продолжается
            lines = VAL.render_text(R).split("\n")
            ans = next(i for i, l in enumerate(lines) if l.startswith("ОТВЕТ:"))
            self.assertEqual(lines[ans + 1], WARNING, name)                              # рядом с ответом, дословно

    def test_property_each_condition_is_strict_equal_to_the_limit_does_not_fire(self):
        for kw in (dict(ni_last=10 * M), dict(ocf=13 * M), dict(rev=200 * M)):
            R = self.case(**kw)
            self.assertFalse(R["shares_check"]["proportion"]["fired"], kw)

    def test_the_flag_does_not_change_the_answer_numbers(self):
        a, b = self.case(price=1.0, ni_last=10 * M + 1), self.case(price=1.0, ni_last=10 * M + 1)
        self.assertEqual(a["steps"]["V"], b["steps"]["V"])
        self.assertEqual(a["answer"], b["answer"])

    def test_engine_b_flag_with_check_1_3_executed_goes_on_with_the_warning(self):
        f = facts_b()
        R = calc(f, price=0.5)                       # капитализация 5 млн, выручка 30 млн -- 20 капитализаций = 100 млн; прибыль −10 -- нет; поток −8 нет; выручка нет
        self.assertFalse(R["shares_check"]["proportion"]["fired"])
        R = calc(f, price=0.1)                       # капитализация 1 млн: 20 капитализаций = 20 млн < выручки 30 млн
        self.assertTrue(R["shares_check"]["proportion"]["fired"])
        self.assertEqual((R["status"], R["shares_check"]["printed_eps"]["state"]), ("OK", "passed"))
        self.assertIn(WARNING, VAL.render_text(R))

    def test_engine_b_flag_with_check_1_3_not_executed_stops_with_its_words(self):
        f = facts_b(eps_years=())
        R = calc(f, price=0.1)
        self.assertEqual((R["answer"], R["refusal"]["reason"], R["refusal"]["refused"]), ("NOT_COMPUTED", B_PROPORTION, "SHARES_PROPORTION_NOT_CHECKED"))
        R = calc(f, price=0.5)                       # признака нет -- расчёт продолжается, «не выполнена» печатается
        self.assertEqual(R["status"], "OK")

    def test_engine_a_flag_with_check_1_3_not_executed_stops_by_the_check_not_by_the_flag(self):
        R = calc(facts_a(eps_years=()), price=0.1)
        self.assertEqual(R["refusal"]["reason"], EPS_NOT_RUN_A)


# ----------------------------------------------------------------------------- п. 1.5: остановка

class TestStop(unittest.TestCase):
    def stopped(self):
        return calc(facts_a(cover=(10 * M * 50,)), price=15.0)

    def test_a_failed_check_prints_no_valuation_no_buy_price_no_answer_in_any_surface(self):
        R = self.stopped()
        self.assertEqual((R["status"], R["answer"], R["answer_text"]), ("NOT_COMPUTED", "NOT_COMPUTED", COVER_FAILED))
        self.assertEqual((R["steps"], R["lines"], R["portfolio"]), ({}, [], None))
        t = VAL.render_text(R)
        self.assertIn("ОТВЕТ: Не рассчитано. Причина: число акций в расчёте не согласуется с числом акций на обложке отчёта", t)
        for bad in ("цена покупки", "Оценка:", "Покупать", "Ждать", "Не покупать"):
            self.assertNotIn(bad, t)
        self.assertIn(TITLE, t)
        self.assertIn("обложка — не пройдена", t)

    def test_stop_applies_to_both_engines_and_to_every_non_passing_state_of_the_required_checks(self):
        cases = [(facts_a, dict(cover=(500 * M,))), (facts_b, dict(cover=(500 * M,))),            # обложка не пройдена
                 (facts_a, dict(cover=None)), (facts_b, dict(cover=None)),                      # обложка не выполнена
                 (facts_a, dict(eps_override={2025: 9.0})), (facts_b, dict(eps_override={2025: 9.0})),   # печатная не пройдена
                 (facts_a, dict(eps_years=()))]                                                 # печатная не выполнена: А
        for mk, kw in cases:
            R = calc(mk(**kw))
            self.assertEqual((R["status"], R["answer"]), ("NOT_COMPUTED", "NOT_COMPUTED"), (mk.__name__, kw))
            self.assertTrue(R["refusal"]["refused"] in V.SHARES_REFUSALS)

    def test_engine_b_goes_on_when_1_3_is_only_not_executed_and_1_2_passed(self):
        R = calc(facts_b(eps_years=()))
        self.assertEqual((R["status"], R["engine"]), ("OK", "B"))
        self.assertTrue(R["answer"].startswith("SPEC_"))

    def test_the_company_is_not_in_the_list_and_the_reason_is_printed(self):
        R = self.stopped()
        self.assertIn("shares_check_stop", R["rank_record"])
        rec = R["rank_record"]
        others = [dict(rec, ticker=t, op_income=oi, market_cap=mc, marks=[], shares_check_stop=None) for t, oi, mc in (("AAA", 9e6, 90e6), ("BBB", 8e6, 100e6))]
        ranking = V.rank_list([rec] + others, T.AS_OF)
        self.assertEqual([x["ticker"] for x in ranking["ranked"]], ["AAA", "BBB"])
        why = {x["ticker"]: x["reason"] for x in ranking["excluded"]}
        self.assertEqual(why["TST"], "не вошла: число акций в расчёте не согласуется с числом акций на обложке отчёта")
        self.assertEqual(V.place_line(ranking, "TST", "2025"), "место в списке: не посчитано (%s)" % why["TST"])
        self.assertIn(why["TST"], VAL.render_text(R))            # место в блоке оценки
        md = RANK.markdown_table(ranking, [rec] + others, [], T.AS_OF)
        self.assertIn("- TST: " + why["TST"], md)
        self.assertNotIn("| TST |", md)

    def test_the_rank_command_reads_the_stopped_calculation_from_files(self):
        R = self.stopped()
        ok = calc(facts_a())
        with tempfile.TemporaryDirectory() as d:
            for tk, X in (("STOP", R), ("GOOD", ok)):
                X = copy.deepcopy(X)
                X["rank_record"]["ticker"] = tk
                with open(os.path.join(d, "%s_2026-12-08_valuation.json" % tk), "w", encoding="utf-8") as fh:
                    json.dump(X, fh, ensure_ascii=False)
            recs, missing = RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)
            ranking = V.rank_list(recs, T.AS_OF)
        self.assertEqual([x["ticker"] for x in ranking["ranked"]], ["GOOD"])
        self.assertEqual(dict((x["ticker"], x["reason"]) for x in RANK.excluded_items(ranking, missing) and [{"ticker": a, "reason": b} for a, b in RANK.excluded_items(ranking, missing)])["STOP"],
                         "не вошла: " + COVER_FAILED[len("не рассчитано: "):])

    def test_the_recalculation_on_a_new_price_keeps_the_stop(self):
        R = calc(facts_a())
        px = G.price_fact({"2026-12-09": (16.0, 1.0)}, "2026-12-09", "TST")
        R2, ref = VAL.recalc_on_price(R, px, "2026-12-09", T.make_subs(), [])
        self.assertIsNone(ref)
        self.assertEqual(R2["answer"] != "NOT_COMPUTED", True)
        Rs = self.stopped()
        R3, ref = VAL.recalc_on_price(Rs, px, "2026-12-09", T.make_subs(), [])
        self.assertEqual((R3["answer"], R3["refusal"]["reason"]), ("NOT_COMPUTED", COVER_FAILED))

    def test_the_stopped_output_passes_the_publication_guard_and_a_non_stopped_one_with_a_failed_state_does_not(self):
        R = self.stopped()
        self.assertEqual(VAL.can_publish(R, VAL.render_text(R), root=ROOT_ON), (True, []))
        forged = copy.deepcopy(R)
        forged["answer"], forged["status"] = "BUY", "OK"
        self.assertFalse(VAL.can_publish(forged, root=ROOT_ON)[0])


# ----------------------------------------------------------------------------- п. 1.6: строка и машинный выход

class TestOutput(unittest.TestCase):
    def test_the_line_has_each_check_with_ratio_the_cover_document_and_the_shares_by_class(self):
        inst = xml_instance([("us-gaap:CommonClassAMember", 6 * M), ("us-gaap:CommonClassBMember", 4 * M)])
        R = calc(facts_a(cover=None), inst=inst)
        line = [l for l in VAL.render_text(R).split("\n") if l.startswith(TITLE)]
        self.assertEqual(len(line), 1)
        line = line[0]
        for part in ("обложка — пройдена", "отношение 1,0000", T.accn(2025), "CommonClassA 6 000 000", "CommonClassB 4 000 000", "сумма 10 000 000",
                     "число акций в расчёте 10 000 000", "напечатанная прибыль на акцию — пройдена", "2025 — пройден: по расчёту 1,5000, напечатано 1,5000, отношение 1,0000", "признак несоразмерности: нет"):
            self.assertIn(part, line)

    def test_the_line_is_printed_always_when_the_addendum_is_accepted_even_for_a_stopped_or_refused_calculation(self):
        for R in (calc(facts_a(cover=None)), calc(facts_a(cover=(500 * M,))), calc(facts_b()), calc(facts_a(), price=15.0)):
            self.assertEqual(len([l for l in VAL.render_text(R).split("\n") if l.startswith(TITLE)]), 1)
        I = build(facts_a())
        I["price"] = G.refusal("NO_PRICES", "цены закрытия не получены")       # остановлен раньше (нет цены) -- строка названа, а не молчит
        R = VAL.compute(I)
        self.assertIn("не выполнялась", [l for l in VAL.render_text(R).split("\n") if l.startswith(TITLE)][0])

    def test_machine_output_keeps_raw_values_units_dates_split_conversion_and_ratios(self):
        R = calc(facts_a(), splits=(("2026-06-01", 10.0),))
        sc = R["shares_check"]
        ck, ep = sc["cover"], sc["printed_eps"]
        self.assertEqual((ck["doc_accn"], ck["doc_filed"], ck["split_factor"], ck["limits"]), (T.accn(2025), T.filed(2025), 10.0, [1 / 3, 3.0]))
        self.assertEqual((ck["classes"][0]["raw"], ck["classes"][0]["adjusted"], ck["s0"], ck["sum"]), (10 * M, 100 * M, 100 * M, 100 * M))
        self.assertEqual(ep["limits"], [0.9, 1.1])
        y = ep["years"][0]
        self.assertEqual((y["end"], y["accn"], y["net_income"], y["diluted_shares_raw"], y["printed"]), (T.end(2025), T.accn(2025), 15 * M, 10 * M, 1.5))
        self.assertEqual((y["computed"], y["ratio"], y["checked"], y["ok"]), (1.5, 1.0, True, True))
        self.assertEqual(R["inputs"]["shares_check"]["cover_accn"], T.accn(2025))
        json.dumps(R)

    def test_every_surface_that_prints_the_answer_carries_the_stop_and_the_warning(self):
        R = calc(facts_a(), price=0.5)                          # капитализация 5 млн < прибыли 15 млн
        self.assertTrue(R["shares_check"]["proportion"]["fired"])
        self.assertIn(WARNING, VAL.render_text(R))                                  # отчёт и текст для Telegram (тот же блок *_valuation.txt)
        self.assertEqual(R["shares_check"]["proportion"]["line"], WARNING)          # машинный выход
        self.assertEqual(VAL.can_publish(R, VAL.render_text(R), root=ROOT_ON), (True, []))
        jtext, ttext = VAL.render_outputs(R, root=ROOT_ON)
        self.assertIn(WARNING, ttext)
        self.assertEqual(json.loads(jtext)["shares_check"]["proportion"]["line"], WARNING)


# ----------------------------------------------------------------------------- п. 3.3: история и закрепление

class TestHistory(unittest.TestCase):
    def hfacts_with(self, cover, cover_accn=None, cover_filed=None, eps=True):
        f = TH.hfacts()
        if eps:
            ni = {r["end"]: r["val"] for r in f["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]}
            f["facts"]["us-gaap"]["EarningsPerShareDiluted"] = TH.rows_for({y: ni[TH.fy_end(y)] / (10 * M) for y in range(2012, 2026)}, unit="USD/shares")
        if cover:
            f["facts"]["dei"] = {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
                {"end": "%d-02-19" % (y + 1), "val": v, "accn": TH.accn(y), "fy": y, "fp": "FY", "form": "10-K", "filed": "%d-02-20" % (y + 1)}
                for y, v in cover.items()]}}}
        return f

    def cell(self, f, D=H.D1, a2=ON):
        with mock.patch.object(G, "addendum2_info", return_value=a2):
            return TH.cell(D, facts=f)

    def test_the_checks_work_on_a_past_date_through_the_working_calculation(self):
        good = {y: 10 * M for y in range(2012, 2026)}
        r, I, att = self.cell(self.hfacts_with(good))
        self.assertTrue(att["ok"], att)
        self.assertEqual(r["group"] in H.ANSWER_GROUPS, True, r["reasons"])
        bad = dict(good)
        bad[2020] = 900 * M                                          # документ последнего ФГ на D1 (2021-12-31): обложка 900 млн при S0 10 млн
        r, I, att = self.cell(self.hfacts_with(bad))
        self.assertEqual(r["group"], H.G_NC)
        self.assertIn(COVER_FAILED, [x["reason"] for x in r["reasons"]])

    def test_the_cover_and_the_printed_eps_come_only_from_the_10k_filed_strictly_before_D(self):
        # обложка последнего 10-K (2021 г., ФГ 2020 подан 2021-02-20) отсутствует; обложка более позднего документа есть, но подана после D -- её читать нельзя
        f = self.hfacts_with({y: 10 * M for y in range(2021, 2026)})
        r, I, att = self.cell(f)
        self.assertEqual(I["shares_check"]["cover_accn"], TH.accn(2020))
        self.assertTrue(G.is_ref(I["shares_check"]["cover"]))
        self.assertEqual(r["group"], H.G_NC)
        self.assertIn(COVER_NOT_RUN, [x["reason"] for x in r["reasons"]])
        for y in I["shares_check"]["printed_eps"]:
            if y["end"]:
                self.assertTrue(y["end"] <= "2020-12-31")             # напечатанная -- только из документов, поданных раньше D
        self.assertTrue(all(x["accn"] is None or x["accn"] <= TH.accn(2020) for x in I["shares_check"]["printed_eps"]))

    def test_the_cell_without_the_addendum_is_the_old_cell(self):
        f = self.hfacts_with({y: 900 * M for y in range(2012, 2026)})
        r, I, att = self.cell(f, a2=OFF)
        self.assertNotIn("shares_check", I)
        self.assertIn(r["group"], H.ANSWER_GROUPS)

    def test_a_stopped_engine_B_keeps_the_stop_reason_in_the_row(self):
        f = TH.hfacts(ni={y: -5 * M for y in range(2012, 2026)})
        f["facts"]["dei"] = {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2021-02-19", "val": 900 * M, "accn": TH.accn(2020), "fy": 2020, "fp": "FY", "form": "10-K", "filed": "2021-02-20"}]}}}
        r, I, att = self.cell(f)
        self.assertIn(COVER_FAILED, [x["reason"] for x in r["reasons"]])


class TestReport(unittest.TestCase):
    """Режим отчёта сверки tools/shares_sanity.py --addendum2-report: «до» и «после» считает рабочий расчёт, не отдельный код."""

    def case(self, facts, inst=None):
        I = build(facts, a2=OFF)                 # входы «как лежат в базе»: без входов дополнения 2
        self.assertNotIn("shares_check", I)
        return SS.compare_one("TST", I, facts, inst), I

    def test_the_answer_after_is_the_answer_of_the_working_calculation_and_a_changed_answer_is_named_with_its_point(self):
        f = facts_a(cover=(10 * M * 100,))        # на обложке в 100 раз больше акций, чем в расчёте
        c, I = self.case(f)
        self.assertEqual(c["before"], VAL.compute(build(f, a2=OFF))["answer"])
        self.assertEqual(c["after"], "NOT_COMPUTED")
        self.assertEqual(c["stop"]["refused"], "SHARES_COVER_FAILED")
        text = SS.build_report([c], {"TST": (I, f)}, "cmd", "abc", [])
        self.assertIn("Ответ меняется у: TST (%s → NOT_COMPUTED, п. 1.2)" % c["before"], text)
        self.assertIn("**ИЗМЕНИЛСЯ**", text)
        self.assertIn("### TST", text)                                    # у компании с изменившимся ответом есть блок исходных значений
        self.assertIn("`dei:EntityCommonStockSharesOutstanding`", text)
        self.assertIn("Команда: `cmd`", text)
        self.assertIn("`abc`", text)

    def test_a_clean_company_does_not_change_and_has_no_detail_block(self):
        f = facts_a()
        c, I = self.case(f)
        self.assertEqual(c["before"], c["after"])
        self.assertFalse(SS.needs_detail(c))
        self.assertIn("Ответ меняется у: ни у одной компании", SS.build_report([c], {"TST": (I, f)}, "cmd", "abc", []))

    def test_a_check_that_is_not_passed_gets_a_detail_block_even_when_the_answer_does_not_change(self):
        f = facts_b(eps_years=())                      # у движка Б нет напечатанной прибыли: п. 1.3 «не выполнена», расчёт идёт дальше
        c, I = self.case(f)
        self.assertEqual(c["before"], c["after"])
        self.assertEqual(c["printed_eps"]["state"], "not_run")
        self.assertTrue(SS.needs_detail(c))
        self.assertIn("### TST", SS.build_report([c], {"TST": (I, f)}, "cmd", "abc", []))

    def test_older_years_with_zero_shares_are_listed_with_the_raw_value_and_do_not_change_the_answer(self):
        f = facts_a()
        rows = f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"]
        for y in (2021, 2020):
            next(r for r in rows if r["end"] == T.end(y))["val"] = 0
        c, I = self.case(f)
        self.assertEqual([(x["fy_end"], x["value"]) for x in c["early_unread"]], [(T.end(2021), 0), (T.end(2020), 0)])
        self.assertEqual(c["before"], c["after"])
        self.assertIn("TST: ФГ до %s — ноль (значение в данных: 0); ФГ до %s — ноль (значение в данных: 0)" % (T.end(2021), T.end(2020)),
                      SS.build_report([c], {"TST": (I, f)}, "cmd", "abc", []))

    def test_the_report_names_the_companies_with_the_shortened_history_warning_in_a_column_and_in_the_summary(self):
        f = facts_a()
        rows = f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"]
        next(r for r in rows if r["end"] == T.end(2021))["val"] = 0
        c, I = self.case(f)
        g = facts_a()
        c2, I2 = self.case(g)
        self.assertTrue(c["early_warning"].startswith("внимание: история числа акций укорочена"))
        self.assertIsNone(c2["early_warning"])
        text = SS.build_report([dict(c, ticker="SHORT"), dict(c2, ticker="FULL")], {"SHORT": (I, f), "FULL": (I2, g)}, "cmd", "abc", [])
        self.assertIn("| Предупреждение об укороченной истории числа акций |", text)
        row = lambda t: [x for x in text.split("\n") if x.startswith("| %s |" % t)][0]      # noqa: E731
        self.assertIn("да (годы: 2021)", row("SHORT"))
        self.assertNotIn("да (годы", row("FULL"))
        self.assertIn("печатается рядом с ответом у: SHORT.", text)

    def test_every_table_row_has_the_header_cell_count_including_a_company_without_inputs(self):
        f = facts_a()
        c, I = self.case(f)
        nic = dict(c, ticker="NOIN", facts_read=False, applies=None, cover=None, printed_eps=None, proportion=None, has_10k=False)
        text = SS.build_report([c, nic], {"TST": (I, f), "NOIN": (I, None)}, "cmd", "abc", [])
        rows = [x for x in text.split("\n") if x.startswith("| TST |") or x.startswith("| NOIN |")]
        head = [x for x in text.split("\n") if x.startswith("| Компания |")][0]
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertEqual(r.count("|"), head.count("|"), r)

    def test_celh_gets_the_three_last_years_with_the_printed_times_shares_and_the_summary_has_ratios_and_not_executed_companies(self):
        f = facts_a()
        c, I = SS.compare_one("CELH", build(f, a2=OFF), f, None), build(f, a2=OFF)
        g = facts_b(eps_years=())
        c2, I2 = SS.compare_one("NOEPS", build(g, a2=OFF), g, None), build(g, a2=OFF)
        h = facts_a(cover=(20 * M,))                                  # S0 / обложка = 0,5
        c3, I3 = SS.compare_one("TWO", build(h, a2=OFF), h, None), build(h, a2=OFF)
        text = SS.build_report([c, c2, c3], {"CELH": (I, f), "NOEPS": (I2, g), "TWO": (I3, h)}, "cmd", "abc", [])
        sec = text.split("## 3а.")[1].split("## 4.")[0]
        for y in (2025, 2024, 2023):
            self.assertIn("### ФГ до %s" % T.end(y), sec)
        self.assertIn("напечатанная разводнённая", sec)
        self.assertIn("× разводнённое число акций", sec)
        tail = text.split("## 6. Итог")[1]
        self.assertIn("NOEPS — п. 1.3 не выполнена", tail)
        self.assertIn("Отношения 1.2 среди прошедших: наименьшее 0,5000 (TWO), наибольшее 1,0000 (CELH)", tail)
        self.assertIn("Отношения 1.3 среди прошедших (все проверенные годы): наименьшее 1,0000", tail)
        self.assertIn("проверка 1.2 выполнена (пройдена или не пройдена): 3", tail.replace("Проверка", "проверка"))

    def test_the_detail_block_shows_the_share_count_tag_of_the_calculation_next_to_the_cover_classes(self):
        f = facts_a(cover=None)
        inst = xml_instance([("us-gaap:CommonClassAMember", 4 * M), ("us-gaap:CommonClassBMember", 6 * M)])
        c, I = self.case(f, inst)
        c["before"] = "X"                                              # ответ «изменился» -- блок исходных значений нужен
        text = SS.build_report([c], {"TST": (I, f)}, "cmd", "abc", [])
        self.assertIn("`us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding` (companyfacts, без разреза по классам", text)
        self.assertIn("S0 ÷ число класса", text)
        self.assertIn("CommonClassAMember", text)


class TestPin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "pin.md")
        TH.PIN_ON_DISK[0] = self.path
        self.addCleanup(TH.PIN_ON_DISK.__setitem__, 0, None)
        self.tree = TH.NO_TREE

    def pin(self, mutate=None):
        exp = H.pin_content_expected(TH.fake_git(), self.tree)
        exp["companies"] = copy.deepcopy(TH.COMPANIES)
        if mutate:
            mutate(exp)
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("## ДЛЯ ОПЕРАТОРА\n\n```json\n%s\n```\n" % json.dumps(exp, ensure_ascii=False))

    def code(self):
        with self.assertRaises(H.NamedRefusal) as cm:
            H.check_lock(self.tree, TH.fake_git())
        return cm.exception.code

    def root(self, text):
        d = tempfile.mkdtemp(dir=self.tmp.name)
        os.makedirs(os.path.join(d, "mailbox"))
        with open(os.path.join(d, FILE2), "w", encoding="utf-8") as fh:
            fh.write(text)
        return d

    def test_the_pin_records_the_state_of_the_addendum_2_next_to_the_addendum_1_and_the_sentence_of_the_law(self):
        exp = H.pin_content_expected(TH.fake_git(), self.tree)
        self.assertEqual((exp["addendum2_accepted"], exp["addendum2_sha256"]), (False, None))
        self.assertIn("addendum1_accepted", exp)
        root = self.root("файл А\n")
        exp = H.pin_content_expected(TH.fake_git(), root)
        self.assertEqual((exp["addendum2_accepted"], exp["addendum2_sha256"]), (True, G.addendum2_info(root=root)["sha256"]))
        text = H.make_pin(TH.fake_git(), root)
        self.assertIn("Дополнение 2 принято: да (sha256 файла %s)" % exp["addendum2_sha256"], text)
        self.assertIn("Дополнение 2 (проверка числа акций) внесено до закрепления кода и до первого расчёта на прошлых датах, по случаю FOUR от 09.12.2026", text)
        self.assertIn("Дополнение 2 принято: нет.", H.make_pin(TH.fake_git(), self.tree))

    def test_property_any_difference_between_the_pinned_and_present_state_of_the_addendum_2_refuses(self):
        a, b, none = self.root("А\n"), self.root("Б\n"), os.path.join(self.tmp.name, "нет")
        for pinned in (none, a, b):
            for present in (none, a, b):
                self.tree = pinned
                self.pin()
                self.tree = present
                if pinned == present:
                    H.check_lock(self.tree, TH.fake_git())
                else:
                    self.assertEqual(self.code(), "PIN_ADDENDUM2_MISMATCH", (pinned, present))

    def test_a_pin_that_does_not_state_the_addendum_2_refuses(self):
        for drop in ("addendum2_accepted", "addendum2_sha256"):
            self.pin(mutate=lambda e: e.pop(drop))
            self.assertEqual(self.code(), "PIN_ADDENDUM2_MISMATCH", drop)


# ----------------------------------------------------------------------------- вторая записка архитектора (пп. А.1–А.4, Б)

COVER_NOT_BASED = "не рассчитано: число акций нечем проверить (число акций на обложке не приведено к одной базе)"        # п. 1.2, вторая причина
B_UNDEFINED = "не рассчитано: соразмерность показателей отчёта и капитализации определить нельзя, а прибыль на акцию нечем проверить"     # п. 1.4


class TestSecondNote(unittest.TestCase):
    def test_cover_read_but_not_brought_to_one_base_has_its_own_words_for_both_engines(self):
        for mk in (facts_a, facts_b):
            I = build(mk())
            I["shares_check"]["cover_filed"] = None                  # дата подачи документа обложки неизвестна -- сплиты после неё не определить
            R = VAL.compute(I)
            ck = R["shares_check"]["cover"]
            self.assertEqual((ck["state"], ck["why"]), ("not_run", "NOT_BASED"))
            self.assertEqual((R["answer"], R["refusal"]["reason"], R["refusal"]["refused"]), ("NOT_COMPUTED", COVER_NOT_BASED, "SHARES_COVER_NOT_BASED"))
            self.assertNotEqual(R["refusal"]["reason"], COVER_NOT_RUN)
            self.assertIn("сплиты", VAL.render_text(R))               # причина названа в строке блока

    def test_classes_on_different_dates_are_not_summed_and_on_one_date_are(self):
        inst = xml_instance([("us-gaap:CommonClassAMember", 6 * M), ("us-gaap:CommonClassBMember", 6 * M)])
        R = calc(facts_a(cover=None), inst=inst)
        self.assertEqual(R["shares_check"]["cover"]["state"], "passed")
        inst = xml_instance([("us-gaap:CommonClassAMember", 6 * M), ("us-gaap:CommonClassBMember", 6 * M)])
        inst["cover"][1]["end"] = "2026-03-02"
        R = calc(facts_a(cover=None), inst=inst)
        self.assertEqual((R["shares_check"]["cover"]["state"], R["shares_check"]["cover"]["why"]), ("not_run", "NOT_BASED"))
        self.assertEqual(R["refusal"]["refused"], "SHARES_COVER_NOT_BASED")
        self.assertIn("2026-03-02", R["shares_check"]["cover"]["refusal"]["reason"])

    def test_a_cover_that_sums_to_zero_is_not_read_not_a_passed_check(self):
        R = calc(facts_a(cover=(0,)))
        ck = R["shares_check"]["cover"]
        self.assertEqual((ck["state"], ck["why"]), ("not_run", "NOT_READ"))
        self.assertEqual(R["refusal"]["reason"], COVER_NOT_RUN)

    def test_the_line_has_the_source_and_the_date_of_the_cover_and_says_when_the_source_names_no_classes(self):
        R = calc(facts_a())                                         # экземпляр не прочитан: companyfacts без разреза по классам
        line = [x for x in VAL.render_text(R).split("\n") if x.startswith(TITLE)][0]
        self.assertIn("companyfacts", line)
        self.assertIn(T.filed(2025), line)
        self.assertIn(VAL.COVER_FALLBACK_NOTE, line)
        self.assertEqual(R["shares_check"]["cover"]["source_kind"], "companyfacts_fallback")
        self.assertEqual(R["shares_check"]["cover"]["source_note"], VAL.COVER_FALLBACK_NOTE)
        inst = xml_instance([("us-gaap:CommonClassAMember", 10 * M)])
        R = calc(facts_a(cover=None), inst=inst)                    # экземпляр прочитан, класс один: ни одной из двух фраз
        line = [x for x in VAL.render_text(R).split("\n") if x.startswith(TITLE)][0]
        self.assertIn("экземпляр XBRL", line)
        self.assertNotIn("источник не называет классы", line)
        self.assertNotIn(VAL.COVER_FALLBACK_NOTE, line)
        ck = R["shares_check"]["cover"]
        self.assertEqual((ck["source_kind"], ck["source_note"]), ("instance", None))
        inst = xml_instance([("us-gaap:CommonClassAMember", 10 * M)])    # экземпляр прочитан, значение одно и без названного класса: класс один, фраза не печатается
        inst["cover"][0]["class"] = None
        R = calc(facts_a(cover=None), inst=inst)
        line = [x for x in VAL.render_text(R).split("\n") if x.startswith(TITLE)][0]
        self.assertNotIn("источник не называет классы", line)
        self.assertNotIn(VAL.COVER_FALLBACK_NOTE, line)

    def test_instance_read_with_several_values_and_an_unnamed_class_says_so_but_not_the_fallback(self):
        inst = xml_instance([("us-gaap:CommonClassAMember", 5 * M), ("us-gaap:CommonClassBMember", 5 * M)])
        inst["cover"][1]["class"] = None
        R = calc(facts_a(cover=None), inst=inst)
        line = [x for x in VAL.render_text(R).split("\n") if x.startswith(TITLE)][0]
        self.assertIn("источник не называет классы", line)
        self.assertNotIn(VAL.COVER_FALLBACK_NOTE, line)

    def test_printed_eps_in_another_currency_is_not_a_checked_year_and_the_reason_is_printed(self):
        for mk in (facts_a, facts_b):
            f = mk()
            u = f["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"]
            u["EUR/shares"] = u.pop("USD/shares")
            R = calc(f)
            ek = R["shares_check"]["printed_eps"]
            self.assertEqual((ek["state"], ek["checked"]), ("not_run", 0))
            self.assertTrue(all("EUR" in y["why"] for y in ek["years"]))
            self.assertIn("EUR", [x for x in VAL.render_text(R).split("\n") if x.startswith(TITLE)][0] + json.dumps(R["shares_check"], ensure_ascii=False))

    def test_a_proportion_flag_that_cannot_be_determined_is_named_and_for_engine_b_with_no_printed_eps_stops_with_its_words(self):
        f = facts_b(eps_years=())
        del f["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]
        R = calc(f, price=0.5)
        self.assertIsNone(R["shares_check"]["proportion"]["fired"])
        self.assertEqual((R["answer"], R["refusal"]["reason"], R["refusal"]["refused"]), ("NOT_COMPUTED", B_UNDEFINED, "SHARES_PROPORTION_UNDEFINED"))
        self.assertNotEqual(R["refusal"]["reason"], B_PROPORTION)
        self.assertIn("не определён", [x for x in VAL.render_text(R).split("\n") if x.startswith(TITLE)][0])
        # 1.3 выполнена (или движок А с пройденными проверками): «не определён» сам расчёт не останавливает
        ok = {"state": "passed"}
        self.assertIsNone(V.shares_verdict("B", ok, ok, {"fired": None}))
        self.assertIsNone(V.shares_verdict("A", ok, ok, {"fired": None}))
        self.assertEqual(V.shares_verdict("B", ok, {"state": "not_run"}, {"fired": False}), None)

    def test_property_the_proportion_flag_is_true_false_or_undefined_by_its_three_conditions(self):
        cap = 100
        for ni, fcf, rev, exp in ((101, 0, 0, True), (None, 101, None, True), (None, None, 2001, True),      # хотя бы одно выполнено -- да, даже если другие не определены
                                  (100, 100, 2000, False), (0, 0, 0, False),                                  # все три определены и не выполнены -- нет (граница строгая)
                                  (None, 0, 0, None), (0, None, 0, None), (0, 0, None, None), (None, None, None, None)):
            self.assertIs(V.proportion_flag(ni, fcf, rev, cap)["fired"], exp, (ni, fcf, rev))
        for mcap in (None, 0, -5):                                    # капитализация не положительна или не прочитана -- «не определён», не «нет»
            pf = V.proportion_flag(1e9, 1e9, 1e9, mcap)
            self.assertIsNone(pf["fired"])
            self.assertEqual(pf["undefined"], ["капитализация"])

    def test_a_missing_per_year_input_is_a_named_reason_not_an_empty_dictionary(self):
        I = build(facts_a())
        I["shares_check"]["printed_eps"] = []                         # входов проверки нет вовсе
        R = VAL.compute(I)
        for y in R["shares_check"]["printed_eps"]["years"]:
            self.assertFalse(y["checked"])
            self.assertEqual(y["printed_refusal"]["refused"], "NOT_READ")
            self.assertIn("не переданы", y["printed_refusal"]["reason"])
            self.assertIsNotNone(y["end"])                            # конец года взят из рядов, не из пустого словаря
        self.assertEqual(R["shares_check"]["printed_eps"]["state"], "not_run")

    def test_the_line_of_a_calculation_that_stopped_before_the_checks_names_what_stopped_it(self):
        I = build(facts_a())
        I["price"] = G.refusal("NO_PRICE", "не рассчитано: нет цены закрытия за 7 дней до 2026-12-08")
        R = VAL.compute(I)
        self.assertFalse(R["shares_check"]["applies"])
        line = [x for x in VAL.render_text(R).split("\n") if x.startswith(TITLE)][0]
        self.assertIn("не выполнялась (расчёт остановлен раньше: нет цены закрытия за 7 дней до 2026-12-08)", line)

    def test_a_stopped_calculation_without_a_rank_record_still_brings_its_reason_to_the_list(self):
        R = copy.deepcopy(calc(facts_a(shares=9 * M, cover=(28 * M,))))
        self.assertEqual(R["refusal"]["refused"], "SHARES_COVER_FAILED")
        R["rank_record"] = None                                       # панели нет
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "NOREC_2026-12-08_valuation.json"), "w", encoding="utf-8") as fh:
                json.dump(R, fh, ensure_ascii=False)
            recs, missing = RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)
        self.assertEqual(recs, [])
        self.assertEqual(missing, [{"ticker": "NOREC", "reason": "не вошла: " + COVER_FAILED[len("не рассчитано: "):]}])
        R["shares_check"]["stop"] = None                              # причина остановки не записана -- прежнее честное «записи нет»
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "NOREC_2026-12-08_valuation.json"), "w", encoding="utf-8") as fh:
                json.dump(R, fh, ensure_ascii=False)
            self.assertIn("нет записи для списка", RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)[1][0]["reason"])

    def test_sign_difference_is_kept_in_machine_output_and_fails_by_the_limits_alone(self):
        f = facts_a(eps_override={2025: -1.0})
        R = calc(f)
        y = R["shares_check"]["printed_eps"]["years"][0]
        self.assertTrue(y["sign_differs"])
        self.assertIs(y["ok"], False)
        self.assertLess(y["ratio"], 0)
        R = calc(facts_a())
        self.assertFalse(R["shares_check"]["printed_eps"]["years"][0]["sign_differs"])

    def test_the_stop_by_unread_shares_is_not_applied_to_a_calculation_refused_for_industry_or_documents(self):
        f = facts_a()
        rows = f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"]
        next(r for r in rows if r["end"] == T.end(2025))["val"] = 0
        I = G.build_inputs("TST", T.AS_OF, f, T.make_subs(sic="6021"), T.make_rows(15.0, ()), "NASDAQ", addendum=T.NO_AD, addendum2=copy.deepcopy(ON), addendum3=T.NO_AD3)
        R = VAL.compute(I)
        self.assertEqual(R["refusal"]["refused"], "FINANCIAL")      # отказ по отрасли, а не «число акций не прочитано»
        self.assertFalse(R["shares_check"]["unread"])


    def test_every_stop_code_of_the_checks_has_a_point_of_the_law_in_the_report_and_is_kept_by_the_history_row(self):
        self.assertEqual(set(SS.POINTS), set(V.SHARES_REFUSALS))             # новый код отказа без пункта закона в отчёте -- «не по проверкам», это ложь
        self.assertIn("SHARES_COVER_NOT_BASED", V.SHARES_REFUSALS)
        self.assertIn("SHARES_PROPORTION_UNDEFINED", V.SHARES_REFUSALS)
        self.assertEqual((SS.POINTS["SHARES_COVER_NOT_BASED"], SS.POINTS["SHARES_PROPORTION_UNDEFINED"]), ("п. 1.2", "п. 1.4"))

    def test_the_list_of_stop_codes_is_exactly_the_codes_the_code_can_raise(self):
        import re
        codes = set()
        for f in ("valuation_v4.py", "valuation.py", "valuation_gather.py", "valuation_history.py", "valuation_rank.py"):
            with open(os.path.join(REPO, "..", "tools", f), encoding="utf-8") as fh:
                codes |= set(re.findall(r'"(SHARES_[A-Z_]+)"', fh.read()))
        self.assertEqual(codes, set(V.SHARES_REFUSALS))          # код отказа, которого нет в перечне (или перечень с лишним), читался бы потребителями по-разному
        self.assertEqual(set(SS.POINTS), set(V.SHARES_REFUSALS))

    def test_every_stop_code_reaches_the_rank_table_the_place_line_and_the_text_without_a_rank_record(self):
        for code in V.SHARES_REFUSALS:
            reason = "не рассчитано: тестовая причина %s" % code
            R = calc(facts_a())
            R["shares_check"]["stop"] = {"refused": code, "reason": reason}
            R["rank_record"] = None                                        # панели нет, а расчёт остановлен
            self.assertIn("не вошла: тестовая причина %s" % code, VAL._place_line(R))
            with tempfile.TemporaryDirectory() as d:                       # единственный вызов rank_list -- через scan_dir
                with open(os.path.join(d, "STP_2026-12-08_valuation.json"), "w", encoding="utf-8") as fh:
                    json.dump(R, fh, ensure_ascii=False)
                recs, missing = RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)
            self.assertEqual((recs, missing), ([], [{"ticker": "STP", "reason": "не вошла: тестовая причина %s" % code}]))

    def test_rank_list_is_called_only_through_scan_dir(self):
        import glob
        for f in glob.glob(os.path.join(REPO, "..", "tools", "*.py")):
            if os.path.basename(f) in ("valuation_v4.py", "mutation_probe.py"):
                continue
            with open(f, encoding="utf-8") as fh:
                src = fh.read()
            if "rank_list(" in src and os.path.basename(f) not in ("valuation_rank.py",):
                self.fail("прямой вызов rank_list в %s: причина «не вошла» там не доедет" % f)
        with open(os.path.join(REPO, "..", "tools", "valuation_rank.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("scan_dir(a.dir, a.as_of, root)", src)

    def test_p_1_1_is_skipped_for_each_of_the_three_earlier_refusals_and_the_earlier_refusal_is_kept(self):
        def zero_shares():
            f = facts_a()
            rows = f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"]
            next(r for r in rows if r["end"] == T.end(2025))["val"] = 0
            return f
        no10k = T.make_subs()
        no10k["filings"]["recent"] = {k: [v for v, fm_ in zip(vs, no10k["filings"]["recent"]["form"]) if fm_ != "10-K"] for k, vs in no10k["filings"]["recent"].items()}
        for name, subs in (("SIC_UNKNOWN", T.make_subs(sic=None)), ("NO_10K", no10k), ("FINANCIAL", T.make_subs(sic="6021"))):
            I = G.build_inputs("TST", T.AS_OF, zero_shares(), subs, T.make_rows(15.0, ()), "NASDAQ", addendum=T.NO_AD, addendum2=copy.deepcopy(ON), addendum3=T.NO_AD3)
            R = VAL.compute(I)
            self.assertEqual(R["refusal"]["refused"], name)
            self.assertFalse(R["shares_check"]["unread"], name)


class TestThirdNote(unittest.TestCase):
    """Третья записка архитектора (раунд 18): пп. 1.1, 1.3, 1.4, 1.6 и 3.3 дословно. Тексты записаны здесь, а не берутся из кода."""
    EARLY_WARNING = ("внимание: история числа акций укорочена — за часть ранних лет число акций не прочитано; "
                     "темпы посчитаны по оставшимся годам")

    def set_shares(self, f, year, val):
        rows = f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"]
        next(r for r in rows if r["end"] == T.end(year))["val"] = val

    def test_the_shortened_history_warning_is_printed_next_to_the_answer_with_the_years_for_each_of_the_older_years(self):
        for mk in (facts_a, facts_b):
            for year in (2022, 2021, 2020):
                f = mk()
                self.set_shares(f, year, 0)
                R = calc(f)
                lines = VAL.render_text(R).split("\n")
                hit = [l for l in lines if l.startswith(self.EARLY_WARNING)]
                self.assertEqual(hit, ["%s (годы: %d)" % (self.EARLY_WARNING, year)], (mk.__name__, year))
                ans = next(i for i, l in enumerate(lines) if l.startswith("ОТВЕТ:"))
                self.assertIn(hit[0], lines[ans + 1:ans + 4])                          # рядом с ответом

    def test_the_shortened_history_warning_is_not_printed_without_an_unread_older_year_and_without_the_file(self):
        self.assertNotIn("история числа акций укорочена", VAL.render_text(calc(facts_a())))
        f = facts_a()
        self.set_shares(f, 2021, 0)
        self.assertNotIn("история числа акций укорочена", VAL.render_text(calc(f, a2=OFF)))

    def test_a_missing_value_of_an_older_year_also_gives_the_warning_not_only_a_non_positive_one(self):
        f = facts_a()
        rows = f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"]
        rows[:] = [r for r in rows if r["end"] != T.end(2021)]
        R = calc(f)
        self.assertEqual((R["refusal"] or {}).get("refused"), None)
        self.assertIn("история числа акций укорочена", VAL.render_text(R))

    def test_an_infinite_share_count_is_not_a_finite_number_newest_years_refuse_older_years_are_unread(self):
        f = facts_a()
        self.set_shares(f, 2025, float("inf"))
        self.assertEqual(calc(f)["refusal"]["refused"], "SHARES_UNREAD")
        f = facts_a()
        self.set_shares(f, 2021, float("inf"))
        R = calc(f)
        self.assertEqual([x["fy_end"] for x in R["shares_check"]["early_unread"]], [T.end(2021)])
        self.assertIn(self.EARLY_WARNING, VAL.render_text(R))

    def test_the_shortened_history_warning_reaches_the_machine_output_text_and_no_warning_on_a_stopped_calculation(self):
        f = facts_a()
        self.set_shares(f, 2021, 0)
        R = calc(f)
        self.assertEqual([x["fy_end"] for x in R["shares_check"]["early_unread"]], [T.end(2021)])
        R2 = calc(f, a2=ON, price=15.0)
        self.assertEqual(VAL.render_text(R), VAL.render_text(R2))
        f = facts_a(cover=(10 * M * 50,))                                              # расчёт остановлен проверкой: ответа нет, предупреждения рядом нет
        self.set_shares(f, 2021, 0)
        self.assertNotIn(self.EARLY_WARNING, VAL.render_text(calc(f)))

    def test_new_text_of_the_refusal_of_engine_a_when_no_year_is_comparable(self):
        R = calc(facts_a(eps_years=()))
        self.assertEqual(R["refusal"]["reason"],
                         "не рассчитано: прибыль на акцию нечем проверить (нет ни одного года с сопоставимой напечатанной прибылью на акцию)")

    def test_property_a_year_with_net_income_and_shares_from_different_documents_is_not_checked_and_says_why(self):
        f = facts_a()
        ni = f["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]
        row = next(r for r in ni if r["end"] == T.end(2024))
        row["accn"], row["filed"] = "0000000001-26-009999", "2026-03-01"                    # другой, более поздний документ
        R = calc(f)
        y = R["shares_check"]["printed_eps"]["years"]
        self.assertFalse(y[1]["checked"])
        self.assertIn("из разных документов", y[1]["why"])
        self.assertTrue(y[0]["checked"] and y[2]["checked"])
        line = [l for l in VAL.render_text(R).split("\n") if l.startswith(TITLE)][0]
        self.assertIn("2024 — не проверен: чистая прибыль (документ 0000000001-26-009999)", line)

    def test_the_line_gives_for_each_of_the_three_years_the_state_the_raw_values_and_the_ratio_or_the_reason(self):
        f = facts_a(eps_override={2024: 0.01})
        R = calc(f)
        line = [l for l in VAL.render_text(R).split("\n") if l.startswith(TITLE)][0]
        self.assertIn("2025 — пройден: по расчёту 1,5000, напечатано 1,5000, отношение 1,0000", line)
        self.assertIn("2024 — не проверен: напечатанная прибыль на акцию по модулю меньше 0,05: год не проверяется", line)
        R = calc(facts_a(eps_override={2023: 3.0}))
        line = [l for l in VAL.render_text(R).split("\n") if l.startswith(TITLE)][0]
        self.assertIn("2023 — не пройден: по расчёту 1,3000, напечатано 3,0000, отношение 0,4333", line)

    def test_capitalisation_is_defined_only_for_positive_price_and_positive_s0(self):
        for price in (0.0, -1.0):
            R = calc(facts_a(), price=price)
            pf = (R.get("shares_check") or {}).get("proportion")
            if pf:                                                                         # расчёт дошёл до признака
                self.assertIsNone(pf["market_cap"], price)
                self.assertIsNone(pf["fired"], price)

    def test_the_proportion_warning_needs_the_flag_and_both_checks_passed(self):
        case = TestProportion().case
        R = case(price=1.0, ni_last=10 * M + 1)
        self.assertEqual((states(R), R["shares_check"]["proportion"]["line"]), (("passed", "passed"), WARNING))
        self.assertIn(WARNING, VAL.render_text(R))
        R = calc(facts_b(), price=0.1)                                                      # движок Б: признак сработал, 1.3 пройдена
        self.assertEqual(states(R), ("passed", "passed"))
        self.assertIn(WARNING, VAL.render_text(R))
        f = facts_a(ni_last=30 * M, eps_override={2025: 1.0})                                # признак сработал (прибыль 30 млн > капитализации 15 млн), 1.3 не пройдена
        R = calc(f, price=1.5)
        pf = R["shares_check"]["proportion"]
        self.assertEqual((pf["fired"], states(R)[1], pf["line"]), (True, "failed", None))     # строки предупреждения в выходе нет
        self.assertNotIn(WARNING, VAL.render_text(R))
        R = calc(facts_b(eps_years=()), price=0.1)                                          # движок Б: 1.3 не выполнена -- отказ, предупреждения нет
        self.assertEqual(R["refusal"]["reason"], B_PROPORTION)
        self.assertNotIn(WARNING, VAL.render_text(R))

    def test_the_pin_sentence_is_in_the_law_words_verbatim(self):
        self.assertEqual(H.PIN_ADDENDUM2_SENTENCE,
                         "Дополнение 2 (проверка числа акций) внесено до закрепления кода и до первого расчёта на прошлых датах, по случаю FOUR "
                         "от 09.12.2026 и по сверке кода на текущих данных от 10.12.2026 (случаи CELH, MP, SMR; уточнены правила для непрочитанных "
                         "и неопределённых величин, пределы 1/3–3 и 0,90–1,10 не менялись). Все просмотренные случаи — разработочные, а не независимая проверка")


# ----------------------------------------------------------------------------- пятая записка: наличие файла закона в настоящем дереве не меняет смысл тестов; выход старого вида

class TestOldFormOutputWithTheFileInTheTree(unittest.TestCase):
    """Свойство: когда файл дополнения 2 лежит в дереве, расчёт без входов проверок -- именованный отказ (не падение и не старый ответ);
    выход старого вида («дополнение 2: не принято») не публикуется, в места не входит (причина названа) и после пересчёта на новую цену тоже не публикуется."""

    def old_form(self):
        R = calc(facts_a(), a2=OFF)
        self.assertEqual(R["shares_check"]["line"], "дополнение 2: не принято")
        self.assertNotEqual(R["answer"], "NOT_COMPUTED")              # расчёт старого вида действительно давал ответ
        return R

    def test_a_calculation_with_the_addendum_on_but_without_the_check_inputs_is_a_named_refusal_not_a_crash_and_not_the_old_answer(self):
        for facts in (facts_a(), facts_b()):
            I = build(facts, a2=ON)
            I.pop("shares_check", None)                              # входов проверок нет вовсе
            R = VAL.compute(I)
            self.assertEqual(R["answer"], "NOT_COMPUTED")
            self.assertEqual(R["refusal"]["refused"], "SHARES_COVER_NOT_RUN")
            self.assertTrue(R["refusal"]["reason"].startswith("не рассчитано: "))
            self.assertIsNone(R["steps"].get("V"))
            self.assertIsNone(R["steps"].get("buy_price"))

    def test_an_old_form_output_is_not_published_while_the_file_lies_in_the_tree_and_is_published_where_it_does_not(self):
        R = self.old_form()
        ok, why = VAL.can_publish(R, VAL.render_text(R), root=ROOT_ON)
        self.assertFalse(ok)
        self.assertIn(VAL.ADDENDUM2_FILE_IGNORED, why)
        g = VAL.guarded(R, root=ROOT_ON)
        self.assertEqual(g["answer"], "NOT_COMPUTED")
        self.assertIsNone(g["steps"].get("V"))
        self.assertEqual(VAL.can_publish(R, VAL.render_text(R), root=ROOT_OFF), (True, []))      # дерево без файла: выход «не принято» согласован

    def test_the_places_page_marks_an_old_form_output_and_does_not_rank_it(self):
        old, new = self.old_form(), calc(facts_a(), a2=ON)
        pre = copy.deepcopy(new)
        pre.pop("shares_check")                                      # сохранённый до дополнения 2 файл: блока проверок нет вовсе
        wrong_sha = copy.deepcopy(new)
        wrong_sha["shares_check"]["addendum2"]["sha256"] = "0" * 64   # «принято», но sha256 не файла дерева
        cases = {"OLDF": old, "PRE": pre, "WRONG": wrong_sha, "GOOD": new}
        with tempfile.TemporaryDirectory() as d:
            for t, R in cases.items():
                R["rank_record"]["ticker"] = t
                with open(os.path.join(d, "%s_2026-12-08_valuation.json" % t), "w", encoding="utf-8") as fh:
                    json.dump(R, fh, ensure_ascii=False)
            recs, missing = RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)
            self.assertEqual({r["ticker"] for r in recs}, {"GOOD"})
            self.assertEqual({x["ticker"]: x["reason"] for x in missing}, {t: V.SHARES_OLD_FORM_REASON for t in ("OLDF", "PRE", "WRONG")})
            recs, missing = RANK.scan_dir(d, T.AS_OF, root=ROOT_OFF)  # дерево без файла дополнения: прежнее поведение, старый вид не помечается
            self.assertIn("OLDF", {r["ticker"] for r in recs})
            self.assertNotIn(V.SHARES_OLD_FORM_REASON, [x["reason"] for x in missing])

    def test_the_old_form_reason_is_printed_in_the_markdown_table_and_the_console(self):
        R = self.old_form()
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "OLDF_2026-12-08_valuation.json"), "w", encoding="utf-8") as fh:
                json.dump(R, fh, ensure_ascii=False)
            out = os.path.join(d, "t.md")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = RANK.main(["--dir", d, "--as-of", T.AS_OF, "--markdown", out], root=ROOT_ON)
            self.assertEqual(code, 4)
            self.assertIn("— OLDF: " + V.SHARES_OLD_FORM_REASON, buf.getvalue())
            with open(out, encoding="utf-8") as fh:
                self.assertIn("- OLDF: " + V.SHARES_OLD_FORM_REASON, fh.read())

    def test_a_recalculation_on_a_new_price_of_a_saved_old_form_output_is_not_published(self):
        R = self.old_form()
        px = G.price_fact({"2026-12-09": (6.0, 1.0)}, "2026-12-09", "TST")
        R2, ref = VAL.recalc_on_price(R, px, "2026-12-09", T.make_subs(), [])
        self.assertIsNone(ref)
        self.assertEqual(R2["shares_check"]["line"], "дополнение 2: не принято")       # пересчёт наследует входы старого вида и сам себя не лечит
        ok, why = VAL.can_publish(R2, VAL.render_text(R2), root=ROOT_ON)
        self.assertFalse(ok)
        self.assertIn(VAL.ADDENDUM2_FILE_IGNORED, why)
        g = VAL.guarded(R2, root=ROOT_ON)
        self.assertEqual(g["answer"], "NOT_COMPUTED")
        self.assertIn(VAL.ADDENDUM2_FILE_IGNORED, g["answer_text"])

    def test_the_tests_do_not_depend_on_the_real_tree_the_states_of_both_locks_are_explicit(self):
        # в настоящем дереве файл закона лежит (после слияния #816); тесты, не про замок, обязаны задавать состояние явно -- и задают
        for name in ("test_valuation_run", "test_valuation_history"):
            with open(os.path.join(HERE, name + ".py"), encoding="utf-8") as fh:
                src = fh.read()
            self.assertIn("NO_AD2", src, name)
        for name in ("test_valuation_addendum1", "test_valuation_followup"):
            with open(os.path.join(HERE, name + ".py"), encoding="utf-8") as fh:
                src = fh.read()
            self.assertNotRegex(src, r"build_inputs\([^\n]*addendum=(?![^\n]*addendum2=)", name)


def R_subs_no10k():
    subs = T.make_subs()
    subs["filings"]["recent"] = {k: [v for v, fm_ in zip(vs, subs["filings"]["recent"]["form"]) if fm_ != "10-K"] for k, vs in subs["filings"]["recent"].items()}
    return subs


class TestFourthNoteStoppedBeforeTheChecks(unittest.TestCase):
    """Свойство: выход нового вида, остановленный ДО проверок числа акций (нет 10-K, финансовая отрасль, отрасль не определена), несёт замок «принято»,
    не считается старым видом, а страница мест называет его настоящую причину -- по НОВЕЙШЕМУ файлу компании, а не по самому раннему."""

    def stopped(self, name):
        no10k = T.make_subs()
        no10k["filings"]["recent"] = {k: [v for v, fm_ in zip(vs, no10k["filings"]["recent"]["form"]) if fm_ != "10-K"] for k, vs in no10k["filings"]["recent"].items()}
        subs = {"NO_10K": no10k, "FINANCIAL": T.make_subs(sic="6021"), "SIC_UNKNOWN": T.make_subs(sic=None)}[name]
        I = G.build_inputs("TST", T.AS_OF, facts_a(), subs, T.make_rows(15.0, ()), "NASDAQ", addendum=T.NO_AD, addendum2=copy.deepcopy(ON), addendum3=T.NO_AD3)
        R = VAL.compute(I)
        self.assertEqual(R["refusal"]["refused"], name)
        return R

    def write(self, d, ticker, stamp, R):
        with open(os.path.join(d, "%s_%s_facts_valuation.json" % (ticker, stamp)), "w", encoding="utf-8") as fh:
            json.dump(R, fh, ensure_ascii=False)

    def test_an_output_stopped_before_the_checks_carries_the_lock_and_is_not_old_form(self):
        for name in ("NO_10K", "FINANCIAL", "SIC_UNKNOWN"):
            R = self.stopped(name)
            self.assertTrue(R["shares_check"]["accepted"], name)
            self.assertFalse(R["shares_check"]["applies"], name)
            self.assertTrue(V.addendum2_accepted(R["shares_check"]["addendum2"], ROOT_ON), name)
            self.assertFalse(V.is_old_form_output(R, ROOT_ON), name)
        nf = VAL.compute(G.build_inputs("TST", T.AS_OF, None, None, T.make_rows(15.0, ()), "NASDAQ", addendum=T.NO_AD, addendum2=copy.deepcopy(ON), addendum3=T.NO_AD3))
        self.assertFalse(V.is_old_form_output(nf, ROOT_ON))                      # и отчётности нет вовсе

    def test_a_recalculation_of_an_output_stopped_before_the_checks_does_not_become_old_form(self):
        R = self.stopped("NO_10K")
        px = G.price_fact({"2026-12-09": (16.0, 1.0)}, "2026-12-09", "TST")
        R2, ref = VAL.recalc_on_price(R, px, "2026-12-09", T.make_subs(), [])
        self.assertIsNone(R2)                                                   # остановленный до проверок (движок не определён) пересчёту не подлежит: нового выхода, а значит и «старого вида», нет
        self.assertEqual(ref["refused"], "NEED_NEW_CALC")
        self.assertFalse(V.is_old_form_output(R, ROOT_ON))                       # и исходный выход старым не стал

    def test_the_history_classification_takes_the_reason_of_the_output_it_is_given_not_of_a_file(self):
        # tools/valuation_history.py::classify получает ОДИН выход точки истории (в памяти) и файлов не выбирает: «новейший файл» там не нужен.
        # Свойство: остановка до проверок называет настоящую причину (нет 10-K), без причины проверок числа акций, движок не определён.
        R = self.stopped("NO_10K")
        I = G.build_inputs("TST", T.AS_OF, facts_a(), R_subs_no10k(), T.make_rows(15.0, ()), "NASDAQ", addendum=T.NO_AD, addendum2=copy.deepcopy(ON), addendum3=T.NO_AD3)
        c = H.classify(I, R, True, [])
        self.assertEqual(c["group"], H.G_NODATA)
        self.assertTrue(any("нет годового отчёта 10-K" in x["reason"] for x in c["reasons"]), c["reasons"])
        self.assertIsNone(c["engine"])

    def test_the_places_page_names_the_real_stop_reason_of_the_newest_file(self):
        old = copy.deepcopy(calc(facts_a(), a2=OFF))                             # настоящий старый вид, раньше
        for name in ("NO_10K", "FINANCIAL", "SIC_UNKNOWN"):
            new = self.stopped(name)
            new["rank_record"] = None                                            # как у сохранённых CBRS/DLO/NBIS/NVO: записи для списка нет
            with tempfile.TemporaryDirectory() as d:
                self.write(d, "STP", "2026-12-08_0005", old)
                self.write(d, "STP", "2026-12-10_1343", new)
                recs, missing = RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)
            self.assertEqual(recs, [])
            reason = missing[0]["reason"]
            self.assertNotEqual(reason, V.SHARES_OLD_FORM_REASON, name)
            self.assertIn(new["refusal"]["reason"][len("не рассчитано: "):], reason, name)

    def test_the_order_of_files_is_the_stamp_in_the_name_and_a_name_without_a_stamp_is_a_named_refusal(self):
        old = self.stopped("NO_10K")
        old["rank_record"] = None
        new = self.stopped("FINANCIAL")
        new["rank_record"] = None
        want = new["refusal"]["reason"][len("не рассчитано: "):]
        with tempfile.TemporaryDirectory() as d:                                  # регистр тикера в имени порядок не меняет (раньше сравнивалось имя целиком: «s» > «S»)
            self.write(d, "STP", "2026-12-10_1343", new)
            self.write(d, "stp", "2026-12-08_0005", old)
            reason = RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)[1][0]["reason"]
        self.assertIn(want, reason)
        with tempfile.TemporaryDirectory() as d:                                  # дата без времени тоже отметка и старше «дата_время» того же дня
            self.write(d, "STP", "2026-12-10", old)
            self.write(d, "STP", "2026-12-10_0001", new)
            reason = RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)[1][0]["reason"]
        self.assertIn(want, reason)
        with tempfile.TemporaryDirectory() as d:                                  # имя без отметки: порядок неизвестен -- названный отказ, а не молчаливый порядок
            self.write(d, "STP", "2026-12-10_1343", new)
            self.write(d, "STP", "2026-12-10T13:43Z", old)       # имя подходит под поиск файлов, но не под отметку
            recs, missing = RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)
        self.assertEqual(recs, [])
        self.assertEqual(len(missing), 1)
        self.assertTrue(missing[0]["reason"].startswith(RANK.STAMP_REASON), missing)

    def test_a_file_newer_than_the_list_day_is_the_weakest_reason_and_the_only_one_when_alone(self):
        stopped = self.stopped("NO_10K")
        stopped["rank_record"] = None
        later = copy.deepcopy(calc(facts_a()))
        later["rank_record"]["calc_date"] = "2099-01-01"
        with tempfile.TemporaryDirectory() as d:                                  # старый файл с настоящей причиной, новейший -- «новее дня списка»: причина настоящая
            self.write(d, "STP", "2026-12-08_0005", stopped)
            self.write(d, "STP", "2026-12-10_1343", later)
            recs, missing = RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)
        self.assertEqual(recs, [])
        self.assertIn(stopped["refusal"]["reason"][len("не рассчитано: "):], missing[0]["reason"])
        self.assertNotEqual(missing[0]["reason"], RANK.LATER_REASON)
        with tempfile.TemporaryDirectory() as d:                                  # один такой файл -- причина названа
            self.write(d, "STP", "2026-12-10_1343", later)
            self.assertEqual(RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)[1], [{"ticker": "STP", "reason": RANK.LATER_REASON}])

    def test_a_shares_refusal_without_a_record_keeps_the_plain_reason_and_gets_no_calculation_refusal_appended(self):
        R = self.stopped("NO_10K")
        R["rank_record"] = None
        R["refusal"] = dict(R["refusal"], refused="SHARES_UNREAD", reason="не рассчитано: число акций не прочитано")
        with tempfile.TemporaryDirectory() as d:
            self.write(d, "STP", "2026-12-10_1343", R)
            missing = RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)[1]
        self.assertEqual(missing, [{"ticker": "STP", "reason": "не вошла: в файле расчёта нет записи для списка (расчёт не выполнен)"}])

    def test_a_genuine_old_form_output_stays_old_form_when_it_is_the_newest(self):
        new = self.stopped("NO_10K")
        new["rank_record"] = None
        old = copy.deepcopy(calc(facts_a(), a2=OFF))
        old["rank_record"] = None
        with tempfile.TemporaryDirectory() as d:
            self.write(d, "STP", "2026-12-08_0005", new)
            self.write(d, "STP", "2026-12-10_1343", old)
            self.assertEqual(RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)[1], [{"ticker": "STP", "reason": V.SHARES_OLD_FORM_REASON}])
        with tempfile.TemporaryDirectory() as d:                                  # только старый файл
            self.write(d, "STP", "2026-12-08_0005", old)
            self.assertEqual(RANK.scan_dir(d, T.AS_OF, root=ROOT_ON)[1], [{"ticker": "STP", "reason": V.SHARES_OLD_FORM_REASON}])


if __name__ == "__main__":
    unittest.main()
