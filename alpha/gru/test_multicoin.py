import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import torch
from .model import AlphaGRU
from .multicoin import Coin,Settings,Trainer,train_coin,evaluate,train_prior,validate_splits


def coin(name,start=0,n=3,target=1):
    x=torch.zeros(1,n,9); x[:,:,0]=1
    return Coin(name,start,start+10,n,name,lambda:iter([(x,torch.full((n,),target,dtype=torch.long),name)]))


class Independent(torch.nn.Module):
    def __init__(self):
        super().__init__(); self.head=torch.nn.Linear(9,5)
    def forward(self,x,hidden=None):
        return self.head(x),torch.zeros(1,1,1),None


class MultiCoinTests(unittest.TestCase):
    def setUp(self):
        torch.set_num_threads(1); torch.manual_seed(7)

    def test_equal_coin_gradient_despite_row_count(self):
        a=Independent(); b=Independent(); b.load_state_dict(a.state_dict())
        train_coin(a,torch.optim.SGD(a.parameters(),lr=.1),coin('a',n=1),100.)
        original=coin('b',n=40)
        x,y,d=next(original.batches())
        split=Coin('b',0,10,40,d,lambda:iter([(x[:,:10],y[:10],d),(x[:,10:],y[10:],d)]))
        train_coin(b,torch.optim.SGD(b.parameters(),lr=.1),split,100.)
        for p,q in zip(a.parameters(),b.parameters()): torch.testing.assert_close(p,q)

    def test_prior_is_coin_balanced(self):
        prior=train_prior([coin('a',n=1,target=0),coin('b',n=100,target=4)])
        self.assertAlmostEqual(float(prior[0]),.5)
        self.assertAlmostEqual(float(prior[4]),.5)

    def test_unscorable_coin_retained_without_update_or_fabricated_score(self):
        base=coin('quiet',target=-100)
        quiet=Coin(base.mint,base.start,base.end,0,base.digest,base.batches)
        model=AlphaGRU(); opt=torch.optim.Adam(model.parameters())
        before={k:v.clone() for k,v in model.state_dict().items()}
        report=train_coin(model,opt,quiet,1.)
        self.assertEqual(report['labels'],0); self.assertIsNone(report['accuracy'])
        self.assertFalse(opt.state)
        for k,v in model.state_dict().items(): torch.testing.assert_close(v,before[k])
        combined=evaluate(model,[quiet,coin('a')])
        self.assertEqual(combined['coins'],2); self.assertEqual(combined['scorable_coins'],1)
        torch.testing.assert_close(train_prior([quiet,coin('a')]),train_prior([coin('a')]))

    def test_eval_reset_and_no_weight_or_gradient_change(self):
        model=AlphaGRU(); before={k:v.clone() for k,v in model.state_dict().items()}
        seen=[]
        handle=model.register_forward_pre_hook(lambda m,args:seen.append(args[1]))
        both=evaluate(model,[coin('a'),coin('b')]); handle.remove()
        self.assertEqual(seen,[None,None])
        self.assertEqual(both['per_coin']['a'],both['per_coin']['b'])
        for k,v in model.state_dict().items(): torch.testing.assert_close(v,before[k])
        self.assertTrue(all(p.grad is None for p in model.parameters()))

    def test_training_resets_coin_context_preserves_weights_and_optimizer(self):
        model=AlphaGRU(); opt=torch.optim.Adam(model.parameters(),lr=.001)
        before={k:v.clone() for k,v in model.state_dict().items()}; seen=[]
        handle=model.register_forward_pre_hook(lambda m,args:seen.append(args[1]))
        train_coin(model,opt,coin('a'),1.); train_coin(model,opt,coin('b'),1.)
        handle.remove(); self.assertEqual(seen,[None,None])
        self.assertTrue(any(not torch.equal(v,before[k]) for k,v in model.state_dict().items()))
        self.assertEqual({float(s['step']) for s in opt.state.values()},{2.})

    def test_bad_stream_does_not_step(self):
        model=AlphaGRU(); opt=torch.optim.Adam(model.parameters())
        c=coin('a'); bad=Coin(c.mint,c.start,c.end,999,c.digest,c.batches)
        before={k:v.clone() for k,v in model.state_dict().items()}
        with self.assertRaises(ValueError): train_coin(model,opt,bad,1.)
        self.assertFalse(opt.state)
        for k,v in model.state_dict().items(): torch.testing.assert_close(v,before[k])

    def test_split_guards(self):
        validate_splits([coin('a')],[coin('b',20)],[coin('c',40)])
        with self.assertRaises(ValueError): validate_splits([coin('a')],[coin('a',20)],[coin('c',40)])
        with self.assertRaises(ValueError): validate_splits([coin('a')],[coin('b',5)],[coin('c',40)])

    def test_explicit_fit_early_stop_restore_and_test_isolation(self):
        calls=[]
        real=coin('test',40)
        def test_batches():
            calls.append('test'); return real.batches()
        test=Coin(real.mint,real.start,real.end,real.labels,real.digest,test_batches)
        trainer=Trainer(AlphaGRU(),Settings(max_epochs=10,patience=2,min_delta=0))
        with tempfile.TemporaryDirectory() as directory:
            out=Path(directory)/'run'
            with self.assertRaises(ValueError): trainer.fit([coin('a')],[coin('b',20)],[test],out)
            self.assertFalse(out.exists())
            # Constant validation error: epoch 1 best, then two non-improving epochs.
            with patch('alpha.gru.multicoin.evaluate',return_value={'coin_mean':{'cross_entropy':1.}}):
                result=trainer.fit([coin('a')],[coin('b',20)],[test],out,execute_training=True)
            self.assertEqual(result['epochs'],3)
            self.assertEqual(result['best_epoch'],1)
            self.assertEqual(calls,[])
            self.assertEqual({float(s['step']) for s in trainer.optimizer.state.values()},{1.})
            saved=torch.load(out/'best.pt',weights_only=True)
            for k,v in trainer.model.state_dict().items(): torch.testing.assert_close(v,saved['weights'][k])
            report=trainer.evaluate_test_once(execute_evaluation=True)
            self.assertEqual(report['model']['coins'],1)
            self.assertEqual(len(calls),2)  # model and fixed training-prior baseline
            with self.assertRaises(ValueError): trainer.evaluate_test_once(execute_evaluation=True)


if __name__=='__main__': unittest.main()
