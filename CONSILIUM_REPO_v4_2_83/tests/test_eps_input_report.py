"""Отчёт #956 (tools/eps_input_report.py): классификация «было → стало» -- свойства, не тикеры."""
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "tools"))
import eps_input_report as E    # noqa: E402


def S(**k):
    d = {"answer": "Ждать", "engine": "A", "refusal": None, "refusal_code": None, "V": 10.0, "buy": 7.0, "e0": 1.0}
    d.update(k)
    return d


class TestClassify(unittest.TestCase):
    def test_same_numbers_same_answer_is_same(self):
        self.assertEqual(E.classify(S(), S()), E.CH_SAME)

    def test_changed_answer_or_engine_or_refusal_is_answer_even_if_numbers_equal(self):
        for b in (S(answer="Покупать"), S(engine="B"), S(refusal="причина")):
            self.assertEqual(E.classify(S(), b), E.CH_ANSWER)

    def test_only_numbers_changed(self):
        for b in (S(V=11.0), S(buy=6.0), S(e0=1.1)):
            self.assertEqual(E.classify(S(), b), E.CH_NUMBERS)

    def test_no_prices_is_never_reported_as_nothing_changed(self):
        n = S(answer="цены закрытия не получены", refusal="цены закрытия не получены", refusal_code="NO_PRICES", V=None, buy=None, e0=None)
        self.assertEqual(E.classify(n, n), E.CH_NO_PRICE)

    def test_the_refusal_text_is_printed_once(self):
        self.assertEqual(E.ans_text(S(answer="не рассчитано: x", refusal="не рассчитано: x")), "не рассчитано: x")
        self.assertEqual(E.ans_text(S(answer="Спекулятивная", refusal="почему")), "Спекулятивная (почему)")


if __name__ == "__main__":
    unittest.main()
