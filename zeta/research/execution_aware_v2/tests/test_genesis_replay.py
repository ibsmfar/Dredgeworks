import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from zeta.research.execution_aware_v2 import genesis_replay as g
from zeta.research.execution_aware_v2.pipeline import sha


class ChronologicalReplay(unittest.TestCase):
    def fixture(self,root,valid=True):
        source=root/'source';out=root/'out'
        (source/'coins').mkdir(parents=True);(out/'tapes').mkdir(parents=True)
        row=dict(mint='coin',start=1000,end=2000,rows=2)
        np.savez(source/'coins/coin.npz',k=np.array([0,0]))
        # Deep pool: both lots can enter without the 100 bps constraint failing.
        p=np.array([10**15,10**12,0,20,5,0,0])
        pools=np.tile(p,(3,1));valids=np.array([True,True,valid])
        path=out/'tapes/coin.npz'
        np.savez(path,times=np.array([0,1,301]),pools=pools,valid=valids,
            market=np.array([0,1,2]),prices=np.ones(3)*.001,
            signal_age=np.array([0,1]),signal_state=np.array([0,1]))
        path.with_suffix('.json').write_text(json.dumps(dict(sha256=sha(path),fx=100)))
        return source,out,[row]

    def test_closed_lots_reconcile_cash_and_deposits_without_profit_refund(self):
        with tempfile.TemporaryDirectory() as temp:
            source,out,rows=self.fixture(Path(temp))
            with patch.object(g,'SOURCE',source),patch.object(g,'OUT',out):
                r,trades,tl=g.simulate(rows,np.ones(2),1,.5,2039280)
            self.assertEqual(r['counts']['closed'],2)
            self.assertEqual(r['deposits_sol'],.00203928)
            self.assertEqual(r['network_fees_sol'],.00004)
            self.assertTrue(r['cash_reconciled'])
            self.assertEqual(r['unresolved_positions'],0)
            self.assertTrue(all(t['reason']=='timeout' for t in trades))
            self.assertTrue(np.all(np.diff(tl[:,0])>=0))
            self.assertLessEqual(tl[:,2].max(),100)

    def test_unknown_exit_keeps_inventory_and_capital(self):
        with tempfile.TemporaryDirectory() as temp:
            source,out,rows=self.fixture(Path(temp),False)
            with patch.object(g,'SOURCE',source),patch.object(g,'OUT',out):
                r,trades,tl=g.simulate(rows,np.ones(2),1,.5,0)
            self.assertEqual(r['counts']['unresolved_exit'],2)
            self.assertEqual(r['unresolved_positions'],2)
            self.assertEqual(r['committed_acquisition_usd'],2)
            self.assertEqual(r['network_fees_sol'],.00002)
            self.assertEqual(r['realized_net_sol'],0)
            self.assertTrue(r['cash_reconciled'])
            self.assertTrue(all(t['status']=='unresolved_exit_inventory_retained' for t in trades))
