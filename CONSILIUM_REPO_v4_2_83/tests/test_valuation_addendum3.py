"""Дополнение 3 (ПРОЕКТ, закона нет; задача #956): прибыль на акцию от прибыли для обыкновенных акций (П-1…П-5).
Правило включается только при файле закона (G.addendum3_info) и совпадении sha256; без файла выход не содержит ни одного нового ключа.
Состояние замка задаётся каталогом с файлом (ON3) или без (OFF3): наличие файла в настоящем дереве на тесты не влияет.
Пины -- consumer-tests на выходе compute()/render_text()/can_publish(); к каждой ветке есть мутация v4-a3-* в tools/mutation_probe.py."""
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_valuation_run as T    # noqa: E402
import test_valuation_addendum2 as A2    # noqa: E402
import valuation as VAL    # noqa: E402
import valuation_gather as G    # noqa: E402
import valuation_v4 as V    # noqa: E402

M = T.M
FILE3 = "mailbox/DECISION_2026-12-16_VALUATION_RULES_v4_ADDENDUM_3.md"
TAG = "NetIncomeLossAvailableToCommonStockholdersDiluted"
_tmp = []


def root_with_file():
    d = tempfile.mkdtemp()
    _tmp.append(d)
    os.makedirs(os.path.join(d, "mailbox"))
    with open(os.path.join(d, FILE3), "w", encoding="utf-8") as fh:
        fh.write("тестовый файл дополнения 3 (в репозиторий не входит)\n")
    return d


ROOT3 = root_with_file()
ON3 = G.addendum3_info(root=ROOT3)
OFF3 = G.addendum3_info(root=os.path.join(tempfile.gettempdir(), "consilium_addendum3_off_root_does_not_exist"))
COMMON = {2020: 9 * M, 2021: 10 * M, 2022: 11 * M, 2023: 12 * M, 2024: 12 * M, 2025: 12 * M}     # отличается от чистой прибыли (10…15 млн)


def tearDownModule():
    for d in _tmp:
        shutil.rmtree(d, ignore_errors=True)


def facts(common=COMMON, printed_from_common=True, extra_rows=()):
    """Чистая прибыль 10…15 млн; прибыль для обыкновенных акций -- по годам из common (нет года -- нет значения); напечатанная -- от неё."""
    f = A2.facts_a()
    if common:
        f["facts"]["us-gaap"][TAG] = T.fact_rows(common)
        for r in extra_rows:
            f["facts"]["us-gaap"][TAG]["units"]["USD"].append(r)
        if printed_from_common:
            us = f["facts"]["us-gaap"]
            us["EarningsPerShareDiluted"] = T.fact_rows({y: common[y] / (10 * M) for y in (2023, 2024, 2025) if y in common}, unit="USD/shares")
    return f


def build(f, a3, a2=A2.ON):
    return G.build_inputs("TST", T.AS_OF, f, T.make_subs(), T.make_rows(15.0), "NASDAQ", addendum=T.NO_AD, addendum2=copy.deepcopy(a2),
                          addendum3=copy.deepcopy(a3))


def calc(f, a3=ON3, **kw):
    return VAL.compute(build(f, a3, **kw))


class TestLockOff(unittest.TestCase):
    def test_without_the_file_nothing_new_in_inputs_or_output_and_the_tag_changes_nothing(self):
        with_tag, no_tag = build(facts(printed_from_common=False), OFF3), build(facts(common=None), OFF3)
        for I in (with_tag, no_tag):
            self.assertNotIn("addendum3", I)
            self.assertNotIn("eps_input", I)
        R1, R2 = VAL.compute(with_tag), VAL.compute(no_tag)
        self.assertNotIn("eps_input", R1)
        self.assertNotIn("Прибыль на акцию — источник", VAL.render_text(R1))
        a = json.dumps(R1["steps"], sort_keys=True, ensure_ascii=False)
        self.assertEqual(a, json.dumps(R2["steps"], sort_keys=True, ensure_ascii=False))   # прибыль для обыкновенных акций не влияет на ответ, пока закона нет
        self.assertEqual(R1["answer"], R2["answer"])

    def test_the_lock_reads_the_file_and_names_the_constant(self):
        self.assertEqual(V.ADDENDUM3_FILE, FILE3)
        self.assertEqual(OFF3, {"file": FILE3, "sha256": None, "accepted": False})
        self.assertTrue(ON3["accepted"] and len(ON3["sha256"]) == 64)
        self.assertFalse(V.addendum3_on(dict(ON3, file="mailbox/other.md")))
        self.assertFalse(V.addendum3_on(dict(ON3, sha256=None)))
        self.assertFalse(V.addendum3_on(OFF3))

    def test_wrong_sha_or_missing_file_blocks_publication_and_so_does_a_file_the_output_ignored(self):
        R = calc(facts())
        ok, why = VAL.can_publish(R, None, root=ROOT3)
        self.assertNotIn(VAL.ADDENDUM3_NOT_ACCEPTED, why)
        self.assertNotIn(VAL.ADDENDUM3_FILE_IGNORED, why)
        bad = calc(facts(), a3=dict(ON3, sha256="0" * 64))
        self.assertIn(VAL.ADDENDUM3_NOT_ACCEPTED, VAL.can_publish(bad, None, root=ROOT3)[1])
        self.assertEqual(VAL.guarded(bad, None, root=ROOT3)["answer"], "NOT_COMPUTED")
        self.assertIn(VAL.ADDENDUM3_NOT_ACCEPTED, VAL.can_publish(R, None, root=tempfile.gettempdir())[1])
        off = calc(facts(), a3=OFF3)
        self.assertIn(VAL.ADDENDUM3_FILE_IGNORED, VAL.can_publish(off, None, root=ROOT3)[1])
        self.assertNotIn(VAL.ADDENDUM3_FILE_IGNORED, VAL.can_publish(off, None, root=tempfile.gettempdir())[1])


class TestNumerator(unittest.TestCase):
    def test_the_year_with_the_printed_line_uses_it_and_eps_follows_for_every_year(self):
        R = calc(facts())
        self.assertEqual(R["status"], "OK", R["refusal"])
        src = {y["end"]: y["source"] for y in R["eps_input"]["years"]}
        self.assertEqual(set(src.values()), {V.EPS_SRC_COMMON})
        self.assertEqual(R["steps"]["E"][:3], [12 * M / (10 * M)] * 3)      # E(t) -- от прибыли для обыкновенных акций, не от чистой (15, 14, 13 млн)

    def test_source_of_every_year_is_named_in_words_with_the_document(self):
        R = calc(facts(common={y: v for y, v in COMMON.items() if y >= 2023}))
        text = VAL.render_text(R)
        self.assertIn("Прибыль на акцию — источник по годам", text)
        self.assertIn("2025: прибыль для обыкновенных акций (документ %s)" % T.accn(2025), text)
        self.assertIn("2021: чистая прибыль (документ %s; прибыль для обыкновенных акций не взята:" % T.accn(2021), text)
        self.assertEqual(len([y for y in R["eps_input"]["years"] if y["end"]]), 6)     # все годы истории, не три

    def test_an_ambiguous_line_is_never_substituted_silently(self):
        extra = [{"end": T.end(2025), "start": "2025-01-01", "val": 11 * M, "accn": T.accn(2025), "fy": 2025, "fp": "FY", "form": "10-K", "filed": T.filed(2025)}]
        NI = dict(zip(T.YEARS, [10 * M, 11 * M, 12 * M, 13 * M, 14 * M, 15 * M]))
        R = calc(facts(common=NI, extra_rows=extra))
        self.assertEqual(R["status"], "OK", R["refusal"])
        y = [x for x in R["eps_input"]["years"] if x["end"] == T.end(2025)][0]
        self.assertEqual((y["source"], y["reason_code"]), (V.EPS_SRC_NET, "AMBIGUOUS"))
        self.assertIsNone(y["common_diluted"])
        self.assertIn("несколько разных значений", y["reason"])
        self.assertEqual(R["steps"]["E"][0], 15 * M / (10 * M))      # чистая прибыль, как сейчас
        self.assertIn("2025: чистая прибыль", VAL.render_text(R))

    def test_a_value_from_another_document_is_not_taken(self):
        f = facts(common={y: v for y, v in COMMON.items() if y != 2025}, extra_rows=[
            {"end": T.end(2025), "start": "2025-01-01", "val": 12 * M, "accn": "0000000009-26-000001", "fy": 2025, "fp": "FY", "form": "10-K", "filed": T.filed(2025)}])
        R = calc(f)
        y = [x for x in R["eps_input"]["years"] if x["end"] == T.end(2025)][0]
        self.assertEqual((y["source"], y["reason_code"]), (V.EPS_SRC_NET, "NOT_IN_DOC"))

    def test_no_tag_at_all_is_the_net_income_with_a_named_reason(self):
        R = calc(facts(common=None))
        self.assertEqual({y["reason_code"] for y in R["eps_input"]["years"] if y["end"]}, {"NO_TAG"})
        self.assertEqual(R["steps"]["E"][0], 15 * M / (10 * M))
        self.assertIsNone(R["eps_input"]["mixed_line"])

    def test_the_other_quantities_do_not_change(self):     # П-5
        on, off = calc(facts(), a2=A2.OFF), calc(facts(), a3=OFF3, a2=A2.OFF)      # без проверок числа акций: сравниваются сами величины
        for k in ("cash_check", "fcf", "one_off"):
            self.assertEqual(on["steps"][k], off["steps"][k], k)
        self.assertEqual(on["reference"]["panel"], off["reference"]["panel"])
        self.assertNotEqual(on["steps"]["E"], off["steps"]["E"])


class TestCheck13(unittest.TestCase):
    def test_check_and_calculation_use_the_same_numerator(self):     # П-2
        f = facts()       # напечатанная = прибыль для обыкновенных / акции
        on, off = calc(f), calc(f, a3=OFF3)
        self.assertEqual(on["shares_check"]["printed_eps"]["state"], V.PASSED)
        self.assertEqual(off["shares_check"]["printed_eps"]["state"], V.FAILED)     # на чистой прибыли -- не проходит: числитель решает
        for y in on["shares_check"]["printed_eps"]["years"]:
            self.assertEqual(y["net_income"], on["eps_input"]["used_numerator"][[x["end"] for x in on["eps_input"]["years"]].index(y["end"])])
            self.assertAlmostEqual(y["ratio"], 1.0)

    def test_limits_and_threshold_are_unchanged(self):
        self.assertEqual((V.EPS_LO, V.EPS_HI, V.EPS_MIN_PRINTED), (V.Fraction(90, 100), V.Fraction(110, 100), V.Fraction(5, 100)))

    def test_a_printed_line_with_a_different_document_than_the_shares_year_is_not_comparable(self):
        R = calc(facts(extra_rows=[]), a3=ON3)
        for y in R["shares_check"]["printed_eps"]["years"]:
            self.assertEqual(y["ni_accn"], y["shares_accn"])


class TestMixed(unittest.TestCase):
    def test_different_sources_warn_in_words_and_the_calculation_goes_on(self):     # П-4
        R = calc(facts(common={2024: 12 * M, 2025: 12 * M, 2023: 12 * M}))
        self.assertIn("источник прибыли на акцию в годах расчёта разный", R["eps_input"]["mixed_line"])
        self.assertIn(R["eps_input"]["mixed_line"][0].upper() + R["eps_input"]["mixed_line"][1:], VAL.render_text(R))
        self.assertIsNone(R["refusal"] if R["status"] == "OK" else None)

    def test_one_source_for_all_years_no_warning(self):
        self.assertIsNone(calc(facts())["eps_input"]["mixed_line"])


if __name__ == "__main__":
    unittest.main()
