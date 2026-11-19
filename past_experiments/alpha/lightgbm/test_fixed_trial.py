"""Independent rolling-window checks, including same-second event ordering."""
import unittest
import numpy as np
from .fixed_trial import extras
class RollingTest(unittest.TestCase):
    def test_against_explicit_past_only_windows(self):
        rng=np.random.default_rng(7);n=75;ts=np.cumsum(rng.integers(0,30,n));x=np.zeros((n,11),np.float32)
        x[:,0]=rng.integers(0,2,n);q=rng.uniform(0,20,n);x[:,1]=np.log1p(q);x[:,7]=np.cumsum(rng.normal(0,.05,n));ends=rng.random(n)>.3;ends[0]=True
        actual=extras(x,ts,ends);p=x[:,7].astype(float);q=np.expm1(x[:,1].astype(float))
        for i in range(n):
            expected=[];past=np.arange(i+1);marks=past[ends[:i+1]]
            for w in (30,120,300):
                anchors=marks[ts[marks]<=ts[i]-w];a=anchors[-1] if len(anchors) else 0;expected.append(p[i]-p[a])
            for w in (30,120):
                m=past[ts[:i+1]>ts[i]-w];total=q[m].sum();expected.extend([np.log1p(total),(q[m]*x[m,0]).sum()/total if total>1e-9 else .5])
            for w in (30,120):expected.append(np.log1p(sum(ts[marks]>ts[i]-w)))
            changes=np.diff(p[marks]);window=ts[marks[1:]]>ts[i]-120;expected.append(float(np.std(changes[window])) if window.any() else 0.)
            np.testing.assert_allclose(actual[i],expected,atol=1e-6)
            np.testing.assert_allclose(actual[:i+1],extras(x[:i+1],ts[:i+1],ends[:i+1]),atol=1e-6)
if __name__=='__main__':unittest.main()
