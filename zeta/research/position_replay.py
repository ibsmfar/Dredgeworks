"""Frozen Zeta one-position-per-coin replay on local transaction marks."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[key]='1'
import json,time
from pathlib import Path
import numpy as np
from alpha.zeta.timeout_returns import SRC,read
OUT=SRC.parent/'zeta_position_replay_20261004_v1'

def replay(age,price,prob,cut):
 trades=[];i=0;n=len(age)
 while i<n:
  yes=np.flatnonzero(prob[i:]>=cut)
  if not len(yes):break
  signal=i+int(yes[0]);entry=signal+1
  if entry>=n:
   trades.append(dict(signal=signal,status='missing_entry'));break
  deadline=age[entry]+300;stop=np.searchsorted(age,deadline,side='right')
  delta=price[entry+1:stop]-price[entry]
  hit=np.flatnonzero((delta>=np.log1p(.2))|(delta<=np.log1p(-.1)))
  if len(hit):
   end=entry+1+int(hit[0]);kind='upside' if price[end]-price[entry]>=np.log1p(.2) else 'downside'
  else:
   end=max(entry+1,int(np.searchsorted(age,deadline,side='left')));kind='timeout'
  d=dict(signal=signal,entry=entry,signal_age=float(age[signal]),entry_age=float(age[entry]),entry_delay=float(age[entry]-age[signal]))
  if end>=n:
   trades.append(dict(d,status='missing_exit'));break
  d.update(status='closed',exit=end,exit_age=float(age[end]),reason=kind,return_value=float(np.expm1(price[end]-price[entry])),hold_seconds=float(age[end]-age[entry]),timeout_delay=float(max(0,age[end]-deadline)))
  trades.append(d);i=end+1
 return trades

def main():
 OUT.mkdir(exist_ok=True);assert not (OUT/'results.json').exists(),'Preserve completed replay'
 # Behavioral checks: next-row entry, overshoot, no overlapping reentry, timeout gap.
 t=replay(np.array([0,1,2,3,4,5]),np.log([100,100,125,125,125,100]),np.ones(6),.5)
 assert t[0]['entry']==1 and t[0]['exit']==2 and t[1]['signal']==3 and t[1]['return_value']<-.1
 t=replay(np.array([0,1,400]),np.log([100,100,105]),np.ones(3),.5)
 assert t[0]['reason']=='timeout' and t[0]['exit']==2
 p=np.load(SRC/'fits/5000/evaluation_predictions.npz')['p'];cut=read(SRC/'fits/5000/COMPLETE.json')['policy']['cutoff'];j=read(SRC/'protocol.json')['features'].index('return_since_start_log');offset=0;records=[];coins=[]
 for ci,row in enumerate(read(SRC/'cohort.json')['evaluation']):
  with np.load(SRC/'coins'/(row['mint']+'.npz')) as z:
   n=len(z['age']);active=z['k']==0;ages=z['age'][active];prices=z['x'][active,j].astype(float);probs=p[offset:offset+n][active];offset+=n
   ts=replay(ages,prices,probs,cut);closed=[t for t in ts if t['status']=='closed'];weight=1/len(closed) if closed else 0
   prior=-1
   for t in ts:
    t.update(mint=row['mint'],day=row['day'],weight=weight if t['status']=='closed' else 0)
    if t['status']=='closed':
     assert t['signal']>prior and t['signal']<t['entry']<t['exit'];prior=t['exit']
     assert np.isfinite(t['return_value'])
    records.append(t)
   coins.append(dict(mint=row['mint'],closed=len(closed),mean_return=float(np.mean([t['return_value'] for t in closed])) if closed else None))
  if (ci+1)%250==0:print('coins',ci+1,flush=True)
 assert offset==len(p)
 closed=[t for t in records if t['status']=='closed'];r=np.array([t['return_value'] for t in closed]);w=np.array([t['weight'] for t in closed]);reason=np.array([t['reason'] for t in closed])
 def avg(x,mask=None):
  mask=np.ones(len(w),bool) if mask is None else mask
  return float(w[mask]@np.asarray(x)[mask]/w[mask].sum()) if w[mask].sum() else None
 def quant(x):
  o=np.argsort(x);c=np.cumsum(w[o]);return {str(q):float(np.asarray(x)[o[np.searchsorted(c,q*c[-1])]]) for q in (.1,.5,.9,.99)}
 result=dict(at=time.time(),model='Frozen 5000-coin Zeta, not running tuned candidate',cutoff=cut,weighting='Each coin with closed trades has total weight 1, divided equally across its closed trades. Conditional outcome statistics retain these weights.',rules='Signal on completed transaction, entry next transaction in recorded order (same-second allowed), barriers from entry, ignore calls while holding, timeout first transaction at/after 300 seconds, new signals only on transactions strictly after exit row. No costs, fills, liquidity or portfolio capital constraints.',coins=1000,coins_with_closed_trades=sum(c['closed']>0 for c in coins),closed_trades=len(closed),missing_entries=sum(t['status']=='missing_entry' for t in records),missing_exits=sum(t['status']=='missing_exit' for t in records),mean_return=avg(r),profitable_fraction=avg(r>0),average_positive_return=avg(r,r>0),average_negative_return=avg(r,r<0),return_quantiles=quant(r),entry_delay_quantiles=quant([t['entry_delay'] for t in closed]),hold_seconds_quantiles=quant([t['hold_seconds'] for t in closed]),outcomes={k:dict(fraction=avg(reason==k),mean_return=avg(r,reason==k)) for k in ('upside','downside','timeout')})
 vals=np.array([c['mean_return'] for c in coins if c['mean_return'] is not None]);rng=np.random.default_rng(7641);boot=np.array([rng.choice(vals,len(vals),replace=True).mean() for _ in range(2000)]);result['mean_return_coin_bootstrap95']=np.quantile(boot,[.025,.975]).tolist();assert abs(vals.mean()-result['mean_return'])<1e-12
 (OUT/'trades.json').write_text(json.dumps(records));(OUT/'per_coin.json').write_text(json.dumps(coins));(OUT/'results.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
if __name__=='__main__':main()
