"""tools/earnings_releases.py -- пресс-релизы о результатах из SEC. consumer-tests, БЕЗ сети, на офлайн-фикстурах.

Пины проверяют СВОЙСТВА выхода: тип приложения берётся из колонки Type страницы фильтра, а не из имени файла;
чего нет (приложение, время приёма, квартал) -- именованный отказ, остальные релизы продолжаются; фильтр as-of;
8-K/A отдельно; текст таблиц построчно через табуляцию; смещения кандидатов указывают на настоящий текст файла.
"""
import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import earnings_releases as R    # noqa: E402

ef = R.ef
AS_OF = "2026-12-19"
CIK = "0000000007"


def cfacts(ends):
    rows = []
    import datetime as dt
    for e in ends:
        end = dt.date.fromisoformat(e)
        rows.append({"start": (end - dt.timedelta(days=89)).isoformat(), "end": e, "val": 100, "form": "10-Q",
                     "accn": "0000000007-00-000001", "filed": (end + dt.timedelta(days=30)).isoformat(), "fy": 2026, "fp": "Q1"})
    return {"entityName": "T", "facts": {"us-gaap": {ef.DURATION_TAGS["revenue"][0]: {"units": {"USD": rows}}}, "dei": {}}}


ENDS = ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]


def filing(accn, filed, form="8-K", items="2.02,9.01", acc="auto"):
    return {"accessionNumber": accn, "form": form, "items": items, "filingDate": filed,
            "acceptanceDateTime": (filed + "T21:20:51.000Z") if acc == "auto" else acc, "primaryDocument": "x.htm"}


def block(rows):
    return {k: [r[k] for r in rows] for k in ("accessionNumber", "form", "items", "filingDate", "acceptanceDateTime", "primaryDocument")}


def index_html(docs):
    tr = "".join('<tr><td>%d</td><td>d</td><td><a href="/Archives/edgar/data/7/%s">%s</a></td><td>%s</td><td>1</td></tr>'
                 % (i, n, n, t) for i, (n, t) in enumerate(docs))
    return ('<table class="tableFile" summary="Format">x</table><table class="tableFile" summary="Document Format Files">'
            '<tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>%s</table>' % tr)


PR = ("<html><body><script>var x='Outlook';</script><div>Acme reports results</div>"
      "<div>Our outlook for the next quarter is as follows:</div>"
      "<table><tr><td>Revenue</td><td></td><td>$</td><td>1,234</td></tr><tr><td>Net income</td><td>56</td></tr></table>"
      "<div>Plain sentence about the past.</div></body></html>")


def make_deps(recent, pages=None, docs=None, texts=None, ends=ENDS, fail_urls=()):
    """docs: accn -> [(имя файла, тип)]; texts: имя файла -> html."""
    docs, texts, pages = docs or {}, texts or {}, pages or {}
    calls = {"pages": [], "text": []}

    def text(url):
        calls["text"].append(url)
        if url in fail_urls:
            raise OSError("boom")
        if url.endswith("-index.htm"):
            accn = url.rsplit("/", 1)[-1][:-len("-index.htm")]
            return index_html(docs.get(accn, []))
        return texts[url.rsplit("/", 1)[-1]]

    def page(name):
        calls["pages"].append(name)
        return block(pages[name])
    sub = {"filings": {"recent": block(recent), "files": [{"name": n} for n in pages]}}
    return {"resolve_cik": lambda t: CIK if t != "NOPE" else None, "companyfacts": lambda cik: cfacts(ends),
            "submissions": lambda cik: sub, "submissions_page": page, "text": text}, calls


def run(deps, tickers="ACME", n=8, as_of=AS_OF):
    d = tempfile.mkdtemp()
    rc = R.main(["--as-of", as_of, "--tickers", tickers, "--quarters", str(n), "--out-dir", d], deps)
    return rc, d


def load(d, t="ACME", as_of=AS_OF):
    with open(os.path.join(d, "%s_releases_%s.json" % (t, as_of)), encoding="utf-8") as f:
        return json.load(f)


def std(recent, extra_docs=None, extra_texts=None, **kw):
    docs = {r["accessionNumber"]: [("a.htm", "8-K"), ("ex991.htm", "EX-99.1")] for r in recent}
    docs.update(extra_docs or {})
    texts = {"ex991.htm": PR}
    texts.update(extra_texts or {})
    return make_deps(recent, docs=docs, texts=texts, **kw)


class TestSelection(unittest.TestCase):
    def test_only_item_202_8k_filed_not_after_as_of_last_n(self):
        recent = [filing("A-26-9", "2026-12-20"), filing("A-26-8", "2026-12-19"), filing("A-26-7", "2026-10-20", items="5.02"),
                  filing("A-26-6", "2026-10-19"), filing("A-26-5", "2026-07-20", form="10-Q", items="2.02"),
                  filing("A-26-4", "2026-07-19"), filing("A-26-3", "2026-04-19")]
        deps, _ = std(recent)
        rc, d = run(deps, n=3)
        self.assertEqual(rc, 0)
        got = [r["accn"] for r in load(d)["releases"]]
        self.assertEqual(got, ["A-26-8", "A-26-6", "A-26-4"])    # после as-of нет, без 2.02 нет, 10-Q нет, только 3

    def test_amendment_is_separate_flagged_and_not_counted_in_n(self):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-5", "2026-10-25", form="8-K/A"), filing("A-26-4", "2026-07-19")]
        deps, _ = std(recent)
        rc, d = run(deps, n=2)
        rels = load(d)["releases"]
        self.assertEqual([(r["accn"], r.get("amendment")) for r in rels], [("A-26-6", None), ("A-26-4", None), ("A-26-5", True)])    # оригиналы, затем поправки

    def test_old_pages_are_read_only_when_recent_is_not_enough(self):
        recent = [filing("A-26-6", "2026-10-19")]
        pages = {"old.json": [filing("A-20-1", "2020-10-19"), filing("A-20-0", "2020-07-19")]}
        deps, calls = make_deps(recent, pages=pages, docs={}, texts={})
        run(deps, n=1)
        self.assertEqual(calls["pages"], [])
        deps, calls = make_deps(recent, pages=pages, docs={}, texts={})
        rc, d = run(deps, n=3)
        self.assertEqual(calls["pages"], ["old.json"])
        self.assertEqual([r["accn"] for r in load(d)["releases"]], ["A-26-6", "A-20-1", "A-20-0"])

    def test_no_item_202_at_all_is_company_refusal_and_exit_4(self):
        deps, _ = std([filing("A-26-6", "2026-10-19", items="5.02")])
        rc, d = run(deps)
        self.assertEqual(rc, 4)
        self.assertIn("company_refusal", load(d))


class TestExhibits(unittest.TestCase):
    def test_type_comes_from_index_not_from_file_name(self):
        recent = [filing("A-26-6", "2026-10-19")]
        deps, _ = make_deps(recent, docs={"A-26-6": [("a.htm", "8-K"), ("ex991.htm", "EX-99.2"), ("other.htm", "EX-99.1")]},
                            texts={"ex991.htm": "<p>second</p>", "other.htm": PR})
        rc, d = run(deps)
        r = load(d)["releases"][0]
        self.assertEqual(r["exhibit"], {"name": "other.htm", "type": "EX-99.1"})
        self.assertEqual([e["type"] for e in r["other_exhibits"]], ["EX-99.2"])
        names = sorted(os.listdir(os.path.join(d, "ACME")))
        self.assertEqual(names, ["2026-10-19_A-26-6_ex99-1.txt", "2026-10-19_A-26-6_ex99-2.txt"])

    def test_no_exhibit_is_named_refusal_and_others_continue(self):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19")]
        deps, _ = std(recent, extra_docs={"A-26-6": [("a.htm", "8-K")]})
        rc, d = run(deps)
        m = load(d)
        r6, r4 = m["releases"]
        self.assertIn("refusal", r6["exhibit"])
        self.assertNotIn("sha256", r6)
        self.assertIn("sha256", r4)
        self.assertEqual([(x["accn"], x["field"]) for x in m["refusals"]], [("A-26-6", "exhibit")])

    def test_only_ex992_means_no_primary_but_text_is_saved(self):
        recent = [filing("A-26-6", "2026-10-19")]
        deps, _ = make_deps(recent, docs={"A-26-6": [("a.htm", "8-K"), ("x.htm", "EX-99.2")]}, texts={"x.htm": PR})
        rc, d = run(deps)
        r = load(d)["releases"][0]
        self.assertIn("refusal", r["exhibit"])
        self.assertEqual(len(r["other_exhibits"]), 1)
        self.assertTrue(os.path.exists(os.path.join(d, "ACME", "2026-10-19_A-26-6_ex99-2.txt")))

    def test_network_error_on_one_release_does_not_stop_others(self):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19")]
        url = "https://www.sec.gov/Archives/edgar/data/7/A264/A-26-4-index.htm"
        deps, _ = std(recent, fail_urls=(url,))
        rc, d = run(deps)
        m = load(d)
        self.assertEqual(rc, 0)
        self.assertIn("sha256", m["releases"][0])
        self.assertIn("refusal", m["releases"][1]["exhibit"])


class TestText(unittest.TestCase):
    def setUp(self):
        deps, _ = std([filing("A-26-6", "2026-10-19")])
        rc, self.d = run(deps)
        self.r = load(self.d)["releases"][0]
        with open(os.path.join(self.d, self.r["file"]), "rb") as f:
            self.raw = f.read()
        self.txt = self.raw.decode("utf-8")

    def test_table_rows_stay_rows_with_tabs_and_spacers_dropped(self):
        self.assertIn("Revenue\t$\t1,234\n", self.txt)
        self.assertIn("Net income\t56\n", self.txt)

    def test_script_text_is_not_in_output(self):
        self.assertNotIn("var x", self.txt)

    def test_sha_and_chars_describe_the_saved_file(self):
        self.assertEqual(self.r["sha256"], hashlib.sha256(self.raw).hexdigest())
        self.assertEqual(self.r["chars"], len(self.txt))

    def test_plain_text_exhibit_is_kept_as_is(self):
        t = R.to_text("ex.txt", "Line one\r\n\r\n\r\n  Revenue   up\n")
        self.assertEqual(t, "Line one\n\nRevenue up\n")


class TestBinding(unittest.TestCase):
    def test_quarter_is_nearest_end_before_filing(self):
        self.assertEqual(R.bind_quarter("2026-10-19", ENDS), "2026-09-30")
        self.assertEqual(R.bind_quarter("2026-07-21", ENDS), "2026-06-30")

    def test_more_than_100_days_is_refusal_and_text_still_saved(self):
        recent = [filing("A-26-6", "2026-12-18")]
        deps, _ = std(recent, ends=ENDS[:-1])     # нет конца 2026-09-30 -> ближайший 2026-06-30, 171 день
        rc, d = run(deps)
        m = load(d)
        r = m["releases"][0]
        self.assertIn("refusal", r["period_end"])
        self.assertIn("sha256", r)
        self.assertEqual(m["refusals"][0]["field"], "period_end")

    def test_end_equal_to_filing_date_is_not_a_preceding_quarter(self):
        with self.assertRaises(R.Refuse):
            R.bind_quarter("2026-09-30", ["2026-09-30"])

    def test_exactly_100_days_binds_101_does_not(self):
        self.assertEqual(R.bind_quarter("2026-10-08", ["2026-06-30"]), "2026-06-30")
        with self.assertRaises(R.Refuse):
            R.bind_quarter("2026-10-09", ["2026-06-30"])

    def test_grid_unavailable_is_refusal_with_reason_not_a_guess(self):
        recent = [filing("A-26-6", "2026-10-19")]
        deps, _ = std(recent)
        deps["companyfacts"] = lambda cik: (_ for _ in ()).throw(OSError("down"))
        rc, d = run(deps)
        r = load(d)["releases"][0]
        self.assertIn("ошибка", r["period_end"]["refusal"])
        self.assertIn("down", r["period_end"]["refusal"])
        self.assertIn("sha256", r)


class TestAcceptance(unittest.TestCase):
    def test_exact_time_comes_from_list_and_missing_is_refusal_not_filing_date(self):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19", acc=None)]
        deps, _ = std(recent)
        rc, d = run(deps)
        r6, r4 = load(d)["releases"]
        self.assertEqual(r6["acceptance_datetime"], "2026-10-19T21:20:51.000Z")
        self.assertIsInstance(r4["acceptance_datetime"], dict)
        self.assertIn("refusal", r4["acceptance_datetime"])


class TestCandidates(unittest.TestCase):
    def test_offsets_point_at_real_text_and_text_is_first_300(self):
        txt = "Header\n" + "Our outlook is " + "x" * 400 + "\nPast tense only\nWe expect more.\n"
        c = R.outlook_candidates(txt)
        self.assertEqual(len(c), 2)
        for x in c:
            self.assertEqual(txt[x["start"]:x["end"]][:300], x["text"])
        self.assertEqual(len(c[0]["text"]), 300)
        # независимое ожидание: смещения совпадают с положением строк в файле, найденным поиском подстроки
        self.assertEqual(c[0]["start"], txt.index("Our outlook"))
        self.assertEqual(c[1]["start"], txt.index("We expect more."))
        self.assertEqual(c[1]["end"], c[1]["start"] + len("We expect more."))

    def test_none_found_is_empty_list_with_note(self):
        recent = [filing("A-26-6", "2026-10-19")]
        deps, _ = std(recent, extra_texts={"ex991.htm": "<p>Revenue was 5.</p>"})
        rc, d = run(deps)
        r = load(d)["releases"][0]
        self.assertEqual(r["outlook_candidates"], [])
        self.assertEqual(r["outlook_candidates_note"], "признаков прогноза не найдено")

    def test_guidance_table_rows_without_keywords_belong_to_candidate(self):
        txt = "Intro\nFull Year Guidance\nLow\tHigh\nRevenue\t$6.710 billion\t$6.780 billion\nAbout us\n"
        c = R.outlook_candidates(txt)
        self.assertEqual(len(c), 1)
        self.assertIn("$6.780 billion", txt[c[0]["start"]:c[0]["end"]])
        self.assertNotIn("About us", txt[c[0]["start"]:c[0]["end"]])

    def test_table_row_candidate_does_not_swallow_the_table(self):
        c = R.outlook_candidates("Target price\t5\nOther\t6\nThird\t7\n")
        self.assertEqual(len(c), 1)
        self.assertNotIn("Other", c[0]["text"])

    def test_safe_harbor_boilerplate_is_flagged_but_kept(self):
        c = R.outlook_candidates("Forward-looking statements: we expect things.\nWe expect revenue of 5.\n")
        self.assertEqual([x.get("safe_harbor_boilerplate") for x in c], [True, None])

    def test_html_outlook_found_end_to_end(self):
        deps, _ = std([filing("A-26-6", "2026-10-19")])
        rc, d = run(deps)
        r = load(d)["releases"][0]
        self.assertEqual(len(r["outlook_candidates"]), 1)
        self.assertIn("outlook for the next quarter", r["outlook_candidates"][0]["text"])


class TestMainAndCoverage(unittest.TestCase):
    def test_one_company_down_other_ok_exit_0_and_all_down_exit_4(self):
        deps, _ = std([filing("A-26-6", "2026-10-19")])
        rc, d = run(deps, tickers="NOPE,ACME")
        self.assertEqual(rc, 0)
        self.assertIn("company_refusal", load(d, "NOPE"))
        rc, d = run(deps, tickers="NOPE")
        self.assertEqual(rc, 4)

    def test_bad_args_exit_2(self):
        self.assertEqual(R.main(["--as-of", "x", "--tickers", "A", "--out-dir", "/tmp/x"], {}), 2)
        self.assertEqual(R.main(["--as-of", AS_OF, "--tickers", "", "--out-dir", "/tmp/x"], {}), 2)

    def test_no_user_agent_means_no_network(self):
        old = os.environ.pop("SEC_USER_AGENT", None)
        try:
            self.assertEqual(R.main(["--as-of", AS_OF, "--tickers", "A", "--out-dir", tempfile.mkdtemp()]), 2)
        finally:
            if old is not None:
                os.environ["SEC_USER_AGENT"] = old

    def test_coverage_counts_what_was_obtained_not_what_was_found(self):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19"), filing("A-26-3", "2025-04-19"),
                  filing("A-26-2", "2026-12-18", form="8-K/A")]
        deps, _ = std(recent, extra_docs={"A-26-4": [("a.htm", "8-K")], "A-26-3": [("b.htm", "EX-99.1")]},
                      extra_texts={"b.htm": "<p>Revenue was 5.</p>"})
        rc, d = run(deps, n=3)
        with open(os.path.join(d, "COVERAGE_%s.md" % AS_OF), encoding="utf-8") as f:
            md = f.read()
        row = [l for l in md.split("\n") if l.startswith("| ACME")][0]
        cells = [c.strip() for c in row.strip("|").split("|")]
        # найдено; с текстом EX-99.1 (A-26-4 без приложения); привязано (A-26-3 подан до сетки); кандидаты (только A-26-6); 8-K/A; отказов
        self.assertEqual(cells[1:7], ["3 из 3", "2", "2", "1", "1", "2"])


if __name__ == "__main__":
    unittest.main()
