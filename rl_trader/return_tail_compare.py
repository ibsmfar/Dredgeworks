"""Read-only E02 final comparison; never trains or selects checkpoints."""
import json
import math
from pathlib import Path
import statistics
import numpy as np
import torch
from .entry_sampling_compare import matching_weights,summarize
from .entry_sampling_log_audit import audit
from .experimental_tail_scaler import ReturnTailScaler
from .fresh_validation_prepare import digest
from .scaler import FeatureScaler


def main():
    torch.set_num_threads(1)
    root=Path(__file__).resolve().parent.parent/'data/rl_diagnostics/continuous_improvement_v1/e02_return_tail'
    runs={(a,s):root/f'{a}_seed{s}' for s in (7,17) for a in ('baseline','tail')}
    missing=[str(p) for p in runs.values() if not (p/'COMPLETE.json').exists()]
    if missing:
        print(json.dumps(dict(state='waiting',missing=missing)))
        return
    out=root/'comparison'
    if out.exists(): raise FileExistsError('Preserve completed comparison')
    report=dict(runs={},pairs={},limitation='Reused development; numeric screen gate is not significance or deployment approval. Two seeds; no shared bankroll simulation.')
    rows={}
    for (arm,seed),run in runs.items():
        coverage=audit(root,arm,seed)
        assert coverage['optimizer_steps']==1000 and coverage['complete']
        config=json.loads((run/'run_config.json').read_text())
        completion=json.loads((run/'COMPLETE.json').read_text())
        assert completion['arm']==arm and completion['seed']==seed
        assert completion['final_sha256']==digest(run/'models/final.pt')
        assert config['scaler_sha256']==digest(run/'scaler.npz')
        info=dict(coverage=coverage,elapsed_seconds=completion['elapsed_seconds'],partitions={})
        for partition,n in [('train',119),('development',21)]:
            data=json.loads((run/f'{partition}.json').read_text())
            rr={r['campaign_id']:r for r in data['rows']}
            assert len(rr)==len(data['rows'])==n
            assert data['scaler_sha256']==config['scaler_sha256']
            assert data['model_sha256']==digest(run/'models/final.pt')
            assert data['transform']==('legacy' if arm=='baseline' else ReturnTailScaler.VERSION)
            assert all(math.isfinite(v) for r in rr.values() for v in r.values() if isinstance(v,(int,float)))
            summary=summarize(list(rr.values()))
            for key in ('mean_return','median_return','mean_log_return'):
                assert math.isclose(summary[key],data[key],abs_tol=1e-10)
            summary['mean_actual_exposure']=statistics.mean(r['mean_pre_action_actual_exposure'] for r in rr.values())
            summary['mean_requested_exposure']=statistics.mean(r['mean_requested_exposure'] for r in rr.values())
            info['partitions'][partition]=summary
            rows[arm,seed,partition]=rr
        report['runs'][f'{arm}_seed{seed}']=info
    for seed in (7,17):
        a,b=runs['baseline',seed],runs['tail',seed]
        x=json.loads((a/'run_config.json').read_text()); y=json.loads((b/'run_config.json').read_text())
        x.pop('scaler_sha256'); y.pop('scaler_sha256')
        assert x==y and matching_weights(a/'models/initial.pt',b/'models/initial.pt')
        s=FeatureScaler.load(a/'scaler.npz'); t=ReturnTailScaler.load(b/'scaler.npz').base
        assert s.feature_names==t.feature_names and s.clip==t.clip
        assert np.array_equal(s.median,t.median) and np.array_equal(s.scale,t.scale)
        pair=dict(initialization_and_normalization_match=True,partitions={})
        for partition in ('train','development'):
            u,v=rows['baseline',seed,partition],rows['tail',seed,partition]
            assert set(u)==set(v)
            delta=[dict(campaign_id=c,mint=u[c]['mint'],baseline=u[c]['return_'],tail=v[c]['return_'],
                        log_delta=v[c]['log_return']-u[c]['log_return']) for c in sorted(u)]
            pair['partitions'][partition]=dict(mean_log_delta=statistics.mean(d['log_delta'] for d in delta),
                                              improved_coins=sum(d['log_delta']>0 for d in delta),per_coin=delta)
        base=report['runs'][f'baseline_seed{seed}']['partitions']['development']
        tail=report['runs'][f'tail_seed{seed}']['partitions']['development']
        pair['numeric_screen_pass']=(pair['partitions']['development']['mean_log_delta']>=.02 and
            tail['losses_over_50pct']<=base['losses_over_50pct'] and tail['losses_over_90pct']<=base['losses_over_90pct'])
        pair['worse_minimum_return_requires_review']=tail['worst_return']<base['worst_return']
        report['pairs'][str(seed)]=pair
    report['both_numeric_gates_pass']=all(p['numeric_screen_pass'] for p in report['pairs'].values())
    report['manual_tail_review_required']=True
    out.mkdir()
    with (out/'REPORT.json').open('x') as f: json.dump(report,f,indent=2,sort_keys=True)
    print(json.dumps({k:v for k,v in report.items() if k not in ('runs','pairs')}))
    print(out/'REPORT.json')


if __name__=='__main__': main()
