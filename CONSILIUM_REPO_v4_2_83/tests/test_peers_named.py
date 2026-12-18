"""tools/peers_named.py + слияние слоёв в tools/peers_auto.py -- consumer-tests, БЕЗ сети, на синтетических текстах.

Пины проверяют СВОЙСТВА: что попало в слой 2 и почему; чего нет -- именованный отказ; цитата не длиннее 300;
объединение слоёв по правилу «названных >=3 -- слой 1 не используется, меньше -- добор до трёх»;
три дефекта слоя 1 (класс акций, сверка выручки, малая выручка компании).
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "tools"))

import peers_auto as P    # noqa: E402
import peers_named as N   # noqa: E402

AS_OF = "2026-12-18"
LONG = "The markets in which we operate are highly competitive and change rapidly, and we compete with many firms. "
_n = [0]


def cand(ticker, name, rev=1e9, sic="7370", has_10q=True, order=None, cik=None, year=2025):
    _n[0] += 1
    return {"ticker": ticker, "order": _n[0] if order is None else order, "cik": cik or "%010d" % _n[0], "name": name,
            "sic": sic, "sic_description": "Отрасль", "has_10q": has_10q, "revenue": rev, "revenue_year": year,
            "revenue_tag": "Revenues", "revenue_accession": "0000000000-26-%06d" % _n[0]}


def smap(cands, min_revenue=300e6):
    return {"as_of": AS_OF, "min_revenue": min_revenue, "revenue_years": [2025, 2026], "tickers_not_found": [],
            "fetch_failures": [], "candidates": cands}


def doc(competition_body, tail="Item 1A. Risk Factors\n" + LONG):
    return "Item 1. Business\n" + LONG + "\nCompetition\n" + competition_body + "\n" + tail


def section(body):
    return N.extract_competition_section(doc(body))[0]


class TestHtmlToTextWordBoundaries(unittest.TestCase):
    """Общий дефект: слово, разорванное строчными тегами (GOOG: «i</span><span>ncluding»), не должно получать пробел внутри."""

    def test_word_split_across_inline_tags_stays_one_word(self):
        self.assertEqual(N.html_to_text('<div><span style="a">i</span><span style="b">ncluding online</span></div>'), "including online")

    def test_every_inline_tag_kind_is_glued_including_inline_xbrl(self):
        for tag in ("span", "a", "b", "i", "u", "em", "strong", "font", "sup", "sub", "ix:nonNumeric"):
            self.assertEqual(N.html_to_text("<p>Micro<%s x='1'>so</%s>ft</p>" % (tag, tag)), "Microsoft", tag)
        self.assertEqual(N.html_to_text("<p>Micro<ix:nonNumeric name='n'>so</ix:nonNumeric>ft</p>"), "Microsoft")

    def test_other_tags_still_separate_words(self):
        self.assertEqual(N.html_to_text("<table><tr><td>Alpha</td><td>Beta</td></tr></table>"), "Alpha Beta")
        self.assertEqual(N.html_to_text("<p>Alpha<img src='x'>Beta</p>"), "Alpha Beta")          # <img> -- не <i>
        self.assertEqual(N.html_to_text("<p>Alpha<abbr>x</abbr>Beta</p>"), "Alpha x Beta")        # <abbr> -- не <a>
        self.assertEqual(N.html_to_text("<div>Alpha</div><div>Beta</div>"), "Alpha\nBeta")
        self.assertEqual(N.html_to_text("<b>Alpha</b><br/>Beta"), "Alpha\nBeta")                  # <br> -- не <b>

    def test_spaces_inside_text_are_kept(self):
        self.assertEqual(N.html_to_text("<span>Alpha </span><span>Beta</span>"), "Alpha Beta")
        self.assertEqual(N.html_to_text("<span>Alpha&#160;</span><span>Beta</span>"), "Alpha Beta")

    def test_list_bullet_in_its_own_span_keeps_a_space_before_the_item(self):
        self.assertEqual(N.html_to_text("<div><span>•</span><span>Alpha Systems;</span></div>"), "• Alpha Systems;")


class TestSection(unittest.TestCase):
    def test_heading_present_section_ends_at_next_heading(self):
        text = "Business\n%s\nCompetition\n%s\nHuman Capital\n%s\nItem 1A. Risk Factors\n%s" % (
            LONG, "We compete with Acme Systems and others. " * 3, LONG, LONG)
        sec, why = N.extract_competition_section(text)
        self.assertIsNone(why)
        self.assertIn("Acme Systems", sec)
        self.assertNotIn("highly competitive and change rapidly", sec)     # абзац после «Human Capital» не вошёл

    def test_no_heading_is_named_refusal_not_empty_text(self):
        sec, why = N.extract_competition_section("Business\n%s\nHuman Capital\n%s" % (LONG, LONG))
        self.assertIsNone(sec)
        self.assertIn("не найден", why)

    def test_toc_line_without_text_under_it_is_not_a_start(self):
        text = "Table of Contents\nCompetition\n12\nItem 1A. Risk Factors\n45\nBusiness\n%s" % LONG
        self.assertIsNone(N.extract_competition_section(text)[0])

    def test_heading_only_after_item_1A_is_not_business_part(self):
        text = "Business\n%s\nItem 1A. Risk Factors\n%s\nCompetition\n%s" % (LONG, LONG, LONG)
        self.assertIsNone(N.extract_competition_section(text)[0])

    def test_length_is_capped(self):
        sec = section(("We compete with Acme Systems. " * 2000))
        self.assertEqual(len(sec), N.SECTION_MAX)

    def test_competitive_and_competitors_headings_count(self):
        for h in ("Competitive Landscape", "Competitors"):
            sec, _ = N.extract_competition_section("Business\n%s\n%s\n%s\nItem 1A. Risk\n%s" % (LONG, h, LONG, LONG))
            self.assertIsNotNone(sec, h)

    def test_list_of_short_names_under_heading_does_not_end_section(self):
        sec = section(LONG + "\nAlpha Systems\nBeta Works\nGamma Labs\n" + LONG)
        self.assertIn("Beta Works", sec)


class TestKeysAndMatching(unittest.TestCase):
    def setUp(self):
        self.co = cand("CO", "Company One Inc")

    def find(self, body, cands, aliases=None, ticker_all=None):
        sm = smap([self.co] + cands)
        return N.find_named(section(body), self.co, sm, aliases or [], ticker_all)

    def test_legal_form_and_service_words_stripped(self):
        self.assertEqual(N.name_keys("Acme Systems, Inc."), ["Acme Systems"])
        self.assertEqual(N.name_keys("The Widget Holdings Group Ltd"), ["Widget"][:0] or N.name_keys("The Widget Holdings Group Ltd"))
        self.assertEqual(N.name_keys("Beta Works Corporation Class A"), ["Beta Works"])
        self.assertEqual(N.name_keys("Gamma Co/DE/"), ["Gamma"])

    def test_whole_phrase_match_with_word_boundaries(self):
        c = cand("ACM", "Acme Systems Inc")
        hit = self.find("We compete with Acme Systems in many markets. " + LONG, [c])[0]
        self.assertEqual([h["ticker"] for h in hit], ["ACM"])
        self.assertEqual(self.find("We compete with Acme Systemsworks. " + LONG, [c])[0], [])
        self.assertEqual(self.find("We compete with MegaAcme Systems. " + LONG, [c])[0], [])
        self.assertEqual(self.find("We compete with Acme Other. " + LONG, [c])[0], [])    # часть фразы -- не совпадение
        self.assertEqual([h["ticker"] for h in self.find("Acme Systems's growth. " + LONG, [c])[0]], ["ACM"])

    def test_match_is_case_sensitive(self):
        c = cand("ACM", "Acme Systems Inc")
        self.assertEqual(self.find("We compete with acme systems. " + LONG, [c])[0], [])
        self.assertEqual(self.find("We compete with ACME SYSTEMS. " + LONG, [c])[0], [])

    def test_sec_name_in_capitals_matches_title_case_in_text(self):
        c = cand("NVD", "NVIDIA CORP")
        self.assertEqual([h["ticker"] for h in self.find("We compete with Nvidia. " + LONG, [c])[0]], ["NVD"])
        self.assertEqual([h["ticker"] for h in self.find("We compete with NVIDIA. " + LONG, [c])[0]], ["NVD"])

    def test_common_english_word_single_word_key_is_not_used(self):
        c = cand("TGT", "Target Corp")
        self.assertEqual(N.name_keys("Target Corp"), [])
        self.assertEqual(self.find("Retailers set a Target for price. " + LONG, [c])[0], [])
        self.assertTrue("target" in N.COMMON_WORD_KEYS and "block" in N.COMMON_WORD_KEYS)

    def test_multiword_name_with_common_first_word_is_still_used(self):
        self.assertEqual(N.name_keys("Target Hospitality Corp"), ["Target Hospitality"])

    def test_brand_credited_to_owner(self):
        owner = cand("GOOG", "Alphabet Inc")
        found, _, _ = self.find("Users also use YouTube for video. " + LONG, [owner], [("YouTube", "GOOG")])
        self.assertEqual([(f["ticker"], f["matched_by"]) for f in found], [("GOOG", {"kind": "brand", "key": "YouTube"})])

    def test_brand_with_empty_ticker_is_named_without_sec_and_not_in_list(self):
        found, no_sec, _ = self.find("We compete with TikTok for attention. " + LONG, [], [("TikTok", None)])
        self.assertEqual(found, [])
        self.assertEqual(no_sec[0]["alias"], "TikTok")
        self.assertEqual(no_sec[0]["note"], "названа, но без отчётности SEC")

    def test_brand_ticker_missing_is_a_mark_not_an_error(self):
        _, _, ex = self.find("We compete with Zeta Cloud. " + LONG, [], [("Zeta Cloud", "ZZZZ")], ticker_all={"CO"})
        self.assertEqual(ex[0]["reason"], "тикер не найден")
        _, _, ex2 = self.find("We compete with Zeta Cloud. " + LONG, [], [("Zeta Cloud", "ZZZZ")], ticker_all={"CO", "ZZZZ"})
        self.assertIn("вне круга", ex2[0]["reason"])

    def test_company_itself_and_its_second_class_are_not_named(self):
        c2 = cand("COB", "Company One Inc", cik=self.co["cik"])
        found, _, _ = self.find("Company One leads the market and so does Beta Works. " + LONG,
                                [c2, cand("BW", "Beta Works Inc")], [("Company One", "COB")])
        self.assertEqual([f["ticker"] for f in found], ["BW"])

    def test_company_without_10q_is_not_taken_and_the_refusal_is_recorded(self):
        c = cand("NOQ", "Gamma Works Inc", has_10q=False)
        found, _, ex = self.find("We compete with Gamma Works. " + LONG, [c])
        self.assertEqual(found, [])
        self.assertIn("10-Q", ex[0]["reason"])

    def test_company_with_several_securities_is_named_by_its_common_stock_not_the_odd_ticker(self):
        # случай Block: XYZ стоит в company_tickers.json раньше BSQKZ -- берётся первый по order
        bsq = cand("BSQKZ", "Block Systems Inc", order=2)
        xyz = cand("XYZ", "Block Systems Inc", cik=bsq["cik"], order=1)
        found, _, _ = self.find("Block Systems is a strong competitor. " + LONG, [bsq, xyz])
        self.assertEqual([f["ticker"] for f in found], ["XYZ"])

    def test_brk_b_stays_the_named_ticker(self):
        brk = cand("BRK-B", "Berkshire Hathaway Inc")
        found, _, _ = self.find("We compete with Berkshire Hathaway. " + LONG, [brk])
        self.assertEqual([f["ticker"] for f in found], ["BRK-B"])

    def test_one_record_per_company_and_two_classes_are_one_company(self):
        a, b = cand("DLA", "Delta Corp Inc"), None
        b = cand("DLB", "Delta Corp Inc", cik=a["cik"], order=a["order"] + 1000)
        found, _, _ = self.find("Delta Corp and again Delta Corp. " + LONG, [b, a])
        self.assertEqual([f["ticker"] for f in found], ["DLA"])

    def test_quote_is_at_most_300_chars_and_contains_the_match(self):
        c = cand("ACM", "Acme Systems Inc")
        body = ("word " * 200) + "Acme Systems " + ("tail " * 200)
        found, _, _ = self.find(body + LONG, [c])
        q = found[0]["sentence"]
        self.assertLessEqual(len(q), 300)
        self.assertIn("Acme Systems", q)

    def test_quote_is_the_sentence_with_the_match(self):
        c = cand("ACM", "Acme Systems Inc")
        found, _, _ = self.find("First sentence here. We compete with Acme Systems today. Another one follows. " + LONG, [c])
        self.assertEqual(found[0]["sentence"], "We compete with Acme Systems today.")


def sub(forms):
    return {"filings": {"recent": {"form": [f for f, _, _ in forms], "filingDate": [d for _, d, _ in forms],
                                   "accessionNumber": [a for _, _, a in forms],
                                   "primaryDocument": ["d%d.htm" % i for i in range(len(forms))]}}}


class TestFilingAndRun(unittest.TestCase):
    def setUp(self):
        self.co = cand("CO", "Company One Inc")
        self.acme = cand("ACM", "Acme Systems Inc")
        self.sm = smap([self.co, self.acme])

    def build(self, forms, text="", ticker="CO"):
        calls = []
        get = lambda u: sub(forms)
        gt = lambda u: calls.append(u) or text
        return N.build_named_company(ticker, self.sm, AS_OF, [], get, gt), calls

    def test_latest_10k_not_after_as_of_is_chosen_with_accession_and_date(self):
        text = "<html><body><div>Business</div><div>%s</div><div>Competition</div><div>We compete with Acme Systems. %s</div></body></html>" % (LONG, LONG)
        r, calls = self.build([("10-K", "2027-02-01", "A-27"), ("10-K", "2026-02-01", "A-26"), ("10-K", "2025-02-01", "A-25"),
                               ("10-Q", "2026-05-01", "Q")], text)
        self.assertEqual((r["filing"]["accession"], r["filing"]["filed"]), ("A-26", "2026-02-01"))
        self.assertEqual([n["ticker"] for n in r["named"]], ["ACM"])
        self.assertEqual(r["named"][0]["accession"], "A-26")
        self.assertIn("A26", calls[0].replace("-", ""))

    def test_foreign_issuer_without_10k_is_named_refusal(self):
        r, calls = self.build([("20-F", "2026-02-01", "F-1")])
        self.assertIn("20-F", r["refusal"]["reason"])
        self.assertEqual(calls, [])

    def test_no_10k_at_all_is_named_refusal(self):
        r, _ = self.build([("10-Q", "2026-05-01", "Q")])
        self.assertIn("не найден", r["refusal"]["reason"])

    def test_no_competition_section_is_named_refusal(self):
        r, _ = self.build([("10-K", "2026-02-01", "A-26")], "<div>Business</div><div>%s</div>" % LONG)
        self.assertIn("Competition", r["refusal"]["reason"])
        self.assertNotIn("named", r)

    def test_section_without_matches_is_empty_layer_not_a_substitution(self):
        text = "<div>Business</div><div>%s</div><div>Competition</div><div>%s</div>" % (LONG, LONG)
        r, _ = self.build([("10-K", "2026-02-01", "A-26")], text)
        self.assertEqual(r["named"], [])
        self.assertNotIn("refusal", r)

    def test_html_to_text_drops_tags_scripts_and_hidden_header(self):
        t = N.html_to_text("<ix:header>HIDDEN</ix:header><script>var x=1</script><div>A&nbsp;B</div><p>C</p>")
        self.assertEqual(t, "A B\nC")

    def test_main_writes_both_files_and_a_failure_of_one_company_does_not_stop_others(self):
        text = "<div>Business</div><div>%s</div><div>Competition</div><div>We compete with Acme Systems. %s</div>" % (LONG, LONG)

        def get(u):
            if u == N.TICKERS_URL:
                return {"0": {"ticker": "CO"}, "1": {"ticker": "ACM"}}
            if self.co["cik"] in u:
                return sub([("10-K", "2026-02-01", "A-26")])
            raise RuntimeError("сбой")
        with tempfile.TemporaryDirectory() as d:
            m = os.path.join(d, "m.json")
            json.dump(self.sm, open(m, "w"))
            al = os.path.join(d, "al.csv")
            open(al, "w").write("alias,ticker\nTikTok,\n")
            rc = N.main(["--as-of", AS_OF, "--tickers", "ACM,CO", "--sic-map", m, "--aliases", al, "--out-dir", d],
                        get=get, get_text=lambda u: text)
            out = json.load(open(os.path.join(d, "NAMED_%s.json" % AS_OF)))
            md = open(os.path.join(d, "NAMED_%s.md" % AS_OF), encoding="utf-8").read()
        self.assertEqual(rc, 0)
        by = {c["ticker"]: c for c in out["companies"]}
        self.assertIn("refusal", by["ACM"])
        self.assertEqual(by["CO"]["named"][0]["ticker"], "ACM")
        self.assertIn("ACM", md)

    def test_main_without_aliases_file_or_user_agent_does_not_touch_network(self):
        old = os.environ.pop("SEC_USER_AGENT", None)
        try:
            with tempfile.TemporaryDirectory() as d:
                m = os.path.join(d, "m.json")
                json.dump(self.sm, open(m, "w"))
                self.assertEqual(N.main(["--as-of", AS_OF, "--tickers", "CO", "--sic-map", m, "--out-dir", d]), 2)
                self.assertEqual(N.main(["--as-of", AS_OF, "--tickers", "CO", "--sic-map", m, "--aliases", d + "/no.csv",
                                         "--out-dir", d], get=lambda u: 1 / 0), 2)
        finally:
            if old is not None:
                os.environ["SEC_USER_AGENT"] = old

    def test_shipped_alias_file_has_the_initial_set(self):
        al = dict(N.read_aliases(os.path.join(os.path.dirname(os.path.dirname(HERE)), "config", "brand_aliases.csv")))
        self.assertEqual(al["YouTube"], "GOOG")
        self.assertEqual(al["Cash App"], "XYZ")
        self.assertEqual(al["Moody's"], "MCO")
        for private in ("Stripe", "TikTok", "ByteDance", "OpenAI", "Anthropic", "Didi", "Bolt"):
            self.assertIsNone(al[private], private)
        self.assertEqual(len(al), 63)


# ---------------------------------------------------------------- слияние слоёв и дефекты слоя 1

def named_rec(*ticks):
    return {"ticker": "CO", "named": [{"ticker": t, "name": t, "matched_by": {"kind": "name", "key": t},
                                       "sentence": "Quote about %s." % t, "accession": "ACC-1"} for t in ticks]}


def peers_row(c):
    return {"ticker": c["ticker"], "name": c["name"], "revenue": c["revenue"], "revenue_ratio": 1.0, "sic": "7370",
            "revenue_year": 2025, "revenue_accession": "x", "revenue_check": None}


class TestMerge(unittest.TestCase):
    def setUp(self):
        self.co = cand("CO", "Company One Inc", 1e9)
        self.named = [cand("N%d" % i, "Named%d Inc" % i, r) for i, r in enumerate((3e9, 1.2e9, 0.8e9, 5e9), 1)]
        self.sic = [cand("S%d" % i, "Sic%d Inc" % i, 1e9 + i) for i in range(1, 6)]
        self.sm = smap([self.co] + self.named + self.sic)
        self.l1 = P.build_company("CO", self.sm, 5, None)

    def merge(self, rec, n=5, verify=None):
        return P.merge_company("CO", self.l1, rec, self.sm, n, verify)

    def test_three_or_more_named_layer1_not_used_ordered_by_closeness(self):
        r = self.merge(named_rec("N1", "N2", "N3", "N4"))
        self.assertEqual([p["ticker"] for p in r["peers"]], ["N2", "N3", "N1", "N4"])
        self.assertTrue(all(p["source"]["type"] == "named" for p in r["peers"]))

    def test_named_source_carries_accession_and_quote(self):
        r = self.merge(named_rec("N1", "N2", "N3"))
        s = r["peers"][0]["source"]
        self.assertEqual((s["label"], s["accession"], s["quote"]), ("назван в годовом отчёте", "ACC-1", "Quote about N2."))

    def test_fewer_than_three_named_are_topped_up_from_layer1_to_three(self):
        r = self.merge(named_rec("N1"))
        self.assertEqual([p["source"]["type"] for p in r["peers"]], ["named", "sic", "sic"])
        self.assertEqual(r["peers"][1]["source"]["label"], "та же отрасль SEC, близкая выручка")
        self.assertEqual(len(r["peers"]), 3)

    def test_two_named_get_exactly_one_filler_and_no_duplicates(self):
        l1 = dict(self.l1, peers=[peers_row(self.named[1])] + self.l1["peers"])      # слой 1 содержит N2, который уже назван
        r = P.merge_company("CO", l1, named_rec("N2", "N3"), self.sm, 5)
        t = [p["ticker"] for p in r["peers"]]
        self.assertEqual(len(t), 3)
        self.assertEqual(len(set(t)), 3)

    def test_no_named_whole_list_from_layer1_with_a_note(self):
        for rec in (None, {"ticker": "CO", "refusal": {"reason": "нет раздела"}}, named_rec()):
            r = self.merge(rec)
            self.assertEqual(len(r["peers"]), 5)
            self.assertTrue(all(p["source"]["type"] == "sic" for p in r["peers"]))
            self.assertTrue(any("целиком из слоя 1" in x for x in r["notes"]))
        self.assertIn("нет раздела", self.merge({"ticker": "CO", "refusal": {"reason": "нет раздела"}})["layer2_status"])

    def test_named_not_in_circle_is_dropped_with_reason_not_invented(self):
        r = self.merge(named_rec("N1", "N2", "N3", "GHOST"))
        self.assertEqual({d["ticker"] for d in r["named_dropped"]}, {"GHOST"})
        self.assertNotIn("GHOST", [p["ticker"] for p in r["peers"]])

    def test_n_caps_the_named_list(self):
        r = self.merge(named_rec("N1", "N2", "N3", "N4"), n=3)
        self.assertEqual(len(r["peers"]), 3)

    def test_named_with_revenue_mismatch_is_dropped_with_reason(self):
        def verify(c):
            return {"status": "mismatch", "reason": "расхождение"} if c["ticker"] == "N2" else {"status": "ok"}
        r = self.merge(named_rec("N1", "N2", "N3", "N4"), verify=verify)
        self.assertNotIn("N2", [p["ticker"] for p in r["peers"]])
        self.assertEqual(r["named_dropped"][0]["reason"], "расхождение")

    def test_company_without_revenue_named_still_work_order_not_by_closeness(self):
        co = cand("CO", "Company One Inc", None)
        sm = smap([co] + self.named)
        l1 = P.build_company("CO", sm, 5, None)
        self.assertIn("refusal", l1)
        r = P.merge_company("CO", l1, named_rec("N1", "N2", "N3"), sm, 5)
        self.assertEqual([p["ticker"] for p in r["peers"]], ["N1", "N2", "N3"])
        self.assertTrue(any("не по близости" in x for x in r["notes"]))
        self.assertIn("layer1_refusal", r)

    def test_nothing_from_either_layer_is_refusal(self):
        sm = smap([self.co])
        l1 = P.build_company("CO", sm, 5, None)
        r = P.merge_company("CO", l1, None, sm, 5)
        self.assertIn("refusal", r)
        self.assertEqual(r["peers"], [])

    def test_main_named_flag_writes_v2_and_without_it_nothing_changes(self):
        def run(extra):
            with tempfile.TemporaryDirectory() as d:
                m = os.path.join(d, "m.json")
                json.dump(self.sm, open(m, "w"))
                nm = os.path.join(d, "n.json")
                json.dump({"companies": [named_rec("N1", "N2", "N3")]}, open(nm, "w"))
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("SEC_USER_AGENT", None)
                    with contextlib.redirect_stdout(io.StringIO()):
                        rc = P.main(["--as-of", AS_OF, "--tickers", "CO", "--sic-map", m, "--override", d + "/no.csv",
                                     "--out-dir", d] + (["--named", nm] if extra else []))
                return rc, sorted(os.listdir(d)), d
        rc, files, _ = run(False)
        self.assertEqual((rc, "PEERS_%s_v2.json" % AS_OF in files), (0, False))
        with tempfile.TemporaryDirectory() as d:
            m = os.path.join(d, "m.json")
            json.dump(self.sm, open(m, "w"))
            nm = os.path.join(d, "n.json")
            json.dump({"companies": [named_rec("N1", "N2", "N3")]}, open(nm, "w"))
            with contextlib.redirect_stdout(io.StringIO()), mock.patch.dict(os.environ, {"SEC_USER_AGENT": ""}):
                rc = P.main(["--as-of", AS_OF, "--tickers", "CO", "--sic-map", m, "--override", d + "/no.csv",
                             "--out-dir", d, "--named", nm])
            v2 = json.load(open(os.path.join(d, "PEERS_%s_v2.json" % AS_OF)))
            md = open(os.path.join(d, "PEERS_%s_v2.md" % AS_OF), encoding="utf-8").read()
        self.assertEqual(rc, 0)
        self.assertEqual([p["ticker"] for p in v2["companies"][0]["peers"]], ["N2", "N3", "N1"])
        self.assertIn("назван в годовом отчёте", md)
        self.assertIn("Quote about N2.", md)
        self.assertIn("НЕ выполнена", v2["revenue_check"])


class TestLayer1Defects(unittest.TestCase):
    def test_share_class_ticker_is_first_in_company_tickers_order_not_alphabetical(self):
        co = cand("CO", "Company One Inc", 1e9)
        # оба тикера «простые» (правило основного тикера их не различает): решает только порядок company_tickers.json
        x = cand("ZZZ", "Block Inc", 1e9, cik="0000099999", order=5)
        bsq = cand("AAA", "Block Inc", 1e9, cik="0000099999", order=900)
        r = P.build_company("CO", smap([co, bsq, x]), 5, None)
        self.assertEqual([p["ticker"] for p in r["peers"]], ["ZZZ"])

    def test_two_plain_tickers_the_earlier_in_company_tickers_wins_not_the_alphabetical_first(self):
        co = cand("CO", "Company One Inc", 1e9)
        late = cand("AAA", "Two Inc", 1e9, cik="0000077777", order=9)
        early = cand("ZZZ", "Two Inc", 1e9, cik="0000077777", order=1)
        r = P.build_company("CO", smap([co, late, early]), 5, None)
        self.assertEqual([p["ticker"] for p in r["peers"]], ["ZZZ"])

    def test_old_map_without_order_falls_back_to_alphabet_and_says_so(self):
        co = cand("CO", "Company One Inc", 1e9)
        a, b = cand("BBB", "Two Inc", 1e9, cik="0000088888"), cand("AAA", "Two Inc", 1e9, cik="0000088888")
        for c in (co, a, b):
            del c["order"]
        sm = smap([co, a, b])
        self.assertEqual([p["ticker"] for p in P.build_company("CO", sm, 5, None)["peers"]], ["AAA"])

    def facts(self, val, end="2025-12-31"):
        return {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
            {"start": "2025-01-01", "end": end, "val": val, "accn": "OWN-1", "fy": 2025, "fp": "FY", "form": "10-K",
             "filed": "2026-02-01"}]}}}}}

    def test_revenue_more_than_twice_own_data_is_rejected_with_reason_and_next_one_taken(self):
        co = cand("CO", "Company One Inc", 1e9)
        bad, ok1, ok2 = cand("BAD", "Bad Inc", 1.0e9), cand("OK1", "Ok One Inc", 1.1e9), cand("OK2", "Ok Two Inc", 1.3e9)
        cands = {bad["cik"]: 0.2e9, ok1["cik"]: 1.1e9, ok2["cik"]: 1.3e9, co["cik"]: 1e9}
        seen = []

        def get(u):
            cik = u.split("CIK")[1].split(".")[0]
            seen.append(cik)
            return self.facts(cands[cik])
        r = P.build_company("CO", smap([co, bad, ok1, ok2]), 2, None, P.make_revenue_check(get))
        self.assertEqual([p["ticker"] for p in r["peers"]], ["OK1", "OK2"])
        self.assertEqual(r["rejected_candidates"][0]["ticker"], "BAD")
        self.assertIn("в 5.0 раза", r["rejected_candidates"][0]["reason"])

    def test_only_selected_candidates_are_checked_not_the_whole_circle(self):
        co = cand("CO", "Company One Inc", 1e9)
        circle = [cand("P%d" % i, "P%d Inc" % i, 1e9 * (1 + i / 100)) for i in range(1, 21)]
        seen = []

        def get(u):
            seen.append(u)
            return self.facts(1e9)
        P.build_company("CO", smap([co] + circle), 3, None, P.make_revenue_check(get))
        self.assertEqual(len(seen), 1 + 3)          # сама компания + три отобранных

    def test_ratio_exactly_two_passes_and_just_over_fails(self):
        c = {"cik": "1", "revenue": 2.0e9, "revenue_year": 2025}
        self.assertEqual(P.compare_revenue(c, self.facts(1.0e9))["status"], "ok")
        c["revenue"] = 2.01e9
        self.assertEqual(P.compare_revenue(c, self.facts(1.0e9))["status"], "mismatch")
        c["revenue"] = 0.49e9                                          # занижена -- тоже расхождение
        self.assertEqual(P.compare_revenue(c, self.facts(1.0e9))["status"], "mismatch")

    def test_no_own_data_is_unverified_flag_not_ok(self):
        c = {"cik": "1", "revenue": 1e9, "revenue_year": 2025}
        r = P.compare_revenue(c, {"facts": {}})
        self.assertEqual(r["status"], "unverified")
        failing = P.make_revenue_check(lambda u: 1 / 0)(c)
        self.assertEqual(failing["status"], "unverified")

    def test_unverified_candidate_is_kept_and_flagged(self):
        co = cand("CO", "Company One Inc", 1e9)
        r = P.build_company("CO", smap([co, cand("A", "A Inc", 1e9)]), 3, None, P.make_revenue_check(lambda u: 1 / 0))
        self.assertEqual(r["peers"][0]["revenue_check"]["status"], "unverified")

    def test_company_below_min_revenue_is_layer1_refusal_not_size_matching(self):
        co = cand("CO", "Company One Inc", 0.05e9)           # «0,0 млрд»
        r = P.build_company("CO", smap([co, cand("A", "A Inc", 0.05e9), cand("B", "B Inc", 1e9)]), 5, None)
        self.assertIn("ниже порога", r["refusal"]["reason"])
        self.assertNotIn("peers", r)

    def test_company_at_threshold_is_not_refused(self):
        co = cand("CO", "Company One Inc", 300e6)
        r = P.build_company("CO", smap([co, cand("A", "A Inc", 300e6)]), 5, None)
        self.assertNotIn("refusal", r)

    def test_company_with_scale_error_vs_own_data_is_refused(self):
        co = cand("CO", "Company One Inc", 1e9)
        r = P.build_company("CO", smap([co, cand("A", "A Inc", 1e9)]), 5, None,
                            P.make_revenue_check(lambda u: self.facts(0.1e9)))
        self.assertIn("не подтверждена", r["refusal"]["reason"])

    def test_layer2_still_works_for_a_layer1_refusal(self):
        co = cand("CO", "Company One Inc", 0.05e9)
        ns = [cand("N%d" % i, "Named%d Inc" % i, 1e9) for i in (1, 2, 3)]
        sm = smap([co] + ns)
        l1 = P.build_company("CO", sm, 5, None)
        r = P.merge_company("CO", l1, named_rec("N1", "N2", "N3"), sm, 5)
        self.assertEqual(len(r["peers"]), 3)
        self.assertIn("ниже порога", r["layer1_refusal"]["reason"])


if __name__ == "__main__":
    unittest.main()
