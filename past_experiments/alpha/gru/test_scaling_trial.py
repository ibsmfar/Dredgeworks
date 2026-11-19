import unittest
from dataclasses import replace
import tempfile
from pathlib import Path
import torch
from .quiet import FEATURES, Forecast, weights
from .test_quiet import make, swap
from .scaling_trial import fit_scaler,apply_scaler,load_scaled,SCALED_SCHEMA

class ScalingTests(unittest.TestCase):
    def coin(self,values,kinds,mint='a'):
        c=make([swap(0)]); y=torch.zeros(len(values),dtype=torch.long); k=torch.tensor(kinds)
        w,_=weights(y,k); x=torch.tensor(values,dtype=torch.float32)[:,None].expand(-1,len(FEATURES)).clone()
        x[:,0]=1.; x[:,9]=(k==0).float()
        return replace(c,x=x,y=y,kinds=k,w=w,mint=mint)

    def test_moments_equal_coins_and_groups(self):
        a=self.coin([0.,0.,10.],[0,0,1]); b=self.coin([20.,30.],[0,1],'b')
        s=fit_scaler([a,b],split='train')
        self.assertAlmostEqual(s['mean'][1],12.,places=5) # (2 + 22) / 2
        cs=[replace(c,x=apply_scaler(c.x,s)) for c in (a,b)]
        check=fit_scaler(cs,split='train')
        self.assertAlmostEqual(check['mean'][1],0.,places=6)
        self.assertAlmostEqual(check['raw_std'][1],1.,places=6)
        for c,z in zip((a,b),cs): torch.testing.assert_close(c.x[:,[0,9]],z.x[:,[0,9]],rtol=0,atol=0)

    def test_no_validation_fitting_or_mutation(self):
        c=self.coin([1.,3.],[0,1]); before=c.x.clone()
        with self.assertRaises(ValueError): fit_scaler([c],split='validation')
        s=fit_scaler([c],split='train'); snapshot=repr(s)
        apply_scaler(c.x+100,s)
        self.assertEqual(repr(s),snapshot); torch.testing.assert_close(c.x,before)

    def test_constant_feature_and_mask(self):
        c=self.coin([2.,2.,999.],[0,1,0]); c=replace(c,w=torch.tensor([.8,.2,0.]))
        s=fit_scaler([c],split='train')
        self.assertAlmostEqual(s['mean'][1],2.); self.assertEqual(s['scale'][1],1e-6)
        self.assertTrue(torch.isfinite(apply_scaler(c.x,s)).all())

    def test_streaming_equals_batch(self):
        c=self.coin([1.,3.,7.],[0,0,1]); s=fit_scaler([c],split='train')
        z=apply_scaler(c.x,s); streamed=torch.stack([apply_scaler(row,s) for row in c.x])
        torch.testing.assert_close(z,streamed,rtol=0,atol=0)

    def test_checkpoint_roundtrip(self):
        c=self.coin([1.,3.],[0,1]); s=fit_scaler([c],split='train'); m=Forecast('gru')
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'test.pt'; torch.save(dict(schema=SCALED_SCHEMA,features=FEATURES,standardizer=s,weights=m.state_dict()),p)
            loaded,scaler=load_scaled(p)
            self.assertEqual(scaler,s)
            x=apply_scaler(c.x,s)[None]
            torch.testing.assert_close(m(x)[0],loaded(x)[0],rtol=0,atol=0)

if __name__=='__main__': unittest.main()
