"""Frozen Zeta1 Genesis execution baseline and local admission/cash attribution."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[key]='2'
import sys,fcntl,time,traceback,copy
from pathlib import Path
import numpy as np
import lightgbm as lgb
from . import genesis_simulation as g
from zeta.research.execution_aware_v2.pool import Pool,SharedPool,buy,sell,fee
from zeta.research.execution_aware_v2.pipeline import ROOT,read,write,sha
OUT=ROOT/'zeta/generated/genesis_zeta_1_baseline_audit_20261010_v1'
Z3=g.OUT

def pulse(stage,**kw):
 d=dict(at=time.time(),pid=os.getpid(),stage=stage,**kw);write(OUT/'status.json',d);print(d,flush=True)

def initialize(rows):
 frozen=read(ROOT/'zeta/research/FROZEN_CURRENT.json');model=g.local(ROOT/'zeta/generated/zeta_tune_20261004_v1/model.txt')
 if sha(model)!=frozen['model_sha256']:raise ValueError('Frozen baseline identity mismatch')
 spec=copy.deepcopy(read(Z3/'RUN_PROTOCOL.json'));spec['models']={'original':dict(model=str(model),sha256=sha(model),cutoff=frozen['cutoff'],stop_loss=-.10)}
 spec['baseline_audit_code_sha256']=sha(__file__);spec['reference_zeta3_protocol_sha256']=sha(Z3/'RUN_PROTOCOL.json')
 f=OUT/'RUN_PROTOCOL.json'
 if f.exists() and read(f)!=spec:raise ValueError('Baseline audit protocol changed')
 write(f,spec);write(OUT/'cohort.json',rows)
 link=OUT/'tapes'
 if not link.exists():link.symlink_to(g.local(g.TAPES/'tapes'),target_is_directory=True)
 if g.local(link)!=g.local(g.TAPES/'tapes'):raise ValueError('Unexpected tapes')
 return spec

def score(rows,spec):
 f=OUT/'original_predictions.npz';marker=OUT/'SCORED.json'
 if marker.exists():
  d=read(marker)
  if sha(f)!=d['sha256'] or sha(OUT/'RUN_PROTOCOL.json')!=d['protocol_sha256']:raise ValueError('Scoring checkpoint changed')
  return
 model=lgb.Booster(model_file=spec['models']['original']['model']);parts=[]
 for i,row in enumerate(rows):
  src=g.local(g.replay.SOURCE/'coins'/f"{row['mint']}.npz");tape=g.local(OUT/'tapes'/src.name);meta=read(tape.with_suffix('.json'))
  if sha(src)!=row['sha256'] or sha(tape)!=meta['sha256']:raise ValueError('Genesis input hash mismatch')
  with np.load(src) as z:parts.append(model.predict(z['x'],num_threads=2))
  if (i+1)%100==0:pulse('scoring_frozen_baseline',completed=i+1,total=1000)
 p=np.concatenate(parts);assert len(p)==4617091 and np.isfinite(p).all();np.savez_compressed(f,p=p)
 write(marker,dict(at=time.time(),sha256=sha(f),protocol_sha256=sha(OUT/'RUN_PROTOCOL.json'),coins=1000))

def baseline(rows,spec):
 folder=OUT/'replay';folder.mkdir(exist_ok=True);results={}
 with np.load(OUT/'original_predictions.npz') as z:scores=z['p']
 g.replay.OUT=OUT
 for setup in spec['setup_scenarios']:
  key='original_'+('standard_ata' if setup else 'existing_accounts');dest=folder/f'{key}.json'
  if dest.exists():results[key]=read(dest);continue
  pulse('simulating_frozen_baseline',scenario=key)
  report,records,timeline=g.replay.simulate(rows,scores,1,spec['models']['original']['cutoff'],setup)
  report['variant']='Frozen Zeta 1.0';report['weighting_variant']='original'
  write(folder/f'{key}_trades.json',records);np.savez_compressed(folder/f'{key}_timeline.npz',timeline=timeline);write(dest,report);results[key]=report
 write(folder/'results.json',results)
 return results

def attribution(rows):
 audit={}
 for variant,folder,predfile,cut in [('original',OUT,OUT/'original_predictions.npz',read(OUT/'RUN_PROTOCOL.json')['models']['original']['cutoff'])]+[(v,Z3,Z3/f'{v}_predictions.npz',read(Z3/'RUN_PROTOCOL.json')['models'][v]['cutoff']) for v in ['equal_coin','unnormalized']]:
  pulse('auditing_admission_and_execution',variant=variant)
  with np.load(predfile) as z:scores=z['p']
  labels=[];offset=0;tp_mass=call_mass=0;lot_coin=[];lot_j=[]
  for ci,row in enumerate(rows):
   with np.load(g.replay.SOURCE/'coins'/f"{row['mint']}.npz") as z:
    n=len(z['k']);active=z['k']==0;y=z['barrier'][active];called=scores[offset:offset+n][active]>=cut;offset+=n
    labels.append(y[called]);tp_mass+=(y*called).sum()/len(y);call_mass+=called.sum()/len(y);lot_coin.extend([ci]*int(called.sum()));lot_j.extend(np.flatnonzero(called))
  labels=np.concatenate(labels);lot_coin=np.array(lot_coin);lot_j=np.array(lot_j);bookreports=read(folder/'replay/results.json')
  item=dict(all_signal_count=len(labels),all_signal_original_barrier_precision_row=float(labels.mean()),all_signal_original_barrier_precision_equal_coin=float(tp_mass/call_mass),books={})
  for key,report in bookreports.items():
   if not key.startswith(variant+'_'):continue
   records=read(folder/'replay'/f'{key}_trades.json');closed=[r for r in records if r['status']=='closed'];failed=[r for r in records if r['status']=='failed_slippage'];unresolved=[r for r in records if r['status']=='unresolved_exit_inventory_retained']
   for r in records:
    assert lot_coin[r['lot']-1]==r['coin']
   closed_labels=np.array([labels[r['lot']-1] for r in closed]);profits=np.array([r['return_value']>0 for r in closed])
   fees=(2*len(closed)+len(failed)+len(unresolved))*g.replay.FEE
   assert fees==round(report['network_fees_sol']*1e9)
   assert sum(r.get('net_lamports',0) for r in records)==round(report['realized_net_sol']*1e9)
   deposits=sum(r.get('actual_setup',0) for r in closed+unresolved)
   assert round(report['ending_cash_sol']*1e9)+deposits+sum(r['spent']+g.replay.FEE for r in unresolved)-round(report['initial_sol']*1e9)==round(report['realized_net_sol']*1e9)
   # Reconstruct actual own-order pools from saved successful buy/exit events.
   components={k:0. for k in ['historical_spot_signal_to_actual_trigger','entry_delay_spot_movement','entry_pool_friction_and_shared_overlay','exit_delay_spot_movement','exit_pool_friction_and_shared_overlay','network_closed','network_failed_buys']}
   components['network_failed_buys']=sum(r['net_usd'] for r in failed)
   events=[]
   for r in closed+unresolved:
    events.append((r['entry_at'],0,rows[r['coin']]['mint'],r['lot'],r))
    events.append((r['exit_at'],1,rows[r['coin']]['mint'],r['lot'],r))
   events.sort(key=lambda x:x[:4]);tapes={};shared={};fee_cash=0.;buy_fee_cash=0.;checks=0
   def tape(ci):
    if ci not in tapes:
     with np.load(OUT/'tapes'/f"{rows[ci]['mint']}.npz") as z:tapes[ci]={k:z[k] for k in z.files}
    return tapes[ci]
   def historical(ci,t,origin=None):
    z=tape(ci);j=int(origin) if origin is not None else int(np.searchsorted(z['times'],t-rows[ci]['start'],side='right')-1)
    if j<0 or not z['valid'][j]:raise ValueError('Attribution missing pool state')
    return Pool(*map(int,z['pools'][j]))
   def update(ci,t):
    h=historical(ci,t)
    if ci not in shared:shared[ci]=SharedPool(h)
    else:shared[ci].update(h)
    return shared[ci]
   for t,kind,_,lot,r in events:
    ci=r['coin'];pool=update(ci,t)
    if kind==0:
     state=pool.state();net=r['budget']*10000//(10000+sum(state.rates));net-=max(0,net+sum(fee(net,rate) for rate in state.rates)-r['budget'])
     tokens,spent,_=pool.buy(lot,r['budget']);assert tokens==r['tokens'] and spent==r['spent']
     buy_fee_cash+=(spent-net)*r['fx']/1e9
    elif r['status']=='closed':
     state=pool.state();gross=state.reserve*r['tokens']//(state.base+r['tokens']);exact_sell_fees=sum(fee(gross,rate) for rate in state.rates)
     proceeds,_=pool.sell(lot);assert proceeds==r['proceeds'];fee_cash+=exact_sell_fees*r['fx']/1e9
     j=int(lot_j[lot-1]);sig=historical(ci,r['signal_at'],tape(ci)['signal_state'][j]);entry=historical(ci,r['entry_at']);trigger=historical(ci,r['trigger_at']);exitstate=historical(ci,r['exit_at'])
     ps=sig.reserve/sig.base;pe=entry.reserve/entry.base;pt=trigger.reserve/trigger.base;px=exitstate.reserve/exitstate.base
     spent=r['spent'];token=r['tokens'];fx=r['fx']/1e9
     stage=[spent/ps*pt,spent/pe*pt,token*pt,token*px,r['proceeds']]
     values=[stage[0]-spent,stage[1]-stage[0],stage[2]-stage[1],stage[3]-stage[2],stage[4]-stage[3],-2*g.replay.FEE]
     keys=list(components)[:6]
     for k,value in zip(keys,values):components[k]+=value*fx
     np.testing.assert_allclose(sum(values),r['net_lamports'],atol=1e-6);checks+=1
    else:
     try:pool.sell(lot)
     except ValueError:pass
     else:raise ValueError('Unresolved exit unexpectedly fillable')
   np.testing.assert_allclose(sum(components.values()),report['realized_net_usd_entry_fx'],atol=1e-7)
   item['books'][key]=dict(original_barrier_precision_closed=float(closed_labels.mean()),actual_win_rate=report['win_rate'],original_positive_label_loses=int(((closed_labels==1)&~profits).sum()),original_negative_label_wins=int(((closed_labels==0)&profits).sum()),counts=report['counts'],mean_closed_trade_return=float(np.mean([r['return_value'] for r in closed])),components_usd=components,exact_sell_pool_fees_usd=fee_cash,exact_buy_pool_fees_usd=buy_fee_cash,closed_pool_cashflows_verified=checks,
    interpretation='Additive attribution holds actual admitted lots and trigger times fixed. Historical reserve spot marks; pool-friction terms include fees, impact, integer rounding and shared own-order overlay, not independent causal effects. Exact sell pool fees are a subset, not additional expense.')
  audit[variant]=item
 write(OUT/'ATTRIBUTION.json',dict(at=time.time(),models=audit,limitations=['Previously exposed Genesis','Chronological $100 bankroll causes survivor/admission bias','No alternative-policy counterfactual or cutoff optimization','Whole-second timing and pinned latency proxies','Historical flows do not react to own orders'],scope_coins=1000,local_only=True))

def main():
 OUT.mkdir(exist_ok=True)
 with (OUT/'run.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);write(OUT/'process.json',dict(pid=os.getpid(),at=time.time(),argv=sys.argv))
  try:
   rows=read(g.TAPES/'cohort.json');assert len(rows)==1000
   spec=initialize(rows);score(rows,spec);baseline(rows,spec);attribution(rows)
   write(OUT/'COMPLETE.json',dict(at=time.time(),coins=1000,protocol_sha256=sha(OUT/'RUN_PROTOCOL.json'),results_sha256=sha(OUT/'replay/results.json'),attribution_sha256=sha(OUT/'ATTRIBUTION.json')));pulse('complete')
  except Exception as e:
   write(OUT/'ERROR.json',dict(at=time.time(),type=type(e).__name__,message=str(e),traceback=traceback.format_exc()));pulse('error',error=str(e));raise
if __name__=='__main__':main()
