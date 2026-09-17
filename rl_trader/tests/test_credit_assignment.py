import unittest
import numpy as np
from rl_trader.config import EnvironmentConfig, OBSERVED_EXECUTION
from rl_trader.counterfactual import rollout_action_policy
from rl_trader.reversal_learning import make_pairs, causal_reference_actions


class CreditAssignmentTests(unittest.TestCase):
    def test_same_first_buy_opposing_multistep_behaviour_returns(self):
        cfg=EnvironmentConfig(execution_model=OBSERVED_EXECUTION,pool_fee_fraction=.003,
            slippage_fraction=.005,network_fee_usd_per_swap=.001)
        paths,_=make_pairs('credit-unit',503,8)
        for t in paths[1::2]:
            actions=causal_reference_actions(t)
            hold=rollout_action_policy(t,cfg,variant='hold',choose_action=lambda i,p:4)
            exit=rollout_action_policy(t,cfg,variant='exit',choose_action=lambda i,p:actions[i])
            self.assertEqual(hold.actions[0],exit.actions[0])
            self.assertEqual(hold.rewards[0],exit.rewards[0])
            np.testing.assert_array_equal(hold.position_states[:2],exit.position_states[:2])
            self.assertGreater(float(hold.rewards[0]),0)
            self.assertLess(float(hold.rewards[:10].sum()),0)
            self.assertGreater(float(exit.rewards[:10].sum()),0)

    def test_flat_forever_zero_but_flat_now_then_bad_buys_can_lose(self):
        cfg=EnvironmentConfig(execution_model=OBSERVED_EXECUTION,pool_fee_fraction=.003,
            slippage_fraction=.005,network_fee_usd_per_swap=.001)
        paths,_=make_pairs('flat-credit-unit',503,1)
        t=paths[1]
        flat=rollout_action_policy(t,cfg,variant='flat',choose_action=lambda i,p:0)
        later=rollout_action_policy(t,cfg,variant='later',choose_action=lambda i,p:0 if i==0 else 4)
        self.assertEqual(flat.rewards[0],later.rewards[0])
        self.assertEqual(float(flat.rewards.sum()),0)
        self.assertLess(float(later.rewards[:10].sum()),0)


if __name__=='__main__': unittest.main()
