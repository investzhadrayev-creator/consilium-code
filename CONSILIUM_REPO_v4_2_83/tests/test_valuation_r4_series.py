"""Оценка ред. 4, правки по задаче #709: (1) слово-вывод денежной проверки берётся из РЕЗУЛЬТАТА проверки, а не из ветки печати;
(2) шов двух показателей одного входа (GOOG: выручка 2022 лежала под другим названием); (3) утилита полноты рядов.

Пины проверяют СВОЙСТВО. К каждому пину есть мутация v4-3xx в tools/mutation_probe.py.
"""
import copy
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import test_valuation_run as T    # noqa: E402
import valuation as VAL    # noqa: E402
import valuation_gather as G    # noqa: E402
import valuation_v4 as V    # noqa: E402
import series_coverage as SC    # noqa: E402

M = T.M
END = [T.end(y) for y in reversed(T.YEARS)]
NEW, OLD = "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"


def rev(vals):
    return T.fact_rows({y: v * M for y, v in vals.items()})


def goog_like(new_years=(2025, 2024, 2023, 2021, 2020), old_years=(2024, 2023, 2022, 2021, 2020), old_vals=None):
    """Два названия одной выручки, каждое покрывает свои годы (как у GOOG): новое -- без 2022, старое -- без 2025."""
    base = {2020: 100, 2021: 110, 2022: 121, 2023: 133, 2024: 146, 2025: 161}
    ov = dict(base)
    ov.update(old_vals or {})
    return T.make_facts(**{NEW: rev({y: base[y] for y in new_years}), OLD: rev({y: ov[y] for y in old_years})})


def rows(ni, ocf, cx):
    return [{"net_income": a, "ocf": b, "capex": c, "fcf": V.free_cash_flow(b, c)} for a, b, c in zip(ni, ocf, cx)]


class TestCashVerdictWordFollowsTheCheck(unittest.TestCase):
    CASES = {"pass": ([10 * M] * 3, [18 * M] * 3, [3 * M] * 3),
             "exactly_half": ([10 * M] * 3, [8 * M] * 3, [3 * M] * 3),       # 15 из 30: ровно половина проходит
             "fail": ([10 * M] * 3, [4 * M] * 3, [3 * M] * 3),
             "undefined": ([10 * M] * 3, [18 * M, None, 18 * M], [3 * M] * 3),
             "loss_sum_pass": ([-5 * M] * 3, [1 * M] * 3, [0] * 3)}

    def test_word_equals_result_of_the_check_in_every_branch(self):
        want = {"pass": "проверка пройдена", "exactly_half": "проверка пройдена", "fail": "проверка не пройдена",
                "undefined": "проверка не определена", "loss_sum_pass": "проверка пройдена"}
        for name, (ni, ocf, cx) in self.CASES.items():
            r = rows(ni, ocf, cx)
            ref, _ = V.cash_check(ni, ocf, cx)
            lines = VAL._cash_check_lines({"ends": END}, r)
            self.assertTrue(lines[-1].endswith(want[name]), (name, lines[-1]))
            self.assertEqual(ref is None, want[name] == "проверка пройдена", name)

    def test_not_computed_for_another_reason_does_not_say_failed_when_cash_passed(self):
        # GOOG 08.12: поток 70 % прибыли (проверка пройдена), расчёт стоит из-за «нет истории роста»
        f = T.make_facts(**{OLD: rev({2025: 161, 2024: 146})})
        R = T.A(facts=f)
        self.assertEqual(R["answer"], "NOT_COMPUTED")
        self.assertEqual(R["refusal"]["refused"], "NO_GROWTH_HISTORY")
        t = VAL.render_text(R)
        self.assertIn("свободный поток составил", t)
        self.assertIn("— проверка пройдена", t)
        self.assertNotIn("не пройдена", t)

    def test_not_computed_by_the_cash_check_itself_says_failed(self):
        t = VAL.render_text(T.A(facts=T.make_facts(NetCashProvidedByUsedInOperatingActivities=T.fact_rows({y: 4 * M for y in T.YEARS}))))
        self.assertIn("— проверка не пройдена", t)
        self.assertNotIn("проверка пройдена", t)

    def test_computed_answer_prints_passed(self):
        t = VAL.render_text(T.A())
        self.assertIn("— проверка пройдена", t)


class TestCashVerdictUnknownStateAndAllSurfaces(unittest.TestCase):
    def test_unknown_check_state_is_a_named_refusal_in_text_not_keyerror(self):
        orig = V.cash_check
        try:
            V.cash_check = lambda ni, ocf, cx: ({"refused": "СОСТОЯНИЕ_ИЗ_БУДУЩЕГО"}, None)
            r = rows([10 * M] * 3, [18 * M] * 3, [3 * M] * 3)
            self.assertEqual(VAL.cash_verdict_ru(r), "проверка: состояние не определено")
            self.assertTrue(VAL._cash_check_lines({"ends": END}, r)[-1].endswith("проверка: состояние не определено"))
        finally:
            V.cash_check = orig

    def test_passed_only_from_explicit_positive_result_missing_or_incomplete_is_undetermined(self):
        # «пройдена» не получается из ОТСУТСТВИЯ ключа отказа: нет результата / таблица неполна / отказ без ключа -> «состояние не определено»
        r = rows([10 * M] * 3, [18 * M] * 3, [3 * M] * 3)
        orig = V.cash_check
        try:
            for name, ret in (("отказ без ключа", ({}, r)), ("нет результата и таблицы", (None, None)), ("таблица пуста", (None, [])),
                              ("таблица из двух лет", (None, r[:2])), ("поток не определён в таблице", (None, rows([10 * M] * 3, [None] * 3, [3 * M] * 3))),
                              ("не словарь", ("ok", r))):
                V.cash_check = lambda ni, ocf, cx, ret=ret: ret
                self.assertEqual(VAL.cash_verdict_ru(r), "проверка: состояние не определено", name)
            V.cash_check = lambda ni, ocf, cx: (None, r)
            self.assertEqual(VAL.cash_verdict_ru(r), "проверка пройдена")   # явный положительный результат при полной таблице
        finally:
            V.cash_check = orig
        self.assertEqual(VAL.cash_verdict_ru([{"net_income": 1}]), "проверка: состояние не определено")   # кривые строки -- не KeyError

    def test_engine_b_block_prints_no_cash_check_and_no_hardcoded_cash_word(self):
        # движок Б денежную проверку (п. 2.3) не печатает: слова-вывода «проверка пройдена/не пройдена/не определена» в его блоке быть не должно
        R = T.A(facts=T.loss_facts())
        self.assertEqual(R.get("engine"), "B")
        for t in (VAL.render_text(R), VAL.render_outputs(R, root=T.NO_TREE)[1]):
            self.assertNotIn("Денежная проверка по годам", t)
            for w in ("проверка пройдена", "проверка не пройдена", "проверка не определена", "состояние не определено"):
                self.assertNotIn(w, t)
        import inspect
        self.assertNotIn("_cash_check_lines", inspect.getsource(VAL._text_b))
        self.assertNotIn("cash_verdict_ru", inspect.getsource(VAL._text_b))

    def test_word_does_not_depend_on_print_branch_states_x_branches(self):
        # СВОЙСТВО: слово-вывод в каждом тексте = слово, посчитанное из результата проверки по тем же строкам, для всех состояний × ветвей печати
        facts = {"pass": None,
                 "fail": {"NetCashProvidedByUsedInOperatingActivities": T.fact_rows({y: 4 * M for y in T.YEARS})},
                 "undefined": {"NetCashProvidedByUsedInOperatingActivities": T.fact_rows({y: 18 * M for y in T.YEARS if y != 2023})}}
        seen = set()
        for state, over in facts.items():
            R = T.A(facts=T.make_facts(**over) if over else None)
            cc = (R.get("steps") or {}).get("cash_check")
            self.assertTrue(cc, state)
            word = VAL.cash_verdict_ru(cc)
            seen.add(word)
            texts = {"render_text": VAL.render_text(R), "outputs_txt": VAL.render_outputs(R, root=T.NO_TREE)[1],
                     "lines": "\n".join(VAL._cash_check_lines(R["inputs"], cc))}
            others = {"проверка пройдена", "проверка не пройдена", "проверка не определена"} - {word}
            for branch, t in texts.items():
                self.assertIn("— " + word, t, (state, branch))
                for o in others:
                    self.assertNotIn("— " + o, t, (state, branch, o))
        self.assertEqual(len(seen), 3, "все три состояния проверки должны встретиться")


class TestSeamBetweenTwoTagsOfOneInput(unittest.TestCase):
    def series(self, f):
        return G.series(f, "revenue", END, T.AS_OF)

    def test_gap_is_filled_from_the_other_tag_when_the_seam_is_proven(self):
        s = self.series(goog_like())
        y22 = s[END.index(T.end(2022))]
        self.assertEqual(y22["value"], 121 * M)
        self.assertEqual(y22["tag"], "us-gaap:" + OLD)
        self.assertIn("шов показателей", y22["note"])
        self.assertTrue(y22["accn"] and y22["filed"])                    # происхождение числа не потеряно
        self.assertEqual(s[0]["tag"], "us-gaap:" + NEW)                  # прочие годы остались за выбранным показателем

    def test_filled_year_makes_growth_defined_and_the_answer_computed(self):
        # без шва: 2022 пуст -> рост за 3 года не определён; с швом выручка на акцию за 3 года есть
        R = T.A(facts=goog_like())
        self.assertNotEqual((R.get("refusal") or {}).get("refused"), "NO_GROWTH_HISTORY")
        self.assertIsNotNone(R["steps"]["growth"]["rev_g3"])

    def test_seam_with_different_values_in_a_common_year_is_not_taken(self):
        s = self.series(goog_like(old_vals={2021: 111}))
        self.assertNotIn("value", s[END.index(T.end(2022))])

    def test_seam_with_one_common_year_is_not_taken(self):
        s = self.series(goog_like(new_years=(2025, 2024, 2023, 2021), old_years=(2022, 2021)))
        self.assertNotIn("value", s[END.index(T.end(2022))])

    def test_gap_not_next_to_a_common_year_is_not_taken(self):
        # общие годы 2024, 2025; пустой 2021 стоит далеко от них
        f = T.make_facts(**{NEW: rev({2025: 161, 2024: 146, 2023: 133, 2022: 121}), OLD: rev({2025: 161, 2024: 146, 2021: 110})})
        s = self.series(f)
        self.assertNotIn("value", s[END.index(T.end(2021))])

    def test_no_other_tag_has_the_year_stays_a_named_refusal_not_zero(self):
        s = self.series(goog_like(old_years=(2024, 2023, 2021, 2020)))
        x = s[END.index(T.end(2022))]
        self.assertEqual(x["refused"], "NOT_READ")
        self.assertNotIn("value", x)

    def test_seam_with_zero_in_common_years_is_not_taken(self):
        f = T.make_facts(**{NEW: rev({2025: 0, 2024: 0, 2023: 0, 2021: 0, 2020: 0}), OLD: rev({2024: 0, 2023: 0, 2022: 121, 2021: 0, 2020: 0})})
        self.assertNotIn("value", self.series(f)[END.index(T.end(2022))])

    def test_seam_for_input_outside_the_two_allowed_is_not_taken(self):
        # capex: те же условия шва выполнены (равные значения, 4 общих года, пропуск рядом), но вход не выручка/себестоимость
        A, B = "PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"
        base = {2020: 10, 2021: 11, 2022: 12, 2023: 13, 2024: 14, 2025: 15}
        f = T.make_facts(**{A: rev({y: base[y] for y in (2025, 2024, 2023, 2021, 2020)}), B: rev({y: base[y] for y in (2024, 2023, 2022, 2021, 2020)})})
        x = G.series(f, "capex", END, T.AS_OF)[END.index(T.end(2022))]
        self.assertEqual(x["refused"], "NOT_READ")
        self.assertNotIn("value", x)

    def _with_old_rows(self, mutate):
        f = copy.deepcopy(goog_like())
        for r in f["facts"]["us-gaap"][OLD]["units"]["USD"]:
            mutate(r)
        return f

    def test_seam_with_different_period_length_in_a_common_year_is_not_taken(self):
        # те же значения во всех общих годах, но у второго показателя период 357 дней вместо 364/365 -- другая длительность, шва нет
        f = self._with_old_rows(lambda r: r.update(start=r["end"][:4] + "-01-08") if r["end"][:4] == "2021" else None)
        self.assertNotIn("value", self.series(f)[END.index(T.end(2022))])
        # контроль: без искажения шов берётся
        self.assertIn("value", self.series(goog_like())[END.index(T.end(2022))])

    def test_seam_with_different_period_length_in_the_filled_year_is_not_taken(self):
        f = self._with_old_rows(lambda r: r.update(start=r["end"][:4] + "-01-08") if r["end"][:4] == "2022" else None)
        self.assertNotIn("value", self.series(f)[END.index(T.end(2022))])

    def test_seam_with_different_unit_is_not_taken(self):
        # второй показатель опубликован в другой единице: сравнивать значения нельзя
        orig = G.annual_rows

        def relabel(facts, tax, tag, unit, kind, as_of):
            rows_, others = orig(facts, tax, tag, unit, kind, as_of)
            if tag == OLD:
                rows_ = {k: dict(v, unit="EUR") for k, v in rows_.items()}
            return rows_, others
        G.annual_rows = relabel
        try:
            self.assertNotIn("value", self.series(goog_like())[END.index(T.end(2022))])
        finally:
            G.annual_rows = orig
        self.assertIn("value", self.series(goog_like())[END.index(T.end(2022))])

    def test_seam_works_for_cost_of_revenue_too(self):
        A, B = "CostOfRevenue", "CostOfGoodsAndServicesSold"
        base = {2020: 10, 2021: 11, 2022: 12, 2023: 13, 2024: 14, 2025: 15}
        f = T.make_facts(**{A: rev({y: base[y] for y in (2025, 2024, 2023, 2021, 2020)}), B: rev({y: base[y] for y in (2024, 2023, 2022, 2021, 2020)})})
        x = G.series(f, "cost_of_revenue", END, T.AS_OF)[END.index(T.end(2022))]
        self.assertEqual(x["value"], 12 * M)
        self.assertEqual(x["tag"], "us-gaap:" + B)

    def test_each_value_carries_its_own_tag_and_document_in_json(self):
        s = T.inputs(facts=goog_like())["series"]["revenue"]
        i = END.index(T.end(2022))
        self.assertEqual(s[i]["tag"], "us-gaap:" + OLD)
        self.assertEqual(s[0]["tag"], "us-gaap:" + NEW)
        self.assertNotEqual(s[i]["accn"], s[0]["accn"])
        self.assertEqual(s[i]["bridge"]["common_years"], ["2020", "2021", "2023", "2024"])
        self.assertNotIn("bridge", s[0])

    def test_visibility_line_printed_in_every_branch_where_the_series_prints(self):
        want = "Выручка за 2022 год взята из показателя с другим названием; в общих годах (2020, 2021, 2023, 2024) значения совпадают"
        computed = T.A(facts=goog_like())
        self.assertEqual(computed["status"], "OK")
        self.assertIn(want, VAL.render_text(computed))
        stopped = T.A(facts=T.make_facts(**{NEW: rev({2025: 161, 2024: 146, 2023: 133, 2021: 110, 2020: 100}),
                                           OLD: rev({2024: 146, 2023: 133, 2022: 121, 2021: 110, 2020: 100}),
                                           "NetCashProvidedByUsedInOperatingActivities": T.fact_rows({y: 4 * M for y in T.YEARS})}))
        self.assertNotEqual(stopped["status"], "OK")
        self.assertIn(want, VAL.render_text(stopped))
        for R in (computed, stopped):
            self.assertIn(want, VAL.render_outputs(R, root=T.NO_TREE)[1])
        self.assertNotIn("другим названием", VAL.render_text(T.A()))

    def test_visibility_line_printed_by_engine_b(self):
        f = copy.deepcopy(T.loss_facts())
        g = goog_like()
        f["facts"]["us-gaap"][NEW] = g["facts"]["us-gaap"][NEW]
        f["facts"]["us-gaap"][OLD] = g["facts"]["us-gaap"][OLD]
        R = T.A(facts=f)
        self.assertEqual(R.get("engine"), "B")
        self.assertIn("Выручка за 2022 год взята из показателя с другим названием", VAL.render_text(R))

    def test_missing_shares_for_old_years_are_not_invented(self):
        f = T.make_facts(WeightedAverageNumberOfDilutedSharesOutstanding=T.fact_rows({y: 10 * M for y in (2022, 2023, 2024, 2025)}, unit="shares"))
        sh = T.inputs(facts=f)["series"]["shares_diluted"]
        self.assertEqual([("value" in x) for x in sh], [True, True, True, True, False, False])
        self.assertEqual(sh[4]["refused"], "NOT_READ")


class TestCoverageTool(unittest.TestCase):
    def test_goog_like_gap_is_reported_before_and_closed_after(self):
        f = goog_like()
        out = SC.analyse("TST", f, T.make_subs(), T.AS_OF)
        self.assertTrue(all(out["series"]["revenue"]["have"]))
        f2 = goog_like(old_years=(2024, 2023, 2021, 2020))
        out2 = SC.analyse("TST", f2, T.make_subs(), T.AS_OF)
        gaps = [g for g in out2["gaps"] if g["series"] == "revenue"]
        self.assertEqual([g["end"] for g in gaps], [T.end(2022)])
        self.assertEqual(gaps[0]["kind"], "дыра внутри ряда")
        self.assertIn("записей нет", gaps[0]["why"])

    def test_gap_whose_record_exists_but_failed_selection_is_named(self):
        f = goog_like(old_years=(2024, 2023, 2021, 2020))
        f = copy.deepcopy(f)
        f["facts"]["us-gaap"][OLD]["units"]["USD"].append({"end": T.end(2022), "start": "2022-10-01", "val": 5, "accn": "x", "fy": 2022, "fp": "Q4", "form": "10-K", "filed": "2023-02-20"})
        out = SC.analyse("TST", f, T.make_subs(), T.AS_OF)
        why = [g["why"] for g in out["gaps"] if g["series"] == "revenue"][0]
        self.assertIn("не прошли отбор", why)


class TestMutationCatalogIds(unittest.TestCase):
    def test_ids_in_catalog_are_unique(self):
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import mutation_probe as MP
        ids = [c[0] for c in MP.CASES]
        self.assertGreater(len(ids), 800)
        dup = sorted({i for i in ids if ids.count(i) > 1})
        self.assertEqual(dup, [], "повторяющиеся идентификаторы мутаций")


if __name__ == "__main__":
    unittest.main()
