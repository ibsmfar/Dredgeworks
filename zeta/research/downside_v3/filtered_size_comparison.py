"""Local-only fixed size comparison, unchanged repeated-entry shared-epoch kernel."""
import json,hashlib,fcntl,collections,time
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from . import policy_overlap_compare as k
OUT=k.ROOT/'zeta/generated/genesis_filtered_sizes_20261012_v1'
COMBOS=[(1,100),(5,100),(5,500),(10,1000),(20,1000),(30,1000),(40,1000),(50,1000),(20,2000),(30,3000),(40,4000),(50,5000)]
def main():
 OUT.mkdir(exist_ok=True)
 with (OUT/'run.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  spec=k.read(k.PARENT/'RUN_PROTOCOL.json');rows=k.read(k.PARENT/'cohort.json');assert len(rows)==1000
  models={m:spec['models'][m] for m in ['equal_coin','unnormalized']}
  protocol={'combos':COMBOS,'models':models,'kernel_sha256':k.sha(Path(k.__file__)),'source_sha256':k.sha(Path(__file__)),'policy':'repeated','minimum_physical_quote_usd':1000,'buy_delay':k.BUY_DELAY,'sell_delay':k.SELL_DELAY,'setup_scenarios':{'existing':0,'ATA':2039280},'external_access':False,'execution':'Same sequential own fills per recorded state as overlap comparison, reset on next historical observation; approximate historical replay.','max_positions':100,'acquisition_cap_usd':'min(bankroll, 100*ticket)','valuation':'Cash plus tokens times last recorded trade price, deposits excluded; fixed initial FX for curves; entry-day FX for trade PnL.'}
  if (OUT/'PROTOCOL.json').exists():assert k.read(OUT/'PROTOCOL.json')==json.loads(json.dumps(protocol))
  else:k.write(OUT/'PROTOCOL.json',protocol)
  tapes=[];sizes=[];inputs={}
  for r in rows:
   p=k.TAPES/(r['mint']+'.npz');meta=k.read(p.with_suffix('.json'));assert k.sha(p)==meta['sha256'];inputs[str(p)]=meta['sha256']
   with np.load(p) as z:d={a:z[a] for a in z.files}
   d['times']=d['times'].astype(float);d['market_times']=d['times'][d['market']];keep=np.r_[np.where(d['market_times'][:-1]!=d['market_times'][1:])[0],len(d['market_times'])-1];d['mark_times']=d['market_times'][keep];d['mark_prices']=d['prices'][keep];d['fx']=meta['fx'];tapes.append(d)
   cp=k.SOURCE/(r['mint']+'.npz');assert k.sha(cp)==r['sha256'];inputs[str(cp)]=r['sha256']
   with np.load(cp) as z:active=np.flatnonzero(z['k']==0);sizes.append((len(z['k']),active))
   assert len(active)==len(d['signal_age'])
  k.write(OUT/'INPUTS_VERIFIED.json',{'coins':1000,'hashes':inputs})
  summary={}
  for model,x in models.items():
   assert k.sha(x['model'])==x['sha256'] and k.sha(x['predictions'])==x['prediction_sha256']
   with np.load(x['predictions']) as z:scores=z['p']
   off=0;signals=[]
   for ci,(n,active) in enumerate(sizes):
    ps=scores[off:off+n][active];off+=n;signals.extend((ci,int(j)) for j in np.flatnonzero(ps>=x['cutoff']))
   assert off==len(scores)
   for ticket,bank in COMBOS:
    for sc,setup in [('existing',0),('ATA',2039280)]:
     name=f'{model}_{sc}_ticket{ticket}_bank{bank}';folder=OUT/name;folder.mkdir(exist_ok=True)
     k.TICKET=ticket;k.BANK=bank
     # Every requested combination has bank/ticket <=100, so the unchanged
     # acquisition cap in simulate enforces the user's 100-position ceiling.
     assert bank/ticket<=100
     k.write(OUT/'status.json',{'stage':'replay','book':name,'completed':len(summary),'total':48,'at':time.time()})
     if (folder/'COMPLETE.json').exists():
      done=k.read(folder/'COMPLETE.json');assert done['protocol_sha256']==k.sha(OUT/'PROTOCOL.json')
      for fn,h in done['hashes'].items():assert k.sha(folder/fn)==h
      summary[name]=k.read(folder/'RESULTS.json');continue
     result,records,fills,timeline=k.simulate(rows,tapes,signals,'repeated',setup)
     assert result['max_pending_open_total']<=100
     result.update(model=model,scenario=sc,cutoff=x['cutoff'],coins=1000)
     k.write(folder/'RESULTS.json',result);k.write(folder/'TRADES.json',records);k.write(folder/'FILL_AUDIT.json',fills);np.savez_compressed(folder/'TIMELINE.npz',timeline=timeline)
     k.write(folder/'COMPLETE.json',{'protocol_sha256':k.sha(OUT/'PROTOCOL.json'),'hashes':{f:k.sha(folder/f) for f in ['RESULTS.json','TRADES.json','FILL_AUDIT.json','TIMELINE.npz']}})
     summary[name]=result;k.write(OUT/'RESULTS.json',summary)
  fig,axs=plt.subplots(2,2,figsize=(16,10));colors=plt.cm.plasma(np.linspace(.15,.85,12))
  for i,model in enumerate(models):
   for j,sc in enumerate(['existing','ATA']):
    ax=axs[i,j]
    for (ticket,bank),color in zip(COMBOS,colors):
     name=f'{model}_{sc}_ticket{ticket}_bank{bank}';r=summary[name]
     with np.load(OUT/name/'TIMELINE.npz') as z:a=z['timeline']
     v=a[:,5]*r['initial_fx']/1e9;ax.plot((a[:,0]-a[0,0])/3600,v/bank*100,color=color,lw=.8,label=f'${ticket}/${bank}')
     r['ending_aum_usd']=float(v[-1]);r['ending_aum_change_usd']=float(v[-1]-bank)
    ax.axhline(100,color='black',ls='--',lw=.7);ax.set(title=f'{model} / {sc}',xlabel='Hours',ylabel='AUM / starting bankroll (%)',ylim=(0,None));ax.legend(fontsize=7,ncol=3)
  fig.suptitle('Liquidity-filtered sizes — same shared-reserve replay, repeated entries');fig.tight_layout();fig.savefig(OUT/'all_sizes_normalized.png',dpi=160);plt.close(fig)
  # Individual absolute-dollar curves, same cash+tokens definition.
  for ticket,bank in COMBOS:
   fig,axs=plt.subplots(1,2,figsize=(12,4))
   for ax,sc in zip(axs,['existing','ATA']):
    for model,color in [('equal_coin','#df4996'),('unnormalized','#7541bd')]:
     n=f'{model}_{sc}_ticket{ticket}_bank{bank}';r=summary[n]
     with np.load(OUT/n/'TIMELINE.npz') as z:a=z['timeline']
     ax.plot((a[:,0]-a[0,0])/3600,a[:,5]*r['initial_fx']/1e9,color=color,label=model,lw=1)
    ax.axhline(bank,color='black',ls='--',lw=.7);ax.set(title=sc,xlabel='Hours',ylabel='AUM USD',ylim=(0,None));ax.legend()
   fig.suptitle(f'${ticket} tickets / ${bank} bankroll');fig.tight_layout();fig.savefig(OUT/f'ticket{ticket}_bank{bank}.png',dpi=150);plt.close(fig)
  k.write(OUT/'RESULTS.json',summary)
  h=['<!doctype html><meta charset="utf-8"><title>Filtered size comparison</title><style>body{font:15px system-ui;max-width:1400px;margin:30px auto}img{max-width:100%}td,th{padding:6px;text-align:right;border-bottom:1px solid #ddd}</style><h1>Liquidity-filtered size comparison</h1><p>Same frozen Zeta3 models and repeated-entry policy. $1,000 physical SOL-side reserve at signal and arrival; 100-position maximum. Sequential fills within historical snapshots; snapshots reset own impact. Previously exposed Genesis, approximate replay. No drive access.</p><p>AUM = cash + tokens × last recorded price. ATA deposits remain separate. Trade PnL uses entry-day FX; AUM uses fixed initial FX.</p><img src="all_sizes_normalized.png"><table><tr><th>Book</th><th>Net trade PnL $</th><th>Final AUM $</th><th>Min AUM $</th><th>Drawdown %</th><th>Closed</th><th>Unresolved</th></tr>']
  for n,r in summary.items():h.append(f"<tr><td>{n}</td><td>{r['realized_net_usd_entry_fx']:+.2f}</td><td>{r['ending_aum_usd']:.2f}</td><td>{r['minimum_mtm_aum_usd']:.2f}</td><td>{r['maximum_mtm_drawdown_pct']:.1f}</td><td>{r['closed_trades']}</td><td>{r['unresolved_positions']}</td></tr>")
  h.append('</table>')
  for t,b in COMBOS:h.append(f'<h2>${t} / ${b}</h2><img src="ticket{t}_bank{b}.png">')
  (OUT/'Comparison.html').write_text('\n'.join(h));k.write(OUT/'COMPLETE.json',{'books':48,'scope':1000,'protocol_sha256':k.sha(OUT/'PROTOCOL.json'),'results_sha256':k.sha(OUT/'RESULTS.json'),'external_access':False});k.write(OUT/'status.json',{'stage':'complete','books':48})
if __name__=='__main__':main()
