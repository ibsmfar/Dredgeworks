"""Behavioral checks for raw-swap transaction features and causal history."""
import numpy as np
from .history_trial import matrix,bands
from alpha.lightgbm.fixed_trial import extras
from alpha.lightgbm.multiday_data import context

def checks():
    # Mixed transaction ending in a sell must retain net buying.
    t=np.array([0,10,10,30,60,120,200,400,700])
    x=np.zeros((len(t),11),np.float32);x[:,9]=1;x[:,5]=t/43200
    q=np.array([100,10000,50,100,100,100,100,100,100.]);x[:,1]=np.log1p(q)
    x[:,0]=[1,1,0,1,1,1,1,1,1];x[:,7]=np.log([1,1.2,1.19,1.3,1.4,1.3,1.5,1.6,1.7]);x[:,6]=np.log1p(q.cumsum())
    ends=np.ones(len(t),bool);ends[1]=False;begin=np.arange(len(t));begin[2]=1
    size=q.copy();size[1]=0;size[2]=10050;net=size.copy();net[2]=9950
    full=np.column_stack([x,extras(x,t,ends),context(x,t,ends,size,begin)])
    got=matrix(full,t,ends,size,begin,q*x[:,0],net)
    assert got['transaction'][0][2,0]>0
    np.testing.assert_allclose(got['transaction'][0][2,0],np.log1p(9950))
    np.testing.assert_allclose(got['transaction'][0][2,1],np.log(1.19),rtol=1e-5)
    for n in range(1,len(t)+1):
        prefix=matrix(full[:n],t[:n],ends[:n],size[:n],begin[:n],q[:n]*x[:n,0],net[:n])
        for stage in got:np.testing.assert_allclose(prefix[stage][0],got[stage][0][:n],equal_nan=True)
        np.testing.assert_allclose(bands(full[:n],t[:n],np.arange(n))[0],bands(full,t,np.arange(n))[0],equal_nan=True)
    v,names=got['partial_history'];col=names.index('volume_rate_vs_prior120')
    np.testing.assert_allclose(np.expm1(v[4,col]),np.expm1(full[4,22])/4,rtol=1e-6)
    assert v[4,names.index('coverage_120s')]==.5
    assert np.isnan(v[0,col])
    assert np.isnan(bands(full,t,np.arange(len(t)))[0][0,0])
    print('Passed: net transaction action, full transaction return, 9 causal prefixes, young duration correction, missing history and band causality.')
if __name__=='__main__':checks()
