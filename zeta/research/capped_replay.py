"""$1 per frozen-Zeta yes; global $100 acquisition-cost capacity, local only."""
import os
for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[k]='1'
import heapq,json,time
from pathlib import Path
import numpy as np
from alpha.zeta.timeout_returns import SRC,read
OUT=SRC.parent/'zeta_capped_replay_20261004_v1'

def candidates(source=None,predictions=None,cutoff=None):
 source=SRC if source is None else Path(source)
 rows=read(source/'cohort.json')['evaluation'];p=np.load(predictions if predictions is not None else source/'fits/5000/evaluation_predictions.npz')['p'];cut=cutoff if cutoff is not None else read(source/'fits/5000/COMPLETE.json')['policy']['cutoff'];j=read(source/'protocol.json')['features'].index('return_since_start_log');offset=0;parts=[]
 for ci,row in enumerate(rows):
  with np.load(source/'coins'/(row['mint']+'.npz')) as z:
   a=z['k']==0;n=len(z['age']);age=z['age'][a];price=z['x'][a,j].astype(float);prob=p[offset:offset+n][a];offset+=n;out=z['outcome'][a];delay=z['touch_delay'][a]
   sig=np.flatnonzero(prob>=cut);ent=sig+1;entry_ok=ent<len(age);enttime=np.full(len(sig),np.inf);endtime=enttime.copy();ends=np.full(len(sig),-1);ret=np.full(len(sig),np.nan);kind=np.full(len(sig),-2)
   for q in np.flatnonzero(entry_ok):
    e=ent[q];enttime[q]=row['start']+age[e];deadline=age[e]+300
    if out[e]==0:
     h=max(e+1,int(np.searchsorted(age,deadline,side='left')));reason=0
    else:
     target=age[e]+delay[e];h=max(e+1,int(np.searchsorted(age,target,side='left')));right=int(np.searchsorted(age,target,side='right'));reason=int(out[e]);found=False
     while h<right:
      d=price[h]-price[e]
      if (reason==1 and d>=np.log1p(.2)) or (reason==-1 and d<=np.log1p(-.1)):found=True;break
      h+=1
     if not found:
      assert target>age[-1], 'Crossing mismatch within cache'
      h=len(age)
    if h<len(age):
     ends[q]=h;endtime[q]=row['start']+age[h];ret[q]=np.expm1(price[h]-price[e]);kind[q]=reason
   parts.append(dict(coin=np.full(len(sig),ci),signal=sig,entry=ent,exit=ends,signal_time=row['start']+age[sig],entry_time=enttime,exit_time=endtime,ret=ret,kind=kind))
  if (ci+1)%250==0:print('prepared coins',ci+1,flush=True)
 assert offset==len(p)
 return {k:np.concatenate([d[k] for d in parts]) for k in parts[0]},rows,cut

def simulate(d,rows,reverse=False,capacity=100):
 ranks={m:i for i,m in enumerate(sorted([r['mint'] for r in rows],reverse=reverse))};rank=np.array([ranks[r['mint']] for r in rows]);order=np.lexsort((d['signal'],rank[d['coin']],d['signal_time']));queue=[];reserved=invested=peak=peakcoin=0;percoin=np.zeros(len(rows),int);accepted=[];closed=[];skip=0;pnl=0.;high=0.;drawdown=0.;timeline=[];entry_count=0
 def key(q,col):return (float(d[col+'_time'][q]),int(rank[d['coin'][q]]),int(d[col][q]))
 def drain(limit):
  nonlocal reserved,invested,peak,peakcoin,pnl,high,drawdown,entry_count
  while queue and queue[0][0]<=limit:
   event,typ,q=heapq.heappop(queue);ci=d['coin'][q]
   if typ==0:
    invested+=1;entry_count+=1;percoin[ci]+=1;peak=max(peak,invested);peakcoin=max(peakcoin,int(percoin[ci]));assert invested<=reserved<=capacity
    if np.isfinite(d['exit_time'][q]):heapq.heappush(queue,(key(q,'exit'),1,q))
   else:
    invested-=1;reserved-=1;percoin[ci]-=1;pnl+=float(d['ret'][q]);closed.append(q);high=max(high,pnl);drawdown=max(drawdown,high-pnl)
   timeline.append((event[0],invested,reserved,pnl))
 for q in order:
  drain(key(q,'signal'))
  if reserved>=capacity:skip+=1;continue
  reserved+=1;accepted.append(q)
  if np.isfinite(d['entry_time'][q]):heapq.heappush(queue,(key(q,'entry'),0,int(q)))
 drain((float('inf'),len(rows)+1,10**12))
 cl=np.array(closed,int);ac=np.array(accepted,int);counts=np.bincount(d['coin'][cl],minlength=len(rows));w=1/counts[d['coin'][cl]];r=d['ret'][cl];ww=w.sum();coinmeans=np.bincount(d['coin'][cl],weights=r,minlength=len(rows))[counts>0]/counts[counts>0]
 assert abs(float(w@r/ww)-coinmeans.mean())<1e-12
 assert len(ac)+skip==len(order) and len(cl)<=entry_count<=len(ac)
 result=dict(signals=len(order),accepted_signals=len(ac),skipped_capacity=skip,entries=entry_count,closed_trades=len(cl),unresolved_entered=invested,unresolved_pending=reserved-invested,coins_with_closed_trades=int((counts>0).sum()),peak_open_cost_dollars=peak,peak_single_coin_cost_dollars=peakcoin,realized_gross_pnl_dollars=pnl,max_realized_pnl_drawdown_dollars=drawdown,equal_coin_mean_return=float(w@r/ww),equal_coin_profitable_fraction=float(w@(r>0)/ww),outcomes={str(k):dict(fraction=float(w[d['kind'][cl]==k].sum()/ww),mean_return=float(w[d['kind'][cl]==k]@r[d['kind'][cl]==k]/w[d['kind'][cl]==k].sum())) for k in (-1,0,1)})
 return result,ac,cl,np.array(timeline)

def main():
 OUT.mkdir(exist_ok=True);assert not (OUT/'results.json').exists()
 d,rows,cut=candidates();np.savez_compressed(OUT/'candidates.npz',**d)
 result,ac,cl,tl=simulate(d,rows);alt,_,_,_=simulate(d,rows,True)
 result.update(at=time.time(),model='Frozen 5000-coin Zeta',cutoff=cut,position_dollars=1,cap_dollars=100,cap_basis='Original acquisition cost plus $1 reserved for each pending entry; not mark-to-market value or initial cash budget',weighting='Each coin with closed trades has equal total weight divided among its closed trades. Dollar PnL is separate actual sum of $1 position payoffs.',same_second_order='Timestamp, lexical mint, within-coin transaction index; reversed mint sensitivity also run. Cross-coin subsecond order unavailable.',reverse_tie_order=alt)
 np.savez_compressed(OUT/'accepted.npz',candidate_index=ac,closed_index=cl,timeline=tl);(OUT/'cohort.json').write_text(json.dumps(rows));(OUT/'results.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
if __name__=='__main__':main()
