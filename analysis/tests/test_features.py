import unittest

from killtrenches_analysis.features import _trajectory_metrics, launcher_flags


class FeatureTests(unittest.TestCase):
    def test_trajectory_uses_order_for_drawdown(self) -> None:
        metrics = _trajectory_metrics([1.5, 1.2, 2.0], 1.0)
        self.assertAlmostEqual(metrics["price_peak_multiple"], 2.0)
        self.assertAlmostEqual(metrics["price_final_multiple"], 2.0)
        self.assertAlmostEqual(metrics["price_max_drawdown"], 0.2)

    def test_launcher_flags_are_behavioral_categories_not_labels(self) -> None:
        flags = launcher_flags("https://ipfs.io/ipfs/example")
        self.assertEqual(flags["launcher_generic"], 1.0)
        self.assertEqual(flags["launcher_rapidlaunch"], 0.0)


if __name__ == "__main__":
    unittest.main()
