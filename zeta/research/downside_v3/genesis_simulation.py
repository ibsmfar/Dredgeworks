"""Local-only Genesis execution replay for the two trained Zeta 3.0 variants."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[key]='2'
import sys,fcntl,time,traceback,subprocess
from pathlib import Path
import numpy as np
import lightgbm as lgb
from zeta.research.execution_aware_v2 import genesis_replay as replay
from zeta.research.execution_aware_v2.pipeline import ROOT,read,write,sha
OUT=ROOT/'zeta/generated/genesis_zeta_3_20261010_v1'
TAPES=ROOT/'zeta/generated/genesis_zeta_2_barrier_20261007_v1'
MODELS=ROOT/'zeta/generated/zeta_3_20261010_reduced_v1'

def local(path):
 p=Path(path).resolve()
 if str(p).startswith('/Volumes/'):raise RuntimeError('External drive access forbidden')
 return p

def audit(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes,os.PathLike)):local(os.fsdecode(args[0]))
sys.addaudithook(audit)

def pulse(stage,**kwargs):
 d=dict(at=time.time(),pid=os.getpid(),stage=stage,**kwargs);write(OUT/'status.json',d);print(d,flush=True)

def protocol(rows):
 spec=read(MODELS/'PROTOCOL.json');features=read(replay.SOURCE/'protocol.json')['features']
 if features!=spec['features']:raise ValueError('Genesis feature order mismatch')
 models={}
 for v in ('equal_coin','unnormalized'):
  model=local(MODELS/v/'model.txt');trained=read(MODELS/v/'TRAINED.json');policy=read(MODELS/v/'policy.json')
  if sha(model)!=trained['model_sha256'] or trained['rounds']!=550:raise ValueError('Model identity mismatch')
  models[v]=dict(model=str(model),sha256=sha(model),cutoff=policy['cutoff'],stop_loss=-.10)
 d=dict(coins=1000,rows=sum(r['rows'] for r in rows),cohort_sha256=sha(TAPES/'cohort.json'),features=features,models=models,
  ticket_usd=1,initial_cash_usd=100,acquisition_cap_usd=100,take_profit=.2,stop_loss=-.10,horizon_seconds=300,
  buy_delay=replay.DELAY_BUY,sell_delay=replay.DELAY_SELL,extra_feed_delay=0,
  delay_interpretation='Pinned detection-to-confirmation proxies, not calibrated chain execution times; whole-second historical data',
  network_lamports_per_submission=replay.FEE,buy_minimum_bps=100,sell_minimum=0,setup_scenarios=[2039280,0],
  setup_interpretation='Standard ATA deposit per new coin vs hypothetical existing accounts; not verified historical account status',
  models_protocol_sha256=sha(MODELS/'PROTOCOL.json'),local_only=True,retraining=False,cutoff_changes=False,
  exposure='Previously exposed original Genesis cohort',
  code_sha256={str(p.relative_to(ROOT)):sha(p) for p in [Path(__file__),Path(replay.__file__),Path(replay.__file__).with_name('pool.py'),Path(replay.__file__).with_name('cash.py'),Path(replay.__file__).with_name('protocol.py')]})
 f=OUT/'RUN_PROTOCOL.json'
 if f.exists() and read(f)!=d:raise ValueError('Replay protocol changed')
 write(f,d);return d

def validate(rows):
 if len(rows)!=1000 or [r['mint'] for r in rows]!=[r['mint'] for r in read(replay.SOURCE/'cohort.json')['evaluation']]:raise ValueError('Original Genesis cohort differs')
 for i,r in enumerate(rows):
  tape=local(TAPES/'tapes'/f"{r['mint']}.npz");meta=read(tape.with_suffix('.json'));source=local(replay.SOURCE/'coins'/tape.name)
  if sha(tape)!=meta['sha256'] or sha(source)!=r['sha256']:raise ValueError('Genesis tape/cache digest mismatch')
  if not meta['raw_digest_verified'] or not meta['signal_origin_verified']:raise ValueError('Missing origin verification')
  if (i+1)%100==0:pulse('validating_local_genesis',completed=i+1,total=1000)
 write(OUT/'INPUTS_VERIFIED.json',dict(at=time.time(),coins=1000,local_only=True,tape_and_feature_hashes_verified=True))

def score(rows,spec):
 manifest=OUT/'SCORED.json'
 if manifest.exists():
  old=read(manifest)
  if old['protocol_sha256']!=sha(OUT/'RUN_PROTOCOL.json'):raise ValueError('Scoring protocol differs')
  for v,h in old['prediction_sha256'].items():
   if sha(OUT/f'{v}_predictions.npz')!=h:raise ValueError('Scoring checkpoint changed')
  return
 models={v:lgb.Booster(model_file=d['model']) for v,d in spec['models'].items()};parts={v:[] for v in models}
 for i,r in enumerate(rows):
  with np.load(replay.SOURCE/'coins'/f"{r['mint']}.npz") as z:
   for v,m in models.items():parts[v].append(m.predict(z['x'],num_threads=2))
  if (i+1)%100==0:pulse('scoring_genesis',completed=i+1,total=1000)
 for v in models:
  p=np.concatenate(parts[v]);assert len(p)==spec['rows'] and np.isfinite(p).all()
  np.savez_compressed(OUT/f'{v}_predictions.npz',p=p)
 write(manifest,dict(at=time.time(),coins=1000,protocol_sha256=sha(OUT/'RUN_PROTOCOL.json'),prediction_sha256={v:sha(OUT/f'{v}_predictions.npz') for v in models}))

def run_books(rows,spec,limit=None):
 use=rows[:limit] if limit else rows;folder=OUT/(f'smoke_{limit}' if limit else 'replay');folder.mkdir(exist_ok=True);results={};n=sum(r['rows'] for r in use)
 for v,d in spec['models'].items():
  with np.load(OUT/f'{v}_predictions.npz') as z:scores=z['p'][:n]
  for setup in spec['setup_scenarios']:
   key=v+('_standard_ata' if setup else '_existing_accounts');dest=folder/f'{key}.json'
   if dest.exists():
    results[key]=read(dest);continue
   pulse('simulating',variant=v,scenario=key,coins=len(use))
   # Both Zeta3 variants retain the original -10% stop. Base variant1 sets that stop.
   report,trades,timeline=replay.simulate(use,scores,1,d['cutoff'],setup)
   report['variant']='Zeta 3.0 '+v;report['weighting_variant']=v
   if not report['cash_reconciled']:raise ValueError('Cash reconciliation failed')
   write(folder/f'{key}_trades.json',trades);np.savez_compressed(folder/f'{key}_timeline.npz',timeline=timeline);write(dest,report);results[key]=report
 write(folder/'results.json',results)
 write(folder/'COMPLETE.json',dict(at=time.time(),coins=len(use),scope='smoke' if limit else 'full_genesis',protocol_sha256=sha(OUT/'RUN_PROTOCOL.json'),results_sha256=sha(folder/'results.json'),books=list(results)))
 if not limit:plot(folder,results)

def plot(folder,results):
 import matplotlib
 matplotlib.use('Agg')
 import matplotlib.pyplot as plt
 fig,axes=plt.subplots(2,1,figsize=(11,8),sharex=True);origin=None
 for key,r in results.items():
  with np.load(folder/f'{key}_timeline.npz') as z:t=z['timeline']
  if not len(t):continue
  if origin is None:origin=t[0,0]
  ix=np.unique(np.r_[np.arange(0,len(t),max(1,len(t)//15000)),len(t)-1]);x=(t[ix,0]-origin)/3600;fx=r['initial_fx']/1e9
  color='#8950b5' if r['weighting_variant']=='equal_coin' else '#e83e8c';style='-' if r['setup_lamports_per_new_coin'] else '--'
  axes[0].plot(x,t[ix,3]*fx,color=color,ls=style,label=key)
  dd=np.maximum.accumulate(np.r_[r['initial_sol']*1e9,t[:,5]])[1:]-t[:,5];axes[1].plot(x,dd[ix]*fx,color=color,ls=style)
 axes[0].set(title='Zeta 3.0 / Genesis 1000 coins / $1 entries / $100 cash and acquisition cap',ylabel='Realized net PnL ($, initial FX)');axes[1].set(ylabel='Cost-book drawdown ($)',xlabel='Hours from first admitted event')
 for ax in axes:ax.grid(alpha=.2)
 axes[0].legend();fig.tight_layout();fig.savefig(folder/'pnl_drawdown.png',dpi=160);plt.close(fig)

def main():
 OUT.mkdir(exist_ok=True)
 with (OUT/'run.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);write(OUT/'process.json',dict(pid=os.getpid(),at=time.time(),command=sys.argv))
  try:
   rows=read(TAPES/'cohort.json');spec=protocol(rows);write(OUT/'cohort.json',rows)
   link=OUT/'tapes'
   if not link.exists():link.symlink_to(local(TAPES/'tapes'),target_is_directory=True)
   if local(link)!=local(TAPES/'tapes'):raise ValueError('Unexpected tapes directory')
   replay.OUT=OUT
   validate(rows);score(rows,spec);run_books(rows,spec,20);run_books(rows,spec)
   write(OUT/'COMPLETE.json',dict(at=time.time(),coins=1000,protocol_sha256=sha(OUT/'RUN_PROTOCOL.json'),replay_complete_sha256=sha(OUT/'replay/COMPLETE.json')));pulse('complete',coins=1000)
  except Exception as e:
   write(OUT/'ERROR.json',dict(at=time.time(),type=type(e).__name__,message=str(e),traceback=traceback.format_exc()));pulse('error',message=str(e));raise
if __name__=='__main__':main()
