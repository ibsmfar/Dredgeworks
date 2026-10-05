"""Bounded group ablations and an explicit-history pilot on local cached data."""
import os
for _key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):
    os.environ[_key]='2'
import fcntl
import json
from pathlib import Path
import time
import traceback
import lightgbm as lgb
import numpy as np
from scipy.stats import spearmanr
from .small_trial import ROOT, OUT as SOURCE, FEATURES, PARAMS, sha, write, weights, scores, decision, thresholds

OUT=ROOT/'alpha/generated/barrier_feature_audit_20261002_v1'
GROUPS={
    'current_trade':[0,1,2],
    'age_timing_quiet':[3,5,9,10],
    'quote_reserve':[4],
    'lifetime_context':[6,7,8],
    'rolling_price':[11,12,13,20],
    'rolling_flow':[14,15,16,17,18,19],
    'relative_activity':[21,22,23,24],
}
LAG_COLUMNS=[11,15,18]
LAG_NAMES=[name for lag in (30,60) for name in
           [*[f'{FEATURES[j]}_asof_{lag}s' for j in LAG_COLUMNS],f'lag_{lag}s_available',f'lag_{lag}s_extra_staleness_log1p']]


def status(stage,**kw):
    write(OUT/'status.json',dict(stage=stage,pid=os.getpid(),updated=time.time(),**kw))
    print(stage,json.dumps(kw),flush=True)


def lag_features(x,age,take):
    """Past completed snapshots, not exact consecutive 30-second bars.

    Keep all source rows until after as-of lookup. Availability and extra age are
    explicit; no backfill. Cached quiet rows are legitimate as-of snapshots.
    """
    columns=[]
    for lag in (30,60):
        pos=np.searchsorted(age,age[take]-lag,side='right')-1
        valid=pos>=0
        values=np.full((len(take),3),np.nan)
        values[valid]=x[pos[valid]][:,LAG_COLUMNS]
        stale=np.full(len(take),np.nan)
        stale[valid]=np.log1p(age[take[valid]]-lag-age[pos[valid]])
        assert np.all(age[pos[valid]]<=age[take[valid]]-lag)
        columns.extend([values,valid[:,None],stale[:,None]])
    return np.concatenate(columns,axis=1).astype(np.float32)


def verify_lags():
    age=np.array([0,0,10,30,31,60,200]);x=np.repeat(np.arange(7)[:,None],25,axis=1).astype(float)
    allrows=lag_features(x,age,np.arange(7))
    assert np.isnan(allrows[0,:3]).all() and allrows[0,3]==0
    assert allrows[3,0]==1 and allrows[5,0]==3 and allrows[5,5]==1
    assert allrows[6,4]>0
    for n in range(1,8):
        np.testing.assert_allclose(allrows[:n],lag_features(x[:n],age[:n],np.arange(n)),equal_nan=True)
    return dict(prefixes_checked=7,tied_time_asof=True,missing_and_stale_history=True)


def load(split,protocol):
    p=SOURCE/f'{split}.npz'
    assert sha(p)==json.loads((SOURCE/f'{split}_data.json').read_text())['sha256']
    return dict(np.load(p))


def with_memory(split,d,protocol):
    pieces=[]
    for i,r in enumerate(protocol['splits'][split]):
        assert sha(r['path'])==r['sha256']
        with np.load(r['path']) as z:
            good=z['age']<r['end']-r['start']-600
            active=np.flatnonzero(good&(z['k']==0));quiet=np.flatnonzero(good&(z['k']==1))
            if split=='train' and len(active)>1000:
                active=active[np.linspace(0,len(active)-1,1000,dtype=int)]
            take=np.sort(np.r_[active,quiet]);m=d['ids']==i
            np.testing.assert_array_equal(z['age'][take],d['age'][m])
            np.testing.assert_allclose(z['x'][take,:25],d['x'][m],equal_nan=True)
            pieces.append(lag_features(z['x'],z['age'],take))
    return np.concatenate([d['x'],np.concatenate(pieces)],axis=1)


def inventory(d,model):
    x=d['x']; w=weights(d,0);w/=w.sum()
    gain=model.feature_importance('gain');gain/=gain.sum()
    rows=[]
    for j,name in enumerate(FEATURES):
        finite=np.isfinite(x[:,j]);active=finite&(d['k']==0)
        rows.append(dict(name=name,index=j,group=next(k for k,v in GROUPS.items() if j in v),
                         missing_active_equal_coin=float(w[~finite].sum()),
                         constant_active=bool(np.unique(x[active,j]).size<=1),
                         unique_active=int(np.unique(x[active,j]).size),
                         training_gain_share=float(gain[j])))
    take=[]
    for i in np.unique(d['ids']):
        ii=np.flatnonzero((d['ids']==i)&(d['k']==0))
        take.extend(ii[np.linspace(0,len(ii)-1,min(200,len(ii)),dtype=int)])
    sample=x[np.array(take)];correlation=np.full((25,25),np.nan);pairs=[]
    for j in range(25):
        for k in range(j,25):
            m=np.isfinite(sample[:,j])&np.isfinite(sample[:,k])
            if m.sum()<3 or np.unique(sample[m,j]).size<2 or np.unique(sample[m,k]).size<2:continue
            rho=float(spearmanr(sample[m,j],sample[m,k]).statistic)
            correlation[j,k]=correlation[k,j]=rho
            if j<k and abs(rho)>=.9:pairs.append(dict(a=FEATURES[j],b=FEATURES[k],spearman=rho))
    np.save(OUT/'training_spearman.npy',correlation)
    return dict(features=rows,high_correlation_pairs=pairs,correlation_rows=len(sample),
                notes='Active training sample <=200 evenly spaced retained rows/coin. Correlation and training split gain are descriptive; neither licenses deletion.')


def run():
    OUT.mkdir(exist_ok=True)
    with (OUT/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if (OUT/'COMPLETE.json').exists():print('Already complete');return
        start=time.monotonic()
        try:
            protocol=json.loads((SOURCE/'protocol.json').read_text())
            fit=json.loads((SOURCE/'barrier_fit.json').read_text());rounds=fit['selected_round']
            assert rounds==274 and sorted(sum(GROUPS.values(),[]))==list(range(25))
            control=lgb.Booster(model_file=str(SOURCE/'barrier_model.txt'))
            assert sha(SOURCE/'barrier_model.txt')==fit['model_sha256']
            plan=dict(source_protocol_sha256=sha(SOURCE/'protocol.json'),source_model_sha256=fit['model_sha256'],
                      groups=GROUPS,lag_features=LAG_NAMES,rounds=rounds,parameters=PARAMS,
                      target='+20% before -10% within 300 seconds',
                      interpretation='Seven drop-group-and-refit fits plus one explicit-history fit. Existing baseline reused. No automatic feature deletion/model promotion.',
                      evaluation='Same 200/50/50/50 chronological coins; cutoffs chosen only on earlier threshold block; later data remains selection-exposed development.',
                      limitations=['Single seed and fixed tree count; ablation effects include feature-subsampling changes',
                                   'Lagged cached snapshots are as-of summaries, not raw sequences or exact non-overlapping bars',
                                   'Correlation/importance conditional on current model, target, cohort; redundant substitutes may mask usefulness',
                                   'Original execution-mark, overlapping-origin and coverage restrictions retained'],
                      code_sha256=sha(Path(__file__)),reserved_labels_loaded=False)
            if (OUT/'protocol.json').exists():assert json.loads((OUT/'protocol.json').read_text())==plan
            else:write(OUT/'protocol.json',plan)
            write(OUT/'lag_verification.json',verify_lags())
            data={s:load(s,protocol) for s in ('train','round_selection','threshold_selection')}
            write(OUT/'inventory.json',inventory(data['train'],control))
            status('preparing_memory')
            memory={s:with_memory(s,d,protocol) for s,d in data.items()}
            variants={'baseline':list(range(25)),**{f'without_{g}':[j for j in range(25) if j not in cols] for g,cols in GROUPS.items()},'with_lag_memory':list(range(35))}
            models={};frozen={};times={}
            w=weights(data['train']);w*=len(w)/w.sum()
            for name,cols in variants.items():
                path=OUT/f'{name}.txt';tic=time.monotonic()
                if name=='baseline':model=control
                elif path.exists():model=lgb.Booster(model_file=str(path))
                else:
                    status('fitting',variant=name,features=len(cols))
                    x=memory['train'] if name=='with_lag_memory' else data['train']['x'][:,cols]
                    names=FEATURES+LAG_NAMES if name=='with_lag_memory' else [FEATURES[j] for j in cols]
                    ds=lgb.Dataset(x,label=data['train']['barrier'],weight=w,feature_name=names)
                    model=lgb.train(PARAMS,ds,num_boost_round=rounds)
                    model.save_model(str(path))
                models[name]=model;times[name]=time.monotonic()-tic
                x=memory['threshold_selection'] if name=='with_lag_memory' else data['threshold_selection']['x'][:,cols]
                p=model.predict(x)
                frozen[name]=thresholds(data['threshold_selection'],p,protocol['splits']['threshold_selection'],'barrier')
            if (OUT/'frozen_policies.json').exists():assert json.loads((OUT/'frozen_policies.json').read_text())['policies']==frozen
            else:write(OUT/'frozen_policies.json',dict(frozen_at=time.time(),policies=frozen,later_scored=False))
            status('scoring_later_development')
            data['later_validation']=load('later_validation',protocol)
            memory['later_validation']=with_memory('later_validation',data['later_validation'],protocol)
            result={}
            for name,model in models.items():
                cols=variants[name];rr={}
                for split,d in data.items():
                    x=memory[split] if name=='with_lag_memory' else d['x'][:,cols]
                    p=model.predict(x);assert np.isfinite(p).all() and np.all((p>=0)&(p<=1))
                    base=scores(d,d['barrier'],p)
                    selected={floor:decision(d,d['barrier'],p,v['cutoff']) for floor,v in frozen[name].items() if v['attainable']}
                    days={}
                    if split=='later_validation':
                        np.savez_compressed(OUT/f'{name}_later_predictions.npz',p=p)
                        for day in sorted({r['day'] for r in protocol['splits'][split]}):
                            m=np.array([protocol['splits'][split][i]['day']==day for i in d['ids']]);sub={k:v[m] for k,v in d.items()}
                            days[day]={'scores':scores(sub,sub['barrier'],p[m])}
                            if frozen[name]['0.5']['attainable']:days[day]['policy50']=decision(sub,sub['barrier'],p[m],frozen[name]['0.5']['cutoff'])
                    rr[split]=dict(scores=base,policies=selected,days=days)
                result[name]=dict(features=len(cols),seconds=times[name],splits=rr)
            write(OUT/'results.json',result)
            original=json.loads((SOURCE/'results.json').read_text())['barrier']['later_validation']['own_target']['active']
            for metric in ('log_loss','average_precision','auc','accuracy'):
                np.testing.assert_allclose(result['baseline']['splits']['later_validation']['scores'][metric],original[metric],atol=1e-12)
            assert (ROOT/'alpha/generated/multiday_lightgbm_20261001_v1/structural_review_hold.json').exists()
            from .feature_audit_report import report
            report(OUT)
            write(OUT/'COMPLETE.json',dict(seconds=time.monotonic()-start,fits=8,baseline_reproduced=True,reserved_labels_loaded=False,archive_access=False))
            status('complete',seconds=time.monotonic()-start)
        except BaseException as exc:
            status('failed',error=str(exc),traceback=traceback.format_exc());raise


if __name__=='__main__':run()
