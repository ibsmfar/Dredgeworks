"""Bounded post-freeze development-only complexity diagnostics; no selection."""
from .tune import OUT,BASE,data,read,write,weights,policies,sha
import os,time,fcntl,concurrent.futures,multiprocessing
import numpy as np
import lightgbm as lgb
DEST=OUT/'complexity'

def fit(job):
 tag,params,fold,rounds=job;dest=DEST/tag/f'fold{fold}.json'
 if dest.exists():return read(dest)
 started=time.time();tr=data(f'train{fold}');v=data(f'val{fold}');w=weights(tr);w*=len(w)/w.sum();tw=weights(tr,0);tw/=tw.sum();vw=weights(v,0);vw/=vw.sum();ds=lgb.Dataset(tr['x'],label=tr['y'],weight=w);dv=lgb.Dataset(v['x'],label=v['y'],reference=ds);hist={}
 def metric(p,d):
  q=np.clip(p,1e-15,1-1e-15);y=d.get_label();ww=tw if d is ds else vw
  return 'active_equal_coin_loss',float(ww@(-y*np.log(q)-(1-y)*np.log1p(-q))),False
 def tick(env):
  if env.iteration%25==0:write(DEST/tag/f'status{fold}.json',dict(at=time.time(),pid=os.getpid(),fold=fold,round=env.iteration+1,target=rounds))
 m=lgb.train(dict(BASE,**params,seed=7),ds,num_boost_round=rounds,valid_sets=[ds,dv],valid_names=['train','validation'],feval=metric,callbacks=[lgb.record_evaluation(hist),tick]);p=m.predict(v['x'],num_threads=2)
 r=dict(tag=tag,parameters=params,fold=fold,rounds=rounds,train_loss=hist['train']['active_equal_coin_loss'][-1],validation_loss=hist['validation']['active_equal_coin_loss'][-1],policies=policies(v,p),seconds=time.time()-started,history=hist);write(dest,r);print(tag,fold,'complete',flush=True);return r

def main():
 DEST.mkdir(exist_ok=True);lock=open(DEST/'lock','w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 if (DEST/'COMPLETE.json').exists():return
 frozen=read(OUT/'FINAL_FROZEN.json');modelhash=sha(OUT/'model.txt');assert modelhash==frozen['model_sha256'];winner=read(OUT/'trials'/f"trial{frozen['winner']['trial']:03d}"/'COMPLETE.json');params=winner['parameters'];jobs=[];config=[]
 for leaf,depth in ((7,4),(15,5),(31,7),(63,9)):
  if leaf!=params['num_leaves']:config.append((f'leaves{leaf}',dict(params,num_leaves=leaf,max_depth=depth)))
 for minimum in (200,1000,5000):
  if minimum!=params['min_data_in_leaf']:config.append((f'minleaf{minimum}',dict(params,min_data_in_leaf=minimum)))
 assert len(config)==5
 # Existing seed7 predictions/metrics already evaluated at these exact best rounds.
 for f in winner['folds']:
  val=f['history']['validation']['active_equal_coin_loss'][f['rounds']-1];assert abs(val-f['loss'])<1e-9
  write(DEST/'winner'/f"fold{f['fold']}.json",dict(tag='winner',parameters=params,fold=f['fold'],rounds=f['rounds'],train_loss=f['history']['train']['active_equal_coin_loss'][f['rounds']-1],validation_loss=val,policies=f['policies'],reused=True,verification='Stored best-round validation history reproduces independently scored loss'))
 for tag,par in config:
  for f in winner['folds']:jobs.append((tag,par,f['fold'],f['rounds']))
 write(DEST/'protocol.json',dict(at=time.time(),jobs=jobs,model_hash=modelhash,no_selection=True,rounds_fixed_per_fold=True))
 with concurrent.futures.ProcessPoolExecutor(max_workers=2,mp_context=multiprocessing.get_context('spawn')) as pool:list(pool.map(fit,jobs))
 assert sha(OUT/'model.txt')==modelhash;write(DEST/'COMPLETE.json',dict(at=time.time(),additional_fold_fits=10,model_unchanged=True))
if __name__=='__main__':main()
