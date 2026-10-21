"""Run with .venv-ml; no raw archive, fitting or live execution."""
import unittest
import numpy as np
try:
    import lightgbm
except ImportError:
    raise unittest.SkipTest('Net training checks require .venv-ml')
from zeta.research.execution_aware_v2.net_train import eligible,diagnostics


class NetTargets(unittest.TestCase):
    def test_upper_touch_can_be_a_negative_net_target(self):
        d=dict(status=np.array([0,1,2,3]),net=np.array([-.18,-.001,np.nan,np.nan]),y=np.array([1,0,0,0]))
        np.testing.assert_array_equal(eligible(d),[True,True,False,False])
        self.assertEqual(d['net'][eligible(d)][0],-.18)
        self.assertEqual(d['y'][0],1)

    def test_return_diagnostics_are_equal_coin(self):
        d=dict(status=np.array([0,0,1]),net=np.array([-.2,.2,-.01]),ids=np.array([0,0,1]),k=np.array([0,0,0]))
        r=diagnostics(d,np.zeros(3))
        self.assertAlmostEqual(r['equal_coin_actual_mean'],-.005)
        self.assertAlmostEqual(r['equal_coin_mae'],.105)
        self.assertFalse(r['scores_are_probabilities'])


if __name__=='__main__':unittest.main()
