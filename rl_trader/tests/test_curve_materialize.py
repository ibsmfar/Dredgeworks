from dataclasses import replace
import unittest

import numpy as np

from rl_trader.curve_decode import CurveSwap, CurveTransaction
from rl_trader.curve_materialize import OrderedCurve, resolve_tape, find_curve_activation, materialize_curve_campaign
from rl_trader.historical_materialize import BundleTimeline, CandidateSeed, CoverageLedger, HistoricalRetirementConfig


def row(epoch, *, real=50_000., virtual=50_000., supply=1e9, swaps=(), index=0):
    return OrderedCurve(CurveTransaction(f"sig-{epoch}-{index}", epoch * 1000, epoch,
        500e6, real, virtual, supply, tuple(swaps)), index, 1.)


def flow(side, amount, ordinal=0):
    return CurveSwap(ordinal, side, amount / .0002, amount, .0002, "wallet", .01)


def bundle():
    return BundleTimeline(total_supply=1e9, launch_supply_pct=0., wallet_count=0,
        complete_through_epoch=99999, initial_balances={}, balance_events=[])


class CurveMaterializeTests(unittest.TestCase):
    def setUp(self):
        self.seed = CandidateSeed("mint", "pool", 1000, 1100)
        self.coverage = CoverageLedger([(1000, 5000)], [], known_zero_before_epoch=1000)

    def test_atomic_flow_and_virtual_price_recompute_earlier_gate(self):
        atomic = row(1000, swaps=(flow("buy", 11000), flow("sell", 20000, 1)))
        self.assertIsNone(find_curve_activation([atomic], self.seed, self.coverage))
        eligible = row(1001, swaps=(flow("buy", 12000),))
        found = find_curve_activation([atomic, eligible], self.seed, self.coverage)
        self.assertEqual(found.epoch, 1001)
        self.assertEqual(found.market_cap_usd, 200000)
        self.assertLess(found.epoch, self.seed.trigger_epoch)

    def test_unknown_is_not_zero_and_quote_conversion_is_causal(self):
        first = row(1000, virtual=20.)
        second = replace(row(1001, virtual=None, supply=None), quote_conversion_usd=2.)
        resolved = resolve_tape([first, second], self.coverage)
        self.assertEqual(resolved[1].transaction.virtual_quote_reserve_usd, 40.)
        self.assertEqual(resolved[1].transaction.total_supply, 1e9)
        gap = CoverageLedger([(1000, 1001), (1002, 1005)], [])
        after_gap = replace(row(1002, virtual=None, supply=None), quote_conversion_usd=2.)
        resolved = resolve_tape([first, after_gap], gap)
        self.assertIsNone(resolved[1].transaction.virtual_quote_reserve_usd)
        self.assertIsNone(resolved[1].transaction.total_supply)

    def test_duplicates_and_ambiguous_order_fail(self):
        first = row(1000)
        self.assertEqual(len(resolve_tape([first, first], self.coverage)), 1)
        with self.assertRaisesRegex(ValueError, "conflicting duplicate"):
            resolve_tape([first, replace(first, transaction_index=2)], self.coverage)
        with self.assertRaisesRegex(ValueError, "within-slot"):
            resolve_tape([replace(first, transaction_index=-1), row(1000, index=2)], self.coverage)

    def test_final_activation_second_drain_not_resurrected(self):
        activated = row(1000, swaps=(flow("buy", 12000),))
        drained = row(1000, index=1, real=0, virtual=None, supply=None)
        trajectory, info = materialize_curve_campaign(self.seed, [activated, drained],
            self.coverage, bundle(), horizon_end_epoch=1010,
            retirement_config=HistoricalRetirementConfig(seconds_below_floor=3))
        self.assertEqual(info["status"], "terminal")
        self.assertEqual(info["seconds"], 3)
        np.testing.assert_array_equal(trajectory.quote_reserves_usd, 0)
        np.testing.assert_array_equal(trajectory.mark_prices_usd, 0)
        np.testing.assert_array_equal(trajectory.virtual_quote_reserves_usd, 50000)
        self.assertFalse(trajectory.executable_sell.any())

    def test_missing_history_and_nonterminal_tail_are_not_admitted(self):
        activated = row(1400, swaps=(flow("buy", 12000),))
        incomplete = CoverageLedger([(1100, 1500)], [], known_zero_before_epoch=1000)
        trajectory, status = materialize_curve_campaign(self.seed, [activated], incomplete,
            bundle(), horizon_end_epoch=1450)
        self.assertIsNone(trajectory)
        self.assertEqual(status["status"], "missing_pre_activation_coverage")
        trajectory, status = materialize_curve_campaign(self.seed, [activated], self.coverage,
            bundle(), horizon_end_epoch=1450)
        self.assertIsNone(trajectory)
        self.assertEqual(status["status"], "needs_extension")


if __name__ == "__main__":
    unittest.main()
