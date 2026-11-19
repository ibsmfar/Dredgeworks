import numpy as np
from .features import Bars,NAMES
from alpha.gamma.checks import tx

def run():
 b=Bars(0,1);assert b.update(tx(1,9700))[0] is None
 f,_=b.update(tx(2,600));assert f[3]==10300 and b.pending is None
 assert np.isnan(f[NAMES.index('return_log_3bars')])
 mixed=tx(3,11000);s=tx(3,50,buy=False)[0];s['event_index']=1;mixed.append(s)
 f,m=b.update(mixed);assert f[3]==11050 and m['net']==10950
 f,_=b.update(tx(4,40000));assert len(b.closed)==3 and f[3]==40000 and np.isfinite(f[NAMES.index('return_log_3bars')])
 stream=[tx(i,10000,price=1+i*.01,t=1) for i in range(1,8)]
 b=Bars(0,1);full=[b.update(t)[0] for t in stream]
 assert np.isnan(full[3][NAMES.index('usd_per_second_3bars')])
 for n in (1,2,3,7):
  c=Bars(0,1);np.testing.assert_allclose([c.update(t)[0] for t in stream[:n]],full[:n],equal_nan=True)
 assert len(NAMES)==20
 return dict(passed=True,checks=['10k overshoot/reset','whole mixed transaction','one large transaction one bar','three-bar availability','zero-duration missing','causal prefix'])
if __name__=='__main__':print(run())
