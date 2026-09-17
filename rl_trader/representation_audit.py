"""Read-only TRAIN feature scaling and full-vs-burn-in policy context audit."""
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import time

import numpy as np
import torch

from .cli import _load_policy, verified_partition
from .corpus_queue import atomic_json
from .environment import ReplayEnvironment
from .scaler import FeatureScaler
from .trajectory import TrajectoryStore


@torch.no_grad()
def main():
    repo = Path(__file__).resolve().parent.parent
    run = repo/'data/rl_coin_agent_v6/training/cohort_seed7'
    out = repo/'data/rl_diagnostics/real_representation_v1'
    out.mkdir(parents=True, exist_ok=False)
    split = repo/'data/rl_coin_agent_v6/split_cohort_v1.json'
    protected = dict(checkpoint=run/'models/final.pt', scaler=run/'scaler.npz', split=split)
    hashes = {k: hashlib.sha256(p.read_bytes()).hexdigest() for k,p in protected.items()}
    atomic_json(out/'protocol.json', dict(partition='train', optimizer=False, hashes=hashes,
        context_check='Every twentieth decision after decision20, same current position; compare full market memory with last four burn-in blocks plus current block.',
        scaling_check='All TRAIN frames; per-feature zero/constant/clipping rates. No new normalizer fitting.',
        limitation='Context agreement does not establish that memory captures useful information or that features have predictive value.'))
    torch.set_num_threads(1)
    scaler = FeatureScaler.load(protected['scaler'])
    model, config = _load_policy(protected['checkpoint'], len(scaler.feature_names), torch.device('cpu'))
    count = np.zeros(len(scaler.feature_names), dtype=np.int64)
    clipped = count.copy()
    zeros = count.copy()
    minimum = np.full(len(count), np.inf)
    maximum = np.full(len(count), -np.inf)
    rows = []
    started = time.time()
    store = TrajectoryStore(repo/'data/rl_coin_agent_v6/frozen_cohort_v1')
    try:
        for t in verified_partition(store, json.loads(split.read_text()), 'train'):
            count += len(t.features)
            normalized = (t.features-scaler.median)/scaler.scale
            clipped += (np.abs(normalized)>scaler.clip).sum(axis=0)
            zeros += (t.features==0).sum(axis=0)
            minimum = np.minimum(minimum, t.features.min(axis=0))
            maximum = np.maximum(maximum, t.features.max(axis=0))
            env = ReplayEnvironment(t, config)
            obs, hidden, index = env.reset(), None, 0
            frames, positions = deque(maxlen=5), deque(maxlen=5)
            while obs is not None:
                frame = torch.from_numpy(scaler.transform(obs.frame_block)).float()
                position = torch.from_numpy(obs.position_state).float()
                frames.append(frame)
                positions.append(position)
                action, hidden, q = model.greedy_action(frame, position, hidden)
                if index >= 20 and index % 20 == 0:
                    short, _ = model(torch.stack(list(frames))[None], torch.stack(list(positions))[None])
                    short_q = short[0,-1].mean(-1)
                    full_q = q.mean(-1)
                    short_action = int(short_q.argmax())
                    rows.append(dict(campaign_id=t.campaign_id, decision=index, full_action=action,
                        short_action=short_action, action_changed=action!=short_action,
                        mean_abs_q_difference=float((short_q-full_q).abs().mean()),
                        max_abs_q_difference=float((short_q-full_q).abs().max())))
                obs = env.step(action).observation
                index += 1
            if len(rows) % 100 < 10:
                print(json.dumps(dict(campaign=t.campaign_id, context_samples=len(rows), elapsed_seconds=time.time()-started)), flush=True)
        features = [dict(name=name, frames=int(count[i]), zero_fraction=float(zeros[i]/count[i]),
            clipped_fraction=float(clipped[i]/count[i]), constant=bool(minimum[i]==maximum[i]),
            minimum=float(minimum[i]), maximum=float(maximum[i]),
            scaler_median=float(scaler.median[i]), scaler_scale=float(scaler.scale[i])) for i,name in enumerate(scaler.feature_names)]
        summary = dict(context_samples=len(rows), changed_actions=sum(r['action_changed'] for r in rows),
            mean_abs_q_difference=float(np.mean([r['mean_abs_q_difference'] for r in rows])),
            maximum_abs_q_difference=max(r['max_abs_q_difference'] for r in rows),
            constant_features=[r['name'] for r in features if r['constant']],
            clipping_over_one_percent=[r for r in features if r['clipped_fraction']>.01])
        assert all(hashlib.sha256(p.read_bytes()).hexdigest()==hashes[k] for k,p in protected.items())
        atomic_json(out/'RESULTS.json', dict(summary=summary, features=features, context_rows=rows, hashes_unchanged=True))
        atomic_json(out/'status.json', dict(state='complete', pid=os.getpid(), elapsed_seconds=time.time()-started))
        print(json.dumps(summary), flush=True)
    finally:
        store.close()


if __name__ == '__main__':
    main()
