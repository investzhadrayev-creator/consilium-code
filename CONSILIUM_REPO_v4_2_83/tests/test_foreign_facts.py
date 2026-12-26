"""tools/foreign_facts.py -- годы из 20-F и кварталы из таблиц 6-K. consumer-tests, БЕЗ сети, на офлайн-фикстурах.

Пины проверяют СВОЙСТВА: масштаб «тысячи»/«миллионы» меняет число ровно в тысячу раз и записан; нет масштаба/валюты -- число не выдаётся;
накопленный столбец НЕ становится кварталом, а квартал из него получается вычитанием только при наличии предыдущего накопленного;
скорректированная строка не попадает в отчётный ряд; год не сходится -> failed с числами; пересмотр -> оба значения;
прочерк -- не ноль; Nebius: ряды с разной базой не смешиваются; никакого пересчёта валюты и ADR.
"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import foreign_facts as F    # noqa: E402

CIK = "0000000042"


# ---------- фикстуры ----------

def tbl(caption, scale, cols, rows, extra_header=None):
    """caption -- строка текста перед таблицей; scale -- ячейка единиц в заголовке; cols -- тексты столбцов;
    rows -- [(подпись, [значения])]."""
    hdr = "<tr><td>%s</td>%s</tr>" % (scale, "".join("<td>%s</td>" % c for c in cols))
    if extra_header:
        hdr = extra_header + hdr
    body = "".join("<tr><td>%s</td>%s</tr>" % (lab, "".join("<td>%s</td>" % v for v in vals)) for lab, vals in rows)
    return "<html><body><div>%s</div><table>%s%s</table></body></html>" % (caption, hdr, body)


def q_html(end_text, cur, prev, scale="(in thousands of U.S. dollars)", rev=("1,000", "900"), op=("200", "150"), caption="Results"):
    """Таблица: два столбца «Three months ended <end_text> <год>»."""
    return tbl(caption, scale, ["Three months ended %s %d" % (end_text, cur), "Three months ended %s %d" % (end_text, prev)],
               [("Revenues", list(rev)), ("Operating profit", list(op)), ("Net income", ["120", "100"])])


def index_html(docs):
    tr = "".join('<tr><td>%d</td><td>d</td><td><a href="/Archives/edgar/data/42/%s">%s</a></td><td>%s</td><td>1</td></tr>'
                 % (i, n, n, t) for i, (n, t) in enumerate(docs))
    return ('<table class="tableFile" summary="Document Format Files"><tr><th>Seq</th><th>Description</th><th>Document</th>'
            '<th>Type</th><th>Size</th></tr>%s</table>' % tr)


def annual(tag, unit, rows, tx="ifrs-full"):
    """rows: [(end, val, accn, filed, form)] -- годовые факты (start = end - 364 дня)."""
    import datetime as dt
    out = []
    for end, val, accn, filed, form in rows:
        e = dt.date.fromisoformat(end)
        out.append({"start": (e - dt.timedelta(days=364)).isoformat(), "end": end, "val": val, "accn": accn, "filed": filed,
                    "form": form, "fy": e.year})
    return tx, tag, {"units": {unit: out}}


def facts_of(*items, name="ACME CORP"):
    f = {}
    for tx, tag, body in items:
        f.setdefault(tx, {})[tag] = body
    return {"entityName": name, "facts": f}


def make_deps(releases, facts, forms_20f=None, cik=CIK):
    """releases: [{accn, filed, accept (или None), docs: [(имя, тип, html)]}]. 20-F: [(accn, doc, filed, text)]."""
    rows = {"accessionNumber": [], "form": [], "items": [], "filingDate": [], "acceptanceDateTime": [], "primaryDocument": []}
    pages = {}
    for r in releases:
        rows["accessionNumber"].append(r["accn"])
        rows["form"].append("6-K")
        rows["items"].append("")
        rows["filingDate"].append(r["filed"])
        rows["acceptanceDateTime"].append(r.get("accept", r["filed"] + "T21:00:00.000Z"))
        rows["primaryDocument"].append("main.htm")
        for name, typ, html in r["docs"]:
            pages["%s/%s" % (r["accn"].replace("-", ""), name)] = html
        pages["%s/%s-index.htm" % (r["accn"].replace("-", ""), r["accn"])] = index_html([(n, t) for n, t, _ in r["docs"]])
    for accn, doc, filed, text in (forms_20f or []):
        rows["accessionNumber"].append(accn)
        rows["form"].append("20-F")
        rows["items"].append("")
        rows["filingDate"].append(filed)
        rows["acceptanceDateTime"].append(filed + "T10:00:00.000Z")
        rows["primaryDocument"].append(doc)
        pages["%s/%s" % (accn.replace("-", ""), doc)] = text

    def text(url):
        key = "/".join(url.split("/")[-2:])
        if key not in pages:
            raise OSError("404 " + url)
        return pages[key]
    return {"resolve_cik": lambda t: cik if t != "NONE" else None,
            "companyfacts": lambda c: facts,
            "submissions": lambda c: {"filings": {"recent": rows, "files": []}},
            "submissions_page": lambda n: {}, "text": text}


def rel(accn, filed, html, typ="EX-99.1", accept="auto"):
    d = {"accn": accn, "filed": filed, "docs": [("ex991.htm", typ, html)]}
    if accept != "auto":
        d["accept"] = accept
    return d


def seriesrows(res, metric):
    s = res["quarterly"]["series"][metric]
    assert "refusal" not in s, s
    return s["quarters"]


def obs_of(html, std="IFRS", doc_text=""):
    obs, refs = F.extract_doc(html, doc_text or html, std)
    return obs, refs


# ---------- масштаб и валюта ----------

class TestScaleAndCurrency(unittest.TestCase):
    def test_thousands_and_millions_differ_exactly_1000x_and_are_recorded(self):
        o1, _ = obs_of(q_html("September 30,", 2026, 2025, scale="(in thousands of U.S. dollars)"))
        o2, _ = obs_of(q_html("September 30,", 2026, 2025, scale="(in millions of U.S. dollars)"))
        r1 = [o for o in o1 if o["metric"] == "revenue" and o["period_end"] == "2026-09-30"][0]
        r2 = [o for o in o2 if o["metric"] == "revenue" and o["period_end"] == "2026-09-30"][0]
        self.assertEqual(r1["printed"], r2["printed"])
        self.assertEqual(r1["value"], 1000 * 1000.0)
        self.assertEqual(r2["value"], 1000 * 1e6)
        self.assertEqual((r1["scale"], r2["scale"]), (1000, 1000000))
        self.assertEqual(r1["value"], float(r1["printed"].replace(",", "")) * r1["scale"])
        self.assertEqual(r1["currency"], "USD")

    def test_no_scale_means_no_number_and_a_named_refusal(self):
        o, refs = obs_of(q_html("September 30,", 2026, 2025, scale="(U.S. dollars)"))
        self.assertEqual([x for x in o if x["metric"] == "revenue"], [])
        self.assertTrue(any("масштаба" in r["refusal"] for r in refs), refs)

    def test_no_currency_means_no_number_and_a_named_refusal(self):
        o, refs = obs_of(q_html("September 30,", 2026, 2025, scale="(in millions)"))
        self.assertEqual([x for x in o if x["metric"] == "revenue"], [])
        self.assertTrue(any("валюты" in r["refusal"] for r in refs), refs)

    def test_scale_in_the_table_header_beats_a_different_unit_in_the_sentence_before_it(self):
        o, _ = obs_of(q_html("September 30,", 2026, 2025, scale="DKK million", caption="Sales rose by DKK 2.6 billion in the quarter"))
        r = [x for x in o if x["metric"] == "revenue" and x["period_end"] == "2026-09-30"][0]
        self.assertEqual((r["scale"], r["currency"]), (1000000, "DKK"))

    def test_eps_is_never_scaled_and_currency_is_not_converted(self):
        html = tbl("x", "(in millions of euros, except per share)", ["Three months ended Sep 27, 2026"],
                   [("Total net sales", ["11,662"]), ("Income from operations", ["5,173"]), ("Diluted net income per ordinary share", ["12.93"])])
        o, _ = obs_of(html, std="US GAAP")
        e = [x for x in o if x["metric"] == "eps_diluted"][0]
        self.assertEqual((e["value"], e["scale"], e["currency"]), (12.93, 1, "EUR"))


# ---------- периоды ----------

class TestPeriodColumns(unittest.TestCase):
    def test_column_without_a_named_period_end_is_refused(self):
        html = tbl("x", "(in millions of U.S. dollars)", ["Three months ended"], [("Revenues", ["5"]), ("Net income", ["1"])])
        o, refs = obs_of(html)
        self.assertEqual(o, [])
        self.assertTrue(any("конца периода" in r["refusal"] or "названа" in r["refusal"] for r in refs), refs)

    def test_header_naming_two_durations_is_refused_not_read_as_three_months(self):
        html = tbl("x", "(in millions of euros)", ["Three months ended Nine months ended Sep 27, 2026"],
                   [("Total net sales", ["29,755"]), ("Net income", ["10,634"])])
        o, refs = obs_of(html, std="US GAAP")
        self.assertEqual([x for x in o if x["months"] == 3], [])
        self.assertTrue(any("несколько длительностей" in r["refusal"] for r in refs), refs)

    def test_quarter_code_needs_the_document_to_name_a_calendar_period(self):
        html = tbl("x", "DKK million", ["Q3 2026", "Q3 2025"], [("Net sales", ["79,195", "74,976"]), ("Operating profit", ["23,011", "23,682"])])
        o, refs = obs_of(html, doc_text="Financial report")
        self.assertEqual(o, [])
        self.assertTrue(any("не называет календарный период" in r["refusal"] for r in refs), refs)
        o, refs = obs_of(html, doc_text="Financial report for the period 1 January 2026 to 30 September 2026")
        ends = sorted({x["period_end"] for x in o})
        self.assertEqual(ends, ["2025-09-30", "2026-09-30"])
        self.assertTrue(all(x["months"] == 3 for x in o))

    def test_dash_is_absence_not_zero(self):
        html = tbl("x", "(in millions of U.S. dollars)", ["Three months ended September 30, 2026", "Three months ended September 30, 2025"],
                   [("Revenues", ["—", "146.1"]), ("Net income", ["1", "2"])])
        o, refs = obs_of(html)
        self.assertEqual([x for x in o if x["metric"] == "revenue" and x["period_end"] == "2026-09-30"], [])
        self.assertTrue(any("прочерк" in r["refusal"] for r in refs), refs)
        self.assertFalse(any(x["value"] == 0 for x in o))

    def test_percent_and_change_columns_are_not_values(self):
        html = tbl("x", "(in millions of U.S. dollars)", ["Three months ended September 30, 2026", "% change"],
                   [("Revenues", ["980.8", "571%"]), ("Net income", ["1", "2%"])])
        o, _ = obs_of(html)
        self.assertEqual([x["value"] for x in o if x["metric"] == "revenue"], [980.8e6])


# ---------- накопленные столбцы ----------

def ytd_html(months_word, end, vals, cur=2026):
    return tbl("x", "(in thousands of U.S. dollars)", ["%s ended %s %d" % (months_word, end, cur)],
               [("Revenues", [vals[0]]), ("Operating profit", [vals[1]]), ("Net income", [vals[2]])])


class TestCumulativeColumns(unittest.TestCase):
    def _co(self, releases):
        return F.process_company("ACME", "2026-12-26", "2026-01-01",
                                 make_deps(releases, facts_of(annual("Revenue", "USD", [("2025-12-31", 1, "0-0-1", "2026-03-01", "20-F")]))))

    def test_nine_month_column_alone_never_becomes_a_quarter_and_the_refusal_names_the_missing_prior(self):
        r = self._co([rel("0000000042-26-000003", "2026-11-10", ytd_html("Nine months", "September 30,", ["900", "100", "50"]))])
        s = r["quarterly"]["series"]["revenue"]
        self.assertIn("refusal", s)                                  # ни одного квартала
        self.assertTrue(any("нет предыдущего накопленного" in x["refusal"] for x in r["quarterly"]["derivation_refusals"]))

    def test_quarter_by_subtraction_with_both_sides_in_provenance(self):
        h1 = rel("0000000042-26-000002", "2026-08-10", ytd_html("Six months", "June 30,", ["600", "70", "30"]))
        m9 = rel("0000000042-26-000003", "2026-11-10", ytd_html("Nine months", "September 30,", ["900", "100", "50"]))
        r = self._co([h1, m9])
        q = [x for x in seriesrows(r, "revenue") if x["period_end"] == "2026-09-30"][0]
        self.assertEqual(q["method"], "ytd_minus_prior")
        self.assertEqual(q["value"], (900 - 600) * 1000.0)
        y = q["ytd_minus_prior"]
        self.assertEqual((y["ytd_value"], y["prior_value"], y["prior_accn"]), (900000.0, 600000.0, "0000000042-26-000002"))

    def test_a_direct_three_month_column_in_the_same_release_wins_over_subtraction(self):
        html = tbl("x", "(in thousands of U.S. dollars)", ["Three months ended September 30, 2026", "Nine months ended September 30, 2026"],
                   [("Revenues", ["300", "900"]), ("Operating profit", ["30", "100"]), ("Net income", ["10", "50"])])
        r = self._co([rel("0000000042-26-000003", "2026-11-10", html)])
        q = [x for x in seriesrows(r, "revenue") if x["period_end"] == "2026-09-30"]
        self.assertEqual([(x["method"], x["value"]) for x in q], [("direct_3m_column", 300000.0)])

    def test_eps_is_never_subtracted(self):
        def e(months_word, end, v):
            return tbl("x", "(in thousands of U.S. dollars)", ["%s ended %s 2026" % (months_word, end)],
                       [("Revenues", ["1"]), ("Net income", ["1"]), ("Diluted earnings per share", [v])])
        r = self._co([rel("0000000042-26-000002", "2026-08-10", e("Six months", "June 30,", "0.40")),
                      rel("0000000042-26-000003", "2026-11-10", e("Nine months", "September 30,", "0.70"))])
        self.assertIn("refusal", r["quarterly"]["series"]["eps_diluted"])


# ---------- отчётные и скорректированные ----------

class TestBasis(unittest.TestCase):
    def _html(self):
        return tbl("Results", "(in millions of U.S. dollars)", ["Three months ended September 30, 2026"],
                   [("Revenues", ["100"]), ("Operating profit", ["10"]), ("Adjusted operating profit", ["25"]), ("Net income", ["5"])])

    def test_adjusted_row_is_never_the_reported_number(self):
        o, _ = obs_of(self._html())
        rep = [x["value"] for x in o if x["metric"] == "operating_income" and x["basis"] == "reported"]
        adj = [x["value"] for x in o if x["metric"] == "operating_income" and x["basis"] == "adjusted"]
        self.assertEqual(rep, [10e6])
        self.assertEqual(adj, [25e6])

    def test_adjusted_lands_in_its_own_list_not_in_the_series(self):
        r = F.process_company("ACME", "2026-12-26", "2026-01-01", make_deps([rel("0000000042-26-000003", "2026-11-10", self._html())], facts_of(
            annual("Revenue", "USD", [("2025-12-31", 1, "0-0-1", "2026-03-01", "20-F")]))))
        self.assertEqual([x["latest_value"] for x in seriesrows(r, "operating_income")], [10e6])
        self.assertEqual([x["latest_value"] for x in r["quarterly"]["adjusted"]["operating_income"]], [25e6])
        self.assertEqual(r["quarterly"]["adjusted"]["operating_income"][0]["basis"], "adjusted")

    def test_rows_of_a_non_gaap_table_are_not_reported(self):
        html = tbl("Reconciliation of non-IFRS measures", "(in millions of U.S. dollars)", ["Three months ended September 30, 2026"],
                   [("Revenues", ["100"]), ("Operating profit", ["90"]), ("Net income", ["5"])])
        o, _ = obs_of(html)
        self.assertEqual([x for x in o if x["metric"] == "operating_income"], [])

    def test_two_tables_with_different_numbers_for_one_cell_are_refused_not_averaged(self):
        a = tbl("Summary", "(in millions of U.S. dollars)", ["Three months ended September 30, 2026"], [("Revenues", ["100"]), ("Net income", ["5"])])
        b = tbl("Statements", "(in millions of U.S. dollars)", ["Three months ended September 30, 2026"],
                [("Revenues", ["101"]), ("Operating profit", ["10"]), ("Net income", ["5"])])
        o1, _ = obs_of(a)
        o2, _ = obs_of(b)
        good, refs = F.release_observations(o1 + o2)
        self.assertEqual([x for x in good if x["metric"] == "revenue"], [])
        self.assertTrue(any("разные числа" in r["refusal"] for r in refs), refs)

    def test_rounding_difference_between_a_millions_and_a_thousands_table_is_not_a_conflict(self):
        a = tbl("Summary", "(in millions of U.S. dollars)", ["Three months ended September 30, 2026"], [("Revenues", ["398.0"]), ("Net income", ["68"])])
        b = tbl("Statements", "(in thousands of U.S. dollars)", ["Three months ended September 30, 2026"],
                [("Revenues", ["398,049"]), ("Operating profit", ["76,161"]), ("Net income", ["68,023"])])
        good, refs = F.release_observations(obs_of(a)[0] + obs_of(b)[0])
        self.assertEqual([x["value"] for x in good if x["metric"] == "revenue"], [398049000.0])   # таблица выписки, не сводка
        self.assertEqual(refs, [])


# ---------- контроль года ----------

def four_releases(rev):
    """Четыре квартала 2025 одной выручкой каждый (в тысячах) -- по релизу на квартал."""
    ends = [("March 31,", "2025-05-10", "0000000042-25-000001"), ("June 30,", "2025-08-10", "0000000042-25-000002"),
            ("September 30,", "2025-11-10", "0000000042-25-000003"), ("December 31,", "2026-02-10", "0000000042-26-000001")]
    return [rel(a, f, tbl("x", "(in thousands of U.S. dollars)", ["Three months ended %s 2025" % e],
                          [("Revenues", [str(v)]), ("Operating profit", ["10"]), ("Net income", ["5"])]))
            for (e, f, a), v in zip(ends, rev)]


def year_facts(val, tag="Revenue", currency="USD"):
    return facts_of(annual(tag, currency, [("2025-12-31", val, "0000000042-26-000009", "2026-03-20", "20-F")]))


class TestYearCheck(unittest.TestCase):
    def _run(self, rev, annual_value):
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps(four_releases(rev), year_facts(annual_value)))
        return [x for x in seriesrows(r, "revenue")], r["quarterly"]["series"]["revenue"]["year_checks"]

    def test_four_quarters_equal_to_the_year_is_ok(self):
        rows, checks = self._run([100, 200, 300, 400], 1000 * 1000)
        self.assertEqual({x["year_check"] for x in rows}, {"ok"})
        self.assertEqual(checks[0]["sum_of_quarters"], 1000000.0)

    def test_half_percent_boundary_is_ok_just_above_is_failed_with_numbers(self):
        rows, checks = self._run([100, 200, 300, 400], 1005 * 1000)           # расхождение 0,4975 %
        self.assertEqual({x["year_check"] for x in rows}, {"ok"})
        rows, checks = self._run([100, 200, 300, 400], 1006 * 1000)           # 0,5964 %
        self.assertEqual({x["year_check"] for x in rows}, {"failed"})
        n = rows[0]["year_check_numbers"]
        self.assertEqual((n["sum_of_quarters"], n["annual_value"]), (1000000.0, 1006000.0))
        self.assertGreater(n["difference_pct"], 0.5)
        self.assertEqual(checks[0]["result"], "failed")

    def test_a_year_with_three_quarters_is_not_checkable_not_ok(self):
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps(four_releases([100, 200, 300, 400])[:3], year_facts(1000000)))
        rows = seriesrows(r, "revenue")
        self.assertTrue(all(x["year_check"].startswith("not_checkable") and "3 из 4" in x["year_check"] for x in rows), rows)

    def test_currency_of_quarters_must_equal_currency_of_the_year(self):
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps(four_releases([100, 200, 300, 400]), year_facts(1000000, currency="EUR")))
        self.assertTrue(all("валюта" in x["year_check"] for x in seriesrows(r, "revenue")))

    def test_eps_is_not_summed_against_the_year(self):
        def e(end, filed, accn):
            return rel(accn, filed, tbl("x", "(in thousands of U.S. dollars)", ["Three months ended %s 2025" % end],
                                        [("Revenues", ["1"]), ("Net income", ["1"]), ("Diluted earnings per share", ["0.10"])]))
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps([e("March 31,", "2025-05-10", "0000000042-25-000001")], year_facts(1)))
        self.assertTrue(seriesrows(r, "eps_diluted")[0]["year_check"].startswith("not_applicable"))

    def test_capex_sign_convention_does_not_fake_a_mismatch(self):
        def e(end, filed, accn):
            return rel(accn, filed, tbl("x", "(in thousands of U.S. dollars)", ["Three months ended %s 2025" % end],
                                        [("Revenues", ["1"]), ("Net income", ["1"]), ("Purchase of property, plant and equipment", ["(250)"])]))
        rels = [e(a, f, c) for (a, f, c) in [("March 31,", "2025-05-10", "0000000042-25-000001"), ("June 30,", "2025-08-10", "0000000042-25-000002"),
                                             ("September 30,", "2025-11-10", "0000000042-25-000003"), ("December 31,", "2026-02-10", "0000000042-26-000001")]]
        facts = facts_of(annual("PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities", "USD",
                                [("2025-12-31", 1000000, "0000000042-26-000009", "2026-03-20", "20-F")]))
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps(rels, facts))
        self.assertEqual({x["year_check"] for x in seriesrows(r, "capex")}, {"ok"})


# ---------- пересмотр ----------

class TestRestated(unittest.TestCase):
    def _two(self, prev_value):
        old = rel("0000000042-25-000003", "2025-11-10", q_html("September 30,", 2025, 2024, rev=("1,000", "900")))
        new = rel("0000000042-26-000003", "2026-11-10", q_html("September 30,", 2026, 2025, rev=("1,200", prev_value)))
        return F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps([old, new], facts_of(
            annual("Revenue", "USD", [("2025-12-31", 1, "0-0-1", "2026-03-01", "20-F")]))))

    def test_prior_year_quarter_that_changed_is_restated_and_both_values_are_kept(self):
        r = self._two("1,050")
        q = [x for x in seriesrows(r, "revenue") if x["period_end"] == "2025-09-30"][0]
        self.assertTrue(q["restated"])
        self.assertEqual(q["value"], 1000000.0)                                 # как опубликовано в первый раз
        self.assertEqual(q["latest_value"], 1050000.0)
        self.assertEqual([o["value"] for o in q["observations"]], [1000000.0, 1050000.0])
        self.assertEqual([o["accn"] for o in q["observations"]], ["0000000042-25-000003", "0000000042-26-000003"])

    def test_identical_prior_year_quarter_is_not_restated(self):
        r = self._two("1,000")
        q = [x for x in seriesrows(r, "revenue") if x["period_end"] == "2025-09-30"][0]
        self.assertFalse(q["restated"])
        self.assertEqual(len(q["observations"]), 2)

    def test_rounding_in_the_comparative_is_not_a_restatement(self):
        old = rel("0000000042-25-000003", "2025-11-10", tbl("x", "(in thousands of U.S. dollars)", ["Three months ended September 30, 2025"],
                                                           [("Revenues", ["282,483"]), ("Net income", ["1"])]))
        new = rel("0000000042-26-000003", "2026-11-10", tbl("x", "(in millions of U.S. dollars)", ["Three months ended September 30, 2025"],
                                                           [("Revenues", ["282.5"]), ("Net income", ["1"])]))
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps([old, new], facts_of(
            annual("Revenue", "USD", [("2025-12-31", 1, "0-0-1", "2026-03-01", "20-F")]))))
        q = seriesrows(r, "revenue")[0]
        self.assertFalse(q["restated"], q)


# ---------- продолжающаяся деятельность (Nebius) ----------

class TestContinuingOperations(unittest.TestCase):
    def _r(self, ticker):
        pre = rel("0000000042-24-000001", "2024-05-10", tbl("Results of operations", "(in millions of U.S. dollars)", ["Three months ended March 31, 2024"],
                                                            [("Revenues", ["100"]), ("Income from operations", ["10"]), ("Net income", ["5"])]))
        post = rel("0000000042-24-000002", "2024-08-10", tbl("Results of continuing operations; Toloka is presented within discontinued operations",
                                                             "(in millions of U.S. dollars)", ["Three months ended June 30, 2024"],
                                                             [("Revenues", ["12"]), ("Income from operations", ["-80"]), ("Net income", ["-90"])]))
        return F.process_company(ticker, "2026-12-26", "2024-01-01", make_deps([pre, post], facts_of(
            annual("Revenues", "USD", [("2024-12-31", 1, "0-0-1", "2025-03-01", "20-F")], tx="us-gaap"))))

    def test_quarters_with_different_bases_are_never_in_one_series(self):
        r = self._r("NBIS")
        s = r["quarterly"]["series"]["revenue"]
        self.assertTrue(s["mixed_continuing_operations"])
        self.assertNotIn("quarters", s)
        self.assertEqual({k: [q["period_end"] for q in v] for k, v in s["quarters_by_basis"].items()},
                         {"continuing_operations_false": ["2024-03-31"], "continuing_operations_true": ["2024-06-30"]})

    def test_flag_is_on_every_number_for_nebius_and_absent_for_others(self):
        s = self._r("NBIS")["quarterly"]["series"]["revenue"]
        for v in s["quarters_by_basis"].values():
            for q in v:
                self.assertIn(q["continuing_operations"], (True, False))
        other = self._r("ACME")["quarterly"]["series"]["revenue"]
        self.assertNotIn("mixed_continuing_operations", other)
        self.assertTrue(all(q["continuing_operations"] is None for q in other["quarters"]))


# ---------- годы ----------

class TestYears(unittest.TestCase):
    def test_taxonomy_is_read_from_data_and_standard_is_named(self):
        for tx, std, tag in (("ifrs-full", "IFRS", "Revenue"), ("us-gaap", "US GAAP", "Revenues")):
            rows = [("%d-12-31" % y, 100 + y, "0000000042-%02d-000001" % (y % 100 + 1), "%d-03-01" % (y + 1), "20-F") for y in range(2014, 2026)]
            y, meta = F.years_block(facts_of(annual(tag, "USD", rows, tx=tx)))
            self.assertEqual(meta["accounting_standard"], std)
            seq = y["revenue"]
            self.assertEqual(len(seq), 8)
            self.assertEqual([r["end"] for r in seq], ["%d-12-31" % k for k in range(2018, 2026)])
            r = seq[-1]
            for k in ("currency", "accounting_standard", "tag", "accn", "filed", "start", "end"):
                self.assertTrue(r[k], k)
            self.assertEqual((r["currency"], r["tag"]), ("USD", tag))

    def test_only_20f_forms_count_and_a_10k_fact_is_ignored(self):
        f = facts_of(annual("Revenue", "USD", [("2024-12-31", 1, "a-1", "2025-03-01", "10-K"), ("2023-12-31", 2, "a-2", "2024-03-01", "20-F")]))
        y, _ = F.years_block(f)
        self.assertEqual([r["end"] for r in y["revenue"]], ["2023-12-31"])

    def test_currency_is_the_filing_unit_never_converted(self):
        y, _ = F.years_block(facts_of(annual("Revenue", "DKK", [("2025-12-31", 309064000000, "a-1", "2026-02-04", "20-F")])))
        r = y["revenue"][0]
        self.assertEqual((r["currency"], r["value"]), ("DKK", 309064000000))

    def test_eps_unit_gives_the_currency_not_a_per_share_currency(self):
        y, _ = F.years_block(facts_of(annual("Revenue", "EUR", [("2025-12-31", 1, "a-1", "2026-02-04", "20-F")]),
                                      annual("DilutedEarningsLossPerShare", "EUR/shares", [("2025-12-31", 24.07, "a-1", "2026-02-04", "20-F")])))
        self.assertEqual(y["eps_diluted"][0]["currency"], "EUR")

    def test_amended_filing_wins_and_the_old_value_stays_visible(self):
        y, _ = F.years_block(facts_of(annual("Revenue", "USD", [("2025-12-31", 100, "a-1", "2026-03-01", "20-F"),
                                                              ("2025-12-31", 110, "a-2", "2026-06-01", "20-F/A")])))
        r = y["revenue"][0]
        self.assertEqual((r["value"], r["form"]), (110, "20-F/A"))
        self.assertEqual(r["other_values"][0]["value"], 100)

    def test_missing_series_is_a_named_refusal_not_an_empty_list(self):
        y, _ = F.years_block(facts_of(annual("Revenue", "USD", [("2025-12-31", 1, "a-1", "2026-03-01", "20-F")])))
        self.assertIn("refusal", y["operating_income"])
        self.assertIn("ProfitLossFromOperatingActivities", y["operating_income"]["refusal"])

    def test_no_20f_facts_at_all_is_a_named_refusal(self):
        y, meta = F.years_block(facts_of(annual("Revenue", "USD", [("2025-12-31", 1, "a-1", "2026-03-01", "10-K")])))
        self.assertIsNone(y)
        self.assertIn("refusal", meta)

    def test_debt_parts_are_not_summed(self):
        f = facts_of(annual("Revenue", "USD", [("2025-12-31", 1, "a-1", "2026-03-01", "20-F")]))
        import datetime as dt
        f["facts"]["ifrs-full"]["NoncurrentPortionOfNoncurrentBorrowings"] = {"units": {"USD": [
            {"end": "2025-12-31", "val": 7, "accn": "a-1", "filed": "2026-03-01", "form": "20-F"}]}}
        y, _ = F.years_block(f)
        tags = {r["tag"] for r in y["debt_noncurrent"]}
        self.assertEqual(tags, {"NoncurrentPortionOfNoncurrentBorrowings"})
        self.assertIn("refusal", y["debt_current"])
        self.assertNotIn("debt_total", y)


# ---------- провенанс ----------

class TestProvenance(unittest.TestCase):
    def test_every_quarter_carries_accn_file_title_labels_scale_currency_and_acceptance_time(self):
        r = F.process_company("ACME", "2026-12-26", "2026-01-01", make_deps(
            [rel("0000000042-26-000003", "2026-11-10", q_html("September 30,", 2026, 2025, caption="CONSOLIDATED STATEMENTS"), accept="2026-11-10T21:07:00.000Z")],
            facts_of(annual("Revenue", "USD", [("2025-12-31", 1, "0-0-1", "2026-03-01", "20-F")]))))
        q = seriesrows(r, "revenue")[0]
        self.assertEqual(q["accn"], "0000000042-26-000003")
        self.assertEqual(q["file"], "ex991.htm")
        self.assertEqual(q["table_title"], "CONSOLIDATED STATEMENTS")
        self.assertEqual(q["row_label"], "Revenues")
        self.assertEqual(q["column_label"], "Three months ended September 30, 2026")
        self.assertEqual((q["scale"], q["currency"], q["accounting_standard"]), (1000, "USD", "IFRS"))
        self.assertEqual(q["acceptance_datetime"], "2026-11-10T21:07:00.000Z")

    def test_missing_acceptance_time_is_a_refusal_not_the_filing_date(self):
        r = F.process_company("ACME", "2026-12-26", "2026-01-01", make_deps(
            [rel("0000000042-26-000003", "2026-11-10", q_html("September 30,", 2026, 2025), accept=None)],
            facts_of(annual("Revenue", "USD", [("2025-12-31", 1, "0-0-1", "2026-03-01", "20-F")]))))
        q = seriesrows(r, "revenue")[0]
        self.assertIn("refusal", q["acceptance_datetime"])

    def test_a_table_without_a_title_line_names_that_instead_of_inventing_one(self):
        html = "<html><body><table><tr><td>(in thousands of U.S. dollars)</td><td>Three months ended September 30, 2026</td></tr>" \
               "<tr><td>Revenues</td><td>5</td></tr><tr><td>Net income</td><td>1</td></tr></table></body></html>"
        o, _ = obs_of(html)
        self.assertIn("refusal", [x for x in o if x["metric"] == "revenue"][0]["table_title"])

    def test_primary_document_is_used_only_when_there_is_no_exhibit(self):
        deps = make_deps([{"accn": "0000000042-26-000003", "filed": "2026-11-10",
                           "docs": [("main.htm", "6-K", q_html("September 30,", 2026, 2025))]}],
                         facts_of(annual("Revenue", "USD", [("2025-12-31", 1, "0-0-1", "2026-03-01", "20-F")])))
        r = F.process_company("ACME", "2026-12-26", "2026-01-01", deps)
        self.assertEqual(r["quarterly"]["releases"][0]["release_kind"], "primary_document")


# ---------- ADR ----------

class TestAdr(unittest.TestCase):
    def _deps(self, text):
        return make_deps([], facts_of(), forms_20f=[("0000000042-26-000012", "f20.htm", "2026-02-04", text)])

    def test_ratio_is_the_verbatim_sentence_with_its_source(self):
        t = "<html><body><p>American Depositary Receipts, each representing one B Share</p></body></html>"
        a = F.adr_ratio(CIK, self._deps(t))
        self.assertIn("each representing one B Share", a["quote"])
        self.assertEqual((a["accn"], a["file"]), ("0000000042-26-000012", "f20.htm"))
        self.assertIn("НЕ пересчитываются", a["note"])

    def test_no_phrase_means_refusal_never_a_default_one_to_one(self):
        a = F.adr_ratio(CIK, self._deps("<html><body><p>Class A ordinary shares, par value 0.01</p></body></html>"))
        self.assertIn("refusal", a)
        self.assertNotIn("1:1", json.dumps(a, ensure_ascii=False))

    def test_no_20f_is_a_refusal(self):
        self.assertIn("refusal", F.adr_ratio(CIK, make_deps([], facts_of())))


# ---------- main, отчёты ----------

class TestMainAndReports(unittest.TestCase):
    def _run(self, tickers, deps, **kw):
        d = tempfile.mkdtemp()
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = F.main(["--as-of", "2026-12-26", "--tickers", tickers, "--out-dir", d] + kw.get("extra", []), deps=deps)
        return code, d

    def _deps(self):
        return make_deps([rel("0000000042-26-000003", "2026-11-10", q_html("September 30,", 2026, 2025))],
                         facts_of(annual("Revenue", "USD", [("2025-12-31", 1, "0-0-1", "2026-03-01", "20-F")])))

    def test_no_user_agent_means_no_network(self):
        old = os.environ.pop("SEC_USER_AGENT", None)
        try:
            d = tempfile.mkdtemp()
            with redirect_stdout(io.StringIO()):
                code = F.main(["--as-of", "2026-12-26", "--tickers", "ASML", "--out-dir", d])
            self.assertEqual(code, 2)
            self.assertEqual(os.listdir(d), [])
        finally:
            if old is not None:
                os.environ["SEC_USER_AGENT"] = old

    def test_bad_arguments_exit_2(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(F.main(["--as-of", "not-a-date", "--tickers", "X", "--out-dir", "/tmp/zz"], deps=self._deps()), 2)

    def test_one_company_down_the_other_still_written_exit_0_all_down_exit_4(self):
        code, d = self._run("NONE,ACME", self._deps())
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(os.path.join(d, "ACME_2026-12-26.json")))
        none = json.load(open(os.path.join(d, "NONE_2026-12-26.json")))
        self.assertIn("CIK", none["refusals"][0]["refusal"])
        code, d = self._run("NONE", self._deps())
        self.assertEqual(code, 4)

    def test_a_crash_in_one_company_is_a_named_refusal_and_the_rest_continue(self):
        deps = self._deps()
        orig = deps["companyfacts"]
        deps["companyfacts"] = lambda c: (_ for _ in ()).throw(RuntimeError("boom")) if self._flag else orig(c)
        self._flag = True
        code, d = self._run("ACME", deps)
        self.assertEqual(code, 4)
        r = json.load(open(os.path.join(d, "ACME_2026-12-26.json")))
        self.assertIn("boom", r["refusals"][0]["refusal"])

    def test_coverage_names_refusals_and_year_failures_and_pr_table_has_currency_and_link(self):
        rels = four_releases([100, 200, 300, 400])
        code, d = self._run("ACME", make_deps(rels, year_facts(1100 * 1000)), extra=["--since", "2025-01-01"])
        self.assertEqual(code, 0)
        cov = open(os.path.join(d, "COVERAGE_2026-12-26.md"), encoding="utf-8").read()
        self.assertIn("год не сходится", cov)
        self.assertIn("failed: 4", cov)
        tab = open(os.path.join(d, "PR_TABLE_2026-12-26.md"), encoding="utf-8").read()
        self.assertIn("USD", tab)
        self.assertIn("https://www.sec.gov/Archives/edgar/data/42/", tab)

    def test_output_goes_only_where_asked(self):
        code, d = self._run("ACME", self._deps())
        self.assertEqual(sorted(os.listdir(d)), ["ACME_2026-12-26.json", "COVERAGE_2026-12-26.md", "PR_TABLE_2026-12-26.md"])


class TestSlideTextLayer(unittest.TestCase):
    """ASML: таблиц нет, есть скрытый текстовый слой слайдов; колонки размечены двойными пробелами и датами в заголовке."""
    HDR = ('<DIV><FONT size="1" style="font-size:1pt;color:white">Three months ended Sep 28, Dec 31,  (Unaudited, &#8364;, in millions) 2025 2025 '
           'Total net sales  7,516.0  9,718.1  Income from operations  2,468.4  3,431.1  Net income  2,124.5  2,839.6  '
           'Summary US GAAP Quarterly Summary US GAAP Consolidated Statements of Operations </FONT></DIV>')

    def test_quarter_columns_are_read_with_dates_from_the_slide_header(self):
        o, _ = F.extract_doc("<html><body>" + self.HDR + "</body></html>", "x", "US GAAP")
        r = {(x["metric"], x["period_end"]): x for x in o}
        self.assertEqual(r[("revenue", "2025-09-28")]["value"], 7516.0e6)
        self.assertEqual(r[("operating_income", "2025-12-31")]["value"], 3431.1e6)
        self.assertEqual(r[("revenue", "2025-09-28")]["table_source"], "slide_text_layer")
        self.assertEqual(r[("revenue", "2025-09-28")]["currency"], "EUR")

    def test_a_slide_block_without_column_header_gives_no_numbers(self):
        blk = ('<DIV><FONT size="1" style="font-size:1pt;color:white">Cash flows from operating activities Net income  2,124.5  4,960.4  '
               'Net cash provided by operating activities  100.0  200.0 </FONT></DIV>')
        o, refs = F.extract_doc("<html><body>" + blk + "</body></html>", "x", "US GAAP")
        self.assertEqual(o, [])


if __name__ == "__main__":
    unittest.main()
