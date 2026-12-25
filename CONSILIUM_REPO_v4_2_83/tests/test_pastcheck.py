"""Проверка на прошлом (tools/pastcheck, 24.12.2026): три места, на которых держится честность итога.

Всё на маленькой выдуманной выборке, без сети. Программы копируются во временное «хранилище» вместе с
выдуманными Reports/, потому что корень хранилища они вычисляют от своего файла.

  (а) цифра, впервые поданная ПОЗЖЕ дня сообщения, в этот день не используется;
  (б) пустая строка-дубль квартала не рвёт историю (цепочка кварталов остаётся целой);
  (в) без APPROVED.txt доходность не считается -- ОТКАЗ, а не молчаливый ноль.

К каждому месту есть мутация в tools/mutation_probe.py (id pastcheck-NN). numpy нужен (он идёт с pandas из
microservice/requirements.txt); без него тесты КРАСНЫЕ, а не пропущенные: непрогнанная проверка -- не зелёная.
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "tools", "pastcheck")
N = 700
START = dt.date(2019, 1, 1)
DAYS = [(START + dt.timedelta(days=i)).isoformat() for i in range(N)]
DROP_AT = 330      # с этого дня цена T падает; до него -- ровно 100
PE = ["2018-06-30", "2018-09-30", "2018-12-31", "2019-03-31", "2019-06-30", "2019-09-30", "2019-12-31", "2020-03-31"]
LATE_PE = "2019-09-30"          # у этого квартала ocf впервые подан поздно
LATE_FILED = "2020-01-20"       # ...вот в этот день
EARLY_FILED = "2019-11-09"      # а выручка и операционная прибыль -- вот в этот


def _prices(path, fn):
    with open(path, "w") as f:
        f.write("date,close,adjClose,splitFactor,divCash\n")
        for i, d in enumerate(DAYS):
            c = fn(i)
            f.write("%s,%.4f,%.4f,1.0,0.0\n" % (d, c, c))


def _field(v, filed):
    return {"value": v, "first_filed": filed, "first_value": v}


def _quarter(pe, rev, op, ocf, filed, ocf_filed=None):
    return {"period_end": pe, "fields": {"revenue": _field(rev, filed), "operating_income": _field(op, filed),
                                         "ocf": _field(ocf, ocf_filed or filed)}}


def _filed(pe):
    return (dt.date.fromisoformat(pe) + dt.timedelta(days=40)).isoformat()


def build_tree(root, with_approved, universe=0, with_recount=True):
    """выдуманное хранилище: VOO ровный, T падает с дня DROP_AT, 8 кварталов (+ пустая строка-дубль)"""
    tp = os.path.join(root, "tools", "pastcheck")
    os.makedirs(tp)
    for f in os.listdir(SRC):
        if f.endswith(".py") or (f == "APPROVED.txt" and with_approved) or (f == "RECOUNT_OK.txt" and with_recount):
            shutil.copy(os.path.join(SRC, f), tp)
    pl = os.path.join(root, "Reports", "prices_long")
    ql = os.path.join(root, "Reports", "quarterly_long_v2")
    os.makedirs(pl)
    os.makedirs(ql)
    _prices(os.path.join(pl, "VOO.csv"), lambda i: 100.0)
    _prices(os.path.join(pl, "T.csv"), lambda i: 100.0 if i < DROP_AT else max(30.0, 100.0 - 1.0 * (i - DROP_AT)))
    for k in range(universe):
        _prices(os.path.join(pl, "U%02d.csv" % k), lambda i, k=k: 100.0 + 0.05 * i + k)
    qs = []
    for j, pe in enumerate(PE):
        if pe == LATE_PE:
            qs.append(_quarter(pe, 1000 + 10 * j, 100 + j, 90 + j, EARLY_FILED, ocf_filed=LATE_FILED))
        else:
            qs.append(_quarter(pe, 1000 + 10 * j, 100 + j, 90 + j, _filed(pe)))
    qs.append({"period_end": "2019-06-29", "fields": {}})       # пустая строка-дубль июньского квартала
    with open(os.path.join(ql, "T_2026-12-19.json"), "w") as f:
        json.dump({"quarters": qs}, f)
    return root


def call(root, code, args=()):
    """выполнить code в выдуманном хранилище; программа видит только свой корень"""
    pre = "import sys,json; sys.path.insert(0, %r); import signals as S\n" % os.path.join(root, "tools", "pastcheck")
    return subprocess.run([sys.executable, "-I", "-c", pre + code, *args], cwd=root, capture_output=True, text=True,
                          timeout=170)


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import numpy  # noqa: F401
        except ImportError:
            raise AssertionError("numpy не установлен: проверки pastcheck НЕ прогнаны (это красное, не пропуск)")
        cls.tmp = tempfile.mkdtemp(prefix="pastcheck_t_")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)


class TestFirstFiledAfterTheDay(_Base):
    """(а) нет цифры -- нет квартала: квартал известен только с дня, когда подана ПОСЛЕДНЯЯ из трёх цифр"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.root = build_tree(os.path.join(cls.tmp, "a"), True)
        p = call(cls.root, "r=S.run('T'); print(json.dumps([[x['d'],x['pe']] for x in r['recs']]))")
        assert p.returncode == 0, p.stderr
        cls.recs = json.loads(p.stdout)

    def test_the_fixture_has_messages_inside_the_late_window(self):
        # негативный контроль самой выборки: в окне между ранней и поздней подачей есть дни, где проверка применима
        win = [d for d, _ in self.recs if EARLY_FILED < d <= LATE_FILED]
        self.assertGreater(len(win), 20, "в окне %s..%s нет ни одного дня-кандидата: тест ничего не проверяет" % (EARLY_FILED, LATE_FILED))

    def test_quarter_is_not_used_before_its_last_number_was_first_filed(self):
        bad = [(d, pe) for d, pe in self.recs if pe == LATE_PE and d <= LATE_FILED]
        self.assertEqual(bad, [], "квартал %s использован до %s, когда ocf впервые подан" % (LATE_PE, LATE_FILED))

    def test_quarter_is_used_after_that_day(self):
        # обратное свойство: поздняя цифра не выбрасывает квартал навсегда
        after = [pe for d, pe in self.recs if d > LATE_FILED]
        self.assertIn(LATE_PE, after)


class TestEmptyQuarterRow(_Base):
    """(б) строка квартала без единой цифры -- не квартал; история остаётся цепочкой"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.root = build_tree(os.path.join(cls.tmp, "b"), True)
        p = call(cls.root, "q=S.quarters('T'); r=S.run('T'); print(json.dumps([[q['pe'] for q in q],"
                           "[[x['d'],x['g'],x['c4']] for x in r['recs'] if x['d']>'2020-02-20']]))")
        assert p.returncode == 0, p.stderr
        cls.pes, cls.late = json.loads(p.stdout)

    def test_empty_row_is_not_a_quarter(self):
        self.assertNotIn("2019-06-29", self.pes)
        self.assertIn("2019-06-30", self.pes)

    def test_growth_over_five_quarters_is_still_computed(self):
        self.assertGreater(len(self.late), 5)
        for d, g, c4 in self.late:
            self.assertIsNotNone(g, "рост за год на %s не посчитан: пустая строка порвала цепочку кварталов" % d)
            self.assertIsNotNone(c4)


class TestNoApprovalNoReturns(_Base):
    """(в) без APPROVED.txt доходность сообщений не считается: отказ с причиной, не ноль и не пусто"""

    def _run(self, name, approved, recount=True):
        root = build_tree(os.path.join(self.tmp, name), approved, universe=31, with_recount=recount)
        out = os.path.join(root, "out")
        os.makedirs(out)
        for name, obj in (("EV.json", ["U%02d" % k for k in range(31)]), ("V3.json", [["T", "2019-12-01"]])):
            with open(os.path.join(out, name), "w") as f:
                json.dump(obj, f)
        return subprocess.run([sys.executable, "-I", os.path.join(root, "tools", "pastcheck", "verdict.py"), "--out", out],
                              cwd=root, capture_output=True, text=True, timeout=170)

    def test_control_with_approval_computes_the_verdict(self):
        # негативный контроль: с пропуском та же программа на тех же данных ДОХОДИТ до вердикта
        p = self._run("c1", True)
        self.assertEqual(p.returncode, 0, p.stderr[-600:])
        self.assertIn("'outcome'", p.stdout)

    def test_without_approval_refuses_and_prints_no_outcome(self):
        p = self._run("c2", False)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("ОТКАЗ", p.stdout + p.stderr)
        self.assertNotIn("outcome", p.stdout)
        self.assertNotIn("'win'", p.stdout)

    def test_final_tables_also_refuse_without_recount_ok(self):
        root = build_tree(os.path.join(self.tmp, "c3"), True, universe=31, with_recount=False)
        out = os.path.join(root, "out")
        os.makedirs(out)
        p = subprocess.run([sys.executable, "-I", os.path.join(root, "tools", "pastcheck", "final.py"), "--out", out],
                           cwd=root, capture_output=True, text=True, timeout=170)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("ОТКАЗ", p.stdout + p.stderr)
        self.assertNotIn("обогнали фонд", p.stdout)

    def test_missing_out_argument_is_a_refusal_not_a_default_directory(self):
        root = build_tree(os.path.join(self.tmp, "c4"), True, universe=31)
        p = subprocess.run([sys.executable, "-I", os.path.join(root, "tools", "pastcheck", "verdict.py")],
                           cwd=root, capture_output=True, text=True, timeout=170)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--out", p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
