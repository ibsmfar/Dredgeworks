import random
import unittest
import numpy as np
import torch
from rl_trader.config import AgentConfig,EnvironmentConfig,OBSERVED_EXECUTION
from rl_trader.environment import POSITION_FEATURE_NAMES
from rl_trader.model import RecurrentDistributionalQ
from rl_trader.reversal_learning import make_pairs
from rl_trader.trainer import rollout_episode
from rl_trader.frozen_action_trace import traced_rollout


class TraceTests(unittest.TestCase):
    def test_exact_rollout_parity(self):
        torch.set_num_threads(1)
        paths,_=make_pairs('trace-unit',503,1)
        t=paths[0]
        model=RecurrentDistributionalQ(len(t.feature_names),len(POSITION_FEATURE_NAMES),5,
            AgentConfig(feature_hidden=8,recurrent_hidden=12,position_hidden=4,quantiles=7))
        cfg=EnvironmentConfig(execution_model=OBSERVED_EXECUTION)
        a,b={},{}
        kwargs=dict(epsilon=1.,policy_version='unit',device=torch.device('cpu'))
        expected=rollout_episode(t,model,cfg,rng=random.Random(1),diagnostics=a,**kwargs)
        actual,events=traced_rollout(t,model,cfg,rng=random.Random(1),diagnostics=b,**kwargs)
        np.testing.assert_array_equal(expected.actions,actual.actions)
        np.testing.assert_array_equal(expected.rewards,actual.rewards)
        self.assertEqual(a,b)
        self.assertEqual(len(events),len(actual.actions))
        self.assertEqual(sum(e['traded_usd']>0 for e in events),a['paper_trade_count'])
        self.assertEqual(sum(e['traded_usd']>0 and e['token_change']>0 for e in events),a['paper_buy_count'])


if __name__=='__main__': unittest.main()
