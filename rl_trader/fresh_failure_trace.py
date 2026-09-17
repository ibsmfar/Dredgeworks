"""Post-evaluation diagnosis, not another independent test or training run."""
from collections import Counter
import copy
import json
from pathlib import Path
import numpy as np
import torch
from .cli import _load_policy
from .environment import ReplayEnvironment
from .scaler import FeatureScaler
from .trajectory import TrajectoryStore
from .fresh_validation_prepare import OUT,digest
from .corpus_queue import atomic_json


def main():
    root=OUT/'failure_diagnosis'; root.mkdir(exist_ok=True)
    assert not (root/'RESULTS.json').exists(), 'Diagnosis already complete'
    report=json.loads((OUT/'evaluation/REPORT.json').read_text())
    audit=json.loads((OUT/'AUDITED_POPULATION.json').read_text())
    rows=report['per_coin']['one_step']
    disasters=sorted(rows,key=lambda r:r['return'])[:3]
    missed=sorted([r for r in rows if r['peak_upside']>=1 and r['return']<.1],key=lambda r:-r['peak_upside'])[:3]
    selected=disasters+missed
    atomic_json(root/'selection.json',dict(reason='Three worst account returns; three largest peaks >=100% with policy return below10%. Outcome-selected diagnostics, not validation.',mints=[r['mint'] for r in selected]))
    protected=report['identity']['protected_files']
    for p,h in protected.items(): assert digest(p)==h
    checkpoint=next(Path(p) for p in protected if 'real_one_step' in p and p.endswith('.pt'))
    scaler=FeatureScaler.load(next(Path(p) for p in protected if 'real_one_step' in p and p.endswith('.npz')))
    torch.set_num_threads(1)
    model,config=_load_policy(checkpoint,len(scaler.feature_names),torch.device('cpu'))
    summaries=[]
    with torch.no_grad():
        for expected in selected:
            item=next(x for x in audit['population'] if x['mint']==expected['mint'])
            assert digest(item['trajectory_path'])==item['sha256']
            store=TrajectoryStore(Path(item['store'])); t=store.get(item['campaign_id']); store.close()
            env=ReplayEnvironment(t,config); obs=env.reset(); hidden=None; steps=[]
            while obs is not None:
                action,hidden,q=model.greedy_action(torch.from_numpy(scaler.transform(obs.frame_block)).float(),torch.from_numpy(obs.position_state).float(),hidden)
                i=int(np.searchsorted(t.timestamps_ms,obs.timestamp_ms)); price=float(t.mark_prices_usd[i])
                cash,tokens=env.cash,env.tokens
                alternatives=[]
                for a in range(5):
                    branch=object.__new__(type(env))
                    branch.__dict__=env.__dict__.copy()  # Scalar portfolio state; trajectory arrays are read-only here.
                    b=branch.step(a)
                    alternatives.append(dict(target=config.exposure_levels[a],next_equity=b.info['equity_after'],filled=b.info['filled']))
                result=env.step(action)
                steps.append(dict(price=price,
                                  cash_before=cash,tokens_before=tokens,actual_exposure_before=tokens*price/max(result.info['equity_before'],1e-12),
                                  target=config.exposure_levels[action],q_means=q.mean(-1).tolist(),q_low=q.quantile(.1,dim=-1).tolist(),
                                  cash_after=env.cash,tokens_after=env.tokens,alternatives_next30s=alternatives,**result.info))
                obs=result.observation
            actual=result.info['equity_after']/500-1
            assert abs(actual-expected['return'])<1e-8
            fixed=[]
            for a in range(5):
                e=ReplayEnvironment(t,config); o=e.reset()
                while o is not None:
                    r=e.step(a); o=r.observation
                fixed.append(dict(target=config.exposure_levels[a],return_=r.info['equity_after']/500-1))
            worst=min(steps,key=lambda r:r['equity_after']/r['equity_before'])
            summary=dict(mint=t.mint,return_=actual,peak_upside=expected['peak_upside'],worst_interval=worst,
                         fixed_exposure_paths=fixed,failed_exit_requests=sum(r['target']==0 and not r['filled'] for r in steps),
                         first_nonzero=next((r for r in steps if r['target']>0),None))
            atomic_json(root/f'{t.mint}.json',dict(summary=summary,steps=steps))
            summaries.append(summary)
    ledger=Path('data/rl_diagnostics/real_one_step_comparison_v1/training/models/training_ledger.jsonl')
    events=[json.loads(s) for s in ledger.read_text().splitlines()]; draws=Counter()
    for e in events:
        if e.get('event')=='optimizer_step':
            draws.update(x.split('--cf-v1--')[-1] for x in e['sampled_episode_ids'])
    atomic_json(root/'RESULTS.json',dict(cases=summaries,training_variant_draws=dict(draws),ledger_sha256=digest(ledger),
              limitation='One-step branch outcomes are hindsight diagnostics, not learned long-horizon values. New evaluation coins were not in training. Variant counts do not prove analogous market states were sufficiently represented.'))
    print(json.dumps(dict(cases=len(summaries),training_variant_draws=dict(draws))))


if __name__=='__main__': main()
