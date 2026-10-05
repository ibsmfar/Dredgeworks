"""Cash-constrained timestamp replay; book value is not liquidation equity."""
import heapq,json,time,fcntl
from pathlib import Path
import numpy as np
P=Path(__file__).resolve().parents[1]/'generated/zeta_unseen_replay_20261004_v1';OUT=P/'bankroll100'
def simulate(d,rows,excluded=None):
 rankmap={m:i for i,m in enumerate(sorted(r['mint'] for r in rows))};rank=np.array([rankmap[r['mint']] for r in rows]);order=np.lexsort((d['signal'],rank[d['coin']],d['signal_time']));cash=100.;reserved=invested=0;queue=[];accepted=[];closed=[];timeline=[];cap_skip=cash_skip=filtered=0;zero_cash_events=0
 def key(q,col):return (float(d[col+'_time'][q]),int(rank[d['coin'][q]]),int(d[col][q]))
 def record(t):
  assert cash>=-1e-8 and 0<=invested<=reserved<=100
  timeline.append((t,cash,reserved,invested,cash+reserved))
 def drain(limit):
  nonlocal cash,reserved,invested
  while queue and queue[0][0]<=limit:
   event,typ,q=heapq.heappop(queue)
   if typ==0:
    invested+=1
    if np.isfinite(d['exit_time'][q]):heapq.heappush(queue,(key(q,'exit'),1,q))
   else:
    proceeds=1+float(d['ret'][q]);assert proceeds>=-1e-10;cash+=max(0,proceeds);invested-=1;reserved-=1;closed.append(q)
   record(event[0])
 for q in order:
  drain(key(q,'signal'))
  if rows[d['coin'][q]]['mint']==excluded:filtered+=1;continue
  if reserved>=100:cap_skip+=1;continue
  if cash<1-1e-10:cash_skip+=1;continue
  cash-=1;reserved+=1;accepted.append(q);zero_cash_events+=int(cash<=1e-9)
  if np.isfinite(d['entry_time'][q]):heapq.heappush(queue,(key(q,'entry'),0,int(q)))
  record(float(d['signal_time'][q]))
 drain((float('inf'),len(rows)+1,10**12));tl=np.array(timeline);cl=np.array(closed,int);ac=np.array(accepted,int);pnl=float(d['ret'][cl].sum());assert abs(cash-(100-len(ac)+len(cl)+pnl))<1e-6;assert abs(cash+reserved-(100+pnl))<1e-6;assert np.all(np.diff(tl[:,0])>=0)
 book=np.r_[100,tl[:,4]];dd=np.maximum.accumulate(book)-book;counts=np.bincount(d['coin'][cl],minlength=len(rows));w=1/counts[d['coin'][cl]];ret=d['ret'][cl]
 r=dict(starting_cash=100,entry_dollars=1,cap=100,ending_available_cash=cash,ending_committed_cost=reserved,ending_open_positions=invested,pending_entries=reserved-invested,ending_book_value=cash+reserved,realized_gross_pnl=pnl,minimum_cash=float(min(100,tl[:,1].min())),minimum_book_value=float(book.min()),maximum_book_drawdown=float(dd.max()),zero_available_cash_events=zero_cash_events,bankroll_exhausted=bool(np.any(book<=1e-9)),cash_limited_skips=cash_skip,cap_limited_skips=cap_skip,excluded_signals=filtered,accepted=len(ac),closed=len(cl),equal_coin_profitable_fraction=float(w@(ret>0)/w.sum()),equal_coin_mean_return=float(w@ret/w.sum()),excluded_coin=excluded)
 return r,ac,cl,tl

def main():
 OUT.mkdir(exist_ok=True);lock=open(OUT/'run.lock','w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);assert not (OUT/'results.json').exists()
 d=dict(np.load(P/'candidates.npz'));rows=json.loads((P/'cohort.json').read_text());allresults={};timelines={}
 for name,excluded in [('all_coins',None),('without_flagged_coin','45nomHymamCEhzJZ4bfDewPBw9n2K3gw6WKayGoupump')]:
  r,ac,cl,tl=simulate(d,rows,excluded);allresults[name]=r;timelines[name]=tl;np.savez_compressed(OUT/(name+'.npz'),accepted=ac,closed=cl,timeline=tl);print(name,r,flush=True)
 (OUT/'results.json').write_text(json.dumps(allresults,indent=2)+'\n')
 import matplotlib
 matplotlib.use('Agg')
 import matplotlib.pyplot as plt
 fig,axs=plt.subplots(3,1,figsize=(12,10));t0=min(t[0,0] for t in timelines.values())
 for name,color,label in [('all_coins','#8950b5','All coins'),('without_flagged_coin','#e83e8c','Flagged coin excluded; replay rerun')]:
  t=timelines[name];ix=np.unique(np.r_[0,np.arange(0,len(t),max(1,len(t)//15000)),len(t)-1]);hours=(t[ix,0]-t0)/3600;axs[0].plot(hours,t[ix,4],color=color,label=label);book=np.r_[100,t[:,4]];dd=np.maximum.accumulate(book)-book;axs[2].plot(hours,dd[1:][ix],color=color,label=label)
 t=timelines['without_flagged_coin'];ix=np.unique(np.r_[0,np.arange(0,len(t),max(1,len(t)//15000)),len(t)-1]);hours=(t[ix,0]-t0)/3600;axs[1].plot(hours,t[ix,1],color='#8950b5',label='Available cash');axs[1].plot(hours,t[ix,2],color='#e83e8c',label='Committed at purchase cost');axs[1].set_yscale('symlog',linthresh=100)
 axs[0].set(ylabel='Cash + committed purchase cost (USD)',title='100-dollar starting cash; 1-dollar entries; 100-dollar shared cap');axs[1].set(ylabel='USD (linear through 100; log above)',title='Flagged-coin-excluded replay: cash and commitment');axs[2].set(ylabel='Book-value drawdown (USD)',xlabel='Hours since first event')
 for ax in axs:ax.legend();ax.grid(alpha=.2)
 fig.text(.5,.005,'Book value uses purchase cost for unresolved positions, not current market value. No fees or realistic execution model.',ha='center',fontsize=9);fig.tight_layout(rect=[0,.025,1,1]);fig.savefig(OUT/'bankroll.png',dpi=150);plt.close(fig)
 (OUT/'verification.json').write_text(json.dumps(dict(at=time.time(),nonnegative_cash=True,global_cap_checked=True,chronological_events=True,ending_cash_reconciled_to_ledger=True,book_value_is_not_mark_to_market=True),indent=2))
if __name__=='__main__':main()
