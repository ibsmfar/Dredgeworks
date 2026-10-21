"""Single predeclared 1% impact-budget policy, local-only Genesis diagnostic."""
import inspect,fcntl,time,os,json
from pathlib import Path
from dataclasses import replace
import numpy as np
import matplotlib.pyplot as plt
from . import policy_overlap_compare as k
from zeta.research.execution_aware_v2.pool import buy,sell,fee,Pool
OUT=k.ROOT/'zeta/generated/genesis_liquidity_risk_policy_20261012_v1'
LIMIT=.01

def gate(pool,budget,existing,pending):
 if pending:return 'coin_pending_buy',{}
 tok,paid,dep=buy(pool,budget)
 # Match the exact net input used by the integer AMM; benchmark excludes fees.
 net=budget*10000//(10000+sum(pool.rates));net-=max(0,net+sum(fee(net,r) for r in pool.rates)-budget)
 buyimpact=1-tok*pool.reserve/(pool.base*(net-1))
 total=sum(a['tokens'] for a in existing);profits=[]
 if total:
  proceeds,_=sell(pool,total)
  for a in existing:profits.append(proceeds*a['tokens']/total-a['spent']-2*k.FEE)
  if min(profits)<=0:return 'existing_lot_not_profitable',{'minimum_existing_lot_net_lamports':min(profits)}
 post=replace(pool,base=pool.base-tok,quote=pool.quote+dep);combined=total+tok
 gross=post.reserve*combined//(post.base+combined);exitimpact=1-gross*post.base/(combined*post.reserve)
 # Physical fillability is separate from virtual-reserve pricing.
 sell(post,combined)
 metrics={'buy_impact':buyimpact,'combined_exit_impact':exitimpact,'existing_lots':len(existing),'minimum_existing_lot_net_lamports':min(profits) if profits else None,'combined_tokens':combined}
 if buyimpact>LIMIT:return 'next_buy_impact',metrics
 if exitimpact>LIMIT:return 'combined_exit_impact',metrics
 return None,metrics

def checks():
 p=Pool(10**12,100*10**9,0,20,5,5,0)
 assert gate(p,10000000,[],False)[0] is None
 assert gate(p,10**10,[],False)[0]=='next_buy_impact'
 assert gate(p,10000000,[],True)[0]=='coin_pending_buy'
 assert gate(p,10000000,[{'tokens':10**9,'spent':10**9}],False)[0]=='existing_lot_not_profitable'
 a={'tokens':2*10**10,'spent':1000000};reason,m=gate(p,10000000,[a],False);assert reason=='combined_exit_impact'
 return {'small_entry_passes':True,'large_buy_rejected':True,'pending_buy_rejected':True,'losing_lot_rejected':True,'profitable_but_oversized_inventory_rejected':True}

def kernel():
 src=inspect.getsource(k.simulate)
 old="            deposit=setup if ci not in created and ci not in setup_pending else 0"
 new="""            if policy=='risk':
                try:
                    ix,hist=historical(ci,t)
                    cached=pools.get(ci);current=cached.pool if cached is not None and cached.index==ix else hist
                    held=[attempts[l] for l in sorted(active[ci]) if book.lots[l].state=='open']
                    pending=any(book.lots[l].state=='pending' for l in active[ci])
                    reason,decision_metrics=gate(current,budget,held,pending)
                except ValueError:reason='risk_quote_unknown';decision_metrics={}
                if reason:counts['skipped_'+reason]+=1;continue
            else:decision_metrics={}
            deposit=setup if ci not in created and ci not in setup_pending else 0"""
 assert src.count(old)==1;src=src.replace(old,new)
 old="            attempts[serial]=a;active[ci].add(serial);counts['admitted']+=1;push(t+BUY_DELAY,0,ci,serial)"
 new="            a['decision_risk_metrics']=decision_metrics\n"+old
 assert src.count(old)==1;src=src.replace(old,new)
 old="            actual_setup=a['setup'] if ci not in created else 0"
 new="""            if policy=='risk':
                try:
                    held=[attempts[l] for l in sorted(active[ci]) if l!=lot and book.lots[l].state=='open']
                    pending=any(book.lots[l].state=='pending' for l in active[ci] if l!=lot)
                    reason,arrival_metrics=gate(p,a['budget'],held,pending)
                except ValueError:reason='risk_quote_unknown';arrival_metrics={}
                if reason:
                    book.resolve_buy(lot,filled=False);active[ci].remove(lot);setup_pending.discard(ci)
                    counts['failed_risk_guard']+=1;counts['guard_'+reason]+=1
                    records.append(dict(a,status='failed_risk_guard',guard_reason=reason,arrival_risk_metrics=arrival_metrics,net_lamports=-FEE,net_usd=-FEE*a['fx']/1e9));point(t);continue
                a['arrival_risk_metrics']=arrival_metrics
            actual_setup=a['setup'] if ci not in created else 0"""
 assert src.count(old)==1;src=src.replace(old,new)
 src=src.replace("failed=[r for r in records if r['status']=='failed_slippage']","failed=[r for r in records if r['status'] in ('failed_slippage','failed_risk_guard')]")
 ns=dict(k.__dict__);ns['gate']=gate;exec(compile(src,str(OUT/'policy_kernel.py'),'exec'),ns);return ns['simulate'],src

def main():
 OUT.mkdir(exist_ok=True)
 with (OUT/'run.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  k.write(OUT/'process.json',{'pid':os.getpid(),'started':time.time(),'command':'.venv-ml/bin/python -u -m zeta.research.downside_v3.liquidity_risk_policy'})
  sim,src=kernel();(OUT/'policy_kernel.py').write_text(src);k.write(OUT/'CHECKS.json',checks())
  spec=k.read(k.PARENT/'RUN_PROTOCOL.json');rows=k.read(k.PARENT/'cohort.json');models={m:spec['models'][m] for m in ['equal_coin','unnormalized']}
  protocol={'impact_budget':LIMIT,'source_sha256':k.sha(__file__),'parent_kernel_sha256':k.sha(k.__file__),'policy_kernel_sha256':k.sha(OUT/'policy_kernel.py'),'models':models,'scope':1000,'ticket':10,'bank':1000,'position_cap':100,'liquidity_floor_physical_usd':1000,'winning_definition':'Aggregate current AMM net sell proceeds allocated pro rata by token count; every existing lot must have proceeds above spent+buy submission fee+sell submission fee. ATA deposits excluded as separate locked assets.','pending':'One pending buy per coin; repeat entries allowed with open profitable inventory.','impact':'Fee-excluded average execution price versus current marginal AMM price. Proposed buy must be <=1%; entire token holding including new buy, quoted at post-buy pool, must be sellable and <=1%.','guard_timing':'At signal and delayed arrival; failed arrival risk guard charged one submission fee, no AMM fee. Hypothetical guard assumption, not deployed on-chain implementation.','execution':'Identical shared-epoch snapshot approximation, same fixed latency/fees/barriers and market marks as control.','policy_selection':'One fixed rule, no budget sweep, exposed Genesis diagnostic; no new training or live changes.','external_access':False}
  if (OUT/'PROTOCOL.json').exists():assert k.read(OUT/'PROTOCOL.json')==protocol
  else:k.write(OUT/'PROTOCOL.json',protocol)
  tapes=[];sizes=[];inputs={}
  for r in rows:
   p=k.TAPES/(r['mint']+'.npz');meta=k.read(p.with_suffix('.json'));assert k.sha(p)==meta['sha256'];inputs[str(p)]=meta['sha256']
   with np.load(p) as z:d={a:z[a] for a in z.files}
   d['times']=d['times'].astype(float);d['market_times']=d['times'][d['market']];keep=np.r_[np.where(d['market_times'][:-1]!=d['market_times'][1:])[0],len(d['market_times'])-1];d['mark_times']=d['market_times'][keep];d['mark_prices']=d['prices'][keep];d['fx']=meta['fx'];tapes.append(d)
   cp=k.SOURCE/(r['mint']+'.npz');assert k.sha(cp)==r['sha256'];inputs[str(cp)]=r['sha256']
   with np.load(cp) as z:sizes.append((len(z['k']),np.flatnonzero(z['k']==0)))
  k.write(OUT/'INPUTS_VERIFIED.json',{'scope':1000,'hashes':inputs})
  summary={}
  for model,x in models.items():
   assert k.sha(x['model'])==x['sha256'] and k.sha(x['predictions'])==x['prediction_sha256']
   with np.load(x['predictions']) as z:scores=z['p']
   signals=[];off=0
   for ci,(n,active) in enumerate(sizes):
    ps=scores[off:off+n][active];off+=n;signals.extend((ci,int(j)) for j in np.flatnonzero(ps>=x['cutoff']))
   assert off==len(scores)
   for sc,setup in [('existing',0),('ATA',2039280)]:
    name=f'{model}_{sc}';d=OUT/name;d.mkdir(exist_ok=True);k.write(OUT/'status.json',{'stage':'replay','book':name})
    result,records,fills,ar=sim(rows,tapes,signals,'risk',setup);result.update(model=model,scenario=sc)
    assert result['max_pending_open_total']<=100
    k.write(d/'RESULTS.json',result);k.write(d/'TRADES.json',records);k.write(d/'FILL_AUDIT.json',fills);np.savez_compressed(d/'TIMELINE.npz',timeline=ar)
    k.write(d/'COMPLETE.json',{'protocol_sha256':k.sha(OUT/'PROTOCOL.json'),'hashes':{f:k.sha(d/f) for f in ['RESULTS.json','TRADES.json','FILL_AUDIT.json','TIMELINE.npz']}});summary[name]=result
  k.write(OUT/'RESULTS.json',summary);charts(summary)
  k.write(OUT/'COMPLETE.json',{'books':4,'scope':1000,'protocol_sha256':k.sha(OUT/'PROTOCOL.json'),'results_sha256':k.sha(OUT/'RESULTS.json'),'external_access':False});k.write(OUT/'status.json',{'stage':'complete'})

def charts(summary):
 plt.rcParams['text.parse_math']=False;fig,axs=plt.subplots(2,2,figsize=(13,8));baseline=k.read(k.OUT/'RESULTS.json')
 for i,m in enumerate(['equal_coin','unnormalized']):
  for j,sc in enumerate(['existing','ATA']):
   ax=axs[i,j];n=f'{m}_{sc}';r=summary[n]
   for folder,result,color,label in [(k.OUT/(n+'_repeated'),baseline[n+'_repeated'],'#df4996','Unrestricted'),(OUT/n,r,'#7541bd','Winner + impact gates')]:
    with np.load(folder/'TIMELINE.npz') as z:a=z['timeline']
    ax.plot((a[:,0]-a[0,0])/3600,a[:,5]*result['initial_fx']/1e9,color=color,lw=1,label=label)
   ax.axhline(1000,color='black',ls='--',lw=.7);ax.set(title=n,xlabel='Hours',ylabel='AUM USD',ylim=(0,None));ax.legend(fontsize=8)
 fig.suptitle('Fixed 1% liquidity-impact budget + only add to winners');fig.tight_layout();fig.savefig(OUT/'comparison.png',dpi=160);plt.close(fig)
 h=['<!doctype html><meta charset="utf-8"><title>Liquidity risk policy</title><style>body{font:16px system-ui;max-width:1250px;margin:30px auto}img{width:100%}td,th{padding:8px;border-bottom:1px solid #ddd}</style><h1>One fixed execution-policy diagnostic</h1><p>Frozen models/cutoffs; $10/$1,000; $1,000 physical liquidity floor; at most100 positions. Adds require all existing lots to be net profitable at current aggregate exit quote. Fee-excluded buy and post-buy aggregate exit price impacts capped at1%. One pending buy/coin. Recheck on arrival; rejected arrival guards pay submission fee.</p><p>Same historical-snapshot resets and fixed latency as prior replay. Current impact budget cannot bound future losses or guarantee exit liquidity. Previously exposed Genesis; no live-profitability validation, no budget tuning.</p><img src="comparison.png"><table><tr><th>Book</th><th>Net PnL $</th><th>Closed</th><th>Win%</th><th>Min AUM$</th><th>Drawdown%</th><th>Peak lots/coin</th></tr>']
 for n,r in summary.items():h.append(f"<tr><td>{n}</td><td>{r['realized_net_usd_entry_fx']:+.2f}</td><td>{r['closed_trades']}</td><td>{r['win_rate']*100:.1f}</td><td>{r['minimum_mtm_aum_usd']:.2f}</td><td>{r['maximum_mtm_drawdown_pct']:.1f}</td><td>{r['max_pending_open_per_coin']}</td></tr>")
 h.append('</table>');(OUT/'Comparison.html').write_text('\n'.join(h))
if __name__=='__main__':main()
