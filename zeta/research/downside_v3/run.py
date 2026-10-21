"""Resumable read-only archive preparation; fixed cost-sensitive Zeta fits."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[key]='2'
import argparse,fcntl,hashlib,json,math,shutil,subprocess,time,traceback
from collections import defaultdict
from pathlib import Path
import numpy as np
from .core import multipliers,training_weights,window_worst
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'zeta/generated/zeta_3_20261009_v1'
SOURCE=ROOT/'zeta/generated/zeta_scale_20261003_v1'
TUNE=ROOT/'zeta/generated/zeta_tune_20261004_v1'

def read(p):return json.loads(Path(p).read_text())
def sha(p):
 h=hashlib.sha256()
 with Path(p).open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
def write(p,d):
 p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix(p.suffix+'.tmp');tmp.write_text(json.dumps(d,indent=2,allow_nan=False)+'\n');tmp.replace(p)
def pulse(stage,**kw):
 d=dict(at=time.time(),pid=os.getpid(),stage=stage,**kw);write(OUT/'status.json',d);print(json.dumps(d),flush=True)
def protocol():
 path=OUT/'PROTOCOL.json'
 if path.exists():
  d=read(path)
  if sha(__file__)!=d['run_code_sha256'] or sha(Path(__file__).with_name('core.py'))!=d['core_code_sha256']:raise ValueError('Code changed from pinned protocol; preserve run and review before resume')
  return d
 from zeta.research.scale import rows_for
 old=read(SOURCE/'protocol.json');winner=read(TUNE/'WINNER.json')['winner'];frozen=read(ROOT/'zeta/research/FROZEN_CURRENT.json')
 cohorts={k:rows_for(k,5000 if k=='train' else None) for k in ('train','selection','evaluation')}
 for a,b in (('train','selection'),('selection','evaluation')):
  if max(r['end']+4 for r in cohorts[a])>=min(r['start'] for r in cohorts[b]):raise ValueError('Cohort horizon overlap')
 d=dict(name='Zeta 3.0',at=time.time(),cohorts=cohorts,features=old['features'],parameters=dict(old['parameters'],**winner['parameters']),rounds=550,
  original=frozen,original_model=str(TUNE/'model.txt'),window_seconds=4,weight_formula='Stop-first: x=max(1,-worst_return/0.10); multiplier=1+x*ln(x). Wins/timeouts: 1.',
  variants=['equal_coin','unnormalized'],normalization='equal_coin restores original total mass for each coin/activity kind before global sum-to-row-count scaling; unnormalized multiplies existing weights then only global scaling',
  target='Original cached binary barrier labels, price reference and origin rows unchanged',
  execution_assumptions='None in training. Economic validation is price proxy, not verified fills: observed held mark at crossing+1s (timeout deadline+1s), fixed 20k lamport pair fee at original daily FX on illustrative $1 evaluation tickets; no pool impact/setup/failure model.',
  cutoff_selection='Aug23 development only: maximum equal-coin proxy net contribution with >=20 admitted coins. Also report original frozen policy and matched baseline trade counts. Not probability thresholds comparable to original.',
  tuning=False,folds=False,early_stopping=False,exposure='All reused cohorts previously exposed; not untouched',
  limitations=['Whole-second timing and float32 original feature prices','Four-second worst mark is a severity statistic, not an assumed fill','Historical transaction marks are not executable order prices','No hypothetical order size enters training','Cost-sensitive scores are not calibrated win probabilities','Outcome weights can emphasize correlated crash rows'],
  run_code_sha256=sha(__file__),core_code_sha256=sha(Path(__file__).with_name('core.py')),
  original_protocol_sha256=sha(SOURCE/'protocol.json'),original_cohort_sha256=sha(SOURCE/'cohort.json'))
 if sha(TUNE/'model.txt')!=frozen['model_sha256']:raise ValueError('Frozen model hash mismatch')
 write(path,d);return d

def archive_index(day,policy,helper):
 from datetime import date
 manifest=helper.validate_existing(helper.ARCHIVE,policy,date.fromisoformat(day),deep=False)
 folder=helper.ARCHIVE/'raw_day_shards'/policy/day;path=folder/manifest['shard']['file'];stat=path.stat();digest=sha(folder/'archive.manifest.json')
 for base in (OUT/'indexes',SOURCE/'indexes',ROOT/'alpha/generated/multiday_lightgbm_20261001_v1/indexes',ROOT/'zeta/generated/zeta_v2_setup/indexes'):
  f=base/(policy+'.json')
  if f.exists():
   d=read(f)
   if (stat.st_size,stat.st_mtime_ns,digest)==(d['bytes'],d['mtime_ns'],d['manifest_sha256']):return path,d
 locations={};offset=count=0
 with path.open('rb',buffering=0) as f:
  while offset<stat.st_size:
   f.seek(offset);raw=f.read(helper.PREFIX.size)
   if len(raw)!=helper.PREFIX.size:raise ValueError('Truncated archive prefix')
   magic,hs,ps=helper.PREFIX.unpack(raw)
   if magic!=helper.MAGIC or hs>1000000 or ps>512*1024**2:raise ValueError('Invalid archive prefix')
   header=json.loads(f.read(hs));locations.setdefault(str(header['window_id']),[]).append([header['page_ordinal'],offset]);offset+=helper.PREFIX.size+hs+ps+helper.DIGEST_BYTES;count+=1
   if count%1000==0:pulse('indexing',day=day,records=count,offset=offset)
 if offset!=stat.st_size or count!=manifest['records']:raise ValueError('Archive record count mismatch')
 d=dict(bytes=stat.st_size,mtime_ns=stat.st_mtime_ns,manifest_sha256=digest,locations=locations);write(OUT/'indexes'/(policy+'.json'),d);return path,d

def reconstruct(source,txs,fx,cache):
 from alpha.gru.quiet import prepare
 from alpha.lightgbm.fixed_trial import extras
 from alpha.lightgbm.multiday_data import context
 from alpha.barrier_lightgbm.labels import first_touch
 c=prepare(lambda:iter(txs),source.coin['mint'],source.graduation,source.coverage_end,fx)
 x=c.x.numpy();t=np.rint(x[:,5].astype(float)*43200).astype(np.int64);ii=np.arange(len(x));real=np.flatnonzero(x[:,9]==1)
 ends=np.zeros(len(x),bool);size=np.zeros(len(x));net=np.zeros(len(x));begin=ii.copy();offset=0
 for tx in txs:
  indices=real[offset:offset+len(tx)];end=indices[-1];ends[end]=True;begin[end]=indices[0];q=np.array([s.quote_amount*fx for s in tx]);b=np.array([s.buy for s in tx]);size[end]=q.sum();net[end]=q[b].sum()-q[~b].sum();offset+=len(tx)
 if offset!=len(real):raise ValueError('Swap count mismatch')
 full=np.column_stack([x,extras(x,t,ends),context(x,t,ends,size,begin)])
 z=full[:,:25].astype(float).copy();z[:,0]=np.sign(net)*np.log1p(np.abs(net));previous=np.r_[-1,np.maximum.accumulate(np.where(ends,ii,-1))[:-1]];before=np.maximum(begin-1,0)
 z[ends,2]=x[ends,7]-x[before[ends],7];z[ends&(previous<0),2]=0;z[ends,3]=np.log1p(np.where(previous>=0,t-t[np.maximum(previous,0)],0)[ends]);z=z[:,[j for j in range(25) if j!=1]].astype(np.float32)
 kinds=c.kinds.numpy();lookup=defaultdict(list)
 for i in np.flatnonzero(kinds>=0):lookup[(int(t[i]),int(kinds[i]))].append(i)
 positions=[];last=-1
 for row,a,k in zip(cache['x'],cache['age'],cache['k']):
  candidates=[i for i in lookup[(int(a),int(k))] if i>last and np.allclose(z[i],row,rtol=2e-6,atol=2e-6,equal_nan=True)]
  if len(candidates)!=1:raise ValueError('Original decision feature/origin parity failed')
  last=candidates[0];positions.append(last)
 # Match labels on original scorable tape; preserve same-second transaction order.
 valid=c.y.numpy()!=-100;indices=np.flatnonzero(valid);full_to_valid=np.full(len(x),-1,int);full_to_valid[indices]=np.arange(len(indices));origins=full_to_valid[positions]
 if (origins<0).any():raise ValueError('Unscorable cached origin')
 age=t[valid];price=full[valid,7];out,touch=first_touch(age,price,source.coverage_end-source.graduation,upper=.2,lower=.1)
 np.testing.assert_array_equal(out[origins],cache['outcome'])
 reconstructed_delay=np.where(touch[origins]>=0,age[np.maximum(touch[origins],0)]-cache['age'],-1)
 np.testing.assert_array_equal(reconstructed_delay,cache['touch_delay'])
 # Later full scorable marks include cache-tail coverage required for +4s.
 scorable=kinds>=0;all_indices=np.flatnonzero(scorable);all_t=t[scorable];all_p=full[scorable,7];mapping=np.full(len(x),-1,int);mapping[all_indices]=np.arange(len(all_indices))
 n=len(origins);worst=np.full(n,np.nan);cross=np.empty(n);delayed=np.empty(n);endpoint=np.empty(n);cross_at=np.empty(n)
 for i,(origin,full_origin) in enumerate(zip(origins,positions)):
  anchor=price[origin];kind=out[origin]
  if kind in (-1,1):
   hit=int(touch[origin]);raw=int(indices[hit]);at=float(t[raw]);j=int(mapping[raw]);cross[i]=np.expm1(full[raw,7]-anchor)
   if kind==-1:
    if at+4>=source.coverage_end-source.graduation:raise ValueError('Incomplete severity horizon')
    worst[i]=np.expm1(window_worst(all_t,all_p,j,4)-anchor)
  else:
   at=float(cache['age'][i]+300);j=int(np.searchsorted(all_t,at,side='right')-1);cross[i]=np.expm1(all_p[j]-anchor)
  cross_at[i]=at
  j=int(np.searchsorted(all_t,at+1,side='right')-1);delayed[i]=np.expm1(all_p[j]-anchor)
  j=int(np.searchsorted(all_t,cache['age'][i]+300,side='right')-1);endpoint[i]=np.expm1(all_p[j]-anchor)
 return dict(worst_return=worst,multiplier=multipliers(cache['outcome'],worst),crossing_return=cross,one_second_mark_return=delayed,endpoint_return=endpoint,crossing_age=cross_at),c.audit

def prepare(limit=None):
 from alpha.gru.archive import CoinSource,helpers
 spec=protocol();helper=helpers();oldproto=read(SOURCE/'protocol.json');indexes={};complete=0;start=time.time();total=sum(map(len,spec['cohorts'].values()))
 for split,rows in spec['cohorts'].items():
  for ordinal,row in enumerate(rows):
   mint=row['mint'];dest=OUT/'severity'/f'{mint}.npz';meta=dest.with_suffix('.json');sourcefile=SOURCE/'coins'/f'{mint}.npz';oldmeta=read(sourcefile.with_suffix('.json'))
   if meta.exists():
    d=read(meta)
    if sha(dest)!=d['sha256'] or d['source_sha256']!=oldmeta['sha256'] or sha(sourcefile)!=oldmeta['sha256']:raise ValueError('Checkpoint/source changed')
    complete+=1;continue
   if shutil.disk_usage(ROOT).free<10*1024**3:raise RuntimeError('Local disk below 10GiB; checkpoint preserved')
   pulse('preparing',completed=complete,total=total,split=split,ordinal=ordinal,mint=mint,elapsed_seconds=time.time()-start)
   if sha(sourcefile)!=oldmeta['sha256']:raise ValueError('Original source hash mismatch')
   windows=next(ws for ws in oldproto[split][row['day']] if ws[0]['mint']==mint);locations={}
   for window in windows:
    policy=window['policy_version']
    if policy not in indexes:indexes[policy]=archive_index(row['day'],policy,helper)
    shard,index=indexes[policy];locations[window['id']]=[(page,shard,offset) for page,offset in index['locations'][str(window['id'])]]
   source=CoinSource(row['day'],windows[0],windows,locations);txs=list(source.transactions());fx=read(ROOT/'alpha/generated/multiday_lightgbm_20261001_v1'/f"fx_{row['day']}.json")['usd_per_quote']
   with np.load(sourcefile) as z:cache={k:z[k] for k in z.files}
   arrays,audit=reconstruct(source,txs,fx,cache)
   expected=oldmeta.get('audit',{}).get('digest')
   if expected and audit['digest']!=expected:raise ValueError('Original transaction digest mismatch')
   dest.parent.mkdir(parents=True,exist_ok=True);tmp=dest.with_suffix('.tmp.npz');np.savez_compressed(tmp,**arrays);tmp.replace(dest)
   write(meta,dict(mint=mint,split=split,ordinal=ordinal,rows=len(cache['age']),source_sha256=oldmeta['sha256'],sha256=sha(dest),features_verified=len(cache['age']),labels_verified=len(cache['age']),audit=audit,fx=fx,at=time.time()))
   complete+=1;write(OUT/'preparation_progress.json',dict(completed=complete,total=total,last=mint,at=time.time(),elapsed_seconds=time.time()-start))
   if limit and complete>=limit:pulse('smoke_prepared',completed=complete,total=total);return
 write(OUT/'DATA_READY.json',dict(at=time.time(),completed=complete,total=total,protocol_sha256=sha(OUT/'PROTOCOL.json')));pulse('data_ready',completed=complete,total=total)

def matrix(rows):
 parts={k:[] for k in ('x','y','k','ids','outcome','multiplier','crossing_return','one_second_mark_return','worst_return','fee_return')}
 for i,row in enumerate(rows):
  src=SOURCE/'coins'/f"{row['mint']}.npz";s=OUT/'severity'/src.name;meta=read(s.with_suffix('.json'))
  if sha(src)!=meta['source_sha256'] or sha(s)!=meta['sha256']:raise ValueError('Matrix source checkpoint changed')
  with np.load(src) as z,np.load(s) as v:
   n=len(z['k']);parts['x'].append(z['x']);parts['y'].append(z['barrier']);parts['k'].append(z['k']);parts['outcome'].append(z['outcome']);parts['ids'].append(np.full(n,i,np.int32));parts['fee_return'].append(np.full(n,20000/1e9*meta['fx']))
   for key in ('multiplier','crossing_return','one_second_mark_return','worst_return'):parts[key].append(v[key])
 return {k:np.concatenate(v) for k,v in parts.items()}

def policy(d,p):
 m=d['k']==0;ids=d['ids'][m];q=p[m];r=d['one_second_mark_return'][m]-d['fee_return'][m]
 counts=np.bincount(ids);w=1/counts[ids];o=np.argsort(-q,kind='stable');q=q[o];ids=ids[o];r=r[o];w=w[o]
 ends=np.flatnonzero(np.r_[q[:-1]!=q[1:],True]);value=np.cumsum(w*r)[ends];first=np.zeros(len(ids));first[np.unique(ids,return_index=True)[1]]=1;coins=np.cumsum(first)[ends];good=np.flatnonzero(coins>=20)
 if not len(good):raise ValueError('Insufficient development coverage')
 j=good[np.argmax(value[good])]
 return dict(cutoff=float(q[ends[j]]),proxy_contribution=float(value[j]/len(counts)),called_coins=int(coins[j]),called_rows=int(ends[j]+1),selection=protocol()['cutoff_selection'])

def metrics(d,p,mask):
 ix=np.flatnonzero(mask);n=len(ix)
 if not n:return {'rows':0}
 y=d['y'][ix];gross=d['crossing_return'][ix];net=d['one_second_mark_return'][ix]-d['fee_return'][ix];worst=d['worst_return'][ix];loss=net[net<0];wins=net[net>0]
 return dict(rows=n,coins=len(np.unique(d['ids'][ix])),barrier_precision=float(y.mean()),recall=float(y.sum()/d['y'][d['k']==0].sum()),mean_crossing_return=float(gross.mean()),mean_proxy_net_return=float(net.mean()),proxy_net_sum_usd=float(net.sum()),net_win_rate=float((net>0).mean()),mean_winner=float(wins.mean()) if len(wins) else None,mean_loser=float(loss.mean()) if len(loss) else None,worst5pct_average=float(np.sort(net)[:max(1,math.ceil(.05*n))].mean()),fraction_net_below_minus20=float((net<-.2).mean()),fraction_net_below_minus50=float((net<-.5).mean()),fraction_four_second_severity_below_minus20=float((worst<-.2).sum()/n),classification_note='Row-weighted admitted active candidates; conditional precision. Scores cost-sensitive, not calibrated probabilities',economic_note='Overlapping independent $1 candidate mark proxy; NOT cash/capacity replay or executable PnL')

def fit():
 import lightgbm as lgb
 from sklearn.metrics import roc_auc_score,average_precision_score
 spec=protocol()
 if not (OUT/'DATA_READY.json').exists():raise ValueError('Preparation not complete')
 train=matrix(spec['cohorts']['train'])
 # Exact original training row order and feature/label parity.
 for key,original in (('x','x'),('y','y'),('k','k'),('ids','ids')):
  np.testing.assert_array_equal(train[key],np.load(TUNE/'data/train2'/f'{original}.npy',mmap_mode='r'))
 write(OUT/'TRAIN_MATRIX_PARITY.json',dict(at=time.time(),rows=len(train['y']),coins=5000,exact_original_matrix=True))
 for variant in spec['variants']:
  folder=OUT/variant;folder.mkdir(exist_ok=True)
  if (folder/'TRAINED.json').exists():
   if sha(folder/'model.txt')!=read(folder/'TRAINED.json')['model_sha256']:raise ValueError('Trained checkpoint changed')
   continue
  weights=training_weights(train['ids'],train['k'],train['multiplier'],variant=='equal_coin');start=time.time();pulse('training',variant=variant,round=0,total_rounds=550)
  def tick(env):
   if (env.iteration+1)%25==0:pulse('training',variant=variant,round=env.iteration+1,total_rounds=550,elapsed_seconds=time.time()-start)
  model=lgb.train(spec['parameters'],lgb.Dataset(train['x'],label=train['y'],weight=weights),num_boost_round=550,callbacks=[tick]);model.save_model(str(folder/'model.txt'))
  write(folder/'TRAINED.json',dict(at=time.time(),variant=variant,rows=len(train['y']),rounds=model.current_iteration(),seconds=time.time()-start,model_sha256=sha(folder/'model.txt'),protocol_sha256=sha(OUT/'PROTOCOL.json'),coin_mass_range=[float(v) for v in (np.bincount(train['ids'],weights=weights).min(),np.bincount(train['ids'],weights=weights).max())]))
 del train
 dev=matrix([r for r in spec['cohorts']['selection'] if r['day']=='2026-08-23']);evaluation=matrix(spec['cohorts']['evaluation']);active=evaluation['k']==0
 report=dict(at=time.time(),assumptions=spec['execution_assumptions'],limitations=spec['limitations'],exposure=spec['exposure'],models={})
 baseline=lgb.Booster(model_file=spec['original_model']);bp=baseline.predict(evaluation['x'],num_threads=2);baseline_mask=active&(bp>=spec['original']['cutoff']);n=int(baseline_mask.sum())
 report['original_frozen_policy']=metrics(evaluation,bp,baseline_mask)
 models=[('original',baseline)]+[(v,lgb.Booster(model_file=str(OUT/v/'model.txt'))) for v in spec['variants']]
 for name,model in models:
  pulse('evaluating',variant=name);dp=model.predict(dev['x'],num_threads=2);chosen=policy(dev,dp);p=bp if name=='original' else model.predict(evaluation['x'],num_threads=2);mask=active&(p>=chosen['cutoff'])
  indices=np.flatnonzero(active);ordered=indices[np.argsort(-p[active],kind='stable')];matched=np.zeros(len(active),bool);matched[ordered[:n]]=True
  w=1/np.bincount(evaluation['ids'][active])[evaluation['ids'][active]];selected=mask[active];yy=evaluation['y'][active];tp=float((w*yy*selected).sum());mass=float((w*selected).sum());positives=float((w*yy).sum());precision=tp/mass if mass else 0;recall=tp/positives
  summary=dict(policy=chosen,selected=metrics(evaluation,p,mask),matched_original_trade_count=metrics(evaluation,p,matched),equal_coin=dict(precision=precision,recall=recall,f1=2*precision*recall/(precision+recall) if precision+recall else 0,auc=float(roc_auc_score(yy,p[active],sample_weight=w)),average_precision=float(average_precision_score(yy,p[active],sample_weight=w))))
  report['models'][name]=summary;folder=OUT/name;folder.mkdir(exist_ok=True);write(folder/'policy.json',chosen);write(folder/'EVALUATION.json',summary);np.savez_compressed(folder/'evaluation_predictions.npz',p=p,ids=evaluation['ids'],k=evaluation['k'])
 write(OUT/'VALIDATION_REPORT.json',report)
 write(OUT/'COMPLETE.json',dict(at=time.time(),models=spec['variants'],training_coins=5000,selection_coins=500,evaluation_coins=1000,protocol_sha256=sha(OUT/'PROTOCOL.json'),report_sha256=sha(OUT/'VALIDATION_REPORT.json')));pulse('complete',completed=6500,total=6500)

def main():
 a=argparse.ArgumentParser();a.add_argument('action',choices=('prepare','fit','all'));a.add_argument('--limit',type=int);args=a.parse_args();OUT.mkdir(parents=True,exist_ok=True)
 with (OUT/'run.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  write(OUT/'process.json',dict(pid=os.getpid(),at=time.time(),argv=os.sys.argv,action=args.action));protocol()
  try:
   if args.action in ('prepare','all'):prepare(args.limit)
   if args.action=='fit':fit()
   elif args.action=='all' and not args.limit:
    command=[str(ROOT/'.venv-ml/bin/python'),'-u','-m','zeta.research.downside_v3.run','fit']
    # Child does not take supervisor lock; fit directly in its ML environment.
    command=[str(ROOT/'.venv-ml/bin/python'),'-u','-c','from zeta.research.downside_v3.run import fit; fit()']
    child=subprocess.Popen(command,cwd=ROOT);write(OUT/'fit_process.json',dict(pid=child.pid,command=command,at=time.time()));code=child.wait()
    if code:raise RuntimeError(f'Fixed-fit child exited {code}')
  except Exception as error:
   write(OUT/'ERROR.json',dict(at=time.time(),type=type(error).__name__,message=str(error),traceback=traceback.format_exc()));pulse('error',error_type=type(error).__name__);raise
if __name__=='__main__':main()
