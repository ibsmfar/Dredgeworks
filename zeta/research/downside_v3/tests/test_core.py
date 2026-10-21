import unittest
import numpy as np
from zeta.research.downside_v3.core import multipliers,training_weights,base_weights,window_worst
class Contracts(unittest.TestCase):
 def test_four_seconds_includes_boundary_and_crossing(self):
  t=np.array([0,1,1,4,5,6]);p=np.array([0,-.08,-.12,-.15,-.25,-.9])
  self.assertEqual(window_worst(t,p,2),-.25)
 def test_no_prior_same_second_contamination(self):
  self.assertEqual(window_worst(np.array([1,1,2,5]),np.array([-.9,-.11,-.13,-.14]),1),-.14)
 def test_severity_only_stop(self):
  w=multipliers(np.array([-1,-1,1,0]),np.array([-.1,-.25,np.nan,np.nan]))
  np.testing.assert_allclose(w,[1,1+2.5*np.log(2.5),1,1])
 def test_unknown_not_invented(self):
  with self.assertRaises(ValueError):multipliers([-1],[np.nan])
 def test_normalization_retains_coin_kind_mass(self):
  ids=np.array([0,0,0,1,1,1]);k=np.array([0,0,1,0,0,1]);s=np.array([10,1,2,1,1,1])
  w=training_weights(ids,k,s,True);base=base_weights(ids,k)*3
  for i in (0,1):
   for kind in (0,1):self.assertAlmostEqual(w[(ids==i)&(k==kind)].sum(),base[(ids==i)&(k==kind)].sum())
  self.assertGreater(w[0],w[1])
 def test_unnormalized_increases_dangerous_coin_mass(self):
  ids=np.array([0,0,1,1]);k=np.zeros(4,int);w=training_weights(ids,k,[8,1,1,1],False)
  self.assertGreater(w[:2].sum(),w[2:].sum())
if __name__=='__main__':unittest.main()
