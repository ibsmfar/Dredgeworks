import unittest
from copy import deepcopy

from rl_trader.corpus_compare import changed_fields, compare
from rl_trader.synthetic import synthetic_trajectory


class CorpusCompareTests(unittest.TestCase):
    def test_identical_then_local_difference(self):
        first = synthetic_trajectory("compare", seconds=60)
        second = deepcopy(first)
        self.assertEqual(changed_fields(first, second), {})
        second.features[2, 0] += 1
        second.features[2, 1] += 1
        second.mark_prices_usd[3] += .01
        difference = changed_fields(first, second)
        self.assertEqual(difference["features"], {"changed_values": 2, "changed_rows": 1})
        self.assertEqual(difference["mark_prices_usd"]["changed_rows"], 1)

    def test_population_and_horizon_must_match(self):
        first = {"results": [{"mint": "a"}], "horizon_seconds": 3600}
        with self.assertRaisesRegex(ValueError, "population"):
            compare(None, None, first, {"results": [{"mint": "b"}]})
        with self.assertRaisesRegex(ValueError, "horizon"):
            compare(None, None, first, {**first, "horizon_seconds": 10800})
