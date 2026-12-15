"""Дополнение 1 к правилам оценки ред. 4 (mailbox/DECISION_2026-12-08_VALUATION_RULES_v4_ADDENDUM_1.md, заявка #692): чтение Денег и Долга
с замком по файлу дополнения (задача #735).

Файл дополнения в этот репозиторий НЕ входит (его сливает оператор). Тесты не зависят от того, слит ли он: состояние замка задаётся явно --
каталогом с файлом (ON) или без него (OFF). Тексты пометок записаны ЗДЕСЬ дословно из дополнения, а не берутся из кода: опечатка в коде
не пройдёт вместе со сверкой по тому же коду.

Пины на СВОЙСТВО: Деньги с пометкой не больше «денежные средства + краткосрочные вложения» на тех же данных; Долг с пометкой не меньше
суммы найденных строк долга; место компании с пометкой не лучше, чем без неё; пометка присутствует на КАЖДОЙ поверхности (таблица
поверхности × виды пометок); ответ движка А от пометок не зависит. К каждому пину есть мутация v4-3xx в tools/mutation_probe.py.
"""
import copy
import itertools
import os
import random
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
import test_valuation_followup as F    # noqa: E402
import valuation as VAL    # noqa: E402
import valuation_gather as G    # noqa: E402
import valuation_rank as RANK    # noqa: E402
import valuation_v4 as V    # noqa: E402

M = T.M
ADDENDUM_FILE = "mailbox/DECISION_2026-12-08_VALUATION_RULES_v4_ADDENDUM_1.md"

# --- дословные тексты дополнения -------------------------------------------------------------------------------------------------------
CASH_NOTE = "строка краткосрочных вложений среди стандартных показателей отчёта не найдена: взяты только денежные средства, с запасом"     # п. 1.2
CASH_RISK = "деньги взяты с запасом: строка краткосрочных вложений не найдена"                                                            # п. 1.4
D_CURRENT = "найдена только текущая часть долга: взяты все обязательства, с запасом"                                                     # п. 2.1
D_DISCOUNT = "долг взят по общей строке до вычета дисконта: может быть немного выше балансового"                                         # п. 2.2
D_NOLINES = "строк долга нет: взяты все обязательства, с запасом"                                                                        # п. 0.11 закона
C33 = ("Ответ «высокий риск» с такой пометкой означает «обратное не подтверждено отчётностью, которую читает система», "
       "а не «у компании большой долг»")                                                                                                   # п. 3.3
RESERVE = "место посчитано с запасом"                                                                                                     # п. 3.0
OFF_LINE = ("дополнение 1 к правилам оценки не принято: файла %s в репозитории нет; Деньги и Долг читаются по прежним правилам" % ADDENDUM_FILE)
TABLE_SHA = "eb9d1e81c4d562045f8b325087a35887157938a718b278388045d435ae9a72d7"      # перечень расширен ОДНИМ показателем по решению архитектора (#760, 09.12): капекс LLY; версия 2026-12-09/1

KIND_TEXT = {"cash_only": CASH_NOTE, "debt_current_only": D_CURRENT, "debt_before_discount": D_DISCOUNT, "debt_all_liabilities": D_NOLINES}
KINDS = tuple(KIND_TEXT)
DEBT_KINDS = ("debt_current_only", "debt_before_discount", "debt_all_liabilities")

_tmp = []


def root_with_file():
    d = tempfile.mkdtemp()
    _tmp.append(d)
    os.makedirs(os.path.join(d, "mailbox"))
    with open(os.path.join(d, ADDENDUM_FILE), "w", encoding="utf-8") as fh:
        fh.write("тестовый файл дополнения 1 (в репозиторий не входит)\n")
    return d


ROOT_ON = root_with_file()
ROOT_OFF = os.path.join(tempfile.gettempdir(), "consilium_addendum_off_root_does_not_exist")
ON = G.addendum_info(root=ROOT_ON)
OFF = G.addendum_info(root=ROOT_OFF)
OFF2 = G.addendum2_info(root=ROOT_OFF)    # дополнение 2 задано явно «не принято»: наличие файла закона в настоящем дереве на эти тесты не влияет


def tearDownModule():
    for d in _tmp:
        shutil.rmtree(d, ignore_errors=True)


def inst(v):
    return T.fact_rows({y: v for y in T.YEARS}, duration=False)


def build(facts, price=15.0, addendum=ON, law=None):
    return G.build_inputs("TST", T.AS_OF, facts, T.make_subs(), T.make_rows(price), "NASDAQ", law=law, addendum=addendum, addendum2=OFF2, addendum3=T.NO_AD3)


def calc(facts, price=15.0, addendum=ON):
    return VAL.compute(build(facts, price, addendum))


# --- сценарии поверхностей --------------------------------------------------------------------------------------------------------------
DEBT_TOTAL = {"A_common": 40 * M, "A_buy": 400 * M, "B_risk": 40 * M, "B_special": 5 * M}
PRICE = {"A_common": 15.0, "A_buy": 5.0, "B_risk": 5.0, "B_special": 2.0}


def scenario_facts(scn, kinds=()):
    """Данные сценария + изменения под виды пометок. A_common -- любой расчёт; A_buy -- «Покупать» при долге, который поток не покрывает;
    B_risk -- движок Б: срок жизни денег меньше 2 лет и Долг больше Денег; B_special -- движок Б: ниже чистой денежной позиции, деньги не расходуются."""
    f = T.make_facts() if scn.startswith("A") else T.loss_facts()
    us = f["facts"]["us-gaap"]
    if scn == "A_buy":
        us["LongTermDebt"], us["Liabilities"] = inst(400 * M), inst(400 * M)
    if scn == "B_risk":
        us["CashAndCashEquivalentsAtCarryingValue"], us["ShortTermInvestments"] = inst(10 * M), inst(2 * M)
    if scn == "B_special":
        us["NetCashProvidedByUsedInOperatingActivities"] = T.fact_rows({y: 5 * M for y in T.YEARS})
        us["CashAndCashEquivalentsAtCarryingValue"], us["ShortTermInvestments"] = inst(80 * M), inst(20 * M)
        us["LongTermDebt"], us["Liabilities"] = inst(5 * M), inst(10 * M)
    if "cash_only" in kinds:
        us.pop("ShortTermInvestments", None)
    if set(kinds) & set(DEBT_KINDS):
        us.pop("LongTermDebt", None)
    if "debt_current_only" in kinds:
        us["LongTermDebtCurrent"] = inst(2 * M)
    if "debt_before_discount" in kinds:
        us["DebtLongtermAndShorttermCombinedAmount"] = inst(DEBT_TOTAL[scn])
    return f


def run_scn(scn, kinds=(), addendum=ON):
    return calc(scenario_facts(scn, kinds), PRICE[scn], addendum)


def line_with(text, needle):
    for ln in text.splitlines():
        if needle in ln:
            return ln
    return None


def pos(s, sub):
    return s.index(sub) if sub in s else -1


def rank_inputs(R, extra=()):
    """Список из трёх компаний: проверяемая и две без пометок (для строки места и таблицы)."""
    rec = copy.deepcopy(R["rank_record"])
    others = []
    for t, oi, mc in (("AAA", 9e6, 90e6), ("BBB", 8e6, 100e6)):
        o = dict(rec, ticker=t, op_income=oi, market_cap=mc, marks=[])
        others.append(o)
    recs = [rec] + others
    return recs, V.rank_list(recs, T.AS_OF)


# --- поверхности: имя -> (сценарий, виды пометок, функция -> строка поверхности из результата R) ----------------------------------------------
def s_debt_cash(R):
    return line_with(VAL.render_text(R), "Деньги:")


def s_k5(R):
    return line_with(VAL.render_text(R), "К5 долг:")


def s_place(R):
    return line_with(VAL.render_text(R), "место в списке:")


def s_rank_line(R):
    recs, ranking = rank_inputs(R)
    return V.place_line(ranking, "TST", "2025")


def s_rank_table(R):
    recs, ranking = rank_inputs(R)
    md = RANK.markdown_table(ranking, recs, [], T.AS_OF)
    return line_with(md, "| TST |")


def s_net_cash(R):
    return line_with(VAL.render_text(R), "Чистая денежная позиция на акцию:")


def s_life(R):
    return line_with(VAL.render_text(R), "Срок жизни денег:")


def s_special(R):
    return line_with(VAL.render_text(R), "торгуется ниже чистой денежной позиции")


def s_buy(R):
    return line_with(VAL.render_text(R), "внимание: высокий долг")


def s_risk_life(R):
    return next((x for x in R["steps"]["risk"] if x.startswith("срок жизни денег меньше 2 лет")), None)


def s_risk_debt(R):
    return next((x for x in R["steps"]["risk"] if x.startswith("долг больше денег при расходе денег")), None)


def s_risk_in_block(R):
    return line_with(VAL.render_text(R), "Признаки высокого риска:")


def m_reading(R):
    return " | ".join(m["text"] for m in R["reading"]["marks"])


def m_k5(R):
    return " | ".join(R["reference"]["panel"]["K5"]["marks"])


def m_rank_record(R):
    return " | ".join(m["text"] for m in R["rank_record"]["marks"])


def m_steps_b(R):
    return " | ".join(R["steps"]["marks"])


# имя: (сценарий, виды пометок, у которых поверхность обязана нести ТЕКСТ пометки этого вида, поверхность)
SURFACES = {
    "debt_cash_line": ("A_common", KINDS, s_debt_cash),
    "k5": ("A_common", KINDS, s_k5),
    "place_in_block": ("A_common", KINDS, s_place),
    "place_line_of_rank": ("A_common", KINDS, s_rank_line),
    "rank_table_row": ("A_common", KINDS, s_rank_table),
    "net_cash": ("B_risk", KINDS, s_net_cash),
    "cash_life": ("B_risk", KINDS, s_life),
    "special_line": ("B_special", KINDS, s_special),
    "buy_caveat": ("A_buy", KINDS, s_buy),
    "risk_life_reason": ("B_risk", ("cash_only",), s_risk_life),      # условие «срок жизни» зависит только от Денег
    "risk_debt_reason": ("B_risk", KINDS, s_risk_debt),
    "risk_in_block": ("B_risk", KINDS, s_risk_in_block),
    "machine_reading": ("A_common", KINDS, m_reading),
    "machine_k5": ("A_common", KINDS, m_k5),
    "machine_rank_record": ("A_common", KINDS, m_rank_record),
    "machine_engine_b": ("B_risk", KINDS, m_steps_b),
}


RISK_SURFACES = ("risk_life_reason", "risk_debt_reason", "risk_in_block")      # у причин высокого риска Деньги помечаются короткой строкой п. 1.4
PLACE_SURFACES = ("place_in_block", "place_line_of_rank", "rank_table_row")


def expected_text(name, kind):
    return CASH_RISK if (name in RISK_SURFACES and kind == "cash_only") else KIND_TEXT[kind]


def surface_problems(name):
    """-> [описание] ячеек «поверхность × вид пометки», где пометки нет (или сценарий не дошёл до поверхности)."""
    scn, kinds, get = SURFACES[name]
    bad = []
    for kind in kinds:
        R = run_scn(scn, (kind,))
        st = get(R)
        if not st:
            bad.append("%s × %s: поверхность не напечатана (сценарий %s: ответ %s)" % (name, kind, scn, R["answer"]))
        elif expected_text(name, kind) not in st:
            bad.append("%s × %s: нет пометки «%s» в «%s»" % (name, kind, expected_text(name, kind), st))
        elif name in PLACE_SURFACES and RESERVE not in st:
            bad.append("%s × %s: нет «%s»" % (name, kind, RESERVE))
    return bad


class TestLockByAddendumFile(unittest.TestCase):
    def test_addendum_info_reads_the_file_like_law_info(self):
        self.assertEqual(OFF, {"file": ADDENDUM_FILE, "sha256": None, "accepted": False})
        self.assertTrue(ON["accepted"])
        self.assertEqual(len(ON["sha256"]), 64)
        self.assertEqual(ON["file"], ADDENDUM_FILE)

    def test_state_off_keeps_the_old_reading_and_says_in_machine_output_that_the_addendum_is_not_accepted(self):
        R = calc(scenario_facts("A_common", ("cash_only",)), addendum=OFF)
        c = R["inputs"]["cash"]
        self.assertEqual((c["refused"], c["missing"]), ("CASH_UNREAD", "краткосрочных вложений"))      # «Деньги не определены», как раньше
        self.assertIsNone(R["reference"]["debt_minus_cash"])
        self.assertEqual((R["reading"]["accepted"], R["reading"]["line"], R["reading"]["marks"]), (False, OFF_LINE, []))
        self.assertNotIn("reserve", R["rank_record"])      # отдельного поля «с запасом» нет: таблица и строка места читают пометки (marks)
        self.assertIn("не определены — в отчёте найдены денежные средства, но не найдена строка краткосрочных вложений", VAL.render_text(R))

    def test_state_on_reads_cash_only_with_the_note_and_says_so(self):
        R = calc(scenario_facts("A_common", ("cash_only",)), addendum=ON)
        c = R["inputs"]["cash"]
        self.assertEqual(c["value"], 30 * M)
        self.assertEqual((c["basis_note"], R["reading"]["accepted"]), (CASH_NOTE, True))
        self.assertEqual(R["reading"]["addendum1"]["sha256"], ON["sha256"])

    def test_default_build_follows_the_file_in_the_tree(self):
        self.assertTrue(G.addendum_info(root=ROOT_ON)["accepted"])
        self.assertFalse(G.addendum_info(root=ROOT_OFF)["accepted"])
        self.assertEqual(G.addendum_info(), G.addendum_info(root=G.ROOT))      # по умолчанию -- корень репозитория, как у law_info

    def test_property_no_module_variable_can_redirect_the_lock(self):
        # подмена переменной модуля на рабочий замок не влияет: пути к файлу дополнения нет нигде, кроме корня репозитория и явного root
        self.assertFalse(hasattr(G, "ADDENDUM_ROOT"))
        self.assertFalse(hasattr(VAL, "ADDENDUM_ROOT"))
        R = VAL.compute(build(scenario_facts("A_common", ("cash_only",)), law=G.law_info(), addendum=ON))
        base = (VAL.can_publish(R, VAL.render_text(R)), G.addendum_info())
        for mod in (G, VAL):
            with mock.patch.object(mod, "ADDENDUM_ROOT", ROOT_ON, create=True):
                self.assertEqual((VAL.can_publish(R, VAL.render_text(R)), G.addendum_info()), base)

    def test_a_calculation_claiming_the_addendum_without_the_file_is_not_published(self):
        I = build(scenario_facts("A_common", ("cash_only",)), law=G.law_info(), addendum=ON)
        R = VAL.compute(I)
        ok, why = VAL.can_publish(R, VAL.render_text(R), root=ROOT_ON)
        self.assertEqual((ok, why), (True, []))
        ok, why = VAL.can_publish(R, VAL.render_text(R), root=ROOT_OFF)      # файл «пропал»: заявление «принято» больше ничем не подтверждено
        self.assertFalse(ok)
        self.assertIn(VAL.ADDENDUM_NOT_ACCEPTED, why)
        self.assertEqual(VAL.guarded(R, root=ROOT_OFF)["answer"], "NOT_COMPUTED")
        I2 = copy.deepcopy(I)                                                # файл есть, но sha256 в выходе не его: тоже не публикуется
        I2["addendum1"]["sha256"] = "0" * 64
        R2 = VAL.compute(I2)
        ok, why = VAL.can_publish(R2, VAL.render_text(R2), root=ROOT_ON)
        self.assertFalse(ok)
        self.assertIn(VAL.ADDENDUM_NOT_ACCEPTED, why)

    def test_state_off_adds_no_mark_text_to_any_surface(self):
        for scn in ("A_common", "A_buy", "B_risk", "B_special"):
            R = run_scn(scn, ("cash_only",), addendum=OFF)
            blob = VAL.render_text(R) + repr(R["rank_record"]) + repr(R["reference"]["panel"]["K5"]) + repr(R["steps"])
            for t in (CASH_NOTE, CASH_RISK, C33, RESERVE):
                self.assertNotIn(t, blob, (scn, t))


class TestCashRule(unittest.TestCase):
    """пп. 1.1–1.3, 1.5."""
    def cash(self, drop=(), addendum=ON, **over):
        return build(T.make_facts(drop=drop, **over), addendum=addendum)["cash"]

    def test_total_line_and_sum_of_two_lines_are_read_as_before_without_a_mark(self):
        c = self.cash()
        self.assertEqual(c["value"], 50 * M)
        self.assertNotIn("basis", c)
        tot = self.cash(drop=("ShortTermInvestments", "CashAndCashEquivalentsAtCarryingValue"), CashCashEquivalentsAndShortTermInvestments=inst(77 * M))
        self.assertEqual((tot["value"], "basis" in tot), (77 * M, False))

    def test_cash_without_a_short_term_line_is_cash_with_the_exact_note(self):
        c = self.cash(drop=("ShortTermInvestments",))
        self.assertEqual((c["value"], c["basis_note"]), (30 * M, CASH_NOTE))
        self.assertEqual([x["tag"] for x in c["components"]], ["us-gaap:CashAndCashEquivalentsAtCarryingValue"])
        self.assertTrue(c["accn"] and c["tag"] and c["period"])          # п. 0.3: источник у числа есть

    def test_no_cash_line_is_a_refusal_even_if_short_term_investments_are_found(self):
        for drop in (("CashAndCashEquivalentsAtCarryingValue",), ("CashAndCashEquivalentsAtCarryingValue", "ShortTermInvestments")):
            c = self.cash(drop=drop)
            self.assertEqual(c["refused"], "CASH_UNREAD", drop)
            self.assertNotIn("value", c)

    def test_a_securities_line_without_the_current_marker_is_not_a_short_term_line_but_a_current_one_is(self):
        # п. 1.5: берётся только показатель, который по определению означает краткосрочные (оборотные) вложения
        c = self.cash(drop=("ShortTermInvestments",), AvailableForSaleSecuritiesDebtSecurities=inst(39 * M))
        self.assertEqual((c["value"], c["basis_note"]), (30 * M, CASH_NOTE))
        c = self.cash(drop=("ShortTermInvestments",), AvailableForSaleSecuritiesDebtSecuritiesCurrent=inst(7 * M))
        self.assertEqual((c["value"], "basis" in c), (37 * M, False))

    def test_the_company_own_taxonomy_line_is_not_read(self):
        f = T.make_facts(drop=("ShortTermInvestments",))
        f["facts"]["nvda"] = {"MarketableSecuritiesCurrent": inst(39 * M)}
        c = build(f)["cash"]
        self.assertEqual((c["value"], c["basis_note"]), (30 * M, CASH_NOTE))

    def test_property_cash_with_the_mark_is_never_more_than_cash_plus_short_term_on_the_same_data(self):
        for cash_v, st_v in ((10, 5), (30, 20), (7, 1000), (1, 1), (250, 3)):
            f = T.make_facts(CashAndCashEquivalentsAtCarryingValue=inst(cash_v * M), ShortTermInvestments=inst(st_v * M))
            full = build(f)["cash"]["value"]
            self.assertEqual(full, (cash_v + st_v) * M)
            f2 = T.make_facts(drop=("ShortTermInvestments",), CashAndCashEquivalentsAtCarryingValue=inst(cash_v * M))
            marked = build(f2)["cash"]
            self.assertIn("basis", marked)
            self.assertLessEqual(marked["value"], full)
            self.assertEqual(marked["value"], cash_v * M)          # и ровно денежные средства: ничего не добавлено и не выдумано

    def test_table_of_inputs_is_not_widened_and_its_checksum_is_in_every_output(self):
        self.assertEqual(G.table_info()["sha256"], TABLE_SHA)
        for facts, addendum in ((T.make_facts(), ON), (T.make_facts(), OFF), (T.loss_facts(), ON), (None, ON)):
            I = G.build_inputs("TST", T.AS_OF, facts, T.make_subs(), T.make_rows(), "NASDAQ", addendum=addendum, addendum2=OFF2, addendum3=T.NO_AD3)
            R = VAL.compute(I)
            self.assertEqual(R["table"]["sha256"], TABLE_SHA, (R["answer"], addendum["accepted"]))
            self.assertEqual(R["inputs"]["table"]["sha256"], TABLE_SHA)
            self.assertEqual(VAL.guarded(R, root=ROOT_ON if addendum["accepted"] else ROOT_OFF)["table"]["sha256"], TABLE_SHA)

    def test_zero_is_never_substituted_for_a_missing_cash_line(self):
        for drop in (("CashAndCashEquivalentsAtCarryingValue",), ("CashAndCashEquivalentsAtCarryingValue", "ShortTermInvestments")):
            R = calc(T.make_facts(drop=drop))
            self.assertTrue(G.is_ref(R["inputs"]["cash"]))
            self.assertIsNone(R["reference"]["debt_minus_cash"])
            self.assertIn("Деньги: не определены", VAL.render_text(R))


class TestDebtRule(unittest.TestCase):
    """пп. 2.1–2.4."""
    def debt(self, addendum=ON, drop=("LongTermDebt",), **over):
        return build(T.make_facts(drop=drop, **over), addendum=addendum)["debt"]

    def test_only_the_current_part_gives_all_liabilities_with_the_exact_note_and_the_current_part_as_reference(self):
        d = self.debt(LongTermDebtCurrent=inst(3 * M))
        self.assertEqual((d["value"], d["note"], d["liabilities_instead"]), (80 * M, D_CURRENT, True))
        self.assertEqual(d["current_part_found"]["value"], 3 * M)

    def test_combined_line_note_is_the_addendum_wording_when_accepted_and_the_old_one_when_not(self):
        d = self.debt(DebtLongtermAndShorttermCombinedAmount=inst(61 * M))
        self.assertEqual((d["value"], d["basis_note"]), (61 * M, D_DISCOUNT))
        self.assertEqual([x["tag"] for x in d["components"]], ["us-gaap:DebtLongtermAndShorttermCombinedAmount"])      # одна сумма один раз (п. 2.4)
        d0 = self.debt(addendum=OFF, DebtLongtermAndShorttermCombinedAmount=inst(61 * M))
        self.assertEqual(d0["basis_note"], "долг взят по общей строке до вычета дисконта и расходов на выпуск: может быть немного выше балансового")

    def test_no_debt_lines_at_all_is_the_law_note_not_the_current_part_note(self):
        d = self.debt()
        self.assertEqual((d["value"], d["note"]), (80 * M, D_NOLINES))
        self.assertNotIn("current_part_found", d)

    def test_property_debt_with_a_mark_is_never_less_than_the_sum_of_found_debt_lines(self):
        cases = [dict(LongTermDebtCurrent=inst(x * M), Liabilities=inst(l * M)) for x, l in ((1, 80), (79, 80), (80, 80), (5, 6))]
        cases += [dict(CommercialPaper=inst(9 * M), Liabilities=inst(30 * M)), dict(ShortTermBorrowings=inst(2 * M), LongTermDebtCurrent=inst(2 * M))]
        cases += [dict(DebtLongtermAndShorttermCombinedAmount=inst(y * M)) for y in (10, 61, 500)]
        n = 0
        for over in cases:
            d = self.debt(**over)
            if G.is_ref(d):
                self.fail(("отказ там, где данные согласованы", over))
            found = d["current_part_found"]["value"] if "current_part_found" in d else sum(x["value"] for x in d["components"])
            self.assertGreaterEqual(d["value"], found, over)
            n += 1
        self.assertEqual(n, len(cases))

    def test_liabilities_smaller_than_the_found_current_part_is_a_named_refusal_not_a_smaller_debt(self):
        d = self.debt(LongTermDebtCurrent=inst(5 * M), Liabilities=inst(3 * M))
        self.assertEqual(d["refused"], "DEBT_UNDEFINED")
        self.assertEqual(d["current_part_found"]["value"], 5 * M)
        self.assertNotIn("value", d)

    def test_lease_mixed_and_single_issue_lines_are_not_debt_lines(self):
        for tag in ("LongTermDebtAndCapitalLeaseObligations", "DebtInstrumentCarryingAmount", "OperatingLeaseLiability"):
            d = self.debt(**{tag: inst(70 * M)})
            self.assertEqual((d["value"], d["note"]), (80 * M, D_NOLINES), tag)


class TestEverySurfaceCarriesEveryKindOfMark(unittest.TestCase):
    def test_surfaces_x_kinds(self):
        bad = []
        for name in SURFACES:
            bad += surface_problems(name)
        self.assertEqual(bad, [])

    def test_scenarios_really_reach_the_surfaces_they_are_named_after(self):
        R = run_scn("A_buy", ("cash_only",))
        self.assertEqual(R["answer"], "BUY")
        for kind in KINDS:
            self.assertEqual(run_scn("B_risk", (kind,))["answer"], "SPEC_HIGH_RISK", kind)
            R = run_scn("B_special", (kind,))
            self.assertEqual(R["status"], "OK", kind)
            self.assertEqual(R["steps"]["burn"]["burn"], 0, kind)

    def surface(self, name):
        self.assertEqual(surface_problems(name), [])

    def test_surface_debt_and_cash_line(self):
        self.surface("debt_cash_line")
        # пометка Денег стоит рядом с числом Денег, пометки Долга -- рядом с числом Долга, обе -- рядом с разностью (пп. 1.4, 2.3)
        R = run_scn("A_common", ("cash_only", "debt_current_only"))
        ln = s_debt_cash(R)
        debt_part, cash_part, diff_part = ln.split("; Деньги: ")[0], ln.split("; Деньги: ")[1].split("; Долг минус Деньги: ")[0], ln.split("Долг минус Деньги: ")[1]
        self.assertIn(D_CURRENT, debt_part)
        self.assertNotIn(CASH_NOTE, debt_part)
        self.assertIn(CASH_NOTE, cash_part)
        self.assertNotIn(D_CURRENT, cash_part)
        self.assertTrue(CASH_NOTE in diff_part and D_CURRENT in diff_part)

    def test_surface_k5(self):
        self.surface("k5")

    def test_surface_place_in_the_block(self):
        self.surface("place_in_block")

    def test_surface_place_line_of_the_list(self):
        self.surface("place_line_of_rank")

    def test_surface_rank_table_row(self):
        self.surface("rank_table_row")

    def test_surface_net_cash_per_share(self):
        self.surface("net_cash")

    def test_surface_cash_life(self):
        self.surface("cash_life")

    def test_surface_special_line(self):
        self.surface("special_line")

    def test_surface_buy_caveat(self):
        self.surface("buy_caveat")

    def test_surface_risk_reason_life(self):
        self.surface("risk_life_reason")

    def test_surface_risk_reason_debt_more_than_cash(self):
        self.surface("risk_debt_reason")
        self.surface("risk_in_block")

    def test_surface_machine_output(self):
        for n in ("machine_reading", "machine_k5", "machine_rank_record", "machine_engine_b"):
            self.surface(n)

    def test_the_risk_reason_for_debt_more_than_cash_carries_cash_note_debt_note_and_the_caveat_exactly_when_debt_is_all_liabilities(self):
        for kind in KINDS:
            r = s_risk_debt(run_scn("B_risk", (kind,)))
            self.assertEqual(CASH_RISK in r, kind == "cash_only", (kind, r))
            self.assertEqual(C33 in r, kind in ("debt_current_only", "debt_all_liabilities"), (kind, r))
            if kind in DEBT_KINDS:
                self.assertIn(KIND_TEXT[kind], r)
        r = s_risk_life(run_scn("B_risk", ("cash_only",)))
        self.assertIn(CASH_RISK, r)
        self.assertNotIn(C33, r)

    def test_both_marks_are_printed_cash_first_then_debt_on_every_surface_that_prints_both(self):
        seen = 0
        for name, (scn, kinds, get) in SURFACES.items():
            if name == "risk_life_reason":
                continue
            R = run_scn(scn, ("cash_only", "debt_current_only"))
            st = get(R)
            self.assertTrue(st, name)
            if name == "debt_cash_line":
                continue      # там пометки стоят у своих чисел, порядок проверен выше
            a, b = pos(st, expected_text(name, "cash_only")), pos(st, D_CURRENT)
            self.assertTrue(a >= 0 and b >= 0 and a < b, (name, st))
            seen += 1
        self.assertGreaterEqual(seen, 10)

    def test_cash_only_company_in_the_list_is_not_excluded_and_a_company_without_a_cash_line_is_not_invented_into_it(self):
        R = run_scn("A_common", ("cash_only",))
        recs, ranking = rank_inputs(R)
        self.assertIn("TST", [x["ticker"] for x in ranking["ranked"]])          # п. 3.0: компании с пометками не исключаются
        R0 = calc(scenario_facts("A_common", ("cash_only",)), addendum=OFF)
        self.assertIsNone(R0["rank_record"]["cash"])


class TestMarkNeverImprovesThePlaceAndNeverChangesEngineA(unittest.TestCase):
    def test_property_place_of_a_company_with_a_mark_is_never_better_than_without_it(self):
        rnd = random.Random(735)
        checked = 0
        for _ in range(60):
            recs = []
            for i in range(rnd.randint(3, 9)):
                recs.append({"ticker": "T%02d" % i, "op_income": rnd.uniform(1, 50) * M, "market_cap": rnd.uniform(50, 900) * M, "debt": rnd.uniform(0, 200) * M,
                             "cash": rnd.uniform(10, 150) * M, "k1": rnd.uniform(0.01, 0.4), "calc_date": T.AS_OF, "marks": []})
            i = rnd.randrange(len(recs))
            # пометка Денег: к Деньгам не добавлена строка вложений -> Деньги меньше; пометка Долга: Долг взят с запасом -> Долг больше
            for change in ({"cash": recs[i]["cash"] * rnd.uniform(0.1, 0.9)}, {"debt": recs[i]["debt"] + rnd.uniform(1, 300) * M},
                           {"cash": recs[i]["cash"] * 0.5, "debt": recs[i]["debt"] + 50 * M}):
                marked = copy.deepcopy(recs)
                marked[i].update(change)
                marked[i]["marks"] = [{"kind": "cash", "code": "cash_only", "text": CASH_NOTE}]
                p0 = {x["ticker"]: x["place"] for x in V.rank_list(recs, T.AS_OF)["ranked"]}
                p1 = {x["ticker"]: x["place"] for x in V.rank_list(marked, T.AS_OF)["ranked"]}
                t = recs[i]["ticker"]
                self.assertIn(t, p0)
                self.assertIn(t, p1, "компания с пометкой выпала из упорядочивания")
                self.assertGreaterEqual(p1[t], p0[t], (t, change))
                checked += 1
        self.assertEqual(checked, 180)

    def test_the_place_line_and_the_table_say_why_the_place_is_with_reserve_and_show_the_debt_basis(self):
        R = run_scn("A_common", ("debt_before_discount",))
        recs, ranking = rank_inputs(R)
        md = RANK.markdown_table(ranking, recs, [], T.AS_OF)
        self.assertIn("Пометки", md.splitlines()[4])
        row = s_rank_table(R)
        self.assertIn("%s: %s" % (RESERVE, D_DISCOUNT), row)
        clean = line_with(RANK.markdown_table(*(lambda r: (r[1], r[0], [], T.AS_OF))(rank_inputs(run_scn("A_common"))), ), "| TST |")
        self.assertTrue(clean.rstrip().endswith("| — |"), clean)

    def test_engine_a_answer_valuation_and_buy_price_do_not_depend_on_the_marks(self):
        for scn in ("A_common", "A_buy"):
            for kinds in [(k,) for k in KINDS] + [("cash_only", "debt_current_only"), ("cash_only", "debt_before_discount")]:
                f = scenario_facts(scn, kinds)
                on, off = calc(f, PRICE[scn], ON), calc(f, PRICE[scn], OFF)
                key = lambda R: (R["engine"], R["answer"], R["status"], R["steps"].get("V"), R["steps"].get("buy_price"), R["steps"].get("E0"),
                                 (R["refusal"] or {}).get("refused"))
                self.assertEqual(key(on), key(off), (scn, kinds))
        self.assertEqual(run_scn("A_buy", ("cash_only",))["answer"], "BUY")
        self.assertEqual(run_scn("A_buy", ("cash_only",), OFF)["answer"], "BUY")


class TestEngineBAnswerDependsOnNumbersNotOnMarks(unittest.TestCase):
    """Решение архитектора по #735, п. 4: пометка сама по себе ответ движка Б не меняет; ответ меняется только из-за самих чисел Денег и Долга."""
    B_KINDS = [(), ("cash_only",), ("debt_current_only",), ("debt_all_liabilities",), ("cash_only", "debt_current_only"), ("cash_only", "debt_all_liabilities")]

    @staticmethod
    def numbers(R):
        """Всё, что считает движок Б, кроме текстов пометок и причин риска (причины -- слова, их число сверяется отдельно)."""
        st = R["steps"]
        return {k: v for k, v in st.items() if k not in ("marks", "risk", "answer")}

    def test_the_same_numbers_with_and_without_the_marks_give_the_same_answer_and_the_same_arithmetic(self):
        checked = 0
        for scn in ("B_risk", "B_special"):
            for kinds in self.B_KINDS:
                I = build(scenario_facts(scn, kinds), PRICE[scn], ON)
                marked = VAL.compute(I)
                I2 = copy.deepcopy(I)
                I2["addendum1"] = copy.deepcopy(OFF)       # числа Денег и Долга те же (уже прочитаны), только пометок больше нет
                bare = VAL.compute(I2)
                self.assertEqual((marked["inputs"]["cash"], marked["inputs"]["debt"]), (bare["inputs"]["cash"], bare["inputs"]["debt"]))
                self.assertEqual(bare["reading"]["marks"], [])
                if kinds:
                    self.assertTrue(marked["reading"]["marks"], (scn, kinds))     # без этого сравнение пусто: пометка действительно есть
                self.assertEqual(marked["engine"], "B")
                self.assertEqual((marked["answer"], marked["status"]), (bare["answer"], bare["status"]), (scn, kinds))
                self.assertEqual(self.numbers(marked), self.numbers(bare), (scn, kinds))
                self.assertEqual(len(marked["steps"]["risk"]), len(bare["steps"]["risk"]), (scn, kinds))
                checked += 1
        self.assertEqual(checked, 12)

    def test_the_answer_changes_only_when_the_numbers_of_cash_or_debt_changed(self):
        changed_by_numbers = 0
        for scn in ("B_risk", "B_special"):
            for kinds in self.B_KINDS:
                f = scenario_facts(scn, kinds)
                on, off = calc(f, PRICE[scn], ON), calc(f, PRICE[scn], OFF)
                nums = lambda R: tuple(val_of(R["inputs"][k]) for k in ("cash", "debt"))
                if (on["answer"], on["status"]) != (off["answer"], off["status"]):
                    self.assertNotEqual(nums(on), nums(off), "ответ изменился, а числа Денег и Долга те же: %s %s" % (scn, kinds))
                    changed_by_numbers += 1
                if nums(on) == nums(off):
                    self.assertEqual((on["answer"], on["status"]), (off["answer"], off["status"]), (scn, kinds))
        self.assertEqual(changed_by_numbers, 6)       # только случаи, где без дополнения Деньги «не определены» (cash_only), с дополнением -- прочитаны
        on, off = calc(scenario_facts("B_risk", ("cash_only",)), PRICE["B_risk"], ON), calc(scenario_facts("B_risk", ("cash_only",)), PRICE["B_risk"], OFF)
        self.assertEqual((off["answer"], on["answer"]), ("NOT_COMPUTED", "SPEC_HIGH_RISK"))
        self.assertEqual((off["refusal"]["refused"], val_of(on["inputs"]["cash"])), ("CASH_UNREAD", 10 * M))


def val_of(x):
    return None if G.is_ref(x) else x.get("value")


class TestFileThereButOutputSaysNotAccepted(unittest.TestCase):
    """Решение архитектора по #735, п. 5: расхождение замка и файла не проходит молча -- и в сторону «заявлено, файла нет» (есть пин выше), и в обратную."""
    def test_an_output_read_the_old_way_is_not_published_once_the_file_is_in_the_tree(self):
        R = VAL.compute(build(scenario_facts("A_common", ("cash_only",)), law=G.law_info(), addendum=OFF))
        self.assertFalse(R["reading"]["accepted"])
        self.assertEqual(VAL.can_publish(R, VAL.render_text(R), root=ROOT_OFF), (True, []))             # файла нет, выход «не принято» -- согласовано
        ok, why = VAL.can_publish(R, VAL.render_text(R), root=ROOT_ON)
        self.assertFalse(ok)
        self.assertIn(VAL.ADDENDUM_FILE_IGNORED, why)
        self.assertEqual(VAL.guarded(R, root=ROOT_ON)["answer"], "NOT_COMPUTED")
        self.assertNotIn(VAL.ADDENDUM_NOT_ACCEPTED, why)

    def test_the_four_cells_of_file_x_claim_publish_only_when_they_agree(self):
        for root, info, want in ((ROOT_ON, ON, True), (ROOT_ON, OFF, False), (ROOT_OFF, ON, False), (ROOT_OFF, OFF, True)):
            R = VAL.compute(build(scenario_facts("A_common"), law=G.law_info(), addendum=info))
            self.assertEqual(VAL.can_publish(R, VAL.render_text(R), root=root)[0], want, (root == ROOT_ON, info["accepted"]))

    def test_an_output_with_no_addendum_field_at_all_is_not_published_while_the_file_is_there(self):
        I = build(scenario_facts("A_common"), law=G.law_info(), addendum=OFF)
        del I["addendum1"]
        R = VAL.compute(I)
        self.assertIn(VAL.ADDENDUM_FILE_IGNORED, VAL.can_publish(R, VAL.render_text(R), root=ROOT_ON)[1])


class TestWithoutTheFileNothingChangesInNumbersOrBlockText(unittest.TestCase):
    """Решение архитектора по #735, п. 6. Формат таблицы списка (--markdown) меняется и без файла: добавлена колонка «Пометки» (без пометок -- «—»).
    Числа и текст блока без файла -- прежние: значения записаны с ветки main до этой заявки (числа и sha256 текста блока)."""
    MAIN = {"UBER": ("WAIT", 66.54, 51.18, 7633000000, 10600000000, "518ecd317db531b14f901f4c129fc9de9774d8343c402fbe4ff42cfc542ec9ef"),
            "NVDA": ("DONT_BUY", 59.03, 45.41, "CASH_UNREAD", 8468000000, "2177bebb9c3065b2cd860e08b0164d1415fa98e70a33963efeb39cefa5f958ac"),
            "ORCL": ("NOT_COMPUTED", None, None, 31894000000, 129541000000, "624c4158d9d9d1a50dc3fba4e0d86a71f5d76f3f86ec623898d9040851be04c0"),
            "IONQ": ("SPEC_HIGH_RISK", None, None, 2392156000, 2756666000, "d32edcd29523a0a5e88f64a84d71ab9dc62f76f5c35ea64247125cb0634ce68e")}

    def test_numbers_and_block_text_without_the_file_equal_the_recorded_values_of_main(self):
        import hashlib
        for t, want in self.MAIN.items():
            sec, px = F.Snap.load(t)
            rows = {d: (v[0], v[1]) for d, v in px["rows"].items()}
            R = VAL.compute(G.build_inputs(t, "2026-12-08", sec["facts"], sec["subs"], rows, px["exch"], addendum=OFF, addendum2=OFF2, addendum3=T.NO_AD3))
            c, d = R["inputs"]["cash"], R["inputs"]["debt"]
            got = (R["answer"], R["steps"].get("V"), R["steps"].get("buy_price"), c.get("refused") or c.get("value"), d.get("refused") or d.get("value"),
                   hashlib.sha256(VAL.render_text(R).encode()).hexdigest())
            self.assertEqual(got, want, t)

    def test_the_list_table_without_marks_differs_from_the_old_format_only_by_the_marks_column_with_a_dash(self):
        recs, ranking = rank_inputs(run_scn("A_common", (), OFF))
        md = RANK.markdown_table(ranking, recs, [], T.AS_OF)
        head = md.splitlines()[4]
        self.assertTrue(head.endswith("| Дата расчёта | Пометки (п. 3.0 дополнения 1) |"), head)
        self.assertTrue(line_with(md, "| TST |").rstrip().endswith("| — |"))


class TestOldRecordWithoutMarksIsNotARecordWithoutMarks(unittest.TestCase):
    """Решение архитектора по #735 (последняя доработка), п. 2: нет поля marks (расчёт старого вида) -- не то же самое, что поле есть и пустое."""
    def test_table_tells_the_old_record_from_the_empty_marks(self):
        R = run_scn("A_common")
        recs, _ = rank_inputs(R)
        old = {k: v for k, v in recs[1].items() if k != "marks"}      # AAA: расчёт до правки, поля нет
        recs = [recs[0], old, recs[2]]                                 # BBB: поле есть, пустое
        ranking = V.rank_list(recs, T.AS_OF)
        md = RANK.markdown_table(ranking, recs, [], T.AS_OF)
        self.assertTrue(line_with(md, "| AAA |").rstrip().endswith("| %s |" % V.MARKS_UNDEFINED), line_with(md, "| AAA |"))
        self.assertTrue(line_with(md, "| BBB |").rstrip().endswith("| — |"), line_with(md, "| BBB |"))
        by = {x["ticker"]: x for x in ranking["ranked"]}
        self.assertIsNone(by["AAA"]["marks"])
        self.assertEqual(by["BBB"]["marks"], [])

    def test_the_undefined_marks_do_not_change_the_places(self):
        R = run_scn("A_common")
        recs, r1 = rank_inputs(R)
        old = [{k: v for k, v in x.items() if k != "marks"} for x in recs]
        r2 = V.rank_list(old, T.AS_OF)
        self.assertEqual([(x["ticker"], x["place"]) for x in r1["ranked"]], [(x["ticker"], x["place"]) for x in r2["ranked"]])


class TestHistoryAnswerDoesNotNeedMarks(unittest.TestCase):
    """Решение архитектора по #735, п. 4: valuation_history.strict_answer зовёт V.answer_a без пометок -- на ответ пометки не влияют."""
    def test_answer_a_gives_the_same_answer_with_and_without_marks(self):
        marks = [{"kind": "cash", "code": "cash_only", "text": "тест"}, {"kind": "debt", "code": "debt_all_liabilities", "text": "тест"}]
        for price in (5.0, 20.0, 60.0, 200.0):
            for v, buy in ((50.0, 38.0), (10.0, 7.0)):
                for neg in (False, True):
                    a = V.answer_a(price, v, buy, v, neg, False, False)["answer"]
                    b = V.answer_a(price, v, buy, v, neg, False, False, None, marks)["answer"]
                    self.assertEqual(a, b, (price, v, neg))


class TestRecordedSnapshots(unittest.TestCase):
    def pair(self, t):
        sec, px = F.Snap.load(t)
        rows = {d: (v[0], v[1]) for d, v in px["rows"].items()}
        mk = lambda ad: VAL.compute(G.build_inputs(t, "2026-12-08", sec["facts"], sec["subs"], rows, px["exch"], addendum=ad, addendum2=OFF2, addendum3=T.NO_AD3))
        return mk(OFF), mk(ON)

    def test_engine_a_answers_are_the_same_with_and_without_the_addendum(self):
        for t, want in (("UBER", ("WAIT", 66.54, 51.18)), ("NVDA", ("DONT_BUY", 59.03, 45.41)), ("ORCL", ("NOT_COMPUTED", None, None))):
            off, on = self.pair(t)
            for R in (off, on):
                self.assertEqual((R["engine"], R["answer"], R["steps"].get("V"), R["steps"].get("buy_price")), ("A",) + want, t)
        self.assertEqual(self.pair("ORCL")[1]["refusal"]["refused"], "CASH_NOT_CONFIRMED")

    def test_nvda_money_is_cash_only_with_the_mark_and_k5_place_and_line_carry_it(self):
        off, on = self.pair("NVDA")
        self.assertEqual(off["inputs"]["cash"]["refused"], "CASH_UNREAD")
        c = on["inputs"]["cash"]
        self.assertEqual((c["value"], c["tag"], c["basis_note"]), (10_605_000_000, "us-gaap:CashAndCashEquivalentsAtCarryingValue", CASH_NOTE))
        self.assertEqual(on["reference"]["debt_minus_cash"], 8_468_000_000 - 10_605_000_000)
        self.assertEqual(on["reference"]["panel"]["K5"]["text"], "чистого долга нет")
        t = VAL.render_text(on)
        self.assertEqual([s for s in ("Деньги: 10,61 млрд $ (" + CASH_NOTE + ")", "К5 долг: чистого долга нет (" + CASH_NOTE + ")") if s not in t], [])
        self.assertTrue(on["rank_record"]["marks"])
        self.assertEqual(on["rank_record"]["marks"][0]["text"], CASH_NOTE)

    def test_ionq_high_risk_reason_carries_the_3_3_caveat_and_the_debt_note(self):
        off, on = self.pair("IONQ")
        self.assertEqual((off["answer"], on["answer"]), ("SPEC_HIGH_RISK", "SPEC_HIGH_RISK"))
        self.assertEqual(off["steps"]["risk"][0], "долг больше денег при расходе денег")
        self.assertEqual(on["steps"]["risk"][0], "долг больше денег при расходе денег (%s; %s)" % (D_NOLINES, C33))
        self.assertEqual(on["steps"]["risk"][1:], off["steps"]["risk"][1:])
        self.assertNotIn(C33, VAL.render_text(off))

    def test_uber_is_unchanged_by_the_addendum_except_for_the_machine_lock_fields(self):
        off, on = self.pair("UBER")
        self.assertEqual(on["reading"]["marks"], [])
        self.assertEqual(VAL.render_text(off), VAL.render_text(on))

    def test_the_four_snapshots_pass_the_publish_guard_with_the_addendum_accepted(self):
        for t in ("UBER", "NVDA", "ORCL", "IONQ"):
            sec, px = F.Snap.load(t)
            rows = {d: (v[0], v[1]) for d, v in px["rows"].items()}
            R = VAL.compute(G.build_inputs(t, "2026-12-08", sec["facts"], sec["subs"], rows, px["exch"], law=G.law_info(), addendum=ON, addendum2=OFF2, addendum3=T.NO_AD3))
            self.assertEqual(VAL.can_publish(R, VAL.render_text(R), root=ROOT_ON), (True, []), t)


if __name__ == "__main__":
    unittest.main()
