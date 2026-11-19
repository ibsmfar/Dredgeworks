"""Single fixed fit to test inverse monotonic input transformations."""
from . import fixed_trial as fixed
import os,json,time
from pathlib import Path
import numpy as np
import lightgbm as lgb
OUT=fixed.ROOT/'alpha/generated/lightgbm_units_check_20261001_v1'
LOG_AMOUNT=[1,3,4,6,10,14,16,18,19]
LOG_RETURN=[2,7,11,12,13]
def write(n,d):(OUT/n).write_text(json.dumps(d,indent=2,allow_nan=False)+'\n')
def original_units(x):
    r=x.astype(np.float64).copy()
    for j in LOG_AMOUNT+LOG_RETURN:r[:,j]=np.expm1(r[:,j])
    r[:,5]*=43200
    assert np.isfinite(r).all()
    # Strictly monotonic conversion must preserve every ordered partition and tie.
    for j in range(x.shape[1]):
        v=np.unique(x[:,j]);z=np.unique(r[:,j]);assert len(v)==len(z)
        order=np.argsort(x[:,j],kind='stable');assert (np.diff(r[order,j])>=0).all()
    return r

def main():
    OUT.mkdir(exist_ok=False);start=time.monotonic();checks=json.loads((fixed.OUT/'inputs.json').read_text())['files']
    for n,h in checks.items():assert fixed.sha(fixed.OUT/n)==h
    baseline_hash=fixed.sha(fixed.OUT/'model.txt');saved=json.loads((fixed.OUT/'result.json').read_text());data={s:dict(np.load(fixed.OUT/f'{s}.npz')) for s in ('train','validation')}
    xs={s:original_units(d['x']) for s,d in data.items()};features=saved['features'];tr=data['train'];weights=tr['w']*len(tr['y'])/tr['w'].sum()
    write('protocol.json',dict(parameters=fixed.PARAMS,input_hashes=checks,source_model_sha256=baseline_hash,test_loaded=False,tuning=False,conversion='Invert log1p amounts/gaps/counts and log returns; age *43200; float64 to preserve original float32 ordering/ties',amount_columns=[features[j] for j in LOG_AMOUNT],return_columns=[features[j] for j in LOG_RETURN],unchanged='Flags, buy shares, drawdown and volatility_120s; volatility is a log-return dispersion feature, not a log-transformed scalar',limitation='Reconstructs original units from cached float32 transforms, not raw high-precision onchain amounts',ordering_and_ties_preserved=True))
    write('status.json',dict(status='fitting',pid=os.getpid()));model=lgb.LGBMClassifier(**fixed.PARAMS);t=time.monotonic();model.fit(xs['train'],tr['y'],sample_weight=weights,feature_name=features);fit_seconds=time.monotonic()-t;model.booster_.save_model(str(OUT/'model.txt'))
    baseline=lgb.Booster(model_file=str(fixed.OUT/'model.txt'));reloaded=lgb.Booster(model_file=str(OUT/'model.txt'));result=dict(training_seconds=fit_seconds,test_loaded=False)
    for s,d in data.items():
        old=baseline.predict(d['x'],num_threads=2);p=model.booster_.predict(xs[s],num_threads=2);np.testing.assert_allclose(p,reloaded.predict(xs[s],num_threads=2),atol=1e-12)
        orig,_=fixed.metrics(d['y'],old,d['k'],d['ids'],d['w']);new,_=fixed.metrics(d['y'],p,d['k'],d['ids'],d['w']);mask=d['k']==0
        result[s]=dict(transformed=orig,original_units=new,max_probability_difference=float(np.max(abs(p-old))),mean_probability_difference=float(np.mean(abs(p-old))),active_top_bucket_disagreement=float(np.mean(old[mask].argmax(1)!=p[mask].argmax(1))),active_top_bucket_disagreements=int(np.sum(old[mask].argmax(1)!=p[mask].argmax(1))))
        print(s,'old/new CE',orig['active']['cross_entropy'],new['active']['cross_entropy'],'old/new F1',orig['active']['macro_f1'],new['active']['macro_f1'],'max probability difference',result[s]['max_probability_difference'],flush=True)
    assert fixed.sha(fixed.OUT/'model.txt')==baseline_hash
    write('result.json',result);write('status.json',dict(status='complete',seconds=time.monotonic()-start,reload_verified=True,baseline_unchanged=True));print('Complete',time.monotonic()-start,'seconds',flush=True)
if __name__=='__main__':main()
