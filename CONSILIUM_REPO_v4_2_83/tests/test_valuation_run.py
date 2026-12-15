"""tools/valuation.py + tools/valuation_gather.py: сбор входов, машинный выход, блок для человека, защита публикации, пересчёт на цену,
команда и «место в списке» по закону DECISION_2026-12-08_VALUATION_RULES_v4 (редакция 4). Часть 2 задачи #669.

Всё на синтетике, без сети, ИИ не вызывается. Пины проверяют СВОЙСТВО (число сходится с независимым ручным расчётом по закону,
отказ вместо подстановки, граница -- ровно), а не форму. К каждому пину есть мутация v4-127.. в tools/mutation_probe.py.
Чистые правила (valuation_v4.py) проверяет test_valuation_v4.py; здесь -- их сборка в работающую команду.
"""
import copy
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))

import valuation as VAL    # noqa: E402
import valuation_gather as G    # noqa: E402
import valuation_rank as RANK    # noqa: E402
import valuation_v4 as V    # noqa: E402
NO_TREE = os.path.join(tempfile.gettempdir(), "consilium_no_addendum_root_does_not_exist")    # дерево без файла дополнения 1: тест не зависит от того, слит ли файл; передаётся явным параметром, глобалей нет
NO_AD = G.addendum_info(root=NO_TREE)
NO_AD2 = G.addendum2_info(root=NO_TREE)    # то же для дополнения 2: состояние замка задано явно, наличие файла закона в настоящем дереве на тесты не влияет
NO_AD3 = G.addendum3_info(root=NO_TREE)    # дополнение 3 (проект): состояние замка задано явно, файл в настоящем дереве на тесты не влияет


def build_inputs(*a, **k):
    k.setdefault("addendum", NO_AD)
    k.setdefault("addendum2", NO_AD2)
    k.setdefault("addendum3", NO_AD3)
    return G.build_inputs(*a, **k)


def can_publish(R, text=None):
    return VAL.can_publish(R, text, root=NO_TREE)

AS_OF = "2026-12-08"
YEARS = [2020, 2021, 2022, 2023, 2024, 2025]
M = 1_000_000


def end(y):
    return "%d-12-31" % y


def accn(y):
    return "0000000001-%02d-%06d" % ((y + 1) % 100, y)


def filed(y):
    return "%d-02-20" % (y + 1)


def fact_rows(vals, unit="USD", duration=True, filed_fn=filed, accn_fn=accn, form="10-K"):
    out = []
    for y, v in vals.items():
        r = {"end": end(y), "val": v, "accn": accn_fn(y), "fy": y, "fp": "FY", "form": form, "filed": filed_fn(y)}
        if duration:
            r["start"] = "%d-01-01" % y
        out.append(r)
    return {"units": {unit: out}}


def make_facts(extra=None, drop=(), **over):
    """Устойчивая прибыль: 10 млн акций, чистая прибыль 10…15 млн, поток 15 млн, баланс по годам разный."""
    us = {
        "RevenueFromContractWithCustomerExcludingAssessedTax": fact_rows(dict(zip(YEARS, [100 * M, 110 * M, 121 * M, 133 * M, 146 * M, 161 * M]))),
        "CostOfRevenue": fact_rows(dict(zip(YEARS, [60 * M, 64 * M, 70 * M, 76 * M, 84 * M, 92 * M]))),
        "OperatingIncomeLoss": fact_rows(dict(zip(YEARS, [9 * M, 10 * M, 11 * M, 12 * M, 13 * M, 14 * M]))),
        "NetIncomeLoss": fact_rows(dict(zip(YEARS, [10 * M, 11 * M, 12 * M, 13 * M, 14 * M, 15 * M]))),
        "NetCashProvidedByUsedInOperatingActivities": fact_rows({y: 18 * M for y in YEARS}),
        "PaymentsToAcquirePropertyPlantAndEquipment": fact_rows({y: 3 * M for y in YEARS}),
        "WeightedAverageNumberOfDilutedSharesOutstanding": fact_rows({y: 10 * M for y in YEARS}, unit="shares"),
        "Assets": fact_rows(dict(zip(YEARS, [200 * M, 210 * M, 220 * M, 230 * M, 240 * M, 250 * M])), duration=False),
        "LiabilitiesCurrent": fact_rows(dict(zip(YEARS, [50 * M, 52 * M, 54 * M, 56 * M, 58 * M, 60 * M])), duration=False),
        "Liabilities": fact_rows({y: 80 * M for y in YEARS}, duration=False),
        "CashAndCashEquivalentsAtCarryingValue": fact_rows({y: 30 * M for y in YEARS}, duration=False),
        "ShortTermInvestments": fact_rows({y: 20 * M for y in YEARS}, duration=False),
        "LongTermDebt": fact_rows({y: 40 * M for y in YEARS}, duration=False),
    }
    for k in drop:
        us.pop(k, None)
    us.update(over)
    if extra:
        us.update(extra)
    return {"facts": {"us-gaap": us}}


def make_subs(sic="7372", tenk_filed=None, extra_forms=()):
    forms = [("10-K", tenk_filed or filed(2025), accn(2025), end(2025)), ("10-Q", "2026-04-30", "0000000001-26-000101", "2026-03-31"),
             ("10-Q", "2026-07-30", "0000000001-26-000102", "2026-06-30")] + list(extra_forms)
    r = {"form": [f[0] for f in forms], "filingDate": [f[1] for f in forms], "accessionNumber": [f[2] for f in forms], "reportDate": [f[3] for f in forms]}
    return {"sic": sic, "sicDescription": "тест", "filings": {"recent": r}}


def make_rows(price=15.0, splits=()):
    rows = {end(y): (10.0 + (y - 2020), 1.0) for y in YEARS}
    rows["2026-12-07"] = (price, 1.0)
    for d, f in splits:
        rows[d] = (rows.get(d, (price, 1.0))[0], f)
    return rows


def inputs(price=15.0, facts=None, subs=None, rows=None, exchange="NASDAQ", ticker="TST", splits=()):
    return build_inputs(ticker, AS_OF, facts if facts is not None else make_facts(), subs if subs is not None else make_subs(),
                          rows if rows is not None else make_rows(price, splits), exchange)


def loss_facts():
    """Без устойчивой прибыли: убыток во всех годах, выручка мала, деньги тратятся."""
    return make_facts(
        NetIncomeLoss=fact_rows(dict(zip(YEARS, [-5 * M, -6 * M, -7 * M, -8 * M, -9 * M, -10 * M]))),
        OperatingIncomeLoss=fact_rows(dict(zip(YEARS, [-4 * M, -5 * M, -6 * M, -7 * M, -8 * M, -9 * M]))),
        NetCashProvidedByUsedInOperatingActivities=fact_rows({y: -8 * M for y in YEARS}),
        RevenueFromContractWithCustomerExcludingAssessedTax=fact_rows(dict(zip(YEARS, [10 * M, 12 * M, 15 * M, 19 * M, 24 * M, 30 * M]))),
        CostOfRevenue=fact_rows(dict(zip(YEARS, [6 * M, 7 * M, 8 * M, 9 * M, 10 * M, 11 * M]))),
        WeightedAverageNumberOfDilutedSharesOutstanding=fact_rows(dict(zip(YEARS, [8 * M, 8 * M, 9 * M, 9 * M, 10 * M, 10 * M])), unit="shares"))


def run(I):
    return VAL.compute(I)


def A(price=15.0, **kw):
    return run(inputs(price, **kw))


# ----------------------------------------------------------------------------- п. 0.3, 0.9: сбор входов

class TestGatherRules(unittest.TestCase):
    def test_every_input_carries_source_period_tag_and_document(self):
        I = inputs()
        n = 0
        for name, lst in I["series"].items():
            for x in lst:
                if G.is_ref(x):
                    continue
                n += 1
                for k in ("source", "period", "tag", "accn", "filed", "unit", "input"):
                    self.assertTrue(x.get(k), "%s: нет поля %s" % (name, k))
                self.assertTrue(x["tag"].startswith("us-gaap:"))
        self.assertGreater(n, 50)
        for k in ("cash", "debt"):
            self.assertTrue(I[k]["accn"] and I[k]["tag"] and I[k]["period"] and I[k]["components"])
        self.assertEqual((I["price"]["source"], I["price"]["date"]), ("Tiingo", "2026-12-07"))
        self.assertEqual(I["table"]["sha256"], G.table_info()["sha256"])

    def test_latest_filed_document_wins_per_year(self):
        rows = fact_rows({2025: 15 * M})
        rows["units"]["USD"].append(dict(rows["units"]["USD"][0], val=99 * M, accn="0000000002-26-000009", filed="2026-06-01"))
        I = inputs(facts=make_facts(NetIncomeLoss=rows))
        x = I["series"]["net_income"][0]
        self.assertEqual((x["value"], x["accn"]), (99 * M, "0000000002-26-000009"))

    def test_amendment_and_future_filings_are_not_used(self):
        rows = fact_rows({2025: 15 * M})
        rows["units"]["USD"] += [dict(rows["units"]["USD"][0], val=77 * M, form="10-K/A", filed="2026-06-01", accn="A1"),
                                 dict(rows["units"]["USD"][0], val=88 * M, filed="2026-12-09", accn="A2")]
        x = inputs(facts=make_facts(NetIncomeLoss=rows))["series"]["net_income"][0]
        self.assertEqual(x["value"], 15 * M)

    def test_quarterly_duration_is_not_a_fiscal_year(self):
        rows = fact_rows({2025: 15 * M})
        rows["units"]["USD"].append(dict(rows["units"]["USD"][0], val=1 * M, start="2025-10-01", accn="Q"))
        self.assertEqual(inputs(facts=make_facts(NetIncomeLoss=rows))["series"]["net_income"][0]["value"], 15 * M)

    def test_missing_line_is_a_named_refusal_never_zero(self):
        I = inputs(facts=make_facts(drop=("CostOfRevenue",)))
        for x in I["series"]["cost_of_revenue"]:
            self.assertEqual(x["refused"], "NOT_READ")
            self.assertNotIn("value", x)

    def test_series_never_stitched_from_two_tags(self):
        a = fact_rows({2024: 140 * M, 2025: 150 * M})
        b = fact_rows({2020: 80 * M, 2021: 90 * M, 2022: 100 * M, 2023: 110 * M, 2024: 140 * M, 2025: 150 * M})
        f = make_facts(RevenueFromContractWithCustomerExcludingAssessedTax=a, Revenues=b)
        s = G.series(f, "revenue", [end(y) for y in reversed(YEARS)], AS_OF)
        self.assertEqual({x["tag"] for x in s if "tag" in x}, {"us-gaap:Revenues"})
        f2 = make_facts(RevenueFromContractWithCustomerExcludingAssessedTax=fact_rows({2025: 150 * M}), Revenues=fact_rows({2024: 90 * M}))
        s2 = G.series(f2, "revenue", [end(2025), end(2024)], AS_OF)
        self.assertNotIn("value", s2[1])      # 2024 есть только в другом показателе: чужой ряд не подклеивается

    def test_net_income_without_common_line_is_marked(self):
        f = make_facts(drop=("NetIncomeLoss",), ProfitLoss=fact_rows(dict(zip(YEARS, [10 * M] * 6))))
        x = inputs(facts=f)["series"]["net_income"][0]
        self.assertEqual(x["tag"], "us-gaap:ProfitLoss")
        self.assertIn("чистая прибыль компании", x["note"])

    def test_cash_needs_both_parts(self):
        c = inputs()["cash"]
        self.assertEqual(c["value"], 50 * M)
        c = inputs(facts=make_facts(drop=("ShortTermInvestments",)))["cash"]
        self.assertEqual(c["refused"], "CASH_UNREAD")
        self.assertEqual(c["missing"], "краткосрочных вложений")                   # называем, какой именно строки нет
        self.assertIn("не найдена строка краткосрочных вложений", c["reason"])
        c = inputs(facts=make_facts(drop=("CashAndCashEquivalentsAtCarryingValue",)))["cash"]
        self.assertEqual(c["refused"], "CASH_UNREAD")
        self.assertIn("не найдена строка денежных средств", c["reason"])
        self.assertEqual(inputs(facts=make_facts(CashCashEquivalentsAndShortTermInvestments=fact_rows({2025: 77 * M}, duration=False)))["cash"]["value"], 77 * M)

    def test_debt_sums_lines_without_double_counting(self):
        f = make_facts(CommercialPaper=fact_rows({2025: 5 * M}, duration=False), DebtCurrent=fact_rows({2025: 9 * M}, duration=False))
        d = inputs(facts=f)["debt"]
        self.assertEqual(d["value"], 45 * M)       # LongTermDebt + CommercialPaper; DebtCurrent не прибавляется к полному долгу
        parts = make_facts(drop=("LongTermDebt",), LongTermDebtNoncurrent=fact_rows({2025: 30 * M}, duration=False),
                           LongTermDebtCurrent=fact_rows({2025: 4 * M}, duration=False), ShortTermBorrowings=fact_rows({2025: 2 * M}, duration=False))
        self.assertEqual(inputs(facts=parts)["debt"]["value"], 36 * M)

    def test_no_debt_lines_takes_all_liabilities_with_note_and_no_liabilities_is_refusal(self):
        d = inputs(facts=make_facts(drop=("LongTermDebt",)))["debt"]
        self.assertEqual(d["value"], 80 * M)
        self.assertTrue(d["liabilities_instead"])
        self.assertIn("строк долга нет: взяты все обязательства, с запасом", d["note"])
        d = inputs(facts=make_facts(drop=("LongTermDebt", "Liabilities")))["debt"]
        self.assertEqual(d["refused"], "DEBT_UNDEFINED")

    def test_loss_year_uses_basic_shares_with_note_profit_year_does_not(self):
        f = make_facts(drop=("WeightedAverageNumberOfDilutedSharesOutstanding",),
                       WeightedAverageNumberOfSharesOutstandingBasic=fact_rows({y: 10 * M for y in YEARS}, unit="shares"),
                       NetIncomeLoss=fact_rows(dict(zip(YEARS, [10 * M, 11 * M, 12 * M, 13 * M, -14 * M, 15 * M]))))
        sd = inputs(facts=f)["series"]["shares_diluted"]       # новейший первым
        self.assertEqual(sd[1]["value"], 10 * M)
        self.assertIn("исключение из п. 0.4", sd[1]["note"])
        self.assertEqual(sd[0]["refused"], "NOT_READ")         # год с прибылью: базовое вместо разводнённого не берётся
        self.assertEqual(sd[2]["refused"], "NOT_READ")

    def test_quarterlies_counted_after_the_annual_report(self):
        q = inputs()["filings"]["quarterlies"]
        self.assertEqual((q["count"], q["after"]), (2, filed(2025)))
        late = make_subs(extra_forms=[("10-Q", "2026-12-09", "X", "2026-09-30")])
        self.assertEqual(inputs(subs=late)["filings"]["quarterlies"]["count"], 2)     # поданный после дня расчёта не в счёт

    def test_quarterly_filed_before_the_annual_report_is_not_counted(self):
        subs = make_subs(extra_forms=[("10-Q", "2025-11-01", "OLD", "2025-09-30")])
        self.assertEqual(inputs(subs=subs)["filings"]["quarterlies"]["count"], 2)

    def test_less_than_three_years_with_profit_is_history_refusal_not_unread(self):
        two = {k: fact_rows({y: 5 * M for y in (2024, 2025)}, unit=("shares" if "Shares" in k else "USD")) for k in (
            "NetIncomeLoss", "RevenueFromContractWithCustomerExcludingAssessedTax", "WeightedAverageNumberOfDilutedSharesOutstanding")}
        R = A(facts=make_facts(**two))
        self.assertEqual(R["refusal"]["refused"], "HISTORY_SHORT")

    def test_year_gap_breaks_the_series(self):
        rev = fact_rows({2020: 1 * M, 2021: 1 * M, 2023: 1 * M, 2024: 1 * M, 2025: 1 * M})
        ni = fact_rows({2020: 1 * M, 2021: 1 * M, 2023: 1 * M, 2024: 1 * M, 2025: 1 * M})
        I = inputs(facts=make_facts(NetIncomeLoss=ni, RevenueFromContractWithCustomerExcludingAssessedTax=rev, drop=("CostOfRevenue",)))
        self.assertEqual(I["ends"][:3], [end(2025), end(2024), end(2023)])
        self.assertIsNone(I["ends"][3])       # 2022 нет -- ряд дальше не склеивается через дыру
        self.assertEqual(I["series"]["net_income"][3]["refused"], "ABSENT")

    def test_price_currency_and_report_currency(self):
        self.assertEqual(inputs(exchange="LSE")["price_currency"]["refused"], "PRICE_CURRENCY_UNKNOWN")
        R = A(exchange="LSE")
        self.assertEqual(R["refusal"]["refused"], "PRICE_CURRENCY_UNKNOWN")
        rub = make_facts()
        for k in ("NetIncomeLoss", "RevenueFromContractWithCustomerExcludingAssessedTax"):
            rub["facts"]["us-gaap"][k]["units"] = {"EUR": rub["facts"]["us-gaap"][k]["units"]["USD"]}
        R = A(facts=rub)
        self.assertEqual(R["refusal"]["refused"], "CURRENCY_MISMATCH")
        self.assertIn("разные валюты", R["refusal"]["reason"])

    def test_sic_unknown_financial_and_no_10k(self):
        self.assertEqual(A(subs=make_subs(sic="")["sic"] and {"filings": make_subs()["filings"]})["refusal"]["refused"], "SIC_UNKNOWN")
        for sic in ("6021", "6798"):
            self.assertEqual(A(subs=make_subs(sic=sic))["refusal"]["refused"], "FINANCIAL")
        no10k = make_subs()
        no10k["filings"]["recent"]["form"][0] = "20-F"
        self.assertEqual(A(subs=no10k, facts={"facts": {"us-gaap": {}}})["refusal"]["refused"], "NO_10K")

    def test_newer_annual_report_not_in_data_refuses(self):
        R = A(subs=make_subs(extra_forms=[("10-K", "2026-11-20", "0000000001-26-000999", "2026-09-30")]))
        self.assertEqual(R["refusal"]["refused"], "NEWER_ANNUAL")
        amend = A(subs=make_subs(extra_forms=[("10-K/A", "2026-11-20", "0000000001-26-000999", "2025-12-31")]))
        self.assertEqual(amend["status"], "OK")                 # поправка новым годовым отчётом не считается

    def test_no_sec_data_is_named_refusal(self):
        R = run(build_inputs("TST", AS_OF, None, make_subs(), make_rows(), "NASDAQ"))
        self.assertEqual(R["refusal"]["refused"], "NO_FACTS")
        self.assertEqual(R["answer"], "NOT_COMPUTED")


# ----------------------------------------------------------------------------- п. 0.4: сплиты

class TestSplits(unittest.TestCase):
    def test_split_after_filing_divides_per_share(self):
        base = A()["steps"]["E"][0]
        R = A(splits=[("2026-06-01", 2.0)])
        self.assertAlmostEqual(R["steps"]["E"][0], base / 2)

    def test_split_before_the_document_was_filed_is_not_applied_twice(self):
        R = A(splits=[("2026-01-10", 2.0)])        # сплит до подачи годового отчёта: акции в нём уже пересчитаны
        self.assertAlmostEqual(R["steps"]["E"][0], A()["steps"]["E"][0])

    def test_engine_b_share_count_is_on_the_current_base(self):
        R = run(inputs(facts=loss_facts(), rows=make_rows(2.5, splits=[("2026-06-01", 2.0)])))
        self.assertEqual(R["steps"]["s0"], 10 * M * 2)
        self.assertAlmostEqual(R["steps"]["market_cap"], 2.5 * 20 * M)

    def test_split_changes_share_base_but_not_the_answer_when_price_is_on_the_same_base(self):
        # цена 15 до сплита 2:1 и 7.5 после: ответ должен быть тем же
        r1 = A(15.0)
        rows = make_rows(7.5, splits=[("2026-06-01", 2.0)])
        r2 = run(inputs(rows=rows))
        self.assertEqual(r1["answer"], r2["answer"])
        self.assertAlmostEqual(r2["steps"]["V"], r1["steps"]["V"] / 2, places=2)


# ----------------------------------------------------------------------------- движок А: ручной расчёт по закону

def expected_a():
    """Независимый расчёт сценария make_facts() по тексту закона (без valuation_v4)."""
    sh = 10 * M
    eps = {y: n * M / sh for y, n in zip(YEARS, [10, 11, 12, 13, 14, 15])}
    e1, e3 = eps[2025], (eps[2025] + eps[2024] + eps[2023]) / 3
    e0 = e1                                           # E1 не больше 1,5 E3; поток 15 млн >= половины прибыли; операционная 14, чистая 15 <= 1,3*14
    g_eps5, g_eps3 = (eps[2025] / eps[2020]) ** 0.2 - 1, (eps[2025] / eps[2022]) ** (1 / 3) - 1
    rev = {y: v * M / sh for y, v in zip(YEARS, [100, 110, 121, 133, 146, 161])}
    g_rev5, g_rev3 = (rev[2025] / rev[2020]) ** 0.2 - 1, (rev[2025] / rev[2022]) ** (1 / 3) - 1
    g = min(g_eps5, g_eps3, g_rev5, g_rev3, 0.15)
    ta = 1.12 ** 10
    aa = (1 - 1 / ta) / 0.12
    v1 = e0 / 0.12
    v2 = e0 * (1 + g) ** 10 * 15 / ta
    return {"e0": e0, "g": g, "v1": v1, "v2": v2, "v": max(v1, v2), "aa": aa}


class TestEngineARun(unittest.TestCase):
    def test_numbers_match_hand_calculation(self):
        X = expected_a()
        R = A(15.0)
        self.assertEqual((R["engine"], R["status"]), ("A", "OK"))
        s = R["steps"]
        self.assertAlmostEqual(s["E0"], X["e0"])
        self.assertAlmostEqual(s["g"]["g"], X["g"])
        self.assertAlmostEqual(s["V1"], X["v1"])
        self.assertAlmostEqual(s["V2"], X["v2"])
        self.assertEqual(s["V"], round(X["v"] + 1e-9, 2))
        self.assertEqual(s["buy_price"], round(round(X["v"] + 1e-9, 2) / 1.3 + 1e-9, 2))

    def test_answer_follows_price_against_buy_price_and_valuation(self):
        X = expected_a()
        v = round(X["v"] + 1e-9, 2)
        buy = round(v / 1.3 + 1e-9, 2)
        self.assertEqual(A(buy)["answer"], "BUY")
        self.assertEqual(A(buy + 0.01)["answer"], "WAIT")
        self.assertEqual(A(v)["answer"], "WAIT")
        self.assertEqual(A(v + 0.01)["answer"], "DONT_BUY")

    def test_age_of_data_and_quarterlies_are_printed(self):
        a = A()["reference"]["age"]
        self.assertEqual((a["days"], a["stale"], a["quarterlies"]), (342, True, 2))
        self.assertEqual(a["line"], V.STALE_LINE)
        self.assertIn("подано квартальных отчётов (10-Q): 2", VAL.render_text(A()))
        self.assertFalse(run(inputs(subs=make_subs()))["reference"]["age"]["quarterlies"] is None)
        nolist = build_inputs("TST", AS_OF, make_facts(), None, make_rows(), "NASDAQ")
        self.assertIn("определить не удалось", VAL.compute(nolist)["reference"]["age"]["quarterlies_line"])

    def test_balance_by_year_feeds_k1_and_k2(self):
        P = A()["reference"]["panel"]
        k1 = [14 / (250 - 60), 13 / (240 - 58), 12 / (230 - 56), 11 / (220 - 54), 10 / (210 - 52)]
        self.assertEqual(len(P["K1"]["rows"]), 5)
        for r, x in zip(P["K1"]["rows"], k1):
            self.assertAlmostEqual(r["value"], x)
        self.assertAlmostEqual(P["K1"]["median"], sorted(k1)[2])
        k2 = [(161 - 92) / 250, (146 - 84) / 240, (133 - 76) / 230, (121 - 70) / 220, (110 - 64) / 210]
        self.assertAlmostEqual(P["K2"]["last"]["value"], k2[0])
        self.assertAlmostEqual(P["K2"]["median"], sorted(k2)[2])

    def test_panel_and_pe_history_by_year(self):
        R = A()
        pts = {p["fy_end"][:4]: p for p in R["reference"]["pe_history"]["points"]}
        self.assertAlmostEqual(pts["2025"]["pe"], 15.0 / 1.5)       # цена закрытия 2025-12-31 = 15.0, прибыль на акцию 1,5
        self.assertAlmostEqual(R["reference"]["pe_history"]["current"], 15.0 / 1.5)
        loss = run(inputs(facts=make_facts(NetIncomeLoss=fact_rows(dict(zip(YEARS, [10 * M, 11 * M, 12 * M, 13 * M, -14 * M, 15 * M]))))))
        p24 = next(p for p in loss["reference"]["pe_history"]["points"] if p["fy_end"] == end(2024))
        self.assertIsNone(p24["pe"])
        self.assertIn("не положительна", p24["why"])

    def test_pe_history_price_is_adjusted_for_later_splits(self):
        R = run(inputs(rows=make_rows(7.5, splits=[("2026-06-01", 2.0)])))
        p = next(p for p in R["reference"]["pe_history"]["points"] if p["fy_end"] == end(2025))
        self.assertAlmostEqual(p["price_adjusted"], 15.0 / 2)

    def test_cash_check_failure_names_reason_and_prints_years(self):
        f = make_facts(NetCashProvidedByUsedInOperatingActivities=fact_rows({y: 4 * M for y in YEARS}))       # поток 1 млн << половины прибыли
        R = A(facts=f)
        self.assertEqual(R["refusal"]["refused"], "CASH_NOT_CONFIRMED")
        self.assertEqual(R["answer"], "NOT_COMPUTED")
        self.assertNotIn("V", R["steps"])
        T = VAL.render_text(R)
        self.assertIn("прибыль за 3 года не подтверждена деньгами", T)
        for y, ni in (("2025", "15,0"), ("2024", "14,0"), ("2023", "13,0")):         # таблица по годам печатается, у каждой строки -- год
            self.assertRegex(T, r"%s: прибыль %s млн \$, деньги от основной деятельности 4,0 млн \$, вложения 3,0 млн \$, свободный поток 1,0 млн \$" % (y, ni))
        self.assertIn("за три года свободный поток составил 7 % от прибыли — проверка не пройдена", T)
        self.assertIn("Панель качества", T)                 # показатели, от остановившего входа не зависящие, печатаются
        self.assertIn("Возраст данных", T)

    def test_unread_capex_is_undefined_flow_not_zero(self):
        R = A(facts=make_facts(drop=("PaymentsToAcquirePropertyPlantAndEquipment",)))
        self.assertEqual(R["refusal"]["refused"], "FCF_UNDEFINED")

    def test_unread_shares_in_latest_year_is_unread_earnings(self):
        sh = fact_rows({y: 10 * M for y in YEARS if y != 2025}, unit="shares")
        R = A(facts=make_facts(WeightedAverageNumberOfDilutedSharesOutstanding=sh))
        self.assertEqual(R["refusal"]["refused"], "EARNINGS_UNREAD")

    def test_k5_unread_flow_is_not_a_warning_of_debt_not_covered(self):
        f = make_facts(NetCashProvidedByUsedInOperatingActivities=fact_rows({y: 18 * M for y in YEARS if y == 2025}),
                       LongTermDebt=fact_rows({y: 400 * M for y in YEARS}, duration=False))
        P = A(facts=f)["reference"]["panel"]
        self.assertIn("не определено", P["K5"]["text"])
        self.assertFalse(P["K5"]["warn"])

    def test_one_off_warning_is_first_line_after_the_answer(self):
        f = make_facts(OperatingIncomeLoss=fact_rows(dict(zip(YEARS, [9 * M, 10 * M, 11 * M, 12 * M, 13 * M, 10 * M]))))      # чистая 15 > 1,3 × 10
        R = A(facts=f)
        self.assertEqual(R["lines"][0], V.ONE_OFF_WARNING)
        self.assertEqual(R["steps"]["E0"], min(R["steps"]["E1"], R["steps"]["E3"]))
        T = VAL.render_text(R).split("\n")
        i = next(k for k, l in enumerate(T) if l.startswith("ОТВЕТ"))
        self.assertEqual(T[i + 1], V.ONE_OFF_WARNING)

    def test_unread_operating_income_fires_the_base_condition(self):
        R = A(facts=make_facts(drop=("OperatingIncomeLoss",)))
        self.assertEqual(R["lines"][0], V.ONE_OFF_NOT_DONE)
        self.assertTrue(R["steps"]["base_why"])

    def test_dividend_paid_is_per_share_and_capped_by_flow(self):
        f = make_facts(PaymentsOfDividendsCommonStock=fact_rows({y: 5 * M for y in YEARS}))
        R = A(facts=f)
        self.assertAlmostEqual(R["steps"]["D"]["value"], 0.5)       # 5 млн / 10 млн акций
        self.assertIsNone(R["steps"]["D"]["note"])
        self.assertAlmostEqual(R["steps"]["V2_parts"]["dividends"], 0.5 * expected_a()["aa"])
        big = A(facts=make_facts(PaymentsOfDividendsCommonStock=fact_rows({y: 500 * M for y in YEARS})))
        self.assertAlmostEqual(big["steps"]["D"]["value"], 1.5)     # поток на акцию 15 млн / 10 млн
        none = A()
        self.assertIn("не включён", none["steps"]["D"]["note"])

    def test_declared_dividend_used_when_paid_not_read_and_divided_by_later_splits(self):
        f = make_facts(CommonStockDividendsPerShareDeclared=fact_rows({y: 0.4 for y in YEARS}, unit="USD/shares"))
        self.assertAlmostEqual(A(facts=f)["steps"]["D"]["value"], 0.4)
        R = run(inputs(facts=f, rows=make_rows(7.5, splits=[("2026-06-01", 2.0)])))
        self.assertAlmostEqual(R["steps"]["D"]["value"], 0.2)

    def test_portfolio_line_printed_only_for_portfolio(self):
        I = inputs()
        T0 = VAL.render_text(VAL.compute(I))
        I["in_portfolio"] = True
        T1 = VAL.render_text(VAL.compute(I))
        self.assertNotIn("Бумага в портфеле", T0)
        self.assertIn("Бумага в портфеле", T1)


# ----------------------------------------------------------------------------- движок Б

JARGON = re.compile(r"\b(E[013]|S0|V[12]|T)\b|T−\d|\bg =|\bD =|\bM:")


def prose(T):
    """Текст без дат дд.мм.гггг (в них точки законны)."""
    return re.sub(r"\d\d\.\d\d\.\d{4}", "дата", T)


class TestHumanBlockLanguage(unittest.TestCase):    # язык блока для человека: пп. 3.10, 5.x и замечание архитектора
    def texts(self):
        return {"A": VAL.render_text(A()), "B": VAL.render_text(A(5.0, facts=loss_facts())),
                "refused": VAL.render_text(A(facts=make_facts(NetCashProvidedByUsedInOperatingActivities=fact_rows({y: 4 * M for y in YEARS}))))}

    def test_no_law_notation_in_human_text_for_either_engine_or_refusal(self):
        for k, T in self.texts().items():
            self.assertIsNone(JARGON.search(T), (k, JARGON.search(T)))
            self.assertNotIn("ФГ", T)

    def test_decimal_comma_everywhere_and_space_in_thousands(self):
        for k, T in self.texts().items():
            self.assertIsNone(re.search(r"\d\.\d", prose(T)), (k, re.search(r".{20}\d\.\d.{10}", prose(T))))
        self.assertEqual(VAL.usd(1234567.891), "$1 234 567,89")
        self.assertEqual(VAL.usd(63.86), "$63,86")
        self.assertEqual(VAL.pct(0.15), "15,0 %")
        self.assertEqual(VAL.usd_big(10.05e9), "10,05 млрд $")
        self.assertEqual(VAL.usd_big(336e6), "336,0 млн $")
        self.assertEqual(VAL.usd_big(-10e6), "−10,0 млн $")

    def test_values_are_labelled_with_years_not_offsets(self):
        T = self.texts()["A"]
        self.assertIn("Прибыль на акцию по годам: 2025 — 1,50; 2024 — 1,40; 2023 — 1,30", T)
        self.assertIn("К1 отдача на капитал по годам: 2025 — 7,4 %; 2024 — 7,1 %; 2023 — 6,9 %; 2022 — 6,6 %; 2021 — 6,3 %", T)
        self.assertIn("2025: прибыль 15,0 млн $, деньги от основной деятельности 18,0 млн $, вложения 3,0 млн $, свободный поток 15,0 млн $", T)
        self.assertIn("за три года свободный поток составил 107 % от прибыли — проверка пройдена", T)
        B = self.texts()["B"]
        self.assertIn("Расход денег по годам: 2025 — 11,0 млн $; 2024 — 11,0 млн $; 2023 — 11,0 млн $", B)
        self.assertIn("Свободный денежный поток по годам: 2025 — −11,0 млн $; 2024", B)

    def test_words_instead_of_notation(self):
        A_ = self.texts()["A"]
        for w in ("Прибыль на акцию за последний год: 1,50; средняя за три года: 1,40", "База расчёта: 1,50", "Рост в расчёте:",
                  "Дивиденд в расчёте:", "Стоимость без роста: $12,50", "Стоимость с ростом: $15,24", "Оценка: большая из двух", "цена покупки: оценка ÷ 1,3"):
            self.assertIn(w, A_)
        B = self.texts()["B"]
        for w in ("число акций: 10 000 000", "целевая маржа: 20 %", "Валовая маржа за последний год (2025): 63,3 %"):
            self.assertIn(w, B)

    def test_debt_cash_and_difference_are_one_line(self):
        T = self.texts()["A"]
        self.assertIn("Долг: 40,0 млн $; Деньги: 50,0 млн $; Долг минус Деньги: −10,0 млн $\n", T)
        self.assertEqual(sum(1 for l in T.split("\n") if l.startswith("Долг")), 1)

    def test_plural_agrees_with_the_number(self):
        for n, w in ((1, "день"), (2, "дня"), (5, "дней"), (11, "дней"), (21, "день"), (22, "дня"), (112, "дней"), (342, "дня"), (0, "дней")):
            self.assertEqual(VAL.plural(n, ("день", "дня", "дней")), w, n)
        for n, w in ((1, "раз"), (2, "раза"), (5, "раз"), (11, "раз"), (23, "раза")):
            self.assertEqual(VAL.plural(n, ("раз", "раза", "раз")), w, n)
        for n, w in ((1, "год"), (3, "года"), (5, "лет"), (12, "лет"), (21, "год")):
            self.assertEqual(VAL.plural(n, ("год", "года", "лет")), w, n)
        self.assertEqual(VAL.frac_count(4.5, 1, ("год", "года", "лет")), "4,5 года")
        self.assertEqual(VAL.frac_count(25.1, 1, ("раз", "раза", "раз")), "25,1 раза")
        T = self.texts()
        self.assertIn("прошло 342 дня", T["A"])
        self.assertIn("выручка за 10 лет должна вырасти в 25,1 раза", T["B"])
        self.assertIn("Срок жизни денег: 4,5 года", T["B"])
        self.assertIn("в 50,3 раза больше сегодняшней", T["B"])


class TestEngineBRun(unittest.TestCase):
    def test_loss_company_gets_engine_b_and_no_buy_price(self):
        R = A(5.0, facts=loss_facts())
        self.assertEqual((R["engine"], R["status"]), ("B", "OK"))
        self.assertTrue(R["answer"].startswith("SPEC_"))
        self.assertNotIn("buy_price", R["steps"])
        self.assertNotIn("V", R["steps"])
        T = VAL.render_text(R)
        self.assertNotIn("цена покупки %s" % "$", T)
        self.assertIn("Цену покупки для неё система не называет", T)
        self.assertIn("Вложение в такую бумагу может быть потеряно полностью", T)

    def test_numbers_match_hand_calculation(self):
        R = A(5.0, facts=loss_facts())
        s = R["steps"]
        s0 = 10 * M
        burn = [(3 * M + 8 * M), (11 * M), (11 * M)]
        self.assertEqual(s["burn"]["burn"], sum(burn) / 3 if sum(burn) / 3 > burn[0] else burn[0])
        mcap = 5.0 * s0
        self.assertAlmostEqual(s["market_cap"], mcap)
        a = max((10 / 9) ** (1 / 3) - 1, 0.0)
        b = s["burn"]["burn"] / mcap
        d = max(a, b)
        self.assertAlmostEqual(s["dilution"]["d"], d)
        self.assertEqual(s["subtype"], "WITH_REVENUE")          # выручка 30 млн >= 5 % капитализации 50 млн и положительна три года
        self.assertAlmostEqual(s["gross_margin"], (30 - 11) / 30)
        self.assertEqual(s["margin"]["M"], 0.20)        # валовая маржа 63 % >= 50 %
        r10 = 5.0 * 1.2 ** 10 * (s0 * (1 + d) ** 10) / (15 * 0.20)
        self.assertAlmostEqual(s["r10"], r10, delta=abs(r10) * 1e-9)

    def test_exit_code_zero_for_answer_four_only_for_not_computed(self):
        out = tempfile.mkdtemp()
        with mock.patch.object(G, "live_inputs", return_value=inputs(5.0, facts=loss_facts())), mock.patch.dict(os.environ, {"TIINGO_TOKEN": "x", "SEC_USER_AGENT": "t t@t"}):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(VAL.main(["TST", "--as-of", AS_OF, "--out-dir", out], root=NO_TREE), 0)
        out2 = tempfile.mkdtemp()
        with mock.patch.object(G, "live_inputs", return_value=inputs(5.0, facts=make_facts(drop=("CostOfRevenue", "OperatingIncomeLoss"), NetIncomeLoss=fact_rows({y: -1 * M for y in YEARS}),
                                                                                              NetCashProvidedByUsedInOperatingActivities=fact_rows({y: 18 * M for y in YEARS if y != 2025})))), \
                mock.patch.dict(os.environ, {"TIINGO_TOKEN": "x", "SEC_USER_AGENT": "t t@t"}):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(VAL.main(["TST", "--as-of", AS_OF, "--out-dir", out2], root=NO_TREE), 4)

    def test_b_never_recalculates_on_a_new_price(self):
        R = A(5.0, facts=loss_facts())
        new, ref = VAL.recalc_on_price(R, G.price_fact({"2026-12-09": (6.0, 1.0)}, "2026-12-09", "TST"), "2026-12-09", make_subs(), [])
        self.assertIsNone(new)
        self.assertEqual(ref["refused"], "NEED_NEW_CALC")


# ----------------------------------------------------------------------------- защита публикации

class TestPublishGuard(unittest.TestCase):
    def setUp(self):
        self.A = A(15.0)
        self.B = A(5.0, facts=loss_facts())

    def test_untouched_outputs_of_both_engines_pass(self):
        for R in (self.A, self.B):
            ok, why = can_publish(R, VAL.render_text(R))
            self.assertTrue(ok, why)
            RR = json.loads(json.dumps(R))           # после записи в файл и чтения -- то же
            self.assertTrue(can_publish(RR, VAL.render_text(RR))[0])

    def test_printed_buy_price_differing_from_recalculation_blocks(self):
        R = copy.deepcopy(self.A)
        R["steps"]["buy_price"] += 1
        ok, why = can_publish(R)
        self.assertFalse(ok)
        self.assertTrue(any("steps" in w for w in why))

    def test_printed_answer_of_engine_b_differing_from_recalculation_blocks(self):
        R = copy.deepcopy(self.B)
        R["answer"], R["answer_text"] = "SPEC_REQUIRED_NOT_ABOVE", "Спекулятивная бумага: требуемый рост не выше фактического"
        self.assertFalse(can_publish(R)[0])

    def test_changed_input_without_recalculation_blocks(self):
        R = copy.deepcopy(self.A)
        R["inputs"]["series"]["net_income"][0]["value"] *= 2
        self.assertFalse(can_publish(R)[0])

    def test_text_not_matching_recalculation_blocks(self):
        t = VAL.render_text(self.A).replace("Ждать", "Покупать").replace("Не покупать", "Покупать")
        self.assertFalse(can_publish(self.A, t + "лишняя строка\n")[0])

    def test_law_file_of_edition_4_must_be_accepted(self):
        R = copy.deepcopy(self.A)
        R["law"]["sha256"] = "0" * 64
        ok, why = can_publish(R)
        self.assertFalse(ok)
        self.assertIn(VAL.LAW_NOT_ACCEPTED, why)
        R2 = copy.deepcopy(self.A)
        R2["law"]["file"] = "mailbox/DECISION_2026-12-07_VALUATION_RULES_v3.md"
        self.assertFalse(can_publish(R2)[0])
        self.assertEqual(VAL.LAW_FILE, "mailbox/DECISION_2026-12-08_VALUATION_RULES_v4.md")
        self.assertTrue(os.path.isfile(os.path.join(VAL.ROOT, VAL.LAW_FILE)))

    def test_thresholds_empty_with_reason_and_nonempty_blocks(self):
        self.assertEqual(self.A["daily_check_thresholds"], {"value": None, "reason": "редакция опытная, п. 7.1"})
        for R in (self.A, self.B):
            bad = copy.deepcopy(R)
            bad["daily_check_thresholds"] = {"value": 51.18, "reason": None}
            ok, why = can_publish(bad)
            self.assertFalse(ok)
            self.assertTrue(any("пороги" in w for w in why))
            bad2 = copy.deepcopy(R)
            bad2["daily_check_thresholds"] = {"value": None, "reason": None}       # пусто, но без причины
            self.assertFalse(can_publish(bad2)[0])

    def test_missing_provenance_blocks(self):
        R = copy.deepcopy(self.A)
        del R["inputs"]["series"]["revenue"][0]["accn"]
        ok, why = can_publish(R)
        self.assertFalse(ok)
        self.assertTrue(any("документа SEC" in w for w in why))
        R = copy.deepcopy(self.A)
        R["inputs"]["price"]["period"] = ""
        self.assertFalse(can_publish(R)[0])

    def test_blocked_output_prints_no_answer_and_no_prices(self):
        R = copy.deepcopy(self.A)
        R["steps"]["V"] += 5
        j, t = VAL.render_outputs(R, root=NO_TREE)
        out = json.loads(j)
        self.assertEqual((out["status"], out["answer"]), ("NOT_COMPUTED", "NOT_COMPUTED"))
        self.assertEqual(out["steps"], {})
        self.assertIn("защита публикации", t)
        self.assertNotIn("цена покупки", t)

    def test_missing_inputs_cannot_be_checked(self):
        R = copy.deepcopy(self.A)
        del R["inputs"]
        self.assertFalse(can_publish(R)[0])


# ----------------------------------------------------------------------------- п. 2.13: пересчёт на новую цену

class TestRecalc(unittest.TestCase):
    def setUp(self):
        self.R = A(15.0)
        self.px = G.price_fact({"2026-12-20": (12.0, 1.0)}, "2026-12-20", "TST")

    def test_allowed_recalculates_answer_on_the_new_price_with_same_valuation(self):
        new, ref = VAL.recalc_on_price(self.R, self.px, "2026-12-20", make_subs(), [])
        self.assertIsNone(ref)
        self.assertEqual(new["steps"]["V"], self.R["steps"]["V"])
        self.assertEqual(new["steps"]["price"], 12.0)
        self.assertTrue(can_publish(new)[0])
        T = VAL.render_text(new)
        self.assertIn("не пересчитываются: они посчитаны на 08.12.2026", T)
        self.assertEqual(new["reference"]["computed_on"], AS_OF)

    def test_refused_when_older_than_30_days_exactly_at_boundary(self):
        self.assertIsNone(VAL.recalc_on_price(self.R, self.px, "2027-01-07", make_subs(), [])[1])            # ровно 30 дней
        new, ref = VAL.recalc_on_price(self.R, self.px, "2027-01-08", make_subs(), [])
        self.assertIsNone(new)
        self.assertIn("больше 30 дней", ref["reason"])

    def test_refused_when_new_reporting_filed_since(self):
        subs = make_subs(extra_forms=[("10-Q", "2026-12-15", "X", "2026-09-30")])
        new, ref = VAL.recalc_on_price(self.R, self.px, "2026-12-20", subs, [])
        self.assertIsNone(new)
        self.assertIn("новые документы", ref["reason"])

    def test_refused_after_split(self):
        new, ref = VAL.recalc_on_price(self.R, self.px, "2026-12-20", make_subs(), [{"date": "2026-12-15", "factor": 2.0}])
        self.assertIsNone(new)
        self.assertIn("сплит", ref["reason"])

    def test_refused_when_filings_list_unavailable(self):
        new, ref = VAL.recalc_on_price(self.R, self.px, "2026-12-20", None, [])
        self.assertIsNone(new)
        self.assertIn("список документов", ref["reason"])


# ----------------------------------------------------------------------------- команда

class TestCommand(unittest.TestCase):
    ENV = {"TIINGO_TOKEN": "x", "SEC_USER_AGENT": "t t@t"}

    def call(self, argv, I, env=None):
        with mock.patch.object(G, "live_inputs", return_value=I), mock.patch.dict(os.environ, self.ENV if env is None else env, clear=env is not None):
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                return VAL.main(argv, root=NO_TREE)

    def test_exit_codes_and_file_names(self):
        out = tempfile.mkdtemp()
        self.assertEqual(self.call(["TST", "--as-of", AS_OF, "--out-dir", out], inputs()), 0)
        self.assertEqual(sorted(os.listdir(out)), ["TST_2026-12-08_valuation.json", "TST_2026-12-08_valuation.txt"])
        self.assertEqual(self.call(["TST", "--as-of", AS_OF, "--out-dir", out], inputs()), 3)
        out2 = tempfile.mkdtemp()
        bad = inputs(subs=make_subs(sic="6021"))
        self.assertEqual(self.call(["--ticker", "tst", "--as-of", AS_OF, "--out-dir", out2], bad), 4)
        self.assertEqual(len(os.listdir(out2)), 2)
        self.assertEqual(self.call(["TST", "--as-of", AS_OF, "--out-dir", tempfile.mkdtemp()], inputs(), env={}), 2)
        self.assertEqual(self.call(["TST", "--as-of", "не-дата", "--out-dir", tempfile.mkdtemp()], inputs()), 2)
        self.assertEqual(self.call(["--as-of", AS_OF, "--out-dir", tempfile.mkdtemp()], inputs()), 2)

    def test_written_json_passes_the_guard_and_text_equals_recalculation(self):
        out = tempfile.mkdtemp()
        self.call(["TST", "--as-of", AS_OF, "--out-dir", out], inputs())
        R = json.load(open(os.path.join(out, "TST_2026-12-08_valuation.json"), encoding="utf-8"))
        T = open(os.path.join(out, "TST_2026-12-08_valuation.txt"), encoding="utf-8").read()
        self.assertTrue(can_publish(R, T)[0])
        self.assertEqual(R["edition"], 4)
        self.assertEqual(R["law"]["file"], VAL.LAW_FILE)

    def test_pair_is_written_both_or_none(self):
        out = tempfile.mkdtemp()
        with mock.patch.object(VAL.os, "replace", side_effect=[None, OSError("disk")]):
            with self.assertRaises(OSError):
                VAL.write_pair(os.path.join(out, "a.json"), os.path.join(out, "a.txt"), "{}", "x")
        self.assertEqual(os.listdir(out), [])

    def test_old_edition_3_path_is_gone(self):
        for name in ("ladder", "levels", "decide", "eps_value", "pe_medians", "LADDER", "PE_CAP", "SENS_IDS", "TERMINAL_G"):
            self.assertFalse(hasattr(VAL, name), name)
        self.assertNotIn("v3", VAL.LAW_FILE)


# ----------------------------------------------------------------------------- место в списке

class TestRankCommand(unittest.TestCase):
    def folder(self, items):
        d = tempfile.mkdtemp()
        for t, I in items:
            R = VAL.compute(I)
            with open(os.path.join(d, "%s_%s_valuation.json" % (t, I["as_of"])), "w", encoding="utf-8") as fh:
                json.dump(R, fh, ensure_ascii=False)
        return d

    def items(self):
        a = inputs(10.0, ticker="AAA")
        b = inputs(30.0, ticker="BBB")
        c = inputs(20.0, ticker="CCC", facts=make_facts(drop=("Assets",)))      # отдача на капитал не определена
        return [("AAA", a), ("BBB", b), ("CCC", c)]

    def test_places_follow_law_on_machine_outputs(self):
        recs = RANK.records_from_dir(self.folder(self.items()), AS_OF, root=NO_TREE)
        r = V.rank_list(recs, AS_OF)
        self.assertEqual([x["ticker"] for x in r["ranked"]], ["AAA", "BBB"])      # дешевле при том же качестве -- выше
        self.assertEqual(r["ranked"][0]["place"], 1)
        k1 = (14 * M) / (250 * M - 60 * M)
        self.assertAlmostEqual(r["ranked"][0]["k1"], k1)
        self.assertAlmostEqual(r["ranked"][0]["earn_yield"], 14 * M / (10.0 * 10 * M + 40 * M - 50 * M))

    def test_company_not_computed_by_engine_still_ranked_only_if_indicators_defined(self):
        recs = RANK.records_from_dir(self.folder(self.items()), AS_OF, root=NO_TREE)
        self.assertEqual({x["ticker"] for x in recs}, {"AAA", "BBB", "CCC"})
        r = V.rank_list(recs, AS_OF)
        self.assertEqual([x["ticker"] for x in r["excluded"]], ["CCC"])
        self.assertIn("показатель не определён", r["excluded"][0]["reason"])

    def test_records_older_than_30_days_are_not_included(self):
        d = self.folder(self.items())
        r = V.rank_list(RANK.records_from_dir(d, "2027-01-20", root=NO_TREE), "2027-01-20")
        self.assertEqual(r["ranked"], [])
        self.assertTrue(all("устарел" in x["reason"] for x in r["excluded"]))

    def test_cli_prints_place_line_for_ticker_and_named_refusal_without_data(self):
        d = self.folder(self.items())
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(RANK.main(["--dir", d, "--as-of", AS_OF, "--ticker", "AAA"], root=NO_TREE), 0)
        self.assertIn("место 1 из 2 в списке по сочетанию отдачи на капитал и цены", buf.getvalue())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(RANK.main(["--dir", d, "--as-of", AS_OF, "--ticker", "CCC"], root=NO_TREE), 4)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(RANK.main(["--dir", tempfile.mkdtemp(), "--as-of", AS_OF, "--ticker", "AAA"], root=NO_TREE), 4)
        self.assertIn("не посчитано", buf.getvalue())

    def test_latest_calculation_of_a_ticker_is_taken(self):
        d = self.folder(self.items())
        old = inputs(500.0, ticker="AAA")
        old["as_of"] = "2026-12-01"
        with open(os.path.join(d, "AAA_2026-12-01_valuation.json"), "w", encoding="utf-8") as fh:
            json.dump(VAL.compute(old), fh, ensure_ascii=False)
        recs = {x["ticker"]: x for x in RANK.records_from_dir(d, AS_OF, root=NO_TREE)}
        self.assertEqual(recs["AAA"]["calc_date"], AS_OF)

    def test_calculation_dated_after_the_as_of_day_is_not_ranked(self):
        d = self.folder(self.items())
        fut = inputs(500.0, ticker="AAA")
        fut["as_of"] = "2026-12-20"
        with open(os.path.join(d, "AAA_2026-12-20_valuation.json"), "w", encoding="utf-8") as fh:
            json.dump(VAL.compute(fut), fh, ensure_ascii=False)
        recs = {x["ticker"]: x for x in RANK.records_from_dir(d, AS_OF, root=NO_TREE)}
        self.assertEqual(recs["AAA"]["calc_date"], AS_OF)


if __name__ == "__main__":
    unittest.main()
