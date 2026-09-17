import random
import unittest

import numpy as np
import torch

from rl_trader.config import EnvironmentConfig, OBSERVED_EXECUTION
from rl_trader.tests.test_observed_baseline import trajectory
from rl_trader.trainer import rollout_episode


class ScriptedPolicy:
    def eval(self):
        pass

    def greedy_action(self, frame, position, hidden):
        step = hidden or 0
        return (4 if step == 0 else 0), step + 1, None


class EvaluationDiagnosticsTests(unittest.TestCase):
    def test_diagnostics_count_fills_not_flat_decisions_and_preserve_rollout(self):
        t = trajectory()
        cfg = EnvironmentConfig(execution_model=OBSERVED_EXECUTION, decision_interval_seconds=1)
        kwargs = dict(epsilon=0, policy_version='diagnostic-test', device=torch.device('cpu'))
        plain = rollout_episode(t, ScriptedPolicy(), cfg, rng=random.Random(0), **kwargs)
        details = {}
        traced = rollout_episode(t, ScriptedPolicy(), cfg, rng=random.Random(0), diagnostics=details, **kwargs)
        np.testing.assert_array_equal(plain.actions, traced.actions)
        np.testing.assert_array_equal(plain.rewards, traced.rewards)
        self.assertEqual(details['paper_trade_count'], 2)
        self.assertEqual(details['paper_buy_count'], 1)
        self.assertEqual(details['paper_sell_count'], 1)
        self.assertEqual(details['maximum_trade_notional_usd'], 500.)
        self.assertEqual(details['terminal_cash_usd'], 500.)
        self.assertEqual(details['terminal_inventory_value_usd'], 0.)


if __name__ == '__main__':
    unittest.main()
