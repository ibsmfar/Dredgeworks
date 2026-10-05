import numpy as np
from .features import Bars,NAMES

def tx(i,q,price=1.,buy=True,t=None):
    return [dict(signature=str(i),slot=i,transaction_index=0,event_index=0,
                 timestamp=i if t is None else t,buy=buy,quote_amount=q,token_amount=q/price)]

def run():
    b=Bars(0,1);assert b.update(tx(1,970))[0] is None
    f,_=b.update(tx(2,600));assert f[3]==1570 and b.pending is None
    assert b.update(tx(3,900))[0] is None
    f,_=b.update(tx(4,100));assert f[3]==1000
    b=Bars(0,1);mixed=tx(1,1100);s=tx(1,50,buy=False)[0];s['event_index']=1;mixed.append(s)
    f,m=b.update(mixed);assert f[3]==1150 and m['net']==1050 and len(b.closed)==1
    f,_=b.update(tx(2,10000));assert len(b.closed)==2 and f[3]==10000
    stream=[tx(i,1000,price=1+i*.01,t=1) for i in range(1,14)]
    b=Bars(0,1);full=[b.update(t)[0] for t in stream]
    assert np.isnan(full[0][NAMES.index('return_log_5bars')])
    assert np.isnan(full[5][NAMES.index('usd_per_second_5bars')])
    for n in (1,5,9,10,13):
        c=Bars(0,1);prefix=[c.update(t)[0] for t in stream[:n]]
        np.testing.assert_allclose(prefix,full[:n],equal_nan=True)
    return dict(passed=True,checks=['overshoot/reset','exact threshold','mixed transaction atomicity',
                                  'large transaction one bar','missing history','zero-second rates missing','prefix causality'])
if __name__=='__main__':print(run())
