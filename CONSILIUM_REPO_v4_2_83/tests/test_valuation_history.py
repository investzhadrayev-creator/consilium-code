"""tools/valuation_history.py: исторический прогон по mailbox/PREREG_2026-12-08_VALUATION_HISTORY_CHECK.md.

Всё на ИСКУССТВЕННЫХ данных, собранных руками в этом файле: ни сети, ни Tiingo, ни SEC, ни единой настоящей цифры по компаниям списка
(запрет п. 3.2 порядка). Пины проверяют СВОЙСТВО (ответ совпадает с независимым ручным расчётом по тексту порядка; граница -- ровно),
а не форму. К каждому пину есть мутация vh-* в tools/mutation_probe.py.
"""
import copy
import io
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from unittest import mock

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import valuation as VAL    # noqa: E402,F401
import valuation_gather as G    # noqa: E402
import valuation_history as H    # noqa: E402
import valuation_v4 as V    # noqa: E402
NO_TREE = os.path.join(tempfile.gettempdir(), "consilium_no_addendum_root_does_not_exist")    # дерево без файла дополнения 1: передаётся явным параметром root, глобалей нет
NO_AD = G.addendum_info(root=NO_TREE)
NO_AD2 = G.addendum2_info(root=NO_TREE)


# Расчёт на прошлых датах (H.compute_cell) зовёт G.build_inputs без замков и читает их из настоящего дерева. Чтобы наличие файла закона дополнения 2
# в дереве не меняло смысл этих тестов, на время модуля состояние замка дополнения 2 задано явно «не принято»; расчёт с принятым дополнением 2
# на истории проверяется в test_valuation_addendum2 (TestHistory) с явными входами.
_REAL_BUILD_INPUTS = G.build_inputs
_patcher = None


def _build_inputs_addendum2_off(*a, **k):
    k.setdefault("addendum2", NO_AD2)
    return _REAL_BUILD_INPUTS(*a, **k)


def _no_real_source(*a, **k):
    raise AssertionError("тест вызвал живой/сохранённый источник данных: расчёт клетки по компании списка в тестах запрещён (п. 3.2 порядка)")


def _no_real_socket(*a, **k):
    raise AssertionError("тест открыл сетевое соединение (socket.connect): в наборе сеть закрыта")


_REAL_ROOT = H.ROOT
_REAL_MAKE_SOURCE = H.make_source


def _make_source_not_on_the_real_tree(a):
    """Сторож расчёта по тикерам списка: на настоящем дереве (H.ROOT не подменён фикстурой) источник данных для режима run не создаётся никогда."""
    if getattr(a, "mode", None) == "run" and os.path.realpath(H.ROOT) == os.path.realpath(_REAL_ROOT):      # проба вне списка (selftest) разрешена
        raise AssertionError("расчёт по тикерам списка на настоящем дереве запрещён: источник данных создан вне фикстуры")
    return _REAL_MAKE_SOURCE(a)


_patchers = []


def setUpModule():
    # Сторож: сеть (urllib.request.urlopen) в наборе недоступна, тест может подменить её на свою заглушку. Расчёт клетки по тикеру из TICKERS
    # возможен только на искусственном FakeSource, который тест подаёт явно (или подменой make_source внутри теста на фикстуре).
    for p in (mock.patch.object(G, "build_inputs", _build_inputs_addendum2_off),
              mock.patch("urllib.request.urlopen", _no_real_source),
              mock.patch("socket.socket.connect", _no_real_socket),
              mock.patch.object(H, "make_source", _make_source_not_on_the_real_tree)):
        p.start()
        _patchers.append(p)


def tearDownModule():
    while _patchers:
        _patchers.pop().stop()

M = 1_000_000
PREREG = open(os.path.join(REPO, H.PREREG_FILE), encoding="utf-8").read()


# ----------------------------------------------------------------------------- искусственные данные

def fy_end(y):
    return "%d-12-31" % y


def accn(y, tag=""):
    return "0000000009-%02d-%06d%s" % ((y + 1) % 100, y, tag)


def rows_for(vals, unit="USD", duration=True, filed_fn=lambda y: "%d-02-20" % (y + 1), form="10-K"):
    out = []
    for y, v in vals.items():
        r = {"end": fy_end(y), "val": v, "accn": accn(y), "fy": y, "fp": "FY", "form": form, "filed": filed_fn(y)}
        if duration:
            r["start"] = "%d-01-01" % y
        out.append(r)
    return {"units": {unit: out}}


def hfacts(first=2012, last=2025, ni=None, op=None, rev=None, ocf=None, filed_fn=None, **over):
    """Устойчивая прибыль 2012..2025: ведомости растут на 8 % в год, поток 18 млн при вложениях 3 млн; всё искусственное."""
    ys = list(range(first, last + 1))
    kw = {"filed_fn": filed_fn} if filed_fn else {}
    grow = lambda base: {y: int(base * 1.08 ** (y - first)) for y in ys}
    us = {
        "RevenueFromContractWithCustomerExcludingAssessedTax": rows_for(rev or grow(100 * M), **kw),
        "CostOfRevenue": rows_for(grow(60 * M), **kw),
        "OperatingIncomeLoss": rows_for(op or grow(10 * M), **kw),
        "NetIncomeLoss": rows_for(ni or grow(10 * M), **kw),
        "NetCashProvidedByUsedInOperatingActivities": rows_for(ocf or {y: 18 * M for y in ys}, **kw),
        "PaymentsToAcquirePropertyPlantAndEquipment": rows_for({y: 3 * M for y in ys}, **kw),
        "WeightedAverageNumberOfDilutedSharesOutstanding": rows_for({y: 10 * M for y in ys}, unit="shares", **kw),
        "Assets": rows_for(grow(200 * M), duration=False, **kw),
        "LiabilitiesCurrent": rows_for(grow(50 * M), duration=False, **kw),
        "Liabilities": rows_for({y: 80 * M for y in ys}, duration=False, **kw),
        "CashAndCashEquivalentsAtCarryingValue": rows_for({y: 30 * M for y in ys}, duration=False, **kw),
        "ShortTermInvestments": rows_for({y: 20 * M for y in ys}, duration=False, **kw),
        "LongTermDebt": rows_for({y: 40 * M for y in ys}, duration=False, **kw),
    }
    us.update(over)
    return {"facts": {"us-gaap": us}}


def hsubs(sic="7372", years=range(2012, 2026), extra=()):
    forms = [("10-K", "%d-02-20" % (y + 1), accn(y), fy_end(y)) for y in years] + list(extra)
    return {"sic": sic, "sicDescription": "искусственная", "filings": {"recent": {
        "form": [f[0] for f in forms], "filingDate": [f[1] for f in forms], "accessionNumber": [f[2] for f in forms], "reportDate": [f[3] for f in forms]}}}


def book(close_at_d=None, adj=None, splits=None, dates=(H.D1, H.D2, H.END, H.PANEL_DATE)):
    """Цены Tiingo (искусственные): close -- на каждый день из dates; adj -- {дата: adjClose}; splits -- {дата: коэффициент}."""
    b = {}
    for d in dates:
        b[d] = {"close": (close_at_d or {}).get(d, 20.0), "adj": (adj or {}).get(d, 20.0), "split": 1.0, "div": 0.0}
    for d, f in (splits or {}).items():
        b.setdefault(d, {"close": 20.0, "adj": 20.0, "split": 1.0, "div": 0.0})["split"] = f
    return b


def cell(D=H.D1, facts=None, subs=None, bk=None, exchange="NASDAQ", errors=()):
    return H.compute_cell("TST", D, facts if facts is not None else hfacts(), subs if subs is not None else hsubs(),
                          bk if bk is not None else book(), exchange, list(errors))


def row_at(price, D=H.D1, **kw):
    r, _, att = cell(D, bk=book({D: price}), **kw)
    assert att["ok"], att
    return r


# ----------------------------------------------------------------------------- константы совпадают с текстом порядка

def _iso(dmy):
    d, m, y = dmy.split(".")
    return "%s-%s-%s" % (y, m, d)


class TestConstantsMatchThePreregText(unittest.TestCase):
    def test_tickers_dates_days_and_thresholds_are_the_ones_written_in_the_order(self):
        m = re.search(r"2\.1\. 34 компании[^:]*: ([A-Z, ]+)\. Сравнение — с (\w+)\.", PREREG)
        self.assertEqual(tuple(x.strip() for x in m.group(1).split(",")), H.TICKERS)
        self.assertEqual(len(H.TICKERS), 34)
        self.assertEqual(m.group(2), H.BENCH)
        m = re.search(r"D1 = (\d\d\.\d\d\.\d{4}) и D2 = (\d\d\.\d\d\.\d{4}).*?E = (\d\d\.\d\d\.\d{4}).*?от D1 до E — (\d+), от D2 до E — (\d+)", PREREG, re.S)
        self.assertEqual((_iso(m.group(1)), _iso(m.group(2)), _iso(m.group(3))), (H.D1, H.D2, H.END))
        days = H.run_params()["calendar_days"]
        self.assertEqual((days[H.D1], days[H.D2]), (int(m.group(4)), int(m.group(5))))
        self.assertEqual((days[H.D1], days[H.D2]), (1795, 1431))
        self.assertIn("строго меньше −5,00 процентного пункта в год", PREREG)
        self.assertEqual(H.FAIL_DIFF_PP, Fraction(-500, 100))
        self.assertIn("n не меньше 3 и k строго больше половины n", PREREG)
        self.assertEqual(H.MIN_PAPERS, 3)
        self.assertIn("не меньше −5,00 процентного пункта", PREREG)
        self.assertEqual(H.MARGIN_KEEP_PP, Fraction(-500, 100))
        self.assertIn("(365 / N)", PREREG)
        self.assertEqual(H.DAYS_IN_YEAR, 365)
        m = re.search(r"с (\d\d\.\d\d\.\d{4}) по (\d\d\.\d\d\.\d{4}), по отчётам", PREREG)
        self.assertEqual((_iso(m.group(1)), _iso(m.group(2))), (H.OUTCOME_FROM, H.OUTCOME_TO))
        self.assertIn("пять годовых периодов", PREREG)
        self.assertEqual(H.OUTCOME_PERIODS, 5)
        self.assertIn("поданным раньше 31.12.2018", PREREG)
        self.assertEqual(H.PANEL_DATE, "2018-12-31")

    def test_the_list_is_the_watchlist_minus_the_benchmark(self):
        import csv
        with open(os.path.join(REPO, "config", "watchlist.csv"), encoding="utf-8") as fh:
            t = [r["ticker"] for r in csv.DictReader(fh)]
        # Вне порядка проверки на истории (п. 2.1, 34 компании), но в списке наблюдения: EAT (с 2026-12-10, заявка #795) и шесть
        # компаний из списка покупок Карлсона (с 2026-12-18, заявка #1155). Исключения -- ИМЕННЫЕ: любой другой тикер сверх 34 краснит пин.
        outside = {"EAT", "MCO", "ASML", "TXRH", "COST", "DUOL", "DASH"}
        self.assertEqual(sorted(x for x in t if x != H.BENCH and x not in outside), sorted(H.TICKERS))
        for x in outside:
            self.assertIn(x, t)
            self.assertNotIn(x, H.TICKERS)
        self.assertEqual(len(H.TICKERS), 34)
        self.assertIn(H.BENCH, t)


# ----------------------------------------------------------------------------- граничные тесты п. 4.6

class TestBoundaryCases(unittest.TestCase):
    EXPECT = {"price_equals_buy_price": "BUY", "price_above_buy_price_by_a_cent": "WAIT", "price_equals_valuation": "WAIT",
              "price_above_valuation_by_a_cent": "DONT_BUY", "growth_equals_zero": "BUY", "growth_negative": "WAIT",
              "strict_valuation_undefined": "UNDEFINED", "growth_undefined": "UNDEFINED"}

    def test_every_boundary_gives_the_answer_written_in_the_test_with_a_reason(self):
        got = {t["id"]: t for t in H.run_boundary_tests()}
        self.assertEqual({k: v["got"] for k, v in got.items()}, self.EXPECT)
        self.assertTrue(all(t["ok"] and t["why"] for t in got.values()))

    def test_strict_valuation_130_gives_buy_price_100_by_the_working_rounding(self):
        a = H.strict_answer(100.0, 130.0, V.growth_g(None, None, 0.05, 0.05))
        self.assertEqual((a["value"], a["buy_price"]), (130.0, 100.0))

    def test_undefined_is_never_dont_buy_and_carries_the_reason(self):
        a = H.strict_answer(1e9, None, V.growth_g(None, None, 0.05, 0.05))
        self.assertEqual(a["answer"], "UNDEFINED")
        self.assertIn("строгая оценка не определена", a["reason"])
        b = H.strict_answer(1e9, 130.0, V.refusal("NO_GROWTH_HISTORY", "x"))
        self.assertEqual((b["answer"], b["reason"]), ("UNDEFINED", "не определено: рост не определён"))

    def test_boundary_results_have_zero_growth_not_negative(self):
        self.assertFalse(V.growth_g(None, None, 0.0, 0.0)["negative"])
        self.assertTrue(V.growth_g(None, None, -0.02, -0.02)["negative"])


# ----------------------------------------------------------------------------- замок закрепления

PIN_ON_DISK = [None]           # путь файла, который «лежит в коммите» для fake_git (git show HEAD:<путь>)


def fake_git(head="a" * 40, ancestor=True, changed=(), dirty="", fail_rev=False, renamed=(), pin_dirty=""):
    def run(args):
        if args[0] == "show":
            p = PIN_ON_DISK[0]
            if not (p and os.path.isfile(p)):
                return 128, ""
            with open(p, encoding="utf-8") as fh:
                return 0, fh.read().strip()
        if args[:2] == ["rev-parse", "HEAD"]:
            return (1, "") if fail_rev else (0, head)
        if args[0] == "merge-base":
            return (0 if ancestor else 1), ""
        if args[0] == "diff":
            names = list(changed) + [new for old, new in renamed]
            if "--no-renames" in args:                         # без поиска переименований git показывает и старый путь
                names += [old for old, new in renamed]
            return 0, "\n".join(names)
        if args[0] == "status":
            return 0, (pin_dirty if "--" in args else dirty)
        return 1, ""
    return run


COMPANIES = [{"ticker": t, "cik": str(1000 + i), "tiingo": t, "share_class": "обыкновенные"} for i, t in enumerate(H.TICKERS)]


class FixtureTree:
    """Дерево-фикстура вместо настоящего: временный корень с mailbox/ и копиями файлов порядка и закона (они лежат в настоящем дереве давно),
    поддельный git (fake_git). Настоящие mailbox/, journal/, Reports/ не читаются: есть ли в них файл закрепления или отчёт прогона, тестам безразлично.
    with_pin=True кладёт в фикстуру верное закрепление для её поддельного коммита; False -- закрепления нет."""

    def __init__(self, test, with_pin):
        self.test, self.with_pin = test, with_pin

    def __enter__(self):
        tmp = tempfile.TemporaryDirectory()
        self.test.addCleanup(tmp.cleanup)
        self.root = tmp.name
        os.makedirs(os.path.join(self.root, "mailbox"))
        for rel in (H.PREREG_FILE, H.LAW_FILE):
            src = os.path.join(REPO, rel)
            self.test.assertTrue(os.path.isfile(src), "нет файла, который фикстура обязана скопировать: " + rel)      # отсутствие -- отказ теста, не тихий пропуск
            os.makedirs(os.path.dirname(os.path.join(self.root, rel)), exist_ok=True)
            shutil.copyfile(src, os.path.join(self.root, rel))
        self.git = fake_git()
        self.pin_path = os.path.join(self.root, H.PIN_FILE)
        os.makedirs(os.path.join(self.root, "config"))
        with open(os.path.join(self.root, "config", "watchlist.csv"), "w", encoding="utf-8") as fh:
            fh.write("ticker\nQQQQ\n")
        self.saved_pin = PIN_ON_DISK[0]
        PIN_ON_DISK[0] = self.pin_path if self.with_pin else None
        self.stack = [mock.patch.object(H, "ROOT", self.root), mock.patch.object(H, "git_runner", lambda root=None: self.git)]
        for p in self.stack:
            p.start()
        if self.with_pin:
            exp = H.pin_content_expected(self.git, self.root)
            exp["companies"] = copy.deepcopy(COMPANIES)
            with open(self.pin_path, "w", encoding="utf-8") as fh:
                fh.write("## ДЛЯ ОПЕРАТОРА\n\n```json\n%s\n```\n" % json.dumps(exp, ensure_ascii=False))
        # утверждение с обеих сторон: файл закрепления есть там, где должен, и его нет там, где не должен
        self.test.assertEqual(os.path.isfile(self.pin_path), self.with_pin)
        self.test.assertEqual(os.path.basename(H.PIN_FILE) in self.listing(), self.with_pin)
        self.test.assertNotEqual(os.path.realpath(self.root), os.path.realpath(_REAL_ROOT), "фикстура совпала с настоящим деревом")
        return self

    def __exit__(self, *exc):
        for p in reversed(self.stack):
            p.stop()
        PIN_ON_DISK[0] = self.saved_pin

    def listing(self):
        return sorted(os.listdir(os.path.join(self.root, "mailbox")))


class TestLock(unittest.TestCase):
    def setUp(self):
        self.tree = NO_TREE
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "pin.md")
        PIN_ON_DISK[0] = self.path
        self.addCleanup(PIN_ON_DISK.__setitem__, 0, None)

    def pin(self, git=None, mutate=None):
        exp = H.pin_content_expected(git or fake_git(), self.tree)
        exp["companies"] = copy.deepcopy(COMPANIES)
        if mutate:
            mutate(exp)
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("## ДЛЯ ОПЕРАТОРА\n\n```json\n%s\n```\n" % json.dumps(exp, ensure_ascii=False))

    def code(self, git=None):
        with self.assertRaises(H.NamedRefusal) as cm:
            H.check_lock(self.tree, git or fake_git())
        return cm.exception.code

    def test_a_matching_pin_lets_the_run_start(self):
        self.pin()
        pin, comp = H.check_lock(self.tree, fake_git())
        self.assertEqual(sorted(comp), sorted(H.TICKERS))

    def test_no_pin_file_refuses(self):
        self.assertEqual(self.code(), "PIN_MISSING")

    def test_unreadable_pin_refuses(self):
        with open(self.path, "w") as fh:
            fh.write("нет блока json")
        self.assertEqual(self.code(), "PIN_UNREADABLE")

    def test_a_different_commit_refuses_unless_it_is_a_descendant_with_only_mailbox_journal_and_reports_changes(self):
        self.pin(mutate=lambda e: e.update(commit="b" * 40))
        self.assertEqual(self.code(fake_git(ancestor=False)), "PIN_COMMIT_MISMATCH")
        self.assertEqual(self.code(fake_git(ancestor=True, changed=["tools/valuation.py"])), "PIN_COMMIT_MISMATCH")
        pin, _ = H.check_lock(self.tree, fake_git(ancestor=True, changed=["mailbox/PIN.md", "journal/a.log", "Reports/x/y.md"]))
        self.assertEqual(pin["commit"], "b" * 40)

    def test_after_the_pin_a_change_anywhere_but_mailbox_journal_reports_refuses(self):
        self.pin(mutate=lambda e: e.update(commit="b" * 40))
        for path in (".github/workflows/run.yml", "tools/valuation.py", "config/watchlist.csv", "CONSILIUM_REPO_v4_2_83/tests/t.py", "README.md",
                     "mailbox_x/a.md", "Reports_old/a.md"):
            self.assertEqual(self.code(fake_git(ancestor=True, changed=["mailbox/PIN.md", path])), "PIN_COMMIT_MISMATCH", path)

    def test_a_rename_out_of_code_into_mailbox_does_not_hide_the_deleted_code_path(self):
        self.pin(mutate=lambda e: e.update(commit="b" * 40))
        self.assertEqual(self.code(fake_git(ancestor=True, renamed=[("tools/valuation.py", "mailbox/valuation.py")])), "PIN_COMMIT_MISMATCH")

    def test_a_dirty_code_tree_refuses(self):
        self.pin()
        self.assertEqual(self.code(fake_git(dirty=" M tools/valuation.py")), "PIN_TREE_DIRTY")

    def test_a_different_table_checksum_refuses(self):
        self.pin(mutate=lambda e: e.update(table_sha256="0" * 64))
        self.assertEqual(self.code(), "PIN_TABLE_MISMATCH")

    def test_different_run_parameters_refuse(self):
        def drop_a_ticker(e):
            e["params"]["tickers"] = e["params"]["tickers"][:-1]
        self.pin(mutate=drop_a_ticker)
        self.assertEqual(self.code(), "PIN_PARAMS_MISMATCH")
        self.pin(mutate=lambda e: e["params"].update(end="2026-11-29"))
        self.assertEqual(self.code(), "PIN_PARAMS_MISMATCH")
        self.pin(mutate=lambda e: e["params"]["thresholds"].update(fail_diff_pp="-4.00"))
        self.assertEqual(self.code(), "PIN_PARAMS_MISMATCH")

    def test_a_changed_order_or_law_text_refuses(self):
        self.pin(mutate=lambda e: e.update(prereg_sha256="0" * 64))
        self.assertEqual(self.code(), "PIN_TEXT_MISMATCH")
        self.pin(mutate=lambda e: e.update(law_sha256="0" * 64))
        self.assertEqual(self.code(), "PIN_TEXT_MISMATCH")

    def test_different_boundary_results_refuse(self):
        def flip(e):
            e["boundary_tests"][0]["got"] = "WAIT"
        self.pin(mutate=flip)
        self.assertEqual(self.code(), "PIN_BOUNDARY_MISMATCH")

    # --- дополнение 1: состояние закона закреплено, расхождение с рабочим деревом -- отказ (решение архитектора по #735, п. 2)
    def addendum_root(self, text="файл дополнения 1 (тест)\n"):
        d = tempfile.mkdtemp(dir=self.tmp.name)
        os.makedirs(os.path.join(d, "mailbox"))
        with open(os.path.join(d, V.ADDENDUM1_FILE), "w", encoding="utf-8") as fh:
            fh.write(text)
        return d

    def with_tree(self, root):
        self.tree = root          # явный корень для вызовов этого теста; модульных переменных не трогаем

    def test_the_pin_records_whether_the_addendum_is_accepted_and_its_checksum(self):
        exp = H.pin_content_expected(fake_git(), self.tree)
        self.assertEqual((exp["addendum1_accepted"], exp["addendum1_sha256"]), (False, None))
        root = self.addendum_root()
        self.with_tree(root)
        exp = H.pin_content_expected(fake_git(), self.tree)
        self.assertEqual((exp["addendum1_accepted"], exp["addendum1_sha256"]), (True, G.addendum_info(root=root)["sha256"]))
        self.assertIn("Дополнение 1 принято: да (sha256 файла %s)" % exp["addendum1_sha256"], H.make_pin(fake_git(), self.tree))
        self.with_tree(os.path.join(self.tmp.name, "нет такого каталога"))
        self.assertIn("Дополнение 1 принято: нет.", H.make_pin(fake_git(), self.tree))

    def test_property_any_difference_between_the_pinned_and_the_present_state_of_the_addendum_refuses(self):
        a, b = self.addendum_root("файл А\n"), self.addendum_root("файл Б\n")
        none = os.path.join(self.tmp.name, "нет такого каталога")
        for pinned in (none, a, b):
            for present in (none, a, b):
                self.with_tree(pinned)
                self.pin()
                self.with_tree(present)
                if pinned == present:
                    H.check_lock(self.tree, fake_git())      # то же состояние -- замок пропускает
                else:
                    self.assertEqual(self.code(), "PIN_ADDENDUM_MISMATCH", (pinned, present))

    def test_property_the_pin_reads_the_addendum_once_so_accepted_and_checksum_come_from_one_state(self):
        # файл «меняется» между чтениями: каждое чтение отдаёт другое состояние. Один вызов -- одно состояние; два вызова разошлись бы
        states = [G.addendum_info(root=self.addendum_root("А\n")), G.addendum_info(root=NO_TREE)]
        calls = []

        def flip(root=None):
            calls.append(root)
            return states[min(len(calls) - 1, 1)]
        with mock.patch.object(G, "addendum_info", side_effect=flip):
            exp = H.pin_content_expected(fake_git(), self.tree)
        self.assertEqual(len(calls), 1)
        self.assertEqual((exp["addendum1_accepted"], exp["addendum1_sha256"]), (True, states[0]["sha256"]))
        for st in states:                                           # «принято» без контрольной суммы и наоборот -- невозможны
            with mock.patch.object(G, "addendum_info", return_value=st):
                e = H.pin_content_expected(fake_git(), self.tree)
            self.assertEqual(e["addendum1_accepted"], e["addendum1_sha256"] is not None)

    def test_a_pin_that_does_not_state_the_addendum_at_all_refuses_even_when_the_file_is_absent(self):
        for drop in ("addendum1_accepted", "addendum1_sha256"):
            self.with_tree(os.path.join(self.tmp.name, "нет такого каталога"))
            self.pin(mutate=lambda e: e.pop(drop))
            self.assertEqual(self.code(), "PIN_ADDENDUM_MISMATCH", drop)
        self.pin(mutate=lambda e: e.update(addendum1_accepted="нет"))        # не булево значение -- тоже отказ, а не «похоже на нет»
        self.assertEqual(self.code(), "PIN_ADDENDUM_MISMATCH")

    def test_an_unfilled_company_table_refuses_and_names_the_company(self):
        def blank(e):
            e["companies"][3]["cik"] = ""
        self.pin(mutate=blank)
        with self.assertRaises(H.NamedRefusal) as cm:
            H.check_lock(self.tree, fake_git())
        self.assertEqual(cm.exception.code, "PIN_COMPANIES_INCOMPLETE")
        self.assertIn(H.TICKERS[3], cm.exception.reason)
        self.pin(mutate=lambda e: e.update(companies=e["companies"][:-1]))
        self.assertEqual(self.code(), "PIN_COMPANIES_INCOMPLETE")

    def test_no_git_hash_refuses_instead_of_guessing(self):
        self.pin()
        with self.assertRaises(H.NamedRefusal) as cm:
            H.check_lock(self.tree, fake_git(fail_rev=True))
        self.assertEqual(cm.exception.code, "GIT_UNAVAILABLE")

    def test_without_a_pin_the_command_refuses_before_any_network_on_a_fixture_tree(self):
        for with_pin in (False, True):
            with FixtureTree(self, with_pin) as fx:
                if with_pin:                                   # закрепление есть, но таблица показателей в нём не та: замок отказывает до источника
                    exp = H.parse_pin(open(fx.pin_path, encoding="utf-8").read())
                    exp["table_sha256"] = "0" * 64
                    with open(fx.pin_path, "w", encoding="utf-8") as fh:
                        fh.write("```json\n%s\n```\n" % json.dumps(exp, ensure_ascii=False))
                with mock.patch("urllib.request.urlopen", side_effect=AssertionError("сеть")):
                    err = io.StringIO()
                    with redirect_stderr(err), tempfile.TemporaryDirectory() as d:
                        rc = H.main(["run", "--out", d])
                self.assertEqual(rc, 2, with_pin)
                self.assertIn("PIN_TABLE_MISMATCH" if with_pin else "PIN_MISSING", err.getvalue(), with_pin)

    def test_a_matching_pin_in_the_fixture_lets_the_lock_pass_and_only_a_synthetic_source_is_reachable(self):
        with FixtureTree(self, True) as fx:
            before = fx.listing()
            self.assertIn(os.path.basename(H.PIN_FILE), before)      # закрепление лежит в mailbox/ фикстуры
            pin, comp = H.check_lock(fx.root, fx.git)
            with open(fx.pin_path, encoding="utf-8") as fh:
                written = H.parse_pin(fh.read())["companies"]            # то, что записано в файле, а не то, из чего он собран
            self.assertEqual(comp, {c["ticker"]: c for c in written})
            self.assertEqual(len(comp), len(written))
            self.assertEqual(pin["commit"], "a" * 40)
            src = FakeSource()
            with mock.patch.object(H, "make_source", lambda a: src), tempfile.TemporaryDirectory() as d, redirect_stdout(io.StringIO()):
                rc = H.main(["run", "--out", d])
                self.assertEqual(rc, 0)                         # искусственные данные без отклонений: ровно 0 (4 -- «есть отклонения» -- здесь было бы ошибкой теста)
                self.assertTrue(os.path.isfile(os.path.join(d, "REPORT.md")))
                self.assertTrue(os.path.isfile(os.path.join(d, "result.json")))
            self.assertFalse(os.path.isfile(os.path.join(fx.root, "REPORT.md")))
            self.assertEqual(fx.listing(), before)                # результат ушёл в --out, mailbox/ фикстуры не изменён
            self.assertTrue(src.calls)                            # расчёт шёл через искусственный источник
            self.assertTrue({"sec_facts", "sec_subs", "tiingo_prices"} <= {k for k, _ in src.calls})

    def test_make_pin_prints_blank_fields_and_boundary_results_and_writes_nothing(self):
        with FixtureTree(self, False) as fx:
            before = fx.listing()
            text = H.make_pin(fake_git(), self.tree)
            self.assertEqual(fx.listing(), before)
        self.assertTrue(text.startswith("## ДЛЯ ОПЕРАТОРА"))
        pin = H.parse_pin(text)
        self.assertEqual([c["ticker"] for c in pin["companies"]], list(H.TICKERS))
        self.assertTrue(all(c["cik"] == "" and c["tiingo"] == "" and c["share_class"] == "" for c in pin["companies"]))
        self.assertEqual(len(pin["boundary_tests"]), len(TestBoundaryCases.EXPECT))
        self.assertIn("price_equals_valuation", text)
        with self.assertRaises(H.NamedRefusal) as cm:                 # незаполненное закрепление замок не пропускает
            with open(self.path, "w", encoding="utf-8") as fh:
                fh.write(text)
            H.check_lock(self.tree, fake_git())
        self.assertEqual(cm.exception.code, "PIN_COMPANIES_INCOMPLETE")

    def test_make_pin_refuses_on_a_dirty_tree(self):
        with self.assertRaises(H.NamedRefusal):
            H.make_pin(fake_git(dirty=" M tools/valuation_history.py"))


# ----------------------------------------------------------------------------- правило прошлой даты (п. 3.3)

class TestPastDateRule(unittest.TestCase):
    def test_a_report_filed_on_day_D_is_not_used_but_the_day_before_is(self):
        D = H.D1
        on_d = hfacts(filed_fn=lambda y: D if y == 2020 else "%d-02-20" % (y + 1))
        r = G.build_inputs("T", D, H.filter_facts(on_d, D), None, {}, "NASDAQ", addendum=NO_AD, addendum3=False, addendum2=NO_AD2)
        self.assertEqual(r["ends"][0], fy_end(2019))                       # 2020 подан в день D -- не используется
        before = hfacts(filed_fn=lambda y: "2021-12-30" if y == 2020 else "%d-02-20" % (y + 1))
        r = G.build_inputs("T", D, H.filter_facts(before, D), None, {}, "NASDAQ", addendum=NO_AD, addendum3=False, addendum2=NO_AD2)
        self.assertEqual(r["ends"][0], fy_end(2020))                       # на день раньше -- используется

    def test_a_later_restatement_is_not_used_the_value_from_the_earlier_document_stays(self):
        facts = hfacts()
        ni = facts["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]
        base = next(x for x in ni if x["end"] == fy_end(2020))
        ni.append(dict(base, val=999 * M, accn="0000000009-22-RESTATE", filed="2022-03-01"))       # пересчёт ПОСЛЕ D1
        ni.append(dict(base, val=7 * M, accn="0000000009-21-REVISED", filed="2021-06-01"))         # пересчёт ДО D1 -- берётся он
        I = G.build_inputs("T", H.D1, H.filter_facts(facts, H.D1), None, {}, "NASDAQ", addendum=NO_AD, addendum3=False, addendum2=NO_AD2)
        x = I["series"]["net_income"][0]
        self.assertEqual((x["value"], x["accn"]), (7 * M, "0000000009-21-REVISED"))
        I2 = G.build_inputs("T", H.D1, H.filter_facts(facts, "2021-06-01"), None, {}, "NASDAQ", addendum=NO_AD, addendum3=False, addendum2=NO_AD2)
        self.assertNotEqual(I2["series"]["net_income"][0]["accn"], "0000000009-21-REVISED")      # поданный В день D -- не берётся

    def test_the_filter_is_strictly_before_D_for_submissions_too(self):
        s = hsubs(extra=[("10-K", H.D1, "ON-D", fy_end(2020))])
        out = H.filter_submissions(s, H.D1)
        self.assertNotIn("ON-D", out["filings"]["recent"]["accessionNumber"])
        out2 = H.filter_submissions(s, "2022-01-01")
        self.assertIn("ON-D", out2["filings"]["recent"]["accessionNumber"])
        for k, v in out["filings"]["recent"].items():
            self.assertEqual(len(v), len(out["filings"]["recent"]["filingDate"]), k)

    def test_a_split_after_D_is_not_applied_and_a_split_on_D_is(self):
        b = book(splits={"2022-06-01": 4.0, "2021-12-31": 2.0})
        r = G.build_inputs("T", H.D1, None, None, H.book_rows(b, H.D1), "NASDAQ", addendum=NO_AD, addendum3=False, addendum2=NO_AD2)
        self.assertEqual([s["date"] for s in r["splits"]], ["2021-12-31"])
        rows = H.book_rows(b, H.D1)
        self.assertNotIn("2022-06-01", rows)

    def test_a_split_after_D_does_not_change_the_answer_a_split_before_D_does(self):
        facts, subs = hfacts(), hsubs()
        base = row_at(20.0, facts=facts, subs=subs)
        late = cell(bk=book({H.D1: 20.0}, splits={"2022-06-01": 4.0}), facts=facts, subs=subs)[0]
        self.assertEqual((late["value"], late["buy_price"]), (base["value"], base["buy_price"]))
        early = cell(bk=book({H.D1: 20.0}, splits={"2021-03-01": 2.0}), facts=facts, subs=subs)[0]   # после подачи FY2019, до D
        self.assertNotEqual(early["value"], base["value"])

    def test_the_price_is_the_unadjusted_close_of_day_D_never_the_previous_day(self):
        b = book({H.D1: 20.0})
        del b[H.D1]
        b["2021-12-30"] = {"close": 33.0, "adj": 33.0, "split": 1.0, "div": 0.0}
        r, I, _ = cell(bk=b)
        self.assertEqual(r["group"], "NO_DATA")
        self.assertTrue(any("нет цены закрытия на день D" in x["reason"] for x in r["reasons"]))
        self.assertTrue(G.is_ref(I["price"]))
        self.assertIsNone(r["price"])

    def test_facts_from_the_working_calculation_equal_the_tool_row(self):
        facts, subs = hfacts(), hsubs()
        r = row_at(20.0, facts=facts, subs=subs)
        I = G.build_inputs("TST", H.D1, H.filter_facts(facts, H.D1), H.filter_submissions(subs, H.D1), H.book_rows(book({H.D1: 20.0}), H.D1), "NASDAQ", addendum=NO_AD, addendum3=False, addendum2=NO_AD2)
        R = VAL.compute(I)
        self.assertEqual((r["value"], r["buy_price"], r["group"]), (R["steps"]["V"], R["steps"]["buy_price"], R["answer"]))
        self.assertEqual(r["engine"], R["engine"])

    def test_inputs_carry_form_start_accession_filed_tag_unit_and_period_end(self):
        r, I, _ = cell()
        x = I["series"]["net_income"][0]
        for k in ("accn", "form", "filed", "tag", "unit", "start", "end"):
            self.assertTrue(x.get(k), k)
        self.assertEqual((x["form"], x["start"]), ("10-K", "2020-01-01"))
        self.assertEqual(I["cash"]["end"], fy_end(2020))
        self.assertTrue(I["cash"]["components"])

    def test_a_year_filed_before_D_but_the_last_of_the_list_ends_after_D_is_ignored(self):
        I = G.build_inputs("T", H.D1, H.filter_facts(hfacts(), H.D1), None, {}, "NASDAQ", addendum=NO_AD, addendum3=False, addendum2=NO_AD2)
        self.assertNotIn(fy_end(2021), I["ends"])


# ----------------------------------------------------------------------------- группы п. 4.3

class TestGroups(unittest.TestCase):
    def test_buy_wait_dont_buy_follow_the_working_answer_at_the_exact_thresholds(self):
        base = row_at(1.0)
        V_, buy = base["value"], base["buy_price"]
        self.assertTrue(buy and V_ > buy)
        self.assertEqual(row_at(buy)["group"], "BUY")
        self.assertEqual(row_at(round(buy + 0.01, 2))["group"], "WAIT")
        self.assertEqual(row_at(V_)["group"], "WAIT")
        self.assertEqual(row_at(round(V_ + 0.01, 2))["group"], "DONT_BUY")

    def test_group_1_no_price_and_no_annual_report_each_with_its_reason_and_both_kept(self):
        r = cell(bk=book(dates=()))[0]
        self.assertEqual(r["group"], "NO_DATA")
        r = cell(facts={"facts": {"us-gaap": {}}}, subs=hsubs(years=[]))[0]
        self.assertEqual(r["group"], "NO_DATA")
        self.assertTrue(any("нет годового отчёта 10-K" in x["reason"] for x in r["reasons"]))
        r = cell(facts={"facts": {"us-gaap": {}}}, subs=hsubs(years=[]), bk=book(dates=()))[0]
        self.assertEqual({x["reason"] for x in r["reasons"] if x["group"] == "NO_DATA"},
                         {"в Tiingo нет цены закрытия на день D", "нет годового отчёта 10-K, поданного раньше D"})

    def test_group_1_wins_over_group_2_but_the_group_2_reason_is_still_saved(self):
        r = cell(subs=hsubs(sic="6021"), bk=book(dates=()))[0]
        self.assertEqual(r["group"], "NO_DATA")
        self.assertIn("OUT_OF_RULES", {x["group"] for x in r["reasons"]})

    def test_group_2_financial_company(self):
        r = row_at(20.0, subs=hsubs(sic="6021"))
        self.assertEqual(r["group"], "OUT_OF_RULES")
        self.assertIn("6021", r["reasons"][0]["reason"])

    def test_group_3_engine_b_even_when_nothing_else_is_computed(self):
        loss = hfacts(ni={y: -5 * M for y in range(2012, 2026)})
        r = row_at(20.0, facts=loss)
        self.assertEqual((r["group"], r["engine"]), ("ENGINE_B", "B"))
        self.assertIsNone(r["value"])
        self.assertIsNone(r["strict_answer"])           # строгая линейка -- только для групп 4 и 5

    def test_group_4_engine_a_applicable_but_stopped_with_the_reason_and_the_strict_ruler_still_computed(self):
        poor = hfacts(ocf={y: 1 * M for y in range(2012, 2026)})        # поток не подтверждает прибыль: денежная проверка п. 2.3
        r = row_at(20.0, facts=poor)
        self.assertEqual((r["group"], r["engine"]), ("NOT_COMPUTED", "A"))
        self.assertIn("не подтверждена деньгами", r["reasons"][-1]["reason"])
        self.assertIsNone(r["value"])
        self.assertIsNotNone(r["strict_answer"])            # п. 4.6: независимо от того, удался ли основной расчёт

    def test_group_4_engine_not_chosen_is_named(self):
        r = row_at(20.0, subs=hsubs(sic=None))
        self.assertEqual(r["group"], "NOT_COMPUTED")
        self.assertIn("движок не выбран", r["reasons"][0]["reason"])

    def test_the_group_order_is_the_written_one(self):
        self.assertEqual(H.GROUPS, ("NO_DATA", "OUT_OF_RULES", "ENGINE_B", "NOT_COMPUTED", "BUY", "WAIT", "DONT_BUY"))
        self.assertEqual([H.GROUP_RU[g] for g in H.GROUPS[:4]], ["Нет данных на дату", "Вне правил", "Движок Б", "Не рассчитано"])

    def test_a_code_error_is_an_attempt_with_the_error_and_not_a_silent_zero(self):
        with mock.patch.object(H.VAL, "compute", side_effect=RuntimeError("сломано")):
            r, I, att = cell()
        self.assertFalse(att["ok"])
        self.assertIn("RuntimeError", att["error"])
        self.assertEqual(r["group"], "NOT_COMPUTED")
        self.assertIn("ошибка расчёта", r["reasons"][0]["reason"])

    def test_a_source_failure_puts_the_company_into_group_1_with_the_failure_named(self):
        r = cell(facts=None, subs=None, errors=["sec_facts_1: HTTP 500"])[0]
        self.assertEqual(r["group"], "NO_DATA")
        self.assertIn("сбой источника: sec_facts_1: HTTP 500", r["reasons"][0]["reason"])


# ----------------------------------------------------------------------------- строгая линейка внутри строки

class TestStrictInRows(unittest.TestCase):
    def test_strict_value_is_the_working_ruler_and_the_answer_follows_the_rule(self):
        r = row_at(1.0)
        c = VAL._context(G.build_inputs("T", H.D1, H.filter_facts(hfacts(), H.D1), H.filter_submissions(hsubs(), H.D1), {}, "NASDAQ", addendum=NO_AD, addendum3=False, addendum2=NO_AD2))
        sr, _ = V.strict_ruler(c["eps"][:5], c["fcf_ps"][:5])
        self.assertEqual(r["strict_value"], sr)
        self.assertEqual(r["strict_buy_price"], V.valuation(sr, sr)[1])
        self.assertEqual(r["strict_answer"], "BUY")                       # цена 1,00 ниже строгой цены покупки
        self.assertEqual(row_at(r["strict_buy_price"])["strict_answer"], "BUY")
        self.assertEqual(row_at(round(r["strict_buy_price"] + 0.01, 2))["strict_answer"], "WAIT")
        self.assertEqual(row_at(round(r["strict_value"] + 0.01, 2))["strict_answer"], "DONT_BUY")

    def test_strict_undefined_when_five_years_are_not_available_and_is_not_dont_buy(self):
        r = row_at(1e6, facts=hfacts(first=2018))                        # лет мало: строгая оценка не определена
        if r["group"] in ("NOT_COMPUTED", "BUY", "WAIT", "DONT_BUY"):
            self.assertEqual(r["strict_answer"], "UNDEFINED")
            self.assertNotEqual(r["strict_answer"], "DONT_BUY")
            self.assertTrue(r["strict_reason"])


# ----------------------------------------------------------------------------- доходности пп. 4.4-4.5

class TestReturns(unittest.TestCase):
    def test_return_and_annualisation_use_adjclose_and_the_calendar_days_1795_and_1431(self):
        for D, n in ((H.D1, 1795), (H.D2, 1431)):
            b = book(adj={D: 10.0, H.END: 25.0})
            r, why = H.total_return(b, D, H.END)
            self.assertEqual((r, why), (1.5, None))
            self.assertAlmostEqual(H.annualize(r, n), 2.5 ** (365 / n) - 1, places=14)
        self.assertNotAlmostEqual(H.annualize(1.5, 1795), H.annualize(1.5, 1431), places=3)

    def test_the_return_is_not_the_unadjusted_close(self):
        b = book({H.D1: 10.0, H.END: 50.0}, adj={H.D1: 10.0, H.END: 20.0})
        self.assertEqual(H.total_return(b, H.D1, H.END)[0], 1.0)

    def test_no_adjclose_on_E_or_D_means_undefined_not_zero(self):
        b = book()
        b[H.END]["adj"] = None
        self.assertEqual(H.total_return(b, H.D1, H.END), (None, "нет adjClose на день E"))
        self.assertIsNone(H.annualize(None, 1795))
        b = book()
        b[H.D1]["adj"] = None
        self.assertEqual(H.total_return(b, H.D1, H.END)[0], None)
        self.assertEqual(H.total_return({}, H.D1, H.END)[0], None)

    def test_attach_returns_difference_is_in_percentage_points_and_group_is_unchanged(self):
        rows = [{"ticker": "AAA", "group": "BUY"}, {"ticker": "BBB", "group": "WAIT"}]
        books = {"AAA": book(adj={H.D1: 10.0, H.END: 20.0}), "BBB": book(), "VOO": book(adj={H.D1: 10.0, H.END: 15.0})}
        books["BBB"][H.END]["adj"] = None
        voo = H.attach_returns(rows, books, H.D1, H.END, "VOO")
        self.assertAlmostEqual(rows[0]["diff_pp"], (2 ** (365 / 1795) - 1.5 ** (365 / 1795)) * 100, places=10)
        self.assertEqual((rows[1]["R"], rows[1]["G"], rows[1]["diff_pp"], rows[1]["group"]), (None, None, None, "WAIT"))
        self.assertEqual(voo["days"], 1795)

    def test_missing_benchmark_is_a_named_refusal(self):
        with self.assertRaises(H.NamedRefusal) as cm:
            H.attach_returns([], {"VOO": {}}, H.D1, H.END, "VOO")
        self.assertEqual(cm.exception.code, "BENCHMARK_MISSING")

    def test_outperformed_is_strictly_greater_than_zero(self):
        self.assertTrue(H.outperformed(0.0000001))
        self.assertFalse(H.outperformed(0.0))
        self.assertFalse(H.outperformed(-0.1))


# ----------------------------------------------------------------------------- сводки раздела 5

def mk(ticker, group, diff=None, R=None, strict=None):
    return {"ticker": ticker, "group": group, "diff_pp": diff, "R": R if R is not None else (None if diff is None else 0.1), "strict_answer": strict}


class TestSummaries(unittest.TestCase):
    def test_equal_weight_set_averages_R_first_then_annualises_not_the_mean_of_annual_figures(self):
        items = [mk("A", "BUY", 1.0, R=1.0), mk("B", "BUY", 1.0, R=0.0), mk("C", "BUY", 1.0, R=0.5)]
        st = H.group_stats(items, 1795, 0.0)
        self.assertAlmostEqual(st["set_R"], 0.5)
        self.assertAlmostEqual(st["set_G"], 1.5 ** (365 / 1795) - 1, places=14)
        mean_of_annual = sum((1 + r) ** (365 / 1795) - 1 for r in (1.0, 0.0, 0.5)) / 3
        self.assertNotAlmostEqual(st["set_G"], mean_of_annual, places=4)
        self.assertAlmostEqual(st["set_diff_pp"], st["set_G"] * 100, places=10)

    def test_a_group_with_fewer_than_three_papers_prints_no_median_and_no_set(self):
        st = H.group_stats([mk("A", "BUY", 5.0), mk("B", "BUY", 2.0)], 1795, 0.0)
        self.assertEqual((st["median_diff_pp"], st["set_R"], st["set_G"], st["stats_printed"]), (None, None, None, False))
        self.assertEqual(st["tickers"], ["A", "B"])
        st3 = H.group_stats([mk("A", "BUY", 5.0), mk("B", "BUY", 2.0), mk("C", "BUY", -4.0)], 1795, 0.0)
        self.assertEqual((st3["median_diff_pp"], st3["stats_printed"], st3["defined"]), (2.0, True, 3))

    def test_papers_without_return_do_not_count_for_the_stats_but_stay_in_the_count(self):
        st = H.group_stats([mk("A", "BUY", 5.0), mk("B", "BUY", 2.0), mk("C", "BUY", None), mk("D", "BUY", 1.0)], 1795, 0.0)
        self.assertEqual((st["count"], st["defined"], st["outperformed"], st["lagged"]), (4, 3, 3, 0))

    def test_outperformed_and_lagged_split_at_exactly_zero(self):
        st = H.group_stats([mk("A", "WAIT", 0.0), mk("B", "WAIT", 0.5), mk("C", "WAIT", -0.5)], 1795, 0.0)
        self.assertEqual((st["outperformed"], st["lagged"]), (1, 2))

    def test_date_summary_counts_missed_names_and_the_two_rulers(self):
        rows = [mk("A", "DONT_BUY", 9.0, strict="BUY"), mk("B", "DONT_BUY", 3.0, strict="WAIT"), mk("C", "DONT_BUY", 7.0, strict="UNDEFINED"),
                mk("D", "DONT_BUY", 5.0, strict="DONT_BUY"), mk("E", "DONT_BUY", -1.0, strict="DONT_BUY"), mk("F", "BUY", -2.0, strict="BUY"),
                mk("G", "NO_DATA"), mk("H", "ENGINE_B")]
        rows[5]["strict_answer"] = "BUY"
        S = H.date_summary(rows, 1795, 0.0)
        self.assertEqual(S["counts"]["DONT_BUY"], 5)
        self.assertEqual(S["counts"]["NO_DATA"] + S["counts"]["ENGINE_B"], 2)
        self.assertEqual(S["missed"]["count"], 4)
        self.assertEqual([x["ticker"] for x in S["missed"]["top3"]], ["A", "C", "D"])
        self.assertEqual(S["strict_counts"]["UNDEFINED"], 1)
        self.assertEqual(S["rulers"]["strict"]["papers"], 3)       # A (BUY), F (BUY), B (WAIT)
        self.assertEqual(S["rulers"]["main"]["papers"], 1)
        self.assertEqual(S["rulers"]["more_buy_wait"], "strict")
        self.assertEqual(S["rulers"]["main"]["lagged"], 1)

    def test_strict_rows_are_only_for_groups_4_and_5(self):
        rows = [mk("A", "ENGINE_B", 1.0, strict="BUY"), mk("B", "NO_DATA", 1.0, strict="BUY")]
        S = H.date_summary(rows, 1795, 0.0)
        self.assertEqual(sum(S["strict_counts"].values()), 0)


# ----------------------------------------------------------------------------- состояния дат (п. 6.3) и вывод (п. 6.4)

def rows_nk(n, k, undefined=0, group="BUY"):
    """n бумаг «покупать»/«ждать»; k из них строго хуже -5,00; undefined без доходности (входят в n)."""
    out = [mk("F%d" % i, group, -5.01) for i in range(k)]
    out += [mk("U%d" % i, group) for i in range(undefined)]
    out += [mk("O%d" % i, "WAIT", 1.0) for i in range(n - k - undefined)]
    return out


class TestDateState(unittest.TestCase):
    def st(self, rows):
        return H.date_state(rows)["state"]

    def test_fail_needs_n_at_least_3_and_k_strictly_more_than_half(self):
        self.assertEqual(self.st(rows_nk(3, 2)), "FAIL")
        self.assertEqual(self.st(rows_nk(4, 3)), "FAIL")
        self.assertEqual(self.st(rows_nk(5, 3)), "FAIL")
        self.assertEqual(self.st(rows_nk(3, 1)), "NO_FAIL")

    def test_exactly_half_is_not_a_fail(self):
        self.assertEqual(self.st(rows_nk(4, 2)), "NO_FAIL")
        self.assertEqual(self.st(rows_nk(6, 3)), "NO_FAIL")

    def test_minus_5_00_exactly_is_not_worse_than_minus_5_00(self):
        rows = [mk("A", "BUY", -5.0), mk("B", "BUY", -5.0), mk("C", "WAIT", -5.0)]
        self.assertEqual(H.date_state(rows)["k"], 0)
        self.assertEqual(H.date_state(rows)["state"], "NO_FAIL")
        rows = [mk("A", "BUY", -5.0000001), mk("B", "BUY", -5.0000001), mk("C", "WAIT", -5.0)]
        self.assertEqual((H.date_state(rows)["k"], H.date_state(rows)["state"]), (2, "FAIL"))

    def test_fail_needs_three_papers_so_two_bad_ones_are_silence_not_fail(self):
        self.assertEqual(self.st(rows_nk(2, 2)), "SILENT")
        self.assertEqual(self.st(rows_nk(0, 0)), "SILENT")

    def test_incomplete_when_any_of_the_n_has_no_return_and_those_papers_stay_in_n(self):
        s = H.date_state(rows_nk(4, 0, undefined=1))
        self.assertEqual((s["state"], s["n"], s["undefined"]), ("INCOMPLETE", 4, 1))
        self.assertEqual(self.st(rows_nk(2, 0, undefined=1)), "INCOMPLETE")        # раньше «молчат»
        self.assertEqual(H.date_state(rows_nk(5, 3, undefined=1))["state"], "FAIL")   # раньше «неполна»

    def test_dont_buy_and_other_groups_are_not_in_n(self):
        rows = rows_nk(3, 0) + [mk("X", "DONT_BUY", -50.0), mk("Y", "NO_DATA", -50.0)]
        self.assertEqual(H.date_state(rows)["n"], 3)

    def test_each_of_the_four_states_is_reachable(self):
        got = {self.st(rows_nk(3, 3)), self.st(rows_nk(3, 0, undefined=1)), self.st(rows_nk(1, 0)), self.st(rows_nk(3, 0))}
        self.assertEqual(got, {"FAIL", "INCOMPLETE", "SILENT", "NO_FAIL"})


class TestOverall(unittest.TestCase):
    def test_every_combination_in_the_written_order(self):
        F, I, S, O = "FAIL", "INCOMPLETE", "SILENT", "NO_FAIL"
        c = H.overall_conclusion
        self.assertEqual(c([F, S]), H.OV_FAIL)
        self.assertEqual(c([O, F]), H.OV_FAIL)
        self.assertEqual(c([F, I]), H.OV_FAIL)
        self.assertEqual(c([I, S]), H.OV_INCOMPLETE)
        self.assertEqual(c([O, I]), H.OV_INCOMPLETE)
        self.assertEqual(c([S, S]), "на этом списке правила почти не дают сигналов; проверить их здесь нельзя")
        self.assertEqual(c([S, O]), "на одной дате провала не видно, на другой правила молчали")
        self.assertEqual(c([O, S]), "на одной дате провала не видно, на другой правила молчали")
        self.assertEqual(c([O, O]), "явного провала не видно")

    def test_the_report_says_fail_forbids_the_telegram_messages_and_incomplete_is_not_a_ground(self):
        self.assertIn("запрещено", H.TELEGRAM_RULE[H.OV_FAIL])
        self.assertIn("не служит основанием", H.TELEGRAM_RULE[H.OV_INCOMPLETE])


# ----------------------------------------------------------------------------- панель и исходы (раздел 7)

class TestOutcomes(unittest.TestCase):
    def test_profit_flag_branches(self):
        f = H.flag_positive
        self.assertEqual(f([1, 2, 3, 4, 5]), "да")
        self.assertEqual(f([1, 2, 0, 4, 5]), "нет")                 # ровно ноль -- «нет»
        self.assertEqual(f([1, -2, None, 4, 5]), "нет")             # «нет» сильнее «не определено»
        self.assertEqual(f([1, 2, None, 4, 5]), "не определено")
        self.assertEqual(f([None] * 5), "не определено")

    def test_margin_flag_boundary_exactly_minus_5_00_is_yes_and_a_hair_below_is_no(self):
        med = Fraction(30, 100)
        self.assertEqual(H.flag_margin([25 * M] * 5, [100 * M] * 5, med)[0], "да")
        self.assertEqual(H.flag_margin([25 * M - 1] * 5, [100 * M] * 5, med)[0], "нет")
        self.assertEqual(H.flag_margin([35 * M] * 5, [100 * M] * 5, med)[0], "да")
        v, d = H.flag_margin([25 * M] * 5, [100 * M] * 5, med)
        self.assertEqual(d, Fraction(-5))

    def test_margin_flag_needs_all_five_margins_and_the_2018_median(self):
        med = Fraction(30, 100)
        self.assertEqual(H.flag_margin([25 * M, None, 25 * M, 25 * M, 25 * M], [100 * M] * 5, med)[0], "не определено")
        self.assertEqual(H.flag_margin([25 * M] * 5, [100 * M] * 4 + [0], med)[0], "не определено")
        self.assertEqual(H.flag_margin([25 * M] * 5, [100 * M] * 5, None)[0], "не определено")
        self.assertEqual(H.flag_margin([25 * M] * 4, [100 * M] * 4, med)[0], "не определено")

    def test_margin_uses_the_median_of_five_years_not_the_mean(self):
        med = Fraction(30, 100)
        op = [1 * M, 1 * M, 30 * M, 30 * M, 30 * M]          # медиана 30 %, среднее 18,4 %
        self.assertEqual(H.flag_margin(op, [100 * M] * 5, med)[0], "да")

    def outc(self, **kw):
        return H.outcome_for("T", hfacts(**kw), Fraction(10, 100))

    def test_five_periods_in_the_window_give_the_three_flags(self):
        o = self.outc()
        self.assertEqual((o["periods"], o["profit"], o["no_op_loss"], o["margin_kept"]), (5, "да", "да", "да"))
        self.assertEqual(o["ends"], [fy_end(y) for y in (2023, 2022, 2021, 2020, 2019)])

    def test_a_loss_year_or_an_operating_loss_year_gives_no(self):
        ni = {y: (-1 * M if y == 2021 else 10 * M) for y in range(2012, 2026)}
        op = {y: (-1 * M if y == 2022 else 10 * M) for y in range(2012, 2026)}
        o = self.outc(ni=ni, op=op)
        self.assertEqual((o["profit"], o["no_op_loss"]), ("нет", "нет"))

    def test_fewer_than_five_periods_make_all_three_flags_not_defined_few_history(self):
        o = H.outcome_for("T", hfacts(first=2020), Fraction(10, 100))
        self.assertEqual(o["periods"], 4)
        for k in ("profit", "no_op_loss", "margin_kept"):
            self.assertEqual(o[k], "не определено: мало истории (периодов 2019–2023 найдено: %d из 5 нужных)" % o["periods"])
            self.assertLess(o["periods"], 5)

    def test_periods_outside_the_window_do_not_count(self):
        self.assertEqual(self.outc()["periods"], 5)
        self.assertEqual(H.outcome_for("T", hfacts(first=2012, last=2022), Fraction(1, 10))["periods"], 4)       # 2023 нет
        self.assertEqual(H.outcome_ends(hfacts(first=2018, last=2018)), [])

    def test_a_report_filed_on_E_or_later_is_not_used(self):
        late = lambda y: (H.END if y == 2023 else "%d-02-20" % (y + 1))
        o = H.outcome_for("T", hfacts(filed_fn=late), Fraction(1, 10))
        self.assertEqual(o["periods"], 4)

    def test_the_latest_version_of_a_value_filed_before_E_is_used(self):
        facts = hfacts()
        ni = facts["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]
        base = next(x for x in ni if x["end"] == fy_end(2021))
        ni.append(dict(base, val=-3 * M, accn="REVISED", filed="2023-05-01"))
        self.assertEqual(H.outcome_for("T", facts, Fraction(1, 10))["profit"], "нет")

    def test_no_facts_is_not_defined_with_the_reason(self):
        self.assertEqual(H.outcome_for("T", None, None)["profit"], "не определено: нет данных")


class TestPanel(unittest.TestCase):
    def panel(self, facts=None, subs=None):
        return H.panel_for("T", facts if facts is not None else hfacts(), subs if subs is not None else hsubs(), book(), "NASDAQ", [])[0]

    def test_the_panel_uses_only_reports_filed_before_the_panel_date(self):
        on = hfacts(filed_fn=lambda y: (H.PANEL_DATE if y == 2017 else "%d-02-20" % (y + 1)))
        self.assertEqual(self.panel(on)["reports"], 5)       # 2012..2016 -- 5 отчётов; 2017 подан в день даты -- нет
        self.assertEqual(self.panel()["reports"], 6)

    def test_k3_median_is_exact_and_consistent_with_the_panel_min_and_max(self):
        op = {y: v for y, v in zip(range(2012, 2026), [5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18])}
        op = {y: v * M for y, v in op.items()}
        p = self.panel(hfacts(op=op, rev={y: 100 * M for y in range(2012, 2026)}))
        self.assertEqual(p["margins_years"], 5)
        self.assertEqual(p["margin_median"], Fraction(8, 100))          # отчёты до 2018: ФГ 2013-2017, маржи 6..10 %, медиана 8 %
        self.assertEqual(p["panel"]["K3"]["years"], 5)

    def test_panel_not_defined_with_fewer_than_three_years(self):
        p = self.panel(hfacts(first=2017, last=2017), hsubs(years=[2017]))
        self.assertIsNone(p["margin_median"])
        self.assertIn("мало истории", p["panel"]["K1"]["why"])

    def test_no_reports_means_no_panel_with_the_reason(self):
        p = self.panel({"facts": {"us-gaap": {}}}, hsubs(years=[]))
        self.assertIsNone(p["panel"])
        self.assertIn("нет годовых отчётов", p["why"])


class TestLists(unittest.TestCase):
    def mkpanel(self, t, k1=0.2, reports=5):
        P = {"K1": {"median": k1}, "K2": {"median": 0.3}, "K3": {"min": 0.1}, "K4": {"value": 0.9}, "K5": {"text": "чистого долга нет"}, "K6": {"g5": 0.0},
             "warnings": []}
        return {"ticker": t, "reports": reports, "panel": P, "why": None}

    def mkout(self, periods=5, flags=("да", "да", "да")):
        return {"periods": periods, "profit": flags[0], "no_op_loss": flags[1], "margin_kept": flags[2]}

    def test_three_lists_per_indicator_and_the_companies_of_7_5_are_not_in_them(self):
        pan = [self.mkpanel("A", 0.1), self.mkpanel("B", 0.2), self.mkpanel("C", 0.3), self.mkpanel("D", 0.4), self.mkpanel("E", 0.5, reports=2),
               self.mkpanel("F", 0.6)]
        out = {"A": self.mkout(), "B": self.mkout(flags=("да", "нет", "да")), "C": self.mkout(flags=("да", "не определено", "да")),
               "D": self.mkout(periods=3), "E": self.mkout(), "F": self.mkout(flags=("не определено", "нет", "да"))}
        L = H.build_lists(pan, out)
        self.assertEqual(sorted(L["excluded_7_5"]), ["D", "E"])
        k1 = L["indicators"]["K1"]
        self.assertEqual([x["ticker"] for x in k1["all_yes"]], ["A"])
        self.assertEqual(sorted(x["ticker"] for x in k1["any_no"]), ["B", "F"])         # «нет» сильнее «не определено»
        self.assertEqual([x["ticker"] for x in k1["no_no_some_undefined"]], ["C"])
        for ind in L["indicators"].values():
            for lst in ("all_yes", "any_no", "no_no_some_undefined"):
                self.assertFalse({"D", "E"} & {x["ticker"] for x in ind[lst]})

    def test_a_company_whose_indicator_is_not_defined_is_listed_separately_with_the_reason(self):
        p = self.mkpanel("A")
        p["panel"]["K1"] = {"median": None, "why": "не определено: мало истории"}
        L = H.build_lists([p], {"A": self.mkout()})
        self.assertEqual(L["indicators"]["K1"]["indicator_undefined"], [{"ticker": "A", "why": "не определено: мало истории"}])
        self.assertEqual(L["indicators"]["K1"]["all_yes"], [])
        self.assertEqual(len(L["indicators"]["K2"]["all_yes"]), 1)

    def test_no_averages_are_computed(self):
        L = H.build_lists([self.mkpanel("A")], {"A": self.mkout()})
        self.assertNotIn("mean", json.dumps(L))


# ----------------------------------------------------------------------------- полный прогон на искусственных данных

class FakeSource:
    def __init__(self, fail=()):
        self.fail, self.calls = set(fail), []

    def fetch(self, kind, key):
        self.calls.append((kind, key))
        name = "%s_%s" % (kind, key)
        if name in self.fail:
            return H.Fetched(name, "fake://" + name, None, "HTTP 500")
        if kind == "sec_facts":
            raw = json.dumps(hfacts()).encode()
        elif kind == "sec_subs":
            raw = json.dumps(hsubs()).encode()
        elif kind == "tiingo_prices":
            adj = {H.D1: 10.0, H.D2: 10.0, H.END: 20.0} if key != "VOO" else {H.D1: 10.0, H.D2: 10.0, H.END: 15.0}
            raw = json.dumps([{"date": d + "T00:00:00+00:00", "close": 1.0, "adjClose": adj.get(d, 20.0), "splitFactor": 1.0, "divCash": 0.0}
                              for d in (H.PANEL_DATE, H.D1, H.D2, H.END)]).encode()
        elif kind == "tiingo_meta":
            raw = json.dumps({"exchangeCode": "NASDAQ"}).encode()
        else:
            raw = b"{}"
        return H.Fetched(name, "fake://" + name, raw)


class TestFullRun(unittest.TestCase):
    def run_all(self, fail=()):
        src = FakeSource(fail)
        res, fetched = H.run_check(src, {c["ticker"]: c for c in COMPANIES})
        return res, fetched, src

    def test_every_date_table_has_all_34_rows_including_the_companies_without_data(self):
        res, fetched, _ = self.run_all(fail=["sec_facts_1000", "tiingo_prices_ADBE"])
        for D in (H.D1, H.D2):
            self.assertEqual([r["ticker"] for r in res["dates"][D]["rows"]], list(H.TICKERS))
        text = H.render_report({k: v for k, v in res.items() if k != "_inputs"}, {"commit": "x", "fetch_count": len(fetched)})
        for D in (H.D1, H.D2):
            part = text.split("## Дата %s" % D)[1].split("### Сводка")[0]
            self.assertEqual(sum(1 for line in part.splitlines() if re.match(r"\| [A-Z]+ \|", line)), 34)
        adbe = res["dates"][H.D1]["rows"][0]
        self.assertEqual(adbe["group"], "NO_DATA")
        self.assertTrue(any("сбой источника" in x["reason"] for x in adbe["reasons"]))
        self.assertTrue(any("sec_facts_1000" in d for d in res["deviations"]))
        self.assertIn("## Отклонения", text)

    def test_the_report_starts_with_the_operator_block_then_the_conclusion_then_tables_then_commands(self):
        res, fetched, _ = self.run_all()
        text = H.render_report({k: v for k, v in res.items() if k != "_inputs"}, {"commit": "x"})
        self.assertTrue(text.startswith("## ДЛЯ ОПЕРАТОРА"))
        order = [text.index(s) for s in ("## Вывод", "### Таблица всех", "## Команды", "## Отклонения")]
        self.assertEqual(order, sorted(order))
        self.assertIn(res["overall"][:1].upper() + res["overall"][1:], text)
        self.assertIn("не является подтверждением доходности", text)
        self.assertIn("Предположения о порогах (п. 7.4) — получено после просмотра данных", text)

    def test_conclusion_and_states_follow_the_rows_all_buy_in_the_synthetic_market(self):
        res, _, _ = self.run_all()
        for D in (H.D1, H.D2):
            self.assertEqual(res["dates"][D]["state"]["n"], 34)           # цена 1,00 ниже цены покупки: все получают «покупать»/«ждать»
        self.assertIn(res["overall"], (H.OV_OK, H.OV_FAIL, H.OV_INCOMPLETE))

    def test_every_attempt_is_listed_including_the_failed_ones(self):
        res, _, _ = self.run_all()
        self.assertEqual(len(res["attempts"]), 34 * 3)                  # 2 даты + панель
        with mock.patch.object(H.VAL, "compute", side_effect=RuntimeError("x")):
            res2, _, _ = self.run_all()
        self.assertEqual(sum(1 for a in res2["attempts"] if not a["ok"]), 34 * 3)
        self.assertEqual(len(res2["deviations"]), 34 * 3)

    def test_raw_answers_are_stored_with_checksums_and_run_info_lists_every_fetch(self):
        res, fetched, src = self.run_all(fail=["tiingo_meta_MA"])
        with tempfile.TemporaryDirectory() as d:
            H.write_run(d, res, fetched, {"commit": "c"})
            info = json.load(open(os.path.join(d, "run_info.json"), encoding="utf-8"))
            self.assertEqual(len(info["fetched"]), len(src.calls))
            ok = [f for f in info["fetched"] if f["sha256"]]
            self.assertTrue(ok)
            for f in ok:
                raw = open(os.path.join(d, "raw", f["name"] + ".json"), "rb").read()
                self.assertEqual(H._sha(raw), f["sha256"])
            self.assertTrue(any(f["error"] for f in info["fetched"]))
            self.assertTrue(os.path.isfile(os.path.join(d, "inputs", "ADBE_%s.json" % H.D1)))
            self.assertTrue(os.path.isfile(os.path.join(d, "REPORT.md")))
            self.assertTrue(json.load(open(os.path.join(d, "result.json"), encoding="utf-8"))["dates"])

    def test_live_source_refuses_without_the_sec_user_agent_and_never_logs_the_token(self):
        with self.assertRaises(H.NamedRefusal) as cm:
            H.LiveSource(sec_ua="", token="t")
        self.assertEqual(cm.exception.code, "NO_SEC_USER_AGENT")
        with self.assertRaises(H.NamedRefusal) as cm:
            H.LiveSource(sec_ua="x y@z.org", token="")
        self.assertEqual(cm.exception.code, "NO_TIINGO_TOKEN")
        s = H.LiveSource(sec_ua="x y@z.org", token="SECRETTOKEN", pause=0)
        with mock.patch("urllib.request.urlopen", side_effect=OSError("boom SECRETTOKEN")), mock.patch("time.sleep"):
            f = s.fetch("tiingo_prices", "ZZZ")
        self.assertNotIn("SECRETTOKEN", f.url + (f.error or ""))
        self.assertIsNone(f.data)


class TestSubmissionMerge(unittest.TestCase):
    def test_older_pages_are_merged_into_the_recent_list(self):
        main = hsubs(years=[2024])
        page = {"form": ["10-K"], "filingDate": ["2015-02-20"], "accessionNumber": ["OLD"], "reportDate": ["2014-12-31"]}
        m = H.merge_submission_pages(main, [page, None])
        self.assertIn("OLD", m["filings"]["recent"]["accessionNumber"])
        self.assertEqual(len(m["filings"]["recent"]["form"]), 2)
        self.assertEqual(len(main["filings"]["recent"]["form"]), 1)       # исходный ответ не меняется


# ----------------------------------------------------------------------------- доработка по аудиту (пп. 1-7 задания архитектора)

def subs_page_source(page_rows):
    """Основной ответ SEC о компании без документов + одна дополнительная страница подач (старые документы)."""
    class Src(FakeSource):
        def fetch(self, kind, key):
            if kind == "sec_subs":
                m = hsubs(years=[])
                m["filings"]["files"] = [{"name": "CIK0000001000-submissions-001.json"}]
                return H.Fetched("sec_subs_%s" % key, "fake://subs", json.dumps(m).encode())
            if kind == "sec_subs_page":
                return H.Fetched("sec_subs_page_%s" % key, "fake://page", json.dumps(page_rows).encode())
            return super().fetch(kind, key)
    return Src()


class TestUnknownAnnualReportIsARefusal(unittest.TestCase):
    def test_a_filings_list_that_cannot_be_read_is_group_1_with_the_named_reason_and_not_derived_from_the_data(self):
        r, _, att = cell(subs={"sic": "7372"})                                    # данные SEC есть, списка подач нет, сбоя источника не объявлено
        self.assertTrue(att["ok"])
        self.assertEqual(r["group"], "NO_DATA")
        self.assertEqual([x["reason"] for x in r["reasons"]], [H.NO_10K_UNKNOWN])
        self.assertTrue(r["has_10k_unknown"])
        self.assertIsNone(r["value"])
        self.assertIsNone(r["strict_answer"])

    def test_a_known_absence_keeps_its_own_reason_and_is_not_marked_unknown(self):
        r = cell(subs=hsubs(years=[]))[0]
        self.assertFalse(r["has_10k_unknown"])
        self.assertEqual([x["reason"] for x in r["reasons"]], ["нет годового отчёта 10-K, поданного раньше D"])

    def test_the_unknown_report_is_listed_in_the_deviations(self):
        src = FakeSource(fail=["sec_subs_1000"])
        res, _ = H.run_check(src, {c["ticker"]: c for c in COMPANIES})
        text = [d for d in res["deviations"] if H.NO_10K_UNKNOWN in d]
        self.assertEqual(len(text), 2)                                  # ADBE на обе даты
        self.assertTrue(all(d.startswith("ADBE на ") for d in text))


def undated_facts():
    f = hfacts()
    f["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"] += [
        {"end": "2030-12-31", "start": "2030-01-01", "val": 999 * M, "accn": "X-%d" % i, "fy": 2030, "fp": "FY", "form": "10-K"} for i in range(3)]
    return f


class UndatedSource(FakeSource):
    def fetch(self, kind, key):
        if kind == "sec_facts":
            return H.Fetched("sec_facts_%s" % key, "fake://f", json.dumps(undated_facts()).encode())
        if kind == "sec_subs":
            s = hsubs()
            for k in s["filings"]["recent"]:
                s["filings"]["recent"][k].append("")
            return H.Fetched("sec_subs_%s" % key, "fake://s", json.dumps(s).encode())
        return super().fetch(kind, key)


class TestUndatedRecords(unittest.TestCase):
    def test_records_without_a_filing_date_are_not_used_but_are_counted(self):
        base = cell()[0]
        r = cell(facts=undated_facts())[0]
        self.assertEqual(r["undated"], {"facts": 3, "subs": 0})
        self.assertEqual((r["group"], r["value"], r["price"]), (base["group"], base["value"], base["price"]))     # в расчёт не попали
        self.assertEqual(base["undated"], {"facts": 0, "subs": 0})
        self.assertFalse(any("без даты подачи" in n for n in base["notes"]))
        self.assertTrue(any("без даты подачи" in n and "показателей SEC 3" in n for n in r["notes"]))

    def test_undated_documents_of_the_filings_list_are_counted_too(self):
        s = hsubs()
        for k in s["filings"]["recent"]:
            s["filings"]["recent"][k].append("")
        self.assertEqual(H.count_undated(hfacts(), s), {"facts": 0, "subs": 1})
        self.assertEqual(H.count_undated(None, None), {"facts": 0, "subs": 0})

    def test_the_count_is_in_the_reasons_column_and_in_the_deviations_for_every_company(self):
        res, fetched = H.run_check(UndatedSource(), {c["ticker"]: c for c in COMPANIES})
        dev = [d for d in res["deviations"] if "записей без даты подачи" in d]
        self.assertEqual(len(dev), 34)                                  # по компании, не по датам
        self.assertIn("показателей SEC 3, документов в списке подач 1", dev[0])
        text = H.render_report({k: v for k, v in res.items() if k != "_inputs"}, {"commit": "x"})
        self.assertIn("записей без даты подачи не использовано: показателей SEC 3", text.split("### Сводка")[0])


class TestSicBasis(unittest.TestCase):
    def test_a_row_where_sic_chose_the_group_or_the_engine_says_the_sic_is_as_of_the_fetch_day(self):
        for r in (row_at(20.0), row_at(20.0, subs=hsubs(sic="6021")), row_at(20.0, facts=hfacts(ni={y: -5 * M for y in range(2012, 2026)}))):
            self.assertEqual(r["sic_basis"], H.SIC_BASIS)
            self.assertIn(H.SIC_BASIS, r["notes"])
            self.assertEqual(H.SIC_BASIS, "код SIC — на день выгрузки, истории кода у SEC нет")

    def test_a_row_without_a_known_sic_makes_no_such_claim(self):
        r = row_at(20.0, subs=hsubs(sic=None))
        self.assertIsNone(r["sic_basis"])
        self.assertNotIn(H.SIC_BASIS, r["notes"])

    def test_the_basis_is_in_the_report_header_the_json_and_the_table_rows(self):
        res, _ = H.run_check(FakeSource(), {c["ticker"]: c for c in COMPANIES})
        self.assertEqual(res["basis"]["sic"], H.SIC_BASIS)
        self.assertEqual(res["basis"]["exchange"], H.EXCHANGE_BASIS)
        text = H.render_report({k: v for k, v in res.items() if k != "_inputs"}, {"commit": "x"})
        head = text.split("## Вывод")[0]
        self.assertIn(H.SIC_BASIS, head)
        self.assertIn(H.EXCHANGE_BASIS, head)
        self.assertIn(H.SIC_BASIS, text.split("### Сводка")[0].split("| ADBE |")[1].splitlines()[0])


class TestCalcErrorIsNotASubstantiveNotComputed(unittest.TestCase):
    def test_a_code_error_row_is_flagged_and_a_content_refusal_row_is_not(self):
        with mock.patch.object(H.VAL, "compute", side_effect=RuntimeError("сломано")):
            r = cell()[0]
        self.assertEqual((r["group"], r["calc_error"]), ("NOT_COMPUTED", True))
        poor = row_at(20.0, facts=hfacts(ocf={y: 1 * M for y in range(2012, 2026)}))
        self.assertEqual((poor["group"], poor["calc_error"]), ("NOT_COMPUTED", False))

    def test_the_summary_counts_calc_errors_in_their_own_column(self):
        rows = [dict(mk("A", "NOT_COMPUTED"), calc_error=True), dict(mk("B", "NOT_COMPUTED"), calc_error=False), mk("C", "BUY")]
        S = H.date_summary(rows, 1795, 0.1)
        self.assertEqual((S["counts"]["NOT_COMPUTED"], S["calc_errors"]), (2, 1))

    def test_the_conclusion_is_marked_provisional_before_it_when_any_calculation_failed(self):
        with mock.patch.object(H.VAL, "compute", side_effect=RuntimeError("x")):
            res, _ = H.run_check(FakeSource(), {c["ticker"]: c for c in COMPANIES})
        self.assertTrue(res["provisional"])
        self.assertEqual(res["calc_errors"], 34 * 3)
        text = H.render_report({k: v for k, v in res.items() if k != "_inputs"}, {"commit": "x"})
        self.assertIn(H.PROVISIONAL, text)
        self.assertLess(text.index(H.PROVISIONAL), text.index(H.NOT_CONFIRMATION))
        self.assertIn("[ошибка расчёта]", text)
        self.assertIn("из них ошибка расчёта: 34", text)
        clean, _ = H.run_check(FakeSource(), {c["ticker"]: c for c in COMPANIES})
        self.assertFalse(clean["provisional"])
        self.assertNotIn(H.PROVISIONAL, H.render_report({k: v for k, v in clean.items() if k != "_inputs"}, {"commit": "x"}))


class TestAdditionalSubmissionPages(unittest.TestCase):
    PAGE = {"form": ["10-K", "10-K"], "filingDate": ["2021-02-20", "2021-12-31"], "accessionNumber": ["A-2021", "B-ON-D"],
            "reportDate": ["2020-12-31", "2021-09-30"]}

    def test_records_from_additional_pages_pass_the_same_strictly_before_D_filter(self):
        c = H.load_company(subs_page_source(self.PAGE), "1000", "ADBE")
        self.assertEqual(len(c["subs"]["filings"]["recent"]["form"]), 2)               # страница вошла в список
        r, _, att = H.compute_cell("TST", H.D1, hfacts(), c["subs"], book(), "NASDAQ", [])
        self.assertTrue(att["ok"])
        self.assertEqual(r["latest_report"]["accn"], "A-2021")                          # поданное в день D не используется
        r2 = H.compute_cell("TST", "2022-01-03", hfacts(), c["subs"], book(dates=("2022-01-03",)), "NASDAQ", [])[0]
        self.assertEqual(r2["latest_report"]["accn"], "B-ON-D")                         # на следующий день -- используется


class TestNetworkAndRealTreeGuards(unittest.TestCase):
    """Сторожа модуля (setUpModule) -- это свойство «тесты не ходят в сеть и не считают по списку на настоящем дереве»; каждый проверяется отдельно."""

    def test_urlopen_is_closed_for_the_whole_module(self):
        with self.assertRaises(AssertionError) as cm:
            urllib.request.urlopen("https://example.invalid/")
        self.assertIn("живой/сохранённый источник", str(cm.exception))

    def test_a_socket_connection_is_closed_for_the_whole_module(self):
        s = socket.socket()
        self.addCleanup(s.close)
        with self.assertRaises(AssertionError) as cm:
            s.connect(("127.0.0.1", 9))
        self.assertIn("socket.connect", str(cm.exception))

    def test_a_run_on_the_real_tree_cannot_create_a_source_even_if_the_lock_passed(self):
        self.assertEqual(os.path.realpath(H.ROOT), os.path.realpath(_REAL_ROOT))           # здесь дерево настоящее, фикстуры нет
        with mock.patch.object(H, "check_lock", lambda *a, **k: (None, {c["ticker"]: c for c in COMPANIES})), \
                mock.patch.object(H, "git_runner", lambda root=None: fake_git()), tempfile.TemporaryDirectory() as d, \
                mock.patch.object(H, "LiveSource", side_effect=AssertionError("создан LiveSource")):      # если сторож снят -- быстрый отказ, а не повторы с паузами
            with self.assertRaises(AssertionError) as cm:
                H.main(["run", "--out", d])
            self.assertEqual(os.listdir(d), [])                                    # до источника не дошло: ничего не записано
        self.assertIn("на настоящем дереве запрещён", str(cm.exception))


class TestLockCannotBeBypassedByThePrerun(unittest.TestCase):
    def test_run_refuses_the_tickers_option_and_still_needs_the_pin(self):
        for with_pin in (False, True):
            with FixtureTree(self, with_pin), mock.patch.object(H, "make_source", lambda a: FakeSource()):
                with tempfile.TemporaryDirectory() as d, redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        H.main(["run", "--out", d, "--tickers", "ZZZA"])
                self.assertEqual(cm.exception.code, 2, with_pin)
        with FixtureTree(self, False), mock.patch("urllib.request.urlopen", side_effect=AssertionError("сеть")), redirect_stderr(io.StringIO()) as err, \
                tempfile.TemporaryDirectory() as d:
            self.assertEqual(H.main(["run", "--out", d]), 2)
        self.assertIn("PIN_MISSING", err.getvalue())


class ProbeSource(FakeSource):
    def fetch(self, kind, key):
        if kind == "sec_tickers":
            self.calls.append((kind, key))
            return H.Fetched("sec_tickers", "fake://t", json.dumps({"0": {"cik_str": 7001, "ticker": "ZZZA"}, "1": {"cik_str": 7002, "ticker": "ZZZB"}}).encode())
        return super().fetch(kind, key)


class TestProbeOutsideTheList(unittest.TestCase):
    def test_a_ticker_from_the_watchlist_refuses_before_any_network(self):
        for t in ("ADBE", "msft", "VOO", "ZZZA,ADBE"):
            with mock.patch.dict(os.environ, {}, clear=True), mock.patch("urllib.request.urlopen", side_effect=AssertionError("сеть")), \
                    redirect_stderr(io.StringIO()) as err, tempfile.TemporaryDirectory() as d:
                self.assertEqual(H.main(["selftest", "--tickers", t, "--out", d]), 2, t)
            self.assertIn("SELFTEST_IN_WATCHLIST", err.getvalue(), t)
            self.assertNotIn("NO_SEC_USER_AGENT", err.getvalue(), t)

    def test_eat_is_in_the_watchlist_file_only_and_the_probe_refuses_it_as_a_list_company(self):
        # EAT не в TICKERS порядка проверки: отказать ему может только чтение config/watchlist.csv (заявка #795).
        self.assertNotIn("EAT", H.TICKERS)
        self.assertIn("EAT", H.read_watchlist())
        for t in ("EAT", "eat", "ZZZA,EAT"):
            with self.assertRaises(H.NamedRefusal, msg=t) as cm:
                H.check_probe_tickers(t.split(","))
            self.assertEqual(cm.exception.code, "SELFTEST_IN_WATCHLIST", t)
            self.assertIn("EAT", str(cm.exception))
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("urllib.request.urlopen", side_effect=AssertionError("сеть")), \
                redirect_stderr(io.StringIO()) as err, tempfile.TemporaryDirectory() as d:
            self.assertEqual(H.main(["selftest", "--tickers", "EAT", "--out", d]), 2)
        self.assertIn("SELFTEST_IN_WATCHLIST", err.getvalue())

    def test_with_an_empty_environment_a_ticker_outside_the_list_reaches_the_env_check(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("urllib.request.urlopen", side_effect=AssertionError("сеть")), \
                redirect_stderr(io.StringIO()) as err, tempfile.TemporaryDirectory() as d:
            self.assertEqual(H.main(["selftest", "--tickers", "ZZZA", "--out", d]), 2)
        self.assertIn("NO_SEC_USER_AGENT", err.getvalue())

    def test_the_watchlist_is_read_from_the_file_and_an_unreadable_one_refuses(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "config"))
            with self.assertRaises(H.NamedRefusal) as cm:
                H.check_probe_tickers(["QQQQ"], root)
            self.assertEqual(cm.exception.code, "WATCHLIST_MISSING")
            with open(os.path.join(root, "config", "watchlist.csv"), "w") as fh:
                fh.write("ticker,role\nQQQQ,watch\n")
            with self.assertRaises(H.NamedRefusal) as cm:
                H.check_probe_tickers(["qqqq"], root)
            self.assertEqual(cm.exception.code, "SELFTEST_IN_WATCHLIST")
            self.assertEqual(H.check_probe_tickers(["ZZZA"], root), ["ZZZA"])

    def test_the_probe_needs_tickers_without_repeats(self):
        for bad in ([], [""], ["ZZZA", "zzza"]):
            with self.assertRaises(H.NamedRefusal):
                H.check_probe_tickers(bad)

    def test_results_are_never_written_into_the_mailbox(self):
        with tempfile.TemporaryDirectory() as root:                  # временный корень: проба не должна писать в настоящий mailbox/
            os.makedirs(os.path.join(root, "mailbox"))
            os.makedirs(os.path.join(root, "config"))
            with open(os.path.join(root, "config", "watchlist.csv"), "w") as fh:
                fh.write("ticker\nQQQQ\n")
            for out in (os.path.join(root, "mailbox"), os.path.join(root, "mailbox", "probe_x")):
                with self.assertRaises(H.NamedRefusal) as cm:
                    H.selftest(ProbeSource(), ["ZZZA"], out, root)
                self.assertEqual(cm.exception.code, "SELFTEST_OUT_IN_MAILBOX")
                self.assertFalse(os.path.exists(os.path.join(root, "mailbox", "probe_x")))
                self.assertEqual(os.listdir(os.path.join(root, "mailbox")), [])

    def test_the_full_path_runs_without_a_pin_and_the_report_starts_with_the_probe_line(self):
        for with_pin in (False, True):                         # проба не зависит от закрепления: ни его отсутствие, ни наличие ничего не меняет
            with FixtureTree(self, with_pin) as fx:
                before = fx.listing()
                with tempfile.TemporaryDirectory() as d:
                    src = ProbeSource()
                    res = H.selftest(src, ["ZZZA", "zzzb"], d, fx.root)
                    with open(os.path.join(d, "REPORT.md"), encoding="utf-8") as fh:
                        first = fh.read().splitlines()[0]
                    self.assertTrue(os.path.isfile(os.path.join(d, "result.json")))
                self.assertEqual(first, "# REPORT — проба формата на компаниях вне списка (редакция 4)")     # решение архитектора #760 п. 7: без баннера и без блока оператора
                self.assertEqual([r["ticker"] for r in res["dates"][H.D1]["rows"]], ["ZZZA", "ZZZB"])
                self.assertTrue(any(k == "sec_facts" and v == "7001" for k, v in src.calls))
                self.assertEqual(fx.listing(), before, with_pin)          # в mailbox/ фикстуры проба не пишет
                self.assertNotIn(first, H.render_report({k: v for k, v in res.items() if k != "_inputs"}, {"commit": "x"}).splitlines()[0])      # у настоящего отчёта первая строка другая

    def test_a_ticker_unknown_to_sec_is_a_named_refusal_not_a_guess(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(H.NamedRefusal) as cm:
            H.selftest(ProbeSource(), ["ZZZA", "NOPE"], d, REPO)
        self.assertEqual(cm.exception.code, "SELFTEST_NO_CIK")
        self.assertIn("NOPE", cm.exception.reason)


class TestDirtyTreeAnywhere(unittest.TestCase):
    def code(self, dirty, out_dir=None):
        try:
            H.check_tree_clean(fake_git(dirty=dirty), out_dir)
        except H.NamedRefusal as e:
            return e.code
        return None

    def test_any_change_outside_mailbox_journal_reports_refuses(self):
        for ln in (" M tools/valuation.py", "?? .github/workflows/run.yml", " M CONSILIUM_REPO_v4_2_99/run_tests.py", "?? README.md",
                   " M config/watchlist.csv", "A  mailbox_x/a.md", "?? Reports_old/a.md", "M tools/x.py"):
            self.assertEqual(self.code(ln), "PIN_TREE_DIRTY", ln)

    def test_changes_in_the_allowed_folders_and_the_run_output_do_not_refuse(self):
        self.assertIsNone(self.code(" M mailbox/a.md\n?? journal/x.log\n?? Reports/floor1/r.md"))
        out = os.path.join(H.ROOT, "runs_out")
        self.assertIsNone(self.code("?? runs_out/result.json", out))
        self.assertEqual(self.code("?? runs_outx/result.json", out), "PIN_TREE_DIRTY")

    def test_untracked_files_are_listed_individually(self):
        seen = []
        H.check_tree_clean(lambda a: seen.append(a) or (0, ""))
        self.assertIn("--untracked-files=all", seen[0])

    def test_a_failing_git_status_refuses_and_does_not_pass(self):
        with self.assertRaises(H.NamedRefusal) as cm:
            H.check_tree_clean(lambda a: (1, ""))
        self.assertEqual(cm.exception.code, "PIN_TREE_DIRTY")

    def test_a_dirty_workflow_file_is_refused(self):
        with self.assertRaises(H.NamedRefusal) as cm:
            H.check_tree_clean(fake_git(dirty="?? .github/workflows/x.yml"))
        self.assertEqual(cm.exception.code, "PIN_TREE_DIRTY")


class TestMissingSplitFactorIsARefusal(unittest.TestCase):
    def test_parse_prices_keeps_a_missing_split_factor_unknown_and_does_not_read_divcash(self):
        b = H.parse_prices([{"date": "2021-12-30T00:00:00+00:00", "close": 5.0, "adjClose": 5.0},
                            {"date": "2021-12-29T00:00:00+00:00", "close": 5.0, "adjClose": 5.0, "splitFactor": 2.0, "divCash": "не число"}])
        self.assertIsNone(b["2021-12-30"]["split"])
        self.assertEqual(b["2021-12-29"]["split"], 2.0)
        self.assertNotIn("div", b["2021-12-30"])

    def test_a_security_with_a_missing_split_factor_before_D_is_group_1_with_the_reason_and_a_deviation(self):
        bk = book()
        bk["2021-12-20"] = {"close": 20.0, "adj": 20.0, "split": None}
        r, I, att = cell(bk=bk)
        self.assertTrue(att["ok"])
        self.assertEqual(I["price"]["refused"], "SPLIT_UNKNOWN")          # вход цены -- именованный отказ, не «нет цены»
        self.assertEqual(r["group"], "NO_DATA")
        self.assertEqual(r["split_unknown"], 1)
        self.assertIn(H.SPLIT_UNKNOWN % 1, [x["reason"] for x in r["reasons"]])
        self.assertIsNone(r["price"])
        self.assertIsNone(r["strict_answer"])
        data = {"facts": hfacts(), "subs": hsubs(), "book": bk, "exchange": "NASDAQ", "errors": []}
        res = H.assemble({t: data for t in ("TST",)}, {"TST": bk, H.BENCH: book()}, (), ["TST"])
        self.assertTrue(any("splitFactor" in d and "TST" in d for d in res["deviations"]))

    def test_a_missing_split_factor_after_D_does_not_touch_the_cell(self):
        bk = book()
        bk[H.END] = {"close": 20.0, "adj": 20.0, "split": None}
        r = cell(bk=bk)[0]
        self.assertEqual(r["split_unknown"], 0)
        self.assertNotIn(H.SPLIT_UNKNOWN % 1, [x["reason"] for x in r["reasons"]])

    def test_the_panel_does_not_use_prices_with_unknown_splits(self):
        bk = book()
        bk[H.PANEL_DATE] = {"close": 20.0, "adj": 20.0, "split": None}
        seen = []
        orig = H.G.build_inputs
        with mock.patch.object(H.G, "build_inputs", side_effect=lambda t, d, f, s, rows, ex: seen.append((d, rows)) or orig(t, d, f, s, rows, ex)):
            H.panel_for("TST", hfacts(), hsubs(), bk, "NASDAQ", [])
        self.assertEqual([rows for d, rows in seen if d == H.PANEL_DATE], [{}])


if __name__ == "__main__":
    unittest.main()


# ----------------------------------------------------------------------------- доработка: сначала сохранить, потом считать; исходы; массивы; замок; точные пороги

def raw_files_ok(test, d, expected_min):
    man = json.load(open(os.path.join(d, "fetch_manifest.json"), encoding="utf-8"))
    ok = [f for f in man["fetched"] if f["sha256"]]
    test.assertGreaterEqual(len(ok), expected_min)
    for f in ok:
        with open(os.path.join(d, "raw", f["name"] + ".json"), "rb") as fh:
            test.assertEqual(H._sha(fh.read()), f["sha256"])
    test.assertTrue(all(f["fetched_at"] for f in man["fetched"]))


class TestSaveBeforeCalculating(unittest.TestCase):
    def test_an_exception_in_the_calculation_leaves_the_raw_answers_on_disk(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(H, "assemble", side_effect=RuntimeError("сбой расчёта")):
            with self.assertRaises(RuntimeError):
                H.run_check(FakeSource(), {c["ticker"]: c for c in COMPANIES}, out=d)
            raw_files_ok(self, d, 34 * 4)
            self.assertFalse(os.path.exists(os.path.join(d, "result.json")))

    def test_a_missing_benchmark_does_not_lose_what_was_fetched(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(H.NamedRefusal) as cm:
                H.run_check(FakeSource(fail=["tiingo_prices_VOO"]), {c["ticker"]: c for c in COMPANIES}, out=d)
            self.assertEqual(cm.exception.code, "BENCHMARK_MISSING")
            raw_files_ok(self, d, 34 * 4)

    def test_the_probe_also_saves_before_calculating(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(H, "assemble", side_effect=RuntimeError("x")):
            with self.assertRaises(RuntimeError):
                H.selftest(ProbeSource(), ["ZZZA"], d, REPO)
            raw_files_ok(self, d, 1)


class TestOutcomeErrorIsPerRow(unittest.TestCase):
    def test_an_exception_in_one_outcome_is_a_named_error_of_that_row_and_the_rest_are_computed(self):
        real = H.outcome_for

        def flaky(ticker, facts, median):
            if ticker == "MA":
                raise ZeroDivisionError("искусственный сбой")
            return real(ticker, facts, median)
        with mock.patch.object(H, "outcome_for", flaky):
            res, _ = H.run_check(FakeSource(), {c["ticker"]: c for c in COMPANIES})
        bad = res["outcomes"]["MA"]
        self.assertTrue(bad["calc_error"])
        self.assertIn("ошибка расчёта", bad["profit"])
        self.assertEqual(len(res["outcomes"]), 34)
        self.assertEqual(res["outcomes"]["ADBE"]["periods"], 5)
        self.assertFalse(res["outcomes"]["ADBE"].get("calc_error"))
        self.assertEqual(res["calc_errors"], 1)
        self.assertTrue(res["provisional"])
        self.assertTrue(any(d.startswith("MA на") and "ZeroDivisionError" in d for d in res["deviations"]))


class UnevenSubsSource(FakeSource):
    def fetch(self, kind, key):
        f = super().fetch(kind, key)
        if kind == "sec_subs" and key == "1000":
            d = json.loads(f.raw.decode())
            d["filings"]["recent"]["reportDate"] = d["filings"]["recent"]["reportDate"][:-1]
            return H.Fetched(f.name, f.url, json.dumps(d).encode())
        return f


class TestUnevenSubmissionArrays(unittest.TestCase):
    def uneven(self):
        s = hsubs()
        s["filings"]["recent"]["reportDate"] = s["filings"]["recent"]["reportDate"][:-1]
        return s

    def test_arrays_of_different_length_refuse_by_name_and_are_not_cut_to_the_shortest(self):
        with self.assertRaises(H.NamedRefusal) as cm:
            H.filter_submissions(self.uneven(), H.D1)
        self.assertEqual(cm.exception.code, "SUBMISSIONS_ARRAYS_MISMATCH")
        self.assertIn("reportDate=13", cm.exception.reason)
        self.assertIsNone(H.submissions_shape_problem(hsubs()))

    def test_a_missing_array_is_also_a_length_mismatch(self):
        s = hsubs()
        del s["filings"]["recent"]["accessionNumber"]
        self.assertIsNotNone(H.submissions_shape_problem(s))

    def test_a_page_with_a_missing_array_breaks_the_merged_list(self):
        page = {"form": ["10-K"], "filingDate": ["2010-02-20"], "accessionNumber": ["OLD"]}
        self.assertIsNotNone(H.submissions_shape_problem(H.merge_submission_pages(hsubs(), [page])))

    def test_the_company_is_a_group_1_row_with_the_reason_and_a_deviation_and_the_others_are_unaffected(self):
        res, _ = H.run_check(UnevenSubsSource(), {c["ticker"]: c for c in COMPANIES})
        for D in (H.D1, H.D2):
            row = res["dates"][D]["rows"][0]
            self.assertEqual(row["ticker"], "ADBE")
            self.assertEqual(row["group"], "NO_DATA")
            self.assertTrue(any("разной длины" in x["reason"] for x in row["reasons"]))
            self.assertNotEqual(res["dates"][D]["rows"][1]["group"], "NO_DATA")
        self.assertTrue(any(d.startswith("ADBE:") and "разной длины" in d for d in res["deviations"]))


class TestPinIsReadOnlyFromTheCommit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "pin.md")
        PIN_ON_DISK[0] = self.path
        self.addCleanup(PIN_ON_DISK.__setitem__, 0, None)

    def write(self, **over):
        exp = H.pin_content_expected(fake_git(), NO_TREE)
        exp["companies"] = copy.deepcopy(COMPANIES)
        exp.update(over)
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("```json\n%s\n```\n" % json.dumps(exp, ensure_ascii=False))

    def code(self, git):
        with self.assertRaises(H.NamedRefusal) as cm:
            H.check_lock(NO_TREE, git)
        return cm.exception.code

    def test_the_pin_is_read_with_git_show_of_head_and_not_from_the_disk(self):
        self.write()
        seen = []
        git = fake_git()
        H.check_lock(NO_TREE, lambda a: seen.append(list(a)) or git(a))
        self.assertIn(["show", "HEAD:" + H.PIN_FILE], seen)
        os.remove(self.path)                                       # на диске файла нет, в коммите -- нет: отказ
        self.assertEqual(self.code(fake_git()), "PIN_MISSING")

    def test_an_uncommitted_edit_of_the_pin_file_refuses_even_though_mailbox_is_an_allowed_folder(self):
        self.write()
        for st in (" M " + H.PIN_FILE, "?? " + H.PIN_FILE, "M  " + H.PIN_FILE):
            self.assertEqual(self.code(fake_git(pin_dirty=st)), "PIN_TREE_DIRTY", st)
        H.check_lock(NO_TREE, fake_git(dirty=" M mailbox/other.md"))           # прочие правки в mailbox/ не мешают

    def test_a_failing_status_of_the_pin_file_refuses(self):
        self.write()
        git = fake_git()
        self.assertEqual(self.code(lambda a: (1, "") if a[0] == "status" and "--" in a else git(a)), "PIN_TREE_DIRTY")

    def test_the_commit_hash_must_be_40_hex_digits_before_it_reaches_git(self):
        for bad in ("b" * 39, "b" * 41, "B" * 40, "--upload-pack=x", "main", "", None, 7, "b" * 39 + "g", "b" * 40 + "\n"):
            self.write(commit=bad)
            calls = []
            git = fake_git(ancestor=True)
            self.assertEqual(self.code(lambda a: calls.append(list(a)) or git(a)), "PIN_COMMIT_INVALID", repr(bad))
            self.assertFalse([c for c in calls if c[0] in ("merge-base", "diff")], repr(bad))
        self.write(commit="a" * 40)
        H.check_lock(NO_TREE, fake_git())


def nine(adj_d, adj_e):
    return {"2022-01-01": {"adj": adj_d, "close": adj_d, "split": 1.0}, "2023-01-01": {"adj": adj_e, "close": adj_e, "split": 1.0}}


class TestExactThresholds(unittest.TestCase):
    """Разница годовых доходностей и пороги считаются от исходных цен без округления до float. Для N = 365 дней показатель степени равен 1,
    и разница = (E/D бумаги - 1) - (E/D VOO - 1) -- её можно проверить рукой."""
    D, E = "2022-01-01", "2023-01-01"

    def run_one(self, asset, voo):
        rows = [{"ticker": "AAA", "group": "BUY"}]
        H.attach_returns(rows, {"AAA": nine(*asset), "VOO": nine(*voo)}, self.D, self.E, "VOO")
        return rows[0]

    def test_minus_5_00_exactly_is_not_a_fail_even_where_float_arithmetic_says_it_is(self):
        r = self.run_one((100.0, 100.0), (100.0, 105.0))               # 1,00 - 1,05 = -0,05 точно
        self.assertLess(r["diff_pp"], -5.0)                              # float: -5.000000000000004 -- тот самый обман
        self.assertFalse(r["fail5"])
        self.assertEqual(H.date_state([dict(r, ticker=t) for t in "ABC"])["k"], 0)

    def test_a_hair_below_minus_5_00_is_a_fail(self):
        r = self.run_one((100.0, 99.99), (100.0, 105.0))
        self.assertTrue(r["fail5"])
        self.assertEqual(H.date_state([dict(r, ticker=t) for t in "ABC"]) ["k"], 3)

    def test_equal_returns_are_not_an_outperformance_and_a_hair_above_is(self):
        self.assertFalse(self.run_one((100.0, 105.0), (200.0, 210.0))["beat"])
        self.assertFalse(self.run_one((100.0, 105.0), (100.0, 105.0))["beat"])
        self.assertTrue(self.run_one((100.0, 105.01), (100.0, 105.0))["beat"])
        self.assertFalse(self.run_one((100.0, 104.99), (100.0, 105.0))["beat"])

    def test_equal_exact_returns_are_not_beaten_by_a_float_rounding_crumb(self):
        r = self.run_one((399.0, 406.98), (33.0, 33.66))               # оба 1,02 ровно; во float 1,02 и 1,0199999999999998
        self.assertGreater(r["diff_pp"], 0)
        self.assertFalse(r["beat"])
        self.assertEqual(H.group_stats([r], 365, 0.0)["outperformed"], 0)

    def test_the_exact_sign_matches_the_hand_value_on_the_real_day_counts_too(self):
        a, b = Fraction(3, 1), Fraction(3, 2)
        for n in (1795, 1431):
            self.assertEqual(H.sign_of_annual_diff(a, b, n), 1)
            self.assertEqual(H.sign_of_annual_diff(b, a, n), -1)
            self.assertEqual(H.sign_of_annual_diff(a, a, n), 0)
            self.assertEqual(H.sign_of_annual_diff(a, a, n, Fraction(-1, 20)), 1)         # 0 > -0,05
            self.assertEqual(H.sign_of_annual_diff(a, a, n, Fraction(1, 20)), -1)

    def test_a_tie_is_found_exactly_when_the_powers_are_rational_with_a_fractional_exponent(self):
        self.assertEqual(H.sign_of_annual_diff(Fraction(8), Fraction(1), 1095, Fraction(1)), 0)       # 8^(1/3) - 1^(1/3) = 1 ровно
        self.assertEqual(H.sign_of_annual_diff(Fraction(8), Fraction(1), 1095, Fraction(99, 100)), 1)
        self.assertEqual(H.sign_of_annual_diff(Fraction(8), Fraction(1), 1095, Fraction(101, 100)), -1)

    def test_a_difference_indistinguishable_from_the_threshold_is_a_named_refusal_not_a_guess(self):
        a = Fraction(3, 1)
        with self.assertRaises(H.NamedRefusal) as cm:
            H.sign_of_annual_diff(a, a, 1795, Fraction(0) + Fraction(1, 10 ** 90))
        self.assertEqual(cm.exception.code, "COMPARISON_UNDECIDABLE")
        with self.assertRaises(H.NamedRefusal):
            H.sign_of_annual_diff(Fraction(-1), Fraction(1), 365)

    def test_half_is_integer_arithmetic(self):
        self.assertEqual(H.date_state(rows_nk(4, 2))["state"], "NO_FAIL")        # 2k > n -- целые числа, округления нет
        self.assertEqual(H.date_state(rows_nk(5, 3))["state"], "FAIL")


class TestPanelSplitDeviationAndUnevenArraysInACell(unittest.TestCase):
    def test_unknown_split_on_the_panel_date_is_in_deviations_like_on_D1_and_D2(self):
        bk = book()
        bk[H.PANEL_DATE] = {"close": 20.0, "adj": 20.0, "split": None}
        rec = H.panel_for("TST", hfacts(), hsubs(), bk, "NASDAQ", [])[0]
        self.assertEqual(rec["split_unknown"], 1)
        data = {"facts": hfacts(), "subs": hsubs(), "book": bk, "exchange": "NASDAQ", "errors": []}
        res = H.assemble({"TST": data}, {"TST": bk, H.BENCH: book()}, (), ["TST"])
        self.assertTrue(any("splitFactor" in d and "TST" in d and H.PANEL_DATE in d for d in res["deviations"]), res["deviations"])

    def test_a_known_split_on_the_panel_date_adds_no_panel_deviation(self):
        res = H.assemble({"TST": {"facts": hfacts(), "subs": hsubs(), "book": book(), "exchange": "NASDAQ", "errors": []}},
                         {"TST": book(), H.BENCH: book()}, (), ["TST"])
        self.assertFalse(any(H.PANEL_DATE in d and "splitFactor" in d for d in res["deviations"]))

    def uneven(self):
        s = hsubs()
        s["filings"]["recent"]["reportDate"] = s["filings"]["recent"]["reportDate"][:-1]
        return s

    def test_uneven_arrays_in_a_cell_are_the_error_of_that_row_not_a_crash_of_the_run(self):
        r, _, att = H.compute_cell("TST", H.D1, hfacts(), self.uneven(), book(), "NASDAQ", [])
        self.assertFalse(att["ok"])
        self.assertIn("SUBMISSIONS_ARRAYS_MISMATCH", att["error"])
        self.assertTrue(r["calc_error"])
        self.assertEqual(r["group"], H.G_NC)

    def test_uneven_arrays_of_one_company_leave_the_other_companies_computed(self):
        good = {"facts": hfacts(), "subs": hsubs(), "book": book(), "exchange": "NASDAQ", "errors": []}
        bad = dict(good, subs=self.uneven())
        res = H.assemble({"AAA": bad, "BBB": good}, {"AAA": book(), "BBB": book(), H.BENCH: book()}, (), ["AAA", "BBB"])
        rows = {r["ticker"]: r for r in res["dates"][H.D1]["rows"]}
        self.assertTrue(rows["AAA"]["calc_error"])
        self.assertFalse(rows["BBB"]["calc_error"])
        self.assertTrue(res["provisional"])
        self.assertTrue(any("AAA" in d and "SUBMISSIONS_ARRAYS_MISMATCH" in d for d in res["deviations"]), res["deviations"])
        self.assertTrue(any(p["ticker"] == "AAA" and p["why"] for p in res["panel"]))
