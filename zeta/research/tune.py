"""Bounded two-fold TPE tuning from verified local caches only."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[key]='2'
import argparse,fcntl,json,time,traceback,concurrent.futures,multiprocessing
from pathlib import Path
import numpy as np
import lightgbm as lgb
import optuna
from .scale import OUT as SOURCE,load,read,sha,ROOT
from alpha.barrier_lightgbm.small_trial import weights
OUT=ROOT/'alpha/generated/zeta_tune_20261004_v1'
BASE=read(SOURCE/'protocol.json')['parameters']

def write(path,value):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix(path.suffix+'.tmp');tmp.write_text(json.dumps(value,indent=2));tmp.replace(path)
def pulse(stage,**kw):write(OUT/'status.json',dict(at=time.time(),pid=os.getpid(),stage=stage,**kw));print(json.dumps(dict(stage=stage,**kw)),flush=True)
def data(name):return {k:np.load(OUT/'data'/name/(k+'.npy'),mmap_mode='r') for k in ('x','y','k','ids')}
def save_data(name,d,m):
 path=OUT/'data'/name;path.mkdir(parents=True,exist_ok=True)
 for key,source in [('x','x'),('y','barrier'),('k','k'),('ids','ids')]:np.save(path/(key+'.npy'),d[source][m])
 ids=np.unique(d['ids'][m]);write(path/'metadata.json',dict(rows=int(m.sum()),coins=len(ids)))
def prepare():
 if (OUT/'DATA_READY.json').exists():return
 pulse('preparing_local_matrices');d,rows=load('train',5000);days=np.array([r['day'] for r in rows]);starts=np.array([r['start'] for r in rows]);val=(days[d['ids']] >= '2026-08-16')&(d['k']==0)
 boundary=min(r['start'] for r in rows if r['day'] >= '2026-08-16');train=days[d['ids']]<'2026-08-16';safe=starts[d['ids']]+d['age']+300<boundary
 assert not set(d['ids'][train])&set(d['ids'][val]);save_data('train1',d,train&safe);save_data('val1',d,val);save_data('train2',d,np.ones(len(d['k']),bool));del d
 vr=[r for r in read(SOURCE/'cohort.json')['selection'] if r['day']=='2026-08-22'];parts={k:[] for k in ('x','barrier','k','ids')}
 for i,r in enumerate(vr):
  path=SOURCE/'coins'/(r['mint']+'.npz');assert sha(path)==read(path.with_suffix('.json'))['sha256']
  with np.load(path) as z:
   for k in parts:parts[k].append(np.full(len(z['k']),i,np.int32) if k=='ids' else z[k])
 v={k:np.concatenate(v) for k,v in parts.items()};save_data('val2',v,v['k']==0)
 write(OUT/'DATA_READY.json',dict(at=time.time(),source_protocol_sha256=sha(SOURCE/'protocol.json'),fold1_boundary=boundary,fold1_purged_rows=int((train&~safe).sum()),fold1_validation='Capped active rows from original training cache; fold2 uses all active rows'))
 pulse('matrices_ready')
def policies(d,p):
 y=np.asarray(d['y']);ids=np.asarray(d['ids']);w=weights(d,0);w/=w.sum();o=np.argsort(-p,kind='stable');q=p[o];yy=y[o];ww=w[o];ii=ids[o];ends=np.flatnonzero(np.r_[q[:-1]!=q[1:],True]);tp=np.cumsum(ww*yy)[ends];mass=np.cumsum(ww)[ends];pr=tp/mass;rc=tp/(w@y)
 first=np.zeros(len(ii));first[np.unique(ii,return_index=True)[1]]=1;nc=np.cumsum(first)[ends];out={}
 for floor in (.5,.6,.7):
  eligible=np.flatnonzero((pr>=floor)&(nc>=20))
  if not len(eligible):out[str(floor)]=dict(attainable=False,recall=0.);continue
  j=eligible[np.argmax(rc[eligible])];out[str(floor)]=dict(attainable=True,cutoff=float(q[ends[j]]),precision=float(pr[j]),recall=float(rc[j]),f1=float(2*pr[j]*rc[j]/(pr[j]+rc[j])),called_coins=int(nc[j]))
 return out

def run_candidate(job):
 tag,params,seed,fixed=job;folder=OUT/'trials'/tag;folder.mkdir(parents=True,exist_ok=True)
 if (folder/'COMPLETE.json').exists():return read(folder/'COMPLETE.json')
 started=time.time();folds=[]
 for fold in (1,2):
  dest=folder/f'fold{fold}.json'
  if dest.exists():folds.append(read(dest));continue
  tr=data(f'train{fold}');v=data(f'val{fold}');w=weights(tr);w*=len(w)/w.sum();vw=weights(v,0);vw/=vw.sum();tw=weights(tr,0);tw/=tw.sum()
  pars=dict(BASE,**params);pars['seed']=seed
  ds=lgb.Dataset(tr['x'],label=tr['y'],weight=w,free_raw_data=True);dv=lgb.Dataset(v['x'],label=v['y'],reference=ds,free_raw_data=True);history={}
  def metric(p,dd):
   q=np.clip(p,1e-15,1-1e-15);yy=dd.get_label();ww=tw if dd is ds else vw
   return 'active_equal_coin_loss',float(ww@(-yy*np.log(q)-(1-yy)*np.log1p(-q))),False
  def tick(env):
   if env.iteration%25==0:write(folder/'status.json',dict(at=time.time(),pid=os.getpid(),fold=fold,round=env.iteration+1,elapsed=time.time()-started))
  cb=[lgb.record_evaluation(history),tick]
  if not fixed:cb.append(lgb.early_stopping(75,first_metric_only=True,verbose=False))
  model=lgb.train(pars,ds,num_boost_round=274 if fixed else 1500,valid_sets=[ds,dv],valid_names=['train','validation'],feval=metric,callbacks=cb)
  rounds=model.best_iteration or model.current_iteration();p=model.predict(v['x'],num_threads=2);pol=policies(v,p);q=np.clip(p,1e-15,1-1e-15);yy=v['y'];loss=float(vw@(-yy*np.log(q)-(1-yy)*np.log1p(-q)))
  result=dict(fold=fold,rounds=rounds,loss=loss,policies=pol,history=history);write(dest,result);folds.append(result)
  del ds,dv,model,tr,v
 recall=[f['policies']['0.5']['recall'] for f in folds];qualified=all(f['policies']['0.5']['attainable'] for f in folds)
 result=dict(tag=tag,parameters=params,seed=seed,fixed=fixed,folds=folds,objective=float(np.mean(recall)) if qualified else 0.,worst_recall=min(recall),seconds=time.time()-started)
 write(folder/'COMPLETE.json',result);return result

def sample(trial):
 shape=trial.suggest_categorical('shape',['7:4','15:5','31:7','63:9']);leaves,depth=map(int,shape.split(':'))
 return dict(num_leaves=leaves,max_depth=depth,min_data_in_leaf=trial.suggest_categorical('min_data_in_leaf',[200,1000,5000]),learning_rate=trial.suggest_categorical('learning_rate',[.02,.04,.08]),lambda_l1=trial.suggest_categorical('lambda_l1',[0.,1.,5.]),lambda_l2=trial.suggest_categorical('lambda_l2',[1.,5.,20.]),bagging_fraction=trial.suggest_categorical('bagging_fraction',[.7,.8,1.]),feature_fraction=trial.suggest_categorical('feature_fraction',[.7,.8,1.]))

def search():
 sampler=optuna.samplers.TPESampler(seed=20261004,n_startup_trials=12,constant_liar=True)
 study=optuna.create_study(study_name='zeta_two_fold',storage='sqlite:///'+str(OUT/'study.sqlite3'),load_if_exists=True,direction='maximize',sampler=sampler)
 if not study.trials:study.enqueue_trial(dict(shape='15:5',min_data_in_leaf=200,learning_rate=.04,lambda_l1=1.,lambda_l2=5.,bagging_fraction=.8,feature_fraction=.8))
 # A stopped supervisor can recover completed trial files or fail interrupted work.
 for trial in study.get_trials(states=(optuna.trial.TrialState.RUNNING,)):
  path=OUT/'trials'/f'trial{trial.number:03d}'/'COMPLETE.json'
  if path.exists():study.tell(trial.number,read(path)['objective'])
  else:study.tell(trial.number,state=optuna.trial.TrialState.FAIL)
 with concurrent.futures.ProcessPoolExecutor(max_workers=2,mp_context=multiprocessing.get_context("spawn")) as pool:
  ref=pool.submit(run_candidate,('baseline_fixed274',{},7,True));pulse('baseline_check');ref.result()
  pending={}
  while True:
   done_trials=len(study.get_trials(states=(optuna.trial.TrialState.COMPLETE,)))
   while done_trials+len(pending)<(12 if done_trials<12 else 40) and len(pending)<2:
    trial=study.ask();params=sample(trial);future=pool.submit(run_candidate,(f'trial{trial.number:03d}',params,7,False));pending[future]=trial
   if not pending:break
   finished,_=concurrent.futures.wait(pending,return_when=concurrent.futures.FIRST_COMPLETED)
   for future in finished:
    trial=pending.pop(future)
    try:r=future.result()
    except Exception:
     study.tell(trial,state=optuna.trial.TrialState.FAIL);raise
    study.tell(trial,r['objective']);pulse('searching',completed=len(study.get_trials(states=(optuna.trial.TrialState.COMPLETE,))),target=40,last_trial=trial.number,last_score=r['objective'])
  completed=study.get_trials(states=(optuna.trial.TrialState.COMPLETE,));best=sorted(completed,key=lambda t:(t.value,read(OUT/'trials'/f'trial{t.number:03d}'/'COMPLETE.json')['worst_recall']),reverse=True)[:3]
  jobs=[]
  for t in best:
   r=read(OUT/'trials'/f'trial{t.number:03d}'/'COMPLETE.json');jobs.append((t.number,r,pool.submit(run_candidate,(f'confirm{t.number:03d}',r['parameters'],17,False))))
  choices=[]
  for number,r,future in jobs:
   confirm=future.result();allfolds=r['folds']+confirm['folds'];recalls=[f['policies']['0.5']['recall'] for f in allfolds];qualified=all(f['policies']['0.5']['attainable'] for f in allfolds);choices.append(dict(trial=number,parameters=r['parameters'],score=float(np.mean(recalls)) if qualified else 0.,worst=min(recalls),rounds=int(round(np.median([r['folds'][1]['rounds'],confirm['folds'][1]['rounds']])))))
  winner=max(choices,key=lambda c:(c['score'],c['worst']));write(OUT/'WINNER.json',dict(at=time.time(),winner=winner,confirmed=choices));pulse('winner_frozen',trial=winner['trial'],rounds=winner['rounds'])

def final_fit():
 if (OUT/'FINAL_FROZEN.json').exists():return
 winner=read(OUT/'WINNER.json')['winner'];tr=data('train2');w=weights(tr);w*=len(w)/w.sum();pars=dict(BASE,**winner['parameters']);model=lgb.train(pars,lgb.Dataset(tr['x'],label=tr['y'],weight=w),num_boost_round=winner['rounds']);model.save_model(str(OUT/'model.txt'));del tr
 v,rows=load('selection');days=np.array([r['day'] for r in rows]);m=(days[v['ids']]=='2026-08-23')&(v['k']==0);vv={key:v[src][m] for key,src in [('x','x'),('y','barrier'),('k','k'),('ids','ids')]};p=model.predict(vv['x'],num_threads=2);pol=policies(vv,p)
 write(OUT/'FINAL_FROZEN.json',dict(at=time.time(),winner=winner,policies=pol,model_sha256=sha(OUT/'model.txt'),cutoff_day='2026-08-23'));pulse('ready_for_frozen_evaluation')

def main():
 OUT.mkdir(parents=True,exist_ok=True)
 lock=open(OUT/'supervisor.lock','w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 try:
  prepare()
  if not (OUT/'WINNER.json').exists():search()
  final_fit()
 except Exception:
  write(OUT/'ERROR.json',dict(at=time.time(),traceback=traceback.format_exc()));raise
if __name__=='__main__':main()
