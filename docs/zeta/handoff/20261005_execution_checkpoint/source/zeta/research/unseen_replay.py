"""Frozen tuned model, fresh cohort, timestamp-ordered shared capital replay."""
import json,time,fcntl,hashlib
from pathlib import Path
import numpy as np
from .capped_replay import candidates,simulate
ROOT=Path(__file__).resolve().parents[2];SRC=ROOT/'alpha/generated/zeta_unseen_20261004_v1';OUT=ROOT/'alpha/generated/zeta_unseen_replay_20261004_v1'
def read(p):return json.loads(p.read_text())
def write(p,d):p.write_text(json.dumps(d,indent=2)+'\n')
def main():
 OUT.mkdir(exist_ok=True);lock=open(OUT/'run.lock','w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 if (OUT/'COMPLETE.json').exists():return
 model=read(SRC/'protocol.json')['models']['tuned5000'];assert hashlib.sha256(Path(model['path']).read_bytes()).hexdigest()==model['sha256']
 write(OUT/'protocol.json',dict(at=time.time(),model=model,source=str(SRC),position=1,capacity=100,entry='Next active transaction after signal',exit='First observed barrier crossing from entry; else first active mark at/after300seconds',cap='Global original acquisition cost including pending1dollar reservations; not cash or mark-to-market limit',ordering='Timestamp,lexicalmint,withincoinindex. Existing events drained before signals at same event. Reverse mint tie sensitivity.',no_selection=True))
 d,rows,cut=candidates(SRC,SRC/'tuned5000_predictions.npz',model['cutoff']);np.savez_compressed(OUT/'candidates.npz',**d);write(OUT/'cohort.json',rows)
 result,ac,cl,tl=simulate(d,rows);alt,_,_,_=simulate(d,rows,True);np.savez_compressed(OUT/'accepted.npz',candidate_index=ac,closed_index=cl,timeline=tl)
 # Independently walk actual future active marks for200random closed positions.
 rng=np.random.default_rng(20261004);sample=rng.choice(cl,min(200,len(cl)),replace=False);checked=0
 j=read(SRC/'protocol.json')['features'].index('return_since_start_log')
 for ci in np.unique(d['coin'][sample]):
  with np.load(SRC/'coins'/(rows[ci]['mint']+'.npz')) as z:
   a=z['k']==0;age=z['age'][a];price=z['x'][a,j].astype(float)
   for q in sample[d['coin'][sample]==ci]:
    e=int(d['entry'][q]);assert e==d['signal'][q]+1;h=e+1;deadline=age[e]+300;reason=0
    while h<len(age):
     change=price[h]-price[e]
     if age[h]<=deadline and (change>=np.log1p(.2) or change<=np.log1p(-.1)):
      reason=1 if change>=np.log1p(.2) else -1;break
     if age[h]>=deadline:break
     h+=1
    assert h==d['exit'][q] and reason==d['kind'][q];assert abs(np.expm1(price[h]-price[e])-d['ret'][q])<1e-12;checked+=1
 assert np.all(np.diff(d['signal_time'][ac])>=0);assert np.all(np.diff(tl[:,0])>=0);assert np.all(tl[:,1]<=tl[:,2]) and np.max(tl[:,2])<=100;assert abs(d['ret'][cl].sum()-result['realized_gross_pnl_dollars'])<1e-7
 counts=np.bincount(d['coin'][cl],minlength=len(rows));pnl=np.bincount(d['coin'][cl],weights=d['ret'][cl],minlength=len(rows));top=np.argsort(-pnl)[:10];concentration=[dict(mint=rows[i]['mint'],day=rows[i]['day'],closed=int(counts[i]),pnl=float(pnl[i]),largest_return=float(np.max(d['ret'][cl[d['coin'][cl]==i]]))) for i in top if counts[i]]
 result.update(at=time.time(),cutoff=cut,model='Tuned550-round Zeta',reverse_tie_order=alt,top_coins=concentration,days=sorted({r['day'] for r in rows}));write(OUT/'results.json',result);write(OUT/'verification.json',dict(independent_sequential_exits=checked,chronological_signal_and_event_order=True,global_reserved_cap_verified=True,pnl_sum_verified=True,model_hash_verified=True))
 import matplotlib
 matplotlib.use('Agg')
 import matplotlib.pyplot as plt
 fig,axs=plt.subplots(2,1,figsize=(11,6));hours=(tl[:,0]-tl[0,0])/3600;axs[0].plot(hours,tl[:,3],color='#8950b5');axs[0].set(ylabel='Realized gross dollar PnL');axs[1].plot(hours,tl[:,2],color='#e83e8c',lw=.5);axs[1].set(xlabel='Hours from first replay event',ylabel='Reserved acquisition dollars');fig.tight_layout();fig.savefig(OUT/'pnl_capacity.png',dpi=150);plt.close(fig)
 lines=['# Tuned Zeta fresh-cohort capped replay','','One shared timestamp timeline across1000coinsAug30–Sep2.1dollarperyes,100dollarglobalacquisitioncapacity. Frozen model/cutoff; no retraining.','',f"Closed positions: {len(cl):,}; capacity skips: {result['skipped_capacity']:,}.",f"Gross realized dollar PnL: {result['realized_gross_pnl_dollars']:.2f}.",f"Equal-coin profitable fraction: {result['equal_coin_profitable_fraction']:.2%}; equal-coin mean position return: {result['equal_coin_mean_return']:.2%}.",'','![Replay](pnl_capacity.png)','','Next observed transaction entry; observed price exit; no fees, imposed latency, impact or cash constraint. Not verified executable fills. Unresolved positions remain reserved and excluded from realized PnL. Equal-coin statistics give each traded coin equal mass; dollar PnL sums actual1dollarposition payoffs. Same-second crosscoin ties are arbitrary but deterministic; reverse ordering sensitivity saved. No outliers removed. Topcoinconcentration saved in results.json.'];(OUT/'REPORT.md').write_text('\n'.join(lines));write(OUT/'COMPLETE.json',dict(at=time.time(),visual_pending=True));print(json.dumps(result,indent=2))
if __name__=='__main__':main()
