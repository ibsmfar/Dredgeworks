"""Fixed simple causal signal comparators on TRAIN only; no strategy selection."""
import hashlib
import json
from pathlib import Path
import numpy as np
from .cli import _load_policy, verified_partition
from .config import EnvironmentConfig, OBSERVED_EXECUTION
from .corpus_queue import atomic_json
from .counterfactual import rollout_action_policy
from .trajectory import TrajectoryStore


def main():
    repo=Path(__file__).resolve().parent.parent
    out=repo/'data/rl_diagnostics/real_training_signals_v1'
    out.mkdir(parents=True,exist_ok=False)
    cfg=EnvironmentConfig(execution_model=OBSERVED_EXECUTION,pool_fee_fraction=.003,
        slippage_fraction=.005,network_fee_usd_per_swap=.001)
    manifest_path=repo/'data/rl_coin_agent_v6/split_cohort_v1.json'
    spec=dict(momentum_30s_half='w30_price_return',flow_30s_half='w30_net_flow_fraction')
    atomic_json(out/'protocol.json',dict(partition='train',policy_features=spec,
        rule='Request50% if current named feature positive, otherwise0%; first decision29seconds, every30s. No tuning.',
        purpose='Cheap causal comparators to diagnose learner performance, not an out-of-sample edge claim or live rule change.',
        split_sha256=hashlib.sha256(manifest_path.read_bytes()).hexdigest(),model_training=False))
    store=TrajectoryStore(repo/'data/rl_coin_agent_v6/frozen_cohort_v1')
    rows=[]
    try:
        for t in verified_partition(store,json.loads(manifest_path.read_text()),'train'):
            r=dict(campaign_id=t.campaign_id,mint=t.mint)
            for name,column in spec.items():
                index=t.feature_names.index(column)
                ep=rollout_action_policy(t,cfg,variant='diagnostic-'+name,
                    choose_action=lambda i,p,index=index:2 if t.features[29+i*30,index]>0 else 0)
                log_return=float(ep.rewards.astype(np.float64).sum())
                r[name]=dict(log_return=log_return,return_fraction=float(np.expm1(log_return)),
                    mean_target=float(np.asarray(cfg.exposure_levels)[ep.actions].mean()))
            rows.append(r)
        summary={}
        for name in spec:
            x=np.asarray([r[name]['return_fraction'] for r in rows])
            summary[name]=dict(mean_return=float(x.mean()),median_return=float(np.median(x)),
                mean_log_return=float(np.mean([r[name]['log_return'] for r in rows])),
                positive_coins=int((x>0).sum()),mean_target=float(np.mean([r[name]['mean_target'] for r in rows])))
        atomic_json(out/'RESULTS.json',dict(partition='train',per_campaign=rows,summary=summary))
        print(json.dumps(dict(coins=len(rows),summary=summary)),flush=True)
    finally:
        store.close()


if __name__=='__main__': main()
