import unittest
import numpy as np
from .probability_audit import ranking,summary


class ProbabilityTests(unittest.TestCase):
    def test_perfect_reverse_and_tied_scores(self):
        y=np.array([0.,1.]); w=np.ones(2)
        self.assertEqual(ranking(y,np.array([.1,.9]),w)['roc_auc'],1)
        self.assertEqual(ranking(y,np.array([.9,.1]),w)['roc_auc'],0)
        r=ranking(y,np.array([.5,.5]),w)
        self.assertEqual(r['roc_auc'],.5); self.assertEqual(r['average_precision'],.5)

    def test_equal_coin_weight_and_frozen_cutoff(self):
        r=summary(np.array([1.,0.,0.,0.]),np.array([.8,.2,.2,.2]),np.array([0,1,1,1]),.7)
        self.assertAlmostEqual(r['observed_rate'],.5)
        self.assertAlmostEqual(r['high_score_group']['mass'],.5)
        self.assertEqual(r['high_score_group']['observed_rate'],1)


if __name__=='__main__': unittest.main()
