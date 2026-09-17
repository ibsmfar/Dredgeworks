import unittest
import numpy as np

from rl_trader.controlled_learning import make_paths, price_features, passes
from rl_trader.config import EnvironmentConfig, OBSERVED_EXECUTION
from rl_trader.counterfactual import rollout_action_policy


class ControlledLearningTests(unittest.TestCase):
    def test_prefix_is_independent_of_future(self):
        prices = np.exp(np.arange(360) * .002)
        _, before = price_features(prices)
        prices[100:] *= .01
        _, after = price_features(prices)
        np.testing.assert_array_equal(before[:100], after[:100])

    def test_synthetic_partitions_and_price_contract(self):
        train, heldout = make_paths('train', 301), make_paths('heldout', 401)
        self.assertFalse({t.mint for t in train} & {t.mint for t in heldout})
        self.assertEqual(len(train[0].feature_names), 134)
        for t in train + heldout:
            t.validate()
            np.testing.assert_array_equal(t.mark_prices_usd, t.buy_prices_usd)
            self.assertEqual(t.source, 'synthetic')
        self.assertFalse(np.array_equal(train[0].features, heldout[0].features))

    def test_known_profitable_causal_reference_and_flat_control(self):
        config = EnvironmentConfig(execution_model=OBSERVED_EXECUTION,
            pool_fee_fraction=.003, slippage_fraction=.005, network_fee_usd_per_swap=.001)
        for t in make_paths('test', 301):
            flat = rollout_action_policy(t, config, variant='flat', choose_action=lambda i,p: 0)
            full = rollout_action_policy(t, config, variant='full', choose_action=lambda i,p: 4)
            self.assertEqual(float(flat.rewards.sum()), 0)
            self.assertEqual(full.rewards.sum() > 0, t.mark_prices_usd[29] > t.mark_prices_usd[0])
            self.assertGreater(len(full.actions), 10)

    def test_aggregate_gain_cannot_hide_bad_falling_behaviour(self):
        score = dict(opportunity_capture=.9, rising_mean_target=.9,
                     falling_mean_target=.1, falling_mean_return=-.1)
        self.assertFalse(passes(score))
        score['falling_mean_return'] = -.02
        self.assertTrue(passes(score))


if __name__ == '__main__':
    unittest.main()
