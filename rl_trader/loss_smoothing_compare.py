"""Read-only E04 final comparison with explicit process-local loss identity."""
import json
import math
from pathlib import Path
import statistics
import torch
from .entry_sampling_compare import matching_weights,summarize
from .entry_sampling_log_audit import audit
from .fresh_validation_prepare import digest


def main():
    torch.set_num_threads(1)
    root=Path(__file__).resolve().parent.parent/'data/rl_diagnostics/continuous_improvement_v1/e04_loss_smoothing'
    paths={(a,s):root/a/f'baseline_seed{s}' for a in ('baseline','small') for s in (7,17)}
    if any(not (p/'COMPLETE.json').exists() for p in paths.values()):
        print('Waiting for all four E04 runs');return
    out=root/'comparison';assert not out.exists(),'Preserve completed report'
    protocol=json.loads((root/'protocol.json').read_text())
    assert protocol['loss_kappa']=={'baseline':1.,'small':.1}
    report={'runs':{},'pairs':{},'loss_kappa':protocol['loss_kappa'],'no_deployment':True,
            'limitation':'Reused DEV21, short fixed-target screen; no fresh evidence'}
    configs={};rows={}
    for (arm,seed),p in paths.items():
        cov=audit(root/arm,'baseline',seed);assert cov['complete'] and cov['optimizer_steps']==1000
        cfg=json.loads((p/'run_config.json').read_text());configs[arm,seed]=cfg
        done=json.loads((p/'COMPLETE.json').read_text())
        assert done['seed']==seed and done['arm']=='baseline'
        assert done['final_sha256']==digest(p/'models/final.pt')
        assert cfg['scaler_sha256']==digest(p/'scaler.npz')
        assert cfg['agent']['target_update_steps']==2000
        initial=torch.load(p/'models/initial.pt',map_location='cpu',weights_only=False)
        final=torch.load(p/'models/final.pt',map_location='cpu',weights_only=False)
        assert all(torch.equal(v,final['target'][k]) for k,v in initial['target'].items())
        result={'coverage':cov,'elapsed_seconds':done['elapsed_seconds'],'partitions':{}}
        for part,n in [('train',119),('development',21)]:
            d=json.loads((p/f'{part}.json').read_text());rr=d['rows']
            assert len(rr)==len({r['campaign_id'] for r in rr})==n and d['transform']=='legacy'
            assert d['model_sha256']==done['final_sha256'] and d['scaler_sha256']==cfg['scaler_sha256']
            assert all(math.isfinite(v) for r in rr for v in r.values() if isinstance(v,(float,int)))
            summary=summarize(rr)
            for k in ('mean_return','median_return','mean_log_return'):assert math.isclose(summary[k],d[k],abs_tol=1e-10)
            summary['mean_actual_exposure']=statistics.mean(r['mean_pre_action_actual_exposure'] for r in rr)
            summary['mean_requested_exposure']=statistics.mean(r['mean_requested_exposure'] for r in rr)
            result['partitions'][part]=summary;rows[arm,seed,part]={r['campaign_id']:r for r in rr}
        report['runs'][f'{arm}_{seed}']=result
    for seed in (7,17):
        a,b=paths['baseline',seed],paths['small',seed]
        assert configs['baseline',seed]==configs['small',seed]
        assert matching_weights(a/'models/initial.pt',b/'models/initial.pt')
        old=root.parent/'e02_return_tail'/f'baseline_seed{seed}'
        assert matching_weights(a/'models/final.pt',old/'models/final.pt')
        pair={'partitions':{},'matched_initial_config_and_baseline_parity':True}
        for part in ('train','development'):
            u,v=rows['baseline',seed,part],rows['small',seed,part];assert set(u)==set(v)
            delta=[{'campaign_id':c,'mint':u[c]['mint'],'baseline':u[c]['return_'],'small':v[c]['return_'],
                    'log_delta':v[c]['log_return']-u[c]['log_return']} for c in sorted(u)]
            pair['partitions'][part]={'mean_log_delta':statistics.mean(d['log_delta'] for d in delta),
                'improved_coins':sum(d['log_delta']>0 for d in delta),'per_coin':delta}
        x=report['runs'][f'baseline_{seed}']['partitions']['development']
        y=report['runs'][f'small_{seed}']['partitions']['development']
        pair['numeric_gate']=(pair['partitions']['development']['mean_log_delta']>=.02 and
            y['losses_over_50pct']<=x['losses_over_50pct'] and y['losses_over_90pct']<=x['losses_over_90pct'])
        pair['worse_tail_requires_review']=y['worst_return']<x['worst_return'];report['pairs'][str(seed)]=pair
    report['both_numeric_gates_pass']=all(p['numeric_gate'] for p in report['pairs'].values())
    report['manual_review_required']=True
    out.mkdir()
    with (out/'REPORT.json').open('x') as f:json.dump(report,f,indent=2)
    print('Both numeric gates pass:',report['both_numeric_gates_pass'])


if __name__=='__main__':main()
