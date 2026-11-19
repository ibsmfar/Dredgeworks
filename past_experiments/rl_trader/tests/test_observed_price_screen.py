from pathlib import Path
from types import SimpleNamespace
import unittest

import numpy as np

from rl_trader.observed_price_screen import screen


class ObservedPriceScreenTests(unittest.TestCase):
    def test_flags_do_not_modify_prices_or_exclude_real_crashes(self):
        features = np.asarray([[.66, np.log1p(.000001), 0],
                               [-.98, np.log1p(20000), 49]], dtype=np.float32)
        original = features.copy()
        trajectory = SimpleNamespace(feature_names=("return_1s", "w5_log_total_usd", "range_1s"),
                                     features=features, timestamps_ms=np.array([1000, 2000]), mint="mint")
        store = SimpleNamespace(root=Path("example"), ids=lambda: ["campaign"],
                                get=lambda identifier, verify_hash: trajectory)
        report = screen(store)
        flags = report["flagged_campaigns"][0]["flags"]
        self.assertEqual(flags["large_jump_with_under_one_cent_five_second_volume"]["count"], 1)
        self.assertEqual(flags["tenfold_mark_jump"]["count"], 1)
        self.assertEqual(report["trajectories"], 1)
        np.testing.assert_array_equal(features, original)
