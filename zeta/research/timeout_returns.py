"""Saved evaluation timeout mark returns; no fits or execution simulation."""
import os
for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[k]='1'
import json,time
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[2];SRC=ROOT/'alpha/generated/zeta_scale_20261003_v1';OUT=ROOT/'alpha/generated/zeta_call_profile_20261004_v1'
def read(p):return json.loads(p.read_text())
def summarize(r,w,stale):
 o=np.argsort(r);median=float(r[o[np.searchsorted(np.cumsum(w[o]),w.sum()/2)]]);oo=np.argsort(stale);return dict(mean_return=float(w@r/w.sum()),median_return=median,positive_fraction=float(w[r>0].sum()/w.sum()),median_last_trade_age_seconds=float(stale[oo[np.searchsorted(np.cumsum(w[oo]),w.sum()/2)]]),min=float(r.min()),max=float(r.max()),rows=len(r))
def main():
 rows=read(SRC/'cohort.json')['evaluation'];p=np.load(SRC/'fits/5000/evaluation_predictions.npz')['p'];cut=read(SRC/'fits/5000/COMPLETE.json')['policy']['cutoff'];features=read(SRC/'protocol.json')['features'];j=features.index('return_since_start_log');offset=0;parts=[];total=np.zeros(2);available=np.zeros(2)
 for row in rows:
  with np.load(SRC/'coins'/(row['mint']+'.npz')) as z:
   age=z['age'].astype(float);n=len(age);call=p[offset:offset+n]>=cut;offset+=n;active=z['k']==0;timeout=active&(z['outcome']==0);weight=1/active.sum();deadline=age+300;valid=timeout&(deadline<=age[-1]);price=z['x'][:,j].astype(float)
   for c in (0,1):total[c]+=(timeout&(call==c)).sum()*weight;available[c]+=(valid&(call==c)).sum()*weight
   ix=np.flatnonzero(valid);end=np.searchsorted(age,deadline[ix],side='right')-1;ret=np.expm1(price[end]-price[ix]);assert np.isfinite(ret).all();assert (ret>-.100001).all() and (ret<.200001).all()
   tape=age[active];prior=np.searchsorted(tape,deadline[ix],side='right')-1;stale=deadline[ix]-tape[prior];parts.append((ret,np.full(len(ix),weight),call[ix],stale))
 assert offset==len(p);r,w,c,s=[np.concatenate([part[k] for part in parts]) for k in range(4)];result=dict(at=time.time(),method='Last observed completed-transaction/quiet mark at or before origin+300s; log-relative price differences; active equal-coin weights retained. Not an executed fill. Excludes deadlines beyond cached final timestamp.',coverage_of_timeout_weight=dict(no=float(available[0]/total[0]),yes=float(available[1]/total[1]),overall=float(available.sum()/total.sum())),all=summarize(r,w,s),yes=summarize(r[c],w[c],s[c]),no=summarize(r[~c],w[~c],s[~c]))
 (OUT/'timeout_returns.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
if __name__=='__main__':main()
