"""Observed first-crossing marks for frozen Zeta calls; no execution or fits."""
import os
for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[k]='1'
import json,time,math
from pathlib import Path
import numpy as np
from alpha.zeta.timeout_returns import SRC,OUT,read

def summary(r,w):
 order=np.argsort(r);cdf=np.cumsum(w[order]);q={str(v):float(r[order[np.searchsorted(cdf,v*cdf[-1])]]) for v in (.01,.1,.5,.9,.99)}
 return dict(mean_return=float(w@r/w.sum()),quantiles=q,rows=len(r),mass=float(w.sum()),fraction_below_minus20=float(w[r<-.2].sum()/w.sum()),fraction_below_minus50=float(w[r<-.5].sum()/w.sum()))

def main():
 p=np.load(SRC/'fits/5000/evaluation_predictions.npz')['p'];cut=read(SRC/'fits/5000/COMPLETE.json')['policy']['cutoff'];j=read(SRC/'protocol.json')['features'].index('return_since_start_log');offset=0;parts={k:[] for k in (-1,0,1)};totals={k:0. for k in parts};mismatch=0
 for ci,row in enumerate(read(SRC/'cohort.json')['evaluation']):
  with np.load(SRC/'coins'/(row['mint']+'.npz')) as z:
   age=z['age'];price=z['x'][:,j].astype(float);active=z['k']==0;n=len(age);call=active&(p[offset:offset+n]>=cut);offset+=n;w=1/active.sum();out=z['outcome'];delay=z['touch_delay']
   for kind in parts:
    ix=np.flatnonzero(call&(out==kind));totals[kind]+=len(ix)*w
    if kind==0:
     ix=ix[age[ix]+300<=age[-1]];end=np.searchsorted(age,age[ix]+300,side='right')-1
    else:
     target=age[ix]+delay[ix];ix=ix[target<=age[-1]];target=age[ix]+delay[ix];end=np.maximum(ix+1,np.searchsorted(age,target,side='left'));right=np.searchsorted(age,target,side='right');assert (delay[ix]>=0).all()
     # Search in original order within the known first-touch timestamp.
     pending=np.arange(len(ix));found=np.full(len(ix),-1,dtype=int)
     while len(pending):
      valid=pending[end[pending]<right[pending]]
      if len(valid)<len(pending):raise AssertionError('Cached crossing disagrees with stored touch timestamp')
      delta=price[end[valid]]-price[ix[valid]]
      hit=delta>=math.log1p(.2) if kind==1 else delta<=math.log1p(-.1)
      found[valid[hit]]=end[valid[hit]];pending=valid[~hit];end[pending]+=1
     end=found
    ret=np.expm1(price[end]-price[ix]);assert np.isfinite(ret).all();parts[kind].append((ret,np.full(len(ret),w)))
  if (ci+1)%100==0:print('coins',ci+1,flush=True)
 assert offset==len(p)
 stats={};allr=[];allw=[]
 for k,ps in parts.items():
  r=np.concatenate([x[0] for x in ps]);w=np.concatenate([x[1] for x in ps]);stats[str(k)]=summary(r,w);stats[str(k)]['coverage']=float(w.sum()/totals[k]);stats[str(k)]['full_call_fraction']=totals[k]/sum(totals.values());allr.append(r);allw.append(w)
 r=np.concatenate(allr);w=np.concatenate(allw);ev=sum(stats[str(k)]['full_call_fraction']*stats[str(k)]['mean_return'] for k in parts)
 result=dict(at=time.time(),model='Frozen 5000-coin Zeta',cutoff=cut,weighting='Original active equal-coin weights retained, conditional on yes calls',method='First observed crossing in stored touch timestamp, preserving row order; timeout last cached mark at or before 300s. Excludes unavailable cache-tail exits. Observed marks, not executable fills.',outcomes=stats,observed_available_ev=float(w@r/w.sum()),outcome_mix_adjusted_ev=ev,total_return_coverage=float(w.sum()/sum(totals.values())))
 (OUT/'crossing_returns.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
if __name__=='__main__':main()
