"""Frozen training/development diagnostics, without optimization or test access."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import torch

from .cli import _fixed_exposure_return, _load_policy, verified_partition
from .corpus_queue import atomic_json
from .environment import ReplayEnvironment
from .scaler import FeatureScaler
from .trajectory import TrajectoryStore


def fill_category(action, previous_action, previous_filled):
    if action != previous_action:
        return 'changed_request'
    return 'repeated_after_fulfilled' if previous_filled else 'repeated_after_unfilled'


@torch.no_grad()
def trace_policy(t, model, config, scaler):
    env = ReplayEnvironment(t, config)
    obs, hidden, previous_action, previous_filled = env.reset(), None, None, False
    rewards, targets = [], []
    counts = {k: 0 for k in ('changed_request', 'repeated_after_fulfilled', 'repeated_after_unfilled')}
    notionals = dict.fromkeys(counts, 0.)
    while obs is not None:
        action, hidden, _ = model.greedy_action(
            torch.from_numpy(scaler.transform(obs.frame_block)).float(),
            torch.from_numpy(obs.position_state).float(), hidden)
        result = env.step(action)
        category = fill_category(action, previous_action, previous_filled)
        if result.info['traded_usd'] > 0:
            counts[category] += 1
            notionals[category] += result.info['traded_usd']
        previous_action, previous_filled = action, result.info['filled']
        rewards.append(result.reward)
        targets.append(config.exposure_levels[action])
        obs = result.observation
    return dict(return_fraction=math.exp(float(np.asarray(rewards, dtype=np.float32).sum()))-1,
        mean_target=float(np.mean(targets)), max_target=max(targets),
        fills_by_request_type=counts, notional_by_request_type=notionals,
        terminal_cash_usd=env.cash,
        terminal_inventory_value_usd=result.info['terminal_inventory_value_usd'])


def summarize(rows):
    answer = {}
    for policy in ('initial', 'final', 'fixed25', 'fixed50', 'fixed75', 'fixed100'):
        values = [r[policy]['return_fraction'] if policy in ('initial', 'final') else r[policy] for r in rows]
        answer[policy] = dict(mean_return=float(np.mean(values)), median_return=float(np.median(values)),
            positive_coins=sum(v > 0 for v in values), flat_coins=sum(v == 0 for v in values),
            mean_log_return=float(np.mean(np.log1p(np.maximum(values, -1+1e-12)))))
    return answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('trajectory-store', 'split-manifest', 'training-run', 'output'):
        parser.add_argument('--'+name, required=True)
    a = parser.parse_args()
    out, run = Path(a.output), Path(a.training_run)
    out.mkdir(parents=True, exist_ok=False)
    manifest = json.loads(Path(a.split_manifest).read_text())
    reference = json.loads((run/'development_final.json').read_text())
    paths = dict(checkpoint_sha256=run/'models/final.pt', scaler_sha256=run/'scaler.npz',
                 split_sha256=Path(a.split_manifest))
    hashes = {k: hashlib.sha256(p.read_bytes()).hexdigest() for k,p in paths.items()}
    if any(reference[k] != v for k,v in hashes.items()):
        raise ValueError('frozen artifact mismatch')
    torch.set_num_threads(1)
    scaler = FeatureScaler.load(run/'scaler.npz')
    models = {}
    for label in ('initial','final'):
        models[label], config = _load_policy(run/f'models/{label}.pt', len(scaler.feature_names), torch.device('cpu'))
    store = TrajectoryStore(Path(a.trajectory_store))
    dev_reference = {r['campaign_id']:r['return'] for r in reference['per_campaign']}
    atomic_json(out/'protocol.json', dict(**hashes, partitions=['train','development'],
        no_test_access=True, no_optimizer=True,
        comparisons=['initial','final','fixed25','fixed50','fixed75','fixed100'],
        purpose='Determine training fit, exposure baseline performance, and same-request mechanical turnover. Not a new strategy evaluation or test tuning.'))
    for partition in ('train','development'):
        rows=[]
        for t in verified_partition(store, manifest, partition):
            row=dict(campaign_id=t.campaign_id, mint=t.mint)
            for label,model in models.items():
                row[label]=trace_policy(t, model, config, scaler)
            if partition=='development' and not math.isclose(row['final']['return_fraction'],dev_reference[t.campaign_id],abs_tol=1e-6):
                raise ValueError('diagnostic does not reproduce frozen development return')
            for fraction in (.25,.5,.75,1.):
                row[f'fixed{round(fraction*100)}']=_fixed_exposure_return(t,config,fraction)
            rows.append(row)
            if len(rows)%10==0:
                print(json.dumps(dict(partition=partition,processed=len(rows))),flush=True)
        atomic_json(out/f'{partition}.json',dict(partition=partition,per_campaign=rows,summary=summarize(rows)))
        print(json.dumps(dict(partition=partition,complete=len(rows),summary=summarize(rows))),flush=True)
    store.close()


if __name__=='__main__':
    main()
