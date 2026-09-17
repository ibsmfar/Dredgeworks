from dataclasses import replace
import unittest
import numpy as np

from rl_trader.config import EnvironmentConfig, OBSERVED_EXECUTION, OBSERVED_SCHEMA, OBSERVED_CLEAN_SCHEMA
from rl_trader.environment import ReplayEnvironment
from rl_trader.observed_environment import ObservedPriceEnvironment
from rl_trader.observed_materialize import materialize_observed_campaign
from rl_trader.synthetic import synthetic_trajectory
from rl_trader.tests.test_curve_materialize import row, flow, bundle
from rl_trader.historical_materialize import CandidateSeed, CoverageLedger
from rl_trader.corpus_audit import check_trajectory


def trajectory():
    t = synthetic_trajectory("observed-test", seconds=8)
    t.feature_schema_version = OBSERVED_SCHEMA
    t.features = np.delete(t.features, 20, axis=1)
    t.feature_names = t.feature_names[:20] + t.feature_names[21:]
    t.virtual_quote_reserves_usd = None
    t.mark_prices_usd[:] = 1.
    t.buy_prices_usd[:] = t.sell_prices_usd[:] = 1.
    t.quote_reserves_usd[:] = 100000.
    t.executable_buy[:] = t.executable_sell[:] = True
    return t


class ObservedBaselineTests(unittest.TestCase):
    def test_dust_keeps_activity_but_not_false_price_jump_or_fill(self):
        seed = CandidateSeed("mint", "pool", 1000, 1000)
        activated = row(1000, virtual=None, supply=None, swaps=(flow("buy", 12000),))
        collapse = row(1001, virtual=None, supply=None,
                       swaps=(replace(flow("sell", 100), execution_price_usd=.00002),))
        dust = row(1002, virtual=None, supply=None,
                   swaps=(replace(flow("buy", .000001), execution_price_usd=10., price_usable=False),
                          replace(flow("sell", 1), ordinal=1, quote_usd=0., execution_price_usd=0., price_usable=False)))
        t, status = materialize_observed_campaign(seed, [activated, collapse, dust],
            CoverageLedger([(1000, 1500)], [], known_zero_before_epoch=1000), bundle(),
            horizon_end_epoch=1500, price_quality=True)
        self.assertEqual(t.feature_schema_version, OBSERVED_CLEAN_SCHEMA)
        np.testing.assert_array_equal(t.mark_prices_usd, .00002)
        self.assertFalse(t.executable_buy[1])
        self.assertEqual(t.features[1, t.feature_names.index("price_stale")], 1)
        self.assertEqual(t.features[1, t.feature_names.index("range_1s")], 0)
        self.assertAlmostEqual(t.features[1, t.feature_names.index("w5_log_trade_count")], np.log1p(3), places=6)
        check_trajectory(t)
        env = ReplayEnvironment(t, EnvironmentConfig(execution_model=OBSERVED_EXECUTION))
        self.assertIsInstance(env, ObservedPriceEnvironment)
        with self.assertRaisesRegex(ValueError, "price-quality schema"):
            materialize_observed_campaign(seed, [activated, collapse, dust],
                CoverageLedger([(1000, 1500)], [], known_zero_before_epoch=1000), bundle(), horizon_end_epoch=1500)

    def config(self, **kwargs):
        return EnvironmentConfig(execution_model=OBSERVED_EXECUTION, decision_interval_seconds=1, **kwargs)

    def test_next_trade_not_decision_price(self):
        t = trajectory()
        t.mark_prices_usd[1:] = 2.
        env = ReplayEnvironment(t, self.config())
        self.assertIsInstance(env, ObservedPriceEnvironment)
        result = env.step(4)
        self.assertEqual(env.tokens, 250.)
        self.assertEqual(result.info["equity_after"], 500.)
        self.assertGreater(result.info["fill_timestamp_ms"], result.info["timestamp_ms"])

    def test_no_trade_means_no_fill_and_terminal_inventory_is_not_faked_sale(self):
        t = trajectory()
        t.executable_buy[1] = t.executable_sell[1] = False
        t.buy_prices_usd[1] = t.sell_prices_usd[1] = 0.
        env = ReplayEnvironment(t, self.config())
        self.assertFalse(env.step(4).info["filled"])
        self.assertEqual(env.tokens, 0.)
        result = env.step(4)
        while not result.done:
            result = env.step(4)
        self.assertTrue(result.info["terminal_inventory_mark_only"])
        self.assertEqual(result.info["terminal_cash_usd"], 0.)

    def test_costs_hurt_roundtrip_and_liquidity_caps_size(self):
        env = ReplayEnvironment(trajectory(), self.config(pool_fee_fraction=.003, slippage_fraction=.005))
        env.step(4)
        tokens = env.tokens
        held = env.step(4)
        self.assertEqual(held.info["traded_usd"], 0.)
        self.assertEqual(env.tokens, tokens)
        result = env.step(0)
        self.assertLess(result.info["equity_after"], 500.)
        t = trajectory()
        t.quote_reserves_usd[:] = 1000.
        env = ReplayEnvironment(t, self.config(max_trade_to_quote_reserve=.05))
        self.assertFalse(env.step(4).info["filled"])
        self.assertEqual(env.tokens, 50.)

    def test_materialize_uses_actual_swaps_without_virtual_state(self):
        seed = CandidateSeed("mint", "pool", 1000, 1000)
        activated = row(1000, virtual=None, supply=None, swaps=(flow("buy", 12000),))
        collapse = row(1001, virtual=None, supply=None,
                       swaps=(replace(flow("sell", 100), execution_price_usd=.00002),))
        t, status = materialize_observed_campaign(seed, [activated, collapse],
            CoverageLedger([(1000, 1500)], [], known_zero_before_epoch=1000), bundle(), horizon_end_epoch=1500)
        self.assertEqual(status["status"], "terminal")
        self.assertEqual(t.feature_schema_version, OBSERVED_SCHEMA)
        self.assertEqual(t.features.shape[1], 134)
        self.assertIsNone(t.virtual_quote_reserves_usd)
        np.testing.assert_array_equal(t.mark_prices_usd, .00002)
        self.assertEqual(t.executable_buy.sum(), 1)
        check_trajectory(t)
        t.mark_prices_usd[-1] *= 2
        with self.assertRaisesRegex(ValueError, "price feature|without a new swap"):
            check_trajectory(t)


if __name__ == "__main__":
    unittest.main()
