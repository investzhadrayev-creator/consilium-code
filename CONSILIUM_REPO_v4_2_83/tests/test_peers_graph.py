"""tools/peers_graph.py (слой 3) + порядок объединения --graph и два дефекта слоя 1 в tools/peers_auto.py -- БЕЗ сети, на синтетических текстах.

Пины проверяют СВОЙСТВА: какие рёбра попали в граф и почему; чего нет -- именованный отказ; порядок групп, диапазон выручки,
добор из слоя 1, источник и цитата у каждого конкурента; основной тикер; проверка правдоподобия выручки.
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
import peers_graph as G   # noqa: E402

AS_OF = "2026-12-18"
_n = [100]


def cand(ticker, name, rev=2e9, sic="7370", has_10q=True, order=None, cik=None, year=2025):
    _n[0] += 1
    return {"ticker": ticker, "order": _n[0] if order is None else order, "cik": cik or "%010d" % _n[0], "name": name,
            "sic": sic, "sic_description": "Отрасль", "has_10q": has_10q, "revenue": rev, "revenue_year": year,
            "revenue_tag": "Revenues", "revenue_accession": "0000000000-26-%06d" % _n[0]}


def smap(cands, min_revenue=300e6):
    return {"as_of": AS_OF, "min_revenue": min_revenue, "revenue_years": [2025, 2026], "tickers_not_found": [],
            "fetch_failures": [], "candidates": cands}


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _load(path):
    return json.loads(_read(path))


def report(*sentences):
    """Годовой отчёт: каждое предложение -- отдельный абзац (так же html_to_text режет строки)."""
    return "<html><body>" + "".join("<p>%s</p>" % s for s in sentences) + "</body></html>"


class World:
    """Синтетический SEC: карточки эмитентов и тексты отчётов по accession."""

    def __init__(self, cands, texts, no_10k=(), boom=()):
        self.cands, self.texts, self.no_10k, self.boom = cands, texts, set(no_10k), set(boom)
        self.by_cik = {c["cik"]: c for c in cands}
        self.text_calls = []

    def acc(self, c):
        return "0000%s-26-000001" % c["cik"][-6:]

    def get(self, url):
        cik = url.rsplit("CIK", 1)[1].split(".")[0]
        c = self.by_cik[cik]
        if c["ticker"] in self.boom:
            raise RuntimeError("HTTP 500")
        forms = ["10-Q"] if c["ticker"] in self.no_10k else ["10-K", "10-Q"]
        return {"filings": {"recent": {"form": forms, "filingDate": ["2026-02-01", "2026-05-01"][:len(forms)],
                                       "accessionNumber": [self.acc(c), "x"][:len(forms)], "primaryDocument": ["a.htm", "b.htm"][:len(forms)]}}}

    def get_text(self, url):
        self.text_calls.append(url)
        for c in self.cands:
            if self.acc(c).replace("-", "") in url:
                if c["ticker"] in self.boom:
                    raise RuntimeError("HTTP 500")
                return self.texts.get(c["ticker"], "")
        raise AssertionError(url)


def run_graph(cands, texts, aliases=(), watchlist=(), min_rev=1e9, docs=3, **kw):
    w = World(cands, texts, **kw)
    sm = smap(cands)
    corpus, why, pre = G.build_corpus(sm, list(watchlist), min_rev)
    g = G.build_graph(sm, AS_OF, corpus, why, list(aliases), w.get, w.get_text, docs)
    g["failures"] = pre + g["failures"]
    return g, w


def edge(g, a, b):
    return next((e for e in g["edges"] if e["from"] == a and e["to"] == b), None)


class TestSentences(unittest.TestCase):
    def test_only_sentences_with_compet_root_are_taken_any_case(self):
        t = "We compete with Acme. Acme is a nice firm. COMPETITORS include Beta. Competition is intense. Competitive pressure. Incompetent."
        got = G.competition_sentences(t)
        self.assertEqual(len(got), 4)                       # compete, COMPETITORS, Competition, Competitive; incompetent/без корня -- нет
        self.assertNotIn("Acme is a nice firm.", got)

    def test_company_named_outside_a_competition_sentence_gives_no_edge(self):
        a, b = cand("AAA", "Alpha Systems"), cand("BBB", "Beta Dynamics")
        g, _ = run_graph([a, b], {"AAA": report("We buy servers from Beta Dynamics.", "We face intense competition in all markets.")})
        self.assertIsNone(edge(g, "AAA", "BBB"))

    def test_company_named_in_competition_sentence_anywhere_in_the_report_gives_edge(self):
        a, b = cand("AAA", "Alpha Systems"), cand("BBB", "Beta Dynamics")
        g, _ = run_graph([a, b], {"AAA": report("Item 1A. Risk Factors", "We compete with Beta Dynamics in cloud services.")})
        e = edge(g, "AAA", "BBB")
        self.assertTrue(e and e["sentences"] == 1 and "Beta Dynamics" in e["quote"])

    def test_abbreviation_inc_does_not_cut_the_sentence(self):
        a, b = cand("AAA", "Alpha Systems"), cand("BBB", "Beta Dynamics")
        c = cand("CCC", "Gamma Works")
        g, _ = run_graph([a, b, c], {"AAA": report("Companies such as Beta Dynamics Inc. Gamma Works Corp. and others are firms we compete with.")})
        self.assertIsNotNone(edge(g, "AAA", "BBB"))
        self.assertIsNotNone(edge(g, "AAA", "CCC"))


class TestEdges(unittest.TestCase):
    def test_edge_carries_accession_quote_and_sentence_count(self):
        a, b = cand("AAA", "Alpha Systems"), cand("BBB", "Beta Dynamics")
        g, w = run_graph([a, b], {"AAA": report("We compete with Beta Dynamics.", "Beta Dynamics is our main competitor.", "Other text.")})
        e = edge(g, "AAA", "BBB")
        self.assertEqual((e["sentences"], e["accession"]), (2, w.acc(a)))

    def test_quote_is_at_most_300_chars_and_contains_the_match(self):
        a, b = cand("AAA", "Alpha Systems"), cand("BBB", "Beta Dynamics")
        long = "We compete " + "with many large and small firms across the world " * 20 + "including Beta Dynamics " + "and others " * 30 + "."
        g, _ = run_graph([a, b], {"AAA": report(long)})
        q = edge(g, "AAA", "BBB")["quote"]
        self.assertTrue(len(q) <= 300 and "Beta Dynamics" in q, len(q))

    def test_company_itself_and_its_second_class_are_not_named(self):
        a = cand("AAA", "Alpha Systems", cik="0000000555", order=1)
        a2 = cand("AAAB", "Alpha Systems", cik="0000000555", order=2)
        b = cand("BBB", "Beta Dynamics")
        g, _ = run_graph([a, a2, b], {"AAA": report("Alpha Systems competes with Alpha Systems Class B and Beta Dynamics.")})
        self.assertEqual({(e["from"], e["to"]) for e in g["edges"]}, {("AAA", "BBB")})

    def test_match_is_case_sensitive_whole_phrase(self):
        a, b = cand("AAA", "Alpha Systems"), cand("BBB", "Beta Dynamics")
        g, _ = run_graph([a, b], {"AAA": report("We compete with beta dynamics and Beta Dynamicsx.")})
        self.assertEqual(g["edges"], [])

    def test_one_company_failing_does_not_stop_the_corpus_and_is_recorded(self):
        a, b, c = cand("AAA", "Alpha Systems"), cand("BBB", "Beta Dynamics"), cand("CCC", "Gamma Works")
        g, _ = run_graph([a, b, c], {"BBB": report("We compete with Gamma Works."), "AAA": report("We compete with Gamma Works.")},
                         boom={"CCC"})
        self.assertIsNotNone(edge(g, "BBB", "CCC"))
        self.assertEqual([f["ticker"] for f in g["failures"]], ["CCC"])
        self.assertIn("HTTP 500", g["failures"][0]["reason"])
        self.assertEqual(g["reports_read"], 2)

    def test_unexpected_error_inside_one_company_is_a_named_failure_and_corpus_goes_on(self):
        a, b, c = cand("AAA", "Alpha Systems"), cand("BBB", "Beta Dynamics"), cand("CCC", "Gamma Works")
        g, _ = run_graph([a, b, c], {"AAA": 12345, "BBB": report("We compete with Gamma Works."), "CCC": report("x")})
        self.assertEqual([f["ticker"] for f in g["failures"]], ["AAA"])
        self.assertIn("внутренняя ошибка", g["failures"][0]["reason"])
        self.assertIsNotNone(edge(g, "BBB", "CCC"))

    def test_company_without_10k_empty_text_are_named_failures_not_zero_edges(self):
        a, b, c = cand("AAA", "Alpha Systems"), cand("BBB", "Beta Dynamics"), cand("CCC", "Gamma Works")
        g, _ = run_graph([a, b, c], {"BBB": "", "AAA": report("x")}, no_10k={"CCC"})
        reasons = {f["ticker"]: f["reason"] for f in g["failures"]}
        self.assertIn("10-K", reasons["CCC"])
        self.assertIn("пуст", reasons["BBB"])
        node = next(n for n in g["nodes"] if n["ticker"] == "BBB")
        self.assertIn("refusal", node["report"])


class TestCorpus(unittest.TestCase):
    def test_corpus_is_revenue_threshold_and_10q_plus_whole_watchlist(self):
        big, small, no_q, wl = cand("BIG", "Big Co", rev=5e9), cand("SML", "Small Co", rev=5e8), cand("NOQ", "Noq Co", rev=5e9, has_10q=False), \
            cand("WLS", "Wl Small", rev=1e8)
        corpus, _, pre = G.build_corpus(smap([big, small, no_q, wl]), ["WLS", "ZZZ"], 1e9)
        self.assertEqual({c["ticker"] for c in corpus.values()}, {"BIG", "WLS"})
        self.assertEqual([f["ticker"] for f in pre], ["ZZZ"])            # тикера нет в SIC_MAP -- запись, а не молчание

    def test_corpus_has_one_main_ticker_per_cik(self):
        a1 = cand("BSQKZ", "Block", cik="0000000777", order=1, rev=5e9)
        a2 = cand("XYZ", "Block", cik="0000000777", order=2, rev=5e9)
        corpus, _, _ = G.build_corpus(smap([a1, a2]), [], 1e9)
        self.assertEqual([c["ticker"] for c in corpus.values()], ["XYZ"])


class TestCommonWordFilter(unittest.TestCase):
    def _world(self, lower_docs):
        """«Team» как обычное слово у lower_docs компаний; AAA называет «Team Holdings» в предложении о конкуренции."""
        a = cand("AAA", "Alpha Systems")
        t = cand("TTT", "Team Inc")
        others = [cand("O%02d" % i, "Other%d Corp" % i) for i in range(4)]
        texts = {"AAA": report("We compete with Team and others.")}
        for i, o in enumerate(others):
            texts[o["ticker"]] = report("Our team works hard." if i < lower_docs else "Nothing here.")
        return [a, t] + others, texts

    def test_single_word_name_used_below_threshold_dropped_at_threshold(self):
        cands, texts = self._world(2)
        g, _ = run_graph(cands, texts, docs=3)
        self.assertIsNotNone(edge(g, "AAA", "TTT"))
        cands, texts = self._world(3)
        g, _ = run_graph(cands, texts, docs=3)
        self.assertIsNone(edge(g, "AAA", "TTT"))

    def test_dropped_keys_are_listed_with_doc_counts(self):
        cands, texts = self._world(3)
        g, _ = run_graph(cands, texts, docs=3)
        self.assertEqual(g["dropped_keys"], [{"key": "Team", "docs": 3}])

    def test_lowercase_occurrence_only_counts_not_the_capitalised_name(self):
        a, t = cand("AAA", "Alpha Systems"), cand("TTT", "Team Inc")
        others = [cand("O%02d" % i, "Other%d Corp" % i) for i in range(4)]
        texts = {"AAA": report("We compete with Team.")}
        texts.update({o["ticker"]: report("Team is a great name.") for o in others})
        g, _ = run_graph([a, t] + others, texts, docs=3)
        self.assertIsNotNone(edge(g, "AAA", "TTT"))

    def test_brand_bypasses_the_filter(self):
        cands, texts = self._world(3)
        g, _ = run_graph(cands, texts, aliases=[("Team", "TTT")], docs=3)
        e = edge(g, "AAA", "TTT")
        self.assertTrue(e and e["matched_by"]["kind"] == "brand")

    def test_brand_with_empty_ticker_gives_no_edge(self):
        a, b = cand("AAA", "Alpha Systems"), cand("BBB", "Beta Dynamics")
        g, _ = run_graph([a, b], {"AAA": report("We compete with Zorbo.")}, aliases=[("Zorbo", None)])
        self.assertEqual(g["edges"], [])
        self.assertEqual(g["brands_without_owner"], ["Zorbo"])

    def test_multiword_names_are_not_filtered(self):
        a, t = cand("AAA", "Alpha Systems"), cand("TTT", "Team Rocket Inc")
        others = [cand("O%02d" % i, "Other%d Corp" % i) for i in range(4)]
        texts = {"AAA": report("We compete with Team Rocket.")}
        texts.update({o["ticker"]: report("our team and our rocket") for o in others})
        g, _ = run_graph([a, t] + others, texts, docs=1)
        self.assertIsNotNone(edge(g, "AAA", "TTT"))

    def test_old_constant_stays_as_additional_ban(self):
        self.assertEqual(G.N.name_keys("Apple Inc"), [])


def mk_graph(edges, nodes=None, as_of=AS_OF):
    return {"as_of": as_of, "nodes": nodes or [], "edges": [
        {"from": a, "from_cik": ca, "to": b, "to_cik": cb, "accession": "ACC-%s" % a, "quote": "%s names %s as competitor" % (a, b),
         "sentences": 1, "matched_by": {"kind": "name", "key": b}} for a, ca, b, cb in edges]}


class TestMerge(unittest.TestCase):
    def setUp(self):
        self.t = cand("TTT", "Target Corp Inc", rev=10e9, cik="0000000001")
        self.mut = cand("MUT", "Mutual Co", rev=40e9, cik="0000000002")      # взаимный, но далёкий по выручке в группе
        self.nam = cand("NAM", "Named Co", rev=11e9, cik="0000000003")
        self.cal = cand("CAL", "Calls Co", rev=10.1e9, cik="0000000004")
        self.cands = [self.t, self.mut, self.nam, self.cal]
        self.l1 = {"ticker": "TTT", "name": "x", "cik": self.t["cik"], "sic": "7370", "level": 4, "peers": []}

    def merge(self, edges, cands=None, l1=None, n=5, verify=None, nodes=None):
        return P.merge_graph_company("TTT", l1 or self.l1, mk_graph(edges, nodes), smap(cands or self.cands), n, verify)

    def test_groups_order_mutual_then_named_then_calls_even_if_calls_is_closer(self):
        r = self.merge([("TTT", "0000000001", "MUT", "0000000002"), ("MUT", "0000000002", "TTT", "0000000001"),
                        ("TTT", "0000000001", "NAM", "0000000003"), ("CAL", "0000000004", "TTT", "0000000001")])
        self.assertEqual([p["ticker"] for p in r["peers"]], ["MUT", "NAM", "CAL"])

    def test_inside_a_group_closest_revenue_first(self):
        far = cand("FAR", "Far Co", rev=15e9, cik="0000000005")
        r = self.merge([("TTT", "0000000001", "FAR", "0000000005"), ("TTT", "0000000001", "NAM", "0000000003")], cands=self.cands + [far])
        self.assertEqual([p["ticker"] for p in r["peers"]], ["NAM", "FAR"])

    def test_source_labels_quote_and_accession_for_each_group(self):
        r = self.merge([("TTT", "0000000001", "MUT", "0000000002"), ("MUT", "0000000002", "TTT", "0000000001"),
                        ("TTT", "0000000001", "NAM", "0000000003"), ("CAL", "0000000004", "TTT", "0000000001")], cands=self.cands)
        s = {p["ticker"]: p["source"] for p in r["peers"] if p["ticker"] != "MUT"}
        self.assertEqual(s["NAM"]["label"], "назван в годовом отчёте компании")
        self.assertEqual((s["NAM"]["accession"], s["NAM"]["quote"]), ("ACC-TTT", "TTT names NAM as competitor"))
        self.assertEqual(s["CAL"]["label"], "сам называет компанию конкурентом")
        self.assertEqual((s["CAL"]["accession"], s["CAL"]["quote"]), ("ACC-CAL", "CAL names TTT as competitor"))
        m = next(p["source"] for p in r["peers"] if p["ticker"] == "MUT")
        self.assertEqual(m["label"], "называют друг друга конкурентами")
        self.assertEqual((m["accession"], m["reverse"]["accession"]), ("ACC-TTT", "ACC-MUT"))

    def test_sic_topup_has_its_own_label_and_no_quote_requirement(self):
        l1 = dict(self.l1, peers=[{"ticker": "S%d" % i, "name": "s", "revenue": 1e9} for i in range(4)])
        r = self.merge([("TTT", "0000000001", "NAM", "0000000003")], l1=l1)
        self.assertEqual([p["ticker"] for p in r["peers"]], ["NAM", "S0", "S1"])
        self.assertEqual({p["source"]["label"] for p in r["peers"][1:]}, {"та же отрасль SEC, близкая выручка"})
        self.assertTrue(any("добрано" in n for n in r["notes"]))

    def test_out_of_range_revenue_goes_last_and_only_used_to_reach_three(self):
        small = cand("SMALL", "Small Co", rev=0.8e9, cik="0000000006")        # < 1/10 от 10 млрд, ближе к диапазону, чем HUGE
        big = cand("HUGE", "Huge Co", rev=200e9, cik="0000000007")             # > 10x
        cs = self.cands + [small, big]
        edges = [("TTT", "0000000001", "MUT", "0000000002"), ("TTT", "0000000001", "SMALL", "0000000006"),
                 ("TTT", "0000000001", "HUGE", "0000000007"), ("TTT", "0000000001", "NAM", "0000000003"), ("TTT", "0000000001", "CAL", "0000000004")]
        r = self.merge(edges, cands=cs)
        # в диапазоне 1..100 млрд: MUT, NAM, CAL -- три; вне диапазона не нужны
        self.assertEqual({p["ticker"] for p in r["peers"]}, {"MUT", "NAM", "CAL"})
        huge2 = cand("HUGE2", "Huge Two", rev=300e9, cik="0000000009")
        cs = cs + [huge2]
        edges = edges + [("TTT", "0000000001", "HUGE2", "0000000009")]
        r2 = self.merge([edges[0], edges[1], edges[2], edges[5]], cands=cs)               # в диапазоне только MUT: далёкие добирают до трёх
        self.assertEqual([p["ticker"] for p in r2["peers"]], ["MUT", "SMALL", "HUGE"])      # HUGE2 не нужен: трёх хватило
        self.assertTrue(all(p.get("out_of_range") for p in r2["peers"][1:]))

    def test_candidate_without_10q_is_not_taken_and_recorded(self):
        noq = cand("NOQ", "No Q Co", rev=10e9, has_10q=False, cik="0000000008")
        r = self.merge([("TTT", "0000000001", "NOQ", "0000000008"), ("TTT", "0000000001", "NAM", "0000000003")], cands=self.cands + [noq])
        self.assertNotIn("NOQ", [p["ticker"] for p in r["peers"]])
        self.assertEqual([d["ticker"] for d in r["graph_dropped"]], ["NOQ"])

    def test_no_edges_whole_list_from_layer1_with_a_note(self):
        l1 = dict(self.l1, peers=[{"ticker": "S%d" % i, "name": "s", "revenue": 1e9} for i in range(6)])
        r = self.merge([], l1=l1)
        self.assertEqual(len(r["peers"]), 5)
        self.assertTrue(all(p["source"]["type"] == "sic" for p in r["peers"]))
        self.assertTrue(any("целиком из слоя 1" in n for n in r["notes"]))

    def test_no_edges_and_no_layer1_is_named_refusal_not_empty_list(self):
        r = self.merge([], l1=dict(self.l1, peers=[], refusal={"reason": "нет кандидатов"}))
        self.assertIn("нет кандидатов", r["refusal"]["reason"])

    def test_n_caps_the_list(self):
        r = self.merge([("TTT", "0000000001", t, c) for t, c in (("MUT", "0000000002"), ("NAM", "0000000003"), ("CAL", "0000000004"))], n=2)
        self.assertEqual(len(r["peers"]), 2)

    def test_company_whose_own_report_was_not_read_says_so(self):
        nodes = [{"ticker": "TTT", "cik": "0000000001", "report": {"refusal": "10-K не найден"}}]
        r = self.merge([("CAL", "0000000004", "TTT", "0000000001")], nodes=nodes)
        self.assertIn("10-K не найден", r["layer3_status"])
        self.assertEqual([p["ticker"] for p in r["peers"]], ["CAL"])


class TestMain(unittest.TestCase):
    def _files(self, d):
        cands = [cand("TTT", "Target Corp Inc", rev=10e9, cik="0000000001"), cand("NAM", "Named Co", rev=11e9, cik="0000000003")]
        m = os.path.join(d, "sic.json")
        with open(m, "w", encoding="utf-8") as f:
            json.dump(smap(cands), f)
        al = os.path.join(d, "al.csv")
        with open(al, "w", encoding="utf-8") as f:
            f.write("alias,ticker\n")
        return cands, m, al

    def test_graph_main_writes_json_and_md_with_progress_on_stderr_only(self):
        with tempfile.TemporaryDirectory() as d:
            cands, m, al = self._files(d)
            w = World(cands, {"TTT": report("We compete with Named Co.")})
            err, out = io.StringIO(), io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                rc = G.main(["--as-of", AS_OF, "--sic-map", m, "--aliases", al, "--tickers", "TTT", "--out-dir", d, "--corpus-min-revenue", "1e9"],
                            get=w.get, get_text=w.get_text)
            self.assertEqual(rc, 0)
            g = _load(os.path.join(d, "GRAPH_%s.json" % AS_OF))
            for k in ("nodes", "edges", "failures", "dropped_keys", "reports_read"):
                self.assertIn(k, g)
            md = _read(os.path.join(d, "GRAPH_%s.md" % AS_OF))
            self.assertIn("20 самых часто называемых", md)
            self.assertIn("отчёты:", err.getvalue())
            self.assertNotIn("отчёты:", out.getvalue())

    def test_peers_auto_writes_v3_only_with_graph_argument(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ):
            os.environ.pop("SEC_USER_AGENT", None)
            cands, m, al = self._files(d)
            gp = os.path.join(d, "g.json")
            with open(gp, "w", encoding="utf-8") as f:
                json.dump(mk_graph([("TTT", "0000000001", "NAM", "0000000003")]), f)
            base = ["--as-of", AS_OF, "--tickers", "TTT", "--sic-map", m, "--override", os.path.join(d, "no.csv"), "--out-dir", d]
            with contextlib.redirect_stdout(io.StringIO()):
                P.main(base)
                self.assertNotIn("PEERS_%s_v3.json" % AS_OF, os.listdir(d))
                rc = P.main(base + ["--graph", gp])
            self.assertEqual(rc, 0)
            v3 = _load(os.path.join(d, "PEERS_%s_v3.json" % AS_OF))
            self.assertEqual([p["ticker"] for p in v3["companies"][0]["peers"]], ["NAM"])
            self.assertIn("NAM", _read(os.path.join(d, "PEERS_%s_v3.md" % AS_OF)))


class TestWarningsVisible(unittest.TestCase):
    def _run(self, sic_as_of, graph_as_of):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ):
            os.environ.pop("SEC_USER_AGENT", None)
            cands, m, al = TestMain()._files(d)
            sm = _load(m)
            sm["as_of"] = sic_as_of
            with open(m, "w", encoding="utf-8") as f:
                json.dump(sm, f)
            gp = os.path.join(d, "g.json")
            with open(gp, "w", encoding="utf-8") as f:
                json.dump(mk_graph([("TTT", "0000000001", "NAM", "0000000003")], as_of=graph_as_of), f)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                P.main(["--as-of", AS_OF, "--tickers", "TTT", "--sic-map", m, "--override", os.path.join(d, "no.csv"), "--out-dir", d,
                        "--graph", gp])
            return _load(os.path.join(d, "PEERS_%s_v3.json" % AS_OF)), _read(os.path.join(d, "PEERS_%s_v3.md" % AS_OF))

    def test_every_warning_of_the_json_is_in_a_block_at_the_top_of_the_md(self):
        v3, md = self._run("2026-01-01", "2026-02-02")
        self.assertEqual(len(v3["warnings"]), 2)
        self.assertIn("## Предупреждения", md)
        self.assertLess(md.index("## Предупреждения"), md.index("## TTT"))
        for w in v3["warnings"]:
            self.assertIn(w, md)
            self.assertLess(md.index(w), md.index("## TTT"))
        self.assertIn("дата графа (2026-02-02)", md)

    def test_no_warnings_no_block(self):
        v3, md = self._run(AS_OF, AS_OF)
        self.assertEqual(v3["warnings"], [])
        self.assertNotIn("Предупреждения", md)


class TestMainTicker(unittest.TestCase):
    def test_earlier_in_company_tickers_wins_when_plain(self):
        r = P.representatives([cand("AAB", "X", cik="0000000009", order=5), cand("AAA", "X", cik="0000000009", order=9)])
        self.assertEqual(r["0000000009"]["ticker"], "AAB")

    def test_five_letter_first_ticker_is_skipped_for_plain_one(self):
        r = P.representatives([cand("BSQKZ", "Block", cik="0000000009", order=1), cand("XYZ", "Block", cik="0000000009", order=2)])
        self.assertEqual(r["0000000009"]["ticker"], "XYZ")

    def test_preferred_suffix_is_skipped(self):
        r = P.representatives([cand("BAC-PL", "B", cik="0000000009", order=1), cand("BAC", "B", cik="0000000009", order=2)])
        self.assertEqual(r["0000000009"]["ticker"], "BAC")

    def test_class_share_with_hyphen_is_plain(self):
        self.assertTrue(P.is_plain_ticker("BRK-B"))

    def test_no_plain_ticker_keeps_the_first_not_invented(self):
        r = P.representatives([cand("ABCDE", "B", cik="0000000009", order=1), cand("FGHIJ", "B", cik="0000000009", order=2)])
        self.assertEqual(r["0000000009"]["ticker"], "ABCDE")

    def test_layer1_pick_uses_the_rule(self):
        comp = cand("CO", "Co", rev=1e9, cik="0000000100")
        c1, c2 = cand("BSQKZ", "Block", rev=1e9, cik="0000000009", order=1), cand("XYZ", "Block", rev=1e9, cik="0000000009", order=2)
        lvl, picked = P.pick_peers(comp, [comp, c1, c2], 5, 3e8)
        self.assertEqual([c["ticker"] for c in picked], ["XYZ"])


def qfile(d, ticker, vals, as_of=AS_OF, ends=("2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")):
    qs = [{"period_end": e, "fields": {"revenue": ({"value": v, "unit": "USD"} if v is not None else {"refusal": {"reason": "нет"}})}}
          for e, v in zip(ends, vals)]
    with open(os.path.join(d, "%s_%s.json" % (ticker, as_of)), "w", encoding="utf-8") as f:
        json.dump({"ticker": ticker, "quarters": qs}, f)


class TestPlausibility(unittest.TestCase):
    def test_slice_over_3x_quarterly_sum_is_rejected_with_reason(self):
        with tempfile.TemporaryDirectory() as d:
            qfile(d, "TYGO", [7.5e9] * 4)                                   # 30 млрд против 103,5 млрд среза
            r = P.plausibility({"ticker": "TYGO", "revenue": 103.5e9}, AS_OF, d)
            self.assertEqual(r["status"], "mismatch")
            self.assertIn("четырёх последних кварталов", r["reason"])

    def test_ratio_exactly_three_passes(self):
        with tempfile.TemporaryDirectory() as d:
            qfile(d, "BIG", [20e9] * 4)
            self.assertEqual(P.plausibility({"ticker": "BIG", "revenue": 240e9}, AS_OF, d)["status"], "ok")
            qfile(d, "BIG", [20e9 - 1e7] * 4)
            self.assertEqual(P.plausibility({"ticker": "BIG", "revenue": 240e9}, AS_OF, d)["status"], "mismatch")

    def test_no_quarterly_file_is_unverified_flag_not_ok(self):
        with tempfile.TemporaryDirectory() as d:
            r = P.plausibility({"ticker": "NOF", "revenue": 103.5e9}, AS_OF, d)
            self.assertEqual(r["status"], "unverified")
            self.assertIn("выручка не сверена", r["reason"])

    def test_a_quarter_without_revenue_is_named_not_summed_as_three(self):
        with tempfile.TemporaryDirectory() as d:
            qfile(d, "GAP", [20e9, None, 20e9, 20e9])
            r = P.plausibility({"ticker": "GAP", "revenue": 80e9}, AS_OF, d)
            self.assertEqual(r["status"], "unverified")
            self.assertIn("2026-03-31", r["reason"])

    def test_only_four_latest_quarters_up_to_as_of_are_summed(self):
        with tempfile.TemporaryDirectory() as d:
            qfile(d, "OLD", [1e9, 20e9, 20e9, 20e9, 20e9], ends=("2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"))
            r = P.plausibility({"ticker": "OLD", "revenue": 80e9}, AS_OF, d)
            self.assertEqual((r["status"], r["ttm_revenue"]), ("ok", 80e9))

    def test_revenue_up_to_50bn_is_not_checked(self):
        self.assertEqual(P.plausibility({"ticker": "X", "revenue": 50e9}, AS_OF, "/nonexistent")["status"], "not_needed")

    def test_verify_rejects_candidate_when_annual_check_ok_but_quarterly_mismatches(self):
        with tempfile.TemporaryDirectory() as d:
            qfile(d, "TYGO", [7.5e9] * 4)
            ok_annual = {"status": "ok"}
            with mock.patch.object(P, "compare_revenue", return_value=ok_annual):
                chk = P.make_revenue_check(lambda u: {"x": 1}, AS_OF, d)({"ticker": "TYGO", "cik": "1", "revenue": 103.5e9})
            self.assertEqual(chk["status"], "mismatch")

    def test_verify_marks_large_revenue_without_file_as_not_reconciled_even_if_annual_ok(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "compare_revenue", return_value={"status": "ok"}):
            chk = P.make_revenue_check(lambda u: {"x": 1}, AS_OF, d)({"ticker": "NOF", "cik": "1", "revenue": 103.5e9})
        self.assertEqual(chk["status"], "unverified")
        self.assertIn("выручка не сверена", chk["reason"])

    def _ends(self, *gaps):
        import datetime as dt
        e = [dt.date(2026, 1, 1)]
        for g in gaps:
            e.append(e[-1] + dt.timedelta(days=g))
        return tuple(x.isoformat() for x in e)

    def _ttm(self, ends):
        with tempfile.TemporaryDirectory() as d:
            qfile(d, "NC", [20e9] * 4, ends=ends)
            return P.plausibility({"ticker": "NC", "revenue": 80e9}, AS_OF, d)

    def test_four_quarters_not_in_a_row_are_a_named_reason_not_a_sum(self):
        r = self._ttm(self._ends(100, 100, 126))          # соседние в пределах, но весь срез шире 300
        self.assertEqual(r["status"], "unverified")
        self.assertIn("кварталы не подряд", r["reason"])
        self.assertIn("выручка не сверена", r["reason"])
        r = self._ttm(self._ends(300, 10, 10))            # дыра между первым и вторым
        self.assertIn("кварталы не подряд", r["reason"])
        self.assertNotIn("ttm_revenue", r)

    def test_quarter_gap_exactly_125_and_span_exactly_300_pass_just_over_fails(self):
        self.assertEqual(self._ttm(self._ends(125, 50, 50))["status"], "ok")
        self.assertEqual(self._ttm(self._ends(100, 100, 100))["status"], "ok")
        self.assertIn("кварталы не подряд", self._ttm(self._ends(126, 50, 50))["reason"])
        self.assertIn("кварталы не подряд", self._ttm(self._ends(101, 100, 100))["reason"])

    def test_verify_not_in_a_row_is_unverified_not_mismatch_not_ok(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "compare_revenue", return_value={"status": "ok"}):
            qfile(d, "NC", [20e9] * 4, ends=self._ends(200, 10, 10))
            chk = P.make_revenue_check(lambda u: {"x": 1}, AS_OF, d)({"ticker": "NC", "cik": "1", "revenue": 80e9})
        self.assertEqual(chk["status"], "unverified")
        self.assertIn("кварталы не подряд", chk["reason"])

    def test_verify_without_as_of_is_unverified_with_reason_not_silently_ok(self):
        with mock.patch.object(P, "compare_revenue", return_value={"status": "ok"}):
            chk = P.make_revenue_check(lambda u: {"x": 1}, None, None)({"ticker": "AA", "cik": "1", "revenue": 1e9})
        self.assertEqual(chk["status"], "unverified")
        self.assertEqual(chk["reason"], "дата as-of не передана: правдоподобие выручки не проверено")

    def test_verify_without_as_of_keeps_an_annual_mismatch(self):
        with mock.patch.object(P, "compare_revenue", return_value={"status": "mismatch", "reason": "r"}):
            chk = P.make_revenue_check(lambda u: {"x": 1}, None, None)({"ticker": "AA", "cik": "1", "revenue": 1e9})
        self.assertEqual(chk["status"], "mismatch")

    def test_candidate_with_mismatch_is_not_taken_in_graph_merge_and_reason_is_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            t = cand("TTT", "Target Corp", rev=100e9, cik="0000000001")
            tg = cand("TYGO", "Tygo Co", rev=103.5e9, cik="0000000002")
            qfile(d, "TYGO", [7.5e9] * 4)
            with mock.patch.object(P, "compare_revenue", return_value={"status": "ok"}):
                verify = P.make_revenue_check(lambda u: {"x": 1}, AS_OF, d)
                qfile(d, "TTT", [25e9] * 4)
                r = P.merge_graph_company("TTT", {"ticker": "TTT", "cik": t["cik"], "peers": []}, mk_graph([("TTT", "0000000001", "TYGO", "0000000002")]),
                                          smap([t, tg]), 5, verify)
        self.assertEqual(r["peers"], [])
        self.assertIn("отличается", r["graph_dropped"][0]["reason"])


class TestCache(unittest.TestCase):
    """Режим продолжения --cache-dir: без сети, на синтетических текстах."""

    def _world(self):
        cands = [cand("AAA", "Alpha Systems", cik="0000000011"), cand("BBB", "Beta Dynamics", cik="0000000012"),
                 cand("CCC", "Gamma Works", cik="0000000013")]
        texts = {"AAA": report("We compete with Beta Dynamics and Gamma Works."), "BBB": report("We compete with Alpha Systems."),
                 "CCC": report("Our competition is broad.")}
        return cands, texts

    def _build(self, cands, texts, cache_dir, as_of=AS_OF, **kw):
        w = World(cands, texts, **kw)
        calls = []
        sm = smap(cands)
        corpus, why, _ = G.build_corpus(sm, [], 1e9)

        def get(u):
            calls.append(u)
            return w.get(u)

        def get_text(u):
            calls.append(u)
            return w.get_text(u)
        g = G.build_graph(sm, as_of, corpus, why, [], get, get_text, 3, cache_dir=cache_dir)
        return g, calls

    def _files(self, d):
        return sorted(os.listdir(d))

    def test_each_company_is_written_to_cache_right_after_reading_named_by_cik_and_accession(self):
        cands, texts = self._world()
        with tempfile.TemporaryDirectory() as d:
            seen = []
            w = World(cands, texts)
            sm = smap(cands)
            corpus, why, _ = G.build_corpus(sm, [], 1e9)

            def get_text(u):
                seen.append(self._files(d))      # что уже лежит на диске к моменту чтения следующей компании
                return w.get_text(u)
            G.build_graph(sm, AS_OF, corpus, why, [], w.get, get_text, 3, cache_dir=d)
            self.assertEqual([len(x) for x in seen], [0, 1, 2])
            self.assertEqual(self._files(d), sorted("%s_%s.json" % (c["cik"], w.acc(c)) for c in cands))
            self.assertFalse([f for f in self._files(d) if f.endswith(".tmp")])
            rec = _load(os.path.join(d, "%s_%s.json" % (cands[0]["cik"], w.acc(cands[0]))))
            for k in ("filing", "sentences", "lower_hits", "chars", "as_of", "lower_keys_sha256"):
                self.assertIn(k, rec)

    def test_second_run_makes_zero_network_calls_and_graph_equals_graph_without_cache(self):
        cands, texts = self._world()
        with tempfile.TemporaryDirectory() as d:
            g1, c1 = self._build(cands, texts, d)
            g2, c2 = self._build(cands, texts, d)
            plain, _ = self._build(cands, texts, None)
        self.assertGreater(len(c1), 0)
        self.assertEqual(c2, [])
        self.assertEqual((g1["cache"]["reports_from_cache"], g1["cache"]["reports_from_network"]), (0, 3))
        self.assertEqual((g2["cache"]["reports_from_cache"], g2["cache"]["reports_from_network"]), (3, 0))
        for g in (g1, g2):
            self.assertEqual(json.dumps({k: v for k, v in g.items() if k != "cache"}, ensure_ascii=False, sort_keys=True),
                             json.dumps(plain, ensure_ascii=False, sort_keys=True))

    def test_partial_cache_reads_only_the_missing_companies(self):
        cands, texts = self._world()
        with tempfile.TemporaryDirectory() as d:
            self._build(cands, texts, d)
            w = World(cands, texts)
            os.remove(os.path.join(d, "%s_%s.json" % (cands[1]["cik"], w.acc(cands[1]))))
            g, calls = self._build(cands, texts, d)
        self.assertEqual(len(calls), 2)
        self.assertEqual((g["cache"]["reports_from_cache"], g["cache"]["reports_from_network"]), (2, 1))

    def test_other_as_of_or_other_single_word_key_set_means_read_again(self):
        cands, texts = self._world()
        with tempfile.TemporaryDirectory() as d:
            self._build(cands, texts, d)
            g, calls = self._build(cands, texts, d, as_of="2026-12-19")
            self.assertEqual(g["cache"]["reports_from_cache"], 0)
            self.assertGreater(len(calls), 0)
            self.assertEqual(g["cache"]["warnings"], [])
        with tempfile.TemporaryDirectory() as d:
            self._build(cands, texts, d)
            more = cands + [cand("DDD", "Delta", cik="0000000014")]       # новый однословный ключ меняет отпечаток
            g, calls = self._build(more, dict(texts, DDD=report("We compete.")), d)
            self.assertEqual(g["cache"]["reports_from_cache"], 0)
            self.assertEqual((g["cache"]["reports_from_network"]), 4)

    def test_refusals_are_not_cached_and_are_read_again(self):
        cands, texts = self._world()
        with tempfile.TemporaryDirectory() as d:
            g, _ = self._build(cands, texts, d, boom=("AAA",), no_10k=("BBB",))
            self.assertEqual(len(self._files(d)), 1)
            self.assertEqual(len(g["failures"]), 2)
            g2, calls = self._build(cands, texts, d)
            self.assertEqual((g2["cache"]["reports_from_cache"], g2["cache"]["reports_from_network"]), (1, 2))
            self.assertEqual(g2["failures"], [])
            texts2 = dict(texts, CCC="")
        with tempfile.TemporaryDirectory() as d:
            g, _ = self._build(cands, texts2, d)
            self.assertEqual(len(self._files(d)), 2)          # пустой текст не кэшируется
            self.assertEqual([f["ticker"] for f in g["failures"]], ["CCC"])

    def test_corrupt_cache_file_is_a_warning_and_company_is_read_from_network(self):
        cands, texts = self._world()
        with tempfile.TemporaryDirectory() as d:
            self._build(cands, texts, d)
            w = World(cands, texts)
            fa = os.path.join(d, "%s_%s.json" % (cands[0]["cik"], w.acc(cands[0])))
            with open(fa, "w", encoding="utf-8") as f:
                f.write("{обрыв")
            fb = os.path.join(d, "%s_%s.json" % (cands[1]["cik"], w.acc(cands[1])))
            rec = _load(fb)
            rec["sentences"] = "не список"
            with open(fb, "w", encoding="utf-8") as f:
                json.dump(rec, f)
            g, calls = self._build(cands, texts, d)
            self.assertEqual((g["cache"]["reports_from_cache"], g["cache"]["reports_from_network"]), (1, 2))
            self.assertEqual(len(g["cache"]["warnings"]), 2)
            self.assertTrue(all("кэша" in x for x in g["cache"]["warnings"]))
            self.assertEqual(g["failures"], [])
            self.assertIsNotNone(edge(g, "AAA", "BBB"))
            g3, calls3 = self._build(cands, texts, d)           # файлы перезаписаны целыми
            self.assertEqual(calls3, [])
            self.assertEqual(g3["cache"]["warnings"], [])

    def test_without_cache_dir_behaviour_is_unchanged_no_cache_key_no_files(self):
        cands, texts = self._world()
        g, _ = self._build(cands, texts, None)
        self.assertNotIn("cache", g)

    def test_main_refuses_cache_dir_inside_repo_with_named_reason_and_creates_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            inside = os.path.join(G.ROOT, "Reports", "_cache_must_not_exist")
            self.assertFalse(os.path.exists(inside))
            self.addCleanup(lambda: os.path.isdir(inside) and os.rmdir(inside))     # если мутация создаст каталог -- не оставляем мусор
            m = os.path.join(d, "sic.json")
            with open(m, "w", encoding="utf-8") as f:
                json.dump(smap([cand("TTT", "Target Corp Inc", rev=10e9)]), f)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = G.main(["--as-of", AS_OF, "--sic-map", m, "--tickers", "TTT", "--out-dir", d, "--cache-dir", inside])
            self.assertEqual(rc, 2)
            self.assertIn("внутри дерева репозитория", out.getvalue())
            self.assertFalse(os.path.exists(inside))
            self.assertFalse(os.path.exists(os.path.join(d, "GRAPH_%s.json" % AS_OF)))

    def test_main_reports_cache_counts_in_json_and_md_and_resumes(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as cd:
            cands = [cand("TTT", "Target Corp Inc", rev=10e9, cik="0000000001"), cand("NAM", "Named Co", rev=11e9, cik="0000000003")]
            m = os.path.join(d, "sic.json")
            with open(m, "w", encoding="utf-8") as f:
                json.dump(smap(cands), f)
            al = os.path.join(d, "al.csv")
            with open(al, "w", encoding="utf-8") as f:
                f.write("alias,ticker\n")
            w = World(cands, {"TTT": report("We compete with Named Co."), "NAM": report("Competition is intense.")})
            args = ["--as-of", AS_OF, "--sic-map", m, "--aliases", al, "--tickers", "TTT", "--out-dir", d, "--corpus-min-revenue", "1e9",
                    "--cache-dir", cd]
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(G.main(args, get=w.get, get_text=w.get_text), 0)
                n_calls = len(w.text_calls)
                self.assertEqual(G.main(args, get=w.get, get_text=w.get_text), 0)
            self.assertEqual(len(w.text_calls), n_calls)
            g = _load(os.path.join(d, "GRAPH_%s.json" % AS_OF))
            self.assertEqual((g["cache"]["reports_from_cache"], g["cache"]["reports_from_network"]), (2, 0))
            self.assertIn("из кэша: 2", _read(os.path.join(d, "GRAPH_%s.md" % AS_OF)))


if __name__ == "__main__":
    unittest.main()
