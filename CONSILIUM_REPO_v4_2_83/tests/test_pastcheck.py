"""Consumer-tests for tools/pastcheck (the 24.12.2026 past-check, saved by issue #1308).

Three properties, each driven through the real consumer on a tiny INVENTED sample (no real ticker,
no real quarter): (a) a figure first filed AFTER the message day is not used on that day;
(b) an empty quarter row does not cut the quarterly history; (c) without APPROVED.txt the
post-message returns are refused, not computed.
The logic of the saved programs is frozen; these pins only guard the three places the architect's
recount (RECOUNT_OK.txt) found wrong.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PASTCHECK = os.path.join(REPO_ROOT, "tools", "pastcheck")


def _load_signals():
    spec = importlib.util.spec_from_file_location("pastcheck_signals", os.path.join(PASTCHECK, "signals.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


S = _load_signals()
DAY = "2021-07-15"      # the message day: price drops 20 % on it, VOO real calendar
PES = ["2019-03-31", "2019-06-30", "2019-09-30", "2019-12-31", "2020-03-31", "2020-06-30",
       "2020-09-30", "2020-12-31", "2021-03-31"]


def _add_days(d, n):
    import datetime as dt
    return (dt.date.fromisoformat(d) + dt.timedelta(days=n)).isoformat()


def _fld(v, filed):
    return {"value": v, "first_value": v, "first_filed": filed}


def _quarter(pe, i, rev=None, ocf_filed=None):
    f = _add_days(pe, 40)
    return {"period_end": pe, "fields": {
        "revenue": _fld(100 + 10 * i if rev is None else rev, f),
        "operating_income": _fld(20 + 2 * i, f),
        "ocf": _fld(30, ocf_filed or f),
        "shares_diluted": _fld(10.0, f)}}


class _Fixture:
    """Patch the module's three data doors with invented data; restore on exit."""

    def __init__(self, quarters):
        self.quarters = quarters

    def __enter__(self):
        self.orig = (S.fund, S.rel_all, S.prices)
        S.fund = lambda t: sorted(self.quarters, key=lambda q: q["period_end"])
        S.rel_all = lambda t: {}
        real = self.orig[2]
        def fake_prices(t):
            if t != "ZZTEST":
                return real(t)
            c = [100.0 if d < DAY else 80.0 for d in S.VD]       # invented ticker: flat, then -20 % on DAY
            return list(S.VD), S.np.array(c)
        S.prices = fake_prices
        return self

    def __exit__(self, *a):
        S.fund, S.rel_all, S.prices = self.orig

    def rec(self):
        r = S.run("ZZTEST")
        self.last = r
        hit = [x for x in r["recs"] if x["d"] == DAY]
        assert len(hit) == 1, "the invented drop day produced %d records" % len(hit)
        return hit[0]


def _nine(**kw):
    return [_quarter(pe, i) for i, pe in enumerate(PES)]


class TestFigureFiledAfterMessageDayIsNotUsed(unittest.TestCase):
    def test_quarter_with_a_late_first_filed_figure_is_not_known_yet(self):
        late = "2021-09-01"                                     # AFTER the message day
        qs = _nine()
        qs[-1] = _quarter(PES[-1], 8, rev=10000, ocf_filed=late)   # last quarter: one number first filed late
        with _Fixture(qs) as fx:
            r = fx.rec()
        self.assertEqual(r["pe"], "2020-12-31", "history on the day must stop at the last fully-filed quarter")
        self.assertAlmostEqual(r["g"], 170 / 130 - 1, places=9)
        self.assertLess(r["g"], 1.0, "the 10000 revenue first filed after the day leaked into growth")

    def test_negative_control_same_quarter_filed_in_time_is_used(self):
        qs = _nine()
        qs[-1] = _quarter(PES[-1], 8, rev=10000)               # same absurd number, filed on time
        with _Fixture(qs) as fx:
            r = fx.rec()
        self.assertEqual(r["pe"], "2021-03-31")
        self.assertAlmostEqual(r["g"], 10000 / 140 - 1, places=9)


class TestEmptyQuarterRowDoesNotBreakHistory(unittest.TestCase):
    def test_a_row_with_none_of_the_three_numbers_is_not_a_quarter(self):
        qs = _nine()
        qs.append({"period_end": "2020-08-31", "fields": {}})   # duplicate grid row, no numbers (Micron 30/31.08 case)
        with _Fixture(qs) as fx:
            r = fx.rec()
        self.assertIsNotNone(r["g"], "an empty duplicate row cut the 5-quarter chain")
        self.assertAlmostEqual(r["g"], 180 / 140 - 1, places=9)
        self.assertEqual(r["pe"], "2021-03-31")


class TestReturnsRefusedWithoutApproval(unittest.TestCase):
    def _run(self, script, with_approved, with_recount=True):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        d = os.path.join(tmp, "tools", "pastcheck")
        os.makedirs(d)
        for f in os.listdir(PASTCHECK):
            if f.endswith(".py") or f in ("APPROVED.txt", "RECOUNT_OK.txt"):
                shutil.copy(os.path.join(PASTCHECK, f), d)
        if not with_approved:
            os.remove(os.path.join(d, "APPROVED.txt"))
        if not with_recount:
            os.remove(os.path.join(d, "RECOUNT_OK.txt"))
        os.symlink(os.path.join(REPO_ROOT, "Reports"), os.path.join(tmp, "Reports"))
        out = os.path.join(tmp, "out")
        os.makedirs(out)
        for f in ("EV.json", "V3.json", "G3.json"):
            open(os.path.join(out, f), "w").write("[]")
        open(os.path.join(out, "messages3.json"), "w").write("{}")
        p = subprocess.run([sys.executable, "-I", os.path.join(d, script), "--out", out],
                           capture_output=True, text=True, timeout=300)
        return p, out

    def test_verdict_refuses_without_APPROVED(self):
        p, out = self._run("verdict.py", with_approved=False)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("ОТКАЗ", p.stderr + p.stdout)
        self.assertNotIn("outcome", p.stdout, "a verdict was printed without approval")

    def test_final_refuses_without_APPROVED(self):
        p, out = self._run("final.py", with_approved=False)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("ОТКАЗ", p.stderr + p.stdout)
        self.assertFalse(os.path.exists(os.path.join(out, "returns_main.json")))

    def test_final_refuses_without_independent_recount(self):
        p, out = self._run("final.py", with_approved=True, with_recount=False)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("ОТКАЗ", p.stderr + p.stdout)
        self.assertFalse(os.path.exists(os.path.join(out, "returns_main.json")))

    def test_negative_control_with_the_pass_file_the_refusal_is_not_what_stops_it(self):
        p, out = self._run("verdict.py", with_approved=True)
        self.assertNotIn("ОТКАЗ", p.stderr + p.stdout)           # it goes on (and may fail later on the empty invented input)

    def test_missing_out_argument_is_a_refusal_not_a_default(self):
        p = subprocess.run([sys.executable, "-I", os.path.join(PASTCHECK, "count3.py")],
                           capture_output=True, text=True, timeout=300)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("ОТКАЗ", p.stderr + p.stdout)


class TestSavedPassFilesAreIntact(unittest.TestCase):
    def test_pass_files_exist_and_name_the_approval(self):
        a = open(os.path.join(PASTCHECK, "APPROVED.txt"), encoding="utf-8").read()
        self.assertIn("«Да»", a)
        r = open(os.path.join(PASTCHECK, "RECOUNT_OK.txt"), encoding="utf-8").read()
        self.assertIn("ENOV", r)


if __name__ == "__main__":
    unittest.main()
