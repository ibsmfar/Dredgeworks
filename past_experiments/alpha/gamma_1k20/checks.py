import numpy as np
from .features import Bars,NAMES
from alpha.gamma.checks import tx

def run():
 b=Bars(0,1);assert b.update(tx(1,970))[0] is None
 f,_=b.update(tx(2,600));assert f[3]==1570 and b.pending is None
 assert np.isnan(f[NAMES.index('return_log_20bars')])
 mixed=tx(3,1100);s=tx(3,50,buy=False)[0];s['event_index']=1;mixed.append(s)
 f,m=b.update(mixed);assert f[3]==1150 and m['net']==1050
 f,_=b.update(tx(4,4000));assert len(b.closed)==3 and f[3]==4000
 stream=[tx(i,1000,price=1+i*.01,t=1) for i in range(1,24)]
 b=Bars(0,1);full=[b.update(t)[0] for t in stream]
 assert np.isnan(full[18][NAMES.index('return_log_20bars')])
 assert np.isfinite(full[19][NAMES.index('return_log_20bars')])
 assert np.isnan(full[20][NAMES.index('usd_per_second_20bars')])
 for n in (1,19,20,23):
  c=Bars(0,1);np.testing.assert_allclose([c.update(t)[0] for t in stream[:n]],full[:n],equal_nan=True)
 assert len(NAMES)==20
 return dict(passed=True,checks=['1k overshoot/reset','whole transactions','twenty-bar availability','zero duration','causal prefixes'])
if __name__=='__main__':print(run())
