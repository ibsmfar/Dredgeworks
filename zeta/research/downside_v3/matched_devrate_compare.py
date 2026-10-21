"""Fixed models/cutoffs under identical local corrected execution + risk policy."""
import os,time,fcntl
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from . import policy_overlap_compare as k
from . import liquidity_risk_policy as risk
OUT=k.ROOT/'zeta/generated/genesis_matched_devrate_20261012_v1'

def main():
 OUT.mkdir(exist_ok=True)
 with (OUT/'run.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  k.write(OUT/'process.json',{'pid':os.getpid(),'started':time.time(),'command':'.venv-ml/bin/python -u -m zeta.research.downside_v3.matched_devrate_compare'})
  sim,src=risk.kernel();(OUT/'policy_kernel.py').write_text(src)
  spec=k.read(k.PARENT/'RUN_PROTOCOL.json');rows=k.read(k.PARENT/'cohort.json');assert len(rows)==1000;models={m:dict(x) for m,x in spec['models'].items()}
  development=k.read(OUT/'DEVELOPMENT_CUTOFFS.json')
  for m in models:models[m]['cutoff']=development['models'][m]['cutoff']
  protocol={'models':models,'coins':1000,'ticket':10,'bank':1000,'position_cap':100,'liquidity_floor_physical_usd':1000,'impact_budget':risk.LIMIT,'policy_kernel_sha256':k.sha(OUT/'policy_kernel.py'),'risk_policy_source_sha256':k.sha(risk.__file__),'shared_pool_source_sha256':k.sha(k.__file__),'runner_sha256':k.sha(__file__),'risk_protocol_sha256':k.sha(risk.OUT/'PROTOCOL.json'),'development_cutoffs_sha256':k.sha(OUT/'DEVELOPMENT_CUTOFFS.json'),'cutoff_policy':'Same top0.5% rate across the same 958087 development rows on240 Aug23 coins; exact >= thresholds and ties reported. No Genesis selection.','execution_policy':k.read(risk.OUT/'PROTOCOL.json'),'account_scenarios':{'existing':0,'ATA':2039280},'external_access':False,'retraining':False,'prior_exposure':'Previously reused Genesis, descriptive comparison only.'}
  if (OUT/'PROTOCOL.json').exists():assert k.read(OUT/'PROTOCOL.json')==protocol
  else:k.write(OUT/'PROTOCOL.json',protocol)
  tapes=[];sizes=[];inputs={}
  for row in rows:
   p=k.TAPES/(row['mint']+'.npz');meta=k.read(p.with_suffix('.json'));assert k.sha(p)==meta['sha256'];inputs[str(p)]=meta['sha256']
   with np.load(p) as z:d={a:z[a] for a in z.files}
   d['times']=d['times'].astype(float);d['market_times']=d['times'][d['market']];keep=np.r_[np.where(d['market_times'][:-1]!=d['market_times'][1:])[0],len(d['market_times'])-1];d['mark_times']=d['market_times'][keep];d['mark_prices']=d['prices'][keep];d['fx']=meta['fx'];tapes.append(d)
   cp=k.SOURCE/(row['mint']+'.npz');assert k.sha(cp)==row['sha256'];inputs[str(cp)]=row['sha256']
   with np.load(cp) as z:sizes.append((len(z['k']),np.flatnonzero(z['k']==0)))
   assert len(sizes[-1][1])==len(d['signal_age'])
  k.write(OUT/'INPUTS_VERIFIED.json',{'scope':1000,'hashes':inputs});summary={}
  for model,x in models.items():
   assert k.sha(x['model'])==x['sha256'] and k.sha(x['predictions'])==x['prediction_sha256']
   with np.load(x['predictions']) as z:scores=z['p']
   signals=[];off=0
   for ci,(n,active) in enumerate(sizes):
    ps=scores[off:off+n][active];off+=n;signals.extend((ci,int(j)) for j in np.flatnonzero(ps>=x['cutoff']))
   assert off==len(scores)
   for sc,setup in [('existing',0),('ATA',2039280)]:
    name=f'{model}_{sc}';d=OUT/name;d.mkdir(exist_ok=True);k.write(OUT/'status.json',{'stage':'replay','book':name,'completed':len(summary),'total':6})
    result,records,fills,ar=sim(rows,tapes,signals,'risk',setup);result.update(model=model,scenario=sc,cutoff=x['cutoff'])
    if model!='original' and x['cutoff']==spec['models'][model]['cutoff']:
     old=k.read(risk.OUT/name/'RESULTS.json')
     for key,v in old.items():assert result[key]==v,(name,key)
    k.write(d/'RESULTS.json',result);k.write(d/'TRADES.json',records);k.write(d/'FILL_AUDIT.json',fills);np.savez_compressed(d/'TIMELINE.npz',timeline=ar)
    k.write(d/'COMPLETE.json',{'protocol_sha256':k.sha(OUT/'PROTOCOL.json'),'hashes':{f:k.sha(d/f) for f in ['RESULTS.json','TRADES.json','FILL_AUDIT.json','TIMELINE.npz']}});summary[name]=result
  k.write(OUT/'RESULTS.json',summary);charts(summary)
  k.write(OUT/'COMPLETE.json',{'books':6,'scope':1000,'protocol_sha256':k.sha(OUT/'PROTOCOL.json'),'results_sha256':k.sha(OUT/'RESULTS.json'),'matched_development_rate':True,'external_access':False});k.write(OUT/'status.json',{'stage':'complete'})

def charts(s):
 plt.rcParams['text.parse_math']=False;fig,axs=plt.subplots(1,2,figsize=(13,5))
 for ax,sc in zip(axs,['existing','ATA']):
  for m,col,label in [('original','#b22072','Zeta1.0 dev top0.5%'),('equal_coin','#df74b0','Zeta3.0 equal-coin'),('unnormalized','#7541bd','Zeta3.0 unnormalized')]:
   n=f'{m}_{sc}';r=s[n]
   with np.load(OUT/n/'TIMELINE.npz') as z:a=z['timeline']
   ax.plot((a[:,0]-a[0,0])/3600,a[:,5]*r['initial_fx']/1e9,color=col,label=label,lw=1)
  ax.axhline(1000,color='black',ls='--',lw=.7);ax.set(title=sc,xlabel='Hours',ylabel='AUM USD',ylim=(0,None));ax.legend(fontsize=8)
 fig.suptitle('Matched development signal rate + same execution — $10 / $1,000');fig.tight_layout();fig.savefig(OUT/'comparison.png',dpi=170);plt.close(fig)
 h=['<!doctype html><meta charset="utf-8"><title>Zeta1 vs Zeta3 execution comparison</title><style>body{font:16px system-ui;max-width:1300px;margin:30px auto}img{width:100%}td,th{padding:8px;border-bottom:1px solid #ddd}</style><h1>Zeta1.0 versus Zeta3.0</h1><p>Same1000 coins, $10/$1000, shared fills within each recorded reserve state, fixed fees and latency, $1000 physical quote entry floor, add only when every existing lot is net profitable at aggregate exit quote, 1% buy/combined exit impact budget, one pending buy/coin,100-position ceiling.</p><p>All three thresholds selected to admit the same top0.5% of the same development signals: 958087 rows,240 Aug23 coins. Thresholds frozen before this replay; no Genesis PnL or Genesis-rate optimization. Genesis signal and completed-trade counts can still differ due to distribution shift and execution. Latest historical snapshots reset previous own impact; whole-second timestamps; previously exposed Genesis. No live-profitability claim or external-drive access.</p><img src="comparison.png"><table><tr><th>Model/account</th><th>Net PnL USD</th><th>Closed</th><th>Coins</th><th>Win%</th><th>Average winner%</th><th>Average loser%</th><th>Min AUM$</th><th>Drawdown%</th><th>Peak lots/coin</th></tr>']
 for n,r in s.items():h.append(f"<tr><td>{n}</td><td>{r['realized_net_usd_entry_fx']:+.2f}</td><td>{r['closed_trades']}</td><td>{r['closed_coins']}</td><td>{r['win_rate']*100:.1f}</td><td>{r['average_winner']*100:.1f}</td><td>{r['average_loser']*100:.1f}</td><td>{r['minimum_mtm_aum_usd']:.2f}</td><td>{r['maximum_mtm_drawdown_pct']:.1f}</td><td>{r['max_pending_open_per_coin']}</td></tr>")
 h.append('</table><p>Trade PnL uses entry-day FX. Curves use fixed initial FX and cash+tokens×latest recorded price, excluding locked ATA deposits.</p>');(OUT/'Comparison.html').write_text('\n'.join(h))
if __name__=='__main__':main()
