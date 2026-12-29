"""Новое ядро, шаг 3 (issue #1154): tools/core2_cards.py -- карточка по компании и сводная таблица с отбором.

Без сети, на синтетических квартальных файлах. Ожидаемые числа -- арифметика от исходных значений, напечатанных в
build() ниже, а не вывод самого движка.

Эталонная компания A (12 кварталов, млн USD в комментариях):
  выручка  q0..q7 = 1000, q8..q11 = 1200     -> рост г/г 20 %, годом раньше 0 %
  опер.приб. q0..q7 = 100, q8..q11 = 144     -> за 4 кв.: 576; маржа 12 % против 10 %; рост опер. прибыли 576/400-1 = 44 %
  чистая   q0..q7 = 80,  q8..q11 = 100       -> 400 за 4 кв.
  EPS      q0..q7 = 0.8, q8..q11 = 1.0       -> 4.0 за 4 кв.
  акций    q0..q7 = 100 млн, q8..q11 = 95 млн -> за год -5 %
  ocf 150, capex -30 в каждом квартале       -> свободные деньги 4 * 120 = 480; к чистой прибыли 480/400 = 1.2
  дебиторка q7 = 700, q11 = 600              -> срок оплаты 700/1000*91 = 63.7 и 600/1200*91 = 45.5
Цена 20 -> капитализация 20 * 95 млн = 1900; капитализация / опер. прибыль = 1900/576.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True   # мутационный зонд правит tools/ -- устаревший .pyc не должен пережить правку
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))

import core2_cards as C   # noqa: E402

AS_OF = "2026-12-18"
PEND = ["2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30",
        "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30", "2026-12-31"]
PEND = PEND[:11]          # 11 кварталов + ниже добавлен самый ранний, чтобы получилось 12 с последним 2026-09-30
PEND = ["2023-12-31"] + PEND[:11]
assert PEND[-1] == "2026-09-30" and len(PEND) == 12
M = 1e6


def fld(v, unit="USD", accn="0000000001-26-000001"):
    return {"value": v, "unit": unit, "accn": accn, "accns": [accn], "period_end": "x"}


def build(ticker, price=None, rev=None, oi=None, ni=None, eps=None, sh=None, ocf=None, capex=None, ar=None,
          drop=(), refuse=(), no_sti=True, debt=100, cash=300, sti=50):
    """12 кварталов. drop = {(индекс, поле)} -- поля нет совсем; refuse = {(индекс, поле)} -- именованный отказ."""
    rev = rev or [1000] * 8 + [1200] * 4
    oi = oi or [100] * 8 + [144] * 4
    ni = ni or [80] * 8 + [100] * 4
    eps = eps or [0.8] * 8 + [1.0] * 4
    sh = sh or [100] * 8 + [95] * 4
    ocf = ocf or [150] * 12
    capex = capex or [-30] * 12
    ar = ar or [500] * 7 + [700] + [650, 640, 620, 600]
    qs = []
    for i, pe in enumerate(PEND):
        a = "%010d-26-%06d" % (int(sum(map(ord, ticker))), i)
        fields = {
            "revenue": fld(rev[i] * M, accn=a), "operating_income": fld(oi[i] * M, accn=a), "net_income": fld(ni[i] * M, accn=a),
            "eps_diluted": fld(eps[i], "USD/shares", a), "shares_diluted": fld(sh[i] * M, "shares", a),
            "ocf": fld(ocf[i] * M, accn=a), "capex": fld(capex[i] * M, accn=a), "receivables": fld(ar[i] * M, accn=a),
            "cash": fld(cash * M, accn=a), "debt_total": fld(debt * M, accn=a)}
        if not no_sti:
            fields["short_term_investments"] = fld(sti * M, accn=a)
        for (k, f_) in list(drop):
            if k == i:
                fields.pop(f_, None)
        for (k, f_) in list(refuse):
            if k == i:
                fields[f_] = {"refusal": {"field": f_, "quarter": pe, "reason": "тест: факта нет"}}
        qs.append({"period_start": "x", "period_end": pe, "fy": 2026, "fp": "Q", "fields": fields})
    return {"ticker": ticker, "as_of": AS_OF, "quarters": qs}


def refusal_file(ticker, reason="компания подаёт 20-F/6-K: квартальных фактов в XBRL нет"):
    return {"ticker": ticker, "as_of": AS_OF, "quarters": [], "company_refusal": {"reason": reason}}


class Env:
    """Временный каталог с квартальными файлами, ценами, списком конкурентов и watchlist."""

    def __init__(self, tc):
        self.td = tempfile.TemporaryDirectory()
        tc.addCleanup(self.td.cleanup)
        self.d = self.td.name
        self.q = os.path.join(self.d, "q")
        os.makedirs(self.q)
        self.prices, self.src, self.peers = {}, {}, {}

    def add(self, j, price=None, date=AS_OF, with_src=True):
        with open(os.path.join(self.q, "%s_%s.json" % (j["ticker"], date)), "w", encoding="utf-8") as fh:
            json.dump(j, fh, ensure_ascii=False)
        if price is not None:
            self.prices[j["ticker"]] = price
            if with_src:
                self.src[j["ticker"]] = "тест: закрытие 2026-12-17"

    def args(self, tickers, peers=None, fixed=None, sp=(17.5, 19.1, "тест: FactSet 2026-12-04"), out=None, as_of=AS_OF):
        w = os.path.join(self.d, "w.csv")
        with open(w, "w", encoding="utf-8") as fh:
            fh.write("ticker,role\n" + "".join("%s,watch\n" % t for t in tickers))
        pj = os.path.join(self.d, "peers.json")
        with open(pj, "w", encoding="utf-8") as fh:
            json.dump({"as_of": as_of, "companies": [
                {"ticker": t, "peers": [{"ticker": p, "source": {"label": "тест-граф"}} for p in ps]}
                for t, ps in (peers if peers is not None else self.peers).items()]}, fh)
        px = os.path.join(self.d, "px.json")
        with open(px, "w", encoding="utf-8") as fh:
            json.dump({"date": as_of, "prices": self.prices, "source": self.src}, fh)
        argv = ["--as-of", as_of, "--watchlist", w, "--quarterly-dir", self.q, "--peers", pj, "--prices", px,
                "--out-dir", out or os.path.join(self.d, "out")]
        if fixed is not None:
            fx = os.path.join(self.d, "fixed.json")
            with open(fx, "w", encoding="utf-8") as fh:
                json.dump(fixed, fh)
            argv += ["--peers-fixed", fx]
        if sp:
            argv += ["--sp-fwd", str(sp[0]), "--sp-10y", str(sp[1]), "--sp-source", sp[2]]
        return argv

    def run(self, tickers, **kw):
        argv = self.args(tickers, **kw)
        a = C.argparse.Namespace()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = C.main(argv)
        out = argv[argv.index("--out-dir") + 1]
        return rc, out


def standard(tc):
    """A (цена 20) и конкуренты P1 (цена 40), P2 (цена 60): та же операционная прибыль и акции, значит cap_oi вдвое и втрое выше."""
    e = Env(tc)
    e.add(build("A"), 20)
    e.add(build("P1"), 40)
    e.add(build("P2"), 60)
    e.peers = {"A": ["P1", "P2"]}
    return e


def metrics_of(e, tickers=("A",), **kw):
    argv = e.args(list(tickers), **kw)
    a = C.argparse.ArgumentParser()
    ns = type("NS", (), {})()
    for k, v in zip(("as_of", "watchlist", "quarterly_dir", "peers", "prices", "out_dir"),
                    (argv[1], argv[3], argv[5], argv[7], argv[9], argv[11])):
        setattr(ns, k, v)
    ns.peers_fixed = argv[argv.index("--peers-fixed") + 1] if "--peers-fixed" in argv else ""
    g = lambda k: float(argv[argv.index(k) + 1]) if k in argv else None
    ns.sp_fwd, ns.sp_10y = g("--sp-fwd"), g("--sp-10y")
    ns.sp_source = argv[argv.index("--sp-source") + 1] if "--sp-source" in argv else ""
    as_of, rows, px, sp, warnings, cache = C.build(ns)
    return {m["ticker"]: m for m in rows}, sp, warnings


class TestFormulas(unittest.TestCase):
    """Каждая формула -- от исходных значений A (см. шапку файла)."""

    def setUp(self):
        self.m = metrics_of(standard(self))[0]["A"]

    def test_growth_margin_and_ttm_sums(self):
        m = self.m
        self.assertAlmostEqual(m["rev_yoy"], 0.2)
        self.assertAlmostEqual(m["rev_yoy_prev"], 0.0)
        self.assertAlmostEqual(m["rev_ttm"], 4800 * M)
        self.assertAlmostEqual(m["oi_ttm"], 576 * M)
        self.assertAlmostEqual(m["opm_ttm"], 0.12)
        self.assertAlmostEqual(m["opm_ttm_prev"], 0.10)
        self.assertAlmostEqual(m["oi_growth"], 576 / 400 - 1)

    def test_eps_cash_and_dso(self):
        m = self.m
        self.assertAlmostEqual(m["eps_ttm"], 4.0)
        self.assertAlmostEqual(m["eps_growth"], 4.0 / 3.2 - 1)
        self.assertAlmostEqual(m["eps_run"], 4.0)
        self.assertAlmostEqual(m["fcf_ttm"], 480 * M)
        self.assertAlmostEqual(m["fcf_to_ni"], 1.2)
        self.assertAlmostEqual(m["capex_to_ocf"], 120 / 600)
        self.assertAlmostEqual(m["dso"], 600 / 1200 * 91)
        self.assertAlmostEqual(m["dso_prev"], 700 / 1000 * 91)

    def test_price_based_multiples_and_the_additions(self):
        m = self.m
        self.assertAlmostEqual(m["cap"], 1900 * M)
        self.assertAlmostEqual(m["cap_oi"], 1900 / 576)
        self.assertAlmostEqual(m["pe_ttm"], 5.0)
        self.assertAlmostEqual(m["fcf_to_cap"], 480 / 1900)
        self.assertAlmostEqual(m["shares_yoy"], 95 / 100 - 1)
        self.assertAlmostEqual(m["implied_eps"], 20 / 19.1)
        self.assertAlmostEqual(m["implied_vs_ttm"], (20 / 19.1) / 4.0 - 1)

    def test_operating_income_growth_is_undefined_on_a_non_positive_base(self):
        e = Env(self)
        e.add(build("A", oi=[-50] * 8 + [144] * 4), 20)           # 4 квартала назад -200 млн: рост от отрицательной базы не число
        m = metrics_of(e, peers={})[0]["A"]
        self.assertIsNone(m["oi_growth"])
        self.assertIn("не положительна", m["why"]["oi_growth"])

    def test_core_flag(self):
        self.assertTrue(self.m["core"])
        e = Env(self)
        e.add(build("L", ni=[-10] * 12, oi=[-5] * 12, eps=[-0.1] * 12), 10)
        m = metrics_of(e, ("L",), peers={})[0]["L"]
        self.assertFalse(m["core"])
        self.assertEqual(m["core_state"], "нет")


class TestMissingIsNotZero(unittest.TestCase):
    def test_missing_cashflow_quarter_gives_none_with_a_reason_not_zero(self):
        e = Env(self)
        e.add(build("A", drop={(9, "ocf")}), 20)
        m = metrics_of(e, peers={})[0]["A"]
        self.assertIsNone(m["fcf_ttm"])
        self.assertIsNone(m["fcf_to_ni"])
        self.assertIsNone(m["fcf_to_cap"])
        self.assertIn("ocf", m["why"]["fcf_ttm"])
        self.assertIn("2026-03-31", m["why"]["fcf_ttm"])
        self.assertNotEqual(m.get("fcf_ttm"), 0)

    def test_refused_field_carries_the_files_own_reason(self):
        e = Env(self)
        e.add(build("A", refuse={(11, "eps_diluted")}), 20)
        m = metrics_of(e, peers={})[0]["A"]
        self.assertIsNone(m["eps_ttm"])
        self.assertIn("тест: факта нет", m["why"]["eps_ttm"])
        self.assertIsNone(m["pe_ttm"])

    def test_absent_short_term_investments_do_not_become_zero_in_net_debt(self):
        m = metrics_of(standard(self))[0]["A"]        # в файле нет short_term_investments
        self.assertIsNone(m["net_debt"])
        self.assertIn("краткосрочных вложений", m["why"]["net_debt"])
        e = Env(self)
        e.add(build("A", no_sti=False), 20)
        m2 = metrics_of(e, peers={})[0]["A"]
        self.assertAlmostEqual(m2["net_debt"], (100 - 350) * M)

    def test_no_price_gives_no_cap_and_no_multiples(self):
        e = Env(self)
        e.add(build("A"), None)
        m = metrics_of(e, peers={})[0]["A"]
        for k in ("cap", "cap_oi", "pe_ttm", "fcf_to_cap", "implied_eps"):
            self.assertIsNone(m[k], k)
        self.assertIn("нет цены", m["why"]["cap_oi"])

    def test_price_without_a_source_is_refused(self):
        e = Env(self)
        e.add(build("A"), 20, with_src=False)
        m = metrics_of(e, peers={})[0]["A"]
        self.assertIsNone(m["price"])
        self.assertIsNone(m["cap_oi"])
        self.assertIn("нет источника", m["why"]["price"])

    def test_non_positive_price_is_refused(self):
        e = Env(self)
        e.add(build("A"), 0)
        e.prices["A"] = 0
        e.src["A"] = "тест"
        m = metrics_of(e, peers={})[0]["A"]
        self.assertIsNone(m["price"])
        self.assertIsNone(m["cap_oi"])

    def test_shares_yoy_uses_the_last_quarter_that_has_shares(self):
        e = Env(self)
        e.add(build("A", refuse={(11, "shares_diluted")}), 20)     # как у AAPL: последний квартал без числа акций
        m = metrics_of(e, peers={})[0]["A"]
        self.assertEqual(m["shares_q"], "2026-06-30")
        self.assertAlmostEqual(m["shares_yoy"], 95 / 100 - 1)      # 2026-06-30 против 2025-06-30
        self.assertTrue(any("2026-06-30" in n for n in m["notes"]))

    def test_nothing_is_zero_filled_in_sums_when_a_quarter_is_missing(self):
        e = Env(self)
        e.add(build("A", drop={(10, "revenue")}), 20)
        m = metrics_of(e, peers={})[0]["A"]
        self.assertIsNone(m["rev_ttm"])
        self.assertIsNone(m["opm_ttm"])

    def test_company_refusal_is_named_not_filled(self):
        e = Env(self)
        e.add(refusal_file("A"), 20)
        m = metrics_of(e, peers={})[0]["A"]
        self.assertIn("20-F", m["refusal"])
        self.assertIn("не определено", m["selection"]["result"])
        self.assertIn("20-F", m["selection"]["result"])

    def test_too_few_quarters_is_a_refusal(self):
        e = Env(self)
        j = build("A")
        j["quarters"] = j["quarters"][-4:]
        e.add(j, 20)
        self.assertIn("меньше 5 кварталов", metrics_of(e, peers={})[0]["A"]["refusal"])

    def test_non_usd_money_is_not_a_number(self):
        e = Env(self)
        j = build("A")
        j["quarters"][-1]["fields"]["revenue"]["unit"] = "EUR"
        e.add(j, 20)
        m = metrics_of(e, peers={})[0]["A"]
        self.assertIsNone(m["rev_yoy"])
        self.assertIn("EUR", m["why"]["rev_yoy"] + m["why"]["rev_ttm"])

    def test_missing_file_for_a_watchlist_company_is_a_named_refusal(self):
        e = standard(self)
        m = metrics_of(e, ("A", "ZZZ"), peers={"A": ["P1", "P2"]})[0]["ZZZ"]
        self.assertIn("нет файла", m["refusal"])


class TestPeerMedianAndDrops(unittest.TestCase):
    def setUp(self):
        e = standard(self)
        e.add(build("PL", oi=[-5] * 12, ni=[-9] * 12, eps=[-0.1] * 12), 30)              # убыток
        e.add(build("PN", drop={(k, "operating_income") for k in range(12)}), 30)        # нет операционной прибыли
        e.add(build("PP"), None)                                                           # нет цены
        e.add(build("PS", refuse={(k, "shares_diluted") for k in range(12)}), 30)        # нет числа акций
        e.peers = {"A": ["P1", "P2", "PL", "PN", "PP", "PS", "NOFILE"]}
        self.m = metrics_of(e)[0]["A"]

    def test_median_uses_only_peers_that_have_the_number(self):
        # P1: 40*95/576, P2: 60*95/576 -- медиана двух = середина
        self.assertEqual(sorted(self.m["peer_names"]), ["P1", "P2"])
        self.assertAlmostEqual(self.m["peer_cap_oi"], (40 * 95 / 576 + 60 * 95 / 576) / 2)

    def test_each_dropped_peer_has_its_own_reason(self):
        r = {d["ticker"]: d["reason"] for d in self.m["peer_dropped"]}
        self.assertEqual(set(r), {"PL", "PN", "PP", "PS", "NOFILE"})
        self.assertIn("убыток", r["PL"])
        self.assertIn("нет операционной прибыли", r["PN"])
        self.assertIn("нет цены", r["PP"])
        self.assertIn("нет числа акций", r["PS"])
        self.assertIn("нет файла", r["NOFILE"])

    def test_a_dropped_peer_does_not_move_the_median(self):
        e = standard(self)
        e.add(build("PL", oi=[-5] * 12, ni=[-9] * 12, eps=[-0.1] * 12), 1)
        e.peers = {"A": ["P1", "P2", "PL"]}
        self.assertAlmostEqual(metrics_of(e)[0]["A"]["peer_cap_oi"], self.m["peer_cap_oi"])

    def test_the_company_itself_is_not_its_own_peer(self):
        e = standard(self)
        e.peers = {"A": ["A", "P1", "P2"]}
        self.assertEqual(sorted(metrics_of(e)[0]["A"]["peer_names"]), ["P1", "P2"])

    def test_dropped_peers_are_listed_in_the_card(self):
        e = standard(self)
        e.add(build("PL", oi=[-5] * 12, ni=[-9] * 12, eps=[-0.1] * 12), 30)
        e.peers = {"A": ["P1", "P2", "PL"]}
        rc, out = e.run(["A"])
        text = open(os.path.join(out, "CARD_A.md"), encoding="utf-8").read()
        self.assertIn("Выпали из выборки", text)
        self.assertIn("PL: убыток", text)


class TestCheaperThanEveryPeer(unittest.TestCase):
    def test_true_when_below_the_minimum_peer(self):
        self.assertIs(metrics_of(standard(self))[0]["A"]["cheaper_than_all"], True)

    def test_false_when_one_peer_is_cheaper(self):
        e = standard(self)
        e.add(build("P3"), 10)                    # cap_oi P3 = 10*95/576 < 20*95/576
        e.peers = {"A": ["P1", "P2", "P3"]}
        self.assertIs(metrics_of(e)[0]["A"]["cheaper_than_all"], False)

    def test_equal_to_the_minimum_is_not_cheaper(self):
        e = standard(self)
        e.add(build("P3"), 20)
        e.peers = {"A": ["P3", "P2"]}
        self.assertIs(metrics_of(e)[0]["A"]["cheaper_than_all"], False)

    def test_undefined_with_fewer_than_two_peers_in_the_calculation(self):
        e = standard(self)
        e.peers = {"A": ["P1"]}
        m = metrics_of(e)[0]["A"]
        self.assertIsNone(m["cheaper_than_all"])
        self.assertIn("меньше двух", m["why"]["cheaper_than_all"])
        e.peers = {"A": ["P1", "NOFILE"]}            # второй выпал: в расчёте один
        self.assertIsNone(metrics_of(e)[0]["A"]["cheaper_than_all"])

    def test_undefined_without_own_cap_oi(self):
        e = standard(self)
        e.prices.pop("A")
        self.assertIsNone(metrics_of(e)[0]["A"]["cheaper_than_all"])


class TestSelectionRule(unittest.TestCase):
    def sel(self, e):
        return metrics_of(e)[0]["A"]["selection"]

    def test_all_five_conditions_met_passes(self):
        s = self.sel(standard(self))
        self.assertEqual(s["result"], "проходит")
        self.assertEqual(s["conditions"], {"profitable": True, "rev_growth": True, "margin_drop_ok": True, "fcf_positive": True, "cheaper_20": True})

    def test_loss_alone_fails(self):
        e = standard(self)
        e.add(build("A", ni=[-1] * 12), 20)
        s = self.sel(e)
        self.assertIs(s["conditions"]["profitable"], False)
        self.assertEqual(s["result"], "не проходит")

    def test_growth_below_ten_percent_alone_fails(self):
        e = standard(self)
        e.add(build("A", rev=[1000] * 8 + [1090] * 4), 20)       # 4 кв.: 4360 против 4000 = +9 %
        s = self.sel(e)
        self.assertIs(s["conditions"]["rev_growth"], False)
        self.assertEqual(s["result"], "не проходит")
        self.assertEqual(s["failed"], ["rev_growth"])

    def test_growth_of_exactly_ten_percent_passes_the_threshold(self):
        e = standard(self)
        e.add(build("A", rev=[1000] * 8 + [1100] * 4, oi=[100] * 8 + [132] * 4), 20)
        self.assertIs(self.sel(e)["conditions"]["rev_growth"], True)

    def test_growth_rule_is_four_quarters_not_the_last_quarter(self):
        e = standard(self)
        # последний квартал +20 % г/г, но сумма 4 кв. = 4000 + 3*0 + 200 = +5 %: правило смотрит на 4 квартала
        e.add(build("A", rev=[1000] * 8 + [1000, 1000, 1000, 1200], oi=[100] * 8 + [100, 100, 100, 120]), 20)
        m = metrics_of(e)[0]["A"]
        self.assertAlmostEqual(m["rev_yoy"], 0.2)
        self.assertAlmostEqual(m["rev_growth_ttm"], 0.05)
        self.assertIs(m["selection"]["conditions"]["rev_growth"], False)
        # и наоборот: последний квартал +0 %, а за 4 кв. +15 %
        e.add(build("A", rev=[1000] * 8 + [1200, 1200, 1200, 1000], oi=[100] * 8 + [120, 120, 120, 100]), 20)
        m = metrics_of(e)[0]["A"]
        self.assertAlmostEqual(m["rev_yoy"], 0.0)
        self.assertIs(m["selection"]["conditions"]["rev_growth"], True)

    def test_margin_drop_of_more_than_one_point_alone_fails(self):
        e = standard(self)
        e.add(build("A", oi=[100] * 8 + [100] * 4), 20)           # 100/1200 = 8,3 % против 10 %: −1,7 п.п.
        s = self.sel(e)
        self.assertIs(s["conditions"]["margin_drop_ok"], False)
        self.assertEqual(s["result"], "не проходит")

    def test_margin_drop_of_exactly_one_point_passes_and_a_bit_more_fails(self):
        e = standard(self)
        e.add(build("A", oi=[100] * 8 + [108] * 4), 20)           # 108/1200 = 9,0 % против 10,0 %: ровно −1,0 п.п.
        self.assertIs(self.sel(e)["conditions"]["margin_drop_ok"], True)
        e.add(build("A", oi=[100] * 8 + [107] * 4), 20)           # 8,9 %: −1,08 п.п.
        self.assertIs(self.sel(e)["conditions"]["margin_drop_ok"], False)

    def test_a_small_margin_drop_is_allowed_and_equal_margin_too(self):
        e = standard(self)
        e.add(build("A", oi=[100] * 8 + [114] * 4), 20)           # 9,5 % против 10 %: −0,5 п.п.
        self.assertIs(self.sel(e)["conditions"]["margin_drop_ok"], True)
        e.add(build("A", oi=[100] * 8 + [120] * 4), 20)           # 10 % = 10 %
        self.assertIs(self.sel(e)["conditions"]["margin_drop_ok"], True)

    def test_free_cash_not_above_zero_alone_fails(self):
        e = standard(self)
        e.add(build("A", ocf=[30] * 12, capex=[-30] * 12), 20)    # 0 -- не «больше нуля»
        s = self.sel(e)
        self.assertIs(s["conditions"]["fcf_positive"], False)
        self.assertEqual(s["failed"], ["fcf_positive"])
        self.assertEqual(s["result"], "не проходит")
        e.add(build("A", ocf=[31] * 12, capex=[-30] * 12), 20)    # 4 млн USD: больше нуля, хотя 1 % прибыли -- это только предупреждение
        s = self.sel(e)
        self.assertIs(s["conditions"]["fcf_positive"], True)
        self.assertEqual(s["result"], "проходит")

    def test_free_cash_missing_is_undefined_not_a_pass(self):
        e = standard(self)
        e.add(build("A", drop={(9, "ocf")}), 20)
        s = self.sel(e)
        self.assertIsNone(s["conditions"]["fcf_positive"])
        self.assertTrue(s["result"].startswith("не определено"))
        self.assertIn("ocf", s["result"])

    def test_weak_cash_is_a_warning_not_a_condition(self):
        e = standard(self)
        e.add(build("A", ocf=[110] * 12), 20)                     # 4 * 80 = 320 при прибыли 400: ровно 80 % -- без предупреждения
        m = metrics_of(e)[0]["A"]
        self.assertFalse(any("слабо подтверждена" in n for n in m["notes"]))
        self.assertIs(m["cash_weak"], False)
        e.add(build("A", ocf=[105] * 12), 20)                     # 300 / 400 = 75,0 %
        m = metrics_of(e)[0]["A"]
        self.assertIs(m["cash_weak"], True)
        self.assertIn("прибыль слабо подтверждена деньгами: 75,0 %", m["notes"])
        self.assertEqual(m["selection"]["result"], "проходит")    # на отбор не влияет
        rc, out = e.run(["A"])
        self.assertIn("прибыль слабо подтверждена деньгами: 75,0 %", open(os.path.join(out, "CARD_A.md"), encoding="utf-8").read())
        self.assertIn("прибыль слабо подтверждена деньгами: 75,0 %", open(os.path.join(out, "SUMMARY.md"), encoding="utf-8").read())

    def test_no_warning_when_net_income_is_not_positive(self):
        e = standard(self)
        e.add(build("A", ni=[-1] * 12), 20)
        m = metrics_of(e)[0]["A"]
        self.assertIsNone(m["cash_weak"])
        self.assertFalse(any("слабо подтверждена" in n for n in m["notes"]))

    def test_discount_smaller_than_twenty_percent_alone_fails(self):
        e = standard(self)
        e.prices["A"] = 45                                         # cap_oi 45*95/576 = 7,42 против медианы 8,25: -10 %
        s = self.sel(e)
        self.assertIs(s["conditions"]["cheaper_20"], False)
        self.assertEqual(s["result"], "не проходит")

    def test_discount_of_exactly_twenty_percent_passes(self):
        e = standard(self)
        e.prices["A"] = 40                                         # медиана peers = 50 -> 40 ровно на 20 % ниже
        self.assertIs(self.sel(e)["conditions"]["cheaper_20"], True)

    def test_missing_data_is_undefined_not_a_pass_and_names_the_gap(self):
        e = standard(self)
        e.prices.pop("A")
        s = self.sel(e)
        self.assertTrue(s["result"].startswith("не определено (нет данных:"))
        self.assertIn("нет цены", s["result"])
        self.assertIsNone(s["conditions"]["cheaper_20"])

    def test_a_definite_no_beats_missing_data(self):
        e = standard(self)
        e.add(build("A", ni=[-1] * 12), 20)
        e.prices.pop("A")
        self.assertEqual(self.sel(e)["result"], "не проходит")

    def test_no_peer_list_makes_the_discount_condition_undefined(self):
        e = standard(self)
        e.peers = {}
        s = self.sel(e)
        self.assertIsNone(s["conditions"]["cheaper_20"])
        self.assertTrue(s["result"].startswith("не определено"))


def debt_env(tc, debt=1000):
    """A (цена 20) и конкуренты P1 (40), P2 (60), у всех: долг `debt`, деньги 300, вложения 50 -> чистый долг debt-350 млн USD."""
    e = Env(tc)
    for t, px in (("A", 20), ("P1", 40), ("P2", 60)):
        e.add(build(t, no_sti=False, debt=debt), px)
    e.peers = {"A": ["P1", "P2"]}
    return e


class TestPriceWithDebtBasis(unittest.TestCase):
    """cap_oi и ev_oi; сравнение на одном базисе; причина падения на «без долга»."""

    def test_both_multiples_and_net_debt_formula(self):
        m = metrics_of(debt_env(self))[0]["A"]
        self.assertAlmostEqual(m["net_debt"], 650 * M)                     # 1000 - (300 + 50)
        self.assertAlmostEqual(m["cap_oi"], 1900 / 576)
        self.assertAlmostEqual(m["ev"], 2550 * M)
        self.assertAlmostEqual(m["ev_oi"], 2550 / 576)

    def test_with_debt_basis_when_company_and_two_peers_have_ev_oi(self):
        m = metrics_of(debt_env(self))[0]["A"]
        self.assertEqual(m["basis"], "с долгом")
        self.assertIsNone(m["basis_note"])
        self.assertAlmostEqual(m["own_mult"], 2550 / 576)
        self.assertAlmostEqual(m["peer_mult"], (4450 / 576 + 6350 / 576) / 2)
        self.assertAlmostEqual(m["peer_ev_oi"], m["peer_mult"])
        self.assertAlmostEqual(m["disc_peer"], 2550 / ((4450 + 6350) / 2) - 1)

    def test_comparison_follows_the_debt_basis_not_cap_oi(self):
        # большой долг у A: по капитализации A на 60 % дешевле медианы, с долгом -- нет
        e = Env(self)
        e.add(build("A", no_sti=False, debt=5000), 20)
        e.add(build("P1", no_sti=False, debt=0), 40)
        e.add(build("P2", no_sti=False, debt=0), 60)
        e.peers = {"A": ["P1", "P2"]}
        m = metrics_of(e)[0]["A"]
        self.assertEqual(m["basis"], "с долгом")
        self.assertLess(m["cap_oi"] / m["peer_cap_oi"] - 1, -0.20)          # без долга было бы «да»
        self.assertGreater(m["disc_peer"], -0.20)
        self.assertIs(m["selection"]["conditions"]["cheaper_20"], False)

    def test_peer_without_ev_oi_drops_with_reason_and_stays_out_of_every_median(self):
        e = debt_env(self)
        e.add(build("P3"), 10)                                              # нет краткосрочных вложений -> нет ev_oi
        e.peers = {"A": ["P1", "P2", "P3"]}
        m = metrics_of(e)[0]["A"]
        self.assertEqual(m["basis"], "с долгом")
        self.assertEqual(sorted(m["peer_names"]), ["P1", "P2"])
        r = {d["ticker"]: d["reason"] for d in m["peer_dropped"]}
        self.assertIn("нет цены с учётом долга", r["P3"])
        self.assertIn("краткосрочных вложений", r["P3"])
        self.assertTrue(m["cheaper_than_all"])                              # P3 с ценой 10 не вошёл в минимум

    def test_falls_back_to_no_debt_basis_when_the_company_has_no_ev_oi(self):
        e = debt_env(self)
        e.add(build("A"), 20)                                               # у A нет вложений -> нет ev_oi
        m = metrics_of(e)[0]["A"]
        self.assertEqual(m["basis"], "без долга")
        self.assertIsNone(m["ev_oi"])
        self.assertIn("сравнение без учёта долга", m["basis_note"])
        self.assertIn("краткосрочных вложений", m["basis_note"])
        self.assertAlmostEqual(m["own_mult"], 1900 / 576)
        self.assertEqual(sorted(m["peer_names"]), ["P1", "P2"])              # на базисе «без долга» конкуренты возвращаются
        self.assertAlmostEqual(m["peer_mult"], (3800 / 576 + 5700 / 576) / 2)

    def test_falls_back_when_fewer_than_two_peers_have_ev_oi(self):
        e = debt_env(self)
        e.add(build("P2"), 60)                                              # у P2 нет ev_oi: остался один
        m = metrics_of(e)[0]["A"]
        self.assertEqual(m["basis"], "без долга")
        self.assertIn("минимум два", m["basis_note"])
        self.assertEqual(sorted(m["peer_names"]), ["P1", "P2"])

    def test_one_basis_for_the_company_and_all_peers_in_the_cheaper_than_all_check(self):
        e = debt_env(self)
        e.add(build("P3", no_sti=False, debt=0), 25)                        # cap_oi P3 = 25*95/576 = 4,12 > A 3,30, но ev_oi P3 = 3,52 < A 4,43
        e.peers = {"A": ["P1", "P2", "P3"]}
        m = metrics_of(e)[0]["A"]
        self.assertEqual(m["basis"], "с долгом")
        self.assertLess(m["cap_oi"], 25 * 95 / 576)
        self.assertGreater(m["ev_oi"], (25 * 95 - 350) / 576)               # ev_oi P3 = 2025/576 = 3,52 < ev_oi A = 4,43
        self.assertIs(m["cheaper_than_all"], False)                         # на долговом базисе A дороже P3

    def test_non_positive_enterprise_value_is_not_a_number(self):
        e = Env(self)
        e.add(build("A", no_sti=False, debt=0, cash=5000), 20)             # капитализация 1900 < денег 5050
        m = metrics_of(e, peers={})[0]["A"]
        self.assertIsNone(m["ev_oi"])
        self.assertIn("не положительна", m["why"]["ev_oi"])
        self.assertEqual(m["basis"], "без долга")

    def test_card_and_summary_carry_the_basis_next_to_the_numbers(self):
        e = debt_env(self)
        e.add(build("B"), 20)
        e.peers = {"A": ["P1", "P2"], "B": ["P1", "P2"]}
        rc, out = e.run(["A", "B"])
        a = open(os.path.join(out, "CARD_A.md"), encoding="utf-8").read()
        b = open(os.path.join(out, "CARD_B.md"), encoding="utf-8").read()
        self.assertIn("базис «с долгом»", a)
        self.assertIn("Базис сравнения с конкурентами: **с долгом**", a)
        self.assertIn("базис «без долга»", b)
        self.assertIn("Сравнение без учёта долга:", b)
        rows = {l.split(" | ")[0].lstrip("| "): l for l in open(os.path.join(out, "SUMMARY.md"), encoding="utf-8").read().splitlines() if l.startswith("| ")}
        self.assertIn(" с долгом ", rows["A"])
        self.assertIn("без долга (сравнение без учёта долга:", rows["B"])


class TestOneSamplePerSignature(unittest.TestCase):
    """Замечание аудита PR #1161, п. 7: медианы роста, маржи, цены к прибыли -- по той же выборке, что и медиана показателя цены."""

    def setUp(self):
        e = standard(self)
        e.add(build("P2", rev=[1000] * 8 + [1400] * 4, oi=[100] * 8 + [168] * 4), 60)                     # рост +40 %, маржа 12 %
        e.add(build("PL", rev=[1000] * 8 + [2000] * 4, oi=[-5] * 12, ni=[-9] * 12, eps=[-0.1] * 12), 30)   # убыток, рост +100 %
        e.add(build("PE", eps=[-0.1] * 12), 30)                                                           # в выборке, но цены к прибыли нет
        e.peers = {"A": ["P1", "P2", "PL", "PE"]}
        self.e = e
        self.m = metrics_of(e)[0]["A"]

    def test_a_dropped_peer_is_out_of_the_growth_margin_and_pe_medians_too(self):
        m = self.m
        self.assertEqual(sorted(m["peer_names"]), ["P1", "P2", "PE"])
        self.assertNotIn("PL", m["peer_names"])
        self.assertAlmostEqual(m["peer_growth"], 0.2)                       # по P1, P2, PE: 20 %, 40 %, 20 %; с PL (+100 %) было бы 30 %
        self.assertAlmostEqual(m["peer_margin"], 0.12)

    def test_a_peer_without_a_value_in_a_median_is_named(self):
        m = self.m
        self.assertEqual(m["peer_median_missing"]["peer_pe"], ["PE"])
        self.assertEqual(m["peer_median_missing"]["peer_growth"], [])
        self.assertAlmostEqual(m["peer_pe"], (10.0 + 15.0) / 2)
        rc, out = self.e.run(["A"])
        text = open(os.path.join(out, "CARD_A.md"), encoding="utf-8").read()
        self.assertIn("медиана «цена ÷ прибыль» считана без значений: PE", text)
        self.assertIn("(выборка: P1, P2, PE)", text)


class TestScenariosOnTheBasis(unittest.TestCase):
    def test_with_debt_price_is_multiple_times_profit_minus_net_debt_over_shares(self):
        m = metrics_of(debt_env(self))[0]["A"]
        rows, why_ = C.scenarios(m)
        self.assertIsNone(why_)
        by = {r["path"]: r for r in rows}
        nd, sh = 650.0, 95.0
        ev_oi, peer = 2550 / 576, (4450 / 576 + 6350 / 576) / 2
        for path, k in (("−⅓", 2 / 3), ("без изменений", 1.0), ("+15 % в год", 1.15 ** 2), ("+30 % в год", 1.3 ** 2)):
            oi2 = 576 * k
            self.assertAlmostEqual(by[path]["own"], (ev_oi * oi2 - nd) / sh, places=6)
            self.assertAlmostEqual(by[path]["peer"], (peer * oi2 - nd) / sh, places=6)
        self.assertAlmostEqual(by["без изменений"]["own"], 20.0, places=6)    # без изменений -> нынешняя цена
        self.assertAlmostEqual(by["−⅓"]["own"], (2550 / 576 * 384 - 650) / 95, places=6)

    def test_no_debt_basis_keeps_the_plain_formula_and_is_labelled(self):
        e = debt_env(self)
        e.add(build("A"), 20)
        rc, out = e.run(["A"])
        text = open(os.path.join(out, "CARD_A.md"), encoding="utf-8").read()
        sec = text[text.index(C.SECTIONS[3]):text.index(C.SECTIONS[4])]
        self.assertIn("«без долга»", sec)
        self.assertIn("множитель × операционная прибыль ÷ число акций", sec)
        rc, out = debt_env(self).run(["A"])
        sec = open(os.path.join(out, "CARD_A.md"), encoding="utf-8").read()
        sec = sec[sec.index(C.SECTIONS[3]):sec.index(C.SECTIONS[4])]
        self.assertIn("− чистый долг) ÷ число акций", sec)


class TestLatestFileNotAfterAsOf(unittest.TestCase):
    def test_picks_the_newest_not_after_as_of(self):
        e = Env(self)
        for d in ("2026-06-30", "2026-12-18", "2027-01-05"):
            e.add(build("A"), 20, date=d)
        for as_of, want in (("2026-12-18", "A_2026-12-18.json"), ("2026-12-30", "A_2026-12-18.json"), ("2026-08-01", "A_2026-06-30.json")):
            j, reason = C.load_quarterly(e.q, "A", as_of)
            self.assertEqual(j["_file"], want, as_of)

    def test_only_later_files_is_a_named_refusal(self):
        e = Env(self)
        e.add(build("A"), 20, date="2027-01-05")
        j, reason = C.load_quarterly(e.q, "A", "2026-12-18")
        self.assertIsNone(j)
        self.assertIn("более поздние", reason)

    def test_ticker_prefix_of_another_ticker_is_not_matched(self):
        e = Env(self)
        e.add(build("AB"), 20)
        j, reason = C.load_quarterly(e.q, "A", AS_OF)
        self.assertIsNone(j)

    def test_dash_ticker_and_wrong_ticker_inside_a_file(self):
        e = Env(self)
        e.add(build("BRK-B"), 20)
        self.assertEqual(C.load_quarterly(e.q, "BRK-B", AS_OF)[0]["ticker"], "BRK-B")
        j = build("X")
        with open(os.path.join(e.q, "Y_%s.json" % AS_OF), "w", encoding="utf-8") as fh:
            json.dump(j, fh)                                    # файл Y, внутри тикер X
        got, reason = C.load_quarterly(e.q, "Y", AS_OF)
        self.assertIsNone(got)
        self.assertIn("другой тикер", reason)


class TestPeersFixed(unittest.TestCase):
    def test_fixed_list_replaces_the_peers_file_entirely_and_names_its_source(self):
        e = standard(self)
        e.add(build("P3"), 80)
        e.peers = {"A": ["P1", "P2"]}
        ms, sp, w = metrics_of(e, fixed={"A": {"peers": ["P3", "P2"], "source": "список архитектора"}})
        m = ms["A"]
        self.assertEqual(sorted(m["peer_names"]), ["P2", "P3"])
        self.assertNotIn("P1", m["peer_names"] + [d["ticker"] for d in m["peer_dropped"]])
        self.assertIn("список архитектора", m["peer_source"])
        self.assertIn("--peers-fixed", m["peer_source"])

    def test_tickers_not_in_fixed_keep_the_peers_file_list(self):
        e = standard(self)
        e.add(build("B"), 20)
        e.peers = {"A": ["P1", "P2"], "B": ["P1", "P2"]}
        ms = metrics_of(e, ("A", "B"), fixed={"A": {"peers": ["P2"], "source": "s"}})[0]
        self.assertEqual(ms["A"]["peer_names"], ["P2"])
        self.assertEqual(sorted(ms["B"]["peer_names"]), ["P1", "P2"])
        self.assertIn("тест-граф", ms["B"]["peer_source"])

    def test_source_reaches_the_card(self):
        e = standard(self)
        rc, out = e.run(["A"], fixed={"A": {"peers": ["P1", "P2"], "source": "вручную, оператор 18.12"}})
        self.assertIn("вручную, оператор 18.12", open(os.path.join(out, "CARD_A.md"), encoding="utf-8").read())


class TestScenarios(unittest.TestCase):
    def setUp(self):
        self.m = metrics_of(standard(self))[0]["A"]

    def test_arithmetic_of_every_row(self):
        rows, why_ = C.scenarios(self.m)
        self.assertIsNone(why_)
        by = {r["path"]: r for r in rows}
        self.assertEqual(len(rows), 4)
        # собственный множитель: цена = цена * k, где k -- кратность операционной прибыли через 2 года
        for path, k in (("−⅓", 2 / 3), ("без изменений", 1.0), ("+15 % в год", 1.15 ** 2), ("+30 % в год", 1.3 ** 2)):
            self.assertAlmostEqual(by[path]["oi2"], 576 * M * k)
            self.assertAlmostEqual(by[path]["own"], 20 * k, places=6)
            self.assertAlmostEqual(by[path]["own_pct"], k - 1, places=6)
            # медиана конкурентов: P1/P2 при тех же прибыли и числе акций стоят 40 и 60 -> «медианная» цена 50
            self.assertAlmostEqual(by[path]["peer"], 50 * k, places=6)
            self.assertAlmostEqual(by[path]["peer_pct"], 50 * k / 20 - 1, places=6)

    def test_share_count_is_the_last_known_not_a_forecast(self):
        rows, _ = C.scenarios(self.m)
        r = [x for x in rows if x["path"] == "без изменений"][0]
        self.assertAlmostEqual(r["own"] * 95e6, self.m["cap_oi"] * self.m["oi_ttm"])

    def test_no_cap_oi_is_a_refusal_with_a_reason(self):
        e = standard(self)
        e.prices.pop("A")
        m = metrics_of(e)[0]["A"]
        rows, why_ = C.scenarios(m)
        self.assertIsNone(rows)
        self.assertIn("нет показателя цены", why_)
        self.assertIn("нет цены", why_)

    def test_no_peer_median_refuses_only_the_peer_column(self):
        e = standard(self)
        e.peers = {}
        rows, _ = C.scenarios(metrics_of(e)[0]["A"])
        self.assertTrue(all(r["peer"] is None and r["peer_pct"] is None for r in rows))
        self.assertTrue(all(r["own"] is not None for r in rows))


class TestCardAndOutputs(unittest.TestCase):
    def run_std(self):
        e = standard(self)
        e.add(build("L", ni=[-9] * 12, oi=[-5] * 12, eps=[-0.1] * 12), 10)
        e.add(refusal_file("F"), 5)
        e.peers = {"A": ["P1", "P2"], "L": ["P1", "P2"], "F": ["P1", "P2"]}
        rc, out = e.run(["L", "F", "A"])
        return e, rc, out

    def test_all_files_are_written_one_card_per_company(self):
        e, rc, out = self.run_std()
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(os.listdir(out)), ["CARD_A.md", "CARD_F.md", "CARD_L.md", "SUMMARY.md", "metrics.json"])

    def test_card_has_five_sections_in_the_approved_order(self):
        e, rc, out = self.run_std()
        for t in ("A", "L", "F"):                      # и для отказа, и для убыточной -- тот же порядок
            text = open(os.path.join(out, "CARD_%s.md" % t), encoding="utf-8").read()
            idx = [text.find(h) for h in C.SECTIONS]
            self.assertTrue(all(i >= 0 for i in idx), (t, idx))
            self.assertEqual(idx, sorted(idx), t)
            self.assertEqual(text.count("\n## "), 5, t)
            self.assertLess(idx[-1], text.find("### Предупреждения"), t)
            self.assertLess(text.find("### Предупреждения"), text.find("### Документы SEC"), t)

    def test_section_names_match_the_approved_wording(self):
        self.assertEqual([h.split(". ", 1)[1] for h in C.SECTIONS],
                         ["8 кварталов", "Отрасль и рынок", "Что заложено в цене", "Сценарии на 2 года", "Вехи к следующему отчёту"])

    def test_eight_quarter_table_has_eight_rows_and_the_nine_columns(self):
        e, rc, out = self.run_std()
        text = open(os.path.join(out, "CARD_A.md"), encoding="utf-8").read()
        sec = text[text.index(C.SECTIONS[0]):text.index(C.SECTIONS[1])]
        rows = [l for l in sec.splitlines() if l.startswith("| 20")]
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[0].count("|"), 10)
        self.assertIn("2026-09-30", rows[-1])
        self.assertIn("2024-12-31", rows[0])

    def test_what_is_seen_follows_the_numbers(self):
        m = metrics_of(standard(self))[0]["A"]
        s = C.what_is_seen(m)
        self.assertTrue(2 <= len(s) <= 4)
        text = "\n".join(s)
        self.assertIn("ускоряется", text)                       # 20 % против 0 % годом раньше
        self.assertIn("выросла на 2,0 п.п.", text)              # 12 % против 10 %
        self.assertIn("меньше на 5,0 %", text)                  # 95 против 100
        self.assertIn("больше чистой прибыли", text)            # 480 против 400

    def test_what_is_seen_flips_the_words_when_the_numbers_flip(self):
        e = Env(self)
        e.add(build("A", rev=[1000] * 4 + [1200] * 4 + [1250] * 4, oi=[100] * 8 + [100] * 4, sh=[100] * 8 + [105] * 4,
                    ocf=[50] * 12, capex=[-30] * 12), 20)
        text = "\n".join(C.what_is_seen(metrics_of(e, peers={})[0]["A"]))
        self.assertIn("замедляется", text)                      # 1250/1200 = 4,2 % против 1200/1000 = 20 %
        self.assertIn("упала", text)
        self.assertIn("больше на 5,0 %", text)
        self.assertIn("меньше чистой прибыли", text)

    def test_price_section_has_implied_eps_and_the_forward_caveat(self):
        e, rc, out = self.run_std()
        text = open(os.path.join(out, "CARD_A.md"), encoding="utf-8").read()
        sec = text[text.index(C.SECTIONS[2]):text.index(C.SECTIONS[3])]
        self.assertIn("1,05 USD", sec)                          # 20 / 19,1
        self.assertIn("ниже фактической", sec)                  # -73,8 %
        self.assertIn("74 %", sec)
        self.assertIn("вперёд", sec)
        self.assertIn("прошлая", sec)

    def test_milestones_thresholds(self):
        m = metrics_of(standard(self))[0]["A"]
        text = "\n".join(C.milestones(m))
        self.assertIn("не ниже 10,0 % (порог отбора); сейчас +20,0 %", text)
        self.assertIn("упала не больше чем на 1,0 п.п.", text)
        self.assertIn("оставаться больше нуля; сейчас 480 млн USD", text)
        self.assertIn("не ниже 80 % чистой прибыли", text)      # сейчас 120 %
        self.assertIn("не выше 46 дн.", text)
        self.assertIn("не растёт", text)
        self.assertIn("Дата следующего отчёта: в данных нет.", text)

    def test_milestone_below_eighty_percent_says_get_above(self):
        e = Env(self)
        e.add(build("A", ocf=[60] * 12), 20)                    # свободные деньги 4 * 30 = 120 при прибыли 400 -> 30 % (< 80 %)
        text = "\n".join(C.milestones(metrics_of(e, peers={})[0]["A"]))
        self.assertIn("выйти выше 80 %", text)

    def test_sp_flags_missing_make_the_market_block_a_named_refusal(self):
        e = standard(self)
        rc, out = e.run(["A"], sp=None)
        text = open(os.path.join(out, "CARD_A.md"), encoding="utf-8").read()
        self.assertIn("не задан --sp-fwd", text)
        self.assertIn("нет данных: Какой прибыли" if False else "нет данных", text)
        sec = text[text.index(C.SECTIONS[2]):text.index(C.SECTIONS[3])]
        self.assertIn("нет данных", sec)
        self.assertNotIn("USD соответствует", sec)

    def test_sp_numbers_without_a_source_are_refused(self):
        e = standard(self)
        ms, sp, w = metrics_of(e, sp=(17.5, 19.1, ""))
        self.assertFalse(sp["ok_10y"])
        self.assertIsNone(ms["A"]["implied_eps"])
        self.assertIn("не задан --sp-source", sp["why_10y"])

    def test_sec_documents_and_notes_close_the_card(self):
        e, rc, out = self.run_std()
        text = open(os.path.join(out, "CARD_A.md"), encoding="utf-8").read()
        tail = text[text.index("### Предупреждения"):]
        self.assertIn("0000000065-26-000011", tail)             # accession последнего квартала A (ord('A') = 65)

    def test_no_python_none_or_nan_leaks_into_text(self):
        e, rc, out = self.run_std()
        for fn in os.listdir(out):
            if fn.endswith(".md"):
                text = open(os.path.join(out, fn), encoding="utf-8").read()
                for bad in ("None", "nan", "inf", "%s"):
                    self.assertNotIn(bad, text, (fn, bad))

    def test_summary_block_and_sort_order(self):
        e = standard(self)
        e.add(build("W"), 30)                                    # тоже проходит, но разница меньше: цена 30 против медианы 50
        e.add(build("N", rev=[1000] * 12), 20)                    # рост 0 % -> не проходит, но прибыльная
        e.add(build("L", ni=[-9] * 12, oi=[-5] * 12, eps=[-0.1] * 12), 10)
        e.add(refusal_file("F"), 5)
        e.peers = {t: ["P1", "P2"] for t in "AWNLF"}
        rc, out = e.run(["L", "N", "F", "W", "A"])
        text = open(os.path.join(out, "SUMMARY.md"), encoding="utf-8").read()
        head = text.split("\n")
        i = head.index("## ДЛЯ ОПЕРАТОРА")
        block = [l for l in head[i + 1:i + 6] if l.startswith("- ")]
        self.assertEqual(len(block), 3)
        self.assertIn("проходит 2, не проходит 2, не определено 1", block[1])
        order = [l.split(" | ")[0].lstrip("| ") for l in head if l.startswith("| ") and not l.startswith("| Компания") and not l.startswith("|---")]
        self.assertEqual(order, ["A", "W", "N", "L", "F"])      # проходят (A глубже), прибыльная, вне ядра, отказ
        self.assertEqual(text.count("| Компания |"), 1)
        hdr = [l for l in head if l.startswith("| Компания")][0]
        self.assertEqual(hdr.count("|") - 1, 13)
        for l in head:
            if l.startswith("| ") and not l.startswith("|---"):
                self.assertEqual(l.count("|"), 14, l)

    def test_summary_refusal_row_names_the_reason(self):
        e, rc, out = self.run_std()
        text = open(os.path.join(out, "SUMMARY.md"), encoding="utf-8").read()
        row = [l for l in text.splitlines() if l.startswith("| F ")][0]
        self.assertIn("20-F", row)
        self.assertIn("не определено", row)

    def test_metrics_json_has_provenance_for_numbers(self):
        e, rc, out = self.run_std()
        j = json.load(open(os.path.join(out, "metrics.json"), encoding="utf-8"))
        a = j["companies"]["A"]
        self.assertIn("0000000065-26-000011", a["sources"]["rev_yoy"])
        self.assertTrue(any(s.startswith("цена: тест") for s in a["sources"]["cap"]))
        self.assertEqual(a["price_source"], "тест: закрытие 2026-12-17")
        for k in ("rev_yoy", "oi_ttm", "fcf_ttm", "cap_oi", "pe_ttm", "shares_yoy", "fcf_to_cap"):
            self.assertTrue(a["sources"].get(k), k)
        self.assertEqual(j["meta"]["sp500"]["source"], "тест: FactSet 2026-12-04")
        self.assertIn("P1", a["peer_names"])
        for k, v in a.items():                                   # у каждого None есть причина
            if v is None and k in ("net_debt",):
                self.assertIn(k, a["why"])

    def test_every_none_metric_has_a_reason(self):
        e = Env(self)
        e.add(build("A", drop={(9, "ocf"), (11, "receivables")}, refuse={(11, "eps_diluted")}), None)
        m = metrics_of(e, peers={})[0]["A"]
        keys = ("rev_yoy", "rev_yoy_prev", "rev_ttm", "oi_ttm", "opm_ttm", "opm_ttm_prev", "oi_growth", "opm_q", "eps_ttm", "eps_ttm_prev",
                "eps_growth", "eps_run", "ni_ttm", "fcf_ttm", "fcf_to_ni", "capex_to_ocf", "dso", "dso_prev", "shares", "shares_yoy", "cap",
                "net_debt", "pe_ttm", "pe_run", "cap_oi", "cap_oi_run", "fcf_to_cap", "implied_eps", "implied_vs_ttm")
        nones = [k for k in keys if m.get(k) is None]
        self.assertGreater(len(nones), 5)
        for k in nones:
            self.assertTrue(m["why"].get(k), k)

    def test_bad_as_of_and_bad_inputs_exit_two_and_write_nothing(self):
        e = standard(self)
        argv = e.args(["A"])
        argv[1] = "18.12.2026"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(C.main(argv), 2)
        self.assertFalse(os.path.exists(os.path.join(e.d, "out")))
        argv = e.args(["A"])
        argv[argv.index("--prices") + 1] = os.path.join(e.d, "нет.json")
        with contextlib.redirect_stderr(err):
            self.assertEqual(C.main(argv), 2)
        self.assertFalse(os.path.exists(os.path.join(e.d, "out")))

    def test_watchlist_without_ticker_column_is_an_error(self):
        e = standard(self)
        argv = e.args(["A"])
        w = argv[argv.index("--watchlist") + 1]
        open(w, "w", encoding="utf-8").write("symbol\nA\n")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(C.main(argv), 2)

    def test_the_tool_does_not_touch_the_network_or_notifications(self):
        src = open(os.path.join(REPO, "tools", "core2_cards.py"), encoding="utf-8").read()
        for bad in ("urllib", "requests", "socket", "telegram", "http.client", "subprocess", "notify"):
            self.assertNotIn("import " + bad, src, bad)
            self.assertNotIn("from " + bad, src, bad)


class TestDebtReaderV1372(unittest.TestCase):
    """(#1372) Пять случаев словами рядом с долгом; нет строк долга -- ноль не подставляется, написано «считаю без долга»."""

    def cell(self, **kw):
        return {"fields": {"debt_total": kw}}

    def test_five_cases_are_told_in_words(self):
        full = C.debt_reading(self.cell(value=1e9, unit="USD", state="debt", basis={"kind": "face_lines_sum"}))
        self.assertEqual(full["case"], "full")
        self.assertIn("сумма строк долга", full["text"])
        oth = C.debt_reading(self.cell(value=1e9, unit="USD", state="debt", current_part_may_be_in_other=[
            {"line": "Accrued expenses and other", "tag": "X", "shown": 1, "reason": "other_current_liabilities_line_on_balance"}]))
        self.assertEqual(oth["case"], "current_may_be_in_other")
        self.assertIn("«Accrued expenses and other»", oth["text"])
        noline = C.debt_reading(self.cell(refusal={"reason": "r", "name": "no_debt_line_on_balance", "state": "no_debt_line_on_balance"}))
        self.assertEqual(noline["case"], "no_debt_line_on_balance")
        self.assertIn("не «долга нет»", noline["text"])
        none = C.debt_reading(self.cell(value=0, unit="USD", state="no_debt"))
        self.assertEqual(none["case"], "no_debt")
        nf = C.debt_reading(self.cell(refusal={"reason": "тест: нет факта", "name": "debt_not_found"}))
        self.assertEqual(nf["case"], "not_found")
        self.assertIn("тест: нет факта", nf["text"])

    def test_label_reason_is_told(self):
        r = C.debt_reading(self.cell(value=1e9, unit="USD", state="debt", current_part_may_be_in_other=[
            {"line": "Long-term debt, net of current portion", "reason": "label_says_current_portion_exists"}]))
        self.assertIn("подпись строки", r["text"])

    def test_old_file_without_new_fields_reads_as_before(self):
        self.assertEqual(C.debt_reading(self.cell(value=5e8, unit="USD"))["case"], "full")
        self.assertEqual(C.debt_reading(self.cell(refusal="старый отказ строкой"))["case"], "not_found")
        old_flag = C.debt_reading(self.cell(value=5e8, unit="USD", current_part_may_be_in_other=[{"line": "Other", "tag": "T", "shown": 1}]))
        self.assertEqual(old_flag["case"], "current_may_be_in_other")

    def test_no_debt_line_does_not_put_zero_and_says_so_in_card_and_notes(self):
        e = Env(self)
        j = build("A", no_sti=False)
        j["quarters"][-1]["fields"]["debt_total"] = {"refusal": {"field": "debt_total", "quarter": "x", "reason": "нет строк", "name": "no_debt_line_on_balance",
                                                                "state": "no_debt_line_on_balance"}}
        e.add(j, 20)
        m = metrics_of(e, peers={})[0]["A"]
        self.assertIsNone(m["net_debt"])
        self.assertIsNone(m["ev_oi"])
        self.assertIn("на балансе нет строк долга, считаю без долга", m["why"]["net_debt"])
        self.assertTrue(any("на балансе нет строк долга, считаю без долга" in n for n in m["notes"]))
        self.assertEqual(m["debt_reading"]["case"], "no_debt_line_on_balance")

    def test_card_shows_the_reading_next_to_net_debt(self):
        e = standard(self)
        rc, out = e.run(["A"])
        card = open(os.path.join(out, "CARD_A.md"), encoding="utf-8").read()
        self.assertIn("Что за число долга", card)
        self.assertIn("полный долг", card)


if __name__ == "__main__":
    unittest.main()
