"""Frozen final DEV traces for all four E01 runs; no optimizer or new population."""
import json
import math
from pathlib import Path
import random
import numpy as np
import torch
from .cli import _load_policy,verified_partition
from .corpus_queue import atomic_json
from .frozen_action_trace import traced_rollout
from .fresh_validation_prepare import digest
from .scaler import FeatureScaler
from .trajectory import TrajectoryStore


def main():
    torch.set_num_threads(1)
    repo=Path(__file__).resolve().parent.parent
    root=repo/'data/rl_diagnostics/entry_sampling_v1'
    assert (root/'final_comparison/REPORT.json').exists()
    out=root/'final_trade_audit'
    out.mkdir(exist_ok=False)
    split_path=repo/'data/rl_coin_agent_v6/split_cohort_v1.json'
    split=json.loads(split_path.read_text())
    atomic_json(out/'protocol.json',dict(partition='reused_development',optimizer=False,
        runs=['uniform_seed7','entry20_seed7','uniform_seed17','entry20_seed17'],
        split_sha256=digest(split_path),source_sha256=digest(Path(__file__))))
    store=TrajectoryStore(repo/'data/rl_coin_agent_v6/frozen_cohort_v1')
    report={}
    try:
        trajectories=verified_partition(store,split,'development')
        for seed in (7,17):
            for arm in ('uniform','entry20'):
                name=f'{arm}_seed{seed}'
                run=root/name
                target=out/name
                target.mkdir()
                expected={r['campaign_id']:r for r in json.loads((run/'development.json').read_text())['rows']}
                hashes={p:digest(run/p) for p in ('models/final.pt','scaler.npz')}
                scaler=FeatureScaler.load(run/'scaler.npz')
                model,cfg=_load_policy(run/'models/final.pt',len(scaler.feature_names),torch.device('cpu'))
                rows=[]
                for t in trajectories:
                    diag={}
                    e,events=traced_rollout(t,model,cfg,epsilon=0.,policy_version='audit',
                        device=torch.device('cpu'),rng=random.Random(0),scaler=scaler,diagnostics=diag)
                    old=expected[t.campaign_id]
                    assert math.isclose(diag['final_equity_usd'],old['final_equity_usd'],abs_tol=1e-7)
                    assert diag['paper_trade_count']==old['paper_trade_count']
                    buys=[r for r in events if r['traded_usd']>0 and r['token_change']>0]
                    flat_entries=[r for r in buys if r['actual_exposure_before']<=1e-8]
                    requested=np.array(cfg.exposure_levels)[e.actions]
                    rows.append(dict(campaign_id=t.campaign_id,mint=t.mint,
                        return_=old['return_'],mean_requested_exposure=float(requested.mean()),
                        mean_actual_exposure=float(e.position_states[:,1].mean()),
                        nonzero_decision_fraction=float(np.mean(e.position_states[:,1]>1e-8)),
                        flat_entries=len(flat_entries),reentries=max(0,len(flat_entries)-1),
                        first_buy_delay_seconds=(buys[0]['fill_timestamp_ms']-int(t.timestamps_ms[0]))/1000 if buys else None,
                        first_buy_notional=buys[0]['traded_usd'] if buys else None))
                    atomic_json(target/f'{t.campaign_id}.json',dict(events=events,summary=rows[-1]))
                assert all(digest(run/p)==h for p,h in hashes.items())
                report[name]=dict(coins=len(rows),model_scaler_hashes=hashes,
                    mean_coin_exposure=float(np.mean([r['mean_actual_exposure'] for r in rows])),
                    mean_requested_exposure=float(np.mean([r['mean_requested_exposure'] for r in rows])),
                    coins_traded=sum(r['first_buy_delay_seconds'] is not None for r in rows),
                    reentries=sum(r['reentries'] for r in rows),per_coin=rows)
                print(name,{k:v for k,v in report[name].items() if k not in ('per_coin','model_scaler_hashes')},flush=True)
        atomic_json(out/'REPORT.json',report)
    finally: store.close()


if __name__=='__main__': main()
