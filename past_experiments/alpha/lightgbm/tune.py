"""Bounded validation-only search on the frozen 21-input Alpha cohort."""
from . import fixed_trial as fixed
import json, os, time, random
from pathlib import Path
import numpy as np
import lightgbm as lgb
OUT=fixed.ROOT/'alpha/generated/lightgbm_tuning_20261001_v1'

def write(name,d):
    p=OUT/name;tmp=p.with_suffix(p.suffix+'.tmp');tmp.write_text(json.dumps(d,indent=2,allow_nan=False)+'\n');tmp.replace(p)
def configurations():
    rng=random.Random(20261001);result=[]
    def add(p):
        key=json.dumps(p,sort_keys=True)
        if key not in seen:seen.add(key);result.append(p)
    seen=set();base={k:v for k,v in fixed.PARAMS.items() if k not in ('n_estimators',)}
    add(base)
    add(dict(base,num_leaves=7,max_depth=3,min_child_samples=1000,reg_alpha=5.,reg_lambda=15.))
    while len(result)<24:
        depth=rng.choice([3,5,8,-1]);leaves=rng.choice([7,15,31,63])
        if depth>0 and leaves>2**depth:continue
        add(dict(base,learning_rate=rng.choice([.02,.05,.1]),num_leaves=leaves,max_depth=depth,min_child_samples=rng.choice([100,300,1000]),subsample=rng.choice([.7,.9,1.]),colsample_bytree=rng.choice([.7,.9,1.]),reg_alpha=rng.choice([0.,1.,5.]),reg_lambda=rng.choice([0.,1.,5.,15.])))
    return result

def active_weights(d):
    w=np.zeros(len(d['y']))
    for i in np.unique(d['ids']):
        m=(d['ids']==i)&(d['k']==0)
        if m.any():w[m]=1/m.sum()
    return w

def active_ce(p,y,w):
    return float(np.dot(w,-np.log(np.clip(p[np.arange(len(y)),y],1e-15,1)))/w.sum())
def main():
    OUT.mkdir(exist_ok=False);started=time.monotonic();fixed.checks()
    checksums=json.loads((fixed.OUT/'inputs.json').read_text())['files']
    for n,s in checksums.items():assert fixed.sha(fixed.OUT/n)==s
    data={s:dict(np.load(fixed.OUT/f'{s}.npz')) for s in ('train','validation')};tr,va=data['train'],data['validation'];features=json.loads((fixed.OUT/'protocol.json').read_text())['features']
    training_weights=tr['w']*len(tr['y'])/tr['w'].sum();validation_weights=active_weights(va)
    baseline=json.loads((fixed.OUT/'result.json').read_text());configs=configurations()
    write('protocol.json',dict(input_files=checksums,features=features,selection='Minimum active equal-coin validation CE; tie lower trial index; includes saved fixed baseline as eligible candidate',configurations=configs,maximum_trials=24,maximum_trees=600,early_stopping_rounds=50,seed=7,search_seed=20261001,soft_runtime_limit_seconds=600,test_loaded=False,calibration=False,training_weighting='Unchanged equal coin, 80/20 active/quiet, normalized to row count',validation_exposure='Previously reused 50-coin validation cohort; selection scores are optimistic and are not fresh test performance',runner_sha256=fixed.sha(Path(__file__))))
    ranking=[dict(trial='saved_fixed',best_iteration=300,selection_ce=baseline['validation']['model']['active']['cross_entropy'],train=baseline['train']['model'],validation=baseline['validation']['model'],parameters=fixed.PARAMS,model=str(fixed.OUT/'model.txt'))]
    ds=lgb.Dataset(tr['x'],label=tr['y'],weight=training_weights,feature_name=features,free_raw_data=False,params={'feature_pre_filter':False})
    dv=lgb.Dataset(va['x'],label=va['y'],weight=validation_weights,reference=ds,free_raw_data=False)
    def evaluate(pred,dataset):return 'active_equal_coin_ce',active_ce(pred,va['y'],validation_weights),False
    for index,p in enumerate(configs,1):
        if index>1 and time.monotonic()-started>600:break
        t=time.monotonic();write('status.json',dict(status='running',pid=os.getpid(),trial=index,total=24,elapsed_seconds=t-started))
        def heartbeat(env):
            if (env.iteration+1)%50==0:write('status.json',dict(status='running',pid=os.getpid(),trial=index,total=24,iteration=env.iteration+1,elapsed_seconds=time.monotonic()-started))
        params={k:v for k,v in p.items() if k!='n_jobs'};params.update(num_threads=2,metric='None',feature_pre_filter=False)
        history={};model=lgb.train(params,ds,num_boost_round=600,valid_sets=[dv],valid_names=['validation'],feval=evaluate,callbacks=[lgb.early_stopping(50,verbose=False),lgb.record_evaluation(history),heartbeat])
        path=OUT/f'trial_{index:02d}.txt';model.save_model(str(path),num_iteration=model.best_iteration)
        # Summaries use the same coin-normalized metric implementation as fixed trial.
        train,_=fixed.metrics(tr['y'],model.predict(tr['x']),tr['k'],tr['ids'],tr['w']);validation,_=fixed.metrics(va['y'],model.predict(va['x']),va['k'],va['ids'],va['w'])
        score=validation['active']['cross_entropy'];assert abs(score-model.best_score['validation']['active_equal_coin_ce'])<1e-6
        row=dict(trial=index,best_iteration=model.best_iteration,selection_ce=score,train=train,validation=validation,parameters=p,seconds=time.monotonic()-t,model=str(path))
        ranking.append(row);write(f'trial_{index:02d}.json',dict(**row,history=history));write('ranking.json',sorted(ranking,key=lambda x:x['selection_ce']))
        print(f"Trial {index}/24: trees {model.best_iteration}, validation CE {score:.4f}, F1 {validation['active']['macro_f1']:.4f}, {row['seconds']:.1f}s",flush=True)
    winner=min(ranking,key=lambda x:x['selection_ce']);selected=lgb.Booster(model_file=winner['model']);selected.save_model(str(OUT/'best.txt'))
    p=selected.predict(va['x']);reloaded=lgb.Booster(model_file=str(OUT/'best.txt'));np.testing.assert_allclose(p,reloaded.predict(va['x']),atol=1e-12)
    for s,d in data.items():
        _,per=fixed.metrics(d['y'],selected.predict(d['x']),d['k'],d['ids'],d['w']);write(f'{s}_per_coin.json',per)
    result=dict(winner=winner,fixed_baseline=baseline,completed_trials=len(ranking)-1,maximum_trials=24,seconds=time.monotonic()-started,test_loaded=False,validation_is_selection_exposed=True,reload_verified=True,lightgbm_version=lgb.__version__)
    write('result.json',result);write('status.json',dict(status='complete',completed_trials=result['completed_trials'],seconds=result['seconds'],winner=winner['trial'],model_sha256=fixed.sha(OUT/'best.txt')))
    print('Complete',result['completed_trials'],'trials;',result['seconds'],'seconds; winner',winner['trial'],flush=True)
if __name__=='__main__':main()
