"""Инструмент живого отчёта tools/eps_input_report.py (#956, PR 2): чистая часть -- сводка выхода расчёта, классификация «было / стало», текст отчёта.

Код PR 1 (замок дополнения 3) для этих тестов не нужен: на вход идут готовые сводки. Пины -- consumer-tests на тексте отчёта: чего нет -- «нет» / именованная
причина, а не ноль; компания без цены не попадает в «ничего не изменилось»; предупреждение П-4 и источник каждого года печатаются.
"""
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import eps_input_report as E    # noqa: E402


def S(label="Ждать", engine="A", value=10.0, buy=7.5, check="passed", ratios=((2025, 1.0),)):
    return {"label": label, "answer": "WAIT", "engine": engine, "value": value, "buy": buy, "reason": None, "check13": check,
            "ratios": [{"end": "%d-12-31" % y, "ratio": r, "checked": r is not None, "why": None} for y, r in ratios], "fy_end": "2025-12-31",
            "data_accn": "0000000001-26-000001", "price": {"value": 12.0, "source": "Tiingo", "date": "2026-12-15"}}


def Y(end="2025-12-31", source="common", value=8e6, net=1.5e7, used=True):
    return {"end": end, "accn": "0000000001-26-000001", "source": source, "source_ru": E_RU[source], "value": value, "tag": "us-gaap:X", "why": None,
            "net_income": net, "net_income_accn": "0000000001-26-000001", "common_values": [8e6] if source == "common" else [], "common_basic_values": [8e6] if source == "common_basic" else [], "used": used}


E_RU = {"common": "прибыль для обыкновенных акций (разводнённый расчёт)", "common_basic": "прибыль для обыкновенных акций (базовая)", "net_income": "чистая прибыль"}
META = {"run_utc": "2026-12-15 12:00", "as_of": "2026-12-15", "code": "тест", "commands": "cmd", "output": "out"}


def row(t, b, a, years=None, mixed=None, **kw):
    r = {"ticker": t, "role": "watch", "before": b, "after": a, "years": years if years is not None else [Y()], "mixed": mixed}
    r.update(kw)
    return r


class TestClassify(unittest.TestCase):
    def test_property_answer_or_engine_change_is_answer_and_number_change_alone_is_numbers(self):
        self.assertEqual(E.classify(S(), S()), "same")
        self.assertEqual(E.classify(S(), S(label="Не покупать")), "answer")
        self.assertEqual(E.classify(S(), S(engine="B")), "answer")
        self.assertEqual(E.classify(S(), S(value=11.0)), "numbers")
        self.assertEqual(E.classify(S(), S(buy=8.0)), "numbers")

    def test_the_labels_are_the_words_of_the_card(self):
        self.assertEqual(E.label({"answer": "BUY"}), "Покупать")
        self.assertEqual(E.label({"answer": "NOT_COMPUTED", "refusal": {"refused": "FINANCIAL", "reason": "x"}}), "вне правил")
        self.assertEqual(E.label({"answer": "NOT_COMPUTED", "refusal": {"refused": "SHARES_EPS_FAILED", "reason": "x"}}), "Не рассчитано")

    def test_a_missing_number_is_none_never_zero(self):
        s = E.summarize({"answer": "NOT_COMPUTED", "refusal": {"refused": "NO_FACTS", "reason": "нет"}, "steps": {}, "shares_check": {}, "inputs": {}})
        self.assertEqual((s["value"], s["buy"], s["check13"]), (None, None, None))
        self.assertEqual(E.summarize(None)["label"], "нет расчёта")
        self.assertEqual(E.f2(None), "нет")
        self.assertEqual(E.f2(0.0), "0,00")                 # ноль -- число, а не «нет»


class TestRender(unittest.TestCase):
    def test_every_group_is_listed_with_before_and_after_numbers(self):
        rows = [row("AAA", S(), S(label="Не покупать", value=None, buy=None)), row("BBB", S(), S(value=11.5, buy=8.25)), row("CCC", S(), S())]
        t = E.render(rows, META)
        self.assertIn("**Изменился ответ (или движок):** 1", t)
        self.assertIn("- AAA: ответ Ждать → Не покупать", t)
        self.assertIn("**Ответ тот же, изменились только числа (оценка, цена покупки):** 1", t)
        self.assertIn("- BBB (Ждать): оценка 10,00 → 11,50; цена покупки 7,50 → 8,25", t)
        self.assertIn("**Ответ, движок, оценка и цена покупки не изменились:** 1", t)
        self.assertNotIn("Ничего не изменилось", t)
        self.assertIn("- CCC", t.split("**Ответ, движок, оценка и цена покупки не изменились:** 1")[1].split("\n")[1])

    def test_a_company_stopped_by_price_is_not_counted_as_unchanged_and_the_reason_is_named(self):
        r = row("DDD", S(label="Не рассчитано"), S(label="Не рассчитано"), incomplete="цена не получена (HTTP 429)")
        t = E.render([r, row("CCC", S(), S())], META)
        self.assertIn("**Ответ, движок, оценка и цена покупки не изменились:** 1", t)
        self.assertNotIn("- DDD, ", t)
        self.assertIn("- DDD: цена не получена (HTTP 429)", t)
        self.assertIn("остановлено до оценки из-за цены, сравнения нет: 1", t)

    def test_an_error_row_is_named_with_its_reason_not_dropped(self):
        t = E.render([{"ticker": "EEE", "role": "watch", "error": "SEC недоступен"}], META)
        self.assertIn("- EEE (watch): SEC недоступен", t)

    def test_the_mixed_source_warning_and_every_year_source_with_the_document_are_printed(self):
        yrs = [Y("2025-12-31", "common"), Y("2024-12-31", "net_income", value=1.4e7)]
        t = E.render([row("FFF", S(), S(), years=yrs, mixed="внимание: источник разный")], META)
        self.assertIn("**Источники прибыли в годах расчёта разные (П-4):** 1", t)
        self.assertIn("- FFF: внимание: источник разный", t)
        self.assertIn("| 2025-12-31 | прибыль для обыкновенных акций (разводнённый расчёт) | 8 000 000 | us-gaap:X | 0000000001-26-000001 | да |", t)
        self.assertIn("| 2024-12-31 | чистая прибыль |", t)

    def test_the_year_where_the_source_changed_has_net_income_next_to_the_common_one(self):
        t = E.render([row("GGG", S(), S(), years=[Y("2025-12-31", "common", value=8e6, net=1.5e7)])], META)
        self.assertIn("15 000 000 (документ 0000000001-26-000001) | разводнённая: 8 000 000 |", t)

    def test_the_check_13_cells_carry_the_ratios_of_the_three_years_and_not_checked_years_say_so(self):
        b = S(check="failed", ratios=((2025, 1.69), (2024, 1.7), (2023, None)))
        t = E.render([row("HHH", b, S(ratios=((2025, 1.0), (2024, 0.99), (2023, 1.01))))], META)
        self.assertIn("не пройдена (2025: 1,6900; 2024: 1,7000; 2023: не проверен)", t)
        self.assertIn("пройдена (2025: 1,0000; 2024: 0,9900; 2023: 1,0100)", t)

    def test_a_year_without_a_read_source_is_named_not_filled(self):
        y = {"end": "2020-12-31", "source": None, "used": False, "why": "документ числа акций года не определён"}
        t = E.render([row("III", S(), S(), years=[y])], META)
        self.assertIn("| 2020-12-31 | не прочитано | нет | нет | нет | нет | нет | нет | документ числа акций года не определён |", t)

    def test_the_three_sources_are_printed_each_under_its_own_name_with_the_line_values(self):
        yrs = [Y("2025-12-31", "common"), Y("2024-12-31", "common_basic", value=7e6), Y("2023-12-31", "net_income", value=1.3e7)]
        t = E.render([row("JJJ", S(), S(), years=yrs)], META)
        self.assertIn("| 2025-12-31 | прибыль для обыкновенных акций (разводнённый расчёт) | 8 000 000 |", t)
        self.assertIn("| 2024-12-31 | прибыль для обыкновенных акций (базовая) | 7 000 000 |", t)
        self.assertIn("| 2023-12-31 | чистая прибыль | 13 000 000 |", t)
        self.assertIn("15 000 000 (документ 0000000001-26-000001) | базовая: 8 000 000 |", t)        # у базовой строки чистая прибыль тоже рядом

    def test_an_unread_year_with_the_reason_of_ambiguity_is_printed_as_unread_with_the_reason_and_no_numbers(self):
        why = "строка «прибыль для обыкновенных акций, разводнённая» напечатана несколькими значениями (8000000, 9000000), выбрать нечем"
        y = {"end": "2025-12-31", "source": None, "value": None, "used": False, "unread": True, "why": why}
        t = E.render([row("KKK", S(), S(label="Не рассчитано", value=None, buy=None), years=[y])], META)
        self.assertIn("| 2025-12-31 | не прочитано | нет | нет | нет | нет | нет | нет | %s |" % why, t)
        self.assertNotIn("| 2025-12-31 | чистая прибыль", t)

    def test_a_company_whose_only_change_is_the_check_13_ratios_is_listed_separately_and_the_others_are_not(self):
        b = S(ratios=((2025, 1.0), (2024, 1.0)))
        a = S(ratios=((2025, 0.95), (2024, 1.0)))
        t = E.render([row("ORCX", b, a), row("CCC", S(), S()), row("BBB", S(), S(value=11.5))], META)
        self.assertIn("**Ответ, движок, оценка и цена покупки не изменились:** 2", t)
        self.assertIn("**Из них изменились только отношения проверки 1.3:** 1", t)
        tail = t.split("**Из них изменились только отношения проверки 1.3:** 1")[1].split("\n\n")[0]
        self.assertIn("- ORCX: проверка 1.3 было пройдена (2025: 1,0000; 2024: 1,0000) → стало пройдена (2025: 0,9500; 2024: 1,0000)", tail)
        self.assertNotIn("CCC", tail)
        self.assertNotIn("BBB", tail)

    def test_no_check_13_change_means_an_explicit_empty_list(self):
        t = E.render([row("CCC", S(), S())], META)
        self.assertIn("**Из них изменились только отношения проверки 1.3:** 0\n- таких нет", t)

    def test_a_check_13_state_change_and_a_year_becoming_unchecked_count_as_a_change(self):
        self.assertTrue(E.check13_changed(S(check="failed", ratios=((2025, 1.7),)), S(check="passed", ratios=((2025, 1.7),))))
        self.assertTrue(E.check13_changed(S(ratios=((2025, 1.0),)), S(ratios=((2025, None),))))
        self.assertFalse(E.check13_changed(S(), S()))

    def test_the_commands_and_the_tool_output_close_the_report(self):
        t = E.render([row("CCC", S(), S())], META)
        self.assertTrue(t.rstrip().endswith("```"))
        self.assertIn("cmd", t)
        self.assertIn("out", t)


class TestWorkingCalculationIsTheSource(unittest.TestCase):
    """После слияния #959: «В расчёте» -- поле used рабочего расчёта; «стало» -- рабочий расчёт main как есть, «было» -- те же входы без ключей дополнения 3."""

    def test_the_in_calculation_column_is_the_used_field_of_the_working_output_and_a_missing_field_is_named(self):
        ys = [Y(end="2025-12-31", used=True), Y(end="2020-12-31", used=False)]
        t = E.render([row("CCC", S(), S(), years=ys)], META)
        lines = [l for l in t.splitlines() if l.startswith("| 2025-12-31 |") or l.startswith("| 2020-12-31 |")]
        self.assertEqual([l.split(" | ")[5] for l in lines], ["да", "нет"])
        y = Y()
        del y["used"]
        t2 = E.render([row("CCC", S(), S(), years=[y])], META)
        self.assertIn("поле расчёта не передано", t2)

    def test_property_before_is_the_same_inputs_without_addendum_keys_and_after_is_the_working_calculation(self):
        calls = []

        class VAL:
            @staticmethod
            def compute(I):
                calls.append(copy_keys(I))
                return {"answer": "WAIT", "engine": "A", "steps": {"V": 10.0, "buy_price": 7.0}, "shares_check": {}, "inputs": {},
                        "eps_input": {"years": [{"end": "2025-12-31", "used": True}], "mixed_warning": None, "window_years": 3} if "addendum3" in I else None}

        def copy_keys(I):
            return {k for k in ("addendum3", "eps_numerator") if k in I}

        class G:
            @staticmethod
            def live_inputs(t, a, tok):
                return {"addendum3": {"accepted": True, "sha256": "x"}, "eps_numerator": [1], "ends": ["2025-12-31"]}

        class V:
            @staticmethod
            def addendum3_on(info):
                return bool(info)

        r = E.run_company("AAA", "2026-12-15", "t", VAL, G, V)
        self.assertEqual(calls, [set(), {"addendum3", "eps_numerator"}])
        self.assertEqual(r["window"], 3)
        self.assertEqual(r["years"], [{"end": "2025-12-31", "used": True}])

    def test_without_the_addendum_in_the_working_inputs_the_company_is_a_named_error_not_a_comparison(self):
        class G:
            @staticmethod
            def live_inputs(t, a, tok):
                return {"ends": []}

        class V:
            @staticmethod
            def addendum3_on(info):
                return False

        r = E.run_company("AAA", "2026-12-15", "t", None, G, V)
        self.assertIn("error", r)
        self.assertNotIn("after", r)


if __name__ == "__main__":
    unittest.main()
