"""Final four-run report. Refuses partial runs; does not train or replay policies."""
import json
import math
from pathlib import Path
import statistics
import torch
from .entry_sampling_log_audit import audit


def summarize(rows):
    returns = sorted(r['return_'] for r in rows)
    return dict(coins=len(rows), mean_return=statistics.mean(returns),
                median_return=statistics.median(returns),
                mean_log_return=statistics.mean(r['log_return'] for r in rows),
                worst_return=min(returns),
                mean_without_best_two=statistics.mean(returns[:-2]),
                losses_over_50pct=sum(x < -.5 for x in returns),
                losses_over_90pct=sum(x < -.9 for x in returns),
                positive=sum(x > 0 for x in returns),
                fills=sum(r['paper_trade_count'] for r in rows),
                worst_drawdown=min(r['maximum_drawdown'] for r in rows),
                traded_usd=sum(r['traded_usd'] for r in rows),
                marked_residual_positions=sum(bool(r['terminal_inventory_mark_only']) for r in rows),
                mean_terminal_cash=statistics.mean(r['terminal_cash_usd'] for r in rows))


def matching_weights(a,b):
    x=torch.load(a,map_location='cpu',weights_only=False)
    y=torch.load(b,map_location='cpu',weights_only=False)
    return all(set(x[key]) == set(y[key]) and
               all(torch.equal(v,y[key][k]) for k,v in x[key].items())
               for key in ('online','target'))


def main():
    torch.set_num_threads(1)
    repo=Path(__file__).resolve().parent.parent
    root=repo/'data/rl_diagnostics/entry_sampling_v1'
    runs={(arm,seed):root/f'{arm}_seed{seed}' for seed in (7,17) for arm in ('uniform','entry20')}
    missing=[str(p/'COMPLETE.json') for p in runs.values() if not (p/'COMPLETE.json').exists()]
    if missing:
        print(json.dumps(dict(state='waiting_for_registered_runs',missing=missing)))
        return
    out=root/'final_comparison'
    if out.exists():
        raise FileExistsError('Preserve previous report; inspect instead of overwriting')
    report=dict(limitation='Reused development, two paired seeds, not evidence of live edge. Excluding winners is sensitivity, not an alternative objective. Marked residuals are not cash. No shared chronological bankroll simulated.',runs={},pairs={})
    allrows={}
    for (arm,seed),run in runs.items():
        coverage=audit(root,arm,seed)
        assert coverage['complete'] and coverage['optimizer_steps']==4000
        record=dict(coverage=coverage,partitions={})
        for partition,n in [('train',119),('development',21)]:
            data=json.loads((run/f'{partition}.json').read_text())
            rows=data['rows']
            assert data['partition']==partition
            assert len(rows)==n==len({r['campaign_id'] for r in rows})
            assert all(math.isfinite(v) for r in rows for v in r.values() if isinstance(v,(int,float)))
            summary=summarize(rows)
            for k in ('mean_return','median_return','mean_log_return'):
                assert math.isclose(data[k],summary[k],abs_tol=1e-10)
            record['partitions'][partition]=summary
            allrows[arm,seed,partition]={r['campaign_id']:r for r in rows}
        report['runs'][f'{arm}_seed{seed}']=record
    for seed in (7,17):
        a,b=runs['uniform',seed],runs['entry20',seed]
        assert json.loads((a/'run_config.json').read_text())==json.loads((b/'run_config.json').read_text())
        assert (a/'scaler.npz').read_bytes()==(b/'scaler.npz').read_bytes()
        assert matching_weights(a/'models/initial.pt',b/'models/initial.pt')
        pair=dict(initial_weights_match=True,scalers_match=True,configs_match=True,partitions={})
        for partition in ('train','development'):
            baseline,treatment=allrows['uniform',seed,partition],allrows['entry20',seed,partition]
            assert set(baseline)==set(treatment)
            deltas=[dict(campaign_id=c,mint=baseline[c]['mint'],
                         baseline_return=baseline[c]['return_'],treatment_return=treatment[c]['return_'],
                         log_return_delta=treatment[c]['log_return']-baseline[c]['log_return']) for c in sorted(baseline)]
            pair['partitions'][partition]=dict(mean_log_return_delta=statistics.mean(r['log_return_delta'] for r in deltas),
                                              coins_improved=sum(r['log_return_delta']>0 for r in deltas),per_coin=deltas)
        report['pairs'][str(seed)]=pair
    report['baseline_reproduces_prior_weights']=matching_weights(runs['uniform',7]/'models/final.pt',repo/'data/rl_diagnostics/real_one_step_comparison_v1/training/models/final.pt')
    assert report['baseline_reproduces_prior_weights'], 'Investigate baseline drift before attributing differences'
    lines=['# Matched entry-sampling results','',report['limitation'],'',
           '| Run | DEV mean log return | Mean return | Median | Worst | Fills | >50% losses | Median first-decision training inclusions |',
           '|---|---:|---:|---:|---:|---:|---:|---:|']
    for name,r in report['runs'].items():
        d=r['partitions']['development']
        lines.append(f"| {name} | {d['mean_log_return']:.6f} | {d['mean_return']:.2%} | {d['median_return']:.2%} | {d['worst_return']:.2%} | {d['fills']} | {d['losses_over_50pct']} | {r['coverage']['median_first_inclusions']} |")
    lines += ['', '## Paired differences', '']
    for seed,p in report['pairs'].items():
        d=p['partitions']['development']
        lines.append(f"Seed {seed}: treatment minus baseline mean log return {d['mean_log_return_delta']:+.6f}; {d['coins_improved']}/21 coins improved.")
    lines += ['', 'All four runs passed exact budget, source, ledger and paired initialization/config/scaler checks. The uniform seed7 final weights reproduce the prior one-step model.', '',
              'This mechanical report does not decide promotion. Review per-coin concentration, downside, sizing and timing before the next registered experiment. Full diagnostics and per-coin deltas are in REPORT.json. The separate TRAIN re-entry audit is in ../train_reentry_audit_v1/SUMMARY.md relative to the experiment root.']
    out.mkdir()
    with (out/'REPORT.json').open('x') as f: json.dump(report,f,indent=2,sort_keys=True)
    with (out/'SUMMARY.md').open('x') as f: f.write('\n'.join(lines)+'\n')
    print(out/'SUMMARY.md')


if __name__=='__main__': main()
