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


# =====================================================================================================================
# Доработка #1325 (задача #1326)
# =====================================================================================================================

def core_html(end_text, year, scale="(in thousands of U.S. dollars)", rev="1,000", op="200", ni="120", caption="Results"):
    return tbl(caption, scale, ["Three months ended %s %d" % (end_text, year)], [("Revenues", [rev]), ("Operating profit", [op]), ("Net income", [ni])])


def one_metric_html(end_text, year):
    return tbl("Other news", "(in thousands of U.S. dollars)", ["Three months ended %s %d" % (end_text, year)], [("Revenues", ["5"])])


def md_rows(md):
    """Строки таблицы PR_TABLE -> списки ячеек (без строки заголовка и разделителя)."""
    out = []
    for ln in md.splitlines():
        if ln.startswith("| ") and not ln.startswith("| Компания") and not ln.startswith("|---"):
            out.append([c.strip() for c in ln.strip().strip("|").split(" | ")])
    return out


def pr_header(md):
    """Строка заголовка таблицы PR_TABLE (шапка с временем прогона стоит выше -- по номеру строки её не ищем)."""
    return [ln for ln in md.splitlines() if ln.startswith("| Компания")][0]


def A(accn, filed):
    return dict(accn=accn, filing_date=filed)


def ob(**kw):
    """Наблюдение одного релиза для derive_quarters (накопленный или квартальный столбец)."""
    d = {"basis": "reported", "metric": "revenue", "months": 9, "period_end": "2026-09-30", "value": 900.0, "currency": "USD",
         "accounting_standard": "IFRS", "continuing_operations": None, "table_scope": "full_statement", "accn": "B", "filing_date": "2026-11-10",
         "file": "b.htm", "row_label": "Revenues", "column_label": "Nine months ended September 30, 2026", "printed": "900",
         "decimals": 0, "scale": 1}
    d.update(kw)
    return d


def prior6(**kw):
    base = dict(months=6, period_end="2026-06-30", value=600.0, accn="A", filing_date="2026-08-10", file="a.htm", printed="600",
                column_label="Six months ended June 30, 2026")
    base.update(kw)
    return ob(**base)


# ---------- пункт 1: релиз не исчезает молча ----------

class TestDocumentRefusals(unittest.TestCase):
    def _run(self, as_of="2025-12-31"):
        rels = [rel("0000000042-25-000001", "2025-05-10", core_html("March 31,", 2025)),
                rel("0000000042-25-000002", "2025-08-12", one_metric_html("June 30,", 2025)),
                rel("0000000042-25-000003", "2025-11-10", core_html("September 30,", 2025))]
        return F.process_company("ACME", as_of, "2025-01-01", make_deps(rels, year_facts(1)))

    def test_a_document_with_fewer_than_two_core_metrics_is_recorded_with_accn_file_and_date(self):
        refs = self._run()["quarterly"]["document_refusals"]
        self.assertEqual([(x["accn"], x["file"], x["filing_date"]) for x in refs], [("0000000042-25-000002", "ex991.htm", "2025-08-12")])
        self.assertIn("refusal", refs[0])

    def test_the_record_says_how_many_core_metrics_were_found_and_which(self):
        x = self._run()["quarterly"]["document_refusals"][0]
        self.assertEqual((x["found_count"], x["found_metrics"]), (1, ["revenue"]))

    def test_a_normal_release_is_not_listed_as_refused(self):
        accns = {x["accn"] for x in self._run()["quarterly"]["document_refusals"]}
        self.assertNotIn("0000000042-25-000001", accns)
        self.assertNotIn("0000000042-25-000003", accns)

    def test_a_document_with_no_numbers_at_all_is_recorded_with_zero(self):
        rels = [rel("0000000042-25-000002", "2025-08-12", "<html><body><p>Annual meeting notice</p></body></html>")]
        r = F.process_company("ACME", "2025-12-31", "2025-01-01", make_deps(rels, year_facts(1)))
        self.assertEqual([(x["found_count"], x["found_metrics"]) for x in r["quarterly"]["document_refusals"]], [(0, [])])


class TestMissingReleaseQuarter(unittest.TestCase):
    def _run(self, as_of="2025-12-31"):
        rels = [rel("0000000042-25-000001", "2025-05-10", core_html("March 31,", 2025)),
                rel("0000000042-25-000002", "2025-08-12", one_metric_html("June 30,", 2025)),
                rel("0000000042-25-000003", "2025-11-10", core_html("September 30,", 2025))]
        return F.process_company("ACME", as_of, "2025-01-01", make_deps(rels, year_facts(1)))

    def test_a_quarter_without_its_own_release_is_named_with_the_skipped_document(self):
        m = self._run()["quarterly"]["missing_release_quarters"]
        self.assertEqual([x["quarter_end"] for x in m], ["2025-06-30"])
        self.assertEqual([d["accn"] for d in m[0]["skipped_documents"]], ["0000000042-25-000002"])

    def test_a_quarter_too_recent_to_have_a_release_is_not_called_missing(self):
        m = self._run(as_of="2025-10-20")["quarterly"]["missing_release_quarters"]      # 2025-09-30 + 45 дней > as_of
        self.assertEqual([x["quarter_end"] for x in m], ["2025-06-30"])

    def test_coverage_has_a_separate_line_for_the_missing_quarter(self):
        cov = F.coverage_md("2025-12-31", [self._run()])
        self.assertIn("| ACME | нет релиза за квартал 2025-06-30 |", cov)
        self.assertNotIn("нет релиза за квартал 2025-03-31", cov)


# ---------- пункт 2: PR_TABLE ----------

class TestPrTable(unittest.TestCase):
    OLD, NEW = "0000000042-25-000003", "0000000042-26-000003"

    def _restated(self):
        old = rel(self.OLD, "2025-11-10", q_html("September 30,", 2025, 2024, rev=("1,000", "900")))
        new = rel(self.NEW, "2026-11-10", q_html("September 30,", 2026, 2025, rev=("1,200", "1,050")))
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps([old, new], year_facts(1)))
        return {row[1]: row for row in md_rows(F.last_four_table([r]))}

    def test_number_currency_and_link_come_from_one_release_the_latest_one(self):
        row = self._restated()["2025-09-30"]
        self.assertEqual(row[3], "1.05")                                      # 1 050 тыс. = 1,05 млн из НОВОГО релиза
        self.assertIn(self.NEW, row[8])
        self.assertNotIn(self.OLD, row[8])
        self.assertEqual(row[5], "USD")

    def test_the_link_points_at_the_document_that_holds_the_printed_number(self):
        row = self._restated()["2025-09-30"]
        self.assertIn("/000000004226000003/ex991.htm", row[8])

    def test_columns_year_convergence_and_restated_are_there_and_say_yes_for_a_changed_number(self):
        old = rel(self.OLD, "2025-11-10", q_html("September 30,", 2025, 2024))
        new = rel(self.NEW, "2026-11-10", q_html("September 30,", 2026, 2025, rev=("1,200", "1,050")))
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps([old, new], year_facts(1)))
        md = F.last_four_table([r])
        self.assertIn("Сходимость года", pr_header(md))
        self.assertIn("Пересмотрено", pr_header(md))
        rows = {x[1]: x for x in md_rows(md)}
        self.assertEqual(rows["2025-09-30"][7], "да")
        self.assertEqual(rows["2026-09-30"][7], "нет")
        self.assertIn("not_checkable", rows["2026-09-30"][6])

    def test_revenue_and_profit_from_different_releases_give_two_links(self):
        a = rel(self.OLD, "2025-11-10", tbl("x", "(in thousands of U.S. dollars)", ["Three months ended September 30, 2025"],
                                            [("Revenues", ["1,000"]), ("Net income", ["5"])]))
        b = rel(self.NEW, "2026-11-10", tbl("x", "(in thousands of U.S. dollars)", ["Three months ended September 30, 2025"],
                                            [("Operating profit", ["70"]), ("Net income", ["5"])]))
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps([a, b], year_facts(1)))
        row = md_rows(F.last_four_table([r]))[0]
        self.assertIn(self.OLD, row[8])
        self.assertIn(self.NEW, row[8])

    def test_one_release_gives_one_link(self):
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps([rel(self.OLD, "2025-11-10", core_html("September 30,", 2025))], year_facts(1)))
        row = md_rows(F.last_four_table([r]))[0]
        self.assertEqual(row[8].count("]("), 1)

    def test_rows_of_different_bases_are_separate_rows_with_their_own_numbers(self):
        r = TestContinuingOperations()._r("NBIS")
        rows = {x[1]: x for x in md_rows(F.last_four_table([r]))}
        self.assertEqual((rows["2024-03-31"][2], rows["2024-03-31"][3]), ("False", "100"))
        self.assertEqual((rows["2024-06-30"][2], rows["2024-06-30"][3]), ("True", "12"))

    def test_millions_are_exact_decimal_no_significant_digit_is_rounded(self):
        self.assertEqual(F.millions(9718100000.0), "9718.1")
        self.assertEqual(F.millions(398049000.0), "398.049")
        self.assertEqual(F.millions(-130199999.99999999), "-130.2")
        self.assertEqual(F.millions(1234.0), "0.001234")


# ---------- пункт 3: вычитание накопленных ----------

class TestSubtractionBase(unittest.TestCase):
    def _q(self, ytd, prior):
        return F.derive_quarters([ytd, prior])

    def _refused(self, **diff):
        quarters, refs = self._q(ob(), prior6(**diff))
        self.assertEqual([q for q in quarters if q["method"] == "ytd_minus_prior" and q["period_end"] == "2026-09-30"], [])
        mine = [x for x in refs if x["period_end"] == "2026-09-30"]
        self.assertEqual(len(mine), 1)
        self.assertIn("нет предыдущего накопленного", mine[0]["refusal"])
        return mine[0]["refusal"]

    def test_same_base_prior_is_subtracted(self):
        quarters, refs = self._q(ob(), prior6())
        self.assertEqual([(q["method"], q["value"]) for q in quarters if q["period_end"] == "2026-09-30"], [("ytd_minus_prior", 300.0)])

    def test_a_prior_in_another_currency_is_never_subtracted(self):
        self._refused(currency="EUR")

    def test_a_prior_under_another_accounting_standard_is_never_subtracted(self):
        self._refused(accounting_standard="US GAAP")

    def test_a_prior_with_another_continuing_operations_base_is_never_subtracted(self):
        self._refused(continuing_operations=True)

    def test_a_prior_from_a_table_of_another_scope_is_never_subtracted(self):
        self._refused(table_scope="continuing_operations_summary")

    def test_the_refusal_names_what_differs(self):
        why = self._refused(currency="EUR")
        self.assertIn("EUR", why)

    def test_a_prior_from_the_same_release_wins_over_a_later_filed_other_release(self):
        z = prior6(accn="Z", filing_date="2026-11-10", value=600.0)
        same = prior6(accn="B", filing_date="2026-11-10", value=650.0, file="b.htm")
        other = prior6()
        quarters, _ = F.derive_quarters([ob(), other, same, z])
        q = [x for x in quarters if x["method"] == "ytd_minus_prior"][0]
        self.assertEqual(q["value"], 250.0)
        self.assertEqual(q["ytd_minus_prior"]["prior_accn"], "B")
        self.assertTrue(q["ytd_minus_prior"]["same_release"])
        self.assertFalse(q["mixed_vintage"])

    def test_cumulative_revised_between_releases_and_not_found_in_one_release_is_mixed_vintage_with_both_accn(self):
        quarters, _ = F.derive_quarters([ob(), prior6(), prior6(accn="C", filing_date="2026-09-10", value=610.0, file="c.htm")])
        q = [x for x in quarters if x["method"] == "ytd_minus_prior"][0]
        self.assertTrue(q["mixed_vintage"])
        self.assertEqual(q["mixed_vintage_accns"], ["A", "B", "C"])
        self.assertEqual(q["value"], 290.0)                                   # против позднейшей редакции; обе записаны
        self.assertEqual([x["value"] for x in q["ytd_minus_prior"]["prior_values_seen"]], [600.0, 610.0])

    def test_an_unrevised_prior_from_another_release_is_not_mixed_vintage(self):
        quarters, _ = F.derive_quarters([ob(), prior6(), prior6(accn="C", filing_date="2026-09-10", value=600.0, file="c.htm")])
        q = [x for x in quarters if x["method"] == "ytd_minus_prior"][0]
        self.assertFalse(q["mixed_vintage"])
        self.assertNotIn("mixed_vintage_accns", q)

    def test_the_mark_reaches_the_quarterly_series_output(self):
        h1 = rel("0000000042-26-000002", "2026-08-10", ytd_html("Six months", "June 30,", ["600", "70", "30"]))
        h1b = rel("0000000042-26-000004", "2026-09-10", ytd_html("Six months", "June 30,", ["610", "70", "30"]))
        m9 = rel("0000000042-26-000003", "2026-11-10", ytd_html("Nine months", "September 30,", ["900", "100", "50"]))
        r = F.process_company("ACME", "2026-12-26", "2026-01-01", make_deps([h1, h1b, m9], facts_of(
            annual("Revenue", "USD", [("2025-12-31", 1, "0-0-1", "2026-03-01", "20-F")]))))
        q = [x for x in seriesrows(r, "revenue") if x["period_end"] == "2026-09-30"][0]
        self.assertTrue(q["mixed_vintage"])
        self.assertTrue(set(q["mixed_vintage_accns"]) >= {"0000000042-26-000002", "0000000042-26-000003", "0000000042-26-000004"})

    def test_two_documents_of_one_release_with_different_subtraction_results_are_refused_not_picked(self):
        a = ob(file="f1.htm", value=900.0)
        b = ob(file="f2.htm", value=905.0, printed="905")
        quarters, refs = F.derive_quarters([a, b, prior6()])
        self.assertEqual([q for q in quarters if q["method"] == "ytd_minus_prior"], [])
        self.assertTrue(any("разные числа вычитанием" in r["refusal"] and "f1.htm" in r["refusal"] and "f2.htm" in r["refusal"] for r in refs), refs)

    def test_two_documents_of_one_release_with_the_same_result_give_one_quarter(self):
        quarters, _ = F.derive_quarters([ob(file="f1.htm"), ob(file="f2.htm"), prior6()])
        self.assertEqual(len([q for q in quarters if q["method"] == "ytd_minus_prior"]), 1)

    def test_table_scope_is_read_from_the_text_before_the_table(self):
        c = tbl("Set out below is a summary of cash flows from continuing operations", "(in millions of U.S. dollars)",
                ["Three months ended June 30, 2026"], [("Revenues", ["1"])])
        f = tbl("Condensed statements", "(in millions of U.S. dollars)", ["Three months ended June 30, 2026"], [("Revenues", ["1"])])
        self.assertEqual({o["table_scope"] for o in obs_of(c)[0]}, {"continuing_operations_summary"})
        self.assertEqual({o["table_scope"] for o in obs_of(f)[0]}, {"full_statement"})


# ---------- пункт 4: база года ----------

class TestYearBasis(unittest.TestCase):
    CAP = "Results of continuing operations; Toloka is presented within discontinued operations"

    def _run(self, annual_op, with_ni=True, ni=100, nic=100):
        ends = [("March 31,", "2025-05-10", "0000000042-25-000001"), ("June 30,", "2025-08-10", "0000000042-25-000002"),
                ("September 30,", "2025-11-10", "0000000042-25-000003"), ("December 31,", "2026-02-10", "0000000042-26-000001")]
        rels = [rel(a, f, tbl(self.CAP, "(in millions of U.S. dollars)", ["Three months ended %s 2025" % e],
                              [("Revenues", ["100"]), ("Income from operations", ["-%d" % (10 * (i + 1))]), ("Net income", ["5"])]))
                for i, (e, f, a) in enumerate(ends)]
        yr = [("2025-12-31", None, "0000000042-26-000009", "2026-03-20", "20-F")]

        def one(tag, val):
            return annual(tag, "USD", [(y[0], val, y[2], y[3], y[4]) for y in yr], tx="us-gaap")
        items = [one("Revenues", 400000000), one("OperatingIncomeLoss", annual_op)]
        if with_ni:
            items += [one("NetIncomeLoss", ni), one("IncomeLossFromContinuingOperations", nic)]
        r = F.process_company("NBIS", "2026-12-26", "2025-01-01", make_deps(rels, facts_of(*items)))
        return seriesrows(r, "operating_income")

    def test_quarters_and_year_on_different_bases_are_not_checkable_with_the_reason_not_failed(self):
        rows = self._run(-100000000, ni=100, nic=100)                  # в 20-F общая = от продолжающейся: прекращённой деятельности нет
        self.assertEqual({x["year_check"].split(":")[0] for x in rows}, {"not_checkable"})
        self.assertIn("база кварталов continuing_operations=True", rows[0]["year_check"])
        self.assertIn("база года из 20-F continuing_operations=False", rows[0]["year_check"])

    def test_same_base_and_a_real_difference_stays_failed(self):
        rows = self._run(-103000000, ni=82, nic=10)
        self.assertEqual({x["year_check"] for x in rows}, {"failed"})
        self.assertGreater(rows[0]["year_check_numbers"]["difference_pct"], 0.5)

    def test_same_base_and_equal_sums_is_ok(self):
        rows = self._run(-100000000, ni=82, nic=10)
        self.assertEqual({x["year_check"] for x in rows}, {"ok"})

    def test_year_base_not_established_is_named_not_guessed(self):
        rows = self._run(-100000000, with_ni=False)
        self.assertTrue(all(x["year_check"].startswith("not_checkable: база года по 20-F не установлена") for x in rows), rows[0]["year_check"])

    def test_company_without_the_flag_is_checked_as_before(self):
        rows = TestYearCheck()._run([100, 200, 300, 400], 1000 * 1000)[0]
        self.assertEqual({x["year_check"] for x in rows}, {"ok"})


# ---------- пункт 6: валюта при restated, ADR ----------

class TestCurrencyAndAdr(unittest.TestCase):
    def test_same_number_in_another_currency_is_a_restatement_with_both_currencies_named(self):
        old = rel("0000000042-25-000003", "2025-11-10", tbl("x", "(in thousands of U.S. dollars)", ["Three months ended September 30, 2025"],
                                                           [("Revenues", ["1,000"]), ("Net income", ["1"])]))
        new = rel("0000000042-26-000003", "2026-11-10", tbl("x", "(in thousands of euros)", ["Three months ended September 30, 2025"],
                                                           [("Revenues", ["1,000"]), ("Net income", ["1"])]))
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps([old, new], facts_of(
            annual("Revenue", "USD", [("2025-12-31", 1, "0-0-1", "2026-03-01", "20-F")]))))
        q = seriesrows(r, "revenue")[0]
        self.assertTrue(q["restated"])
        self.assertIn("USD -> EUR", q["restated_note"])
        self.assertEqual((q["currency"], q["latest_currency"]), ("USD", "EUR"))

    def test_adr_quote_is_a_verbatim_piece_of_the_20f_text(self):
        t = "<html><body><p>Title of each class: American Depositary Receipts, each representing one B Share, DKK 0.20 par</p></body></html>"
        a = F.adr_ratio(CIK, make_deps([], facts_of(), forms_20f=[("0000000042-26-000012", "f20.htm", "2026-02-04", t)]))
        plain = F.clean(F.R.to_text("f20.htm", t))
        self.assertIn(a["quote"], plain)
        self.assertTrue(a["quote"].startswith("American Depositary Receipts, each representing"))
        self.assertEqual(a["url"].rsplit("/", 1)[-1], "f20.htm")


# ---------- пункт 7: зависимость от earnings_releases ----------

class TestEarningsReleasesContract(unittest.TestCase):
    """foreign_facts берёт из tools/earnings_releases.py имена R.<имя>. Переименование там должно ронять ЭТОТ тест, а не молча ломать ночной прогон."""
    NEEDED = {"ef", "parse_index", "EX_RE", "to_text", "_live_deps", "ROW_KEYS"}

    def _used(self):
        import ast
        src = open(os.path.join(os.path.dirname(REPO), "tools", "foreign_facts.py"), encoding="utf-8").read()
        return {n.attr for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "R"}

    def test_every_name_the_module_takes_from_earnings_releases_exists_there(self):
        import earnings_releases as ER
        used = self._used()
        self.assertTrue(used >= self.NEEDED, "модуль перестал использовать ожидаемые имена или тест устарел: %s" % sorted(self.NEEDED - used))
        missing = sorted(n for n in used | self.NEEDED if not hasattr(ER, n))
        self.assertEqual(missing, [], "в earnings_releases нет имён: %s" % missing)

    def test_the_parts_have_the_shape_the_module_relies_on(self):
        import earnings_releases as ER
        self.assertTrue(ER.EX_RE.match("EX-99.1") and ER.EX_RE.match("EX-99") and not ER.EX_RE.match("EX-10.1"))
        for k in ("accessionNumber", "form", "filingDate", "acceptanceDateTime", "primaryDocument"):
            self.assertIn(k, ER.ROW_KEYS)
        docs = ER.parse_index(index_html([("a.htm", "EX-99.1")]))
        self.assertEqual([(d["name"], d["type"]) for d in docs], [("a.htm", "EX-99.1")])
        self.assertIn("hello", ER.to_text("a.htm", "<html><body><p>hello</p></body></html>"))
        self.assertTrue(callable(ER._live_deps))
        self.assertIs(F.R, ER)

# =====================================================================================================================
# Задача #1330
# =====================================================================================================================

def slide(text):
    return '<DIV><FONT size="1" style="font-size:1pt;color:white">%s</FONT></DIV>' % text


OPS_Q = ("Three months ended Sep 28, Dec 31,  (%s, in millions &#8364;, except per share data) 2025 2025 "
         "Total net sales  7,516.0  9,718.1  Income from operations  2,468.4  3,431.1  Net income  2,124.5  2,839.6 ")
CASH_Q = ("Cash flows from operating activities Net income  2,124.5  2,839.6  Depreciation and amortization  274.6  255.2  "
          "Net cash provided by (used in)  operating activities  559.1  11,410.3  Cash flows from investing activities "
          "Purchase of property, plant and  equipment  (295.9)  (447.9)  Net cash provided by (used in)  investing activities  (1,927.8)  (1,006.3)  "
          "Three months ended Sep 28, Dec 31,   (unaudited, in millions &#8364;) 2025 2025 Cash flows from financing activities "
          "Dividend paid  (619.6)  (619.2) ")


def doc_of(*blocks):
    return "<html><body>" + "".join(slide(b) for b in blocks) + "</body></html>"


class TestSlideHeaderCaseAndPlacement(unittest.TestCase):
    """ASML #1330: релизы 2025 пишут «(unaudited, ...)» со строчной буквы, релиз 2026 -- «(Unaudited, ...)»; смысл заголовка тот же."""

    def _vals(self, word):
        o, _ = F.extract_doc(doc_of(OPS_Q % word), "x", "US GAAP")
        return sorted((x["metric"], x["period_end"], x["value"]) for x in o)

    def test_the_case_of_the_word_unaudited_does_not_change_what_is_read(self):
        low, up = self._vals("unaudited"), self._vals("Unaudited")
        self.assertEqual(low, up)
        self.assertIn(("revenue", "2025-09-28", 7516.0e6), low)
        self.assertEqual(len(low), 6)

    def test_operating_cash_and_capex_rows_above_a_lower_header_are_taken_when_net_income_matches_the_titled_table(self):
        o, refs = F.extract_doc(doc_of(OPS_Q % "unaudited", CASH_Q), "x", "US GAAP")
        r = {(x["metric"], x["period_end"]): x for x in o}
        self.assertEqual(r[("ocf", "2025-09-28")]["value"], 559.1e6)
        self.assertEqual(r[("ocf", "2025-12-31")]["value"], 11410.3e6)
        self.assertEqual(r[("capex", "2025-12-31")]["value"], -447.9e6)
        self.assertIn("совпала с явно озаглавленной таблицей документа по 2 столбцам", r[("ocf", "2025-09-28")]["header_inferred"])
        self.assertNotIn("подтверждён", r[("ocf", "2025-09-28")]["header_inferred"])
        self.assertEqual(r[("ocf", "2025-09-28")]["months"], 3)

    def test_a_net_income_that_does_not_match_gives_no_cash_numbers_and_a_named_reason(self):
        bad = CASH_Q.replace("Net income  2,124.5  2,839.6", "Net income  2,124.5  2,839.7")
        o, refs = F.extract_doc(doc_of(OPS_Q % "unaudited", bad), "x", "US GAAP")
        self.assertEqual([x for x in o if x["metric"] in ("ocf", "capex")], [])
        self.assertTrue(any("не принят" in x["refusal"] and x["metric"] == "ocf" for x in refs), refs)

    def test_without_a_titled_table_to_compare_with_nothing_is_taken_from_a_lower_header(self):
        o, refs = F.extract_doc(doc_of(CASH_Q), "x", "US GAAP")
        self.assertEqual([x for x in o if x["metric"] in ("ocf", "capex")], [])
        self.assertTrue(any(x["metric"] == "ocf" for x in refs))

    def test_a_block_without_net_income_row_is_not_taken_from_a_lower_header(self):
        nb = CASH_Q.replace("Cash flows from operating activities Net income  2,124.5  2,839.6  ", "Cash flows from operating activities ")
        o, refs = F.extract_doc(doc_of(OPS_Q % "unaudited", nb), "x", "US GAAP")
        self.assertEqual([x for x in o if x["metric"] == "ocf"], [])
        self.assertTrue(any("нет строки «Net income»" in x["refusal"] or "строки «Net income»" in x["refusal"] for x in refs), refs)

    def test_a_header_naming_three_and_six_months_in_one_row_is_still_refused_not_split_by_order(self):
        two = ("Three months ended Six months ended Jun 29, Jun 28, Jun 29, Jun 28,  (unaudited, in millions &#8364;) 2025 2026 2025 2026 "
               "Total net sales  7,691.7  9,326.5  15,433.2  18,093.4  Net income  2,290.3  2,917.6  4,645.3  5,674.3 ")
        o, refs = F.extract_doc(doc_of(two), "x", "US GAAP")
        self.assertEqual(o, [])
        self.assertTrue(refs and all("несколько длительностей" in x["refusal"] for x in refs))

    def test_section_title_glued_to_the_first_row_does_not_hide_capex(self):
        self.assertEqual(F.classify_label("Cash flows from investing activities Purchase of property, plant and equipment"), ("capex", False))
        self.assertEqual(F.classify_label("Cash flows from operating activities Net income"), (None, False))


class TestMixedVintageIsVisible(unittest.TestCase):
    def _co(self, year_value=900000):
        h1 = rel("0000000042-26-000002", "2026-08-10", ytd_html("Six months", "June 30,", ["600", "70", "30"]))
        h1b = rel("0000000042-26-000004", "2026-09-10", ytd_html("Six months", "June 30,", ["610", "70", "30"]))
        m9 = rel("0000000042-26-000003", "2026-11-10", ytd_html("Nine months", "September 30,", ["900", "100", "50"]))
        return F.process_company("ACME", "2026-12-26", "2026-01-01", make_deps([h1, h1b, m9], facts_of(
            annual("Revenue", "USD", [("2025-12-31", 1, "0-0-1", "2026-03-01", "20-F")]))))

    def test_the_quarter_carries_the_accns_of_the_mixed_editions_in_the_series(self):
        q = [x for x in seriesrows(self._co(), "revenue") if x["period_end"] == "2026-09-30"][0]
        self.assertTrue(q["latest_mixed_vintage"])
        self.assertTrue({"0000000042-26-000002", "0000000042-26-000004"} <= set(q["latest_mixed_vintage_accns"]))

    def test_pr_table_has_a_separate_column_naming_the_accns_and_it_is_not_the_restated_flag(self):
        md = F.last_four_table([self._co()])
        self.assertIn("Смешанные редакции", pr_header(md))
        row = [x for x in md_rows(md) if x[1] == "2026-09-30"][0]
        self.assertIn("0000000042-26-000004", row[9])
        self.assertNotEqual(row[9], "нет")
        clean_row = [x for x in md_rows(F.last_four_table([TestRestated()._two("1,050")])) if x[1] == "2025-09-30"][0]
        self.assertEqual(clean_row[9], "нет")

    def test_coverage_has_a_line_for_the_mixed_quarter_with_accn(self):
        cov = F.coverage_md("2026-12-26", [self._co()])
        self.assertTrue(any("смешанные редакции (mixed_vintage): revenue 2026-09-30" in ln and "0000000042-26-000004" in ln for ln in cov.splitlines()), cov)

    def _year(self, mixed):
        rels = four_releases([100, 200, 300, 400])
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps(rels, year_facts(1000000)))
        rows = seriesrows(r, "revenue")
        if mixed:
            for x in rows[:1]:
                x["latest_mixed_vintage"], x["latest_mixed_vintage_accns"] = True, ["A-1", "B-2"]
        ysum = F.year_checks(rows, F.years_block(year_facts(1000000))[0], "revenue")
        return rows, ysum

    def test_a_year_with_a_mixed_quarter_is_not_a_bare_ok(self):
        rows, ysum = self._year(True)
        self.assertNotEqual({x["year_check"] for x in rows}, {"ok"})
        self.assertTrue(all(x["year_check"].startswith("ok: ") and "mixed_vintage" in x["year_check"] and "A-1" in x["year_check"] for x in rows))
        self.assertEqual(ysum[0]["result"], "ok")
        self.assertEqual(ysum[0]["mixed_vintage_quarters"][0]["accns"], ["A-1", "B-2"])

    def test_a_year_without_a_mixed_quarter_stays_bare_ok(self):
        rows, ysum = self._year(False)
        self.assertEqual({x["year_check"] for x in rows}, {"ok"})
        self.assertNotIn("mixed_vintage_quarters", ysum[0])


class TestNotCheckableReasonsAreDistinct(unittest.TestCase):
    def test_three_quarters_and_different_base_are_named_differently_in_pr_table_and_coverage(self):
        r3 = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps(four_releases([100, 200, 300, 400])[:3], year_facts(1000000)))
        rows3 = seriesrows(r3, "revenue")
        self.assertEqual({F.check_key(x) for x in rows3}, {"not_checkable (нет четырёх кварталов)"})
        rb = TestYearBasis()._run(-100000000, ni=100, nic=100)
        self.assertEqual({F.check_key(x) for x in rb}, {"not_checkable (разная база)"})
        self.assertIn("not_checkable (нет четырёх кварталов): 3", F.coverage_md("2026-12-26", [r3]))
        self.assertIn("not_checkable (нет четырёх кварталов)", F.last_four_table([r3]))

    def test_base_not_established_is_not_called_different_base(self):
        rows = TestYearBasis()._run(-100000000, with_ni=False)
        self.assertEqual({F.check_key(x) for x in rows}, {"not_checkable (база года не установлена)"})


class TestMissingReleaseReasons(unittest.TestCase):
    def _run(self, break_what=None, second=True):
        rels = [rel("0000000042-25-000001", "2025-05-10", core_html("March 31,", 2025)),
                rel("0000000042-25-000003", "2025-11-10", core_html("September 30,", 2025))]
        if second:
            rels.insert(1, rel("0000000042-25-000002", "2025-08-12", core_html("June 30,", 2025) if break_what else one_metric_html("June 30,", 2025)))
        deps = make_deps(rels, year_facts(1))
        inner = deps["text"]

        def text(url):
            if break_what == "index" and "000000004225000002" in url and url.endswith("-index.htm"):
                raise OSError("timeout " + url)
            if break_what == "doc" and "000000004225000002" in url and url.endswith("ex991.htm"):
                raise OSError("timeout " + url)
            return inner(url)
        deps["text"] = text
        return F.process_company("ACME", "2025-12-31", "2025-01-01", deps)

    def _q2(self, res):
        return [x for x in res["quarterly"]["missing_release_quarters"] if x["quarter_end"] == "2025-06-30"][0]

    def test_a_document_that_was_not_received_is_a_network_cause_with_filing_date(self):
        res = self._run("doc")
        x = self._q2(res)
        self.assertEqual(x["causes"], ["document_not_received"])
        self.assertIn("сбой сети", x["refusal"])
        self.assertNotIn("нет цифр", x["refusal"])
        self.assertEqual(x["skipped_documents"][0]["filing_date"], "2025-08-12")
        self.assertIn("timeout", x["skipped_documents"][0]["refusal"])

    def test_an_index_page_that_was_not_received_reaches_the_missing_quarter(self):
        x = self._q2(self._run("index"))
        self.assertEqual(x["causes"], ["index_not_received"])
        self.assertEqual([d["accn"] for d in x["skipped_documents"]], ["0000000042-25-000002"])

    def test_a_release_with_no_numbers_is_a_different_cause_from_a_network_failure(self):
        x = self._q2(self._run(None))
        self.assertEqual(x["causes"], ["no_numbers"])
        self.assertIn("не найдено цифр", x["refusal"])
        self.assertNotIn("сбой сети", x["refusal"])

    def test_no_filing_at_all_is_a_third_cause(self):
        x = self._q2(self._run(None, second=False))
        self.assertEqual(x["causes"], ["no_filings"])
        self.assertEqual(x["skipped_documents"], [])
        self.assertIn("нет ни одной подачи 6-K", x["refusal"])

    def test_the_cause_reaches_coverage(self):
        cov = F.coverage_md("2025-12-31", [self._run("doc")])
        self.assertTrue(any("нет релиза за квартал 2025-06-30" in ln and "сбой сети" in ln for ln in cov.splitlines()), cov)


class TestReleaseLagBoundary(unittest.TestCase):
    def _missing(self, as_of):
        rels = [rel("0000000042-25-000001", "2025-05-10", core_html("March 31,", 2025))]
        r = F.process_company("ACME", as_of, "2025-01-01", make_deps(rels, year_facts(1)))
        return [x["quarter_end"] for x in r["quarterly"]["missing_release_quarters"]]

    def test_the_lag_is_45_days(self):
        self.assertEqual(F.RELEASE_LAG_DAYS, 45)

    def test_quarter_end_plus_45_days_is_the_first_day_it_may_be_called_missing(self):
        self.assertEqual(self._missing("2025-08-14"), ["2025-06-30"])        # 30 июня + 45 дней
        self.assertEqual(self._missing("2025-08-13"), [])                    # на день раньше -- ещё не назван пропавшим


class TestRestatedQuartersInAFailedYear(unittest.TestCase):
    """NVO #1330: сумма кварталов из редакций разных дат не сходится с годом -- пересмотренные кварталы названы с обоими числами и accn."""
    OLD = ["0000000042-25-000001", "0000000042-25-000002"]

    def test_failed_year_lists_restated_quarters_with_first_and_latest_values_and_accn(self):
        rels = four_releases([100, 200, 300, 400])
        rels.append(rel("0000000042-26-000005", "2026-05-10", q_html("March 31,", 2026, 2025, rev=("500", "130"))))
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps(rels, year_facts(1000000)))
        y = [c for c in r["quarterly"]["series"]["revenue"]["year_checks"] if c["fiscal_year_end"] == "2025-12-31"][0]
        self.assertEqual(y["result"], "failed")
        rq = y["restated_quarters"]
        self.assertEqual([(x["period_end"], x["first_value"], x["latest_value"], x["delta"]) for x in rq], [("2025-03-31", 100000.0, 130000.0, 30000.0)])
        self.assertEqual((rq[0]["first_accn"], rq[0]["latest_accn"]), ("0000000042-25-000001", "0000000042-26-000005"))
        self.assertEqual(len(y["unrestated_quarters"]), 3)
        self.assertEqual(y["sum_of_first_publication"], 1000000.0)
        cov = F.coverage_md("2026-12-26", [r])
        self.assertIn("пересмотрено кварталов года 1", cov)
        self.assertIn("0000000042-26-000005", cov)

    def test_a_year_without_restatements_has_no_such_field(self):
        rels = four_releases([100, 200, 300, 400])
        r = F.process_company("ACME", "2026-12-26", "2025-01-01", make_deps(rels, year_facts(1000000)))
        self.assertNotIn("restated_quarters", r["quarterly"]["series"]["revenue"]["year_checks"][0])


if __name__ == "__main__":
    unittest.main()


# =====================================================================================================================
# Задача #1345: честная дата расчёта, заголовки таблиц, состав капитальных затрат, Nebius
# =====================================================================================================================

import datetime as _dt
import hashlib as _hl

UTC = _dt.timezone.utc


def at(y, mo, d, h=7, mi=33, s=15, tz=UTC):
    return lambda: _dt.datetime(y, mo, d, h, mi, s, tzinfo=tz)


def _read(d, name):
    with open(os.path.join(d, name), encoding="utf-8") as f:
        return f.read()


class TestRunDateIsHonest(unittest.TestCase):
    """as-of не бывает позже фактической даты (UTC); время прогона записано отдельно; готовый файл не перезаписывается."""

    def _deps(self):
        return make_deps([rel("0000000042-26-000003", "2026-11-10", q_html("September 30,", 2026, 2025))],
                         facts_of(annual("Revenue", "USD", [("2025-12-31", 1, "0-0-1", "2026-03-01", "20-F")])))

    def _run(self, d, as_of, now, extra=()):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = F.main(["--as-of", as_of, "--tickers", "ACME", "--out-dir", d] + list(extra), deps=self._deps(), now=now)
        return code, buf.getvalue()

    def test_an_as_of_later_than_the_actual_utc_date_is_refused_and_nothing_is_written(self):
        d = tempfile.mkdtemp()
        code, out = self._run(d, "2026-12-27", at(2026, 12, 26, 23, 59))
        self.assertEqual(code, 2)
        self.assertIn("позже фактической даты", out)
        self.assertIn("2026-12-26", out)
        self.assertEqual(os.listdir(d), [])

    def test_an_as_of_equal_to_the_actual_utc_date_is_accepted(self):
        d = tempfile.mkdtemp()
        code, _out = self._run(d, "2026-12-27", at(2026, 12, 27, 0, 0, 1))
        self.assertEqual(code, 0)

    def test_the_actual_date_is_taken_in_utc_not_in_the_local_zone_of_the_clock(self):
        msk = _dt.timezone(_dt.timedelta(hours=3))
        d = tempfile.mkdtemp()
        # 27.12 01:30 по Москве = 26.12 22:30 UTC: as-of 27.12 -- ещё будущее
        code, _out = self._run(d, "2026-12-27", at(2026, 12, 27, 1, 30, tz=msk))
        self.assertEqual(code, 2)
        self.assertEqual(os.listdir(d), [])

    def test_the_run_time_is_in_every_json_and_in_the_header_of_both_reports_separately_from_as_of(self):
        d = tempfile.mkdtemp()
        code, _out = self._run(d, "2026-12-26", at(2026, 12, 27, 7, 33, 15))
        self.assertEqual(code, 0)
        r = json.load(open(os.path.join(d, "ACME_2026-12-26.json"), encoding="utf-8"))
        self.assertEqual(r["generated_at_utc"], "2026-12-27T07:33:15Z")
        self.assertEqual(r["as_of"], "2026-12-26")
        for name in ("COVERAGE_2026-12-26.md", "PR_TABLE_2026-12-26.md"):
            head = "\n".join(_read(d, name).splitlines()[:6])
            self.assertIn("2026-12-27T07:33:15Z", head, name)
            self.assertIn("as-of): 2026-12-26", head, name)

    def test_a_run_header_without_a_time_is_a_named_refusal_not_a_made_up_time(self):
        self.assertIn("не передано", F.coverage_md("2026-12-26", []))
        self.assertIn("не передано", F.last_four_table([]))

    def test_a_second_run_for_the_same_date_is_refused_and_the_finished_files_are_untouched(self):
        d = tempfile.mkdtemp()
        self.assertEqual(self._run(d, "2026-12-26", at(2026, 12, 27))[0], 0)
        before = {n: _hl.sha256(open(os.path.join(d, n), "rb").read()).hexdigest() for n in os.listdir(d)}
        code, out = self._run(d, "2026-12-26", at(2026, 12, 27, 9, 0, 0))
        self.assertEqual(code, 3)
        self.assertIn("ACME_2026-12-26.json", out)
        self.assertIn("--revision", out)
        after = {n: _hl.sha256(open(os.path.join(d, n), "rb").read()).hexdigest() for n in os.listdir(d)}
        self.assertEqual(before, after)

    def test_one_busy_file_stops_the_whole_run_before_anything_is_written(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "COVERAGE_2026-12-26.md"), "w") as f:
            f.write("старый файл")
        code, _out = self._run(d, "2026-12-26", at(2026, 12, 27))
        self.assertEqual(code, 3)
        self.assertEqual(os.listdir(d), ["COVERAGE_2026-12-26.md"])
        self.assertEqual(_read(d, "COVERAGE_2026-12-26.md"), "старый файл")

    def test_a_revision_gets_its_own_suffix_and_the_first_edition_is_left_alone(self):
        d = tempfile.mkdtemp()
        self.assertEqual(self._run(d, "2026-12-26", at(2026, 12, 27))[0], 0)
        first = _read(d, "ACME_2026-12-26.json")
        code, _out = self._run(d, "2026-12-26", at(2026, 12, 27, 10), ["--revision", "2"])
        self.assertEqual(code, 0)
        self.assertEqual(sorted(os.listdir(d)), sorted(["ACME_2026-12-26.json", "COVERAGE_2026-12-26.md", "PR_TABLE_2026-12-26.md",
                                                       "ACME_2026-12-26_r2.json", "COVERAGE_2026-12-26_r2.md", "PR_TABLE_2026-12-26_r2.md"]))
        self.assertEqual(_read(d, "ACME_2026-12-26.json"), first)
        r2 = json.load(open(os.path.join(d, "ACME_2026-12-26_r2.json"), encoding="utf-8"))
        self.assertEqual(r2["revision"], 2)
        self.assertEqual(r2["generated_at_utc"], "2026-12-27T10:33:15Z")
        self.assertEqual(self._run(d, "2026-12-26", at(2026, 12, 27, 11), ["--revision", "2"])[0], 3)

    def test_revision_one_is_not_a_revision(self):
        d = tempfile.mkdtemp()
        code, out = self._run(d, "2026-12-26", at(2026, 12, 27), ["--revision", "1"])
        self.assertEqual(code, 2)
        self.assertEqual(os.listdir(d), [])


# ---------- пункт 2: заголовки таблиц ----------

class TestHeaderOfTablesTails(unittest.TestCase):

    def test_header_dates_are_found_regardless_of_the_case_of_the_month(self):
        up = OPS_Q.replace("Sep 28, Dec 31,", "SEP 28, DEC 31,").replace("Three months ended", "THREE MONTHS ENDED")
        a, _ = F.extract_doc(doc_of(OPS_Q % "unaudited"), "x", "US GAAP")
        b, _ = F.extract_doc(doc_of(up % "UNAUDITED"), "x", "US GAAP")
        key = lambda o: sorted((x["metric"], x["period_end"], x["value"]) for x in o)
        self.assertEqual(len(a), 6)
        self.assertEqual(key(a), key(b))

    def _release_with_cash_slide(self, ops=OPS_Q % "unaudited", cash=CASH_Q):
        return [rel("0000000042-26-000001", "2026-02-10", doc_of(ops, cash))]

    def _main(self, rels, as_of="2026-12-26", since="2025-01-01"):
        d = tempfile.mkdtemp()
        deps = make_deps(rels, year_facts(1))
        with redirect_stdout(io.StringIO()):
            F.main(["--as-of", as_of, "--tickers", "ACME", "--out-dir", d, "--since", since], deps=deps, now=at(2026, 12, 26))
        return d, json.load(open(os.path.join(d, "ACME_%s.json" % as_of), encoding="utf-8"))

    def test_the_header_inferred_mark_reaches_the_output_json_for_every_number_taken_from_a_lower_header(self):
        d, r = self._main(self._release_with_cash_slide())
        rows = seriesrows(r, "ocf")
        self.assertEqual(len(rows), 2)
        for x in rows:
            self.assertIn("ниже рядов", x["header_inferred"])
            self.assertIn("ниже рядов", x["observations"][0]["header_inferred"])
        self.assertNotIn("header_inferred", seriesrows(r, "revenue")[0])

    def test_the_text_of_the_mark_states_only_what_was_matched(self):
        o, _refs = F.extract_doc(doc_of(OPS_Q % "unaudited", CASH_Q), "x", "US GAAP")
        why = [x for x in o if x["metric"] == "ocf"][0]["header_inferred"]
        self.assertIn("совпала с явно озаглавленной таблицей документа по 2 столбцам", why)
        self.assertIn("2025-09-28", why)
        self.assertIn("остальные строки таблицы этой сверкой не проверялись", why)
        self.assertNotIn("подтверждён", why)

    def test_equal_net_income_in_two_periods_makes_the_column_order_unverifiable_and_is_refused(self):
        same = lambda t: t.replace("Net income  2,124.5  2,839.6", "Net income  2,124.5  2,124.5")
        o, refs = F.extract_doc(doc_of(same(OPS_Q % "unaudited"), same(CASH_Q)), "x", "US GAAP")
        self.assertEqual([x for x in o if x["metric"] in ("ocf", "capex")], [])
        why = [x["refusal"] for x in refs if x["metric"] == "ocf"]
        self.assertTrue(why and all("одинаков" in w and "перестановку столбцов такая сверка не ловит" in w for w in why), why)

    def test_different_net_income_in_two_periods_still_passes_the_check(self):
        o, _refs = F.extract_doc(doc_of(OPS_Q % "unaudited", CASH_Q), "x", "US GAAP")
        self.assertEqual(len([x for x in o if x["metric"] == "ocf"]), 2)

    def test_the_prior_cumulative_taken_from_a_lower_header_marks_the_derived_quarter(self):
        hdr = "заголовок снизу, совпал Net income"
        q, _refs = F.derive_quarters([prior6(metric="ocf", value=300.0, header_inferred=hdr),
                                      ob(metric="ocf", months=9, period_end="2026-09-30", value=900.0)])
        d = [x for x in q if x["method"] == "ytd_minus_prior" and x["period_end"] == "2026-09-30"]
        self.assertEqual(len(d), 1)
        self.assertIn(hdr, d[0]["header_inferred"])
        self.assertIn("вычитаемое", d[0]["header_inferred"])

    def test_coverage_marks_numbers_taken_by_a_lower_header_with_metric_period_and_accn(self):
        d, r = self._main(self._release_with_cash_slide())
        cov = _read(d, "COVERAGE_2026-12-26.md")
        lines = [ln for ln in cov.splitlines() if "число по заголовку снизу (header_inferred)" in ln]
        self.assertTrue(any("ocf 2025-09-28" in ln and "0000000042-26-000001" in ln for ln in lines), lines)
        self.assertTrue(any("header_inferred): 2" in ln for ln in cov.splitlines() if "| ocf |" in ln), cov)
        self.assertFalse(any("| revenue |" in ln and "header_inferred" in ln for ln in cov.splitlines()))


# ---------- пункт 3: состав капитальных затрат ----------

def cf_html(end_text, year, cf_rows, rev="1,000"):
    """Релиз: основные показатели + таблица движения денег с заданными строками (подпись, значение за три месяца)."""
    return core_html(end_text, year, rev=rev) + tbl("Cash flow", "(in thousands of U.S. dollars)", ["Three months ended %s %d" % (end_text, year)], cf_rows)


class TestCapexComposition(unittest.TestCase):

    def test_the_combined_line_the_separate_line_and_the_ppe_line_are_three_different_rows(self):
        self.assertEqual(F.classify_label("Purchases of property and equipment and intangible assets"), ("capex_incl_intangibles", False))
        self.assertEqual(F.classify_label("Purchases of property, plant and equipment and intangible assets"), ("capex_incl_intangibles", False))
        self.assertEqual(F.classify_label("Purchase of intangible assets"), ("capex_intangibles", False))
        self.assertEqual(F.classify_label("Additions of intangible assets"), ("capex_intangibles", False))
        self.assertEqual(F.classify_label("Purchase of property, plant and equipment"), ("capex", False))
        self.assertEqual(F.classify_label("Purchases of property and equipment"), ("capex", False))

    def _res(self, rows, caption_extra="", end="September 30,", year=2026):
        rels = [rel("0000000042-26-000005", "2026-11-10", cf_html(end, year, rows) + caption_extra)]
        return F.process_company("ACME", "2026-12-26", "2026-01-01", make_deps(rels, year_facts(1)))

    def test_the_capex_series_stays_the_ppe_line_and_names_it_while_the_intangibles_line_is_a_second_row_not_added_in(self):
        res = self._res([("Purchase of property, plant and equipment", ["(300)"]), ("Purchase of intangible assets", ["(20)"])])
        q = res["quarterly"]
        self.assertEqual(seriesrows(res, "capex")[0]["latest_value"], -300000.0)
        self.assertEqual(seriesrows(res, "capex_intangibles")[0]["latest_value"], -20000.0)
        c = q["capex_composition"]
        self.assertEqual([l["row_label"] for l in c["capex_series_includes"]], ["Purchase of property, plant and equipment"])
        self.assertTrue(c["separate_intangibles_purchase_line"]["found"])
        self.assertEqual(c["separate_intangibles_purchase_line"]["lines"][0]["row_label"], "Purchase of intangible assets")
        self.assertIn("не добавлены", c["note"].replace("нематериальные активы в него не добавлены", "не добавлены"))
        self.assertNotIn(-320000.0, [r["latest_value"] for m in ("capex", "capex_intangibles", "capex_incl_intangibles")
                                     for r in (q["series"][m].get("quarters") or [])])

    def test_without_an_intangibles_line_the_second_row_is_a_named_refusal_not_zero(self):
        res = self._res([("Purchase of property, plant and equipment", ["(300)"])])
        sep = res["quarterly"]["capex_composition"]["separate_intangibles_purchase_line"]
        self.assertFalse(sep["found"])
        self.assertIn("не означает, что покупок нет", sep["refusal"])
        e = res["quarterly"]["series"]["capex_intangibles"]
        self.assertIn("refusal", e)
        self.assertNotIn("quarters", e)

    def test_a_combined_line_only_leaves_capex_without_the_quarter_and_names_why_with_accn(self):
        res = self._res([("Purchases of property and equipment and intangible assets", ["(2,473)"])])
        self.assertIn("refusal", res["quarterly"]["series"]["capex"])
        self.assertEqual(seriesrows(res, "capex_incl_intangibles")[0]["latest_value"], -2473000.0)
        gap = [g for g in res["quarterly"]["metric_gaps"]["capex"] if g["quarter_end"] == "2026-09-30"][0]
        self.assertEqual(gap["cause"], "combined_line_only")
        self.assertIn("0000000042-26-000005", gap["refusal"])
        self.assertIn("capex_incl_intangibles", gap["refusal"])

    def test_the_same_number_under_two_labels_is_recorded_as_equal_and_a_different_one_as_not(self):
        both = self._res([("Purchases of property and equipment", ["(417)"]), ("Purchases of property and equipment and intangible assets", ["(417)"])])
        diff = self._res([("Purchases of property and equipment", ["(417)"]), ("Purchases of property and equipment and intangible assets", ["(430)"])])
        eq = both["quarterly"]["capex_composition"]["combined_vs_capex_same_quarter"]
        ne = diff["quarterly"]["capex_composition"]["combined_vs_capex_same_quarter"]
        self.assertEqual([x["equal"] for x in eq], [True])
        self.assertEqual([x["equal"] for x in ne], [False])
        self.assertEqual(ne[0]["capex_value"], -417000.0)
        self.assertEqual(ne[0]["combined_value"], -430000.0)

    def test_the_company_own_definition_of_capex_is_quoted_verbatim_with_accn(self):
        text = "<p>Capital expenditures consist of acquisitions of property, plant and equipment and additions of intangible assets.</p>"
        res = self._res([("Purchase of property, plant and equipment", ["(300)"])], caption_extra=text)
        qs = res["quarterly"]["capex_composition"]["definition_quotes_from_releases"]
        self.assertEqual(qs[0]["quote"], "Capital expenditures consist of acquisitions of property, plant and equipment and additions of intangible assets.")
        self.assertEqual(qs[0]["accns"], ["0000000042-26-000005"])

    def test_the_second_row_has_no_year_check_and_says_why_it_is_not_the_missing_annual_value(self):
        res = self._res([("Purchase of property, plant and equipment", ["(300)"]), ("Purchase of intangible assets", ["(20)"])])
        r = seriesrows(res, "capex_intangibles")[0]
        self.assertEqual(r["year_check_reason"], "no_annual_series")
        self.assertTrue(r["year_check"].startswith("not_checkable"))

    def test_coverage_has_a_composition_line_per_company(self):
        res = self._res([("Purchase of property, plant and equipment", ["(300)"]), ("Purchase of intangible assets", ["(20)"])])
        cov = F.coverage_md("2026-12-26", [res], "2026-12-27T00:00:00Z")
        line = [ln for ln in cov.splitlines() if "состав капзатрат" in ln][0]
        self.assertIn("Purchase of property, plant and equipment", line)
        self.assertIn("найдена («Purchase of intangible assets»)", line)


# ---------- пункт 4: Nebius ----------

def eps_html(end_text, year, a_cont, a_tot, b_tot=None):
    """Релиз Nebius: два раздела «на акцию» с общими подписями Basic / Diluted и столбцами Class A / Class B."""
    b_tot = a_tot if b_tot is None else b_tot
    cols = ["Three months ended %s %d" % (end_text, year)] * 1
    hdr = ("<tr><td></td><td colspan=\"1\">Three months ended %s %d</td><td colspan=\"1\">Three months ended %s %d</td></tr>"
           "<tr><td>(In millions of U.S. dollars, except share and per share data)</td><td>Class A</td><td>Class B</td></tr>" % (end_text, year, end_text, year))
    def row(lab, *vals):
        return "<tr><td>%s</td>%s</tr>" % (lab, "".join("<td>%s</td>" % v for v in vals))
    body = (row("Revenues", "1,000", "1,000") + row("Operating profit", "200", "200") + row("Net income", "120", "120")
            + row("Net income / (loss) per share from continuing operations attributable to ordinary shareholders:")
            + row("Basic", a_cont, a_cont) + row("Diluted", a_cont, a_cont)
            + row("Net income / (loss) per share attributable to ordinary shareholders:")
            + row("Basic", a_tot, b_tot) + row("Diluted", a_tot, b_tot))
    return "<html><body><div>Results</div><table>%s%s</table></body></html>" % (hdr, body)


class TestSectionedEps(unittest.TestCase):

    def test_basic_and_diluted_under_the_total_section_are_eps_and_under_continuing_or_discontinued_are_not(self):
        t = "Net income / (loss) per share attributable to ordinary shareholders:"
        self.assertEqual(F.classify_in_section("Diluted", t), ("eps_diluted", False))
        self.assertEqual(F.classify_in_section("Basic", t), ("eps_basic", False))
        for s in ("Net income / (loss) per share from continuing operations attributable to ordinary shareholders:",
                  "Net income per share from discontinued operations attributable to ordinary shareholders:", None, "Revenues"):
            self.assertEqual(F.classify_in_section("Diluted", s), (None, False), s)
        self.assertEqual(F.classify_in_section("Net income", t), (None, False))

    def test_the_total_eps_is_taken_for_the_named_period_and_the_continuing_section_does_not_leak_into_it(self):
        o, refs = F.extract_doc(eps_html("September 30,", 2026, "1.39", "1.30"), "x", "US GAAP")
        eps = [x for x in o if x["metric"] == "eps_diluted"]
        self.assertEqual({x["value"] for x in eps}, {1.30})
        self.assertEqual({x["period_end"] for x in eps}, {"2026-09-30"})
        self.assertEqual(eps[0]["row_label"], "Diluted")
        self.assertFalse([x for x in refs if x["metric"].startswith("eps")], refs)

    def test_class_a_and_class_b_with_equal_numbers_become_one_number_and_with_different_numbers_a_refusal(self):
        deps = lambda doc: make_deps([rel("0000000042-26-000005", "2026-11-10", doc)], year_facts(1))
        ok = F.process_company("ACME", "2026-12-26", "2026-01-01", deps(eps_html("September 30,", 2026, "1.39", "1.30")))
        self.assertEqual(seriesrows(ok, "eps_diluted")[0]["latest_value"], 1.30)
        bad = F.process_company("ACME", "2026-12-26", "2026-01-01", deps(eps_html("September 30,", 2026, "1.39", "1.30", "1.31")))
        self.assertIn("refusal", bad["quarterly"]["series"]["eps_diluted"])
        self.assertTrue([x for x in bad["quarterly"]["unparsed_cells"] if x.get("metric") == "eps_diluted" and "разные числа" in x["refusal"]])

    def test_a_missing_eps_quarter_says_whether_the_release_text_mentions_per_share_at_all(self):
        no_eps = core_html("September 30,", 2026)
        with_text = core_html("September 30,", 2026) + "<p>Net income per share was strong.</p>"
        for doc, needle in ((no_eps, "нет ни одного упоминания"), (with_text, "упоминаний прибыли на акцию (per share / EPS): 1")):
            res = F.process_company("ACME", "2026-12-26", "2026-01-01", make_deps([rel("0000000042-26-000005", "2026-11-10", doc)], year_facts(1)))
            gap = [g for g in res["quarterly"]["metric_gaps"]["eps_diluted"] if g["quarter_end"] == "2026-09-30"][0]
            self.assertEqual(gap["cause"], "no_row_in_release")
            self.assertIn(needle, gap["refusal"])
