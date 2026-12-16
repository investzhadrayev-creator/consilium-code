"""Дополнение 3 к правилам оценки ред. 4 (ПРОЕКТ, карточка #956; файла закона в репозитории нет): прибыль на акцию от прибыли, приходящейся на
обыкновенные акции (us-gaap:NetIncomeLossAvailableToCommonStockholdersDiluted), под замком по файлу.

Файл закона в этот репозиторий НЕ входит: состояние замка задаётся каталогом с файлом (ON) или без него (OFF) -- как у дополнений 1 и 2.
Пины -- consumer-tests на выходе compute() / render_text() / can_publish(): свойства (источник года назван, неоднозначная строка не подставляется
молча, проверка 1.3 и расчёт берут один числитель, без файла вывод прежний), а не тикеры. К каждой ветке есть мутация v4-4xx в tools/mutation_probe.py.
"""
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import test_valuation_run as T    # noqa: E402
import test_valuation_addendum2 as A2    # noqa: E402
import valuation as VAL    # noqa: E402
import valuation_gather as G    # noqa: E402
import valuation_v4 as V    # noqa: E402

M = T.M
FILE3 = "mailbox/DECISION_2026-12-16_VALUATION_RULES_v4_ADDENDUM_3.md"
COMMON_TAG = "NetIncomeLossAvailableToCommonStockholdersDiluted"
BASIC_TAG = "NetIncomeLossAvailableToCommonStockholdersBasic"
SRC_COMMON = "прибыль для обыкновенных акций (разводнённый расчёт)"      # слова источника: дословно из проекта правила П-1/П-3
SRC_BASIC = "прибыль для обыкновенных акций (базовая)"
SRC_NET = "чистая прибыль"
_tmp = []


def root_with_file():
    d = tempfile.mkdtemp()
    _tmp.append(d)
    os.makedirs(os.path.join(d, "mailbox"))
    for name in (FILE3, A2.FILE2):          # дополнение 2 тоже принято в этом дереве: расчёт идёт с проверками числа акций
        with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
            fh.write("тестовый файл %s (в репозиторий не входит)\n" % name)
    return d


ROOT_ON = root_with_file()
ROOT_OFF = os.path.join(tempfile.gettempdir(), "consilium_addendum3_off_root_does_not_exist")
ON3 = G.addendum3_info(root=ROOT_ON)
A2_ON = G.addendum2_info(root=ROOT_ON)


def tearDownModule():
    for d in _tmp:
        shutil.rmtree(d, ignore_errors=True)


def facts_with(common=None, extra_rows=None, unit="USD", accn_of=None, printed_by="common", basic=None, basic_extra=None):
    """Устойчивая прибыль (10 млн акций, чистая прибыль 10…15 млн) + строка «для обыкновенных акций» за годы common {год: число}.
    Напечатанная прибыль на акцию -- printed_by="common": по числителю «для обыкновенных» там, где он есть (так в отчётах);
    printed_by="net_income": по чистой прибыли (строка «для обыкновенных» лежит в данных, но отчёт напечатал по чистой)."""
    common = common or {}
    ni = dict(zip(T.YEARS, [10 * M, 11 * M, 12 * M, 13 * M, 14 * M, 15 * M]))
    top = {**(basic or {}), **common}         # напечатанная прибыль на акцию -- по строке «для обыкновенных»: разводнённой, а где её нет -- базовой
    printed = {y: (top.get(y) if (top.get(y) is not None and printed_by == "common") else ni[y]) / (10 * M) for y in (2023, 2024, 2025)}
    f = A2.decorate(A2.facts_a(), eps_override=printed)
    if common:
        rows = T.fact_rows(common, unit=unit, accn_fn=accn_of or T.accn)
        f["facts"]["us-gaap"][COMMON_TAG] = rows
    for y, v in (extra_rows or []):
        f["facts"]["us-gaap"].setdefault(COMMON_TAG, {"units": {unit: []}})["units"].setdefault(unit, []).extend(
            T.fact_rows({y: v}, unit=unit)["units"][unit])
    if basic:
        f["facts"]["us-gaap"][BASIC_TAG] = T.fact_rows(basic, unit=unit, accn_fn=accn_of or T.accn)
    for y, v in (basic_extra or []):
        f["facts"]["us-gaap"].setdefault(BASIC_TAG, {"units": {unit: []}})["units"].setdefault(unit, []).extend(
            T.fact_rows({y: v}, unit=unit)["units"][unit])
    return f


def build(facts, a3=ON3, price=15.0):
    return G.build_inputs("TST", T.AS_OF, facts, T.make_subs(), T.make_rows(price, ()), "NASDAQ", addendum=T.NO_AD, addendum2=copy.deepcopy(A2_ON),
                          addendum3=copy.deepcopy(a3) if a3 else False)


def calc(facts, **kw):
    return VAL.compute(build(facts, **kw))


def text(R):
    return VAL.render_text(R)


def year(R, y):
    return next(x for x in R["eps_input"]["years"] if x["end"] == T.end(y))


ALL3 = {2023: 6 * M, 2024: 7 * M, 2025: 8 * M}          # для обыкновенных акций заметно меньше чистой прибыли (13/14/15 -> 6/7/8 млн)
CLOSE = {2023: 12.35 * M, 2024: 13.3 * M, 2025: 14.25 * M}      # 95% чистой прибыли: проверка 1.3 проходит при любом из двух числителей


class TestLock(unittest.TestCase):
    def test_without_the_file_the_output_is_the_old_one_to_the_byte_whatever_the_facts_carry(self):
        a = calc(facts_with(ALL3, printed_by="net_income"), a3=None)       # в данных строка «для обыкновенных» есть
        b = calc(facts_with({}), a3=None)                                  # строки нет
        self.assertNotIn("eps_input", a)
        self.assertNotIn("addendum3", a["inputs"])
        self.assertNotIn("eps_numerator", a["inputs"])
        self.assertEqual(json.dumps(VAL._canon(a), sort_keys=True, ensure_ascii=False), json.dumps(VAL._canon(b), sort_keys=True, ensure_ascii=False))
        self.assertEqual(text(a), text(b))
        self.assertNotIn("Источник прибыли на акцию", text(a))
        self.assertEqual(a["status"], "OK")

    def test_the_gather_step_reads_the_file_like_the_other_locks(self):
        self.assertIsNone(G.addendum3_info(root=ROOT_OFF))
        self.assertTrue(ON3["accepted"] and len(ON3["sha256"]) == 64 and ON3["file"] == FILE3)
        self.assertEqual(V.ADDENDUM3_FILE, FILE3)

    def test_a_calculation_claiming_the_addendum_without_the_file_is_not_published_and_the_reverse_and_a_foreign_sha(self):
        R = calc(facts_with(ALL3))
        self.assertEqual(VAL.can_publish(R, text(R), root=ROOT_ON), (True, []))
        ok, why = VAL.can_publish(R, text(R), root=ROOT_OFF)
        self.assertFalse(ok)
        self.assertIn(VAL.ADDENDUM3_NOT_ACCEPTED, why)
        R0 = calc(facts_with(ALL3), a3=None)                                  # файл есть, а выход читал «не принято»
        ok, why = VAL.can_publish(R0, text(R0), root=ROOT_ON)
        self.assertIn(VAL.ADDENDUM3_FILE_IGNORED, why)
        I2 = build(facts_with(ALL3))
        I2["addendum3"]["sha256"] = "0" * 64
        R2 = VAL.compute(I2)
        self.assertIn(VAL.ADDENDUM3_NOT_ACCEPTED, VAL.can_publish(R2, text(R2), root=ROOT_ON)[1])

    def test_property_the_on_state_is_not_reached_by_a_dict_without_accepted_or_sha(self):
        for bad in ({"file": FILE3, "accepted": True}, {"file": FILE3, "sha256": "a" * 64}, {"file": FILE3, "accepted": False, "sha256": "a" * 64}, None, "x"):
            self.assertFalse(V.addendum3_on(bad))
        self.assertFalse(V.addendum3_accepted({"file": "other.md", "sha256": ON3["sha256"]}, ROOT_ON))


class TestNumerator(unittest.TestCase):
    def test_property_every_year_with_one_printed_value_takes_it_and_the_eps_follows(self):
        R = calc(facts_with(ALL3))
        for y, v in ALL3.items():
            yr = year(R, y)
            self.assertEqual((yr["source"], yr["source_ru"], yr["value"], yr["tag"]), ("common", SRC_COMMON, v, V.EPS_COMMON_TAG))
            self.assertEqual(yr["accn"], T.accn(y))
        self.assertEqual(R["steps"]["E"], [8 * M / (10 * M), 7 * M / (10 * M), 6 * M / (10 * M)])

    def test_the_net_income_is_kept_next_to_the_common_one_for_the_years_where_the_source_changed(self):
        yr = year(calc(facts_with(ALL3)), 2025)
        self.assertEqual((yr["net_income"], yr["common_values"]), (15 * M, [8 * M]))

    def test_a_year_without_the_line_takes_net_income_and_says_why(self):
        R = calc(facts_with({2025: 8 * M}))
        y24 = year(R, 2024)
        self.assertEqual((y24["source"], y24["value"]), ("net_income", 14 * M))
        self.assertIn("не напечатана", y24["why"])
        self.assertEqual(R["steps"]["E"][1], 1.4)

    def test_property_an_ambiguous_line_makes_the_year_unread_no_value_no_fallback(self):       # правка 2: неоднозначность не подменяется
        R = calc(facts_with({2020: 8 * M}, extra_rows=[(2020, 9 * M)], printed_by="net_income"), a3=ON3)          # ранний год (не из трёх последних)
        y20 = year(R, 2020)
        self.assertEqual((y20["source"], y20["value"], y20["common_values"]), (None, None, [8 * M, 9 * M]))
        self.assertTrue(y20["unread"])
        self.assertIn("напечатана несколькими значениями", y20["why"])
        self.assertIn("выбрать нечем", y20["why"])
        self.assertNotIn(str(20 * M), y20["why"])
        self.assertEqual(y20["net_income"], 10 * M)                      # чистая прибыль лежит рядом, но числителем года не стала

    def test_property_ambiguity_on_the_first_step_does_not_fall_to_the_basic_line_or_to_net_income(self):
        f = facts_with({2020: 8 * M}, extra_rows=[(2020, 9 * M)], basic={2020: 7 * M}, printed_by="net_income")
        R = calc(f)
        y20 = year(R, 2020)
        self.assertEqual((y20["source"], y20["value"]), (None, None))     # (б) = 7 млн есть, но НЕ берётся
        self.assertEqual(y20["common_basic_values"], [7 * M])
        self.assertNotIn("(базовая)", text(R).split("Источник прибыли на акцию по годам")[1].split("2020")[1].split(";")[0])
        self.assertFalse(y20["used"])

    def test_property_ambiguity_on_the_basic_step_is_also_unread_and_does_not_fall_to_net_income(self):
        R = calc(facts_with({}, basic={2020: 7 * M}, basic_extra=[(2020, 6 * M)], printed_by="net_income"))
        y20 = year(R, 2020)
        self.assertEqual((y20["source"], y20["value"]), (None, None))
        self.assertIn("базовая", y20["why"])
        self.assertIn("выбрать нечем", y20["why"])

    def test_an_early_year_unread_does_not_take_part_and_the_calculation_goes_on(self):
        for tail in ("common", "basic"):
            kw = ({"common": {2020: 8 * M}, "extra_rows": [(2020, 9 * M)]} if tail == "common" else {"basic": {2020: 7 * M}, "basic_extra": [(2020, 6 * M)]})
            R = calc(facts_with(printed_by="net_income", **kw))
            self.assertEqual(R["status"], "OK", R.get("refusal"))
            self.assertIsNone(R["eps_input"]["mixed_warning"])      # непрочитанный год не делает ряд смешанным
            self.assertFalse(year(R, 2020)["used"])
            self.assertIn("2020 — не прочитано (строка", text(R))
            self.assertTrue(all(x is not None for x in R["steps"]["E"]))

    def test_property_ambiguity_in_any_of_the_last_three_years_refuses_the_calculation_with_the_named_reason(self):
        for y in (2025, 2024, 2023):
            for tail in ("common", "basic"):
                kw = ({"common": {y: 8 * M}, "extra_rows": [(y, 9 * M)]} if tail == "common" else {"basic": {y: 7 * M}, "basic_extra": [(y, 6 * M)]})
                R = calc(facts_with(printed_by="net_income", **kw))
                self.assertEqual((R["status"], R["answer"]), ("NOT_COMPUTED", "NOT_COMPUTED"), (y, tail))
                self.assertEqual(R["refusal"]["refused"], "EARNINGS_UNREAD")                  # существующее правило непрочитанной прибыли
                t = text(R)
                self.assertIn("%d — не прочитано (строка" % y, t)
                self.assertIn("напечатана несколькими значениями", t)                          # причина названа
                self.assertIn("выбрать нечем", t)
                self.assertTrue(year(R, y)["unread"])

    def test_check_13_does_not_compare_an_unread_year_and_names_the_reason(self):
        I = build(facts_with({2025: 8 * M}, extra_rows=[(2025, 9 * M)], printed_by="net_income"))
        c = VAL._context(I)
        sc = VAL._shares_base(I)
        VAL._shares_checks(sc, I, c, "A")
        y25 = sc["printed_eps"]["years"][0]
        self.assertFalse(y25["checked"])
        self.assertIn("не прочитана", y25["why"])
        self.assertIn("выбрать нечем", y25["why"])
        self.assertIsNone(y25["computed"])
        self.assertTrue(sc["printed_eps"]["years"][1]["checked"])             # остальные годы проверяются как обычно

    def test_the_basic_line_is_taken_when_the_diluted_one_is_absent_and_named_so(self):
        R = calc(facts_with(basic=ALL3))
        for y, v in ALL3.items():
            yr = year(R, y)
            self.assertEqual((yr["source"], yr["source_ru"], yr["value"], yr["tag"]), ("common_basic", SRC_BASIC, v, V.EPS_COMMON_BASIC_TAG))
        self.assertEqual(R["steps"]["E"], [8 * M / (10 * M), 7 * M / (10 * M), 6 * M / (10 * M)])
        self.assertIn(SRC_BASIC, text(R))

    def test_the_diluted_line_wins_over_the_basic_one_when_both_are_printed(self):
        R = calc(facts_with(ALL3, basic={y: v + M for y, v in ALL3.items()}))
        for y, v in ALL3.items():
            self.assertEqual((year(R, y)["source"], year(R, y)["value"]), ("common", v))

    def test_neither_line_means_net_income_with_the_reason_for_both_lines(self):
        R = calc(facts_with({}))
        y25 = year(R, 2025)
        self.assertEqual((y25["source"], y25["value"], y25["unread"]), ("net_income", 15 * M, False))
        self.assertIn("разводнённая» в документе числа акций не напечатана", y25["why"])
        self.assertIn("базовая» в документе числа акций не напечатана", y25["why"])

    def test_three_sources_in_one_series_give_the_warning_naming_all_three(self):
        R = calc(facts_with({2025: 8 * M}, basic={2024: 7 * M}))
        w = R["eps_input"]["mixed_warning"]
        self.assertEqual(R["status"], "OK")
        for word in (SRC_COMMON, SRC_BASIC, SRC_NET):
            self.assertIn(word, w)

    def test_the_same_value_repeated_in_one_document_is_one_value_not_ambiguity(self):
        R = calc(facts_with({2025: 8 * M}, extra_rows=[(2025, 8 * M)]))
        self.assertEqual(year(R, 2025)["source"], "common")

    def test_the_line_of_another_document_or_another_unit_is_not_the_line_of_the_year(self):
        R = calc(facts_with(ALL3, accn_of=lambda y: "0000000009-99-%06d" % y))
        self.assertTrue(all(year(R, y)["source"] == "net_income" for y in ALL3))
        R = calc(facts_with(ALL3, unit="EUR"))
        self.assertTrue(all(year(R, y)["source"] == "net_income" for y in ALL3))

    def test_only_the_earnings_per_share_inputs_change_everything_else_is_the_same(self):
        R3, R0 = calc(facts_with(CLOSE)), calc(facts_with(CLOSE), a3=None)
        self.assertEqual((R3["status"], R0["status"]), ("OK", "OK"))
        for k in ("fcf", "cash_check"):
            self.assertEqual(R3["steps"].get(k), R0["steps"].get(k))
        i3, i0 = R3["inputs"]["series"], R0["inputs"]["series"]
        self.assertEqual(i3, i0)                                                       # ряды чистой прибыли, выручки, потока, акций -- те же
        self.assertEqual(R3["inputs"]["price"], R0["inputs"]["price"])
        self.assertEqual(R3["shares_check"]["cover"]["state"], R0["shares_check"]["cover"]["state"])
        self.assertEqual(R3["shares_check"]["proportion"]["net_income"], 15 * M)       # п. 1.4 по чистой прибыли
        self.assertEqual(R3["steps"]["E"], [1.425, 1.33, 1.235])
        self.assertEqual(R0["steps"]["E"], [1.5, 1.4, 1.3])

    def test_the_effect_reaches_the_valuation_not_only_the_label(self):
        R3, R0 = calc(facts_with(CLOSE)), calc(facts_with(CLOSE), a3=None)
        self.assertEqual((R3["status"], R0["status"]), ("OK", "OK"))
        self.assertNotEqual(R3["steps"]["E0"], R0["steps"]["E0"])
        self.assertNotEqual(R3["steps"]["growth"], R0["steps"]["growth"])


class TestCheck13OneNumerator(unittest.TestCase):
    def test_property_the_check_and_the_calculation_share_one_numerator(self):
        for common in (CLOSE, {2025: 14.25 * M}, {2024: 13.3 * M, 2023: 12.35 * M}, {}):
            R = calc(facts_with(common))
            self.assertEqual(R["status"], "OK")
            for i, y in enumerate((2025, 2024, 2023)):
                chk = R["shares_check"]["printed_eps"]["years"][i]
                self.assertEqual(chk["computed"], R["steps"]["E"][i])                     # проверяемая == идущая в расчёт
                self.assertEqual(chk["net_income"], year(R, y)["value"])                  # числитель проверки == числитель года

    def test_with_the_common_line_the_printed_eps_passes_and_the_old_numerator_would_not(self):
        R3, R0 = calc(facts_with(ALL3)), calc(facts_with(ALL3), a3=None)
        self.assertEqual(R3["shares_check"]["printed_eps"]["state"], "passed")
        self.assertEqual(R0["shares_check"]["printed_eps"]["state"], "failed")
        self.assertEqual(R0["answer"], "NOT_COMPUTED")
        self.assertNotEqual(R3["answer"], "NOT_COMPUTED")

    def test_the_limits_and_the_threshold_are_not_changed(self):
        self.assertEqual((V.EPS_LO, V.EPS_HI, V.EPS_MIN_PRINTED), (V.Fraction(90, 100), V.Fraction(110, 100), V.Fraction(5, 100)))
        R = calc(facts_with(ALL3))
        ek = R["shares_check"]["printed_eps"]
        self.assertEqual((ek["limits"], ek["min_printed"]), ([0.9, 1.1], 0.05))

    def test_the_document_of_the_check_is_the_document_of_the_numerator(self):
        R = calc(facts_with({2025: 8 * M}))
        for i, y in enumerate((2025, 2024, 2023)):
            self.assertEqual(R["shares_check"]["printed_eps"]["years"][i]["ni_accn"], year(R, y)["accn"])


class TestSourcesPrinted(unittest.TestCase):
    def test_every_year_is_named_in_plain_words_with_the_document_number(self):
        R = calc(facts_with({2025: 8 * M, 2024: 7 * M}))
        t = text(R)
        line = next(l for l in t.split("\n") if l.startswith("Источник прибыли на акцию по годам"))
        for y in range(2020, 2026):
            self.assertIn("%d — " % y, line)
            self.assertIn(T.accn(y), line)
        self.assertIn(SRC_COMMON, line)
        self.assertIn(SRC_NET, line)

    def test_mixed_sources_give_a_warning_and_the_calculation_goes_on(self):
        R = calc(facts_with({2025: 8 * M, 2024: 7 * M}))
        self.assertEqual(R["status"], "OK")
        w = R["eps_input"]["mixed_warning"]
        self.assertTrue(w and "разный" in w and "2025 — %s" % SRC_COMMON in w and "2023 — %s" % SRC_NET in w)
        self.assertEqual(text(R).split("\n").count(w), 1)           # один раз, рядом с ответом

    def test_one_source_for_all_years_gives_no_warning(self):
        self.assertIsNone(calc(facts_with(dict(zip(T.YEARS, [5 * M] * 6))))["eps_input"]["mixed_warning"])
        self.assertIsNone(calc(facts_with({}))["eps_input"]["mixed_warning"])

    def test_a_year_that_does_not_take_part_does_not_make_the_sources_mixed(self):
        self.assertIsNone(V.eps_sources_mixed([("2025-12-31", "common"), ("2024-12-31", None)]))
        self.assertIsNotNone(V.eps_sources_mixed([("2025-12-31", "common"), ("2024-12-31", "net_income")]))

    def test_all_history_years_are_in_the_block_not_only_the_last_three(self):
        self.assertEqual(len(calc(facts_with(ALL3))["eps_input"]["years"]), 6)

    def test_the_pure_pick_is_the_whole_rule(self):
        self.assertEqual(V.eps_numerator_pick([5])["source"], "common")
        self.assertEqual(V.eps_numerator_pick([5, 5])["source"], "common")
        self.assertEqual(V.eps_numerator_pick([])["source"], "net_income")
        self.assertEqual(V.eps_numerator_pick(None)["source"], "net_income")
        self.assertEqual(V.eps_numerator_pick([5, 6])["value"], None)
        self.assertEqual((V.eps_numerator_pick([5, 6])["source"], V.eps_numerator_pick([5, 6])["unread"]), (None, True))
        self.assertEqual(V.eps_numerator_pick([], [7])["source"], "common_basic")
        self.assertEqual(V.eps_numerator_pick([5], [7])["source"], "common")
        self.assertEqual(V.eps_numerator_pick([5, 6], [7])["source"], None)          # неоднозначность на (а): (б) не берётся
        self.assertEqual(V.eps_numerator_pick([], [7, 8])["source"], None)           # неоднозначность на (б): чистая прибыль не берётся
        self.assertEqual(V.eps_numerator_pick([0])["value"], 0)               # ноль -- напечатанное значение, а не «нет»


if __name__ == "__main__":
    unittest.main()


class TestAuditPR959(unittest.TestCase):
    """Замечания аудита PR #959 (карточка #990)."""

    def _inputs_without_net_income_document(self):
        f = facts_with({2025: 8 * M})
        I = build(f)
        for x in I["series"]["net_income"]:
            if isinstance(x, dict):
                x.pop("accn", None)
        I["eps_numerator"] = G.eps_numerator_inputs(f, I)
        return I

    def test_property_the_net_income_document_is_never_replaced_by_the_shares_document(self):
        I = self._inputs_without_net_income_document()
        for r in I["eps_numerator"]:
            if r["source"] == "net_income":
                self.assertIsNone(r["accn"], r)                 # документ числа акций у года есть, но документом чистой прибыли не становится
        R = VAL.compute(I)
        line = next(l for l in VAL.render_text(R).split("\n") if l.startswith("Источник прибыли на акцию по годам"))
        self.assertIn("2024 — %s (документ не определён)" % SRC_NET, line)
        self.assertNotIn(T.accn(2024), line)
        self.assertIn(T.accn(2025), line)                        # у года из строки «для обыкновенных» документ свой и назван

    def test_an_undefined_net_income_document_does_not_pass_check_13_the_year_is_not_checked_with_the_reason(self):
        I = self._inputs_without_net_income_document()
        c = VAL._context(I)
        sc = VAL._shares_base(I)
        VAL._shares_checks(sc, I, c, "A")
        y24 = sc["printed_eps"]["years"][1]
        self.assertFalse(y24["checked"])
        self.assertIsNone(y24["ni_accn"])
        self.assertIn("не определён", y24["why"])

    def _mixed_refusal(self):
        # 2025 из строки «для обыкновенных», остальные из чистой прибыли (ряд смешанный); 2023 неоднозначен -> EARNINGS_UNREAD
        return calc(facts_with({2025: 8 * M, 2023: 8 * M}, extra_rows=[(2023, 9 * M)], printed_by="net_income"))

    def test_property_the_mixed_warning_is_printed_next_to_a_refusal_when_the_sources_are_known(self):
        R = self._mixed_refusal()
        self.assertEqual(R["status"], "NOT_COMPUTED")
        w = R["eps_input"]["mixed_warning"]
        self.assertTrue(w and w.startswith("внимание: источник прибыли на акцию в годах расчёта разный"))
        t = text(R)
        self.assertEqual(t.split("\n").count(w), 1)
        self.assertIn("ОТВЕТ: Не рассчитано", t)

    def test_no_warning_next_to_a_refusal_when_the_sources_are_not_mixed(self):
        R = calc(facts_with({2023: 8 * M}, extra_rows=[(2023, 9 * M)], printed_by="net_income"))
        self.assertEqual(R["status"], "NOT_COMPUTED")
        self.assertIsNone(R["eps_input"]["mixed_warning"])
        self.assertNotIn("внимание: источник прибыли на акцию", text(R))

    def test_the_law_texts_are_verbatim(self):
        self.assertEqual(V.EPS_MIXED_WARNING % "…", "внимание: источник прибыли на акцию в годах расчёта разный (…); темпы роста и средние посчитаны по смешанному ряду")
        self.assertEqual((SRC_COMMON, SRC_BASIC, SRC_NET), (V.EPS_SRC_RU["common"], V.EPS_SRC_RU["common_basic"], V.EPS_SRC_RU["net_income"]))
        self.assertIn("2023 — не прочитано (", text(self._mixed_refusal()))                 # четвёртое название п. 1.5

    # --- карточка #992, пп. 1-2 ---

    def _no_net_income(self, idx, years_common=None):
        f = facts_with(years_common or {})
        I = build(f)
        I["series"]["net_income"][idx] = {"refused": "NOT_READ", "reason": "строка чистой прибыли не прочитана (проба)"}
        I["eps_numerator"] = G.eps_numerator_inputs(f, I)
        return I

    def test_property_a_year_without_a_value_never_has_a_named_source_quantity_in_the_report(self):
        import re
        for idx in (0, 2, 5):
            R = VAL.compute(self._no_net_income(idx))
            line = next(l for l in text(R).split("\n") if l.startswith("Источник прибыли на акцию по годам"))
            segs = {m[:4]: m for m in re.split(r"; (?=\d{4} — )", line.split(": ", 1)[1])}
            for y in R["eps_input"]["years"]:
                seg = segs[y["end"][:4]]
                if y["value"] is None:
                    self.assertTrue(seg.startswith("%s — не прочитано (" % y["end"][:4]), seg)       # источник-величина без значения не называется источником
                    self.assertNotIn("(документ", seg)
                else:
                    self.assertNotIn("не прочитано", seg)
            self.assertIn("не прочитана величина «%s»" % SRC_NET, segs[R["eps_input"]["years"][idx]["end"][:4]])

    def test_the_year_outside_the_calculation_is_told_from_the_year_inside(self):
        R = VAL.compute(self._no_net_income(5))                 # 2020 -- шестой год ряда; движок А читает его (темп роста за 5 лет), но числа в нём нет
        line = next(l for l in text(R).split("\n") if l.startswith("Источник прибыли на акцию по годам"))
        self.assertEqual(R["engine"], "A")
        self.assertTrue(all(y["used"] for y in R["eps_input"]["years"][:5]))
        self.assertFalse(R["eps_input"]["years"][5]["used"])
        self.assertEqual(line.count("[не участвует в расчёте]"), 1)
        self.assertTrue(line.endswith("[не участвует в расчёте]"))

    def _loss_year(self, common):
        f = facts_with(common)
        I = build(f)
        ni = I["series"]["net_income"][2]
        ni["value"] = -abs(ni["value"])                         # убыток T−2: выбор движка читает три года и уходит в движок Б
        I["eps_numerator"] = G.eps_numerator_inputs(f, I)
        return VAL.compute(I)

    def test_property_the_mixed_warning_counts_only_the_years_the_calculation_reads(self):
        out = self._loss_year({2021: 8 * M})                    # 2021 -- T−4: движок до него не доходит (читает только E(T), E(T−1), E(T−2))
        self.assertNotEqual(out.get("engine"), "A")
        self.assertEqual(out["eps_input"]["window_years"], 3)
        self.assertFalse(out["eps_input"]["years"][4]["used"])
        self.assertIsNone(out["eps_input"]["mixed_warning"])
        self.assertNotIn("внимание: источник прибыли на акцию", text(out))
        inside = self._loss_year({2024: 8 * M})                 # 2024 -- T−1: внутри окна выбора движка
        self.assertTrue(inside["eps_input"]["years"][1]["used"])
        self.assertTrue(inside["eps_input"]["mixed_warning"])

    def test_the_same_year_is_inside_the_window_of_engine_a(self):
        R = calc(facts_with({2021: 8 * M}))                     # движок А: темпы роста и строгая линейка читают T−4
        self.assertEqual((R["engine"], R["eps_input"]["window_years"]), ("A", 6))
        self.assertTrue(R["eps_input"]["years"][4]["used"])
        self.assertTrue(R["eps_input"]["mixed_warning"])


class TestHistoryRow(unittest.TestCase):
    """Строки истории (tools/valuation_history.py): check_lock закрепление дополнения 3 не сверяет и не меняется, поэтому расчёт на прошлых датах идёт с
    включённым правилом, и блок источников и предупреждение должны дойти до строки результата (отказа из-за закрепления здесь нет)."""

    def _cell(self, f, a3):
        from unittest import mock
        import test_valuation_history as TH
        with mock.patch.object(G, "addendum3_info", return_value=copy.deepcopy(a3)), mock.patch.object(G, "addendum2_info", return_value=copy.deepcopy(A2_ON)):
            return TH.cell(TH.H.D1, facts=f)[0]

    def _facts(self, years):
        import test_valuation_history as TH
        f = TH.hfacts()
        f["facts"]["us-gaap"][COMMON_TAG] = TH.rows_for({y: 5 * M for y in years}, unit="USD")
        return f

    def test_property_the_sources_block_and_the_warning_reach_the_history_row(self):
        row = self._cell(self._facts((2019, 2020)), ON3)
        self.assertIsInstance(row["eps_input"], dict)
        srcs = {y["source"] for y in row["eps_input"]["years"] if y.get("used")}
        self.assertEqual(srcs, {"common", "net_income"})
        self.assertTrue(row["eps_warning"] and row["eps_warning"].startswith("внимание: источник прибыли на акцию в годах расчёта разный"))
        self.assertEqual(row["eps_warning"], row["eps_input"]["mixed_warning"])

    def test_the_row_without_the_addendum_carries_no_block_and_no_warning(self):
        row = self._cell(self._facts((2019, 2020)), None)
        self.assertIsNone(row["eps_input"])
        self.assertIsNone(row["eps_warning"])
