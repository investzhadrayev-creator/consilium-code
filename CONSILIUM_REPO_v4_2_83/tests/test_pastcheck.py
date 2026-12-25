"""Проверка на прошлом (tools/pastcheck/, 24.12.2026): пины на три места, где расчёт уже ошибался, и на отказ без утверждения.

Все данные здесь выдуманные и маленькие. Рядом с настоящими программами строится дерево-двойник
(<tmp>/tools/pastcheck + <tmp>/Reports/...): корень хранилища программы вычисляют от своего файла, поэтому двойник читает
ТОЛЬКО выдуманные данные, а не настоящие Reports/. Программы запускаются как в жизни: `python -I файл --out КАТАЛОГ`.

  (а) цифра, впервые поданная позже дня сообщения, не используется (ни как «новый квартал», ни как пересмотренное значение);
  (б) пустая строка квартала не рвёт историю;
  (в) без APPROVED.txt доходность не считается -- отказ, а не молчаливый ноль или «неясно».
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REAL = os.path.join(os.path.dirname(os.path.dirname(HERE)), "tools", "pastcheck")

START, N_DAYS = dt.date(2018, 1, 1), 1100
DROP_FROM = "2020-06-01"           # с этого дня выдуманная акция XX стоит на 20 % ниже -> условие цены выполнено
LATE_QUARTER, LATE_FILED = "2020-03-31", "2020-06-15"   # квартал, цифры которого поданы поздно, уже после начала падения
QENDS = ["2018-03-31", "2018-06-30", "2018-09-30", "2018-12-31", "2019-03-31", "2019-06-30",
         "2019-09-30", "2019-12-31", "2020-03-31", "2020-06-30", "2020-09-30", "2020-12-31"]
REVISED_Q = "2019-03-31"           # первая публикация 100, позже пересмотрено до 1000 (потом, чем день сообщения)


def _days():
    d, out = START, []
    while len(out) < N_DAYS:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def _write_prices(path, closes_by_day):
    with open(path, "w") as f:
        f.write("date,close,adjClose,splitFactor,divCash\n")
        for d, c in closes_by_day:
            f.write("%s,%s,%s,1.0,0.0\n" % (d, c, c))


def _quarters(with_stub):
    qs = []
    for pe in QENDS:
        filed = LATE_FILED if pe == LATE_QUARTER else (dt.date.fromisoformat(pe) + dt.timedelta(days=45)).isoformat()
        def fld(v, **kw):
            return dict(value=v, first_filed=filed, **kw)
        rev = fld(1000, first_value=100) if pe == REVISED_Q else fld(100)
        qs.append(dict(period_end=pe, fields=dict(revenue=rev, operating_income=fld(10), ocf=fld(10),
                                                  shares_diluted=fld(1000), net_income=fld(10), eps_diluted=fld(0.01))))
    if with_stub:
        # пустая строка-дубль квартала (как у Micron 30.08/31.08.2018): ни одного из трёх чисел
        qs.append(dict(period_end="2019-10-02", fields={}))
    return dict(quarters=qs)


def build_tree(root, with_stub=False, approved=False, recount_ok=False, universe=0):
    """<root>/tools/pastcheck = настоящие программы (без пропусков, если не просили) + <root>/Reports с выдуманными данными."""
    pc = os.path.join(root, "tools", "pastcheck")
    os.makedirs(pc)
    for n in os.listdir(REAL):
        keep = n.endswith(".py") or (n == "APPROVED.txt" and approved) or (n == "RECOUNT_OK.txt" and recount_ok)
        if keep:
            shutil.copy(os.path.join(REAL, n), pc)
    pl = os.path.join(root, "Reports", "prices_long")
    ql = os.path.join(root, "Reports", "quarterly_long_v2")
    os.makedirs(pl)
    os.makedirs(ql)
    days = _days()
    _write_prices(os.path.join(pl, "VOO.csv"), [(d, 100) for d in days])
    _write_prices(os.path.join(pl, "XX.csv"), [(d, 80 if d >= DROP_FROM else 100) for d in days])
    for k in range(universe):
        _write_prices(os.path.join(pl, "S%02d.csv" % k), [(d, 100) for d in days])
    with open(os.path.join(ql, "XX_2026-12-19.json"), "w") as f:
        json.dump(_quarters(with_stub), f)
    return pc


def run_signals(root):
    code = ("import json,sys\nsys.path.insert(0,%r)\nimport signals\nr=signals.run('XX')\n"
            "print(json.dumps([{k:x[k] for k in ('d','pe','g')} for x in r['recs']]))\n" % os.path.join(root, "tools", "pastcheck"))
    p = subprocess.run([sys.executable, "-I", "-c", code], cwd=root, capture_output=True, text=True, timeout=120)
    return p, (json.loads(p.stdout.strip().splitlines()[-1]) if p.returncode == 0 and p.stdout.strip() else None)


class _Tree(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="pastcheck_test_")
        self.addCleanup(shutil.rmtree, self.root, True)


class TestKnownOnlyAfterFiling(_Tree):
    """(а) в день D видно только то, что подано строго раньше D, и только в первой опубликованной редакции."""

    def setUp(self):
        super().setUp()
        build_tree(self.root)
        p, self.recs = run_signals(self.root)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.by = {r["d"]: r for r in self.recs}

    def test_a_the_test_data_really_has_messages_on_both_sides_of_the_late_filing(self):
        # контроль применимости: без этого «ничего не нашли» читалось бы как «не используется»
        for d in ("2020-06-01", LATE_FILED, "2020-06-16"):
            self.assertIn(d, self.by, "в день %s у выдуманной акции нет записи -- пин пуст" % d)

    def test_a_late_filed_quarter_is_not_used_on_or_before_its_filing_day(self):
        for d, r in sorted(self.by.items()):
            if d <= LATE_FILED:
                self.assertEqual(r["pe"], "2019-12-31", "%s: использован квартал %s, поданный только %s" % (d, r["pe"], LATE_FILED))
            elif d <= "2020-08-14":     # 2020-06-30 подан 2020-08-14 и с 15.08 уже известен
                self.assertEqual(r["pe"], LATE_QUARTER, "%s: после подачи квартал должен быть известен" % d)

    def test_a_only_the_first_published_value_of_an_old_quarter_is_used(self):
        # квартал 2019-03-31: 100 при первой подаче, 1000 после пересмотра. Рост за год к 2020-03-31 = 100/100 - 1 = 0, не 100/1000 - 1
        after = self.by["2020-06-16"]
        self.assertAlmostEqual(after["g"], 0.0, places=9, msg="в росте за год старый квартал взят в пересмотренной редакции")


class TestEmptyQuarterRow(_Tree):
    """(б) пустая строка квартала (ни одного из трёх чисел) не квартал и не рвёт цепочку из пяти кварталов подряд."""

    def test_b_a_stub_row_does_not_change_the_history(self):
        a = tempfile.mkdtemp(prefix="pastcheck_test_a_")
        self.addCleanup(shutil.rmtree, a, True)
        build_tree(self.root, with_stub=True)
        build_tree(a, with_stub=False)
        p1, with_stub = run_signals(self.root)
        p0, without = run_signals(a)
        self.assertEqual(p0.returncode, 0, p0.stderr)
        self.assertEqual(p1.returncode, 0, "со строкой-пустышкой расчёт упал:\n" + p1.stderr)
        self.assertEqual(with_stub, without)
        got = [r["g"] for r in with_stub if r["d"] >= "2020-06-16"]
        self.assertTrue(got and all(g is not None for g in got), "рост за год не посчитан: цепочка кварталов порвана пустой строкой")


class TestRefusalWithoutApproval(_Tree):
    """(в) нет APPROVED.txt -> доходность не считается. Отказ называется отказом и не печатает исход."""

    def _run(self, script, **tree):
        build_tree(self.root, universe=31, **tree)
        out = os.path.join(self.root, "out")
        os.makedirs(out)
        for n, v in (("EV.json", ["S%02d" % k for k in range(31)]), ("V3.json", [["S00", "2018-06-01"]])):
            with open(os.path.join(out, n), "w") as fh:
                json.dump(v, fh)
        return subprocess.run([sys.executable, "-I", os.path.join(self.root, "tools", "pastcheck", script), "--out", out],
                              cwd=self.root, capture_output=True, text=True, timeout=120)

    def test_c_with_approval_the_outcome_is_printed_control(self):
        p = self._run("verdict.py", approved=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("outcome", p.stdout)     # контроль: пин не «зелёный от того, что программа вообще не запускается»

    def test_c_without_approval_returns_are_refused(self):
        p = self._run("verdict.py", approved=False)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("ОТКАЗ", p.stdout + p.stderr)
        self.assertNotIn("outcome", p.stdout, "доходность посчитана без утверждения")

    def test_c_final_table_needs_both_approval_and_independent_recount(self):
        for kw in (dict(approved=True, recount_ok=False), dict(approved=False, recount_ok=True)):
            self.setUp()
            p = self._run("final.py", **kw)
            self.assertNotEqual(p.returncode, 0, kw)
            self.assertIn("ОТКАЗ", p.stdout + p.stderr, kw)
            self.assertNotIn("=== ВЫВОД", p.stdout, kw)


class TestPathsAndOut(unittest.TestCase):
    def test_no_hardcoded_home_paths_in_the_saved_programs(self):
        bad = [n for n in os.listdir(REAL) if n.endswith(".py")
               and "/home/claude" in open(os.path.join(REAL, n), encoding="utf-8").read()]
        self.assertEqual(bad, [], "в программах остались абсолютные пути /home/claude")

    def test_out_is_required_not_defaulted(self):
        p = subprocess.run([sys.executable, "-I", os.path.join(REAL, "run_all.py")], capture_output=True, text=True, timeout=60)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("ОТКАЗ", p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
