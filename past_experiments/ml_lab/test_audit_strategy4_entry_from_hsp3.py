from pathlib import Path as _Path
import sys as _sys
_repo = _Path(__file__).resolve().parents[2]
_sys.path.append(str(_repo / "past_experiments/forecasting"))

import unittest

from audit_strategy4_entry_from_hsp3 import CoverageInterval, build_episode
from trajectory_features_v2 import SwapEvent


def event(epoch, side, quote, mcap, signature):
    return SwapEvent(
        epoch=epoch, slot=epoch, transaction_index=0, signature=signature,
        side=side, quote_amount=quote, price_quote=mcap / 1_000_000_000.0,
        trader=f"wallet-{signature}",
    )


class EpisodeTests(unittest.TestCase):
    def test_waits_until_all_gate_conditions_pass(self):
        rows = [event(0, "buy", 100, 80_000, "a")]
        rows += [event(t, "buy", 5, 121_000, f"weak-{t}") for t in range(5, 301, 5)]
        rows.append(event(305, "buy", 10_000, 130_000, "trigger"))
        rows.extend(event(t, "buy", 10, 140_000, f"obs-{t}") for t in range(310, 2351, 5))
        episode = build_episode("mint", rows, [CoverageInterval(0, 2400)])
        self.assertIsNotNone(episode)
        self.assertEqual(episode["trigger_epoch"], 305)
        self.assertTrue(episode["coverage"]["observation_complete"])
        self.assertTrue(episode["coverage"]["future_complete"])

    def test_missing_future_is_not_a_negative(self):
        rows = [event(t, "buy", 100, 130_000, str(t)) for t in range(0, 700, 5)]
        episode = build_episode("mint", rows, [CoverageInterval(0, 700)])
        self.assertIsNotNone(episode)
        self.assertEqual(episode["outcome"]["coverage"], "missing_future_coverage")
        self.assertIsNone(episode["outcome"]["category"])


if __name__ == "__main__":
    unittest.main()
