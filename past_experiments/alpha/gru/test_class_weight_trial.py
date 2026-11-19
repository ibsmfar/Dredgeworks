import unittest
from dataclasses import replace
import torch
from .quiet import weights, prior
from .test_quiet import make, swap
from .class_weight_trial import multipliers, reweight, classification


class ClassWeightTests(unittest.TestCase):
    def coin(self):
        c=make([swap(0)])
        y=torch.tensor([0,0,4,2,3,4,-100]); kinds=torch.tensor([0,0,0,1,1,1,0])
        w,_=weights(y,kinds)
        return replace(c,y=y,kinds=kinds,w=w)

    def test_preserves_groups_coin_and_mask(self):
        c=self.coin(); w=reweight(c,torch.tensor([.7,1.,.8,1.7,1.4]))
        self.assertAlmostEqual(float(w.w.sum()),1.,places=6)
        for k in (0,1): self.assertAlmostEqual(float(w.w[c.kinds==k].sum()),float(c.w[c.kinds==k].sum()),places=6)
        self.assertEqual(w.w[-1],0)
        self.assertAlmostEqual(float(w.w[2]/w.w[0]),2.,places=6)
        self.assertIs(w.x,c.x); self.assertIs(w.y,c.y)
        self.assertIsNot(w.w,c.w)

    def test_identity_and_single_class(self):
        c=self.coin(); torch.testing.assert_close(reweight(c,torch.ones(5)).w,c.w)
        c=make([swap(0)]); torch.testing.assert_close(reweight(c,torch.tensor([.5,.8,2.,1.,1.])).w,c.w)

    def test_factors_bounded_and_rarer_higher(self):
        f=multipliers(torch.tensor([.7,.1,.1,.09,.01]))
        self.assertTrue(((f>=.5)&(f<=2.)).all()); self.assertLess(f[0],f[4])
        with self.assertRaises(ValueError): multipliers(torch.tensor([1.,0.,0.,0.,0.]))

    def test_absent_quiet(self):
        c=self.coin(); k=torch.zeros_like(c.kinds); w,_=weights(c.y,k)
        c=replace(c,kinds=k,w=w); r=reweight(c,torch.tensor([.6,1.,1.,1.,1.4]))
        self.assertAlmostEqual(float(r.w.sum()),1.,places=6)

    def test_classification_perfect(self):
        row={'confusion':torch.eye(5,dtype=torch.long).tolist()}
        result=classification({'per_coin':{'a':{'active':row,'quiet':row}}})
        self.assertEqual(result['active']['macro_f1'],1.)
        self.assertEqual(result['active']['balanced_accuracy'],1.)


if __name__=='__main__': unittest.main()
