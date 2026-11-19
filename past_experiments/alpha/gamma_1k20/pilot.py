"""Gamma fixed diagnostic pilot. Reads verified local caches only."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[key]='2'
import json,time,fcntl,traceback
from pathlib import Path
import numpy as np
import lightgbm as lgb
from alpha.barrier_lightgbm.small_trial import sha,write,weights,scores,decision,thresholds,PARAMS
from alpha.barrier_lightgbm.labels import first_touch
from .features import Bars,NAMES
from .checks import run as checks
ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'alpha/generated/barrier_lightgbm_20261002_p20_m10_small_v1'
HISTORY=ROOT/'alpha/generated/barrier_history_20261002_v1'
SOURCE=ROOT/'alpha/generated/multiday_lightgbm_20261001_v1'
OUT=ROOT/'alpha/generated/gamma_1k_20bars_20261003_v1'

def status(stage,**kw):
    write(OUT/'status.json',dict(stage=stage,pid=os.getpid(),updated=time.time(),**kw))
    print(stage,json.dumps(kw),flush=True)

def prepare(split,rows):
    arrays={k:[] for k in ('x','control','barrier','outcome','ids','k','age','multi','source_index')};audit=[]
    for i,row in enumerate(rows):
        path=HISTORY/'swaps'/f"{row['mint']}.jsonl";meta=json.loads(path.with_suffix('.meta.json').read_text())
        assert sha(path)==meta['sha256'] and sha(row['path'])==row['sha256']
        fx=json.loads((SOURCE/f"fx_{row['day']}.json").read_text())['usd_per_quote']
        z=dict(np.load(row['path']));active=np.flatnonzero(z['k']==0);ptr=0
        y,_=first_touch(z['age'],z['x'][:,7],row['end']-row['start'],upper=.2,lower=.1)
        b=Bars(row['start'],fx);selected=[];fs=[];cs=[];multi=[];total=0;swaps=0
        with path.open() as source:
            for line in source:
                tx=json.loads(line);total+=1;swaps+=len(tx);f,m=b.update(tx)
                eligible_source=m['scorable'] and tx[0]['timestamp']+300<row['end']
                if not eligible_source:continue
                j=int(active[ptr]);ptr+=1
                assert z['age'][j]==m['age']
                np.testing.assert_allclose(z['x'][j,7],m['price_log'],atol=2e-6,rtol=2e-6)
                if f is None or y[j]==-100:continue
                c=z['x'][j,:25].copy();c[0]=np.sign(m['net'])*np.log1p(abs(m['net']))
                c[2]=m['tx_return'];c[3]=np.log1p(m['tx_gap']);c=np.delete(c,1)
                selected.append(j);fs.append(f);cs.append(c);multi.append(m['multi'])
        assert ptr==len(active) and total==meta['transactions'] and swaps==meta['swaps']
        j=np.array(selected,dtype=int)
        if len(j):
            values=dict(x=np.stack(fs),control=np.stack(cs),barrier=(y[j]==1).astype(np.int8),outcome=y[j],
                        ids=np.full(len(j),i,dtype=np.int32),k=np.zeros(len(j),dtype=np.int8),age=z['age'][j],
                        multi=np.array(multi),source_index=j)
            for k,v in values.items():arrays[k].append(v)
        eligible=active[y[active]!=-100]
        audit.append(dict(mint=row['mint'],day=row['day'],raw_sha256=meta['sha256'],transactions=total,swaps=swaps,
                          eligible_active_origins=len(eligible),eligible_upside_origins=int((y[eligible]==1).sum()),
                          bar_origins=len(j),bar_upside_origins=int((y[j]==1).sum()),completed_bars=len(b.closed),
                          unfinished_bar_usd=b.pending['usd'] if b.pending else 0,
                          bars_unscored=len(b.closed)-len(j)))
        if (i+1)%25==0:status('preparing',split=split,coins=i+1,total=len(rows),rows=sum(len(v) for v in arrays['ids']))
    d={k:np.concatenate(v) for k,v in arrays.items()};assert not np.isinf(d['x']).any()
    np.savez_compressed(OUT/f'{split}.npz',**d);write(OUT/f'{split}_audit.json',audit)
    return d

def run():
    OUT.mkdir(exist_ok=True)
    with (OUT/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert not (OUT/'COMPLETE.json').exists(),'Already complete; refusing repeat'
        assert not (OUT/'gamma.txt').exists(),'Existing fit; inspect before resume'
        try:
            protocol=json.loads((BASE/'protocol.json').read_text())
            plan=dict(name='Gamma',threshold_usd=1000,lookbacks=[20],rounds=274,parameters=PARAMS,features=NAMES,
                      target='+20% before -10% within 300 real seconds; expiry negative',
                      splits=protocol['splits'],source_protocol_sha256=sha(BASE/'protocol.json'),
                      bars='Gross all-swap USD, whole transaction, overshoot retained, reset zero; no quiet or partial-bar predictions',
                      histories='Latest completed bar included in 20-bar history. Full window required; explicit fractions; zero-second rates missing. First bar duration starts at graduation, subsequent at previous close.',
                      pricing='Execution-price proxies, OHLC includes preceding close and all internal swap marks. Labels unchanged: original float32 transaction-end tape, not intratransaction touches.',
                      zero_output='Zero-output sells hold last mark; a bar closing on a zero-output sell is not graded, consistent with existing origin policy.',
                      sampling='All eligible bar closes, no 1000-row training cap. Same coins, new rows. Equal coin mass, active only (no quiet 80/20 mixture).',
                      selection='Fixed 274 rounds, no early stopping/tuning. Cutoffs selected on earlier 50 coins only; 40/50/60/70% precision floors with >=20 called coins and both days.',
                      control='Frozen transaction-corrected previous model on identical origins; both matched-origin selected cutoffs and historical cutoff reported. Not a representation-only ablation: training sampling differs.',
                      missing_coins='Coins without eligible completed bars explicitly reported, not replaced.',
                      reserved_labels_loaded=False,archive_access=False,hyperparameter_search=False,
                      code_sha256={p.name:sha(p) for p in Path(__file__).parent.glob('*.py')})
            write(OUT/'protocol.json',plan);write(OUT/'checks.json',checks())
            data={s:prepare(s,rows) for s,rows in protocol['splits'].items()}
            # Same $1,000 closes must reproduce the original Gamma sampling exactly.
            original=ROOT/'alpha/generated/gamma_20261003_v1'
            for split,d in data.items():
                with np.load(original/f'{split}.npz') as old:
                    for key in ('ids','source_index','barrier','outcome','age','k','multi','control'):
                        np.testing.assert_array_equal(d[key],old[key])
            write(OUT/'same_origins_check.json',dict(passed=True,reference=str(original),splits=list(data)))
            write(OUT/'data_checksums.json',{s:sha(OUT/f'{s}.npz') for s in data})
            status('fitting',rounds=274,rows=len(data['train']['ids']),features=len(NAMES))
            train=data['train'];w=weights(train);w*=len(w)/w.sum()
            ds=lgb.Dataset(train['x'],label=train['barrier'],weight=w,feature_name=NAMES)
            val=data['round_selection'];wv=weights(val);wv*=len(wv)/wv.sum()
            vs=lgb.Dataset(val['x'],label=val['barrier'],weight=wv,reference=ds)
            hist={};params=dict(PARAMS,metric='binary_logloss')
            model=lgb.train(params,ds,num_boost_round=274,valid_sets=[ds,vs],valid_names=['train','round_selection'],
                            callbacks=[lgb.record_evaluation(hist),lgb.log_evaluation(50)])
            model.save_model(str(OUT/'gamma.txt'));write(OUT/'boosting_curve.json',hist)
            models={'gamma':model,'previous':lgb.Booster(model_file=str(HISTORY/'transaction.txt'))}
            prior=json.loads((HISTORY/'frozen_policies.json').read_text())['policies']['transaction']
            selection=data['threshold_selection'];policies={}
            for name,m in models.items():
                p=m.predict(selection['x' if name=='gamma' else 'control'])
                policies[name]=thresholds(selection,p,protocol['splits']['threshold_selection'],'barrier')
            write(OUT/'frozen_policies.json',dict(frozen_at=time.time(),later_scored=False,policies=policies,historical_previous=prior))
            freq=float(np.average(train['barrier'],weights=weights(train)));results={}
            for name,m in models.items():
                results[name]={}
                for split,d in data.items():
                    p=m.predict(d['x' if name=='gamma' else 'control']);np.savez_compressed(OUT/f'{name}_{split}_predictions.npz',p=p)
                    r=dict(scores=scores(d,d['barrier'],p),policies={f:decision(d,d['barrier'],p,v['cutoff']) for f,v in policies[name].items() if v['attainable']})
                    if name=='previous':r['historical_policies']={f:decision(d,d['barrier'],p,v['cutoff']) for f,v in prior.items() if v['attainable']}
                    if split=='later_validation':
                        r['slices']={}
                        masks={'under2m':d['age']<120,'2to10m':(d['age']>=120)&(d['age']<600),'over10m':d['age']>=600,
                               'under20bars':d['x'][:,10]<20,'full20bars':d['x'][:,10]>=20,'multi_swap':d['multi'],
                               'overshoot_2x':d['x'][:,3]>=2000}
                        masks.update({day:np.isin(d['ids'],[i for i,row in enumerate(protocol['splits'][split]) if row['day']==day]) for day in sorted({row['day'] for row in protocol['splits'][split]})})
                        for tag,mask in masks.items():
                            if not mask.any():continue
                            sub={k:v[mask] for k,v in d.items()};pp=p[mask]
                            r['slices'][tag]=dict(scores=scores(sub,sub['barrier'],pp),policies={f:decision(sub,sub['barrier'],pp,v['cutoff']) for f,v in policies[name].items() if v['attainable']})
                    results[name][split]=r
            results['frequency_baseline']={s:scores(d,d['barrier'],np.full(len(d['ids']),freq)) for s,d in data.items()}
            write(OUT/'results.json',results)
            status('reporting');from .report import report
            report(data,results,policies,model)
            write(OUT/'COMPLETE.json',dict(completed=time.time(),model_sha256=sha(OUT/'gamma.txt'),reserved_labels_loaded=False,new_fits=1))
            status('complete')
        except BaseException as e:
            status('failed',error=str(e),traceback=traceback.format_exc());raise
if __name__=='__main__':run()
