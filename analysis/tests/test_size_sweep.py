import unittest

from killtrenches_analysis.size_sweep import ReservePoint, constant_product_round_trip


class SizeSweepTests(unittest.TestCase):
    def test_zero_size_limit_matches_reserve_price_return(self):
        entry = ReservePoint(0, 30.0, 1_000.0, 0.03)
        exit_point = ReservePoint(1, 36.0, 1_000.0, 0.036)
        result, _entry_impact, _exit_impact = constant_product_round_trip(
            0.000001, entry, exit_point, 0.04
        )
        self.assertAlmostEqual(result, 0.16, places=5)

    def test_larger_size_has_worse_round_trip_return(self):
        entry = ReservePoint(0, 30.0, 1_000.0, 0.03)
        exit_point = ReservePoint(1, 36.0, 1_000.0, 0.036)
        small, *_ = constant_product_round_trip(0.01, entry, exit_point, 0.04)
        large, *_ = constant_product_round_trip(1.0, entry, exit_point, 0.04)
        self.assertGreater(small, large)


if __name__ == "__main__":
    unittest.main()
