import unittest
import numpy as np
from rl_trader.reversal_learning import make_pairs, features_from_history, causal_reference_actions, pass_score
from rl_trader.counterfactual import rollout_action_policy
from rl_trader.config import EnvironmentConfig, OBSERVED_EXECUTION


class ReversalLearningTests(unittest.TestCase):
    def test_future_changes_do_not_rewrite_features(self):
        p=np.exp(np.arange(480)*.002)
        b=np.full(480,100.)
        s=np.full(480,50.)
        _,before=features_from_history(p,b,s)
        p[200:]*=.01; b[200:]*=10; s[200:]*=.01
        _,after=features_from_history(p,b,s)
        np.testing.assert_array_equal(before[:200],after[:200])

    def test_matched_pairs_not_future_price_labels(self):
        paths,meta=make_pairs('unit',503,8)
        for p,r in zip(paths[::2],paths[1::2]):
            m=meta[p.campaign_id]
            np.testing.assert_array_equal(p.features[:m['turn']],r.features[:m['turn']])
            np.testing.assert_array_equal(p.mark_prices_usd[:m['recovery']],r.mark_prices_usd[:m['recovery']])
            self.assertFalse(np.array_equal(p.features[m['turn']:m['recovery']],r.features[m['turn']:m['recovery']]))
            for name in p.feature_names:
                if 'buy' not in name and 'sell' not in name and 'net_flow' not in name:
                    # Combined total flow agrees to float rounding; price features
                    # are bit-identical in the matched decline.
                    if 'log_total_usd' not in name:
                        i=p.feature_names.index(name)
                        np.testing.assert_array_equal(p.features[:m['recovery'],i],r.features[:m['recovery'],i])

    def test_reference_is_profitable_in_both_classes(self):
        cfg=EnvironmentConfig(execution_model=OBSERVED_EXECUTION,pool_fee_fraction=.003,
            slippage_fraction=.005,network_fee_usd_per_swap=.001)
        for partition,seed,pairs in [('train',503,8),('heldout',607,4)]:
            paths,_=make_pairs(partition,seed,pairs)
            for t in paths:
                actions=causal_reference_actions(t)
                ep=rollout_action_policy(t,cfg,variant='unit',choose_action=lambda i,p:actions[i])
                self.assertGreater(float(ep.rewards.sum()),0)
                self.assertEqual(len(actions),len(ep.actions))

    def test_profit_alone_does_not_pass(self):
        s=dict(reference_mean_log_return=1.,reference_capture=.8,pre_turn_exposure=.8,
            recovery_exposure=.9,late_reversal_exposure=.8,pullback_mean_log_return=.4,
            reversal_mean_log_return=.2)
        self.assertFalse(pass_score(s))
        s['late_reversal_exposure']=.1
        self.assertTrue(pass_score(s))


if __name__=='__main__': unittest.main()
