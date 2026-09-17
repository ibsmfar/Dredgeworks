"""Read-only frozen-policy development diagnostics; no training or test access."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import torch

from .cli import _load_policy, verified_partition
from .corpus_queue import atomic_json
from .environment import ReplayEnvironment
from .scaler import FeatureScaler
from .trajectory import TrajectoryStore


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ('trajectory-store', 'split-manifest', 'checkpoint', 'scaler',
                 'evaluation-report', 'output'):
        p.add_argument('--' + flag, required=True)
    a = p.parse_args()
    out = Path(a.output)
    if out.exists():
        raise ValueError('trace output already exists')
    reference = json.loads(Path(a.evaluation_report).read_text())
    if reference['partition'] != 'development':
        raise ValueError('this diagnostic is development-only')
    for key, path in (('checkpoint_sha256', a.checkpoint), ('scaler_sha256', a.scaler),
                      ('split_sha256', a.split_manifest)):
        if reference[key] != hashlib.sha256(Path(path).read_bytes()).hexdigest():
            raise ValueError('frozen artifact mismatch: ' + key)
    torch.set_num_threads(1)
    scaler = FeatureScaler.load(Path(a.scaler))
    model, config = _load_policy(Path(a.checkpoint), len(scaler.feature_names), torch.device('cpu'))
    if json.loads(json.dumps(vars(config))) != reference['execution_assumptions']:
        raise ValueError('trace must match the evaluated execution assumptions')
    trajectories = verified_partition(TrajectoryStore(Path(a.trajectory_store)),
        json.loads(Path(a.split_manifest).read_text()), 'development')
    expected = {r['campaign_id']: r for r in reference['per_campaign']}
    if set(expected) != {t.campaign_id for t in trajectories}:
        raise ValueError('development membership mismatch')
    rows = []
    with torch.no_grad():
        for t in trajectories:
            env = ReplayEnvironment(t, config)
            obs, hidden, rewards, trades = env.reset(), None, [], []
            while obs is not None:
                frame = torch.from_numpy(scaler.transform(obs.frame_block)).float()
                position = torch.from_numpy(obs.position_state).float()
                action, hidden, _ = model.greedy_action(frame, position, hidden)
                cash, tokens = env.cash, env.tokens
                result = env.step(action)
                rewards.append(result.reward)
                if result.info['traded_usd'] > 0:
                    timestamp = result.info['fill_timestamp_ms']
                    index = int(np.searchsorted(t.timestamps_ms, timestamp))
                    trades.append(dict(decision_ms=obs.timestamp_ms, fill_ms=timestamp,
                        side='buy' if env.tokens > tokens else 'sell',
                        target=config.exposure_levels[action],
                        reference_price_usd=float(t.mark_prices_usd[index]),
                        traded_notional_usd=result.info['traded_usd'],
                        cash_before=cash, cash_after=env.cash,
                        tokens_before=tokens, tokens_after=env.tokens))
                obs = result.observation
            actual_return = math.exp(float(np.asarray(rewards, dtype=np.float32).sum())) - 1
            if not math.isclose(actual_return, expected[t.campaign_id]['return'], abs_tol=1e-6):
                raise ValueError('trace fails to reproduce evaluation: ' + t.campaign_id)
            rows.append(dict(campaign_id=t.campaign_id, mint=t.mint,
                return_fraction=actual_return, trade_count=len(trades),
                buy_count=sum(x['side']=='buy' for x in trades),
                sell_count=sum(x['side']=='sell' for x in trades),
                terminal_cash_usd=env.cash,
                terminal_inventory_value_usd=result.info['terminal_inventory_value_usd'],
                trades=trades))
    atomic_json(out, dict(partition='development', checkpoint_sha256=reference['checkpoint_sha256'],
        reference_report_sha256=hashlib.sha256(Path(a.evaluation_report).read_bytes()).hexdigest(),
        note='Paper fills, not live executions. Exact frozen evaluation reproduced; no optimizer calls.',
        per_campaign=rows))
    print(json.dumps(dict(campaigns=len(rows), trades=sum(r['trade_count'] for r in rows), output=str(out))))


if __name__ == '__main__':
    main()
