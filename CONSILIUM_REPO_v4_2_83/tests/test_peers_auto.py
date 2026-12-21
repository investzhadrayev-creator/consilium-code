"""tools/peers_auto.py -- подбор конкурентов по отрасли SEC и выручке. consumer-tests, БЕЗ сети, на синтетических данных.

Пины проверяют СВОЙСТВА выхода: кто попал в список и в каком порядке; чего нет -- именованный отказ, а не пустой
список; поправка оператора видна в файле; с готовым кругом сеть не вызывается.
"""
import json
import os
import sys
import tempfile
import unittest
import unittest.mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(os.path.dirname(REPO), "tools"))

import peers_auto as P    # noqa: E402

AS_OF = "2026-12-18"
_cik = [0]


def cand(ticker, sic, rev, has_10q=True, cik=None, name=None, year=2025):
    _cik[0] += 1
    return {"ticker": ticker, "cik": cik or "%010d" % _cik[0], "name": name or ticker + " Inc", "sic": sic,
            "sic_description": "Отрасль " + str(sic), "has_10q": has_10q, "revenue": rev, "revenue_year": year if rev else None,
            "revenue_tag": "Revenues", "revenue_accession": "0000000000-26-%06d" % _cik[0]}


def smap(cands, min_revenue=300e6, **kw):
    return dict({"as_of": AS_OF, "min_revenue": min_revenue, "revenue_years": [2025, 2026], "tickers_not_found": [],
                 "fetch_failures": [], "candidates": cands}, **kw)


def run(cands, ticker="CO", n=5, override=None, **kw):
    return P.build_company(ticker, smap(cands, **kw), n, override)


class TestSelection(unittest.TestCase):
    def test_nearest_by_log_revenue_in_order_from_nearest(self):
        co = cand("CO", "7372", 1000e6)
        far = [cand("F%d" % i, "7372", r) for i, r in enumerate((1e9 * 50, 400e6, 9e9, 2500e6))]
        near = [cand("N1", "7372", 1100e6), cand("N2", "7372", 800e6), cand("N3", "7372", 1500e6)]
        r = run([co] + far + near, n=3)
        self.assertEqual([p["ticker"] for p in r["peers"]], ["N1", "N2", "N3"])
        self.assertEqual(r["level"], 4)
        self.assertAlmostEqual(r["peers"][0]["revenue_ratio"], 1.1)

    def test_log_not_difference_and_ticker_breaks_ties(self):
        co = cand("CO", "7372", 1000e6)
        # 2000 (x2) ближе по логарифму, чем 400 (x0.4 -> |ln|=0.92 > 0.69), хотя по модулю разности 600 < 1000
        a, b = cand("BIG", "7372", 2000e6), cand("SMALL", "7372", 400e6)
        t1, t2, t3 = cand("ZZ", "7372", 1250e6), cand("AA", "7372", 800e6), cand("MM", "7372", 1000e6)
        r = run([co, a, b, t1, t2, t3], n=5)
        self.assertEqual([p["ticker"] for p in r["peers"]][0], "MM")
        self.assertLess([p["ticker"] for p in r["peers"]].index("BIG"), [p["ticker"] for p in r["peers"]].index("SMALL"))
        eq = run([co, cand("B2", "7372", 2000e6), cand("A2", "7372", 500e6), cand("C2", "7372", 1000e6)], n=2)
        self.assertEqual([p["ticker"] for p in eq["peers"]], ["C2", "A2"])   # |ln2|=|ln0.5|: по алфавиту

    def test_peer_row_carries_provenance(self):
        r = run([cand("CO", "7372", 1000e6)] + [cand("P%d" % i, "7372", 900e6 + i) for i in range(3)])
        for p in r["peers"]:
            for k in ("ticker", "name", "revenue", "revenue_ratio", "sic", "revenue_accession"):
                self.assertTrue(p[k], k)
        self.assertEqual((r["sic"], r["revenue_year"], r["revenue_tag"]), ("7372", 2025, "Revenues"))
        for p in r["peers"]:
            self.assertEqual(p["revenue_year"], 2025)


class TestWidening(unittest.TestCase):
    def test_fewer_than_three_at_4_digits_goes_to_3_digits(self):
        c = [cand("CO", "7372", 1e9), cand("A", "7372", 1e9), cand("B", "7372", 1.1e9),
             cand("C", "7371", 1e9), cand("D", "7379", 1e9), cand("X", "7100", 1e9)]
        r = run(c)
        self.assertEqual(r["level"], 3)
        self.assertEqual(sorted(p["ticker"] for p in r["peers"]), ["A", "B", "C", "D"])

    def test_fewer_than_three_at_3_digits_goes_to_2_digits_and_two_is_the_floor(self):
        c = [cand("CO", "7372", 1e9), cand("A", "7372", 1e9), cand("C", "7311", 1e9), cand("X", "8000", 1e9)]
        r = run(c)
        self.assertEqual(r["level"], 2)
        self.assertEqual(sorted(p["ticker"] for p in r["peers"]), ["A", "C"])   # 2 < 3, но больше расширять некуда

    def test_three_at_4_digits_does_not_widen(self):
        c = [cand("CO", "7372", 1e9)] + [cand("A%d" % i, "7372", 1e9) for i in range(3)] + [cand("W", "7371", 1e9)]
        r = run(c)
        self.assertEqual(r["level"], 4)
        self.assertNotIn("W", [p["ticker"] for p in r["peers"]])


class TestEligibility(unittest.TestCase):
    def test_no_10q_below_threshold_self_and_second_share_class_are_not_taken(self):
        co = cand("GOOG", "7370", 1e9, cik="0000000001")
        c = [co, cand("GOOGL", "7370", 1e9, cik="0000000001"), cand("NOQ", "7370", 1e9, has_10q=False),
             cand("SMALL", "7370", 299e6), cand("EDGE", "7370", 300e6), cand("OK1", "7370", 1e9), cand("OK2", "7370", 1e9)]
        r = run(c, ticker="GOOG")
        self.assertEqual(sorted(p["ticker"] for p in r["peers"]), ["EDGE", "OK1", "OK2"])

    def test_company_given_by_its_second_class_does_not_get_its_own_main_ticker_as_a_peer(self):
        co = cand("GOOGL", "7370", 1e9, cik="0000000001")
        c = [co, cand("GOOG", "7370", 1e9, cik="0000000001"), cand("OK1", "7370", 1e9), cand("OK2", "7370", 1e9), cand("OK3", "7370", 1e9)]
        self.assertEqual(sorted(p["ticker"] for p in run(c, ticker="GOOGL")["peers"]), ["OK1", "OK2", "OK3"])

    def test_two_share_classes_of_a_candidate_are_one_company(self):
        c = [cand("CO", "7370", 1e9), cand("BRKB", "7370", 1e9, cik="0000000099"), cand("BRKA", "7370", 1e9, cik="0000000099"),
             cand("X", "7370", 1e9), cand("Y", "7370", 1e9)]
        r = run(c)
        self.assertEqual(sorted(p["ticker"] for p in r["peers"]), ["BRKA", "X", "Y"])

    def test_company_with_several_securities_layer1_takes_common_stock_not_the_odd_ticker(self):
        # случай Block: XYZ стоит в company_tickers.json раньше BSQKZ -- берётся первый по order
        bsq = dict(cand("BSQKZ", "7370", 1e9, cik="0000000077"), order=2)
        xyz = dict(cand("XYZ", "7370", 1e9, cik="0000000077"), order=1)
        r = run([cand("CO", "7370", 1e9), bsq, xyz])
        self.assertEqual([p["ticker"] for p in r["peers"]], ["XYZ"])

    def test_comcast_five_letter_common_stock_wins_by_order_over_the_bond(self):
        # прогон 5: CMCSA (пять букв, обыкновенная акция) стоит раньше CCZ (облигация); «не больше четырёх букв» при order не применяется
        cz = dict(cand("CCZ", "4841", 1e9, cik="0000000088"), order=7)
        cm = dict(cand("CMCSA", "4841", 1e9, cik="0000000088"), order=3)
        self.assertEqual(P.representatives([cz, cm])["0000000088"]["ticker"], "CMCSA")
        r = run([cand("CO", "4841", 1e9), cz, cm])
        self.assertEqual([p["ticker"] for p in r["peers"]], ["CMCSA"])

    def test_with_order_the_first_by_order_wins_even_if_it_has_five_letters(self):
        a = dict(cand("GOOGL", "7370", 1e9, cik="0000000089"), order=1)
        b = dict(cand("GOOG", "7370", 1e9, cik="0000000089"), order=2)
        self.assertEqual(P.representatives([b, a])["0000000089"]["ticker"], "GOOGL")

    def test_with_order_preferred_warrant_unit_right_suffixes_are_skipped(self):
        for odd in ("BAC-PL", "XYZ.PRA", "ABC-WT", "ABC-U", "ABC-R"):
            o = dict(cand(odd, "7370", 1e9, cik="0000000090"), order=1)
            c = dict(cand("ABCDE", "7370", 1e9, cik="0000000090"), order=2)
            self.assertEqual(P.representatives([o, c])["0000000090"]["ticker"], "ABCDE", odd)

    def test_with_order_and_only_suffixed_tickers_the_first_is_kept_not_invented(self):
        o1 = dict(cand("ABC-WT", "7370", 1e9, cik="0000000091"), order=1)
        o2 = dict(cand("ABC-U", "7370", 1e9, cik="0000000091"), order=2)
        self.assertEqual(P.representatives([o2, o1])["0000000091"]["ticker"], "ABC-WT")

    def test_without_order_the_old_heuristic_applies_and_the_output_file_warns(self):
        a = cand("BSQKZ", "7370", 1e9, cik="0000000092")
        b = cand("XYZ", "7370", 1e9, cik="0000000092")
        self.assertEqual(P.representatives([a, b])["0000000092"]["ticker"], "XYZ")      # пять букв пропущены, как раньше
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.dict(os.environ):
            os.environ.pop("SEC_USER_AGENT", None)
            m = os.path.join(d, "m.json")
            json.dump(smap([cand("CO", "7370", 1e9), a, b]), open(m, "w"))
            with contextlib.redirect_stderr(io.StringIO()) as err:
                P.main(["--as-of", AS_OF, "--tickers", "CO", "--sic-map", m, "--override", os.path.join(d, "no.csv"), "--out-dir", d])
            doc = json.load(open(os.path.join(d, "PEERS_%s.json" % AS_OF)))
            md = open(os.path.join(d, "PEERS_%s.md" % AS_OF), encoding="utf-8").read()
        w = "SIC_MAP без поля order: основной тикер выбран эвристикой, пересоберите SIC_MAP"
        self.assertIn(w, doc["warnings"])
        self.assertIn(w, md)
        self.assertIn(w, err.getvalue())

    def test_with_order_in_the_map_there_is_no_order_warning(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.dict(os.environ):
            os.environ.pop("SEC_USER_AGENT", None)
            m = os.path.join(d, "m.json")
            json.dump(smap([dict(cand("CO", "7370", 1e9), order=1), dict(cand("A", "7370", 1e9), order=2)]), open(m, "w"))
            with contextlib.redirect_stderr(io.StringIO()):
                P.main(["--as-of", AS_OF, "--tickers", "CO", "--sic-map", m, "--override", os.path.join(d, "no.csv"), "--out-dir", d])
            doc = json.load(open(os.path.join(d, "PEERS_%s.json" % AS_OF)))
        self.assertEqual(doc["warnings"], [])

    def test_brk_b_stays_in_layer1(self):
        brk = dict(cand("BRK-B", "7370", 1e9, cik="0000000066"), order=1)
        odd = dict(cand("BRKZZ", "7370", 1e9, cik="0000000066"), order=2)
        r = run([cand("CO", "7370", 1e9), odd, brk])
        self.assertEqual([p["ticker"] for p in r["peers"]], ["BRK-B"])

    def test_non_common_suffixes_are_not_plain_but_class_letters_are(self):
        for t in ("BAC-PL", "XYZ.PRA", "ABC-WT", "ABC-U", "ABC-R", "ABC.WS", "TOOLONG"):
            self.assertFalse(P.is_plain_ticker(t), t)
        for t in ("BRK-B", "BF.B", "AAPL", "GOOG"):
            self.assertTrue(P.is_plain_ticker(t), t)

    def test_candidate_without_revenue_or_with_zero_revenue_is_not_taken(self):
        c = [cand("CO", "7370", 1e9), cand("NONE", "7370", None), cand("ZERO", "7370", 0), cand("A", "7370", 1e9)]
        self.assertEqual([p["ticker"] for p in run(c)["peers"]], ["A"])


class TestRefusals(unittest.TestCase):
    def test_no_sic_is_named_refusal_without_list(self):
        r = run([cand("VOO", None, None), cand("A", "7370", 1e9)], ticker="VOO")
        self.assertIn("не операционная компания", r["refusal"]["reason"])
        self.assertNotIn("peers", r)

    def test_ticker_not_in_sec_is_named_refusal(self):
        r = run([cand("A", "7370", 1e9)], ticker="VOO", tickers_not_found=["VOO"])
        self.assertIn("не операционная компания", r["refusal"]["reason"])
        self.assertNotIn("peers", r)

    def test_no_company_revenue_is_named_refusal_not_empty_list(self):
        r = run([cand("CO", "7370", None), cand("A", "7370", 1e9), cand("B", "7370", 1e9), cand("C", "7370", 1e9)])
        self.assertIn("нет выручки", r["refusal"]["reason"])
        self.assertIn("CY2025", r["refusal"]["reason"])
        self.assertIn("CY2026", r["refusal"]["reason"])
        self.assertNotIn("peers", r)

    def test_no_candidate_even_at_two_digits_is_named_refusal(self):
        r = run([cand("CO", "7370", 1e9), cand("A", "2000", 1e9), cand("B", "7370", 1e6)])
        self.assertIn("ни одного кандидата", r["refusal"]["reason"])
        self.assertNotIn("peers", r)

    def test_one_refusal_does_not_stop_the_rest(self):
        with tempfile.TemporaryDirectory() as d:
            m = os.path.join(d, "m.json")
            json.dump(smap([cand("CO", "7370", 1e9), cand("A", "7370", 1e9)]), open(m, "w"))
            rc = P.main(["--as-of", AS_OF, "--tickers", "VOO,CO", "--sic-map", m, "--override", os.path.join(d, "no.csv"),
                         "--out-dir", d])
            doc = json.load(open(os.path.join(d, "PEERS_%s.json" % AS_OF)))
        self.assertEqual(rc, 0)
        self.assertIn("refusal", doc["companies"][0])
        self.assertEqual([p["ticker"] for p in doc["companies"][1]["peers"]], ["A"])


class TestOverride(unittest.TestCase):
    CANDS = [cand("CO", "7370", 1e9), cand("A", "7370", 1e9), cand("B", "7370", 1.1e9), cand("C", "7370", 1.2e9),
             cand("Z", "8000", 5e9)]

    def test_add_adds_remove_removes_and_file_says_so(self):
        r = run(self.CANDS, override={"CO": {"add": ["Z"], "remove": ["A", "NOPE"]}})
        self.assertEqual(sorted(p["ticker"] for p in r["peers"]), ["B", "C", "Z"])
        mo = r["manual_override"]
        self.assertEqual((mo["add"], mo["remove"], mo["remove_not_in_list"]), (["Z"], ["A"], ["NOPE"]))
        self.assertTrue(mo["file"])

    def test_added_ticker_unknown_to_circle_is_flagged_not_filled(self):
        r = run(self.CANDS, override={"CO": {"add": ["GHOST"], "remove": []}})
        g = [p for p in r["peers"] if p["ticker"] == "GHOST"][0]
        self.assertTrue(g["manual_unverified"])
        self.assertIsNone(g["revenue"])

    def test_without_override_result_is_purely_automatic(self):
        r = run(self.CANDS)
        self.assertIsNone(r["manual_override"])
        self.assertEqual(r, run(self.CANDS, override={"OTHER": {"add": ["Z"], "remove": []}}))

    def test_override_reaches_md(self):
        r = run(self.CANDS, override={"CO": {"add": ["Z"], "remove": ["A"]}})
        self.assertIn("ручная поправка оператора", P.peers_md(AS_OF, [r]))

    def test_override_csv_reader_and_missing_file(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(P.read_override(os.path.join(d, "none.csv")))
            p = os.path.join(d, "o.csv")
            open(p, "w").write("ticker,add,remove\nco,x;y,a\n")
            self.assertEqual(P.read_override(p), {"CO": {"add": ["X", "Y"], "remove": ["A"], "set": None, "missing": {}}})


class TestOverrideSet(unittest.TestCase):
    """Режим «полный список»: заменяет автоматический целиком; пропуски именованы; битый файл -- отказ."""
    CANDS = [cand("CO", "7370", 1e9), cand("A", "7370", 1e9), cand("B", "7370", 1.1e9), cand("C", "7370", 1.2e9),
             cand("Z", "8000", 5e9), cand("Y", "8000", 6e9), cand("NOQ", "8000", 4e9, has_10q=False),
             cand("NOREV", "8000", None)]

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def csv(self, text):
        p = os.path.join(self.d.name, "o.csv")
        open(p, "w", encoding="utf-8").write(text)
        return p

    def test_set_replaces_automatic_list_entirely(self):
        auto = [p["ticker"] for p in run(self.CANDS)["peers"]]
        self.assertTrue(set(auto) & {"A", "B", "C"})
        r = run(self.CANDS, override={"CO": {"add": [], "remove": [], "set": ["Z", "Y"], "missing": {}}})
        self.assertEqual([p["ticker"] for p in r["peers"]], ["Z", "Y"])
        self.assertFalse(set(p["ticker"] for p in r["peers"]) & set(auto))
        mo = r["manual_override"]
        self.assertEqual((mo["mode"], mo["peers"], mo["file"]), ("set", ["Z", "Y"], "config/peers_override.csv"))
        self.assertEqual(mo["source"], "закреплено оператором 18.12.2026")
        self.assertEqual(sorted(mo["automatic_peers_replaced"]), sorted(auto))   # что заменили -- видно

    def test_set_peer_without_data_stays_with_named_reason_not_dropped_not_replaced(self):
        r = run(self.CANDS, override={"CO": {"add": [], "remove": [], "missing": {},
                                             "set": ["Z", "GHOST", "NOQ", "NOREV"]}})
        by = {p["ticker"]: p for p in r["peers"]}
        self.assertEqual(list(by), ["Z", "GHOST", "NOQ", "NOREV"])
        self.assertNotIn("no_data_reason", by["Z"])
        for t, word in (("GHOST", "нет в карте SEC"), ("NOQ", "квартальных"), ("NOREV", "нет выручки")):
            self.assertIsNone(by[t]["revenue"])
            self.assertTrue(by[t]["manual_unverified"])
            self.assertIn(word, by[t]["no_data_reason"])
            self.assertIn(t, r["manual_override"]["no_data"])
        md = P.peers_md(AS_OF, [r])
        self.assertIn("GHOST: нет данных", md)
        self.assertIn("закреплено оператором 18.12.2026, сверка выручки в 2 раза не делалась", md)
        self.assertNotIn("Подобраны автоматически: та же", md)

    def test_fewer_than_three_gets_missing_peers_and_is_not_topped_up(self):
        r = run(self.CANDS, override={"CO": {"add": [], "remove": [], "set": ["Z", "Y"], "missing": {"WBD": "ряд оборван"}}})
        self.assertEqual([p["ticker"] for p in r["peers"]], ["Z", "Y"])          # A/B/C не добраны
        self.assertEqual(r["missing_peers"], [{"ticker": "WBD", "reason": "ряд оборван"}])
        self.assertIn("пропуск WBD: ряд оборван", P.peers_md(AS_OF, [r]))
        r2 = run(self.CANDS, override={"CO": {"add": [], "remove": [], "set": ["Z", "Y"], "missing": {}}})
        self.assertEqual(len(r2["peers"]), 2)
        self.assertEqual(len(r2["missing_peers"]), 1)                          # причина «не указана» -- не пусто
        self.assertIn("не указана", r2["missing_peers"][0]["reason"])
        r3 = run(self.CANDS, override={"CO": {"add": [], "remove": [], "set": ["Z", "Y", "A"], "missing": {}}})
        self.assertEqual(r3["missing_peers"], [])

    def test_set_does_not_touch_other_companies_and_add_remove_still_work(self):
        ov = {"OTHER": {"add": [], "remove": [], "set": ["Z"], "missing": {}}}
        self.assertEqual(run(self.CANDS, override=ov), run(self.CANDS))
        r = run(self.CANDS, override={"CO": {"add": ["Z"], "remove": ["A"], "set": None, "missing": {}}})
        self.assertEqual(sorted(p["ticker"] for p in r["peers"]), ["B", "C", "Z"])
        self.assertNotIn("mode", r["manual_override"])
        self.assertNotIn("missing_peers", r)

    def test_reader_parses_set_and_missing_with_comma_in_reason(self):
        o = P.read_override(self.csv('# комментарий\nticker,add,remove,set,missing\nco,,,x;y,"W: а, б|V: в"\n'))
        self.assertEqual(o, {"CO": {"add": [], "remove": [], "set": ["X", "Y"], "missing": {"W": "а, б", "V": "в"}}})

    def test_broken_or_empty_file_is_named_refusal_not_no_overrides(self):
        bad = ["", "# только комментарий\n", "ticker,add,remove,set,missing\n", "foo,bar\nx,y\n",
               "ticker,set\nCO,A\nCO,B\n",                              # повтор тикера
               "ticker,add,set\nCO,A,B\n",                               # set вместе с add
               "ticker,set\nCO,CO;A\n",                                  # компания в своём списке
               "ticker,set,missing\nCO,A,A: почему\n",                   # и в set, и в missing
               "ticker,set,missing\nCO,A,без-причины\n",                 # пропуск без «ТИКЕР: причина»
               "ticker,set\nCO,A;A\n",                                   # повтор в списке
               "ticker,missing\nCO,W: x\n"]                              # missing без set
        for text in bad:
            with self.assertRaises(P.OverrideError, msg=repr(text)):
                P.read_override(self.csv(text))

    def test_main_stops_on_broken_override_and_writes_no_result(self):
        m = os.path.join(self.d.name, "m.json")
        json.dump(smap(self.CANDS), open(m, "w"))
        out = os.path.join(self.d.name, "out")
        with unittest.mock.patch("builtins.print") as pr:
            rc = P.main(["--as-of", AS_OF, "--tickers", "CO", "--sic-map", m, "--override", self.csv("ticker,set\n"),
                         "--out-dir", out])
        self.assertEqual(rc, 2)
        self.assertIn("не прочитан", " ".join(str(c.args[0]) for c in pr.call_args_list))
        self.assertFalse(os.path.exists(os.path.join(out, "PEERS_%s.json" % AS_OF)))

    def test_main_end_to_end_with_set_writes_mode_and_missing_to_json(self):
        m = os.path.join(self.d.name, "m.json")
        json.dump(smap(self.CANDS), open(m, "w"))
        rc = P.main(["--as-of", AS_OF, "--tickers", "CO", "--sic-map", m, "--out-dir", self.d.name,
                     "--override", self.csv('ticker,set,missing\nCO,Z;Y,"W: нет, замены"\n')])
        self.assertEqual(rc, 0)
        c = json.load(open(os.path.join(self.d.name, "PEERS_%s.json" % AS_OF), encoding="utf-8"))["companies"][0]
        self.assertEqual([p["ticker"] for p in c["peers"]], ["Z", "Y"])
        self.assertEqual(c["manual_override"]["mode"], "set")
        self.assertEqual(c["missing_peers"][0]["reason"], "нет, замены")

    def test_shipped_override_file_parses_and_every_row_has_peers_or_a_reason(self):
        path = os.path.join(os.path.dirname(REPO), "config", "peers_override.csv")
        o = P.read_override(path)                      # битый файл -- OverrideError, тест красный
        self.assertTrue(o)
        with open(path, encoding="utf-8") as f:
            raw = [r for r in __import__("csv").DictReader(
                [ln for ln in f.read().splitlines() if ln.strip() and not ln.lstrip().startswith("#")])]
        tickers = [r["ticker"].strip().upper() for r in raw]
        self.assertEqual(len(tickers), len(set(tickers)))        # тикеры компаний уникальны
        self.assertEqual(sorted(tickers), sorted(o))
        for t, v in o.items():
            self.assertTrue(v["set"] or v["missing"], t)          # >= 1 конкурента или причина пропуска
            if v["set"] and len(v["set"]) < P.MIN_PEERS:
                self.assertTrue(v["missing"], t)

    def test_set_level_and_source_are_operator_set_not_sic(self):
        r = run(self.CANDS, override={"CO": {"add": [], "remove": [], "set": ["Z", "GHOST"], "missing": {}}})
        self.assertEqual(r["level"], "operator_set")
        for p in r["peers"]:
            self.assertEqual(p["source"], {"type": "operator_set", "label": "закреплено оператором 18.12.2026"})
        md = P.peers_md(AS_OF, [r])
        self.assertIn("закреплено оператором 18.12.2026, сверка выручки в 2 раза не делалась", md)
        self.assertNotIn("по первым", md)

    def test_set_applies_when_own_revenue_refused_and_ratio_is_empty_with_reason(self):
        ov = {"CO": {"add": [], "remove": [], "set": ["Z", "Y"], "missing": {}}}
        for co_rev, word in ((29e6, "ниже порога"), (None, "нет выручки компании")):
            cands = [cand("CO", "7370", co_rev), cand("Z", "8000", 5e9), cand("Y", "8000", 6e9)]
            self.assertIn("refusal", run(cands))                          # без закрепления отказ прежний
            r = run(cands, override=ov)
            self.assertNotIn("refusal", r)
            self.assertEqual([p["ticker"] for p in r["peers"]], ["Z", "Y"])
            for p in r["peers"]:
                self.assertIsNone(p["revenue_ratio"])
                self.assertTrue(p["revenue_ratio_reason"].startswith("выручка компании не проверена: "), p)
                self.assertIn(word, p["revenue_ratio_reason"])
                self.assertIsNotNone(p["revenue"])                        # выручка конкурента из SEC остаётся
            self.assertIn(word, r["manual_override"]["automatic_refusal"])
            self.assertEqual(r["level"], "operator_set")

    def test_set_does_not_rescue_unknown_company(self):
        r = run(self.CANDS, ticker="NOPE", override={"NOPE": {"add": [], "remove": [], "set": ["Z"], "missing": {}}})
        self.assertIn("refusal", r)

    def test_empty_ticker_row_with_data_is_refusal_but_blank_row_is_not(self):
        for text in ("ticker,set,missing\n,A;B;C,\n", "ticker,set,missing\n,,W: причина\n", "ticker,add,remove\n,A,\nCO,B,\n"):
            with self.assertRaises(P.OverrideError, msg=repr(text)):
                P.read_override(self.csv(text))
        o = P.read_override(self.csv("ticker,set,missing\n,,\nCO,A;B;C,\n"))
        self.assertEqual(list(o), ["CO"])

    def test_row_for_ticker_not_in_run_is_named_warning_in_output(self):
        m = os.path.join(self.d.name, "m.json")
        json.dump(smap(self.CANDS), open(m, "w"))
        rc = P.main(["--as-of", AS_OF, "--tickers", "CO", "--sic-map", m, "--out-dir", self.d.name,
                     "--override", self.csv("ticker,set\nCO,Z;Y;A\nTYPO,Z;Y;A\n")])
        self.assertEqual(rc, 0)
        doc = json.load(open(os.path.join(self.d.name, "PEERS_%s.json" % AS_OF), encoding="utf-8"))
        self.assertIn("строка файла не применена: TYPO", " ".join(doc["warnings"]))
        self.assertNotIn("CO", " ".join(w for w in doc["warnings"] if "не применена"))
        self.assertIn("строка файла не применена: TYPO", open(os.path.join(self.d.name, "PEERS_%s.md" % AS_OF), encoding="utf-8").read())

    def pinned_world(self):
        ov = {"CO": {"add": [], "remove": [], "set": ["Z", "GHOST"], "missing": {"WBD": "ряд оборван"}}}
        l1 = run(self.CANDS, override=ov)
        sm = smap(self.CANDS)
        by = {c["ticker"]: c for c in self.CANDS}
        named = {"ticker": "CO", "named": [{"ticker": "A", "sentence": "A is a competitor", "accession": "ACC", "matched_by": {}}]}
        graph = {"as_of": AS_OF, "nodes": [], "edges": [
            {"from": "CO", "from_cik": by["CO"]["cik"], "to": t, "to_cik": by[t]["cik"], "accession": "ACC", "quote": "q",
             "sentences": 1, "strength": "strong", "matched_by": {"kind": "name", "key": t}} for t in ("A", "B", "C")]}
        return l1, sm, named, graph

    def test_pinned_list_reaches_v2_and_v3_exactly_and_unmixed(self):
        l1, sm, named, graph = self.pinned_world()
        v2 = P.merge_company("CO", l1, named, sm, 5)
        v3 = P.merge_graph_company("CO", l1, graph, sm, 5)
        for r in (v2, v3):
            self.assertEqual([p["ticker"] for p in r["peers"]], ["Z", "GHOST"])          # ни A/B/C из графа и названных
            for p in r["peers"]:
                self.assertEqual(p["source"], {"type": "operator_set", "label": "закреплено оператором 18.12.2026"})
            self.assertEqual(r["missing_peers"], [{"ticker": "WBD", "reason": "ряд оборван"}])
            self.assertEqual(r["manual_override"], l1["manual_override"])
            self.assertEqual(r["level"], "operator_set")
            self.assertIn("нет в карте SEC", {p["ticker"]: p for p in r["peers"]}["GHOST"]["no_data_reason"])
            self.assertNotIn("refusal", r)
        md2 = P.merged_md(AS_OF, [v2], "x")
        md3 = P.graph_md(AS_OF, [v3], "x")
        for md in (md2, md3):
            self.assertIn("закреплено оператором 18.12.2026, сверка выручки в 2 раза не делалась", md)
            self.assertIn("Пропуск WBD: ряд оборван", md)
            self.assertIn("GHOST", md)

    def test_pinned_with_refused_own_revenue_reaches_v3(self):
        cands = [cand("CO", "7370", 29e6), cand("Z", "8000", 5e9), cand("Y", "8000", 6e9)]
        l1 = run(cands, override={"CO": {"add": [], "remove": [], "set": ["Z", "Y"], "missing": {}}})
        v3 = P.merge_graph_company("CO", l1, {"as_of": AS_OF, "nodes": [], "edges": []}, smap(cands), 5)
        self.assertEqual([p["ticker"] for p in v3["peers"]], ["Z", "Y"])
        self.assertNotIn("refusal", v3)
        self.assertIsNone(v3["peers"][0]["revenue_ratio"])

    def test_company_without_set_is_identical_in_v2_v3_with_or_without_file_for_others(self):
        l1a = run(self.CANDS)
        l1b = run(self.CANDS, override={"OTHER": {"add": [], "remove": [], "set": ["Z"], "missing": {}}})
        sm = smap(self.CANDS)
        graph = {"as_of": AS_OF, "nodes": [], "edges": []}
        self.assertEqual(P.merge_company("CO", l1a, None, sm, 5), P.merge_company("CO", l1b, None, sm, 5))
        self.assertEqual(P.merge_graph_company("CO", l1a, graph, sm, 5), P.merge_graph_company("CO", l1b, graph, sm, 5))
        self.assertNotIn("level", P.merge_graph_company("CO", l1a, graph, sm, 5))


class TestSicMapNoNetwork(unittest.TestCase):
    def setUp(self):
        p = unittest.mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("SEC_USER_AGENT", None)

    def test_with_sic_map_network_is_not_called(self):
        calls = []
        with tempfile.TemporaryDirectory() as d:
            m = os.path.join(d, "m.json")
            json.dump(smap([cand("CO", "7370", 1e9), cand("A", "7370", 1e9)]), open(m, "w"))
            rc = P.main(["--as-of", AS_OF, "--tickers", "CO", "--sic-map", m, "--override", os.path.join(d, "no.csv"),
                         "--out-dir", d], get=lambda u: calls.append(u))
            self.assertEqual(os.listdir(d).count("SIC_MAP_%s.json" % AS_OF), 0)
        # круг не строится заново (ни срезов, ни company_tickers, ни карточек); сверка выручки -- только companyfacts
        self.assertEqual(rc, 0)
        self.assertTrue(calls and all("/companyfacts/" in u for u in calls), calls)

    def test_map_with_higher_threshold_than_requested_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            m = os.path.join(d, "m.json")
            json.dump(smap([cand("CO", "7370", 1e9)], min_revenue=300e6), open(m, "w"))
            self.assertEqual(P.main(["--as-of", AS_OF, "--tickers", "CO", "--sic-map", m, "--min-revenue", "1",
                                     "--out-dir", d]), 2)


class TestSicMapDate(unittest.TestCase):
    def setUp(self):
        p = unittest.mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("SEC_USER_AGENT", None)

    def _run(self, map_as_of):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d:
            m = os.path.join(d, "m.json")
            sm = smap([dict(cand("CO", "7370", 1e9), order=1), dict(cand("A", "7370", 1e9), order=2)])
            if map_as_of is None:
                del sm["as_of"]
            else:
                sm["as_of"] = map_as_of
            json.dump(sm, open(m, "w"))
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = P.main(["--as-of", AS_OF, "--tickers", "CO", "--sic-map", m, "--override", os.path.join(d, "no.csv"),
                             "--out-dir", d])
            doc = json.load(open(os.path.join(d, "PEERS_%s.json" % AS_OF)))
            md = open(os.path.join(d, "PEERS_%s.md" % AS_OF), encoding="utf-8").read()
        return rc, err.getvalue(), doc, md

    def test_map_with_other_date_warns_in_stderr_and_files_but_result_exists(self):
        rc, err, doc, md = self._run("2026-01-01")
        self.assertEqual(rc, 0)
        self.assertIn("2026-01-01", err)
        self.assertEqual(len(doc["warnings"]), 1)
        self.assertIn("2026-01-01", md)
        self.assertEqual([p["ticker"] for p in doc["companies"][0]["peers"]], ["A"])

    def test_map_without_date_warns_too(self):
        rc, err, doc, _ = self._run(None)
        self.assertEqual((rc, len(doc["warnings"])), (0, 1))
        self.assertIn("не указана", err)

    def test_map_with_same_date_is_silent(self):
        rc, err, doc, md = self._run(AS_OF)
        self.assertEqual((rc, err, doc["warnings"]), (0, "", []))
        self.assertNotIn("Предупреждения", md)


class TestMd(unittest.TestCase):
    def test_header_says_revenue_is_last_closed_year_per_company(self):
        self.assertIn("за последний закрытый финансовый год каждой компании (срезы SEC за Y−1 и Y)", P.peers_md(AS_OF, []))

    def test_peer_year_is_not_shown_in_md(self):
        c = [cand("CO", "7370", 1e9)] + [cand("A%d" % i, "7370", 1e9, year=2024) for i in range(3)]
        md = P.peers_md(AS_OF, [run(c)])
        self.assertNotIn("2024", md)

    def test_md_has_a_row_per_company_including_refusals(self):
        c = [cand("CO", "7370", 1e9), cand("A", "7370", 1e9), cand("VOO", None, None)]
        res = [run(c, "CO"), run(c, "VOO"), run(c, "MISSING")]
        md = P.peers_md(AS_OF, res)
        for t in ("CO", "VOO", "MISSING"):
            self.assertEqual(sum(1 for ln in md.splitlines() if ln.startswith("| %s |" % t)), 1, t)
        self.assertIn("не операционная компания", md)


class TestBuildSicMap(unittest.TestCase):
    """Построение круга на поддельном ответе SEC: год среза, приоритет тегов, 10-Q по дате, отказ при сбое сети."""

    def fake(self, frames, fail=None, fail_tag=None):
        calls = []
        tickers = {"0": {"cik_str": 1, "ticker": "CO", "title": "Co"}, "1": {"cik_str": 2, "ticker": "AA", "title": "Aa"},
                   "2": {"cik_str": 3, "ticker": "SM", "title": "Small"}, "3": {"cik_str": 4, "ticker": "FOR", "title": "For"}}
        sub = {1: ("7370", ["10-Q"], ["2026-05-01"]), 2: ("7370", ["10-K", "10-Q"], ["2026-02-01", "2026-12-30"]),
               3: ("7370", ["10-Q"], ["2026-05-01"]), 4: ("7370", ["20-F"], ["2026-03-01"])}

        def get(url):
            calls.append(url)
            if url == P.TICKERS_URL:
                return tickers
            if "/frames/" in url:
                year = url.split("CY")[1][:4]
                tag = url.split("/us-gaap/")[1].split("/")[0]
                if fail and (fail_tag is None or tag == fail_tag):
                    raise fail
                if (tag, year) in frames:
                    return {"data": frames[(tag, year)]}
                e = Exception("404")
                e.code = 404
                raise e
            cik = int(url.split("CIK")[1][:10])
            s, f, d = sub[cik]
            return {"name": "N%d" % cik, "sic": s, "sicDescription": "D", "filings": {"recent": {"form": f, "filingDate": d}}}
        return get, calls

    def test_latest_nonempty_year_tag_priority_and_10q_by_date(self):
        R = "RevenueFromContractWithCustomerExcludingAssessedTax"
        frames = {(R, "2025"): [{"cik": 1, "val": 1000e6, "accn": "A1"}, {"cik": 3, "val": 10e6, "accn": "A3"}],
                  ("Revenues", "2025"): [{"cik": 1, "val": 5e9, "accn": "OTHER"}, {"cik": 2, "val": 900e6, "accn": "A2"},
                                         {"cik": 4, "val": 900e6, "accn": "A4"}]}
        get, calls = self.fake(frames)
        m = P.build_sic_map(get, AS_OF, 300e6, {"CO"})
        by = {c["ticker"]: c for c in m["candidates"]}
        self.assertEqual(m["revenue_years"], [2025, 2026])
        self.assertEqual(by["CO"]["revenue_year"], 2025)
        self.assertEqual((by["CO"]["revenue"], by["CO"]["revenue_tag"], by["CO"]["revenue_accession"]), (1000e6, R, "A1"))
        self.assertTrue(by["CO"]["has_10q"])
        self.assertFalse(by["AA"]["has_10q"])          # 10-Q подан после as-of
        self.assertFalse(by["FOR"]["has_10q"])         # только 20-F
        self.assertNotIn("SM", by)                     # ниже порога и не из списка: карточка не запрашивалась
        self.assertFalse([u for u in calls if "CIK0000000003" in u])

    def test_order_is_the_position_in_company_tickers_and_reaches_the_file(self):
        get, _ = self.fake({("Revenues", "2025"): [{"cik": c, "val": 1e9, "accn": "A%d" % c} for c in (1, 2, 3, 4)]})
        m = P.build_sic_map(get, AS_OF, 300e6, {"CO"})
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(m, f)
            with open(path, encoding="utf-8") as f:
                back = json.load(f)
        self.assertEqual({c["ticker"]: c["order"] for c in back["candidates"]}, {"CO": 0, "AA": 1, "SM": 2, "FOR": 3})
        self.assertTrue(P.has_order(back["candidates"]))

    def test_company_only_in_prev_year_takes_prev_year_and_records_it(self):
        frames = {("Revenues", "2025"): [{"cik": 1, "val": 1000e6, "accn": "P1"}]}
        get, _ = self.fake(frames)
        by = {c["ticker"]: c for c in P.build_sic_map(get, AS_OF, 300e6, {"CO"})["candidates"]}
        self.assertEqual((by["CO"]["revenue"], by["CO"]["revenue_year"], by["CO"]["revenue_accession"]), (1000e6, 2025, "P1"))

    def test_company_in_both_years_takes_the_later_year(self):
        frames = {("Revenues", "2025"): [{"cik": 1, "val": 1000e6, "accn": "P1"}],
                  ("Revenues", "2026"): [{"cik": 1, "val": 1200e6, "accn": "C1"}]}
        get, _ = self.fake(frames)
        by = {c["ticker"]: c for c in P.build_sic_map(get, AS_OF, 300e6, {"CO"})["candidates"]}
        self.assertEqual((by["CO"]["revenue"], by["CO"]["revenue_year"], by["CO"]["revenue_accession"]), (1200e6, 2026, "C1"))

    def test_circle_is_union_of_both_years_and_mixed_years_build_a_list(self):
        frames = {("Revenues", "2025"): [{"cik": 1, "val": 1000e6, "accn": "P1"}],
                  ("Revenues", "2026"): [{"cik": 2, "val": 900e6, "accn": "C2"}, {"cik": 3, "val": 950e6, "accn": "C3"}]}
        get, _ = self.fake(frames)
        m = P.build_sic_map(get, AS_OF, 300e6, {"CO"})
        by = {c["ticker"]: c for c in m["candidates"]}
        self.assertEqual((by["CO"]["revenue_year"], by["SM"]["revenue_year"], by["SM"]["revenue"]), (2025, 2026, 950e6))
        self.assertEqual(sum(1 for c in m["candidates"] if c["ticker"] == "CO"), 1)    # одна компания -- одна запись
        r = P.build_company("CO", m, 5, None)
        self.assertEqual(r["revenue_year"], 2025)
        self.assertTrue(r["peers"])
        for p in r["peers"]:
            self.assertEqual(p["revenue_year"], by[p["ticker"]]["revenue_year"])

    def test_network_failure_is_a_stop_not_an_empty_circle(self):
        get, _ = self.fake({}, fail=RuntimeError("timeout"))
        with self.assertRaises(P.MapError):
            P.build_sic_map(get, AS_OF, 300e6, {"CO"})

    def test_failure_of_a_later_tag_is_a_stop_not_a_partial_circle(self):
        R = "RevenueFromContractWithCustomerExcludingAssessedTax"
        get, _ = self.fake({(R, "2025"): [{"cik": 1, "val": 1000e6, "accn": "A1"}]}, fail=RuntimeError("timeout"), fail_tag="Revenues")
        with self.assertRaises(P.MapError):
            P.build_sic_map(get, AS_OF, 300e6, {"CO"})

    def test_all_years_empty_is_a_stop(self):
        get, _ = self.fake({})
        with self.assertRaises(P.MapError):
            P.build_sic_map(get, AS_OF, 300e6, {"CO"})

    def test_main_without_user_agent_does_not_touch_network(self):
        old = os.environ.pop("SEC_USER_AGENT", None)
        try:
            with tempfile.TemporaryDirectory() as d:
                self.assertEqual(P.main(["--as-of", AS_OF, "--tickers", "CO", "--out-dir", d]), 2)
        finally:
            if old is not None:
                os.environ["SEC_USER_AGENT"] = old


if __name__ == "__main__":
    unittest.main()
