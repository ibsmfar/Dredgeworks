"""Two fixed 550-round models, no folds/search/early stopping."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[key]='2'
import json
import time
import traceback
import numpy as np
import lightgbm as lgb
from .pipeline import ROOT,OUT,read,write,sha,pulse


def weights(ids,kinds):
    n=int(ids.max())+1
    counts=[np.bincount(ids[kinds==k],minlength=n) for k in (0,1)]
    both=(counts[0]>0)&(counts[1]>0);w=np.zeros(len(ids))
    for k in (0,1):
        m=kinds==k;mass=np.where(both[ids[m]],.8 if k==0 else .2,1)
        w[m]=mass/counts[k][ids[m]]
    return w


def matrix(rows,variant,scenario='observed_mean_proxy',closed_only=True):
    keys=('x','k','ids','y','net','status');parts={k:[] for k in keys}
    prefix=f'v{variant}_{scenario}_'
    for i,row in enumerate(rows):
        path=OUT/'coins'/f"{row['mint']}.npz"
        if sha(path)!=read(path.with_suffix('.json'))['sha256']:raise ValueError('New cache changed')
        with np.load(path) as z:
            status=z[prefix+'status'];m=status==0 if closed_only else np.ones(len(status),bool)
            parts['x'].append(z['x'][m]);parts['k'].append(z['k'][m]);parts['ids'].append(np.full(m.sum(),i,np.int32));parts['y'].append((z[prefix+'outcome'][m]==1).astype(np.int8));parts['net'].append(z[prefix+'net_return'][m]);parts['status'].append(status[m])
    return {k:np.concatenate(v) for k,v in parts.items()}


def cutoff(d,p):
    # Development-only equal-coin net contribution, including failed buys.
    m=(d['k']==0)&np.isin(d['status'],[0,1])&np.isfinite(d['net'])
    ids=d['ids'][m];q=p[m];r=d['net'][m]
    counts=np.bincount(ids);w=1/counts[ids]
    o=np.argsort(-q,kind='stable');q=q[o];r=r[o];ids=ids[o];w=w[o]
    ends=np.flatnonzero(np.r_[q[:-1]!=q[1:],True])
    total=np.cumsum(w*r)[ends]
    first=np.zeros(len(ids));first[np.unique(ids,return_index=True)[1]]=1
    coins=np.cumsum(first)[ends];eligible=np.flatnonzero(coins>=20)
    if not len(eligible):raise ValueError('Insufficient development coins for cutoff')
    j=int(eligible[np.argmax(total[eligible])]);threshold=float(q[ends[j]])
    return dict(cutoff=threshold,equal_coin_net_contribution=float(total[j]/len(counts)),called_coins=int(coins[j]),
                positive_estimated_contribution=bool(total[j]>0),selection='Max development equal-coin net contribution; >=20 coins; independent candidate outcomes, NOT capacity-limited portfolio PnL')


def summarize(d,p,threshold):
    m=(d['k']==0)&(p>=threshold);closed=m&(d['status']==0);failed=m&(d['status']==1);known=closed|failed
    wins=closed&(d['net']>0);losses=closed&(d['net']<=0)
    def mean(mask):return float(np.mean(d['net'][mask])) if mask.any() else None
    n=int(closed.sum());truth=d['y'][closed]
    return dict(candidates=int(m.sum()),coins=int(len(np.unique(d['ids'][m]))),closed=n,failed_buys=int(failed.sum()),
                nonfillable=int((m&(d['status']==2)).sum()),unknown=int((m&(d['status']==3)).sum()),
                barrier_precision=float(truth.mean()) if n else None,net_win_rate=float(wins.sum()/n) if n else None,
                mean_net_return=mean(closed),mean_winner=mean(wins),mean_nonwinner=mean(losses),
                independent_ticket_net_usd=float(np.sum(d['net'][known])),
                interpretation='Sum across overlapping independent $1 candidate outcomes; NOT a bankroll simulation or realizable portfolio profit')


def run():
    if not (OUT/'DATA_READY.json').exists():raise ValueError('Preparation incomplete')
    spec=read(OUT/'experiment.json')
    for variant in (1,2):
        folder=OUT/f'zeta_2_{variant}';folder.mkdir(exist_ok=True)
        if (folder/'TRAINED.json').exists():
            if sha(folder/'model.txt')!=read(folder/'TRAINED.json')['model_sha256']:raise ValueError('Saved model changed')
            continue
        pulse('loading_training',variant=variant)
        train=matrix(spec['cohorts']['train'],variant);w=weights(train['ids'],train['k']);w*=len(w)/w.sum()
        if len(np.unique(train['y']))!=2:raise ValueError('Training labels missing class')
        started=time.time()
        def checkpoint(env):
            if (env.iteration+1)%25==0:pulse('training',variant=variant,round=env.iteration+1,total_rounds=550,seconds=time.time()-started)
        model=lgb.train(spec['parameters'],lgb.Dataset(train['x'],label=train['y'],weight=w,feature_name=spec['features']),num_boost_round=550,callbacks=[checkpoint])
        model.save_model(str(folder/'model.txt'));training=dict(rows=len(train['y']),coins=len(np.unique(train['ids'])),seconds=time.time()-started)
        del train,w
        selection_rows=[r for r in spec['cohorts']['selection'] if r['day']=='2026-08-23']
        dev=matrix(selection_rows,variant,closed_only=False);dp=model.predict(dev['x'],num_threads=2);policy=cutoff(dev,dp);write(folder/'policy.json',policy)
        development=summarize(dev,dp,policy['cutoff']);del dev,dp
        results={}
        for scenario in spec['scenarios']:
            pulse('evaluating_reused_cohort',variant=variant,scenario=scenario['name'])
            evaluation=matrix(spec['cohorts']['evaluation'],variant,scenario['name'],closed_only=False)
            ep=model.predict(evaluation['x'],num_threads=2)
            results[scenario['name']]=summarize(evaluation,ep,policy['cutoff'])
            np.savez_compressed(folder/f"evaluation_{scenario['name']}.npz",p=ep,ids=evaluation['ids'],k=evaluation['k'],y=evaluation['y'],status=evaluation['status'],net=evaluation['net'])
            del evaluation,ep
        report=dict(at=time.time(),variant=f'Zeta 2.{variant}',stop_loss=spec['stop_losses'][variant-1],training=training,rounds=model.current_iteration(),parameters=spec['parameters'],policy=policy,development=development,reused_evaluation=results,model_sha256=sha(folder/'model.txt'),experiment_sha256=sha(OUT/'experiment.json'),folds=False,hyperparameter_tuning=False,
                    limitations=['Reused cohorts are previously exposed','Zero extra feed delay is an assumption','Subsecond scenarios alias within whole-second gaps','Effective fees held until next observed fee event','Unfilled/unknown entries excluded from barrier classifier; retain counts and failed-buy costs','Independent single-lot overlays do not validate concurrent $100 portfolio results'])
        write(folder/'TRAINED.json',report)
    from .net_train import run as train_net_returns
    train_net_returns(spec)
    write(OUT/'MODELS_TRAINED.json',dict(at=time.time(),primary_target='Executed net return',
          models=[read(OUT/f'zeta_2_{v}/NET_TRAINED.json') for v in (1,2)],
          barrier_diagnostics=[read(OUT/f'zeta_2_{v}/TRAINED.json') for v in (1,2)],
          remaining='Shared-capacity/shared-pool replay, whole-second/feed sensitivity and final validation/report'))
    pulse('models_trained_replay_validation_remaining')


if __name__=='__main__':
    try:run()
    except Exception:pulse('error',diagnostic=traceback.format_exc());raise
