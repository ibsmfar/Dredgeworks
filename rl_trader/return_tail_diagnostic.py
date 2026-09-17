"""Numerical TRAIN-only diagnostic, isolated from all running training code."""
import hashlib
import json
import time
from pathlib import Path
import numpy as np
from .cli import verified_partition
from .scaler import FeatureScaler
from .trajectory import TrajectoryStore


def soft_tail(z, clip=20.):
    z = np.asarray(z, dtype=np.float64)
    if not np.all(np.isfinite(z)):
        raise ValueError('Nonfinite inputs must not be silently filled')
    return np.where(np.abs(z) <= clip, z,
                    np.sign(z)*(clip+np.log1p(np.maximum(np.abs(z)-clip, 0.))))


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    start = time.monotonic()
    root = Path(__file__).resolve().parent.parent
    out = root/'data/rl_diagnostics/continuous_improvement_v1/d02_return_tail'
    out.mkdir(exist_ok=False)
    scaler_path = root/'data/rl_diagnostics/entry_sampling_v1/uniform_seed7/scaler.npz'
    split_path = root/'data/rl_coin_agent_v6/split_cohort_v1.json'
    manifest = json.loads(split_path.read_text())
    store = TrajectoryStore(root/'data/rl_coin_agent_v6/frozen_cohort_v1')
    try:
        trajectories = verified_partition(store, manifest, 'train')
        identities = {t.campaign_id: store.connection.execute(
            'select sha256 from trajectories where campaign_id=?', (t.campaign_id,)
        ).fetchone()[0] for t in trajectories}
        with (out/'protocol.json').open('x') as f:
            json.dump(dict(partition='train', optimizer=False, scaler=digest(scaler_path),
                           split=digest(split_path), trajectories=identities,
                           source=digest(Path(__file__))), f, indent=2, sort_keys=True)
        scaler = FeatureScaler.load(scaler_path)
        i = scaler.feature_names.index('return_1s')
        center = np.linspace(-20,20,1001)
        assert np.array_equal(center,soft_tail(center))
        grid = np.array([-1e9,-1000,-21,-20,-1,0,1,20,21,1000,1e9])
        assert np.all(np.diff(soft_tail(grid))>0)
        assert np.array_equal(soft_tail(grid),-soft_tail(-grid))
        examples = np.array([-.99,-.5,-.05,0,.05,.5,3.])
        z = (examples-scaler.median[i])/scaler.scale[i]
        assert soft_tail(z)[4] < soft_tail(z)[5]
        rows=[]
        for t in trajectories:
            normalized = (t.features[:,i].astype(np.float64)-scaler.median[i])/scaler.scale[i]
            transformed = soft_tail(normalized)
            assert np.all(np.isfinite(transformed.astype(np.float32)))
            sample = normalized[::max(1,len(normalized)//100)]
            assert np.array_equal(soft_tail(sample),np.array([soft_tail(x).item() for x in sample]))
            rows.append(dict(campaign_id=t.campaign_id, frames=len(normalized),
                             affected=int(np.count_nonzero(np.abs(normalized)>scaler.clip)),
                             raw_min=float(t.features[:,i].min()),raw_max=float(t.features[:,i].max()),
                             normalized_abs_max=float(np.abs(normalized).max()),
                             transformed_abs_max=float(np.abs(transformed).max())))
        result=dict(campaigns=len(rows), frames=sum(r['frames'] for r in rows),
                    affected_frames=sum(r['affected'] for r in rows),
                    examples=[dict(raw=float(x), old=float(np.clip(v,-20,20)),new=float(soft_tail(v)))
                              for x,v in zip(examples,z)],
                    maximum_transformed_magnitude=max(r['transformed_abs_max'] for r in rows),
                    elapsed_seconds=time.monotonic()-start, assertions_passed=True,
                    limitation='Numerical information preservation only; no predictive or trading evidence. Production scaler unchanged.',
                    per_campaign=rows)
        with (out/'RESULTS.json').open('x') as f:
            json.dump(result,f,indent=2,sort_keys=True)
        print(json.dumps({k:v for k,v in result.items() if k!='per_campaign'},indent=2))
    finally:
        store.close()


if __name__=='__main__':
    main()
