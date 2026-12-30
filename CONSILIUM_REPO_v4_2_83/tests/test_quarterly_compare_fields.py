"""#1410 tools/quarterly_facts.py compare_fields -- сверка нового прогона с прежними файлами. БЕЗ сети."""
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_quarterly_facts as T   # noqa: E402

Q = T.Q


def num(v, accn="A-1"):
    return {"value": v, "accn": accn}


def ref(why="нет факта"):
    return {"refusal": {"reason": why}}


def write(d, name, fields_by_q, as_of):
    qs = [{"period_end": e, "fields": f} for e, f in fields_by_q.items()]
    with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
        json.dump({"ticker": "X", "as_of": as_of, "quarters": qs}, fh)


class TestCompare(unittest.TestCase):
    def run_cmp(self, old, new):
        d = tempfile.mkdtemp()
        write(d, "X_2026-12-19.json", old, "2026-12-19")
        write(d, "X_2026-12-30.json", new, "2026-12-30")
        return Q.compare_fields(d, d, "2026-12-30", ["X"])

    def test_property_every_old_number_lands_in_exactly_one_bucket_and_changed_carries_both_accns(self):
        old = {"2026-03-31": {"revenue": num(10), "cash": num(5), "equity": ref(), "ocf": num(3)},
               "2026-06-30": {"revenue": num(11)}}
        new = {"2026-03-31": {"revenue": num(10), "cash": num(6, "B-2"), "equity": num(7), "ocf": ref("пропал тег")},
               "2026-09-30": {"revenue": num(12)}}
        r = self.run_cmp(old, new)
        p = r["per_field"]
        self.assertEqual((p["revenue"]["same"], p["revenue"]["vanished"], p["revenue"]["appeared"]), (1, 1, 1))
        self.assertEqual(r["changed"], [("X", "2026-03-31", "cash", 5, 6, "A-1", "B-2")])
        self.assertEqual([x[:3] for x in r["vanished"]], [("X", "2026-03-31", "ocf"), ("X", "2026-06-30", "revenue")])
        self.assertIn("пропал тег", r["vanished"][0][3])
        self.assertEqual(p["equity"]["appeared"], 1)
        old_nums = sum(1 for q in old.values() for c in q.values() if "value" in c)
        self.assertEqual(old_nums, sum(v["same"] + v["changed"] + v["vanished"] for v in p.values()))

    def test_property_a_new_file_with_a_refusal_in_place_of_a_number_is_never_counted_as_same(self):
        r = self.run_cmp({"2026-03-31": {"revenue": num(10)}}, {"2026-03-31": {"revenue": ref()}})
        self.assertEqual(r["per_field"]["revenue"]["same"], 0)
        self.assertEqual(len(r["vanished"]), 1)

    def test_property_a_company_that_vanished_as_a_whole_is_counted_as_a_company_apart_from_cells(self):
        d = tempfile.mkdtemp()
        write(d, "X_2026-12-19.json", {"2026-03-31": {"revenue": num(10), "cash": num(5)}}, "2026-12-19")
        with open(os.path.join(d, "X_2026-12-30.json"), "w", encoding="utf-8") as fh:
            json.dump({"ticker": "X", "as_of": "2026-12-30", "company_refusal": {"reason": "неизвестный тикер"}, "quarters": []}, fh)
        write(d, "Y_2026-12-19.json", {"2026-03-31": {"revenue": num(10)}}, "2026-12-19")
        write(d, "Y_2026-12-30.json", {"2026-03-31": {"revenue": ref("пропал тег")}}, "2026-12-30")
        r = Q.compare_fields(d, d, "2026-12-30", ["X", "Y"])
        self.assertEqual(r["vanished_companies"], ["X"])                    # компания Y осталась, пропала только клетка
        out = os.path.join(d, "C.md")
        Q.compare_all_main(["--dir", d, "--new-date", "2026-12-30", "--tickers", "X,Y", "--out", out])
        txt = open(out, encoding="utf-8").read()
        self.assertIn("Итого пропало: 1 клеток и 1 компаний целиком (X)", txt)


if __name__ == "__main__":
    unittest.main()
