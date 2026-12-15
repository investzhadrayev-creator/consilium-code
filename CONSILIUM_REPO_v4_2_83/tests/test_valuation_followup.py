"""Доработка расчёта оценки после #670 (заявка #676): чтение денег и долга, текст блока, независимость панели, опорные числа,
записанные снимки реальных компаний, список с вложенными папками и таблица для человека.

Пины проверяют СВОЙСТВО. Ожидаемые числа в классе TestAnchoredNumbers записаны ЧИСЛАМИ, посчитанными отдельно от кода движка
(арифметика по шагам -- в комментарии), чтобы ошибка в самой формуле не прошла вместе с пересчётом той же формулой.
К каждому пину есть мутация v4-2xx в tools/mutation_probe.py.
"""
import copy
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import test_valuation_run as T    # noqa: E402  (помощники сборки входов)
import valuation as VAL    # noqa: E402
import valuation_gather as G    # noqa: E402
import valuation_rank as RANK    # noqa: E402
import valuation_v4 as V    # noqa: E402

M = T.M
FIX = os.path.join(HERE, "fixtures", "valuation")


def stock(rows_by_tag):
    """Показатели на конец года: {тег: значение} для 2025 (мгновенные, USD)."""
    return {k: T.fact_rows({2025: v}, duration=False) for k, v in rows_by_tag.items()}


# ----------------------------------------------------------------------------- Часть 1: чтение денег и долга

class TestCashAndDebtReading(unittest.TestCase):
    def test_noncurrent_notes_are_read_and_added_to_current_debt(self):
        # ORCL: векселя без текущей части 122,342 млрд + весь текущий долг 7,199 млрд; раньше брался один текущий долг (7,2 млрд)
        f = T.make_facts(drop=("LongTermDebt",), **stock({"LongTermNotesPayable": 122_342 * M, "DebtCurrent": 7_199 * M}))
        d = T.inputs(facts=f)["debt"]
        self.assertEqual(d["value"], 129_541 * M)
        self.assertNotIn("liabilities_instead", d)

    def test_notes_and_loans_noncurrent_is_read_too(self):
        f = T.make_facts(drop=("LongTermDebt",), **stock({"LongTermNotesAndLoans": 50 * M, "LongTermDebtCurrent": 5 * M}))
        self.assertEqual(T.inputs(facts=f)["debt"]["value"], 55 * M)

    def test_combined_total_is_taken_alone_when_the_long_part_is_missing(self):
        # AVGO: есть только текущая часть 3,152 млрд и итог «весь долг» 67,12 млрд; итог берётся один, без прибавления текущей
        f = T.make_facts(drop=("LongTermDebt",), **stock({"LongTermDebtCurrent": 3_152 * M, "DebtLongtermAndShorttermCombinedAmount": 67_120 * M}))
        d = T.inputs(facts=f)["debt"]
        self.assertEqual(d["value"], 67_120 * M)
        self.assertEqual([c["tag"] for c in d["components"]], ["us-gaap:DebtLongtermAndShorttermCombinedAmount"])

    def test_combined_total_does_not_replace_a_long_term_line_that_exists(self):
        f = T.make_facts(**stock({"DebtLongtermAndShorttermCombinedAmount": 999 * M}))      # LongTermDebt 40 млн есть
        self.assertEqual(T.inputs(facts=f)["debt"]["value"], 40 * M)

    def test_line_that_includes_leases_is_not_read_as_debt(self):
        # AVGO/MELI: «долг и обязательства по аренде» -- смешанный показатель, в Долг не берётся: остаются все обязательства с пометкой
        f = T.make_facts(drop=("LongTermDebt",), **stock({"LongTermDebtAndCapitalLeaseObligations": 61_984 * M}))
        d = T.inputs(facts=f)["debt"]
        self.assertTrue(d["liabilities_instead"])
        self.assertEqual(d["value"], 80 * M)

    def test_gross_principal_of_a_single_instrument_is_not_read_as_debt(self):
        f = T.make_facts(drop=("LongTermDebt",), **stock({"DebtInstrumentCarryingAmount": 70 * M}))
        self.assertTrue(T.inputs(facts=f)["debt"]["liabilities_instead"])

    def test_securities_without_a_current_marker_are_not_short_term_investments(self):
        # NVDA: у «AvailableForSaleSecuritiesDebtSecurities» срока нет в названии (в нём могут быть вложения дольше года): в Деньги не берутся
        f = T.make_facts(drop=("ShortTermInvestments",), **stock({"AvailableForSaleSecuritiesDebtSecurities": 39_520 * M}))
        c = T.inputs(facts=f)["cash"]
        self.assertEqual((c["refused"], c["missing"]), ("CASH_UNREAD", "краткосрочных вложений"))

    def test_long_term_investments_are_not_cash(self):
        f = T.make_facts(drop=("ShortTermInvestments",), **stock({"LongTermInvestments": 5 * M, "MarketableSecuritiesNoncurrent": 3 * M}))
        self.assertEqual(T.inputs(facts=f)["cash"]["refused"], "CASH_UNREAD")


# ----------------------------------------------------------------------------- Часть 2: блок для человека без машинных слов

BAD = [re.compile(p) for p in (r"us-gaap", r"dei:", r"не определено — не определено", r"не рассчитано: не рассчитано",
                               r"Предупреждение: предупреждение", r"Причина: не рассчитано", r"не определено: не определено",
                               r"не определено — не определено", r"в год в год", r"не определено в год")]


def cut_years(facts, first):
    """Только годы с first и позже (чтобы не было истории за 5 лет)."""
    f = copy.deepcopy(facts)
    for v in f["facts"]["us-gaap"].values():
        for u, rows in v["units"].items():
            v["units"][u] = [r for r in rows if int(r["end"][:4]) >= first]
    return f


def loss(ocf=-8, **kw):
    f = T.loss_facts()
    f["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"] = T.fact_rows({y: ocf * M for y in T.YEARS})
    for k in kw.get("drop", ()):
        f["facts"]["us-gaap"].pop(k, None)
    return f


class TestHumanBlockHasNoMachineWords(unittest.TestCase):
    def scenarios(self):
        S = {}
        for p in (5.0, 15.0, 20.0):                                   # движок А: покупать / ждать / не покупать
            S["A%g" % p] = T.A(p)
        S["A_not_confirmed"] = T.A(facts=T.make_facts(NetCashProvidedByUsedInOperatingActivities=T.fact_rows({y: 4 * M for y in T.YEARS})))
        S["A_cash_part_missing"] = T.A(facts=T.make_facts(drop=("ShortTermInvestments",)))
        S["A_cash_other_part_missing"] = T.A(facts=T.make_facts(drop=("CashAndCashEquivalentsAtCarryingValue",)))
        S["A_cash_none"] = T.A(facts=T.make_facts(drop=("ShortTermInvestments", "CashAndCashEquivalentsAtCarryingValue")))
        S["A_debt_undefined"] = T.A(facts=T.make_facts(drop=("LongTermDebt", "Liabilities")))
        S["A_no_assets"] = T.A(facts=T.make_facts(drop=("Assets",)))
        S["A_short_history"] = T.A(facts=cut_years(T.make_facts(), 2021))
        S["A_debt_not_covered"] = T.A(facts=T.make_facts(NetCashProvidedByUsedInOperatingActivities=T.fact_rows({y: 1 * M for y in T.YEARS}),
                                                         LongTermDebt=T.fact_rows({y: 400 * M for y in T.YEARS}, duration=False)))
        S["A_debt_long"] = T.A(facts=T.make_facts(LongTermDebt=T.fact_rows({y: 400 * M for y in T.YEARS}, duration=False)))
        S["B_high_risk"] = T.A(5.0, facts=loss())
        S["B_above"] = T.A(20.0, facts=loss())
        S["B_not_above"] = T.A(2.0, facts=loss(ocf=0))
        S["B_no_comparison"] = T.A(20.0, facts=loss(drop=("CostOfRevenue",)))
        S["refused_no_facts"] = T.run(G.build_inputs("TST", T.AS_OF, None, T.make_subs(), T.make_rows(), "NASDAQ", addendum=T.NO_AD, addendum2=T.NO_AD2, addendum3=T.NO_AD3))
        return S

    def test_all_answers_of_both_engines_and_refusals_are_reached(self):
        got = {R["answer"] for R in self.scenarios().values()}
        self.assertGreaterEqual(got, {"BUY", "WAIT", "DONT_BUY", "NOT_COMPUTED", "SPEC_HIGH_RISK", "SPEC_REQUIRED_ABOVE",
                                      "SPEC_REQUIRED_NOT_ABOVE", "SPEC_NO_COMPARISON"})

    def test_no_machine_names_and_no_doubled_words_in_any_branch(self):
        for name, R in self.scenarios().items():
            text = VAL.render_text(R)
            for rx in BAD:
                self.assertIsNone(rx.search(text), (name, rx.pattern, rx.search(text) and text[max(0, rx.search(text).start() - 60):rx.search(text).end() + 60]))

    def test_machine_names_stay_in_the_json(self):
        R = T.A(facts=T.make_facts(drop=("ShortTermInvestments",)))
        self.assertIn("us-gaap:CashAndCashEquivalentsAtCarryingValue", R["inputs"]["cash"]["reason"])

    def test_exact_cash_wording(self):
        t = VAL.render_text(T.A(facts=T.make_facts(drop=("ShortTermInvestments",))))
        self.assertIn("Деньги: не определены — в отчёте найдены денежные средства, но не найдена строка краткосрочных вложений", t)
        t = VAL.render_text(T.A(facts=T.make_facts(drop=("CashAndCashEquivalentsAtCarryingValue",))))
        self.assertIn("Деньги: не определены — в отчёте найдены краткосрочные вложения, но не найдена строка денежных средств", t)
        t = VAL.render_text(T.A(facts=T.make_facts(drop=("ShortTermInvestments", "CashAndCashEquivalentsAtCarryingValue"))))
        self.assertIn("Деньги: не определены — в отчёте не найдены ни общая строка, ни строки денежных средств и краткосрочных вложений", t)

    def test_exact_debt_wording(self):
        t = VAL.render_text(T.A(facts=T.make_facts(drop=("LongTermDebt", "Liabilities"))))
        self.assertIn("Долг: не определён — ни строк долга, ни всех обязательств в отчётности нет", t)

    def test_exact_refusal_wording(self):
        t = VAL.render_text(T.A(facts=T.make_facts(NetCashProvidedByUsedInOperatingActivities=T.fact_rows({y: 4 * M for y in T.YEARS}))))
        self.assertIn("ОТВЕТ: Не рассчитано. Причина: прибыль за 3 года не подтверждена деньгами", t)

    def test_exact_panel_wording(self):
        t = VAL.render_text(T.A(facts=T.make_facts(drop=("Assets",))))
        self.assertIn("медиана не определено (мало истории)", t)
        t = VAL.render_text(T.A(5.0, facts=loss()))
        self.assertIn("К4 доля прибыли, пришедшая деньгами (3 года): не определено (сумма прибыли не положительна)", t)
        t = VAL.render_text(T.A(facts=cut_years(T.make_facts(), 2021)))
        self.assertIn("за 5 лет не определено", t)
        self.assertNotIn("за 5 лет не определено в год", t)

    def test_exact_debt_warning_wording_and_numbers_unchanged(self):
        R = T.A(facts=T.make_facts(NetCashProvidedByUsedInOperatingActivities=T.fact_rows({y: 1 * M for y in T.YEARS}),
                                   LongTermDebt=T.fact_rows({y: 400 * M for y in T.YEARS}, duration=False)))
        t = VAL.render_text(R)          # поток −2 млн в год: расчёт остановлен денежной проверкой, панель всё равно печатается
        self.assertIn("Предупреждение: свободный денежный поток не положителен — долг им не покрывается", t)
        R = T.A(facts=T.make_facts(LongTermDebt=T.fact_rows({y: 400 * M for y in T.YEARS}, duration=False)))
        # долг 400 млн, деньги 50 млн, поток 15 млн в год: (400 − 50) / 15 = 23,3 года
        self.assertIn("Предупреждение: чистый долг покрывается потоком за 23,3 года — дольше 5 лет", VAL.render_text(R))


# ----------------------------------------------------------------------------- Часть 3.1: панель не влияет на ответ

class TestPanelDoesNotChangeTheAnswer(unittest.TestCase):
    ONLY = {"внимание: высокий долг, в расчётной цене он не вычтен", "внимание: долг не определён"}

    def fakes(self, real):
        a = copy.deepcopy(real)
        a["K5"] = {"text": "долг не определён", "warn": False, "years": None, "undefined": True}
        b = copy.deepcopy(real)
        b["K5"] = {"text": "x", "warn": True, "years": 99.0, "warn_text": "x"}
        c = copy.deepcopy(real)
        for k in ("K2", "K3", "K4"):
            c[k] = {"value": None, "why": "не определено: вход не прочитан", "min": None, "max": None, "median": None, "last": {"value": None}}
        c["K6"] = {"last_year": None, "g5": None, "warn": False}
        c["K5"] = {"text": "не определено: Деньги не прочитаны", "warn": False, "years": None, "cash_unread": True}
        return [a, b, c]

    def test_substituted_panel_leaves_answer_valuation_buy_price_and_engine_alone(self):
        for price in (5.0, 15.0, 20.0):           # покупать / ждать / не покупать
            base = T.A(price)
            fakes = self.fakes(base["reference"]["panel"])
            for fake in fakes:
                with mock.patch.object(V, "quality_panel", return_value=fake):
                    R = T.A(price)
                for k in ("answer", "answer_text", "engine", "status", "portfolio", "refusal"):
                    self.assertEqual(R[k], base[k], (price, k))
                for k in ("V", "V1", "V2", "buy_price", "E0", "g"):
                    self.assertEqual(R["steps"][k], base["steps"][k], (price, k))
                self.assertLessEqual(set(R["lines"]) ^ set(base["lines"]), self.ONLY)       # меняться могут только строки-предупреждения

    def test_panel_still_changes_what_it_is_allowed_to(self):
        base = T.A(5.0)
        fake = self.fakes(base["reference"]["panel"])[0]
        with mock.patch.object(V, "quality_panel", return_value=fake):
            R = T.A(5.0)
        self.assertIn("внимание: долг не определён", R["lines"])
        self.assertNotEqual(R["lines"], base["lines"])


# ----------------------------------------------------------------------------- Часть 3.2: опорные числа, посчитанные отдельно

class TestAnchoredNumbers(unittest.TestCase):
    """Все ожидания ниже -- числа, а не вызовы кода движка. Постоянные: T_A = 1,12^10 = 3,10584820834420916224;
    A_A = (1 − 1/T_A) / 0,12 = 5,650223028410864893; T_B = 1,2^10 = 6,1917364224."""

    def test_engine_a_growth_branch_uber_snapshot(self):
        # Входы -- неокруглённые, из снимка UBER (SEC, документ 0001543151-26-000015), в млрд/млн, ФГ 2025, 2024, 2023:
        #   чистая прибыль 10 053 000 000 / 9 856 000 000 / 1 887 000 000; разводнённые акции 2 119 689 000 / 2 150 508 000 / 2 091 782 000
        #   E: 4,742676873824415 / 4,583103155161478 / 0,9021016530403264
        #   E3 = (4,742676873824415 + 4,583103155161478 + 0,9021016530403264) / 3 = 3,4092938940087398
        #   E1 = 4,74 не больше 1,5 × E3 = 5,11; поток 2025 = 10,10 − 0,336 = 9,76 млрд не меньше половины прибыли; но чистая прибыль 10,053 > 1,3 × операционной
        #   (разовые статьи, п. 3.5) -> база E0 = меньшая из E1 и E3 = 3,4092938940087398
        #   V1 = E0 / 0,12 = 28,41078245007283
        #   рост по выручке на акцию: за 5 лет (52,017 млрд / 2,119689 млрд акций) / (11,139 млрд / 1,75296 млрд) -> ^(1/5) − 1 = 0,3102669648887650
        #                              за 3 года (… / (31,877 млрд / 1,974928 млрд)) -> ^(1/3) − 1 = 0,1498706616676864; g = меньший = 0,1498706616676864
        #   прибыль десятого года = E0 × (1 + g)^10 = 13,77699097519221
        #   V2 = 13,77699097519221 × 15 / T_A = 66,53733562145173 (дивиденд 0)
        #   V = 66,54; цена покупки = 66,54 / 1,3 = 51,1846… -> 51,18
        R = self.snapshot("UBER")
        s = R["steps"]
        self.assertEqual((R["engine"], R["answer"]), ("A", "WAIT"))          # цена 63,86: выше цены покупки 51,18, не выше оценки 66,54
        for got, want in zip(s["E"], (4.742676873824415, 4.583103155161478, 0.9021016530403264)):
            self.assertAlmostEqual(got, want, delta=1e-12)
        self.assertAlmostEqual(s["E3"], 3.4092938940087398, delta=1e-12)
        self.assertAlmostEqual(s["E0"], 3.4092938940087398, delta=1e-12)
        self.assertAlmostEqual(s["V1"], 28.41078245007283, delta=1e-10)
        self.assertAlmostEqual(s["g"]["g"], 0.1498706616676864, delta=1e-13)
        self.assertAlmostEqual(s["V2_parts"]["e10"], 13.77699097519221, delta=1e-10)
        self.assertAlmostEqual(s["V2"], 66.53733562145173, delta=1e-9)
        self.assertEqual((s["V"], s["buy_price"]), (66.54, 51.18))

    @staticmethod
    def snapshot(t):
        return T.VAL.compute(Snap.inputs(t))

    def test_engine_a_no_growth_branch_valuation_equals_value_without_growth(self):
        # Прибыль на акцию 12 млн / 10 млн = 1,2 во все годы, выручка на акцию 10,0 во все годы -> рост 0 (не отрицательный).
        #   V1 = 1,2 / 0,12 = 10,00 ; V2 = 1,2 × 1^10 × 15 / T_A = 18 / 3,10584820834420916 = 5,79551825863253
        #   V1 > V2 -> V = V1 = 10,00; цена покупки = 10,00 / 1,3 = 7,6923 -> 7,69
        flat = lambda v: T.fact_rows({y: v for y in T.YEARS})
        R = T.A(15.0, facts=T.make_facts(NetIncomeLoss=flat(12 * M), RevenueFromContractWithCustomerExcludingAssessedTax=flat(100 * M),
                                         OperatingIncomeLoss=flat(12 * M)))
        s = R["steps"]
        self.assertAlmostEqual(s["E0"], 1.2, delta=1e-12)
        self.assertAlmostEqual(s["V1"], 10.0, delta=1e-12)
        self.assertAlmostEqual(s["V2"], 5.79551825863253, delta=1e-10)
        self.assertEqual((s["V"], s["buy_price"]), (10.0, 7.69))
        self.assertEqual(R["answer"], "DONT_BUY")         # цена 15 выше оценки 10,00

    def growth_facts(self, **over):
        # чистая прибыль и выручка растут на 10 % в год: NI = 10 млн × 1,1^k, k = 0..5 (2020..2025); акции 10 млн
        ni = {y: round(10 * M * 1.1 ** (y - 2020)) for y in T.YEARS}
        rev = {y: round(100 * M * 1.1 ** (y - 2020)) for y in T.YEARS}
        return T.make_facts(NetIncomeLoss=T.fact_rows(ni), RevenueFromContractWithCustomerExcludingAssessedTax=T.fact_rows(rev),
                            OperatingIncomeLoss=T.fact_rows({y: round(0.9 * v) for y, v in ni.items()}), **over)

    def test_engine_a_growth_branch_synthetic(self):
        # E по годам (на акцию, 10 млн акций): 1,0 / 1,1 / 1,21 / 1,331 / 1,4641 / 1,61051 (2020..2025)
        #   E1 = 1,61051; E3 = (1,61051 + 1,4641 + 1,331) / 3 = 1,468536667; E1 не больше 1,5 × E3 -> E0 = E1 = 1,61051
        #   g = 0,10 (и по прибыли, и по выручке на акцию, и за 5, и за 3 года)
        #   V1 = 1,61051 / 0,12 = 13,42091667 ; прибыль десятого года = 1,61051 × 1,1^10 = 4,17724817
        #   V2 = 4,177248169 × 15 / 3,10584820834 = 20,17443170 ; V = 20,17 ; цена покупки = 20,17 / 1,3 = 15,515 -> 15,52
        R = T.A(5.0, facts=self.growth_facts())
        s = R["steps"]
        self.assertAlmostEqual(s["E0"], 1.61051, delta=1e-9)
        self.assertAlmostEqual(s["g"]["g"], 0.10, delta=1e-9)
        self.assertAlmostEqual(s["V1"], 13.42091667, delta=1e-7)
        self.assertAlmostEqual(s["V2_parts"]["e10"], 4.177248169, delta=1e-8)
        self.assertAlmostEqual(s["V2"], 20.1744317, delta=1e-6)
        self.assertEqual((s["V"], s["buy_price"]), (20.17, 15.52))

    def test_engine_a_with_dividend_adds_d_times_a_a(self):
        # дивиденд выплачен 5 млн на 10 млн акций = 0,5 на акцию; поток на акцию 1,5 -> D = min(0,5; 1,5) = 0,5
        #   D × A_A = 0,5 × 5,650223028410865 = 2,8251115142 ; V2 = 20,17443170 + 2,82511151 = 22,99954321 ; V = 23,00 ; цена покупки 17,69
        R = T.A(5.0, facts=self.growth_facts(PaymentsOfDividendsCommonStock=T.fact_rows({y: 5 * M for y in T.YEARS})))
        s = R["steps"]
        self.assertAlmostEqual(s["D"]["value"], 0.5, delta=1e-12)
        self.assertAlmostEqual(s["V2_parts"]["dividends"], 2.8251115142, delta=1e-9)
        self.assertAlmostEqual(s["V2"], 22.99954321, delta=1e-6)
        self.assertEqual((s["V"], s["buy_price"]), (23.0, 17.69))

    def test_engine_b_required_revenue_and_required_growth(self):
        # Входы: цена 5,0; акции 10 млн; расход денег 11 млн в год (ОДП −8 млн, вложения 3 млн); выручка 30 / 24 / 19 / 15 млн; себестоимость 11 млн
        #   капитализация = 5 × 10 млн = 50 млн; размывание: от акций (10/9)^(1/3) − 1 = 0,0357442; от расхода 11 / 50 = 0,22 -> d = 0,22
        #   S10 = 10 млн × 1,22^10 = 73 046 314,154279; валовая маржа = (30 − 11) / 30 = 63 % -> целевая маржа 20 %
        #   R10 = 5 × T_B × S10 / (15 × 0,2) = 5 × 6,1917364224 × 73 046 314,154279 / 3 = 753 805 873,1185
        #   N = R10 / 30 млн = 25,1268624373 ; X = N^(1/10) − 1 = 0,3804282113
        R = T.A(5.0, facts=loss())
        s = R["steps"]
        self.assertAlmostEqual(s["dilution"]["d"], 0.22, delta=1e-12)
        self.assertAlmostEqual(s["s10"], 73046314.154279, delta=1e-3)
        self.assertAlmostEqual(s["r10"], 753805873.1185, delta=1e-2)
        self.assertAlmostEqual(s["n"], 25.1268624373, delta=1e-9)
        self.assertAlmostEqual(s["x"], 0.3804282113, delta=1e-9)


class Snap:
    """Записанные снимки (tests/fixtures/valuation, запись -- record_fixtures.py)."""
    @staticmethod
    def load(t):
        with open(os.path.join(FIX, "%s_20261208_sec.json" % t), encoding="utf-8") as fh:
            sec = json.load(fh)
        with open(os.path.join(FIX, "%s_20261208_px.json" % t), encoding="utf-8") as fh:
            px = json.load(fh)
        return sec, px

    @classmethod
    def inputs(cls, t):
        sec, px = cls.load(t)
        return G.build_inputs(t, "2026-12-08", sec["facts"], sec["subs"], {d: (v[0], v[1]) for d, v in px["rows"].items()}, px["exch"], addendum=T.NO_AD, addendum2=T.NO_AD2, addendum3=T.NO_AD3)


# ----------------------------------------------------------------------------- Часть 3.3: снимки реальных компаний

class TestRecordedSnapshots(unittest.TestCase):
    def test_price_in_every_snapshot_is_the_fixed_number_of_the_live_run(self):
        for t, p in (("UBER", 63.86), ("NVDA", 130.87), ("ORCL", 94.80), ("IONQ", 31.21)):
            I = Snap.inputs(t)
            self.assertEqual((I["price"]["value"], I["price"]["date"]), (p, "2026-12-07"), t)

    def test_uber_waits(self):
        R = VAL.compute(Snap.inputs("UBER"))
        self.assertEqual((R["engine"], R["answer"], R["steps"]["V"], R["steps"]["buy_price"]), ("A", "WAIT", 66.54, 51.18))
        self.assertEqual(R["inputs"]["debt"]["value"], 10_600_000_000)          # LongTermDebt + CommercialPaper (если есть)

    def test_nvda_does_not_buy_and_money_is_refused_with_named_missing_line(self):
        R = VAL.compute(Snap.inputs("NVDA"))
        s = R["steps"]
        self.assertEqual((R["engine"], R["answer"], s["V"], s["buy_price"]), ("A", "DONT_BUY", 59.03, 45.41))
        for got, want in zip(s["E"], (4.897895080362242, 2.938235768424448, 1.1932638331996792)):
            self.assertAlmostEqual(got, want, delta=1e-12)          # на базе после сплитов 10:1 (2024) и 4:1 (2021)
        c = R["inputs"]["cash"]
        # причина: строка баланса «Marketable securities» у NVDA в отчёте за 2026 ФГ идёт расширением компании (не us-gaap), а в us-gaap есть
        # только AvailableForSaleSecuritiesDebtSecurities без признака «текущие» -- они в Деньги не берутся (сомнительный случай, решает архитектор)
        self.assertEqual((c["refused"], c["missing"]), ("CASH_UNREAD", "краткосрочных вложений"))
        self.assertIsNone(R["reference"]["debt_minus_cash"])

    def test_orcl_is_not_computed_by_cash_check_and_debt_is_no_longer_the_current_part_only(self):
        R = VAL.compute(Snap.inputs("ORCL"))
        self.assertEqual(R["refusal"]["refused"], "CASH_NOT_CONFIRMED")
        self.assertEqual(R["answer"], "NOT_COMPUTED")
        d = R["inputs"]["debt"]
        self.assertEqual(d["value"], 122_342_000_000 + 7_199_000_000)          # LongTermNotesPayable + DebtCurrent
        self.assertEqual([c["tag"] for c in d["components"]], ["us-gaap:LongTermNotesPayable", "us-gaap:DebtCurrent"])      # а не итог «весь долг»
        self.assertEqual(R["inputs"]["cash"]["value"], 31_894_000_000)

    def test_ionq_is_engine_b_high_risk_with_all_liabilities_as_debt(self):
        R = VAL.compute(Snap.inputs("IONQ"))
        s = R["steps"]
        self.assertEqual((R["engine"], R["answer"]), ("B", "SPEC_HIGH_RISK"))
        self.assertAlmostEqual(s["r10"], 115_644_820_293.51, delta=1.0)
        self.assertEqual(s["risk"], ["долг больше денег при расходе денег", "почти без выручки или мало истории выручки"])
        d = R["inputs"]["debt"]
        self.assertTrue(d["liabilities_instead"])
        self.assertEqual(d["value"], 2_756_666_000)

    def test_snapshots_pass_the_publish_guard_text_and_have_no_machine_words(self):
        for t in ("UBER", "NVDA", "ORCL", "IONQ"):
            R = VAL.compute(Snap.inputs(t))
            R["law"] = VAL.G.law_info()
            R2 = VAL.compute(dict(R["inputs"], law=R["law"]))
            text = VAL.render_text(R2)
            for rx in BAD:
                self.assertIsNone(rx.search(text), (t, rx.pattern))

    def test_recorder_check_mode_passes_on_the_recorded_set(self):
        sys.path.insert(0, FIX)
        import record_fixtures as RF
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(RF.check(FIX), 0)
        self.assertIn("комплектов: 4, не прошли: 0", buf.getvalue())

    def test_recorder_check_mode_names_a_broken_set(self):
        sys.path.insert(0, FIX)
        import record_fixtures as RF
        d = tempfile.mkdtemp()
        sec, px = Snap.load("UBER")
        px["rows"]["2026-12-07"] = [63.86]                       # строка цен не в виде [закрытие, splitFactor]
        sec["facts"]["facts"]["us-gaap"]["SomethingElse"] = {"units": {}}
        for k, v in (("sec", sec), ("px", px)):
            with open(os.path.join(d, "UBER_20261208_%s.json" % k), "w", encoding="utf-8") as fh:
                json.dump(v, fh)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(RF.check(d), 1)
        self.assertIn("не в виде [закрытие, splitFactor]", buf.getvalue())
        self.assertIn("вне перечня", buf.getvalue())


# ----------------------------------------------------------------------------- Часть 4: список с вложенными папками и таблица

class TestRankFollowup(unittest.TestCase):
    def tree(self):
        d = tempfile.mkdtemp()
        items = [("AAA", T.inputs(10.0, ticker="AAA"), "AAA/AAA_2026-12-08_1530_facts_valuation.json"),
                 ("BBB", T.inputs(30.0, ticker="BBB"), "BBB_2026-12-08_valuation.json"),
                 ("CCC", T.inputs(20.0, ticker="CCC", facts=T.make_facts(drop=("Assets",))), "deep/CCC/CCC_2026-12-08_0900_facts_valuation.json")]
        for t, I, rel in items:
            p = os.path.join(d, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(VAL.compute(I), fh, ensure_ascii=False)
        return d

    def test_nested_folders_and_both_name_kinds_are_read(self):
        recs = RANK.records_from_dir(self.tree(), T.AS_OF, root=T.NO_TREE)
        self.assertEqual({x["ticker"] for x in recs}, {"AAA", "BBB", "CCC"})

    def test_files_of_other_names_are_not_read(self):
        d = self.tree()
        with open(os.path.join(d, "ZZZ_2026-12-08_valuation.txt"), "w", encoding="utf-8") as fh:
            fh.write("{}")
        with open(os.path.join(d, "ZZZ_notes.json"), "w", encoding="utf-8") as fh:
            fh.write("{}")
        self.assertEqual({x["ticker"] for x in RANK.records_from_dir(d, T.AS_OF, root=T.NO_TREE)}, {"AAA", "BBB", "CCC"})

    def test_markdown_table_content(self):
        d = self.tree()
        out = os.path.join(tempfile.mkdtemp(), "list.md")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(RANK.main(["--dir", d, "--as-of", T.AS_OF, "--markdown", out], root=T.NO_TREE), 0)
        text = open(out, encoding="utf-8").read()
        lines = text.split("\n")
        self.assertEqual(lines[0], "Справка, не совет. Правила не проверены на истории")
        self.assertIn("| Место | Компания | Доходность прибыли | Отдача на капитал | Дата расчёта |", text)
        # AAA дешевле BBB при том же качестве: доходность 14 млн / (100 млн + 40 млн − 50 млн) = 15,6 %; отдача 14 / (250 − 60) = 7,4 %
        self.assertIn("| 1 | AAA | 15,6 % | 7,4 % | 2026-12-08 |", text)
        self.assertRegex(text, r"\| 2 \| BBB \| \d+,\d %")
        self.assertIn("## Не вошли в упорядочивание", text)
        self.assertIn("- CCC: не вошла: показатель не определён", text)

    def test_markdown_lists_unreadable_and_not_computed_files_with_reason(self):
        d = self.tree()
        with open(os.path.join(d, "DDD_2026-12-08_valuation.json"), "w", encoding="utf-8") as fh:
            fh.write("{ битый")
        nr = VAL.compute(T.inputs(ticker="EEE", facts={"facts": {"us-gaap": {}}}))        # годов в отчётности нет: записи для списка нет
        with open(os.path.join(d, "EEE_2026-12-08_valuation.json"), "w", encoding="utf-8") as fh:
            json.dump(nr, fh, ensure_ascii=False)
        out = os.path.join(tempfile.mkdtemp(), "list.md")
        with redirect_stdout(io.StringIO()):
            RANK.main(["--dir", d, "--as-of", T.AS_OF, "--markdown", out], root=T.NO_TREE)
        text = open(out, encoding="utf-8").read()
        self.assertIn("- DDD: не вошла: файл расчёта не читается", text)
        self.assertIn("- EEE: не вошла: в файле расчёта нет записи для списка", text)

    def test_markdown_has_no_evaluative_words(self):
        out = os.path.join(tempfile.mkdtemp(), "list.md")
        with redirect_stdout(io.StringIO()):
            RANK.main(["--dir", self.tree(), "--as-of", T.AS_OF, "--markdown", out], root=T.NO_TREE)
        text = open(out, encoding="utf-8").read().lower()
        for w in ("покупать", "лучш", "худш", "отличн", "хорош", "плох", "рекомен", "недооцен", "переоцен"):
            self.assertNotIn(w, text)

    def test_markdown_is_written_even_when_nothing_is_ranked(self):
        out = os.path.join(tempfile.mkdtemp(), "list.md")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(RANK.main(["--dir", tempfile.mkdtemp(), "--as-of", T.AS_OF, "--markdown", out], root=T.NO_TREE), 4)
        self.assertIn("место в списке: не посчитано", open(out, encoding="utf-8").read())


# ----------------------------------------------------------------------------- Доработка #681: текущая часть долга, базис итога, «None», список, снимки цен

CURRENT_NOTE = "найдена только текущая часть долга: взяты все обязательства, с запасом"
BASIS_NOTE = "долг взят по общей строке до вычета дисконта и расходов на выпуск: может быть немного выше балансового"


class TestCurrentPartOnlyDebt(unittest.TestCase):
    def debt(self, tags, drop=("LongTermDebt",)):
        return T.inputs(facts=T.make_facts(drop=drop, **stock(tags)))["debt"]

    def test_every_current_only_line_gives_all_liabilities_with_note_and_keeps_the_found_part(self):
        for tag in ("LongTermDebtCurrent", "DebtCurrent", "ShortTermBorrowings", "CommercialPaper"):
            d = self.debt({tag: 7 * M})
            self.assertEqual(d["value"], 80 * M, tag)                      # все обязательства (80 млн в тестовых данных), не 7 млн
            self.assertTrue(d["liabilities_instead"], tag)
            self.assertEqual(d["note"], CURRENT_NOTE, tag)
            self.assertEqual(d["current_part_found"]["value"], 7 * M, tag)
            self.assertIn("us-gaap:" + tag, d["current_part_found"]["tag"])

    def test_current_part_is_printed_beside_as_reference(self):
        R = T.A(facts=T.make_facts(drop=("LongTermDebt",), **stock({"LongTermDebtCurrent": 7 * M})))
        t = VAL.render_text(R)
        self.assertIn("Долг: 80,0 млн $ (%s)" % CURRENT_NOTE, t)
        self.assertIn("найденная текущая часть долга (справка): 7,0 млн $", t)
        self.assertEqual(R["rank_record"]["debt"], 80 * M)
        self.assertEqual(R["reference"]["debt"]["current_part_found"]["value"], 7 * M)

    def test_current_part_with_a_long_part_is_still_summed_as_before(self):
        d = self.debt({"LongTermDebtCurrent": 7 * M, "LongTermDebtNoncurrent": 30 * M})
        self.assertEqual(d["value"], 37 * M)
        self.assertNotIn("liabilities_instead", d)
        self.assertNotIn("current_part_found", d)

    def test_current_only_and_no_liabilities_is_undefined_not_the_current_part(self):
        d = self.debt({"LongTermDebtCurrent": 7 * M}, drop=("LongTermDebt", "Liabilities"))
        self.assertEqual(d["refused"], "DEBT_UNDEFINED")
        self.assertEqual(d["current_part_found"]["value"], 7 * M)
        t = VAL.render_text(T.A(facts=T.make_facts(drop=("LongTermDebt", "Liabilities"), **stock({"LongTermDebtCurrent": 7 * M}))))
        self.assertIn("Долг: не определён", t)
        self.assertIn("найденная текущая часть долга (справка): 7,0 млн $", t)


class TestCombinedTotalBasis(unittest.TestCase):
    def R(self):
        return T.A(facts=T.make_facts(drop=("LongTermDebt",), **stock({"LongTermDebtCurrent": 3 * M, "DebtLongtermAndShorttermCombinedAmount": 60 * M})))

    def test_basis_is_in_the_record_the_rank_record_and_the_block(self):
        R = self.R()
        d = R["inputs"]["debt"]
        self.assertEqual((d["value"], d["basis"], d["basis_note"]), (60 * M, "combined_total_before_discount_and_issue_costs", BASIS_NOTE))
        self.assertEqual(R["rank_record"]["debt_basis"], "combined_total_before_discount_and_issue_costs")
        self.assertEqual(R["rank_record"]["debt_basis_note"], BASIS_NOTE)
        self.assertIn(BASIS_NOTE[0].upper() + BASIS_NOTE[1:], VAL.render_text(R))

    def test_other_debt_has_no_basis_mark(self):
        R = T.A()
        self.assertNotIn("basis", R["inputs"]["debt"])
        self.assertIsNone(R["rank_record"]["debt_basis"])
        self.assertNotIn("до вычета дисконта", VAL.render_text(R))


class TestNoNoneInText(unittest.TestCase):
    RX = re.compile(r"None|\bnan\b|\bnull\b", re.I)

    def check(self, name, text):
        m = self.RX.search(text)
        self.assertIsNone(m, (name, m and text[max(0, m.start() - 60):m.end() + 40]))

    def test_block_has_no_none_nan_null_in_any_branch(self):
        sc = TestHumanBlockHasNoMachineWords().scenarios()
        sc["current_only"] = T.A(facts=T.make_facts(drop=("LongTermDebt",), **stock({"LongTermDebtCurrent": 7 * M})))
        sc["current_only_no_liabilities"] = T.A(facts=T.make_facts(drop=("LongTermDebt", "Liabilities"), **stock({"LongTermDebtCurrent": 7 * M})))
        sc["combined"] = TestCombinedTotalBasis().R()
        for t in ("UBER", "NVDA", "ORCL", "IONQ"):
            sc["snap_" + t] = VAL.compute(Snap.inputs(t))
        for name, R in sc.items():
            self.check(name, VAL.render_text(R))

    def test_place_line_without_a_fiscal_year_does_not_print_none(self):
        r = V.rank_list([dict(ticker="A", op_income=10.0, market_cap=100.0, debt=0.0, cash=0.0, k1=0.1)])
        line = V.place_line(r, "A", None)
        self.check("place_line", line)
        self.assertIn("за год не определён", line)

    def test_rank_table_and_console_have_no_none_even_without_a_ticker(self):
        r = {"ranked": [], "excluded": [{"ticker": None, "reason": None}], "M": 0}
        self.check("markdown", RANK.markdown_table(r, [], [], T.AS_OF))
        self.assertIn("- (тикер не назван): причина не названа", RANK.markdown_table(r, [], [], T.AS_OF))


class TestRankExcludedFollowup(unittest.TestCase):
    def tree(self):
        return TestRankFollowup().tree()

    def put(self, d, name, R):
        with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
            json.dump(R, fh, ensure_ascii=False)

    def test_file_calculated_after_the_list_day_is_named_not_dropped(self):
        d = self.tree()
        R = VAL.compute(T.inputs(ticker="NEW"))
        R["rank_record"]["calc_date"] = "2026-12-20"                       # новее дня списка (T.AS_OF)
        self.put(d, "NEW_2026-12-20_valuation.json", R)
        recs, missing = RANK.scan_dir(d, T.AS_OF, root=T.NO_TREE)
        self.assertNotIn("NEW", {x["ticker"] for x in recs})
        self.assertIn({"ticker": "NEW", "reason": "не вошла: расчёт новее дня списка"}, missing)

    def test_newer_file_does_not_hide_an_earlier_valid_calculation(self):
        d = self.tree()
        R = VAL.compute(T.inputs(ticker="AAA"))
        R["rank_record"]["calc_date"] = "2026-12-20"
        self.put(d, "AAA_2026-12-20_valuation.json", R)
        recs, missing = RANK.scan_dir(d, T.AS_OF, root=T.NO_TREE)
        self.assertIn("AAA", {x["ticker"] for x in recs})
        self.assertNotIn("AAA", {x["ticker"] for x in missing})

    def run_both(self, d):
        out = os.path.join(tempfile.mkdtemp(), "l.md")
        buf = io.StringIO()
        with redirect_stdout(buf):
            RANK.main(["--dir", d, "--as-of", T.AS_OF, "--markdown", out], root=T.NO_TREE)
        with open(out, encoding="utf-8") as fh:
            return buf.getvalue(), fh.read()

    def test_console_and_markdown_show_the_same_excluded_list(self):
        d = self.tree()
        R = VAL.compute(T.inputs(ticker="NEW"))
        R["rank_record"]["calc_date"] = "2026-12-20"
        self.put(d, "NEW_2026-12-20_valuation.json", R)
        with open(os.path.join(d, "DDD_2026-12-08_valuation.json"), "w", encoding="utf-8") as fh:
            fh.write("{ битый")
        con, md = self.run_both(d)
        con_items = sorted(l[2:] for l in con.splitlines() if l.startswith("— "))
        md_items = sorted(l[2:] for l in md.split("## Не вошли в упорядочивание")[1].splitlines() if l.startswith("- "))
        self.assertEqual(con_items, md_items)
        for t in ("CCC: ", "DDD: не вошла: файл расчёта не читается", "NEW: не вошла: расчёт новее дня списка"):
            self.assertTrue(any(x.startswith(t) for x in con_items), (t, con_items))

    def test_console_names_unreadable_files_even_when_nothing_is_ranked(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "DDD_2026-12-08_valuation.json"), "w", encoding="utf-8") as fh:
            fh.write("{ битый")
        con, md = self.run_both(d)
        self.assertIn("— DDD: не вошла: файл расчёта не читается", con)
        self.assertIn("- DDD: не вошла: файл расчёта не читается", md)

    def test_markdown_table_function_directly(self):
        recs = [dict(ticker="A", calc_date="2026-12-08", op_income=10.0, market_cap=100.0, debt=0.0, cash=0.0, k1=0.1),
                dict(ticker="B", calc_date="2026-12-07", op_income=5.0, market_cap=100.0, debt=0.0, cash=0.0, k1=0.05)]
        r = V.rank_list(recs, "2026-12-08")
        t = RANK.markdown_table(r, recs, [{"ticker": "Z", "reason": "не вошла: файл расчёта не читается"},
                                                    {"ticker": "Y", "reason": "не вошла: расчёт новее дня списка"}], "2026-12-08")
        self.assertIn("| 1 | A | 10,0 % | 10,0 % | 2026-12-08 |", t)
        self.assertIn("| 2 | B | 5,0 % | 5,0 % | 2026-12-07 |", t)
        self.assertIn("- Z: не вошла: файл расчёта не читается", t)
        self.assertIn("- Y: не вошла: расчёт новее дня списка", t)
        self.assertEqual(t.splitlines()[0], RANK.MD_TOP)


class TestPriceSnapshotSource(unittest.TestCase):
    def test_every_price_file_names_its_source_and_value_matches_the_row(self):
        for t, v in (("UBER", 63.86), ("NVDA", 130.87), ("ORCL", 94.80), ("IONQ", 31.21)):
            _, px = Snap.load(t)
            ps = px["price_source"]
            self.assertEqual(ps["origin"], "Tiingo, цена закрытия 07.12.2026; значение из живого прогона, комментарий к #670", t)
            self.assertEqual((ps["provider"], ps["date"], ps["value"]), ("Tiingo", "2026-12-07", v), t)
            self.assertEqual(px["rows"]["2026-12-07"][0], ps["value"], t)

    def test_recorder_check_names_a_price_file_without_source(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("rf", os.path.join(FIX, "record_fixtures.py"))
        rf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rf)
        d = tempfile.mkdtemp()
        for k in ("sec", "px"):
            src = os.path.join(FIX, "UBER_20261208_%s.json" % k)
            data = json.load(open(src, encoding="utf-8"))
            if k == "px":
                data.pop("price_source")
            json.dump(data, open(os.path.join(d, "UBER_20261208_%s.json" % k), "w", encoding="utf-8"))
        with redirect_stdout(io.StringIO()) as buf:
            code = rf.check(d)
        self.assertEqual(code, 1)
        self.assertIn("price_source", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
