"""Bounded controlled LightGBM fits, frozen evaluation, and diagnostic plots."""
import os
for v in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[v]='2'
import json,time,sys,hashlib
from pathlib import Path
import numpy as np
import lightgbm as lgb
from sklearn.metrics import confusion_matrix,roc_auc_score,average_precision_score,roc_curve,precision_recall_curve
from alpha.lightgbm.fixed_trial import PARAMS,ROOT,sha
OUT=ROOT/'alpha/generated/multiday_lightgbm_20261001_v1';TRIALS=OUT/'trials';TRIALS.mkdir(exist_ok=True)
LABELS=['Crash <−20%','Loss −20 to −5%','Flat −5 to 5%','Gain 5 to 20%','Gain ≥20%']
FEATURES=['buy_direction','swap_usd_log1p','price_change_log','elapsed_seconds_log1p','quote_reserve_usd_log1p','coin_age','cumulative_usd_log1p','return_since_start_log','drawdown','is_trade','price_age_log1p','return_30s_log','return_120s_log','return_300s_log','volume_30s_log1p','buy_share_30s','volume_120s_log1p','buy_share_120s','transaction_count_30s_log1p','transaction_count_120s_log1p','volatility_120s','size_vs_prior_mean120','volume_rate_vs_prior120','transaction_rate_vs_prior120','no_prior_activity120','size_vs_prior_reserve']
def write(path,value):
 path=Path(path);tmp=path.with_suffix(path.suffix+'.tmp');tmp.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n');tmp.replace(path)
def rows(split,n=None,one_day=False):
 d=json.loads((OUT/'cohort.json').read_text())[split];ds=sorted(d)
 rr=d[ds[0]] if one_day else [d[day][i] for i in range(100) for day in ds]
 return rr[:n] if n else rr

def load(rr,training=False):
 parts={k:[] for k in ('x','y','k','age','ids')}
 for i,r in enumerate(rr):
  if sha(r['path'])!=r['sha256']:raise ValueError('Cache hash mismatch')
  with np.load(r['path']) as z:
   active=np.flatnonzero(z['k']==0);quiet=np.flatnonzero(z['k']==1)
   if training and len(active)>1000:active=active[np.linspace(0,len(active)-1,1000,dtype=int)]
   take=np.sort(np.r_[active,quiet])
   for k in ('x','y','k','age'):parts[k].append(z[k][take])
   parts['ids'].append(np.full(len(take),i,np.int32))
 d={k:np.concatenate(v) for k,v in parts.items()};d['rows']=rr
 if not len(d['y']):raise ValueError('Empty cohort')
 return d

def weight(d,quiet=.2,kind=None):
 ids=d['ids'];size=int(ids.max())+1;counts=[np.bincount(ids[d['k']==k],minlength=size) for k in (0,1)];both=(counts[0]>0)&(counts[1]>0);w=np.zeros(len(ids))
 for k in (0,1):
  if kind is not None and k!=kind:continue
  mask=d['k']==k;ii=ids[mask];mass=np.where(both[ii],1-quiet if k==0 else quiet,1.) if kind is None else np.ones(len(ii));w[mask]=mass/counts[k][ii]
 return w

def summary(d,p):
 result={}
 for kind,name in ((0,'active'),(1,'quiet')):
  m=d['k']==kind
  if not m.any():continue
  y=d['y'][m];q=p[m];pred=q.argmax(1);w=weight(d,kind=kind)[m];w/=w.sum();cm=confusion_matrix(y,pred,labels=range(5),sample_weight=w);counts=confusion_matrix(y,pred,labels=range(5));tp=cm.diagonal();actual=cm.sum(1);guess=cm.sum(0)
  precision=np.divide(tp,guess,out=np.zeros(5),where=guess>0);recall=np.divide(tp,actual,out=np.zeros(5),where=actual>0);f1=np.divide(2*precision*recall,precision+recall,out=np.zeros(5),where=precision+recall>0)
  auc=[];ap=[]
  for c in range(5):
   yy=y==c;auc.append(float(roc_auc_score(yy,q[:,c],sample_weight=w)) if yy.any() and (~yy).any() else None);ap.append(float(average_precision_score(yy,q[:,c],sample_weight=w)) if yy.any() else None)
  result[name]=dict(rows=int(m.sum()),coins=int(len(np.unique(d['ids'][m]))),cross_entropy=float(np.dot(w,-np.log(np.maximum(q[np.arange(len(y)),y],1e-15)))),brier=float(np.dot(w,((q-np.eye(5)[y])**2).sum(1))),accuracy=float(tp.sum()),macro_f1=float(f1.mean()),weighted_f1=float(f1@actual),balanced_accuracy=float(recall.mean()),precision=precision.tolist(),recall=recall.tolist(),f1=f1.tolist(),class_one_vs_rest_accuracy=(1-actual-guess+2*tp).tolist(),support=counts.sum(1).tolist(),actual_share=actual.tolist(),predicted_share=guess.tolist(),confusion_counts=counts.tolist(),confusion_equal_coin=cm.tolist(),roc_auc=auc,average_precision=ap,mean_probability=(w@q).tolist())
 return result

def grouped(d,p):
 out={}
 groups={'day':[(day,np.array([d['rows'][i]['day']==day for i in d['ids']])) for day in sorted({r['day'] for r in d['rows']})],'age':[(name,(d['age']>=a)&(d['age']<b)) for name,a,b in [('0–5 minutes',0,300),('5–15 minutes',300,900),('15–60 minutes',900,3600),('1–12 hours',3600,43201)]],'coin':[(r['mint'],d['ids']==i) for i,r in enumerate(d['rows'])]}
 for group,items in groups.items():
  out[group]={}
  for name,m in items:
   if m.any():out[group][name]=summary({k:(v[m] if isinstance(v,np.ndarray) else v) for k,v in d.items()},p[m])
 return out

def fit_one(name,train,val,cols,changes=None,quiet=.2,tag=None):
 path=TRIALS/name;path.mkdir(exist_ok=True);result=path/'result.json'
 if result.exists():return json.loads(result.read_text())
 config=dict(PARAMS);config.update(changes or {});config['n_estimators']=300
 write(OUT/'fit_status.json',dict(trial=name,status='fitting',pid=os.getpid(),updated=time.time(),coins=len(train['rows'])))
 wa=weight(train,quiet);wv=weight(val,kind=0);history={}
 def ce(y,p):return 'active_probability_loss',float(np.dot(wv,-np.log(np.maximum(p[np.arange(len(y)),y.astype(int)],1e-15)))/wv.sum()),False
 model=lgb.LGBMClassifier(**config);t=time.monotonic()
 model.fit(train['x'][:,cols],train['y'],sample_weight=wa*(len(wa)/wa.sum()),eval_set=[(val['x'][:,cols],val['y'])],eval_metric=ce,callbacks=[lgb.record_evaluation(history),lgb.log_evaluation(0)])
 losses=history['valid_0']['active_probability_loss'];best=int(np.argmin(losses)+1)
 # Training active loss is diagnostic and computed at the same boosting rounds.
 wt=weight(train,kind=0);track=[]
 checkpoints=sorted(set([1,10,25,50,75,100,150,200,250,300,best]))
 for iteration in checkpoints:
  pp=model.predict_proba(train['x'][:,cols],num_iteration=iteration);loss=float(np.dot(wt,-np.log(np.maximum(pp[np.arange(len(pp)),train['y']],1e-15)))/wt.sum());track.append(dict(round=iteration,train=loss,validation=float(losses[iteration-1])))
 ptr=model.predict_proba(train['x'][:,cols],num_iteration=best);pv=model.predict_proba(val['x'][:,cols],num_iteration=best)
 pfinal_train=model.predict_proba(train['x'][:,cols],num_iteration=300);pfinal_val=model.predict_proba(val['x'][:,cols],num_iteration=300)
 prior=np.bincount(train['y'],weights=wt,minlength=5);prior/=prior.sum()
 model.booster_.save_model(str(path/'model.txt'),num_iteration=best)
 np.savez_compressed(path/'validation_probabilities.npz',p=pv.astype(np.float32),y=val['y'],k=val['k'],ids=val['ids'],age=val['age'])
 res=dict(name=name,tag=tag,coins=len(train['rows']),columns=cols,features=[FEATURES[i] for i in cols],parameters=config,quiet_mass=quiet,selected_round=best,seconds=time.monotonic()-t,train=summary(train,ptr),validation=summary(val,pv),fixed_300_train=summary(train,pfinal_train),fixed_300_validation=summary(val,pfinal_val),baseline_validation=summary(val,np.tile(prior,(len(pv),1))),learning=track,validation_round_loss=losses,importance=model.booster_.feature_importance('gain',iteration=best).tolist(),model_sha256=sha(path/'model.txt'))
 write(path/'result.json',res);print(name,best,res['validation']['active']['cross_entropy'],flush=True);return res

def run():
 validation=load(rows('validation'));results=[];base=list(range(21));context=list(range(25));allcols=list(range(26));cache={}
 def data(n):
  if n not in cache:cache.clear();cache[n]=load(rows('train',n),True)
  return cache[n]
 def fit(name,n,cols=base,changes=None,quiet=.2,tag=None,one=False):
  r=fit_one(name,load(rows('train',100,True),True) if one else data(n),validation,cols,changes,quiet,tag);results.append(r);write(OUT/'results.json',results);return r
 for n in (100,350,700,1400):fit('size_'+str(n),n,tag='data_size')
 fit('one_day_100',100,tag='diversity',one=True)
 variants=[('context',context,.2),('context_liquidity',allcols,.2),('no_cumulative',[i for i in context if i!=6],.2),('no_reserve',[i for i in context if i!=4],.2),('quiet_05',context,.05)]
 for name,cols,q in variants:fit(name+'_350',350,cols,quiet=q,tag='feature')
 screen=[]
 for key,values in [('max_depth',[2,3,5,8]),('min_child_samples',[50,200,1000,3000]),('reg_lambda',[0.,1.,5.,25.]),('learning_rate',[.02,.04,.1])]:
  for value in values:
   changes={key:value}
   if key=='max_depth':changes['num_leaves']=63
   r=fit(f'complexity_{key}_{value}',350,context,changes,tag='complexity');screen.append(r)
 fit('context_1400',1400,context,tag='confirmation');fit('context_liquidity_1400',1400,allcols,tag='confirmation')
 bestvariant=min([r for r in results if r['tag']=='feature'],key=lambda r:r['validation']['active']['cross_entropy'])
 if bestvariant['name'] not in ('context_350','context_liquidity_350'):fit('feature_confirm_1400',1400,bestvariant['columns'],quiet=bestvariant['quiet_mass'],tag='confirmation')
 for i,r in enumerate(sorted(screen,key=lambda r:r['validation']['active']['cross_entropy'])[:2]):
  changes={k:v for k,v in r['parameters'].items() if PARAMS.get(k)!=v};fit(f'tuning_confirm_{i}_1400',1400,context,changes,tag='confirmation')
 final=min([r for r in results if r['coins']==1400],key=lambda r:r['validation']['active']['cross_entropy']);path=TRIALS/final['name']/'model.txt'
 train=data(1400);w=weight(train,kind=0);prior=np.bincount(train['y'],weights=w,minlength=5);prior/=prior.sum()
 write(OUT/'selection.json',dict(trial=final['name'],model=str(path),model_sha256=sha(path),columns=final['columns'],selected_round=final['selected_round'],train_frequency=prior.tolist(),selection_metric='active equal-coin validation cross entropy',frozen_at=time.time(),cohort_sha256=sha(OUT/'cohort.json'),test_prepared=False))
 write(OUT/'fit_status.json',dict(status='complete',pid=os.getpid(),updated=time.time()));print('Selection frozen',final['name'],flush=True)

if __name__=='__main__':
 if sys.argv[1]=='fit':run()
 elif sys.argv[1]=='report':
  from alpha.lightgbm.multiday_report import report
  report()
