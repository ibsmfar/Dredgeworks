import unittest
from dataclasses import replace
import torch
from .features import Swap
from .quiet import Context,prepare,weights,Forecast,train_coin,evaluate,prior,activity_prior


def swap(t,p=1.,i=0):
    return Swap(str((t,i)),t+1,i,0,t,True,p,1.,100.,int(p*1e9))


def make(swaps,end=900):
    return prepare(lambda:iter([[s] for s in swaps]),'a',0,end,1.)


class QuietTests(unittest.TestCase):
    def setUp(self): torch.set_num_threads(1); torch.manual_seed(7)

    def test_silence_and_tail_coverage(self):
        c=make([swap(0)])
        self.assertEqual(c.audit['quiet_updates'],14)
        self.assertEqual(c.audit['active_labels'],1)
        self.assertEqual(c.audit['quiet_labels'],9)
        self.assertTrue((c.y[c.y!=-100]==2).all())
        torch.testing.assert_close(c.w[c.kinds==0].sum(),torch.tensor(.8))
        torch.testing.assert_close(c.w[c.kinds==1].sum(),torch.tensor(.2))

    def test_rally_before_deadline_and_after_deadline(self):
        self.assertEqual(make([swap(0),swap(240,1.3)]).y[0],4)
        self.assertEqual(make([swap(0),swap(301,1.3)]).y[0],2)
        self.assertEqual(make([swap(0),swap(100,1.5),swap(299,.9)]).y[0],1)
        self.assertEqual(make([swap(0),swap(60,.7)]).y[0],0)

    def test_trade_priority_and_same_second_endpoint(self):
        c=make([swap(0),swap(60),swap(300,1.3),swap(300,.7,1)])
        self.assertEqual(c.kinds[1],0) # no duplicate quiet tick at 60
        self.assertEqual(c.y[0],0) # final transaction at deadline wins

    def test_tick_does_not_mutate_trade_context(self):
        ctx=Context(0,1.)
        ctx.trade([swap(0)])
        x=ctx.quiet(60)[0]
        self.assertEqual(x[0],0); self.assertEqual(x[1],0); self.assertEqual(x[9],0)
        self.assertEqual(ctx.tracked.previous_time,0); self.assertEqual(ctx.tracked.volume,1.)
        y,_=ctx.trade([swap(120)])
        torch.testing.assert_close(y[0,3],torch.log1p(torch.tensor(120.)))
        self.assertEqual(y[0,10],0)

    def test_no_future_input_leakage(self):
        a=make([swap(0),swap(240,1.3)]); b=make([swap(0),swap(240,.5)])
        torch.testing.assert_close(a.x[:4],b.x[:4])
        self.assertNotEqual(a.y[0],b.y[0])

    def test_missing_group_renormalization(self):
        w,n=weights(torch.tensor([0,4]),torch.tensor([0,0]))
        torch.testing.assert_close(w,torch.tensor([.5,.5]))
        w,n=weights(torch.tensor([2,2]),torch.tensor([1,1]))
        torch.testing.assert_close(w,torch.tensor([.5,.5]))

    def test_zero_output_keeps_old_price_age(self):
        zero=replace(swap(120),buy=False,quote_amount=0.,quote_lamports=0)
        c=make([swap(0),zero])
        idx=int(((c.x[:,9]==1)&(c.x[:,5]>0)).nonzero()[0])
        self.assertEqual(c.y[idx],-100)
        torch.testing.assert_close(c.x[idx,10],torch.log1p(torch.tensor(120.)))
        self.assertTrue((c.y[c.y!=-100]==2).all())

    def test_models_learn_and_evaluation_is_frozen(self):
        c=make([swap(0),swap(240,1.3)])
        for kind in ('gru','mlp'):
            model=Forecast(kind); opt=torch.optim.Adam(model.parameters(),lr=.001)
            before={k:v.clone() for k,v in model.state_dict().items()}
            train_coin(model,opt,c)
            self.assertTrue(any(not torch.equal(before[k],v) for k,v in model.state_dict().items()))
            frozen={k:v.clone() for k,v in model.state_dict().items()}
            r=evaluate(model,[c]); self.assertEqual(r['coin_mean']['weighted']['coins'],1)
            for k,v in model.state_dict().items(): torch.testing.assert_close(v,frozen[k])
        self.assertAlmostEqual(float(prior([c]).sum()),1.)

    def test_complete_transaction_only(self):
        a=swap(0); b=replace(a,event_index=1,quote_amount=2.)
        c=prepare(lambda:iter([[a,b]]),'a',0,900,1.)
        self.assertEqual(c.y[0],-100); self.assertEqual(c.y[1],2)

    def test_group_weights_ignore_group_counts(self):
        y=torch.tensor([0]*100+[2]*600)
        k=torch.tensor([0]*100+[1]*600)
        w,_=weights(y,k)
        self.assertAlmostEqual(float(w[k==0].sum()),.8,places=6)
        self.assertAlmostEqual(float(w[k==1].sum()),.2,places=6)

    def test_separate_prior_and_constant_evaluation(self):
        c=make([swap(0),swap(240,1.3)])
        p=activity_prior([c]); self.assertEqual(tuple(p.shape),(2,5))
        torch.testing.assert_close(p.sum(1),torch.ones(2,dtype=torch.float64))
        r=evaluate(None,[c],p)
        self.assertGreater(r['coin_mean']['active']['cross_entropy'],0)

    def test_context_resets_and_adam_steps_once_per_coin(self):
        c=make([swap(0),swap(240,1.3)])
        model=Forecast('gru'); opt=torch.optim.Adam(model.parameters())
        seen=[]
        handle=model.register_forward_pre_hook(lambda m,a:seen.append(a[1]))
        train_coin(model,opt,c); boundary=len(seen); train_coin(model,opt,c)
        handle.remove()
        self.assertIsNone(seen[0]); self.assertIsNone(seen[boundary])
        self.assertEqual({float(s['step']) for s in opt.state.values()},{2.})


if __name__=='__main__': unittest.main()
