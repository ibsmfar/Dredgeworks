"""Fixed regression on executed net payoff, alongside the barrier diagnostic."""
import time
import numpy as np
import lightgbm as lgb
from .pipeline import OUT,read,write,sha,pulse
from .train import matrix,weights,cutoff,summarize


def eligible(d):
    # Submitted slippage failures have a known fee loss. Missing state and
    # nonfillable/unresolved sells do not have a fabricated return target.
    return np.isin(d['status'],[0,1]) & np.isfinite(d['net'])


def diagnostics(d,scores):
    m=eligible(d)&(d['k']==0)
    if not m.any():return dict(known_active_rows=0)
    ids=d['ids'][m];counts=np.bincount(ids);w=1/counts[ids];w/=w.sum()
    actual=d['net'][m];predicted=scores[m]
    return dict(known_active_rows=int(m.sum()),equal_coin_mae=float(w@np.abs(predicted-actual)),
                equal_coin_mse=float(w@((predicted-actual)**2)),
                equal_coin_actual_mean=float(w@actual),equal_coin_predicted_mean=float(w@predicted),
                target_quantiles={str(q):float(np.quantile(actual,q)) for q in (0,.01,.5,.99,1)},
                scores_are_probabilities=False)


def run(spec):
    for variant in (1,2):
        folder=OUT/f'zeta_2_{variant}';folder.mkdir(exist_ok=True)
        record=folder/'NET_TRAINED.json'
        if record.exists():
            if sha(folder/'net_model.txt')!=read(record)['model_sha256']:raise ValueError('Net model changed')
            continue
        pulse('loading_net_return_training',variant=variant)
        all_rows=matrix(spec['cohorts']['train'],variant,closed_only=False)
        mask=eligible(all_rows);d={k:v[mask] for k,v in all_rows.items()};del all_rows
        if not len(d['net']):raise ValueError('No known net return targets')
        w=weights(d['ids'],d['k']);w*=len(w)/w.sum()
        params=dict(spec['parameters'],objective='regression_l2')
        started=time.time()
        def checkpoint(env):
            if (env.iteration+1)%25==0:pulse('training_net_return',variant=variant,round=env.iteration+1,total_rounds=550,seconds=time.time()-started)
        model=lgb.train(params,lgb.Dataset(d['x'],label=d['net'],weight=w,feature_name=spec['features']),num_boost_round=550,callbacks=[checkpoint])
        model.save_model(str(folder/'net_model.txt'))
        training=dict(rows=len(d['net']),coins=len(np.unique(d['ids'])),failed_buy_targets=int((d['status']==1).sum()),
                      target_min=float(d['net'].min()),target_max=float(d['net'].max()),seconds=time.time()-started)
        del d,w
        rows=[r for r in spec['cohorts']['selection'] if r['day']=='2026-08-23']
        dev=matrix(rows,variant,closed_only=False);scores=model.predict(dev['x'],num_threads=2)
        policy=cutoff(dev,scores);policy.update(score_type='Estimated conditional mean executed net return, including submitted failed buys',score_units='fraction of ticket; .01 means estimated +1%, not 1% probability')
        write(folder/'net_policy.json',policy)
        development=dict(outcomes=summarize(dev,scores,policy['cutoff']),regression=diagnostics(dev,scores));del dev,scores
        results={}
        for scenario in spec['scenarios']:
            pulse('evaluating_net_return_reused_cohort',variant=variant,scenario=scenario['name'])
            d=matrix(spec['cohorts']['evaluation'],variant,scenario['name'],closed_only=False);scores=model.predict(d['x'],num_threads=2)
            results[scenario['name']]=dict(outcomes=summarize(d,scores,policy['cutoff']),regression=diagnostics(d,scores),
                                          zero_score_threshold=summarize(d,scores,0.0))
            np.savez_compressed(folder/f"net_evaluation_{scenario['name']}.npz",score=scores,ids=d['ids'],k=d['k'],status=d['status'],net=d['net'])
            del d,scores
        write(record,dict(at=time.time(),variant=f'Zeta 2.{variant}',primary_target='Executed net return under fixed barrier/timeout policy',
                          target_contents=['Delayed acquisition','Observed jump beyond stop/profit barrier','Subsequent movement during sell delay','Integer AMM fees and single-lot impact','Successful round-trip network fees','Submitted failed-buy fee losses'],
                          target_exclusions=['Missing-state outcomes','Nonfillable/unresolved sells without known eventual proceeds'],
                          target_assumption='Expected return conditional on reconstructible outcomes, not a guarantee of liquidity or realized live EV',
                          training=training,parameters=params,rounds=model.current_iteration(),policy=policy,development=development,reused_evaluation=results,
                          model_sha256=sha(folder/'net_model.txt'),experiment_sha256=sha(OUT/'experiment.json'),target_revision_sha256=sha(OUT/'target_revision.json'),
                          folds=False,hyperparameter_tuning=False,return_clipping=False,
                          limitations=['Fixed L2 objective estimates a conditional mean; extreme returns can dominate, and target tails are reported','Previously exposed cohorts','Uncalibrated feed delay and whole-second execution uncertainty','Counterfactual single-lot impact; shared-capacity replay remains required']))
