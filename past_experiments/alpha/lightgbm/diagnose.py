"""Frozen prediction audit; limited follow-up hypotheses, no test cohort."""
from . import fixed_trial as fixed
import json,time,os
from pathlib import Path
import numpy as np
import lightgbm as lgb
from sklearn.metrics import roc_auc_score,average_precision_score
OUT=fixed.ROOT/'alpha/generated/lightgbm_diagnosis_20261001_v1'
def write(n,d):
    p=OUT/n;p.write_text(json.dumps(d,indent=2,allow_nan=False)+'\n')
def weights(d,kind=0):
    w=np.zeros(len(d['y']))
    for i in np.unique(d['ids']):
        mask=(d['ids']==i)&(d['k']==kind)
        if mask.any():w[mask]=1/mask.sum()
    return w/w.sum()
def rank(d,p):
    mask=d['k']==0;y=d['y'][mask];p=p[mask];w=weights(d)[mask];result={}
    for name,m,prob in [('moderate',y==3,p[:,3]),('large',y==4,p[:,4]),('any_gain',y>=3,p[:,3]+p[:,4])]:
        prevalence=float(w@m);order=np.argsort(-prob);cum=np.cumsum(w[order]);top=order[cum<=.1];top=top if len(top) else order[:1]
        result[name]=dict(prevalence=prevalence,mean_probability=float(w@prob),roc_auc=float(roc_auc_score(m,prob,sample_weight=w)),average_precision=float(average_precision_score(m,prob,sample_weight=w)),top_decile_observed_rate=float(w[top]@m[top]/w[top].sum()),top_decile_recall=float(w[top]@m[top]/prevalence),binary_ce=float(-w@(m*np.log(np.clip(prob,1e-15,1))+(~m)*np.log(np.clip(1-prob,1e-15,1)))))
    return result
def summarize(d,p):
    m,per=fixed.metrics(d['y'],p,d['k'],d['ids'],d['w']);return dict(metrics=m,ranking=rank(d,p)),per

def main():
    OUT.mkdir(exist_ok=False);start=time.monotonic();data={s:dict(np.load(fixed.OUT/f'{s}.npz')) for s in ('train','validation')};tr=data['train'];va=data['validation'];features=json.loads((fixed.OUT/'protocol.json').read_text())['features'];inputs=json.loads((fixed.OUT/'inputs.json').read_text())['files']
    for n,s in inputs.items():assert fixed.sha(fixed.OUT/n)==s
    write('protocol.json',dict(test_loaded=False,input_files=inputs,features=features,planned='Frozen ranking, train-prior decision rules, feature-distribution audit; at most three fixed follow-up fits: train-only class balancing, level-feature ablation, binary large-gain diagnostic',no_hyperparameter_search=True,validation_reused=True))
    priors=json.loads((fixed.OUT/'result.json').read_text())['baseline_priors'];results={};predictions={}
    for name,path in [('fixed',fixed.OUT/'model.txt'),('tuned',fixed.ROOT/'alpha/generated/lightgbm_tuning_20261001_v1/best.txt')]:
        model=lgb.Booster(model_file=str(path));predictions[name]={};results[name]={}
        for split,d in data.items():
            p=model.predict(d['x'],num_threads=2);predictions[name][split]=p;results[name][split]=summarize(d,p)[0]
        print(name,'validation gain ranking',json.dumps(results[name]['validation']['ranking']),flush=True)
    rules={}
    for name,ps in predictions.items():
        for power in (.5,1.):
            rule={}
            for split,d in data.items():
                # Fixed train-frequency adjustment; no fitting to validation or new market forecast.
                adjusted=ps[split]/np.array(priors)[d['k']]**power;adjusted/=adjusted.sum(1,keepdims=True)
                rule[split]=fixed.metrics(d['y'],adjusted,d['k'],d['ids'],d['w'])[0]
            rules[f'{name}_prior_power_{power}']=rule
    write('frozen_audit.json',dict(models=results,decision_rules=rules,decision_rule_warning='Prior-adjusted argmax is a diagnostic decision rule; adjusted numbers are not calibrated market probabilities'))
    shifts=[]
    for j,f in enumerate(features):
        a=tr['x'][:,j];b=va['x'][:,j];wa=weights(tr);wb=weights(va);ma=wa@a;mb=wb@b;sd=np.sqrt(wa@((a-ma)**2));shifts.append(dict(feature=f,train_mean=float(ma),validation_mean=float(mb),shift_in_train_sd=float((mb-ma)/max(sd,1e-9))))
    write('feature_shift.json',sorted(shifts,key=lambda x:-abs(x['shift_in_train_sd'])));print('Frozen audit complete',flush=True)
    # Fixed interventions: same 300-round recipe; isolate weights, then feature representation.
    tw=tr['w']*len(tr['y'])/tr['w'].sum();factors=(.2/np.array(priors))**.5;factors=np.clip(factors,.5,2.)
    cw=tr['w']*factors[tr['k'],tr['y']]
    for i in np.unique(tr['ids']):
        for k in (0,1):
            m=(tr['ids']==i)&(tr['k']==k)
            if m.any():cw[m]*=tr['w'][m].sum()/cw[m].sum()
    cw*=len(tr['y'])/cw.sum();assert np.isfinite(cw).all()
    # Keep age/freshness and recent summaries; remove absolute dollar levels and all-history summaries.
    keep=[i for i in range(len(features)) if i not in (1,4,6,7,8)]
    fits={}
    for name,columns,training_weights in [('balanced',list(range(21)),cw),('recent_context',keep,tw)]:
        t=time.monotonic();write('status.json',dict(status='fitting',name=name,pid=os.getpid()));model=lgb.LGBMClassifier(**fixed.PARAMS)
        model.fit(tr['x'][:,columns],tr['y'],sample_weight=training_weights);model.booster_.save_model(str(OUT/f'{name}.txt'));r={}
        for split,d in data.items():r[split]=summarize(d,model.predict_proba(d['x'][:,columns]))[0]
        fits[name]=dict(**r,features=[features[i] for i in columns],seconds=time.monotonic()-t)
        write('fits.json',fits);print(name,'trainF1',r['train']['metrics']['active']['macro_f1'],'valF1',r['validation']['metrics']['active']['macro_f1'],'valCE',r['validation']['metrics']['active']['cross_entropy'],flush=True)
    # Binary diagnostic: can the same inputs learn >=20% without competing classes?
    params=dict(fixed.PARAMS);params.update(objective='binary');params.pop('num_class');write('status.json',dict(status='fitting',name='binary_large',pid=os.getpid()));m=lgb.LGBMClassifier(**params);m.fit(tr['x'],tr['y']>=4,sample_weight=tw);m.booster_.save_model(str(OUT/'binary_large.txt'));binary={}
    for split,d in data.items():
        p=m.predict_proba(d['x'])[:,1];mask=d['k']==0;y=d['y'][mask]==4;w=weights(d)[mask];p=p[mask]
        binary[split]=dict(roc_auc=float(roc_auc_score(y,p,sample_weight=w)),average_precision=float(average_precision_score(y,p,sample_weight=w)),prevalence=float(w@y),mean_probability=float(w@p),recall_at_half=float(w@(y&(p>=.5))/(w@y)),precision_at_half=float(w@(y&(p>=.5))/max(w@(p>=.5),1e-15)))
    write('binary_large.json',binary);print('binary_large',json.dumps(binary),flush=True)
    write('status.json',dict(status='complete',seconds=time.monotonic()-start,test_loaded=False));print('Diagnosis complete',time.monotonic()-start,flush=True)
if __name__=='__main__':main()
