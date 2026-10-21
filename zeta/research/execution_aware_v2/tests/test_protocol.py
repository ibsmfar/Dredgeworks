import unittest
from zeta.research.execution_aware_v2.protocol import Timing,VARIANTS,buy_can_fill,net_return
class Contract(unittest.TestCase):
 def test_variant_is_only_stop_change(self):
  self.assertEqual([v.stop_loss for v in VARIANTS],[-.10,-.05]);self.assertEqual(VARIANTS[0].take_profit,VARIANTS[1].take_profit);self.assertEqual(VARIANTS[0].holding_seconds,VARIANTS[1].holding_seconds)
 def test_distinct_causal_clocks(self):
  t=Timing('test',.8,.9,'test',.2)
  self.assertEqual(t.entry_at(100),100.8);self.assertAlmostEqual(t.exit_at(t.detect_at(110)),111.1)
  with self.assertRaises(ValueError):Timing('unknown',.8,.9,'test').detect_at(110)
 def test_slippage_is_constraint_not_haircut(self):
  self.assertTrue(buy_can_fill(990,1000));self.assertFalse(buy_can_fill(989,1000));self.assertFalse(buy_can_fill(0,1000))
 def test_fees_not_deposits_or_duplicate_amm(self):
  # Proceeds already reflect all swap mechanics. Two successful 10k fees.
  self.assertAlmostEqual(net_return(1000000,1200000,20000),.18)
  self.assertAlmostEqual(net_return(1000000,0,20000),-1.02)
if __name__=='__main__':unittest.main()
