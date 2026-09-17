import tempfile
import unittest
from pathlib import Path

import numpy as np

from rl_trader.config import EnvironmentConfig
from rl_trader.environment import ReplayEnvironment
from rl_trader.execution import (constant_product_buy_with_quote,
                                 constant_product_sell_tokens, liquidatable_sell_tokens)
from rl_trader.synthetic import synthetic_trajectory
from rl_trader.trajectory import TrajectoryStore


def curve_trajectory():
    result = synthetic_trajectory("virtual-test", seconds=8)
    result.token_reserves[:] = 1000
    result.quote_reserves_usd[:] = 100
    result.virtual_quote_reserves_usd[:] = 900
    result.mark_prices_usd[:] = 1
    return result


class VirtualCurveTests(unittest.TestCase):
    def test_virtual_curve_does_not_create_withdrawable_money(self):
        quote = constant_product_buy_with_quote(100, 1000, 100, virtual_quote_reserve_usd=900)
        self.assertAlmostEqual(quote.output_amount, 1000 * 100 / 1100)
        self.assertIsNone(constant_product_sell_tokens(500, 1000, 100, virtual_quote_reserve_usd=900))
        partial = liquidatable_sell_tokens(500, 1000, 100, virtual_quote_reserve_usd=900)
        self.assertAlmostEqual(partial.output_amount, 100)
        self.assertAlmostEqual(partial.input_amount, 1000 / 9)
        negative = constant_product_sell_tokens(100, 1000, 100, virtual_quote_reserve_usd=-50)
        self.assertAlmostEqual(negative.output_amount, 50 * 100 / 1100)

    def test_same_target_holds_and_roundtrip_does_not_invent_profit(self):
        env = ReplayEnvironment(curve_trajectory(), EnvironmentConfig(
            starting_equity_usd=100, decision_interval_seconds=1))
        first = env.step(4)
        self.assertAlmostEqual(env.cash, 0)
        self.assertAlmostEqual(first.info["equity_after"], 100)
        held_tokens = env.tokens
        held = env.step(4)
        self.assertEqual(held.info["traded_usd"], 0)
        self.assertEqual(env.tokens, held_tokens)
        sold = env.step(0)
        self.assertAlmostEqual(sold.info["equity_after"], 100)
        self.assertAlmostEqual(env.cash, 100)
        self.assertAlmostEqual(env.tokens, 0)

    def test_partial_sale_cannot_drain_same_cash_again(self):
        env = ReplayEnvironment(curve_trajectory(), EnvironmentConfig(decision_interval_seconds=1))
        env.cash = 0
        env.tokens = 500
        result = env.step(0)
        self.assertFalse(result.info["filled"])
        self.assertAlmostEqual(env.cash, 100)
        self.assertGreater(env.tokens, 0)
        self.assertAlmostEqual(result.info["equity_after"], 100)
        while not result.done:
            result = env.step(0)
            self.assertAlmostEqual(result.info["equity_after"], 100)
        self.assertTrue(result.info["forced_liquidation_failed"])
        self.assertGreater(result.info["written_off_tokens"], 0)

    def test_external_drain_also_removes_simulated_deposit(self):
        trajectory = curve_trajectory()
        trajectory.quote_reserves_usd[1:] = 0
        trajectory.mark_prices_usd[1:] = 0
        trajectory.buy_prices_usd[1:] = 0
        trajectory.sell_prices_usd[1:] = 0
        trajectory.executable_buy[1:] = False
        trajectory.executable_sell[1:] = False
        env = ReplayEnvironment(trajectory, EnvironmentConfig(
            starting_equity_usd=100, decision_interval_seconds=1))
        result = env.step(4)
        self.assertEqual(result.info["equity_after"], env.config.bankruptcy_equity_floor_usd)
        self.assertEqual(env._curve_quote, 0)

    def test_store_retains_virtual_reserves_and_rejects_unknown(self):
        trajectory = curve_trajectory()
        with tempfile.TemporaryDirectory() as root:
            store = TrajectoryStore(Path(root))
            store.put(trajectory)
            np.testing.assert_array_equal(store.get(trajectory.campaign_id).virtual_quote_reserves_usd,
                                          trajectory.virtual_quote_reserves_usd)
            store.close()
        trajectory.virtual_quote_reserves_usd = None
        with self.assertRaisesRegex(ValueError, "explicit virtual"):
            trajectory.validate()
