"""Score only the audited frozen population; no optimizer or training admission."""
from dataclasses import asdict
import fcntl
import json
import math
import os
import random
import time
from pathlib import Path
import numpy as np
import torch
from .cli import _load_policy
from .corpus_queue import atomic_json
from .fresh_validation_prepare import OUT, digest
from .scaler import FeatureScaler
from .trainer import rollout_episode
from .trajectory import TrajectoryStore


def summarize(rows):
    returns = np.array([r['return'] for r in rows])
    logs = np.array([r['log_return'] for r in rows])
    order = np.argsort(returns)
    return dict(coins=len(rows),mean_return=float(returns.mean()),median_return=float(np.median(returns)),
                mean_log_return=float(logs.mean()),positive=int((returns>1e-8).sum()),
                negative=int((returns < -1e-8).sum()),flat=int((abs(returns)<=1e-8).sum()),
                worst_return=float(returns.min()),worst_drawdown=min(r['maximum_drawdown'] for r in rows),
                fills=sum(r['paper_trade_count'] for r in rows),
                mean_target_exposure=float(np.mean([r['mean_target_exposure'] for r in rows])),
                marked_inventory_coins=sum(r['terminal_inventory_mark_only'] for r in rows),
                without_best_two_mean_return=float(returns[order[:-2]].mean()),
                without_best_two_mean_log_return=float(logs[order[:-2]].mean()))


def main():
    audit_path=OUT/'AUDITED_POPULATION.json'
    audit=json.loads(audit_path.read_text())
    protocol=json.loads((OUT/'protocol.json').read_text())
    assert audit['state']=='audited_frozen_not_scored'
    assert audit['protocol_sha256']==digest(OUT/'protocol.json')
    for p,h in {**protocol['protected_files'],**audit['reports'],**audit['archives']}.items():
        assert digest(p)==h, p
    population=sorted((r for r in audit['population'] if r['status']=='terminal'),key=lambda r:r['mint'])
    assert len(audit['population'])==200 and len({r['mint'] for r in population})==len(population)
    root=OUT/'evaluation'; root.mkdir(exist_ok=True)
    with (root/'owner.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        torch.set_num_threads(2)
        torch.manual_seed(7)
        device=torch.device('cpu')
        models={}
        configs={}
        for name,substring in [('original','rl_coin_agent_v6'),('one_step','real_one_step_comparison_v1')]:
            checkpoint=next(Path(p) for p in protocol['protected_files'] if substring in p and p.endswith('.pt'))
            scalerpath=next(Path(p) for p in protocol['protected_files'] if substring in p and p.endswith('.npz'))
            scaler=FeatureScaler.load(scalerpath)
            model,environment=_load_policy(checkpoint,len(scaler.feature_names),device)
            assert environment.starting_equity_usd==500 and environment.decision_interval_seconds==30
            models[name]=(model,environment,scaler)
            configs[name]=asdict(environment)
        assert configs['original']==configs['one_step'], 'Execution assumptions differ'
        identity=json.loads(json.dumps(dict(audit_sha256=digest(audit_path),protected_files=protocol['protected_files'],execution=configs)))
        marker=root/'IDENTITY.json'
        if marker.exists(): assert json.loads(marker.read_text())==identity
        else: atomic_json(marker,identity)
        results={name:[] for name in models}
        stores={}
        for index,item in enumerate(population):
            assert digest(item['trajectory_path'])==item['sha256']
            if item['store'] not in stores: stores[item['store']]=TrajectoryStore(Path(item['store']))
            trajectory=stores[item['store']].get(item['campaign_id'],verify_hash=True)
            for name,(model,environment,scaler) in models.items():
                target=root/f'{name}-{item["mint"]}.json'
                if target.exists():
                    row=json.loads(target.read_text()); assert row['identity_sha256']==digest(marker)
                else:
                    assert trajectory.feature_names==scaler.feature_names
                    diagnostics={}
                    episode=rollout_episode(trajectory,model,environment,epsilon=0.,policy_version='frozen-fresh-validation',
                                            device=device,rng=random.Random(0),scaler=scaler,diagnostics=diagnostics)
                    ret=diagnostics['final_equity_usd']/500-1
                    logret=math.log(max(diagnostics['final_equity_usd']/500,1e-12))
                    assert abs(logret-float(episode.rewards.sum()))<1e-4
                    levels=np.asarray(environment.exposure_levels)[episode.actions]
                    start=environment.decision_interval_seconds-1
                    base=float(trajectory.mark_prices_usd[start])
                    peak=start+int(np.argmax(trajectory.mark_prices_usd[start:]))
                    row=dict(mint=item['mint'],campaign_id=item['campaign_id'],identity_sha256=digest(marker),
                             trajectory_sha256=item['sha256'],policy=name,return_=ret,log_return=logret,
                             peak_upside=float(trajectory.mark_prices_usd[peak]/base-1),
                             first_decision_ms=int(trajectory.timestamps_ms[start]),peak_ms=int(trajectory.timestamps_ms[peak]),
                             mean_target_exposure=float(levels.mean()),max_target_exposure=float(levels.max()),
                             decision_count=len(levels),target_counts={str(v):int((levels==v).sum()) for v in environment.exposure_levels},
                             **diagnostics)
                    row['return']=row.pop('return_')
                    atomic_json(target,row)
                results[name].append(row)
            atomic_json(root/'status.json',dict(state='scoring',pid=os.getpid(),completed_coins=index+1,total_coins=len(population),updated_at=time.time()))
        paired=np.array([r['log_return'] for r in results['one_step']])-np.array([r['log_return'] for r in results['original']])
        rng=np.random.default_rng(17)
        boot=np.array([paired[rng.integers(0,len(paired),len(paired))].mean() for _ in range(10000)])
        report=dict(scope=protocol['scope'],identity=identity,population_counts=audit['counts'],
                    summary={k:summarize(v) for k,v in results.items()},
                    paired_mean_log_difference=float(paired.mean()),paired_coin_bootstrap_95pct=np.quantile(boot,[.025,.975]).tolist(),
                    caveat='Only two dates; marked paper equity; independent accounts, not a chronological shared portfolio. No-gate coins are not policy episodes.',
                    per_coin=results)
        for p,h in protocol['protected_files'].items(): assert digest(p)==h
        atomic_json(root/'REPORT.json',report)
        atomic_json(root/'status.json',dict(state='completed_report_pending_review',completed_coins=len(population),updated_at=time.time()))


if __name__=='__main__': main()
