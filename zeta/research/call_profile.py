"""Descriptive saved-call audit; no fitting, filtering or policy changes."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[key]='1'
import json,time
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[2];SRC=ROOT/'alpha/generated/zeta_scale_20261003_v1';OUT=ROOT/'alpha/generated/zeta_call_profile_20261004_v1'
def read(p):return json.loads(p.read_text())
def quant(x,w):
 if len(x)==0:return None
 o=np.argsort(x);v=np.cumsum(w[o]);return {str(q):float(x[o[np.searchsorted(v,q*v[-1])]]) for q in [.1,.5,.9]}
def main():
 OUT.mkdir(exist_ok=True,parents=True);rows=read(SRC/'cohort.json')['evaluation'];p=np.load(SRC/'fits/5000/evaluation_predictions.npz')['p'];cut=read(SRC/'fits/5000/COMPLETE.json')['policy']['cutoff'];edges=np.array([0,60,120,300,600,1800,3600,np.inf]);labels=['0–1 min','1–2 min','2–5 min','5–10 min','10–30 min','30–60 min','60+ min'];parts=[];records=[];bins=np.zeros((1000,7,4));gaps=[];gapw=[];consecutive=[];offset=0
 for i,row in enumerate(rows):
  with np.load(SRC/'coins'/(row['mint']+'.npz')) as z:
   count=len(z['k']);pp=p[offset:offset+count];offset+=count;a=z['k']==0;age=z['age'][a].astype(float);y=z['barrier'][a];outcome=z['outcome'][a];calls=pp[a]>=cut;n=len(age);assert n>0 and np.all(np.diff(age)>=0)
  ix=np.flatnonzero(calls);nc=len(ix);cw=np.full(nc,1/n);aa=age[calls];yy=y[calls];oo=outcome[calls];parts.append((aa,yy,cw));records.append(dict(mint=row['mint'],active_rows=n,calls=nc,call_mass=nc/n,success_mass=float(yy.sum()/n),first_call_age=float(aa[0]) if nc else None))
  if nc>1:gaps.extend(np.diff(aa));gapw.extend([1/n]*(nc-1));consecutive.extend(np.diff(ix)==1)
  bi=np.searchsorted(edges,aa,side='right')-1
  for j in range(7):
   m=bi==j;bins[i,j]=[m.sum()/n,yy[m].sum()/n,((oo==-1)&m).sum()/n,((oo==0)&m).sum()/n]
 assert offset==len(p);ages=np.concatenate([x[0] for x in parts]);yy=np.concatenate([x[1] for x in parts]);ww=np.concatenate([x[2] for x in parts]);precision=float(ww@yy/ww.sum());assert abs(precision-read(SRC/'results.json')['5000']['precision'][1])<1e-10
 g=np.array(gaps);gw=np.array(gapw);cc=np.array([r['calls'] for r in records]);masses=np.array([r['call_mass'] for r in records]);boot=np.random.default_rng(731).integers(0,1000,(2000,1000));aggregate=bins.sum(0);bs=bins[boot].sum(1);slice_rows=[]
 for j,label in enumerate(labels):
  mass,success,down,timeout=aggregate[j];rate=success/mass if mass else None;vals=np.divide(bs[:,j,1],bs[:,j,0],out=np.full(2000,np.nan),where=bs[:,j,0]>0)
  slice_rows.append(dict(age=label,called_coins=int((bins[:,j,0]>0).sum()),positive_call_mass_share=float(mass/aggregate[:,0].sum()),success_rate=rate,downside_rate=float(down/mass) if mass else None,timeout_rate=float(timeout/mass) if mass else None,coin_bootstrap95=np.nanquantile(vals,[.025,.975]).tolist(),share_of_all_failed_call_mass=float((mass-success)/(aggregate[:,0]-aggregate[:,1]).sum())))
 result=dict(at=time.time(),source=str(SRC),cutoff=cut,weighting='Original active equal-coin row weights 1/active_rows_per_coin retained when conditioning on positive calls and age; no model/policy change',evaluation_coins=1000,called_coins=int((cc>0).sum()),total_positive_calls=int(cc.sum()),calls_per_called_coin=quant(cc[cc>0],np.ones((cc>0).sum())),top10_coins_share_of_positive_call_mass=float(np.sort(masses)[-10:].sum()/masses.sum()),top100_coins_share_of_positive_call_mass=float(np.sort(masses)[-100:].sum()/masses.sum()),positive_call_age_seconds=quant(ages,ww),successful_call_age_seconds=quant(ages[yy==1],ww[yy==1]),failed_call_age_seconds=quant(ages[yy==0],ww[yy==0]),precision=precision,repeat_gap_seconds=quant(g,gw),repeat_within_seconds={str(t):float(gw[g<=t].sum()/gw.sum()) for t in [1,5,30,60,300]},consecutive_active_observations=float(gw@np.array(consecutive)/gw.sum()),repeat_note='Gap statistics condition on positive calls with a prior positive call on the same coin; timestamp ties are possible. Clustering does not prove a rally.',age_slices=slice_rows)
 (OUT/'results.json').write_text(json.dumps(result,indent=2));(OUT/'per_coin.json').write_text(json.dumps(records,indent=2));print(json.dumps(result,indent=2))
 import matplotlib
 matplotlib.use('Agg')
 import matplotlib.pyplot as plt
 fig,ax=plt.subplots(1,2,figsize=(13,4));vals=np.array([r['success_rate'] for r in slice_rows]);lo=np.array([r['coin_bootstrap95'][0] for r in slice_rows]);hi=np.array([r['coin_bootstrap95'][1] for r in slice_rows]);ax[0].bar(labels,vals,color='#8950b5');ax[0].errorbar(labels,vals,yerr=np.maximum(0,np.vstack([vals-lo,hi-vals])),fmt='none',color='#e83e8c');ax[0].axhline(precision,ls=':',color='gray');ax[0].set(ylabel='Success rate of positive calls',ylim=(0,1),title='Age profile: equal-coin weights, coin-bootstrap 95%')
 ax[1].bar(labels,[r['positive_call_mass_share'] for r in slice_rows],color='#e83e8c');ax[1].set(ylabel='Share of weighted positive calls',title='Where positive calls occur')
 for a in ax:a.tick_params(axis='x',rotation=30)
 fig.tight_layout();fig.savefig(OUT/'age_profile.png',dpi=150);plt.close(fig)
 lines=['# Zeta positive-call profile','','Fixed5,000-coin Zeta; existing1,000 evaluation coins. Original equal-coin weights retained for all performance and conditional-age statistics. No filtering or model changes.','', '| Age | Coins called | Success | Downside first | Timeout |','|---|---:|---:|---:|---:|']
 for r in slice_rows:lines.append(f'| {r["age"]} | {r["called_coins"]} | {r["success_rate"]:.1%} | {r["downside_rate"]:.1%} | {r["timeout_rate"]:.1%} |')
 lines+=['','Counts describe coverage, not alternative performance weighting. Age effects are descriptive and do not establish a validated profitable filter. Coin-bootstrap intervals condition on these four days.','', '![Age profile](age_profile.png)'];(OUT/'REPORT.md').write_text('\n'.join(lines))
if __name__=='__main__':main()
