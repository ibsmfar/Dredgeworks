"""Diagnostic invariants: chronology, causal summaries, graph span and raw labels."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
import torch
from .quiet import prepare
from .features import Swap
from .triage import recut,recent,add_recent,raw_reference,cache_audit,DiagnosticGRU,train_one,setup

def fixture(mint='a',start=0):
    times=[0,60,60,120,180,240,301,360,480,600]
    prices=[1,1.1,1.2,.7,1.3,1.5,.6,.9,1.4,.8]
    txs=[[Swap(str(i),i,0,0,start+t,i%2==0,p,1.,100.,int(p*1e9))] for i,(t,p) in enumerate(zip(times,prices))]
    # Chain order exists even for multiple same-clock transactions.
    return prepare(lambda:iter(txs),mint,start,start+1000,1.),txs

class TriageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): setup()

    def setUp(self): torch.set_num_threads(1)

    def test_thread_setup_can_be_reused_for_queued_treatment(self):
        setup(); setup()
        self.assertEqual(torch.get_num_interop_threads(),1)

    def test_recent_is_causal_including_same_timestamp(self):
        c,_=fixture(); z=recent(c)
        for n in (1,2,3,5):
            short=replace(c,x=c.x[:n],y=c.y[:n])
            torch.testing.assert_close(recent(short),z[:n],rtol=0,atol=0)
        changed=c.x.clone(); changed[4:,1]=20; changed[4:,7]=10
        torch.testing.assert_close(recent(replace(c,x=changed))[:4],z[:4],rtol=0,atol=0)
        self.assertAlmostEqual(float(z[1,0]),__import__('math').log1p(2.1),places=5)

    def test_recut_preserves_complete_original_chunks_and_forward_memory(self):
        c,_=fixture(); m=recut(c); boundaries={b for a,b in c.cuts}
        self.assertTrue(all(b in boundaries for a,b in m.cuts)); self.assertLess(len(m.cuts),len(c.cuts))
        torch.manual_seed(7); model=DiagnosticGRU(); h=None; pieces=[]
        for x,*_ in c.batches(): z,h=model(x,h); pieces.append(z)
        h=None; joined=[]
        for x,*_ in m.batches(): z,h=model(x,h); joined.append(z)
        torch.testing.assert_close(torch.cat(pieces),torch.cat(joined),rtol=1e-5,atol=1e-6)
        self.assertIs(c.y,m.y); self.assertIs(c.w,m.w)

    def test_raw_reference_and_independent_labels(self):
        c,txs=fixture(); source=SimpleNamespace(graduation=0,coverage_end=1000,transactions=lambda:iter(txs))
        x,y,k,n=raw_reference(source,1.)
        torch.testing.assert_close(x,c.x,rtol=2e-6,atol=2e-6); self.assertTrue(torch.equal(y,c.y)); self.assertTrue(torch.equal(k,c.kinds))
        self.assertEqual(cache_audit(c)['float_boundary_mismatches'],0)
        bad=c.y.clone(); i=int(torch.nonzero(bad!=-100)[0]); bad[i]=(bad[i]+1)%5
        with self.assertRaises(ValueError): cache_audit(replace(c,y=bad))

    def test_one_optimizer_update_and_detach_treatment_changes_gradient(self):
        c,_=fixture(); torch.manual_seed(9); a=DiagnosticGRU(); b=DiagnosticGRU(); b.load_state_dict(a.state_dict())
        oa=torch.optim.Adam(a.parameters(),lr=.001); ob=torch.optim.Adam(b.parameters(),lr=.001)
        train_one(a,oa,c); train_one(b,ob,recut(c))
        self.assertTrue(all(int(v['step'])==1 for v in oa.state.values()))
        self.assertTrue(all(int(v['step'])==1 for v in ob.state.values()))
        self.assertTrue(any(not torch.equal(a.state_dict()[k],b.state_dict()[k]) for k in a.state_dict()))

    def test_extra_scaler_ignores_validation_and_keeps_original_channels(self):
        c,_=fixture(); v,_=fixture('v',2000); data={'train':[c],'validation':[v]}
        first,scaler=add_recent(data); xx=v.x.clone(); xx[:,1]+=10
        _,other=add_recent({'train':[c],'validation':[replace(v,x=xx)]})
        self.assertEqual(scaler,other); self.assertEqual(first['train'][0].x.shape[1],14)
        torch.testing.assert_close(first['train'][0].x[:,:11],c.x,rtol=0,atol=0)

if __name__=='__main__': unittest.main()
