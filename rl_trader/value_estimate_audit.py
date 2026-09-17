"""Training-only first-decision value calibration; frozen checkpoints."""
import hashlib
import json
from pathlib import Path
import numpy as np
import torch
from .cli import _load_policy, verified_partition
from .corpus_queue import atomic_json
from .environment import ReplayEnvironment
from .scaler import FeatureScaler
from .trajectory import TrajectoryStore


def main():
    repo=Path(__file__).resolve().parent.parent
    run=repo/'data/rl_coin_agent_v6/training/cohort_seed7'
    out=repo/'data/rl_diagnostics/real_value_estimates_v1'
    out.mkdir(parents=True,exist_ok=False)
    curve=json.loads((repo/'data/rl_diagnostics/real_training_curve_v1/RESULTS.json').read_text())
    final=json.loads((run/'learning_audit_v1/train.json').read_text())
    realized={r['campaign_id']:{name:r[name]['return_fraction'] for name in ('step1000','step2000','step3000')}
        for r in curve['per_campaign']}
    for r in final['per_campaign']: realized[r['campaign_id']]['step4000']=r['final']['return_fraction']
    checkpoints={f'step{(i+1)*1000}':run/f'models/cycle-{i:04d}.pt' for i in range(4)}
    hashes={k:hashlib.sha256(p.read_bytes()).hexdigest() for k,p in checkpoints.items()}
    atomic_json(out/'protocol.json',dict(partition='train',hashes=hashes,
        purpose='Compare predicted greedy log-value at first decision against actual frozen-policy remaining log return. Descriptive in-sample calibration, not proof of why errors arose.',
        optimizer=False,deploy=False,first_decision_only=True))
    torch.set_num_threads(1)
    scaler=FeatureScaler.load(run/'scaler.npz')
    models={}
    for k,p in checkpoints.items(): models[k],cfg=_load_policy(p,134,torch.device('cpu'))
    store=TrajectoryStore(repo/'data/rl_coin_agent_v6/frozen_cohort_v1')
    rows=[]
    try:
        manifest=json.loads((repo/'data/rl_coin_agent_v6/split_cohort_v1.json').read_text())
        for t in verified_partition(store,manifest,'train'):
            obs=ReplayEnvironment(t,cfg).reset()
            frames=torch.from_numpy(scaler.transform(obs.frame_block))
            position=torch.from_numpy(obs.position_state)
            row=dict(campaign_id=t.campaign_id,mint=t.mint)
            for k,model in models.items():
                action,_,quantiles=model.greedy_action(frames,position)
                means=quantiles.mean(dim=-1).tolist()
                row[k]=dict(action=action,q_means=means,predicted=means[action],
                    realized=float(np.log1p(max(realized[t.campaign_id][k],-1+1e-12))))
            rows.append(row)
        summary={}
        for k in models:
            p=np.asarray([r[k]['predicted'] for r in rows]); y=np.asarray([r[k]['realized'] for r in rows])
            summary[k]=dict(mean_predicted_log_value=float(p.mean()),mean_realized_log_return=float(y.mean()),
                mean_overestimate=float((p-y).mean()),mae=float(np.abs(p-y).mean()),
                positive_prediction_fraction=float((p>0).mean()),
                positive_prediction_but_losing_coins=int(((p>0)&(y<0)).sum()))
        assert all(hashlib.sha256(checkpoints[k].read_bytes()).hexdigest()==v for k,v in hashes.items())
        atomic_json(out/'RESULTS.json',dict(partition='train',per_campaign=rows,summary=summary,hashes_unchanged=True))
        print(json.dumps(summary),flush=True)
    finally: store.close()


if __name__=='__main__': main()
