"""Задача #824: справочные строки «на акцию» не печатают числа, если число акций расчёта проверкой не подтверждено.

Закон (дополнение 2) не меняется: пины стоят на ВЫХОДЕ compute() и render_text(), по каждому состоянию проверок и каждой затронутой строке:
  обложка (п. 1.2):  пройдена / не пройдена / не выполнена (обложки нет) / расчёт остановлен раньше / число акций не прочитано (п. 1.1);
  напечатанная прибыль на акцию (п. 1.3):  пройдена / не пройдена / не выполнена.
Затронутые строки (найдены поиском по tools/valuation.py всего, где есть деление на число акций расчёта или умножение на него):
  история «цена / прибыль» (по годам), «сейчас», К6 (за год, за 5 лет, предупреждение «рост числа акций»), капитализация в записи для списка (rank_record).
Не затронуты: К1–К5, долг, деньги, возраст данных, ответ, место в списке.
Фикстуры FOUR (обложка 0,0164) и CELH (прибыль на акцию 1,69) -- числа из реальных отчётов 10-K, как защита от повторения.
К каждому пину есть мутация v4-424 ... в tools/mutation_probe.py.
"""
import copy
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_valuation_addendum2 as A    # noqa: E402
import test_valuation_run as T    # noqa: E402
import valuation as VAL    # noqa: E402
import valuation_gather as G    # noqa: E402
import valuation_rank as RANK    # noqa: E402

M = T.M
# дословные тексты из задачи #824
NO_SHARES = "не печатается: число акций расчёта не подтверждено проверкой"
NO_EPS = "не печатается: прибыль на акцию по расчёту не совпадает с напечатанной в отчёте"
NO_EPS_NOT_RUN = "не печатается: прибыль на акцию нечем проверить"
PE_TITLE = "История «цена / прибыль» (справка): "
NOW = "  сейчас: "
K6 = "  К6 размывание доли: "
K6_WARN = "рост числа акций за 5 лет положителен"


def facts_growing(**kw):
    """Прибыль положительна, число акций растёт каждый год (К6 за год и за 5 лет определены и положительны), всё на одной базе."""
    ni = dict(zip(T.YEARS, [10 * M, 11 * M, 12 * M, 13 * M, 14 * M, 15 * M]))
    sh = dict(zip(T.YEARS, [9 * M, 9_200_000, 9_400_000, 9_600_000, 9_800_000, 10 * M]))
    f = T.make_facts(NetIncomeLoss=T.fact_rows(ni), WeightedAverageNumberOfDilutedSharesOutstanding=T.fact_rows(sh, unit="shares"),
                     NetCashProvidedByUsedInOperatingActivities=T.fact_rows({y: 30 * M for y in T.YEARS}))
    return A.decorate(f, **kw)


COVER = {"passed": (10 * M,), "failed": (81 * M,), "not_run": None}
EPS = {"passed": {}, "failed": {"eps_years": (), "eps_override": {2025: 0.25, 2024: 0.25, 2023: 0.25}}, "not_run": {"eps_years": ()}}


def case(cover, eps, **kw):
    return A.calc(facts_growing(cover=COVER[cover], **EPS[eps]), **kw)


def lines(R):
    return VAL.render_text(R).split("\n")


def line(R, prefix):
    got = [l for l in lines(R) if l.startswith(prefix)]
    assert len(got) == 1, (prefix, got)
    return got[0]


def has_digit(s):
    return any(ch.isdigit() for ch in s)


class TestPositiveControl(unittest.TestCase):
    """Без этого пины ниже пусты: оба состояния «пройдена» -- числа печатаются, и они есть в машинном выходе."""

    def test_both_checks_passed_prints_every_number(self):
        R = case("passed", "passed")
        self.assertEqual(R["status"], "OK")
        pe = R["reference"]["pe_history"]
        self.assertTrue(all(p["pe"] is not None and p["eps"] is not None for p in pe["points"]))
        self.assertIsNotNone(pe["current"])
        k6 = R["reference"]["panel"]["K6"]
        self.assertTrue(k6["last_year"] is not None and k6["g5"] is not None and k6["warn"])
        self.assertIn(K6_WARN, R["reference"]["panel"]["warnings"])
        self.assertIsNotNone(R["rank_record"]["market_cap"])
        self.assertEqual(R["reference"]["shares_gate"], {"shares": None, "eps": None})
        self.assertTrue(has_digit(line(R, PE_TITLE)) and has_digit(line(R, K6)) and has_digit(line(R, NOW)))


class TestCoverNotPassed(unittest.TestCase):
    """Обложка не пройдена / не выполнена: ни одной строки с числом акций расчёта (история, «сейчас», К6, капитализация)."""

    def check(self, R):
        pe = R["reference"]["pe_history"]
        for p in pe["points"]:
            self.assertIsNone(p["pe"])
            self.assertIsNone(p["eps"])
            self.assertEqual(p["why"], NO_SHARES)                # причина названа: не пустая строка и не ноль
        self.assertIsNone(pe["current"])
        self.assertEqual(pe["current_why"], NO_SHARES)
        k6 = R["reference"]["panel"]["K6"]
        self.assertEqual((k6["last_year"], k6["g5"], k6["why"]), (None, None, NO_SHARES))
        self.assertNotIn(K6_WARN, R["reference"]["panel"]["warnings"])
        self.assertIsNone(R["rank_record"]["market_cap"])
        self.assertEqual(R["rank_record"]["market_cap_why"], NO_SHARES)
        self.assertEqual(R["reference"]["shares_gate"], {"shares": NO_SHARES, "eps": None})
        self.assertEqual(line(R, PE_TITLE), PE_TITLE + NO_SHARES)
        self.assertEqual(line(R, NOW), NOW + NO_SHARES)
        self.assertEqual(line(R, K6), K6 + NO_SHARES)
        for l in (line(R, PE_TITLE), line(R, NOW), line(R, K6)):
            self.assertFalse(has_digit(l.replace("К6", "")), l)           # ни одной цифры, кроме номера строки К6

    def test_every_state_of_the_other_check_for_a_failed_cover(self):
        for eps in ("passed", "failed", "not_run"):
            R = case("failed", eps)
            self.assertEqual(R["shares_check"]["cover"]["state"], "failed")
            self.check(R)

    def test_every_state_of_the_other_check_for_a_cover_not_executed(self):
        for eps in ("passed", "failed", "not_run"):
            R = case("not_run", eps)
            self.assertEqual(R["shares_check"]["cover"]["state"], "not_run")
            self.check(R)

    def test_the_calculation_stopped_before_the_checks_is_a_not_executed_cover(self):
        I = A.build(facts_growing(cover=COVER["passed"]))
        I["price"] = G.refusal("NO_PRICES", "цены закрытия не получены")
        R = VAL.compute(I)
        self.assertFalse(R["shares_check"]["applies"])
        self.check(R)

    def test_an_unread_share_count_p11_prints_no_per_share_number(self):
        f = facts_growing(cover=COVER["passed"])
        us = f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["shares"]
        del us[-1]                                                      # число акций последнего года не прочитано
        R = A.calc(f)
        self.assertTrue(R["shares_check"]["unread"])
        self.check(R)

    def test_case_FOUR_cover_0_0164(self):
        """FOUR (10-K 0001794669-26-000010): в расчёте 1 333 686 акций, на обложке 81 239 315; акций «убывает» -- К6 раньше печатал −20,1 %."""
        ni = {2020: 20 * M, 2021: 40 * M, 2022: 60 * M, 2023: 86 * M, 2024: 230 * M, 2025: 119 * M}
        sh = {2020: 2_000_000, 2021: 2_000_000, 2022: 2_000_000, 2023: 1_942_054, 2024: 1_668_826, 2025: 1_333_686}
        f = T.make_facts(NetIncomeLoss=T.fact_rows(ni), WeightedAverageNumberOfDilutedSharesOutstanding=T.fact_rows(sh, unit="shares"),
                         NetCashProvidedByUsedInOperatingActivities=T.fact_rows({y: 300 * M for y in T.YEARS}))
        A.decorate(f, cover=(81_239_315,), eps_years=())
        R = A.calc(f, price=41.5)
        self.assertEqual(R["shares_check"]["cover"]["state"], "failed")
        self.check(R)
        R0 = A.calc(f, price=41.5, a2=A.OFF)                           # контроль: без файла дополнения числа прежние -- дефект действительно был
        self.assertIsNotNone(R0["reference"]["pe_history"]["current"])
        self.assertIsNotNone(R0["reference"]["panel"]["K6"]["last_year"])


class TestEpsFailed(unittest.TestCase):
    """Напечатанная прибыль на акцию не пройдена (обложка пройдена): история «цена / прибыль» и «сейчас» без числа, К6 и капитализация -- как были."""

    def test_pe_history_and_now_carry_no_number_and_the_reason_is_named(self):
        R = case("passed", "failed")
        self.assertEqual(R["shares_check"]["printed_eps"]["state"], "failed")
        pe = R["reference"]["pe_history"]
        for p in pe["points"]:
            self.assertEqual((p["pe"], p["eps"], p["why"]), (None, None, NO_EPS))
        self.assertEqual((pe["current"], pe["current_why"]), (None, NO_EPS))
        self.assertEqual(line(R, PE_TITLE), PE_TITLE + NO_EPS)
        self.assertEqual(line(R, NOW), NOW + NO_EPS)
        self.assertEqual(R["reference"]["shares_gate"], {"shares": None, "eps": NO_EPS})

    def test_lines_that_need_only_the_share_count_are_printed_as_they_were(self):
        R = case("passed", "failed")
        k6 = R["reference"]["panel"]["K6"]
        self.assertTrue(k6["last_year"] is not None and k6["g5"] is not None)
        self.assertNotIn("why", k6)
        self.assertTrue(has_digit(line(R, K6)))
        self.assertIn(K6_WARN, R["reference"]["panel"]["warnings"])
        self.assertIsNotNone(R["rank_record"]["market_cap"])

    def test_case_CELH_printed_0_25_against_computed_0_42(self):
        """CELH (10-K 0001341766-26-000024): 107 999 000 / 254 911 000 при напечатанных 0,25 -- отношение 1,69; история «цена / прибыль» раньше печаталась."""
        ni = {2020: 50 * M, 2021: 80 * M, 2022: 100 * M, 2023: 226_801_000, 2024: 145_074_000, 2025: 107_999_000}
        sh = {2020: 230 * M, 2021: 232 * M, 2022: 234 * M, 2023: 236_964_000, 2024: 237_404_000, 2025: 254_911_000}
        f = T.make_facts(NetIncomeLoss=T.fact_rows(ni), WeightedAverageNumberOfDilutedSharesOutstanding=T.fact_rows(sh, unit="shares"),
                         NetCashProvidedByUsedInOperatingActivities=T.fact_rows({y: 300 * M for y in T.YEARS}))
        A.decorate(f, cover=(256_975_993,), eps_years=(), eps_override={2025: 0.25, 2024: 0.45, 2023: 0.77})
        R = A.calc(f, price=35.1)
        self.assertEqual(R["shares_check"]["printed_eps"]["state"], "failed")
        self.assertEqual(R["shares_check"]["cover"]["state"], "passed")
        self.assertEqual(line(R, PE_TITLE), PE_TITLE + NO_EPS)
        self.assertEqual(line(R, NOW), NOW + NO_EPS)
        R0 = A.calc(f, price=35.1, a2=A.OFF)
        self.assertIsNotNone(R0["reference"]["pe_history"]["current"])


class TestEpsNotRun(unittest.TestCase):
    """Проверка «напечатанная прибыль на акцию» не выполнена (обложка пройдена): «не выполнена» не равно «пройдена» -- история «цена / прибыль» и «сейчас»
    чисел не печатают, для обоих движков. К6 и строки, которым нужна только численность акций, печатаются как есть."""

    def check(self, R):
        self.assertEqual(R["shares_check"]["cover"]["state"], "passed")
        self.assertEqual(R["shares_check"]["printed_eps"]["state"], "not_run")
        pe = R["reference"]["pe_history"]
        for p in pe["points"]:
            self.assertEqual((p["pe"], p["eps"], p["why"]), (None, None, NO_EPS_NOT_RUN))
        self.assertEqual((pe["current"], pe["current_why"]), (None, NO_EPS_NOT_RUN))
        self.assertEqual(R["reference"]["shares_gate"], {"shares": None, "eps": NO_EPS_NOT_RUN})
        self.assertEqual(line(R, PE_TITLE), PE_TITLE + NO_EPS_NOT_RUN)
        self.assertEqual(line(R, NOW), NOW + NO_EPS_NOT_RUN)
        self.assertNotEqual(NO_EPS_NOT_RUN, NO_EPS)                   # причина названа своя, не причина «не совпадает»

    def test_engine_a_pe_history_and_now_carry_no_number(self):
        R = case("passed", "not_run")
        self.assertEqual(R["engine"], "A")
        self.check(R)

    def test_engine_b_pe_history_and_now_carry_no_number(self):
        R = A.calc(A.facts_b(eps_years=()))
        self.assertEqual((R["status"], R["engine"]), ("OK", "B"))      # движок Б при «не выполнена» и пройденной обложке идёт дальше
        self.check(R)

    def test_k6_and_the_capitalisation_are_printed_as_they_were(self):
        R = case("passed", "not_run")
        k6 = R["reference"]["panel"]["K6"]
        self.assertTrue(k6["last_year"] is not None and k6["g5"] is not None)
        self.assertNotIn("why", k6)
        self.assertTrue(has_digit(line(R, K6)))
        self.assertIn(K6_WARN, R["reference"]["panel"]["warnings"])
        self.assertIsNotNone(R["rank_record"]["market_cap"])

    def test_engine_b_k6_and_the_capitalisation_are_printed_while_the_eps_check_is_not_run(self):
        R = A.calc(A.facts_b(eps_years=()))
        self.assertEqual((R["status"], R["engine"]), ("OK", "B"))
        self.assertIsNone(R["reference"]["shares_gate"]["shares"])
        self.assertIsNotNone(R["rank_record"]["market_cap"])
        self.assertNotIn("market_cap_why", R["rank_record"])
        self.assertTrue(has_digit(line(R, "  Капитализация (приближённо): ")))
        self.assertNotIn("why", R["reference"]["panel"]["K6"])


class TestEngineBLines(unittest.TestCase):
    """Инвариант движка Б (аудит #827, 2в): при не пройденной или не выполненной обложке строки движка Б чисел не печатают -- проверка на ВЫХОДЕ
    (текст, машинный выход, запись списка), а не ссылкой на построение. Положительный контроль: при пройденной обложке те же строки с числами есть."""
    B_PREFIXES = ("  Капитализация (приближённо): ", "  Чистая денежная позиция на акцию: ", "  Капитализация к выручке: ", "  Размывание: ")

    def test_positive_control_a_passed_cover_prints_the_engine_b_lines_with_numbers(self):
        R = A.calc(A.facts_b())
        self.assertEqual((R["status"], R["engine"]), ("OK", "B"))
        for pre in self.B_PREFIXES:
            self.assertTrue(has_digit(line(R, pre)), pre)
        self.assertIn("число акций: ", line(R, self.B_PREFIXES[0]))
        self.assertIsNotNone(R["steps"]["market_cap"])

    def test_no_engine_b_number_with_a_failed_or_not_executed_cover(self):
        for name, kw in (("failed", dict(cover=(500 * M,))), ("not_run", dict(cover=None))):
            for eps in ({}, dict(eps_years=()), dict(eps_override={2025: 9.0})):
                R = A.calc(A.facts_b(**kw, **eps))
                self.assertEqual(R["engine"], "B")
                self.assertEqual(R["shares_check"]["cover"]["state"], name)
                self.assertNotEqual(R["status"], "OK", (name, eps))
                text = VAL.render_text(R)
                for pre in self.B_PREFIXES + ("Расчёт по шагам (движок Б",):
                    self.assertFalse([l for l in text.split("\n") if l.startswith(pre)], (name, eps, pre))
                self.assertFalse([l for l in text.split("\n") if "число акций: " in l and l.startswith("  Капитализация")], (name, eps))
                self.assertFalse(R.get("steps"), (name, eps))           # в машинном выходе нет расчётных величин движка Б
                self.assertIsNone(R["rank_record"]["market_cap"], (name, eps))
                self.assertFalse(R["answer"].startswith("SPEC_"), (name, eps))


class TestGateContract(unittest.TestCase):
    """Контракт замка _shares_gate на собранном выходе: признак «число акций не прочитано» (п. 1.1) гасит строки «на акцию», что бы ни говорила обложка.
    В нынешней сборке при unread обложка не строится (cover = None), поэтому условие избыточно и пином на целом compute() не краснеет;
    состояние «unread при пройденной обложке» собирается здесь вручную из выхода compute() -- защита от будущей сборки, где обложка есть."""

    def test_an_unread_share_count_hides_per_share_lines_whatever_the_cover_says(self):
        R = case("passed", "passed")
        self.assertEqual(R["shares_check"]["cover"]["state"], "passed")
        self.assertEqual(VAL._shares_gate(R), {"shares": None, "eps": None})            # контроль: без unread -- ничего не гасится
        R["shares_check"]["unread"] = True
        self.assertEqual(VAL._shares_gate(R), {"shares": NO_SHARES, "eps": None})


class TestUntouched(unittest.TestCase):
    """Строки без деления на число акций и сам ответ -- те же во всех состояниях проверок, что и до гашения."""

    def test_k1_to_k5_debt_cash_age_and_the_answer_do_not_depend_on_the_masking(self):
        base = case("passed", "passed")
        for cover in COVER:
            for eps in EPS:
                R = case(cover, eps)
                for k in ("K1", "K2", "K3", "K4", "K5"):
                    self.assertEqual(R["reference"]["panel"][k], base["reference"]["panel"][k], (cover, eps, k))
                for k in ("age", "debt", "cash", "debt_minus_cash"):
                    self.assertEqual(R["reference"][k], base["reference"][k], (cover, eps, k))
                for l in (A.TITLE,):
                    self.assertTrue(any(x.startswith(l) for x in lines(R)))
                for prefix in ("  К1 ", "  К2 ", "  К3 ", "  К4 ", "  К5 ", "Долг: ", "Возраст данных: "):
                    self.assertEqual(line(R, prefix), line(base, prefix), (cover, eps, prefix))

    def test_the_answer_and_the_refusal_are_still_decided_by_the_checks_alone(self):
        """Гашение справки ничего не решает: отказ в каждом состоянии -- дословно тот, что назначает закон."""
        want = {("passed", "passed"): None, ("passed", "failed"): A.EPS_FAILED, ("passed", "not_run"): A.EPS_NOT_RUN_A,
                ("failed", "passed"): A.COVER_FAILED, ("failed", "failed"): A.COVER_FAILED, ("failed", "not_run"): A.COVER_FAILED,
                ("not_run", "passed"): A.COVER_NOT_RUN, ("not_run", "failed"): A.COVER_NOT_RUN, ("not_run", "not_run"): A.COVER_NOT_RUN}
        for (cover, eps), reason in want.items():
            R = case(cover, eps)
            self.assertEqual((R["status"] == "OK", (R["refusal"] or {}).get("reason")), (reason is None, reason), (cover, eps))

    def test_the_addendum_off_keeps_every_number(self):
        R = A.calc(facts_growing(cover=COVER["failed"]), a2=A.OFF)
        self.assertEqual(R["reference"]["shares_gate"], {"shares": None, "eps": None})
        self.assertIsNotNone(R["reference"]["pe_history"]["current"])
        self.assertIsNotNone(R["reference"]["panel"]["K6"]["last_year"])
        self.assertIsNotNone(R["rank_record"]["market_cap"])


class TestRank(unittest.TestCase):
    def test_a_masked_capitalisation_is_never_ranked_on_its_unconfirmed_number(self):
        ok = case("passed", "passed")
        bad = case("failed", "passed")
        ok["rank_record"]["ticker"], bad["rank_record"]["ticker"] = "OKK", "BAD"
        res = RANK.V.rank_list([ok["rank_record"], bad["rank_record"]])
        self.assertEqual([x["ticker"] for x in res["ranked"]], ["OKK"])        # безусловно: пригодная запись в списке есть, запись с погашенной капитализацией -- нет
        self.assertEqual([x["ticker"] for x in res["excluded"] if x["ticker"] == "BAD"], ["BAD"])


if __name__ == "__main__":
    unittest.main()
