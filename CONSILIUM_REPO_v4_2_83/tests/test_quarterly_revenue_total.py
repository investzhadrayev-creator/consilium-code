"""#1575 tools/quarterly_facts.py -- итоговая выручка (MELI: тег без процентов по кредитам). consumer-tests, БЕЗ сети.

Проверяется СВОЙСТВО, а не форма: выручка обязана сходиться с валовой прибылью + себестоимостью того же периода (1 %).
Более широкий тег берётся, только если сходится он; число, которое проверить нельзя, не меняется и не объявляется полным.
Образец -- настоящие числа MELI (10-Q за III квартал 2026, companyfacts): Revenues 10 750, тег без процентов 7 506,
валовая прибыль 4 384, CostOfGoodsAndServicesSold 6 366, операционная прибыль 676 (млн). Читатель -- core2_cards.metrics.
"""
import copy
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "tools"))
import quarterly_facts as Q        # noqa: E402
import core2_cards as C            # noqa: E402
import test_quarterly_facts as T   # noqa: E402

M = 1_000_000
ENDS = ["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
STARTS = ["2025-01-01", "2025-04-01", "2025-07-01", "2025-10-01", "2026-01-01", "2026-04-01", "2026-07-01"]
NARROW = "RevenueFromContractWithCustomerExcludingAssessedTax"
# млн: выручка-итог, тег без процентов, валовая прибыль, себестоимость (= итог - валовая), операционная прибыль
TOTAL = [6000, 6400, 7000, 8759, 8845, 10169, 10750]
NARROW_V = [4200, 4500, 4900, 5900, 6065, 7055, 7506]
GP = [2400, 2600, 2900, 3784, 3862, 4159, 4384]
OI = [400, 450, 500, 889, 611, 683, 676]


def series(tag_vals, skip=()):
    rows = []
    for i, v in enumerate(tag_vals):
        if v is None or i in skip:
            continue
        rows.append({"start": STARTS[i], "end": ENDS[i], "val": v * M, "form": "10-Q", "accn": "0001099590-26-%06d" % (i + 1),
                     "filed": "2026-%02d-15" % (i % 9 + 1), "fy": 2026, "fp": "Q%d" % (i % 4 + 1)})
    return ("USD", rows)


def company(total=TOTAL, narrow=NARROW_V, gp=GP, cost=None, oi=OI, total_skip=(0, 1), total_tag="Revenues"):
    """Две строки выручки; у тега-итога нет первых кварталов -- по покрытию выигрывает узкий тег."""
    us = {}
    if total is not None:
        us[total_tag] = series(total, skip=total_skip)
    if narrow is not None:
        us[NARROW] = series(narrow)
    if gp is not None:
        us["GrossProfit"] = series(gp)
    if cost is None and gp is not None and total is not None:
        cost = [t - g for t, g in zip(total, gp)]
    if cost is not None:
        us["CostOfGoodsAndServicesSold"] = series(cost)
    us["OperatingIncomeLoss"] = series(oi)
    return T.facts(us)


def build(fx, n=8):
    return T.run(fx, ticker="MELI", n=n, as_of="2026-12-30")


def rev(res, end):
    return T.qby(res, end)["fields"]["revenue"]


class TestTotalLineWins(unittest.TestCase):
    def test_property_total_line_chosen_though_narrow_tag_has_wider_coverage(self):
        res = build(company())
        f = rev(res, "2026-09-30")
        self.assertEqual((f["value"], f["tag"]), (10750 * M, "Revenues"))
        self.assertEqual(res["tags_chosen"]["revenue"], "Revenues")
        c = [x for x in res["tag_conflicts"] if x["field"] == "revenue"][0]      # выбор громкий: причина и оба значения в файле
        self.assertEqual((c["chosen"], c["rejected"][0]["tag"], c["rejected"][0]["value_at_check"]), ("Revenues", NARROW, 7506 * M))
        self.assertEqual(c["gross_profit_plus_cost_of_revenue"], 10750 * M)

    def test_property_no_quarter_mixes_the_two_tags(self):
        res = build(company())
        for q in res["quarters"]:
            f = q["fields"]["revenue"]
            if "value" in f:
                self.assertEqual(f["tag"], "Revenues", q["period_end"])
        f = rev(res, "2025-03-31")          # у итога этого квартала нет: значение узкого тега НЕ подставляется
        self.assertNotIn("value", f)
        self.assertIn("refusal", f)

    def test_property_every_chosen_quarter_reconciles_with_gross_profit_plus_cost(self):
        res = build(company())
        for q in res["quarters"]:
            fl = q["fields"]
            if "value" in fl["revenue"]:
                tgt = fl["gross_profit"]["value"] + (TOTAL[ENDS.index(q["period_end"])] - GP[ENDS.index(q["period_end"])]) * M
                self.assertLessEqual(abs(fl["revenue"]["value"] - tgt) / tgt, Q.REV_TOL, q["period_end"])
                self.assertNotIn("revenue_partial", fl["revenue"])


class TestConsumerCard(unittest.TestCase):
    def test_consumer_card_margin_is_6_3_percent_not_9_0(self):
        res = build(company())
        self.assertEqual(rev(res, "2026-09-30")["value"], 10_750 * M)
        m = C.metrics(dict(res, _file="x"), None, None)
        self.assertNotIn("refusal", m)
        self.assertEqual(round(m["opm_q"] * 100, 1), 6.3)
        narrow_only = C.metrics(dict(build(company(total=None)), _file="x"), None, None)
        self.assertEqual(round(narrow_only["opm_q"] * 100, 1), 9.0)      # контроль: без итоговой строки ловушка воспроизводится


class TestNegativeControls(unittest.TestCase):
    def test_single_revenue_line_is_unchanged(self):
        fx = company(total=None, cost=[n - g for n, g in zip(NARROW_V, GP)])
        res = build(fx)
        f = rev(res, "2026-09-30")
        self.assertEqual((f["value"], f["tag"]), (7506 * M, NARROW))
        self.assertNotIn("revenue_partial", f)
        self.assertNotIn("tag_conflicts", res)

    def test_property_bigger_tag_not_corroborated_is_not_taken(self):
        # Revenues больше, но валовая прибыль + себестоимость сходятся с узким тегом: больший тег -- не итог
        fx = company(cost=[n - g for n, g in zip(NARROW_V, GP)])
        res = build(fx)
        self.assertEqual(rev(res, "2026-09-30")["tag"], NARROW)
        self.assertNotIn("tag_conflicts", res)

    def test_property_total_that_fails_reconciliation_in_another_quarter_is_not_taken(self):
        # в последнем квартале Revenues сходится, но в июне сходится узкий тег, а Revenues нет: тег-итог не «не хуже» -- не берём
        cost = [t - g for t, g in zip(TOTAL, GP)]
        cost[5] = NARROW_V[5] - GP[5]
        res = build(company(cost=cost))
        self.assertEqual(rev(res, "2026-09-30")["tag"], NARROW)
        self.assertNotIn("tag_conflicts", res)

    def test_property_neither_tag_reconciles_keeps_the_narrow_one_and_marks_it(self):
        # валовая прибыль + себестоимость не сходятся НИ с одним тегом: «больше» не значит «итог» -- выбор не меняется, неполнота названа
        res = build(company(cost=[1000] * 7))
        f = rev(res, "2026-09-30")
        self.assertEqual((f["value"], f["tag"]), (7506 * M, NARROW))
        self.assertIn("revenue_partial", f)
        self.assertNotIn("tag_conflicts", res)

    def test_property_total_missing_in_the_latest_quarter_is_not_taken(self):
        # QVCG: итог подтверждается на одном старом квартале, а в свежих его нет -- замена стёрла бы историю: не берём
        fx = company(total_skip=(0, 1, 6))        # итогового тега нет в последнем квартале, узкий тег там есть
        fx["facts"]["us-gaap"]["Revenues"]["units"]["USD"] = [r for r in fx["facts"]["us-gaap"]["Revenues"]["units"]["USD"] if r["end"] != "2026-09-30"]
        res = build(fx)
        f = rev(res, "2026-09-30")
        self.assertEqual((f["value"], f["tag"]), (7506 * M, NARROW))
        self.assertNotIn("tag_conflicts", res)

    def test_no_gross_profit_means_nothing_claimed_and_nothing_changed(self):
        res = build(company(gp=None, cost=[t - g for t, g in zip(TOTAL, GP)]))
        f = rev(res, "2026-09-30")
        self.assertEqual((f["value"], f["tag"]), (7506 * M, NARROW))
        self.assertNotIn("revenue_partial", f)        # проверить нельзя -> ни «полная», ни «неполная»


class TestRevenuePartial(unittest.TestCase):
    def test_property_mismatch_without_better_tag_is_marked_with_numbers_not_replaced(self):
        cost = [n - g for n, g in zip(NARROW_V, GP)]
        cost[-1] = cost[-1] - 1000        # себестоимость меньше -> сумма 4 384 + 2 122 = 6 506, выручка 7 506: расхождение >1 %
        res = build(company(total=None, cost=cost))
        f = rev(res, "2026-09-30")
        self.assertEqual(f["value"], 7506 * M)
        p = f["revenue_partial"]
        self.assertEqual((p["revenue"], p["gross_profit"], p["cost_of_revenue"]), (7506 * M, 4384 * M, (7506 - 4384 - 1000) * M))
        self.assertEqual(p["gross_profit_plus_cost_of_revenue"], p["gross_profit"] + p["cost_of_revenue"])
        self.assertTrue(p["reason"])
        self.assertNotIn("revenue_partial", rev(res, "2026-06-30"))      # соседний квартал сошёлся: пометки нет

    def test_property_within_one_percent_is_not_marked(self):
        cost = [n - g for n, g in zip(NARROW_V, GP)]
        cost[-1] += 30                    # 30 из 7 506 = 0,4 %
        res = build(company(total=None, cost=cost))
        self.assertNotIn("revenue_partial", rev(res, "2026-09-30"))


def add_tag(fx, tag, vals, skip=()):
    """Ещё один тег выручки в тех же фактах (USD, квартальные строки)."""
    fx["facts"]["us-gaap"][tag] = {"units": {"USD": series(vals, skip=skip)[1]}}


class TestBestOfSeveralTags(unittest.TestCase):
    """(#1577 п.3) Два кандидата-итога сходятся с валовой прибылью + себестоимостью: берётся тот, что подтверждён на бо́льшем числе кварталов,
    независимо от того, какой из них обходится первым (порядок обхода -- покрытие, затем приоритет тега в таблице)."""
    TOTAL2 = [round(v * 1.003) for v in TOTAL]        # второй тег-итог в пределах 1 % от первого: сходится так же

    def test_property_more_corroborated_quarters_wins_when_it_is_visited_first(self):
        fx = company()                                 # Revenues: кварталы 2..6 (пять) -- обходится первым (покрытие выше)
        add_tag(fx, "SalesRevenueNet", self.TOTAL2, skip=(0, 1, 2, 3))      # три квартала
        res = build(fx)
        self.assertEqual(rev(res, "2026-09-30")["tag"], "Revenues")
        c = [x for x in res["tag_conflicts"] if x["field"] == "revenue"][0]
        self.assertEqual((c["chosen"], c["quarters_compared"]), ("Revenues", 5))

    def test_property_more_corroborated_quarters_wins_when_it_is_visited_last(self):
        fx = company()
        # тег с большим приоритетом в таблице обходится первым при равном покрытии, но подтверждён на трёх кварталах (в двух он равен узкому
        # тегу и не «больше» его), а Revenues -- на пяти
        add_tag(fx, "RevenueFromContractWithCustomerIncludingAssessedTax", [None, None, NARROW_V[2], NARROW_V[3], TOTAL[4], TOTAL[5], TOTAL[6]])
        res = build(fx)
        self.assertEqual(rev(res, "2026-09-30")["tag"], "Revenues")
        c = [x for x in res["tag_conflicts"] if x["field"] == "revenue"][0]
        self.assertEqual((c["chosen"], c["quarters_compared"]), ("Revenues", 5))


class TestGridOrder(unittest.TestCase):
    def test_property_replacement_is_judged_at_the_freshest_quarter_of_the_chosen_tag(self):
        # узкий тег кончается на III кв. 2026 - 1, итог доходит до последнего квартала сетки: сетка идёт по возрастанию,
        # «самый свежий квартал выбранного тега» -- 2026-06-30, и итог там подтверждён
        res = build(company(narrow=NARROW_V[:6] + [None]))
        self.assertEqual(rev(res, "2026-09-30")["tag"], "Revenues")
        self.assertEqual(rev(res, "2026-06-30")["tag"], "Revenues")
        c = [x for x in res["tag_conflicts"] if x["field"] == "revenue"][0]
        self.assertEqual(c["check_period"], "2026-06-30")

    def test_grid_is_ascending_by_period_end(self):
        res = build(company())
        ends = [q["period_end"] for q in res["quarters"] if q["period_end"]]
        self.assertEqual(ends, sorted(ends))
        self.assertEqual(ends[-1], "2026-09-30")


class TestReconciliationLine(unittest.TestCase):
    """(#1577 п.2) «Сверено» и «не сверялось» различимы: одна строка в файле компании, а не пометка в каждой ячейке."""

    def test_no_gross_profit_names_the_gap_once_for_the_whole_file(self):
        res = build(company(gp=None, cost=[t - g for t, g in zip(TOTAL, GP)]))
        r = res["revenue_reconciliation"]
        self.assertEqual((r["status"], r["quarters_reconciled"]), (Q.REV_NOT_RECONCILED, 0))
        self.assertIn("нет валовой прибыли", r["reason"])
        self.assertNotIn("нет себестоимости", r["reason"])
        self.assertTrue(all("revenue_partial" not in q["fields"]["revenue"] for q in res["quarters"]))      # в ячейках ничего не утверждается

    def test_no_cost_of_revenue_names_the_gap(self):
        res = build(company(total=None))              # валовая прибыль есть, себестоимости нет ни под одним тегом
        r = res["revenue_reconciliation"]
        self.assertEqual(r["status"], Q.REV_NOT_RECONCILED)
        self.assertIn("нет себестоимости", r["reason"])
        self.assertNotIn("нет валовой прибыли", r["reason"])

    def test_some_quarters_unchecked_is_a_different_status_with_the_counts(self):
        cost = [t - g for t, g in zip(TOTAL, GP)]
        res = build(company(gp=GP[:4] + [None] * 3, cost=cost))
        r = res["revenue_reconciliation"]
        self.assertEqual(r["status"], Q.REV_PART_RECONCILED)
        self.assertEqual((r["quarters_reconciled"], r["quarters_with_revenue"]), (4, 7))      # выручка в 7 кварталах; валовая прибыль только в первых 4
        self.assertIn("нет валовой прибыли в 3 кв.", r["reason"])

    def test_fully_reconciled_company_has_no_line(self):
        self.assertNotIn("revenue_reconciliation", build(company()))

    def test_non_positive_target_is_not_checked_and_not_marked(self):
        # валовая прибыль + себестоимость = 0: сверять не с чем, «неполная» не объявляется и процент расхождения не выдумывается
        res = build(company(total=None, gp=[0] * 7, cost=[0] * 7))
        f = rev(res, "2026-09-30")
        self.assertNotIn("revenue_partial", f)
        self.assertEqual(res["revenue_reconciliation"]["status"], Q.REV_NOT_RECONCILED)
        self.assertIn("не положительна", res["revenue_reconciliation"]["reason"])


if __name__ == "__main__":
    unittest.main()
