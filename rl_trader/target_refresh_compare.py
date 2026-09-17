"""Read-only E03 comparison. Refuses partial runs; never promotes automatically."""
import json
import math
from pathlib import Path
import statistics
import torch
from .entry_sampling_compare import matching_weights, summarize
from .entry_sampling_log_audit import audit
from .fresh_validation_prepare import digest


def main():
    torch.set_num_threads(1)
    root=Path(__file__).resolve().parent.parent/'data/rl_diagnostics/continuous_improvement_v1/e03_target_refresh'
    paths={(a,s):root/a/f'baseline_seed{s}' for a in ('baseline','fast') for s in (7,17)}
    if any(not (p/'COMPLETE.json').exists() for p in paths.values()):
        print('Waiting for all four E03 runs');return
    out=root/'comparison';assert not out.exists(),'Preserve previous comparison'
    report={'runs':{},'pairs':{},'no_deployment':True,'population':'Reused TRAIN119/DEV21, not fresh evidence'}
    rows={};configs={}
    for (arm,seed),p in paths.items():
        coverage=audit(root/arm,'baseline',seed)
        assert coverage['complete'] and coverage['optimizer_steps']==1000
        cfg=json.loads((p/'run_config.json').read_text());configs[arm,seed]=cfg
        done=json.loads((p/'COMPLETE.json').read_text())
        assert done['seed']==seed and done['arm']=='baseline'
        assert done['final_sha256']==digest(p/'models/final.pt')
        assert cfg['scaler_sha256']==digest(p/'scaler.npz')
        assert cfg['agent']['target_update_steps']==(250 if arm=='fast' else 2000)
        initial=torch.load(p/'models/initial.pt',map_location='cpu',weights_only=False)
        final=torch.load(p/'models/final.pt',map_location='cpu',weights_only=False)
        unchanged=all(torch.equal(v,final['target'][k]) for k,v in initial['target'].items())
        assert unchanged==(arm=='baseline')
        if arm=='fast':assert all(torch.equal(v,final['target'][k]) for k,v in final['online'].items())
        result={'coverage':coverage,'elapsed_seconds':done['elapsed_seconds'],'partitions':{}}
        for part,n in [('train',119),('development',21)]:
            d=json.loads((p/f'{part}.json').read_text());rr=d['rows']
            assert len(rr)==len({r['campaign_id'] for r in rr})==n
            assert d['model_sha256']==done['final_sha256'] and d['scaler_sha256']==cfg['scaler_sha256']
            assert d['transform']=='legacy'
            assert all(math.isfinite(v) for r in rr for v in r.values() if isinstance(v,(int,float)))
            summary=summarize(rr)
            for k in ('mean_return','median_return','mean_log_return'):assert math.isclose(summary[k],d[k],abs_tol=1e-10)
            summary['mean_actual_exposure']=statistics.mean(r['mean_pre_action_actual_exposure'] for r in rr)
            summary['mean_requested_exposure']=statistics.mean(r['mean_requested_exposure'] for r in rr)
            result['partitions'][part]=summary;rows[arm,seed,part]={r['campaign_id']:r for r in rr}
        report['runs'][f'{arm}_{seed}']=result
    for seed in (7,17):
        b,f=paths['baseline',seed],paths['fast',seed]
        x=json.loads(json.dumps(configs['baseline',seed]));y=json.loads(json.dumps(configs['fast',seed]))
        x['agent'].pop('target_update_steps');y['agent'].pop('target_update_steps');assert x==y
        assert matching_weights(b/'models/initial.pt',f/'models/initial.pt')
        old=root.parent/'e02_return_tail'/f'baseline_seed{seed}'
        assert matching_weights(b/'models/final.pt',old/'models/final.pt')
        pair={'baseline_E02_tensor_parity':True,'partitions':{}}
        for part in ('train','development'):
            u,v=rows['baseline',seed,part],rows['fast',seed,part];assert set(u)==set(v)
            diffs=[{'campaign_id':c,'mint':u[c]['mint'],'baseline':u[c]['return_'],'fast':v[c]['return_'],
                    'log_delta':v[c]['log_return']-u[c]['log_return']} for c in sorted(u)]
            pair['partitions'][part]={'mean_log_delta':statistics.mean(d['log_delta'] for d in diffs),
                'improved_coins':sum(d['log_delta']>0 for d in diffs),'per_coin':diffs}
        a=report['runs'][f'baseline_{seed}']['partitions']['development']
        z=report['runs'][f'fast_{seed}']['partitions']['development']
        pair['numeric_gate']=(pair['partitions']['development']['mean_log_delta']>=.02 and
            z['losses_over_50pct']<=a['losses_over_50pct'] and z['losses_over_90pct']<=a['losses_over_90pct'])
        pair['worse_tail_requires_review']=z['worst_return']<a['worst_return']
        report['pairs'][str(seed)]=pair
    report['both_numeric_gates_pass']=all(p['numeric_gate'] for p in report['pairs'].values())
    report['manual_review_required']=True
    out.mkdir()
    with (out/'REPORT.json').open('x') as f:json.dump(report,f,indent=2)
    print('Both numerical gates pass:',report['both_numeric_gates_pass'])


if __name__=='__main__':main()
