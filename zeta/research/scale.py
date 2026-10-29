"""Frozen Zeta scaling: separate preparation and ML processes."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'): os.environ[key]='2'
import sys,json,time,hashlib,fcntl,subprocess,shutil,traceback
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'alpha/generated/zeta_scale_20261003_v1'
OLD=ROOT/'alpha/generated/multiday_lightgbm_20261001_v1'
BASE=ROOT/'alpha/generated/barrier_lightgbm_20261002_p20_m10_small_v1'
HIST=ROOT/'alpha/generated/barrier_history_20261002_v1'
def sha(p):
 h=hashlib.sha256()
 with Path(p).open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
def read(p):return json.loads(Path(p).read_text())
def write(p,d):
 p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix(p.suffix+'.tmp');tmp.write_text(json.dumps(d,indent=2,allow_nan=False));tmp.replace(p)
def status(stage,**kw):
 d=dict(stage=stage,pid=os.getpid(),updated=time.time(),**kw);write(OUT/'status.json',d);print(json.dumps(d),flush=True)
def archive_index(day,policy,s):
 from datetime import date
 manifest=s.validate_existing(s.ARCHIVE,policy,date.fromisoformat(day),deep=False)
 folder=s.ARCHIVE/'raw_day_shards'/policy/day;path=folder/manifest['shard']['file'];st=path.stat()
 for cached in (OUT/'indexes'/f'{policy}.json',OLD/'indexes'/f'{policy}.json'):
  if cached.exists():
   idx=read(cached)
   assert st.st_size==idx['bytes'] and st.st_mtime_ns==idx['mtime_ns'] and sha(folder/'archive.manifest.json')==idx['manifest_sha256']
   return path,idx
 locations={};offset=0;count=0
 with path.open('rb',buffering=0) as f:
  while offset<st.st_size:
   f.seek(offset);raw=f.read(s.PREFIX.size)
   if len(raw)!=s.PREFIX.size:raise ValueError('Truncated shard prefix')
   magic,hs,ps=s.PREFIX.unpack(raw)
   if magic!=s.MAGIC or hs>1000000 or ps>512*1024**2:raise ValueError('Invalid archive header')
   h=json.loads(f.read(hs));locations.setdefault(str(h['window_id']),[]).append([h['page_ordinal'],offset])
   offset+=s.PREFIX.size+hs+ps+s.DIGEST_BYTES;count+=1
   if count%500==0:status('indexing',day=day,policy=policy,records=count,offset=offset,bytes=st.st_size)
 assert offset==st.st_size and count==manifest['records']
 idx=dict(bytes=st.st_size,mtime_ns=st.st_mtime_ns,manifest_sha256=sha(folder/'archive.manifest.json'),locations=locations)
 write(OUT/'indexes'/f'{policy}.json',idx)
 return path,idx

def freeze():
 if (OUT/'protocol.json').exists():return
 d=read(OLD/'candidates.json');old=read(BASE/'protocol.json');cohort=read(OLD/'cohort.json')
 seen={r['mint'] for rs in cohort['validation'].values() for r in rs}
 train={day:d['train'][day] for day in sorted(d['train']) if day<='2026-08-17'}
 selection={day:d['train'][day] for day in ('2026-08-22','2026-08-23')}
 evaluation={day:[ws for ws in v if ws[0]['mint'] not in seen] for day,v in d['validation'].items()}
 p=dict(train=train,selection=selection,evaluation=evaluation,original200=old['splits']['train'],features=read(ROOT/'alpha/zeta/BASELINE.json')['features'],parameters=old['parameters'],rounds=274,sizes=[200,1000,5000],excluded_old_validation=sorted(seen),created=time.time(),code_sha256=sha(__file__))
 assert all(len(v)>=625 for v in train.values()) and all(len(v)>=250 for v in evaluation.values())
 assert max(w['end_epoch_exclusive'] for v in train.values() for ws in v for w in ws)<min(ws[0]['migrated_epoch'] for v in selection.values() for ws in v)
 assert max(w['end_epoch_exclusive'] for v in selection.values() for ws in v for w in ws)<min(ws[0]['migrated_epoch'] for v in evaluation.values() for ws in v)
 write(OUT/'protocol.json',p);write(OUT/'cohort.json',dict(train=p['original200'],selection=[],evaluation=[]));write(OUT/'exclusions.json',[])

def prepare(split,target):
 # This process imports torch/decoder helpers, never LightGBM or sklearn.
 from core.readers.coins import CoinSource
 from core.readers.corpus import helpers
 from core.ml.quiet_features import prepare as replay
 from core.ml.window_features import extras
 from core.ml.window_features import context
 from core.ml.barrier_labels import first_touch
 s=helpers();proto=read(OUT/'protocol.json');cohort=read(OUT/'cohort.json');excluded=read(OUT/'exclusions.json');indices={}
 if split=='evaluation':assert (OUT/'frozen_selection.json').exists()
 original={r['mint']:(i,r) for i,r in enumerate(proto['original200'])}
 legacy=dict(np.load(BASE/'train.npz')) if split=='train' else None
 wanted=target//len(proto[split]);started=time.time()
 for day,windows in proto[split].items():
  preferred=[ws for ws in windows if ws[0]['mint'] in original] if split=='train' else []
  candidates=preferred+[ws for ws in windows if ws not in preferred]
  for ws in candidates:
   completed=[r for r in cohort[split] if r['day']==day and (OUT/'coins'/f"{r['mint']}.json").exists()]
   if len(completed)>=wanted:break
   coin=ws[0];mint=coin['mint'];dest=OUT/'coins'/f'{mint}.npz';meta=dest.with_suffix('.json')
   if meta.exists():
    info=read(meta);assert sha(dest)==info['sha256']
    if not any(r['mint']==mint for r in cohort[split]):cohort[split].append(info);write(OUT/'cohort.json',cohort)
    continue
   if any(x['mint']==mint for x in excluded):continue
   if shutil.disk_usage(ROOT).free<10*1024**3:raise RuntimeError('Local free space below10GiB reserve')
   status('preparing',split=split,target=target,completed=sum((OUT/'coins'/f"{r['mint']}.json").exists() for r in cohort[split]),day=day,mint=mint)
   if mint in original and split=='train':
    i,row=original[mint];oldpath=HIST/'coins'/f'{mint}.npz';assert sha(oldpath)==read(oldpath.with_suffix('.json'))['sha256']
    mask=legacy['ids']==i;data={k:legacy[k][mask] for k in ('barrier','outcome','k','age','touch_delay')};data['x']=np.load(oldpath)['transaction'];audit=dict(reused_verified_original=True)
   else:
    if s.normalize_quote_mint(coin['quote_mint'])!=s.WSOL_MINT:
     excluded.append(dict(mint=mint,day=day,reason='non_SOL'));write(OUT/'exclusions.json',excluded);continue
    loc={}
    unreadable=False
    for w in ws:
     policy=w['policy_version']
     try:
      if policy not in indices:
       indices[policy]=archive_index(day,policy,s)
      path,idx=indices[policy];loc[w['id']]=[(n,path,o) for n,o in idx['locations'][str(w['id'])]]
     except OSError as error:
      if split!='evaluation' or error.errno!=5:raise
      affected=[g[0]['mint'] for g in windows if any(v['policy_version']==policy for v in g)]
      for affected_mint in affected:
       if not any(e['mint']==affected_mint for e in excluded):excluded.append(dict(mint=affected_mint,day=day,split=split,reason='user_authorized_unreadable_shard',policy=policy,error=str(error),at=time.time()))
      write(OUT/'exclusions.json',excluded)
      status('shard_skipped',day=day,policy=policy,error=str(error),affected_candidates=len(affected))
      unreadable=True;break
    if unreadable:continue
    source=CoinSource(day,coin,ws,loc);gen=source.transactions()
    try:
     first=next(gen,None)
     if first is None:raise ValueError('Missing opening swap')
     if any(v.buy and v.quote_lamports>=100_000_000_000 for v in first):
      excluded.append(dict(mint=mint,day=day,reason='opening_buy_ge100SOL'));write(OUT/'exclusions.json',excluded);continue
     txs=[first,*gen]
    except OSError as error:
     if split!='evaluation' or error.errno!=5:raise
     # A payload read can fail after its manifest/index succeeded. The filename
     # identifies the shard; if unavailable, exclude this coin only, not guesses.
     failed=[v['policy_version'] for v in ws if v['policy_version'] in str(error.filename or '')]
     affected=[g[0]['mint'] for g in windows if any(v['policy_version'] in failed for v in g)] if failed else [mint]
     for affected_mint in affected:
      if not any(e['mint']==affected_mint for e in excluded):excluded.append(dict(mint=affected_mint,day=day,split=split,reason='user_authorized_unreadable_shard',policies=failed,error=str(error),at=time.time()))
     write(OUT/'exclusions.json',excluded)
     status('shard_skipped',day=day,policies=failed,error=str(error),affected_candidates=len(affected))
     continue
    finally:gen.close()
    fx=read(OLD/f'fx_{day}.json')['usd_per_quote'];c=replay(lambda:iter(txs),mint,source.graduation,source.coverage_end,fx)
    x=c.x.numpy();t=np.rint(x[:,5].astype(float)*43200).astype(np.int64);real=np.flatnonzero(x[:,9]==1);n=len(x);ii=np.arange(n)
    ends=np.zeros(n,bool);size=np.zeros(n);net=np.zeros(n);begin=ii.copy();offset=0
    for tx in txs:
     ix=real[offset:offset+len(tx)];end=ix[-1];ends[end]=True;begin[end]=ix[0];q=np.array([v.quote_amount*fx for v in tx]);b=np.array([v.buy for v in tx]);size[end]=q.sum();net[end]=q[b].sum()-q[~b].sum();offset+=len(tx)
    assert offset==len(real)
    full=np.column_stack([x,extras(x,t,ends),context(x,t,ends,size,begin)])
    z=full[:,:25].astype(float).copy();z[:,0]=np.sign(net)*np.log1p(np.abs(net));prev=np.r_[-1,np.maximum.accumulate(np.where(ends,ii,-1))[:-1]];before=np.maximum(begin-1,0)
    z[ends,2]=x[ends,7]-x[before[ends],7];z[ends&(prev<0),2]=0;z[ends,3]=np.log1p(np.where(prev>=0,t-t[np.maximum(prev,0)],0)[ends]);z=z[:,[j for j in range(25) if j!=1]]
    # Exactly the original label tape: valid completed-transaction/quiet origins only.
    valid=c.y.numpy()!=-100;age=t[valid];kind=c.kinds.numpy()[valid];price=full[valid,7]
    y,touch=first_touch(age,price,source.coverage_end-source.graduation,upper=.20,lower=.10)
    eligible=y!=-100;active=np.flatnonzero(eligible&(kind==0));quiet=np.flatnonzero(eligible&(kind==1))
    if split=='train' and len(active)>1000:active=active[np.linspace(0,len(active)-1,1000,dtype=int)]
    take=np.sort(np.r_[active,quiet]);assert len(take)>0
    data=dict(x=z[valid][take].astype(np.float32),barrier=(y[take]==1).astype(np.int8),outcome=y[take],k=kind[take],age=age[take],touch_delay=np.where(touch[take]>=0,age[np.maximum(touch[take],0)]-age[take],-1))
    row=dict(mint=mint,day=day,start=source.graduation,end=source.coverage_end)
    audit=dict(swaps=sum(map(len,txs)),transactions=len(txs),digest=c.audit['digest'],non_swap_transfers=source.non_swap_transfers)
   assert data['x'].shape[1]==24 and not np.isinf(data['x']).any()
   # For previously prepared selection coins, independently verify full replay parity.
   pilot=read(BASE/'protocol.json')['splits']
   for oldsplit in ('threshold_selection',):
    matches=[(i,r) for i,r in enumerate(pilot[oldsplit]) if r['mint']==mint]
    if matches and split=='selection':
     oi,_=matches[0];od=dict(np.load(BASE/f'{oldsplit}.npz'));mask=od['ids']==oi
     for key in ('barrier','outcome','k','age','touch_delay'):np.testing.assert_array_equal(data[key],od[key][mask])
     np.testing.assert_allclose(data['x'],np.load(HIST/'coins'/f'{mint}.npz')['transaction'],rtol=1e-6,atol=1e-6,equal_nan=True)
     audit['pilot_full_replay_parity']=True
   dest.parent.mkdir(exist_ok=True);tmp=dest.with_suffix('.tmp.npz');np.savez_compressed(tmp,**data);tmp.replace(dest)
   record=dict(row);record.update(sha256=sha(dest),rows=len(data['k']),active=int((data['k']==0).sum()),seconds=time.time()-started,audit=audit)
   write(meta,record)
   if not any(r['mint']==mint for r in cohort[split]):cohort[split].append(record)
   write(OUT/'cohort.json',cohort)
  assert sum(r['day']==day and (OUT/'coins'/f"{r['mint']}.json").exists() for r in cohort[split])>=wanted,f'Insufficient eligible coins {day}'
 write(OUT/f'prepare_{split}_{target}.done',dict(completed=time.time(),seconds=time.time()-started));status('prepared',split=split,target=target)

def rows_for(split,n=None):
 p=read(OUT/'protocol.json');c=read(OUT/'cohort.json')[split]
 if split!='train':return c
 original=p['original200'];seen={r['mint'] for r in original};extra=[r for r in c if r['mint'] not in seen];days=sorted(p['train']);byday={day:[r for r in extra if r['day']==day] for day in days}
 ordered=original+[byday[day][i] for i in range(max([len(v) for v in byday.values()]+[0])) for day in days if i<len(byday[day])]
 return ordered[:n]
def load(split,n=None):
 rows=rows_for(split,n);parts={k:[] for k in ('x','barrier','outcome','k','age','ids')}
 for i,r in enumerate(rows):
  path=OUT/'coins'/f"{r['mint']}.npz";assert sha(path)==read(path.with_suffix('.json'))['sha256']
  with np.load(path) as z:
   for k in parts:parts[k].append(np.full(len(z['k']),i,np.int32) if k=='ids' else z[k])
 return {k:np.concatenate(v) for k,v in parts.items()},rows

def fit(n):
 import lightgbm as lgb
 from core.ml.barrier_metrics import weights,thresholds,scores
 path=OUT/'fits'/str(n);path.mkdir(parents=True,exist_ok=True)
 if (path/'COMPLETE.json').exists():return
 t,rows=load('train',n);v,vrows=load('selection');p=read(OUT/'protocol.json');w=weights(t);w*=len(w)/w.sum();history={};started=time.time()
 ds=lgb.Dataset(t['x'],label=t['barrier'],weight=w,feature_name=p['features']);dv=lgb.Dataset(v['x'],label=v['barrier'],reference=ds)
 aw=[weights(t,0),weights(v,0)]
 def metric(pred,d):
  ww=aw[0 if d is ds else 1];q=np.clip(pred,1e-15,1-1e-15);y=d.get_label();return 'equal_coin_active_loss',float(ww@(-y*np.log(q)-(1-y)*np.log1p(-q))/ww.sum()),False
 def pulse(env):
  if (env.iteration+1)%25==0:status('fitting',coins=n,round=env.iteration+1,seconds=time.time()-started)
 if (path/'model.txt').exists() and (path/'original_model_parity.json').exists() and n==200:
  model=lgb.Booster(model_file=str(path/'model.txt'));assert model.current_iteration()==274
  # Recover diagnostics from saved trees after post-fit interruption; no new fit.
  for name,data,ww in zip(('train','selection'),(t,v),aw):
   raw=np.zeros(len(data['k']));loss=[]
   for iteration in range(274):
    raw+=model.predict(data['x'],raw_score=True,start_iteration=iteration,num_iteration=1,num_threads=2)
    q=np.clip(1/(1+np.exp(-raw)),1e-15,1-1e-15);y=data['barrier']
    loss.append(float(ww@(-y*np.log(q)-(1-y)*np.log1p(-q))/ww.sum()))
   np.testing.assert_allclose(q,model.predict(data['x'],num_threads=2),rtol=0,atol=1e-12)
   history[name]={'equal_coin_active_loss':loss}
  write(path/'recovered_postfit.json',dict(at=time.time(),model_sha256=sha(path/'model.txt'),retrained=False))
 else:
  model=lgb.train(p['parameters'],ds,num_boost_round=274,valid_sets=[ds,dv],valid_names=['train','selection'],feval=metric,callbacks=[lgb.record_evaluation(history),pulse])
 model.save_model(str(path/'model.txt'));vp=model.predict(v['x']);tp=model.predict(t['x'])
 if n==200:
  frozen=lgb.Booster(model_file=str(HIST/'transaction.txt'));original_p=frozen.predict(t['x'],num_threads=2)
  np.testing.assert_allclose(tp,original_p,rtol=0,atol=1e-10)
  write(path/'original_model_parity.json',dict(max_prediction_difference=float(np.max(np.abs(tp-original_p))),verified=True))
 pol=thresholds(v,vp,vrows,'barrier')['0.5']
 write(path/'policy.json',pol);write(path/'history.json',history)
 gain=model.feature_importance('gain');splits=model.feature_importance('split')
 write(path/'features.json',[dict(feature=f,gain=float(g),gain_share=float(g/gain.sum()),splits=int(s),gain_per_split=float(g/s) if s else 0.) for f,g,s in zip(p['features'],gain,splits)])
 np.savez_compressed(path/'selection_predictions.npz',p=vp)
 result=dict(coins=n,training_rows=len(t['k']),seconds=time.time()-started,model_sha256=sha(path/'model.txt'),train=scores(t,t['barrier'],tp),selection=scores(v,v['barrier'],vp),training_frequency=float(weights(t,0)@t['barrier']/weights(t,0).sum()),policy=pol,finished=time.time())
 write(path/'COMPLETE.json',result);status('fit_complete',coins=n,seconds=result['seconds'])

def supervisor():
 lock=(OUT/'supervisor.lock').open('w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);write(OUT/'supervisor.json',dict(pid=os.getpid(),started=time.time()))
 def child(runtime,*args):
  subprocess.run([str(ROOT/runtime/'bin/python'),'-u','-m','alpha.zeta.scale',*map(str,args)],cwd=ROOT,check=True)
 freeze()
 for n in (200,1000,5000):
  child('.venv-rl','prepare','train',n)
  child('.venv-rl','prepare','selection',500)
  child('.venv-ml','fit',n)
  if n==1000:write(OUT/'runtime_checkpoint.json',dict(fit=read(OUT/'fits/1000/COMPLETE.json')['seconds'],free_bytes=shutil.disk_usage(ROOT).free,at=time.time()))
 write(OUT/'frozen_selection.json',dict(at=time.time(),models={str(n):read(OUT/f'fits/{n}/COMPLETE.json') for n in (200,1000,5000)}))
 child('.venv-rl','prepare','evaluation',1000)
 # Report module is finalized while preparation runs. Never claim completion without it.
 subprocess.run([str(ROOT/'.venv-ml/bin/python'),'-u','-m','alpha.zeta.scale_report'],cwd=ROOT,check=True)
 status('complete')
if __name__=='__main__':
 try:
  mode=sys.argv[1]
  if mode=='freeze':freeze()
  elif mode=='prepare':prepare(sys.argv[2],int(sys.argv[3]))
  elif mode=='fit':fit(int(sys.argv[2]))
  elif mode=='supervisor':supervisor()
 except Exception:
  status('error',error=traceback.format_exc());raise
