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


def run(deps, tickers="ACME", n=8, as_of=AS_OF, extra=(), out=None):
    d = out or tempfile.mkdtemp()
    rc = R.main(["--as-of", as_of, "--tickers", tickers, "--quarters", str(n), "--out-dir", d] + list(extra), deps)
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
        rc, d = run(deps, n=2)
        self.assertEqual(rc, 0)
        got = [r["accn"] for r in load(d)["releases"]]
        # после as-of нет, без 2.02 нет, 10-Q нет; --quarters 2 = два РАЗНЫХ квартала (09-30: две подачи, 06-30: одна), A-26-3 -- третий
        self.assertEqual(got, ["A-26-8", "A-26-6", "A-26-4"])

    def test_amendment_is_separate_flagged_and_not_counted_in_n(self):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-5", "2026-10-25", form="8-K/A"), filing("A-26-4", "2026-07-19")]
        deps, _ = std(recent)
        rc, d = run(deps, n=2)
        rels = load(d)["releases"]
        self.assertEqual([(r["accn"], r.get("amendment")) for r in rels], [("A-26-6", None), ("A-26-4", None), ("A-26-5", True)])    # оригиналы, затем поправки

    def test_old_pages_are_read_only_when_recent_is_not_enough(self):
        recent = [filing("A-26-6", "2026-10-19")]
        pages = {"old.json": [filing("A-20-1", "2020-10-19"), filing("A-20-0", "2020-07-19")]}
        recent = recent + [filing("A-26-4", "2026-07-19")]      # виден второй квартал -> первый заведомо полон
        deps, calls = make_deps(recent, pages=pages, docs={}, texts={})
        run(deps, n=1)
        self.assertEqual(calls["pages"], [])
        deps, calls = make_deps(recent, pages=pages, docs={}, texts={})
        rc, d = run(deps, n=3)
        self.assertEqual(calls["pages"], ["old.json"])
        # подачи 2020 года вне сетки фикстуры: берутся (с отказом period_end), но квартала не занимают
        self.assertEqual([r["accn"] for r in load(d)["releases"]], ["A-26-6", "A-26-4", "A-20-1", "A-20-0"])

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
        # period_end_stated -- отдельное поле с отдельным отказом (в фикстуре PR периода нет); здесь -- про приложение
        self.assertEqual([(x["accn"], x["field"]) for x in m["refusals"] if x["field"] != "period_end_stated"], [("A-26-6", "exhibit")])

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
        # найдено; с текстом EX-99.1 (A-26-4 без приложения); привязано (A-26-3 подан до сетки); кандидаты (только A-26-6); 8-K/A;
        # отказов: A-26-4 приложение, A-26-3 период по сетке + 4 отказа period_end_stated (в фикстурах периода в тексте нет, у A-26-4 нет текста)
        # кварталов 3 из 3 (A-26-3 не привязан -- квартала не занимает: 2), подач 3, ... см. индексы ниже
        self.assertEqual(cells[1], "2 из 3")
        self.assertEqual(cells[2], "3")
        self.assertEqual(cells[5:10], ["2", "2", "1", "1", "6"])


# ---------- режим --passages-only и замечания аудита #1195 ----------

def para(text):
    return "<div>%s</div>" % text


OUTLOOK_DOC = ("<html><body>" + para("Acme reports results for the quarter ended September 30, 2026") + para("Intro paragraph.")
               + para("Third Quarter Outlook") + para("Acme expects revenue to be $5.0 billion.")
               + "<table><tr><td>Metric</td><td>Low</td><td>High</td></tr><tr><td>Revenue</td><td></td><td>$5.0</td><td>$5.2</td></tr></table>"
               + para("About Acme") + para("Acme is a company.") + "</body></html>")


def files_under(d):
    return sorted(os.path.join(r, f) for r, _ds, fs in os.walk(d) for f in fs)


class TestOutlookBlocks(unittest.TestCase):
    def test_block_runs_from_heading_to_next_heading_and_keeps_table_rows_with_tabs(self):
        txt = R.to_text("x.htm", OUTLOOK_DOC)
        b = R.outlook_blocks(txt)
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0]["heading"], "Third Quarter Outlook")
        want = "Third Quarter Outlook\nAcme expects revenue to be $5.0 billion.\nMetric\tLow\tHigh\nRevenue\t$5.0\t$5.2"
        self.assertEqual(b[0]["text"], want)
        self.assertNotIn("About Acme", b[0]["text"])
        self.assertEqual(txt[b[0]["start"]:b[0]["end"]], want)
        self.assertIs(b[0]["truncated"], False)

    def test_block_over_8000_chars_is_cut_flagged_and_full_length_kept(self):
        txt = "Outlook\n" + "\n".join("Revenue line %05d\t$%d" % (i, i) for i in range(700)) + "\nAbout Us\nText.\n"
        full = txt.index("About Us") - 1           # блок кончается перед строкой «About Us» без последнего перевода строки
        b = R.outlook_blocks(txt)[0]
        self.assertTrue(b["truncated"])
        self.assertEqual(len(b["text"]), 8000)
        self.assertEqual(b["chars"], full)
        self.assertGreater(b["chars"], 8000)
        self.assertEqual(b["text"], txt[:8000])

    def test_block_exactly_8000_is_not_truncated(self):
        body = "x" * (8000 - len("Outlook\n"))
        txt = "Outlook\n" + body + "\nAbout Us\n"
        b = R.outlook_blocks(txt)[0]
        self.assertEqual(b["chars"], 8000)
        self.assertFalse(b["truncated"])

    def test_forward_looking_statements_is_not_an_outlook_heading_but_guidance_variants_are(self):
        self.assertEqual(R.outlook_blocks("Forward-Looking Statements\nWe expect things.\n"), [])
        for h in ("Business Outlook", "Financial Outlook", "Forward-Looking Guidance", "2026 Third Quarter and Full Year Guidance", "OUTLOOK"):
            got = R.outlook_blocks("Intro sentence ends here.\n%s\nRevenue will be 5.\n" % h)
            self.assertEqual([x["heading"] for x in got], [h], h)

    def test_a_sentence_mentioning_outlook_is_not_a_heading(self):
        self.assertEqual(R.outlook_blocks("Our outlook for the next quarter is as follows:\nRevenue 5.\n"), [])
        self.assertEqual(R.outlook_blocks("The company raised its full year outlook.\nMore.\n"), [])

    def test_subheadings_right_under_the_heading_do_not_end_the_block(self):
        txt = "RECONCILIATION OF GAAP TO NON-GAAP OUTLOOK\nQ4 FY2027 Outlook\n($ in billions)\nGAAP gross margin\t71.0%\nHighlights\nData.\n"
        b = R.outlook_blocks(txt)
        self.assertEqual(len(b), 1)
        self.assertIn("GAAP gross margin\t71.0%", b[0]["text"])
        self.assertNotIn("Highlights", b[0]["text"])

    def test_heading_without_any_body_is_reported_as_such_not_as_a_forecast(self):
        b = R.outlook_blocks("Outlook\n")
        self.assertEqual(len(b), 1)
        self.assertIs(b[0]["has_body"], False)


class TestPassagesOnly(unittest.TestCase):
    def runs(self, doc, extra=("--passages-only",), **kw):
        deps, _ = std([filing("A-26-6", "2026-10-19")], extra_texts={"ex991.htm": doc}, **kw)
        rc, d = run(deps, extra=extra)
        return d, load(d)["releases"][0]

    def test_no_full_text_is_written_and_manifest_has_blocks_and_provenance(self):
        d, r = self.runs(OUTLOOK_DOC)
        self.assertEqual(files_under(d), sorted([os.path.join(d, "ACME_releases_%s.json" % AS_OF), os.path.join(d, "COVERAGE_%s.md" % AS_OF)]))
        self.assertNotIn("file", r)
        self.assertIs(r["full_text_stored"], False)
        self.assertEqual(r["outlook_source"], "blocks")
        self.assertNotIn("outlook_candidates", r)
        self.assertEqual(r["outlook_blocks"][0]["heading"], "Third Quarter Outlook")
        for k in ("accn", "filed", "acceptance_datetime", "url", "sha256", "chars"):
            self.assertIn(k, r)

    def test_sha_and_chars_describe_the_same_full_text_as_the_normal_mode(self):
        _d, r = self.runs(OUTLOOK_DOC)
        d2, r2 = self.runs(OUTLOOK_DOC, extra=())
        with open(os.path.join(d2, r2["file"]), "rb") as f:
            raw = f.read()
        self.assertEqual(r["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(r["chars"], len(raw.decode("utf-8")))
        # смещения блока указывают в тот самый текст
        self.assertEqual(raw.decode("utf-8")[r["outlook_blocks"][0]["start"]:r["outlook_blocks"][0]["end"]], r["outlook_blocks"][0]["text"])

    def test_without_the_flag_behaviour_is_as_before(self):
        d, r = self.runs(OUTLOOK_DOC, extra=())
        self.assertIn("file", r)
        self.assertNotIn("outlook_blocks", r)
        self.assertNotIn("full_text_stored", r)
        self.assertTrue(os.path.exists(os.path.join(d, r["file"])))
        self.assertNotIn("mode", load(d))

    def test_no_heading_gives_candidates_with_two_paragraphs_before_and_after(self):
        doc = "<html><body>" + "".join(para(t) for t in ["P1 far before.", "P2 before.", "P3 just before.", "We expect revenue of $5 billion.",
                                                          "P5 just after.", "P6 after.", "P7 far after."]) + "</body></html>"
        d, r = self.runs(doc)
        self.assertEqual(r["outlook_source"], "candidates")
        c = r["outlook_candidates"]
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["text"], "P2 before.\nP3 just before.\nWe expect revenue of $5 billion.\nP5 just after.\nP6 after.")
        self.assertFalse(c[0]["truncated"])
        txt = R.to_text("ex991.htm", doc)
        self.assertEqual(txt[c[0]["start"]:c[0]["end"]], "We expect revenue of $5 billion.")
        self.assertEqual(txt[c[0]["context_start"]:c[0]["context_end"]], c[0]["text"])

    def test_candidate_context_at_document_edges_does_not_invent_neighbours(self):
        d, r = self.runs("<p>We expect revenue of $5 billion.</p><p>After one.</p>")
        self.assertEqual(r["outlook_candidates"][0]["text"], "We expect revenue of $5 billion.\nAfter one.")

    def test_a_table_is_one_paragraph_in_candidate_context(self):
        doc = ("<p>Before one.</p><table><tr><td>A</td><td>1</td></tr><tr><td>B</td><td>2</td></tr></table>"
               "<p>We expect growth.</p><p>After one.</p>")
        d, r = self.runs(doc)
        self.assertEqual(r["outlook_candidates"][0]["text"], "Before one.\nA\t1\nB\t2\nWe expect growth.\nAfter one.")

    def test_oversized_candidate_context_is_cut_flagged_with_full_length(self):
        doc = "<p>We expect %s.</p><p>Tail.</p>" % ("x" * 9000)
        d, r = self.runs(doc)
        c = r["outlook_candidates"][0]
        self.assertTrue(c["truncated"])
        self.assertTrue(c["fragment_over_limit"])        # сам отрезок длиннее лимита: сохранён целиком, не обрезан
        self.assertEqual(len(c["text"]), c["end"] - c["start"])
        self.assertEqual(c["chars"], len("We expect %s.\nTail." % ("x" * 9000)))

    def test_nothing_found_is_stated(self):
        d, r = self.runs("<p>Revenue was 5.</p>")
        self.assertEqual(r["outlook_source"], "none")
        self.assertEqual(r["outlook_candidates"], [])
        self.assertEqual(r["outlook_candidates_note"], "признаков прогноза не найдено")

    def test_unheaded_forecast_sentence_outside_a_block_is_not_lost(self):
        doc = ("<p>NVIDIA outlook for the fourth quarter is as follows:</p><p>Revenue is expected to be $5 billion.</p><p>Highlights</p><p>Past.</p>"
               "<p>RECONCILIATION OF GAAP TO NON-GAAP OUTLOOK</p><table><tr><td>GAAP margin</td><td>71%</td></tr></table><p>About Us</p><p>Text.</p>")
        d, r = self.runs(doc)
        self.assertEqual(r["outlook_source"], "blocks+candidates")
        self.assertEqual([b["heading"] for b in r["outlook_blocks"]], ["RECONCILIATION OF GAAP TO NON-GAAP OUTLOOK"])
        self.assertEqual(len(r["outlook_candidates"]), 2)
        self.assertIn("outlook for the fourth quarter", r["outlook_candidates"][0]["text"])
        txt = R.to_text("ex991.htm", doc)
        blk = r["outlook_blocks"][0]
        for c in r["outlook_candidates"]:      # ни один кандидат не лежит внутри блока
            self.assertTrue(c["end"] < blk["start"] or c["start"] > blk["end"])

    def test_candidate_inside_a_block_is_not_repeated_outside_it(self):
        d, r = self.runs(OUTLOOK_DOC)
        self.assertEqual(r["outlook_source"], "blocks")
        self.assertNotIn("outlook_candidates", r)

    def test_other_exhibits_get_blocks_too(self):
        deps, _ = make_deps([filing("A-26-6", "2026-10-19")],
                            docs={"A-26-6": [("a.htm", "8-K"), ("ex991.htm", "EX-99.1"), ("ex992.htm", "EX-99.2")]},
                            texts={"ex991.htm": "<p>Plain.</p>", "ex992.htm": OUTLOOK_DOC})
        rc, d = run(deps, extra=("--passages-only",))
        o = load(d)["releases"][0]["other_exhibits"][0]
        self.assertEqual(o["type"], "EX-99.2")
        self.assertEqual(o["outlook_blocks"][0]["heading"], "Third Quarter Outlook")
        self.assertNotIn("file", o)

    def test_candidate_truncation_flag_exists_in_the_normal_mode_too(self):
        c = R.outlook_candidates("We expect " + "y" * 400 + "\nWe expect more.\n")
        self.assertEqual([(len(x["text"]), x["chars"], x["truncated"]) for x in c], [(300, 410, True), (15, 15, False)])


class TestPeriodAudit(unittest.TestCase):
    def test_grid_period_carries_its_basis_and_refusal_does_not(self):
        deps, _ = std([filing("A-26-6", "2026-10-19"), filing("A-26-4", "2025-04-19")])
        rc, d = run(deps)
        r6, r4 = load(d)["releases"]
        self.assertEqual((r6["period_end"], r6["period_end_basis"]), ("2026-09-30", "grid"))
        self.assertIn("refusal", r4["period_end"])
        self.assertNotIn("period_end_basis", r4)

    def test_stated_period_phrases(self):
        f = "2026-10-19"
        cases = [("results for the quarter ended September 30, 2026", "2026-09-30"),
                 ("for the fiscal quarter ended Sept. 30, 2026.", "2026-09-30"),
                 ("Three Months Ended June 30, 2026 and 2025", "2026-06-30"),
                 ("for the fourth quarter and fiscal year ended January 31, 2026", "2026-01-31"),
                 ("the thirteen weeks ended Oct 3rd, 2026", "2026-10-03"),
                 ("quarter ended March 31, 2026 versus the quarter ended March 31, 2025", "2026-03-31")]
        for text, want in cases:
            self.assertEqual(R.stated_period("Intro. " + text + " more.", f)["date"], want, text)

    def test_stated_period_quarter_and_year_phrase_is_a_quarter_phrase(self):
        st = R.stated_period("fourth quarter and fiscal year ended January 31, 2026", "2026-02-20")
        self.assertEqual((st["date"], st["kind"]), ("2026-01-31", "quarter"))

    def test_stated_period_ignores_dates_after_filing_and_prefers_quarter_over_year_phrases(self):
        st = R.stated_period("quarter ended March 31, 2026; year ended December 31, 2025; quarter ended December 31, 2026", "2026-04-20")
        self.assertEqual((st["date"], st["kind"], st["all"]), ("2026-03-31", "quarter", ["2026-03-31"]))
        st = R.stated_period("the year ended December 31, 2025", "2026-02-10")
        self.assertEqual((st["date"], st["kind"]), ("2025-12-31", "year"))

    def test_no_period_in_text_is_a_named_refusal(self):
        with self.assertRaises(R.Refuse):
            R.stated_period("Revenue grew. We expect more.", "2026-10-19")
        with self.assertRaises(R.Refuse):
            R.stated_period("quarter ended February 30, 2026", "2026-10-19")      # такой даты нет -- не угадываем

    def test_mismatch_over_7_days_keeps_both_values_and_flags(self):
        for stated, mism in (("September 23, 2026", False), ("September 22, 2026", True), ("September 30, 2026", False)):
            deps, _ = std([filing("A-26-6", "2026-10-19")], extra_texts={"ex991.htm": "<p>for the quarter ended %s</p>" % stated})
            rc, d = run(deps)
            r = load(d)["releases"][0]
            self.assertEqual(r["period_end"], "2026-09-30")
            self.assertEqual(r["period_end_stated"], dt_iso(stated))
            self.assertIs(r["period_mismatch"], mism, stated)
        self.assertEqual(r.get("period_gap_days"), None)

    def test_mismatch_gap_is_recorded_and_text_does_not_overwrite_the_grid(self):
        deps, _ = std([filing("A-26-6", "2026-10-19")], extra_texts={"ex991.htm": "<p>quarter ended June 30, 2026</p>"})
        rc, d = run(deps)
        r = load(d)["releases"][0]
        self.assertEqual((r["period_end"], r["period_end_stated"], r["period_mismatch"], r["period_gap_days"]), ("2026-09-30", "2026-06-30", True, 92))

    def test_missing_side_means_no_mismatch_verdict_at_all(self):
        deps, _ = std([filing("A-26-6", "2026-10-19")])       # в тексте периода нет
        rc, d = run(deps)
        r = load(d)["releases"][0]
        self.assertIn("refusal", r["period_end_stated"])
        self.assertNotIn("period_mismatch", r)
        self.assertIn("period_end_stated", [x["field"] for x in load(d)["refusals"]])

    def test_no_exhibit_text_gives_named_refusal_for_stated_period(self):
        deps, _ = std([filing("A-26-6", "2026-10-19")], extra_docs={"A-26-6": [("a.htm", "8-K")]})
        rc, d = run(deps)
        self.assertIn("refusal", load(d)["releases"][0]["period_end_stated"])


def dt_iso(s):
    import datetime as dt
    return dt.datetime.strptime(s, "%B %d, %Y").date().isoformat()


class TestPrimaryTypeVariants(unittest.TestCase):
    def one(self, doc_rows):
        deps, _ = make_deps([filing("A-26-6", "2026-10-19")], docs={"A-26-6": doc_rows},
                            texts={"p.htm": PR, "q.htm": "<p>Second.</p>"})
        rc, d = run(deps)
        return load(d)["releases"][0]

    def test_ex9901_is_the_primary_with_a_note(self):
        r = self.one([("a.htm", "8-K"), ("p.htm", "EX-99.01")])
        self.assertEqual(r["exhibit"]["type"], "EX-99.01")
        self.assertIn("порядковый номер 1", r["exhibit"]["type_note"])
        self.assertIn("sha256", r)

    def test_single_unnumbered_ex99_is_the_primary_with_a_note(self):
        r = self.one([("a.htm", "8-K"), ("p.htm", "EX-99")])
        self.assertEqual(r["exhibit"]["type"], "EX-99")
        self.assertIn("без номера", r["exhibit"]["type_note"])
        self.assertIn("sha256", r)

    def test_two_unnumbered_ex99_are_not_guessed_between(self):
        r = self.one([("a.htm", "8-K"), ("p.htm", "EX-99"), ("q.htm", "EX-99")])
        self.assertIn("refusal", r["exhibit"])
        self.assertEqual(len(r["other_exhibits"]), 2)

    def test_numbered_one_wins_over_unnumbered_and_plain_ex991_has_no_note(self):
        r = self.one([("a.htm", "8-K"), ("q.htm", "EX-99"), ("p.htm", "EX-99.1")])
        self.assertEqual(r["exhibit"], {"name": "p.htm", "type": "EX-99.1"})

    def test_ex992_with_unnumbered_ex99_present_still_never_promoted(self):
        r = self.one([("a.htm", "8-K"), ("p.htm", "EX-99.2")])
        self.assertIn("refusal", r["exhibit"])


class TestStatedPeriodRealPhrases(unittest.TestCase):
    F = "2026-10-19"

    def test_phrase_between_quarter_and_ended_and_prior_year_comparative(self):
        t = ("results for its third quarter of fiscal year 2026, ended August 3, 2026, and "
             "for the fiscal quarter and three fiscal quarters ended August 4, 2025.")
        st = R.stated_period(t, self.F)
        self.assertEqual((st["date"], st["kind"], st["all"]), ("2026-08-03", "quarter", ["2025-08-04", "2026-08-03"]))

    def test_column_headers_in_a_row_before_the_date(self):
        st = R.stated_period("Three Months Ended Nine Months Ended September 30, 2026 September 30, 2025", self.F)
        self.assertEqual((st["date"], st["kind"]), ("2026-09-30", "quarter"))

    def test_reference_to_a_filed_report_is_not_the_period(self):
        t = ("see our Quarterly Report on Form 10-Q for the quarter ended March 31, 2026. Annual Report on Form 10-K for the "
             "fiscal year ended December 31, 2025. Form 10-Q for the period ended June 30, 2026.")
        with self.assertRaises(R.Refuse):
            R.stated_period(t, self.F)
        st = R.stated_period(t + "\nResults for the quarter ended September 30, 2026.", self.F)
        self.assertEqual(st["date"], "2026-09-30")

    def test_week_quarters_are_cumulative_tier_and_quarter_tier_outranks_them(self):
        st = R.stated_period("Net sales for the 12 weeks ended November 23, 2026", "2026-12-10")
        self.assertEqual((st["date"], st["kind"]), ("2026-11-23", "cumulative"))
        st = R.stated_period("the 24 weeks ended March 1, 2026; the quarter ended December 31, 2025", "2026-04-01")
        self.assertEqual((st["date"], st["kind"]), ("2025-12-31", "quarter"))

    def test_short_month_end_sales_period_is_not_a_quarter_end(self):
        t = "Net sales for the 12 weeks ended February 12, 2023; the retail month of February, the four weeks ended February 26, 2023, and the 4 weeks ended March 1, 2026"
        st = R.stated_period(t, "2026-03-03")
        self.assertEqual((st["date"], st["kind"], st["all"]), ("2023-02-12", "cumulative", ["2023-02-12"]))

    def test_year_only_phrase_never_contradicts_the_grid_but_can_confirm_it(self):
        deps, _ = std([filing("A-26-6", "2026-10-19")], extra_texts={"ex991.htm": "<p>for the year ended December 31, 2025</p>"})
        rc, d = run(deps)
        r = load(d)["releases"][0]
        self.assertEqual((r["period_end_stated"], r["period_end_stated_kind"]), ("2025-12-31", "year"))
        self.assertNotIn("period_mismatch", r)
        self.assertIn("только конец года", r["period_mismatch_note"])
        deps, _ = std([filing("A-26-6", "2026-10-19")], extra_texts={"ex991.htm": "<p>for the fiscal year ended September 30, 2026</p>"})
        rc, d = run(deps)
        self.assertIs(load(d)["releases"][0]["period_mismatch"], False)


class TestIndexRefusalReasons(unittest.TestCase):
    def test_unrecognised_index_page_differs_from_no_ex99_in_document(self):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19"), filing("A-26-3", "2026-04-19")]
        deps, _ = std(recent, extra_docs={"A-26-4": [("a.htm", "8-K")], "A-26-3": []})
        base = deps["text"]

        def text(url):
            if url.endswith("A263-index.htm") or url.endswith("A-26-3-index.htm"):
                return "<html><body>Request rate threshold exceeded</body></html>"
            return base(url)
        deps["text"] = text
        rc, d = run(deps)
        rels = {r["accn"]: r for r in load(d)["releases"]}
        no99 = rels["A-26-4"]["exhibit"]["refusal"]
        unrec = rels["A-26-3"]["exhibit"]["refusal"]
        self.assertIn("EX-99.x в документе нет", no99)
        self.assertNotIn("не распознана", no99)
        self.assertIn("индекса фильтра не распознана", unrec)
        self.assertNotIn("нет", unrec.split(":")[0])
        self.assertNotEqual(no99, unrec)

    def test_index_table_without_rows_is_unrecognised_not_empty_filing(self):
        with self.assertRaisesRegex(R.IndexNotRecognized, "без строк"):
            R.parse_index(index_html([]))
        with self.assertRaisesRegex(R.IndexNotRecognized, "не найдена"):
            R.parse_index("<html>nothing</html>")
        self.assertEqual([x["type"] for x in R.parse_index(index_html([("a.htm", "8-K")]))], ["8-K"])

    def test_ex99_row_without_link_is_a_refusal_not_a_silent_skip(self):
        raw = ('<table summary="Document Format Files"><tr><th>1</th><th>2</th><th>3</th><th>4</th></tr>'
               '<tr><td>1</td><td>d</td><td>no link</td><td>EX-99.1</td></tr></table>')
        deps, _ = make_deps([filing("A-26-6", "2026-10-19")])
        deps["text"] = lambda url: raw
        rc, d = run(deps)
        r = load(d)["releases"][0]
        self.assertIn("нет ссылки", r["exhibit"]["refusal"])


class TestListDesync(unittest.TestCase):
    def deps_with(self, mutate, recent=None):
        recent = recent or [filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19")]
        deps, _ = std(recent)
        sub = deps["submissions"](CIK)
        mutate(sub["filings"]["recent"])
        return deps

    def test_short_acceptance_array_is_a_named_desync_refusal_and_release_stays(self):
        deps = self.deps_with(lambda b: b.update(acceptanceDateTime=b["acceptanceDateTime"][:1]))
        rc, d = run(deps)
        m = load(d)
        self.assertEqual([r["accn"] for r in m["releases"]], ["A-26-6", "A-26-4"])
        for r in m["releases"]:
            self.assertIn("рассинхрон", r["acceptance_datetime"]["refusal"])
            self.assertIn("длина 1, ожидалась 2", r["acceptance_datetime"]["refusal"])
            self.assertNotIn("нет времени приёма", r["acceptance_datetime"]["refusal"])
            self.assertIn("sha256", r)

    def test_short_form_array_is_not_a_silent_loss_of_releases(self):
        deps = self.deps_with(lambda b: b.update(form=b["form"][:1]))
        rc, d = run(deps)
        m = load(d)
        # ни один релиз не отобран молча: нет выбранных -> отказ компании, а строки названы поимённо в undetermined
        self.assertEqual(m["releases"], [])
        self.assertEqual([(u["accn"], u["index_in_list"]) for u in m["undetermined"]], [("A-26-6", 0), ("A-26-4", 1)])
        for u in m["undetermined"]:
            self.assertIn("рассинхрон массивов", u["refusal"])
            self.assertIn("form", u["refusal"])

    def test_desync_rows_are_listed_next_to_normal_releases_and_do_not_count_as_found(self):
        recent = [filing("A-26-6", "2026-10-19")]
        deps, _ = std(recent)
        sub = deps["submissions"](CIK)
        sub["filings"]["recent"]["accessionNumber"].append("A-26-5")      # у accessionNumber на одну строку больше, чем у остальных
        rc, d = run(deps)
        m = load(d)
        # accessionNumber на строку длиннее остальных массивов: рассинхрон -- обе строки неопределённы, релиз не отобран молча
        self.assertEqual([(u["accn"], u["index_in_list"]) for u in m["undetermined"]], [("A-26-6", 0), ("A-26-5", 1)])
        self.assertEqual(m["releases"], [])

    def test_item_202_8k_without_filing_date_is_named(self):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19")]
        recent[1]["filingDate"] = None
        deps, _ = std([recent[0]])
        sub = block(recent)
        deps["submissions"] = lambda cik: {"filings": {"recent": sub, "files": []}}
        rc, d = run(deps)
        m = load(d)
        self.assertEqual([r["accn"] for r in m["releases"]], ["A-26-6"])
        self.assertEqual([(u["accn"], u["filed"]) for u in m["undetermined"]], [("A-26-4", None)])
        self.assertIn("нет даты подачи", m["undetermined"][0]["refusal"])
        self.assertIn(("A-26-4", "release"), [(x["accn"], x["field"]) for x in m["refusals"]])

    def test_consistent_list_has_no_undetermined_rows(self):
        deps, _ = std([filing("A-26-6", "2026-10-19")])
        rc, d = run(deps)
        self.assertEqual(load(d)["undetermined"], [])


class TestCoveragePassages(unittest.TestCase):
    def two_company_run(self, out):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19"), filing("A-26-3", "2026-04-19"), filing("A-26-2", "2026-01-19")]
        docs = {"A-26-6": [("a.htm", "8-K"), ("ex991.htm", "EX-99.1")], "A-26-4": [("a.htm", "8-K"), ("c.htm", "EX-99.1")],
                "A-26-3": [("n.htm", "EX-99.1")], "A-26-2": [("a.htm", "8-K")]}
        texts = {"ex991.htm": OUTLOOK_DOC, "c.htm": "<p>for the quarter ended June 30, 2026</p><p>We expect growth.</p>",
                 "n.htm": "<p>for the quarter ended January 31, 2026</p><p>Revenue was 5.</p>"}
        deps, _ = make_deps(recent, docs=docs, texts=texts)
        return run(deps, n=4, extra=("--passages-only",), out=out)

    def row(self, d):
        with open(os.path.join(d, "COVERAGE_%s.md" % AS_OF), encoding="utf-8") as f:
            line = [l for l in f.read().split("\n") if l.startswith("| ACME")][0]
        return [c.strip() for c in line.strip("|").split("|")]

    def test_columns_block_candidate_neither_mismatch_are_counted_from_the_manifest(self):
        rc, d = self.two_company_run(None)
        cells = self.row(d)
        # A-26-6 блок; A-26-4 только кандидат; A-26-3 текст без признаков; A-26-2 приложения нет -> без того и другого = 2
        # привязаны: A-26-6 (09-30), A-26-4 (06-30), A-26-3 (03-31 -- в тексте 01-31: расхождение), A-26-2 (2025-12-31, 19 янв)
        self.assertEqual(cells[1], "4 из 4")
        self.assertEqual(cells[10:14], ["1", "1", "1", "2"])    # mismatch, блок, только кандидаты, без того и другого
        self.assertEqual(cells[14], "0")                        # неопределённых строк списка

    def test_coverage_only_rebuilds_from_manifests_without_network_and_refuses_when_one_is_missing(self):
        rc, d = self.two_company_run(None)
        with open(os.path.join(d, "COVERAGE_%s.md" % AS_OF), encoding="utf-8") as f:
            before = f.read()
        os.remove(os.path.join(d, "COVERAGE_%s.md" % AS_OF))
        self.assertEqual(R.main(["--as-of", AS_OF, "--tickers", "ACME", "--quarters", "4", "--out-dir", d, "--coverage-only"], None), 0)
        with open(os.path.join(d, "COVERAGE_%s.md" % AS_OF), encoding="utf-8") as f:
            self.assertEqual(f.read(), before)
        os.remove(os.path.join(d, "COVERAGE_%s.md" % AS_OF))
        self.assertEqual(R.main(["--as-of", AS_OF, "--tickers", "ACME,MISSING", "--quarters", "4", "--out-dir", d, "--coverage-only"], None), 4)
        self.assertFalse(os.path.exists(os.path.join(d, "COVERAGE_%s.md" % AS_OF)))


# ---------- доработка #1222: усечение, дыры в ряду кварталов, счёт по кварталам ----------

class TestFragmentSurvivesTruncation(unittest.TestCase):
    """Свойство: при любом положении кандидата в контексте отрезок [start, end) лежит ЦЕЛИКОМ внутри сохранённого text."""
    def assert_inside(self, c, doc):
        self.assertLessEqual(c["context_start"], c["start"])
        self.assertLessEqual(c["end"], c["context_start"] + len(c["text"]))
        self.assertEqual(c["text"], doc[c["context_start"]:c["context_start"] + len(c["text"])])      # текст -- действительно кусок документа
        self.assertEqual(c["context_end"], c["context_start"] + len(c["text"]))

    def test_two_long_paragraphs_before_the_candidate(self):
        doc = "A" * 5000 + "\n" + "B" * 5000 + "\nWe expect revenue of 5.\nAfter."
        c = R.outlook_candidates(doc, context=True)[0]
        self.assertTrue(c["truncated"])
        self.assert_inside(c, doc)
        self.assertGreater(c["trimmed_before"], 0)         # режется дальний край «до»

    def test_far_edge_before_is_cut_first_then_the_tail_after(self):
        doc = "Before.\nWe expect revenue of 5.\n" + "C" * 5000 + "\n" + "D" * 5000
        c = R.outlook_candidates(doc, context=True)[0]
        self.assert_inside(c, doc)
        self.assertEqual(c["trimmed_before"], len("Before.\n"))      # сначала «до» вырезано целиком, и только затем хвост «после»
        self.assertGreater(c["trimmed_after"], 0)
        self.assertTrue(c["text"].startswith("We expect"))

    def test_fragment_longer_than_limit_is_kept_whole_and_flagged(self):
        doc = "Intro.\nWe expect " + "x" * 9000 + ".\nTail."
        c = R.outlook_candidates(doc, context=True)[0]
        self.assert_inside(c, doc)
        self.assertEqual(c["text"], doc[c["start"]:c["end"]])
        self.assertTrue(c["fragment_over_limit"])

    def test_property_over_many_layouts(self):
        for before in (0, 1, 3000, 7000, 12000):
            for after in (0, 1, 3000, 7000, 12000):
                for own in (10, 4000, 8000, 8500):
                    doc = ("B" * before + "\n" if before else "") + "We expect " + "y" * own + ("\n" + "T" * after if after else "")
                    for c in R.outlook_candidates(doc, context=True):
                        self.assert_inside(c, doc)
                        if not c.get("fragment_over_limit"):
                            self.assertLessEqual(len(c["text"]), R.PASSAGE_MAX)


class TestQuartersCountedByGrid(unittest.TestCase):
    def test_second_filing_in_a_quarter_does_not_eat_depth_and_order_is_recorded(self):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-5", "2026-10-02"), filing("A-26-4", "2026-07-19"), filing("A-26-3", "2026-04-19")]
        deps, _ = std(recent)
        rc, d = run(deps, n=2)
        rels = load(d)["releases"]
        self.assertEqual([r["accn"] for r in rels], ["A-26-6", "A-26-5", "A-26-4"])
        self.assertEqual([(r["filings_in_quarter"], r["seq_in_quarter"]) for r in rels], [(2, 2), (2, 1), (1, 1)])    # 1 -- самая ранняя по приёму

    def test_unbound_filing_has_named_refusal_for_order_fields_not_a_number(self):
        deps, _ = std([filing("A-20-1", "2020-10-19")])
        rc, d = run(deps, n=2)
        r = load(d)["releases"][0]
        self.assertIn("refusal", r["seq_in_quarter"])
        self.assertIn("refusal", r["filings_in_quarter"])

    def test_missing_or_equal_acceptance_time_refuses_the_order(self):
        recent = [filing("A-26-6", "2026-10-19", acc=None), filing("A-26-5", "2026-10-02")]
        deps, _ = std(recent)
        rc, d = run(deps, n=1)
        for r in load(d)["releases"]:
            self.assertEqual(r["filings_in_quarter"], 2)
            self.assertIn("refusal", r["seq_in_quarter"])
        same = [filing("A-26-6", "2026-10-19", acc="2026-10-19T10:00:00.000Z"), filing("A-26-5", "2026-10-19", acc="2026-10-19T10:00:00.000Z")]
        deps, _ = std(same)
        rc, d = run(deps, n=1)
        self.assertTrue(all("refusal" in r["seq_in_quarter"] for r in load(d)["releases"]))


class TestQuarterGaps(unittest.TestCase):
    def gaps(self, recent, n=8, **kw):
        deps, _ = std(recent, **kw)
        rc, d = run(deps, n=n)
        return load(d), d

    def test_skipped_quarter_between_first_and_last_is_named_with_its_other_8k(self):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19"), filing("A-26-3", "2026-04-19", items="7.01,9.01"),
                  filing("A-26-2", "2026-01-19")]
        j, d = self.gaps(recent)
        self.assertEqual([g["quarter_end"] for g in j["quarter_gaps"]], ["2026-03-31"])
        g = j["quarter_gaps"][0]
        self.assertIn("не найден", g["refusal"])
        self.assertEqual([x["accn"] for x in g["other_8k_in_window"]], ["A-26-3"])
        self.assertIn(("quarter:2026-03-31"), [x["field"] for x in j["refusals"]])          # и в общих отказах
        with open(os.path.join(d, "COVERAGE_%s.md" % AS_OF), encoding="utf-8") as f:
            md = f.read()
        self.assertIn("2026-03-31", md.split("## Пропущенные кварталы")[1])

    def test_no_gap_when_every_grid_quarter_has_a_release_and_none_outside_the_range(self):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19"), filing("A-26-3", "2026-04-19")]
        j, _ = self.gaps(recent)
        self.assertEqual(j["quarter_gaps"], [])      # кварталы сетки до первого релиза (2025) пропуском не считаются

    def test_quarter_with_only_an_amendment_is_a_named_gap(self):
        recent = [filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19"), filing("A-26-3", "2026-04-19", form="8-K/A"),
                  filing("A-26-2", "2026-01-19")]
        j, _ = self.gaps(recent)
        g = j["quarter_gaps"][0]
        self.assertEqual(g["quarter_end"], "2026-03-31")
        self.assertIn("только 8-K/A (A-26-3)", g["refusal"])

    def test_two_ends_a_few_days_apart_are_one_quarter(self):
        deps, _ = std([filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19"), filing("A-26-3", "2026-04-19"), filing("A-26-2", "2026-01-19")],
                      ends=ENDS + ["2026-04-02"])
        rc, d = run(deps, n=8)
        self.assertEqual(load(d)["quarter_gaps"], [])

    def test_hole_inside_the_grid_itself_is_named(self):
        deps, _ = std([filing("A-26-6", "2026-10-19"), filing("A-26-3", "2026-04-19"), filing("A-25-9", "2025-10-19")],
                      ends=["2025-09-30", "2026-03-31", "2026-09-30"])
        rc, d = run(deps, n=8)
        h = [g for g in load(d)["quarter_gaps"] if "grid_hole" in g]
        self.assertEqual(len(h), 2)
        self.assertEqual(h[0]["missing_grid_quarters"], 1)


class TestDuplicateExhibitTypes(unittest.TestCase):
    def test_two_ex991_are_both_kept_and_primary_is_a_named_refusal(self):
        recent = [filing("A-26-6", "2026-10-19")]
        deps, _ = std(recent, extra_docs={"A-26-6": [("a.htm", "8-K"), ("one.htm", "EX-99.1"), ("two.htm", "EX-99.1")]},
                      extra_texts={"one.htm": "<p>Quarter ended September 30, 2026. First.</p>", "two.htm": "<p>Second.</p>"})
        rc, d = run(deps, extra=("--passages-only",))
        r = load(d)["releases"][0]
        self.assertIn("refusal", r["exhibit"])
        self.assertIn("первичное не определено", r["exhibit"]["refusal"])
        self.assertEqual(sorted(e["name"] for e in r["other_exhibits"]), ["one.htm", "two.htm"])
        self.assertEqual(len({e["sha256"] for e in r["other_exhibits"]}), 2)      # тексты не затёрли друг друга
        self.assertIn("refusal", r["period_end_stated"])


def results_html(period="March 31, 2026", rev="<tr><td>Total revenues</td><td>$</td><td>1,019.0</td><td>$</td><td>925.8</td></tr>",
                 title="Acme Reports First Quarter 2026 Results"):
    return ("<html><body><div>EX-99.1</div><div>%s</div><div>Acme today reported results for the quarter ended %s.</div>"
            "<table>%s</table></body></html>" % (title, period, rev))


class TestGapRecovery(unittest.TestCase):
    """8-K без пункта 2.02 из other_8k_in_window: релиз о результатах -- только период квартала И выручка этого квартала."""
    BASE = [filing("A-26-6", "2026-10-19"), filing("A-26-4", "2026-07-19"), filing("A-26-2", "2026-01-19")]
    GAP_Q = "2026-03-31"

    def gap_run(self, others, texts, docs=None, **kw):
        """others: [(accn, filed, items, form)]; texts: имя файла -> html (по одному EX-99.1 на подачу, имя = accn + .htm)."""
        recent = self.BASE + [filing(a, f, form=form, items=it) for a, f, it, form in others]
        recent.sort(key=lambda r: r["filingDate"], reverse=True)
        extra_docs = {a: [("a.htm", "8-K"), ("%s.htm" % a, "EX-99.1")] for a, _f, _i, _fm in others}
        extra_docs.update(docs or {})
        deps, calls = std(recent, extra_docs=extra_docs, extra_texts={"%s.htm" % a: texts[a] for a in texts}, **kw)
        rc, d = run(deps, n=8, extra=("--passages-only",))
        return load(d), d, calls

    def test_results_release_under_item_701_is_added_with_found_via_and_exact_acceptance_time(self):
        j, d, _ = self.gap_run([("A-26-3", "2026-04-19", "7.01,9.01", "8-K")], {"A-26-3": results_html()})
        self.assertEqual(j["quarter_gaps"], [])
        r = [x for x in j["releases"] if x["accn"] == "A-26-3"][0]
        self.assertEqual(r["found_via"], "8-K без пункта 2.02")
        self.assertEqual(r["items"], "7.01,9.01")
        self.assertEqual(r["acceptance_datetime"], "2026-04-19T21:20:51.000Z")
        self.assertEqual(r["period_end"], self.GAP_Q)
        self.assertNotIn("quarter:" + self.GAP_Q, [x["field"] for x in j["refusals"]])
        self.assertEqual(j["gap_recovery"][0]["outcome"], "found")
        with open(os.path.join(d, "COVERAGE_%s.md" % AS_OF), encoding="utf-8") as f:
            self.assertIn("A-26-3", f.read().split("## Релизы, найденные в 8-K без пункта 2.02")[1])

    def test_701_filing_that_is_a_presentation_or_a_deal_is_not_a_release_and_the_gap_names_why(self):
        deal = "<html><body><div>Acme to Acquire Beta</div><div>The deal values Beta, whose revenue was $50 million.</div></body></html>"
        j, _, _ = self.gap_run([("A-26-3", "2026-04-19", "7.01,9.01", "8-K"), ("A-26-31", "2026-05-02", "7.01", "8-K")],
                               {"A-26-3": deal, "A-26-31": "<html><body><div>Investor Presentation</div><div>Business overview</div></body></html>"})
        self.assertEqual([g["quarter_end"] for g in j["quarter_gaps"]], [self.GAP_Q])
        g = j["quarter_gaps"][0]
        self.assertEqual([x["release"] for x in g["other_8k_read"]], [False, False])
        self.assertIn("прочитано подач 8-K без пункта 2.02: 2 из 2", g["refusal"])
        self.assertIn("A-26-3", g["refusal"])
        self.assertIn("A-26-31", g["refusal"])
        self.assertFalse([x for x in j["releases"] if x.get("found_via")])
        self.assertIn(g["refusal"], [x["reason"] for x in j["refusals"] if x["field"] == "quarter:" + self.GAP_Q])

    def test_announcement_with_period_but_no_revenue_is_not_a_release(self):
        ann = "<html><body><div>Acme to Release First Quarter 2026 Results</div><div>Results for the quarter ended March 31, 2026 will be published on May 5.</div></body></html>"
        j, _, _ = self.gap_run([("A-26-3", "2026-04-19", "7.01,9.01", "8-K")], {"A-26-3": ann})
        g = j["quarter_gaps"][0]
        self.assertFalse(g["other_8k_read"][0]["release"])
        self.assertIn("выручк", g["other_8k_read"][0]["reason"])

    def test_release_for_another_quarter_is_not_a_release(self):
        j, _, _ = self.gap_run([("A-26-3", "2026-04-19", "7.01,9.01", "8-K")], {"A-26-3": results_html(period="December 31, 2025")})
        g = j["quarter_gaps"][0]
        self.assertFalse(g["other_8k_read"][0]["release"])
        self.assertIn("2025-12-31", g["other_8k_read"][0]["reason"])
        self.assertFalse([x for x in j["releases"] if x.get("found_via")])

    def test_period_tolerance_is_seven_days_inclusive(self):
        for period, ok in (("April 7, 2026", True), ("April 8, 2026", False), ("March 24, 2026", True), ("March 23, 2026", False)):
            j, _, _ = self.gap_run([("A-26-3", "2026-04-19", "7.01,9.01", "8-K")], {"A-26-3": results_html(period=period)})
            self.assertEqual(bool([x for x in j["releases"] if x.get("found_via")]), ok, period)

    def test_year_only_period_is_not_a_quarter(self):
        txt = ("<html><body><div>Acme Update</div><div>For the year ended March 31, 2026 total revenues were reported.</div>"
               "<table><tr><td>Total revenues</td><td>$</td><td>1,019.0</td></tr></table></body></html>")
        j, _, _ = self.gap_run([("A-26-3", "2026-04-19", "7.01,9.01", "8-K")], {"A-26-3": txt})
        self.assertIn("только конец года", j["quarter_gaps"][0]["other_8k_read"][0]["reason"])

    def test_forward_looking_revenue_line_is_not_quarter_revenue_but_prior_guidance_wording_is_not_forward(self):
        fwd = ("<html><body><div>Acme Reports First Quarter 2026 Results</div><div>for the quarter ended March 31, 2026.</div>"
               "<div>Second Quarter 2026 Guidance</div><div>\u2022 Revenue to range between $23 million to $25 million</div></body></html>")
        j, _, _ = self.gap_run([("A-26-3", "2026-04-19", "7.01,9.01", "8-K")], {"A-26-3": fwd})
        self.assertFalse(j["quarter_gaps"][0]["other_8k_read"][0]["release"])
        inline = ("<html><body><div>Acme Update</div><div>for the quarter ended March 31, 2026.</div>"
                  "<div>We expect second quarter revenue of $24 million.</div></body></html>")
        j1, _, _ = self.gap_run([("A-26-3", "2026-04-19", "7.01,9.01", "8-K")], {"A-26-3": inline})       # прогноз в самой строке с кварталом
        self.assertFalse(j1["quarter_gaps"][0]["other_8k_read"][0]["release"])
        ok = ("<html><body><div>Q1 2026 Financial Results Highlights</div><div>\u2022 Revenue above high end of prior guidance range at $5.3 million</div>"
              "<div>for its fiscal first quarter ended March 31, 2026.</div></body></html>")
        j2, _, _ = self.gap_run([("A-26-3", "2026-04-19", "7.01,9.01", "8-K")], {"A-26-3": ok})
        self.assertEqual(j2["quarter_gaps"], [])
        self.assertEqual([x for x in j2["releases"] if x.get("found_via")][0]["results_check"]["revenue_evidence"]["kind"], "heading_scoped")

    def test_two_matching_filings_are_both_kept_in_acceptance_order(self):
        recent = self.BASE + [filing("A-26-3", "2026-04-19", items="7.01,9.01", acc="2026-04-19T21:00:00.000Z"),
                              filing("A-26-3B", "2026-04-19", items="9.01", acc="2026-04-19T13:00:00.000Z")]
        recent.sort(key=lambda r: r["filingDate"], reverse=True)
        docs = {a: [("a.htm", "8-K"), ("%s.htm" % a, "EX-99.1")] for a in ("A-26-3", "A-26-3B")}
        deps, _ = std(recent, extra_docs=docs, extra_texts={"A-26-3.htm": results_html(), "A-26-3B.htm": results_html(title="Acme Q1 Results (preliminary)")})
        rc, d = run(deps, n=8, extra=("--passages-only",))
        j = load(d)
        self.assertEqual(j["quarter_gaps"], [])
        got = sorted([x for x in j["releases"] if x.get("found_via")], key=lambda x: x["seq_in_quarter"])
        self.assertEqual([x["accn"] for x in got], ["A-26-3B", "A-26-3"])          # раньше принятая -- первая
        self.assertEqual([x["seq_in_quarter"] for x in got], [1, 2])
        self.assertEqual({x["filings_in_quarter"] for x in got}, {2})

    def test_only_amendment_in_quarter_is_kept_with_original_missing_and_its_own_time(self):
        recent = self.BASE + [filing("A-26-3", "2026-04-19", form="8-K/A", items="2.02,9.01", acc="2026-04-19T11:02:44.000Z"),
                              filing("A-26-30", "2026-04-02", items="1.01,9.01")]
        recent.sort(key=lambda r: r["filingDate"], reverse=True)
        deps, _ = std(recent, extra_docs={"A-26-30": [("a.htm", "8-K"), ("x.htm", "EX-10.1")]})
        rc, d = run(deps, n=8, extra=("--passages-only",))
        j = load(d)
        am = [x for x in j["releases"] if x["accn"] == "A-26-3"][0]
        self.assertIs(am["original_missing"], True)
        self.assertEqual(am["publication_time"], "2026-04-19T11:02:44.000Z")
        self.assertEqual(am["acceptance_datetime"], am["publication_time"])           # более раннее время не подставлено
        self.assertEqual([g["quarter_end"] for g in j["quarter_gaps"]], [self.GAP_Q])      # пробел остаётся: исходной подачи нет
        self.assertIn("приложений EX-99.x в подаче нет", j["quarter_gaps"][0]["other_8k_read"][0]["reason"])
        others = [x for x in j["releases"] if x["accn"] != "A-26-3"]
        self.assertFalse([x for x in others if x.get("original_missing")])             # пометка только у 8-K/A без исходной

    def test_unreadable_filing_is_unknown_not_a_negative_and_is_retried_in_place(self):
        recent = self.BASE + [filing("A-26-3", "2026-04-19", items="7.01,9.01")]
        recent.sort(key=lambda r: r["filingDate"], reverse=True)
        docs = {"A-26-3": [("a.htm", "8-K"), ("A-26-3.htm", "EX-99.1")]}
        # индекс подачи недоступен: адрес строится из accn без дефисов
        bad_url = "https://www.sec.gov/Archives/edgar/data/7/%s/A-26-3-index.htm" % "A-26-3".replace("-", "")
        bad, _ = std(recent, extra_docs=docs, extra_texts={"A-26-3.htm": results_html()}, fail_urls=(bad_url,))
        rc, d = run(bad, n=8, extra=("--passages-only",))
        j = load(d)
        self.assertEqual([g["quarter_end"] for g in j["quarter_gaps"]], [self.GAP_Q])
        self.assertIsNone(j["quarter_gaps"][0]["other_8k_read"][0]["release"])
        self.assertIn("не прочитано", j["quarter_gaps"][0]["refusal"])
        # исходный манифест другой компании рядом не меняется, а недоступная подача при повторе читается заново
        other = os.path.join(d, "ZZZ_releases_%s.json" % AS_OF)
        with open(other, "w", encoding="utf-8") as f:
            f.write('{"ticker": "ZZZ", "releases": []}')
        with open(other, "rb") as f:
            before = f.read()
        good, _ = std(recent, extra_docs=docs, extra_texts={"A-26-3.htm": results_html()})
        rc = R.main(["--as-of", AS_OF, "--tickers", "ACME,ZZZ", "--out-dir", d, "--recover-gaps"], good)
        self.assertEqual(rc, 0)
        j2 = load(d)
        self.assertEqual(j2["quarter_gaps"], [])
        self.assertEqual([x["accn"] for x in j2["releases"] if x.get("found_via")], ["A-26-3"])
        with open(other, "rb") as f:
            self.assertEqual(f.read(), before)
        rc = R.main(["--as-of", AS_OF, "--tickers", "ACME", "--out-dir", d, "--recover-gaps"], good)       # повтор: без изменений
        self.assertEqual(load(d), j2)

    def test_heading_scope_needs_a_quarter_heading_that_is_not_about_the_forecast(self):
        def only(heading):
            txt = ("<html><body><div>%s</div><div>\u2022 Revenue was $5.3 million</div>"
                   "<div>for its fiscal first quarter ended March 31, 2026.</div></body></html>" % heading)
            j, _, _ = self.gap_run([("A-26-3", "2026-04-19", "7.01,9.01", "8-K")], {"A-26-3": txt})
            return bool([x for x in j["releases"] if x.get("found_via")])
        self.assertTrue(only("Q1 2026 Highlights"))
        self.assertFalse(only("Second Quarter 2026 Outlook"))          # заголовок про прогноз
        self.assertFalse(only("Business Update"))                     # заголовок без квартала

    def test_only_the_primary_exhibit_decides_not_another_99_x_of_the_filing(self):
        ann = "<html><body><div>Acme to Release Results</div><div>for the quarter ended March 31, 2026.</div></body></html>"
        j, _, _ = self.gap_run([("A-26-3", "2026-04-19", "7.01,9.01", "8-K")], {"A-26-3": ann, "A-26-3-2": results_html()},
                               docs={"A-26-3": [("a.htm", "8-K"), ("A-26-3.htm", "EX-99.1"), ("A-26-3-2.htm", "EX-99.2")]})
        a = j["quarter_gaps"][0]["other_8k_read"][0]
        self.assertFalse(a["release"])
        self.assertIn("только EX-99.2", a["reason"])

    def test_criterion_functions_on_live_phrasings(self):
        c = R.results_release_check
        self.assertTrue(c("Q4 Revenue of $178.0 million, up 71% from $104.3 million in Q4 2021\nfor the fourth quarter ended December 31, 2022.\n",
                          "2022-12-31", "2023-03-01")["release"])
        self.assertTrue(c("for the quarter ended December 28, 2022.\nTotal revenues\t$\t1,019.0\t$\t925.8\n", "2022-12-28", "2023-02-01")["release"])
        self.assertFalse(c("for the quarter ended December 31, 2022.\nFull year 2022 revenue of $653.6 million.\n", "2022-12-31", "2023-03-01")["release"])
        self.assertIsNone(R.revenue_evidence("Company sales\t$\t878.7\nFranchise revenues(1)\t9.4\t9.8\n"))      # не «Total revenues»


if __name__ == "__main__":
    unittest.main()
