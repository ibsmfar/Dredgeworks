"""Frozen TRAIN-only re-entry calibration and input saturation, no optimizer."""
import copy
import json
import sys
from pathlib import Path
import numpy as np
import torch
from .cli import _load_policy,verified_partition
from .environment import ReplayEnvironment
from .scaler import FeatureScaler
from .trajectory import TrajectoryStore
from .corpus_queue import atomic_json
from .fresh_validation_prepare import digest

ROOT=Path(__file__).resolve().parent.parent
OUT=ROOT/'data/rl_diagnostics/train_reentry_audit_v1'


def main():
    if '--summarize-existing' in sys.argv:
        protocol=json.loads((OUT/'protocol.json').read_text())
        records=[json.loads(p.read_text()) for p in OUT.glob('*.json') if p.name not in {'protocol.json','RESULTS.json'}]
        assert len(records)==119 and len({r['rows'][0]['mint'] for r in records})==119
        return finish([x for r in records for x in r['rows'] if x['flat_before']],119,protocol['hashes'])
    OUT.mkdir(exist_ok=False)
    run=ROOT/'data/rl_diagnostics/real_one_step_comparison_v1/training'
    checkpoint=run/'models/final.pt'; scalerpath=run/'scaler.npz'
    hashes={str(p):digest(p) for p in [checkpoint,scalerpath]}
    scaler=FeatureScaler.load(scalerpath)
    torch.set_num_threads(1)
    model,config=_load_policy(checkpoint,len(scaler.feature_names),torch.device('cpu'))
    target=copy.deepcopy(model)
    target.load_state_dict(torch.load(checkpoint,map_location='cpu',weights_only=False)['target'])
    target.eval()
    store=TrajectoryStore(ROOT/'data/rl_coin_agent_v6/frozen_cohort_v1')
    manifest=json.loads((ROOT/'data/rl_coin_agent_v6/split_cohort_v1.json').read_text())
    atomic_json(OUT/'protocol.json',dict(partition='train',hashes=hashes,optimizer=False,
        weakening='negative trailing60second price return, measured before the decision',
        limitation='On-policy frozen-state Bellman diagnostic, not reconstruction of the actual historical optimizer targets. Remaining returns are retrospective outcomes.'))
    allrows=[]
    with torch.no_grad():
        for number,t in enumerate(verified_partition(store,manifest,'train')):
            env=ReplayEnvironment(t,config);obs=env.reset(); hidden=thidden=None;rows=[]
            while obs is not None:
                raw=obs.frame_block
                transformed=scaler.transform(raw)
                frame=torch.from_numpy(transformed).float();position=torch.from_numpy(obs.position_state).float()
                action,hidden,q=model.greedy_action(frame,position,hidden)
                _,thidden,tq=target.greedy_action(frame,position,thidden)
                index=int(np.searchsorted(t.timestamps_ms,obs.timestamp_ms))
                price=float(t.mark_prices_usd[index]);prev=float(t.mark_prices_usd[max(0,index-60)])
                flat=env.tokens<=1e-12
                scaled=(raw-scaler.median)/scaler.scale
                clipped=np.any(abs(scaled)>=scaler.clip,axis=0)
                r=env.step(action)
                rows.append(dict(mint=t.mint,campaign_id=t.campaign_id,timestamp_ms=obs.timestamp_ms,
                    flat_before=flat,action=action,recent_return60=price/prev-1 if prev>0 else None,
                    q_means=q.mean(-1).tolist(),q_low=q.quantile(.1,dim=-1).tolist(),target_means=tq.mean(-1).tolist(),
                    clipped_features=[name for name,b in zip(scaler.feature_names,clipped) if b],
                    last_raw_features=raw[-1].tolist() if flat and action==4 else None,
                    last_scaled_features=transformed[-1].tolist() if flat and action==4 else None,
                    reward=r.reward,done=r.done,equity_before=r.info['equity_before'],equity_after=r.info['equity_after']))
                obs=r.observation
            remaining=0.
            for i in range(len(rows)-1,-1,-1):
                x=rows[i]; remaining+=x['reward'];x['realized_remaining_log_return']=remaining
                x['bellman_target']=x['reward']+(0 if x['done'] else rows[i+1]['target_means'][rows[i+1]['action']])
                x['predicted_chosen']=x['q_means'][x['action']]
            atomic_json(OUT/f'{t.mint}.json',dict(feature_names=scaler.feature_names,rows=rows))
            allrows.extend(x for x in rows if x['flat_before'])
            if (number+1)%10==0: print(json.dumps(dict(coins=number+1,flat_states=len(allrows))),flush=True)
    finish(allrows,number+1,hashes)


def finish(allrows,coins,hashes):
    groups={}
    for name,predicate in [('flat_to_full',lambda x:x['action']==4),('flat_to_full_weakening',lambda x:x['action']==4 and x['recent_return60'] is not None and x['recent_return60']<0),
                           ('flat_to_partial',lambda x:0<x['action']<4),('stay_flat',lambda x:x['action']==0)]:
        selected=[x for x in allrows if predicate(x)]
        groups[name]=dict(states=len(selected),coins=len({x['mint'] for x in selected}),
            mean_predicted=float(np.mean([x['predicted_chosen'] for x in selected])) if selected else None,
            mean_realized_remaining=float(np.mean([x['realized_remaining_log_return'] for x in selected])) if selected else None,
            mean_bellman_target=float(np.mean([x['bellman_target'] for x in selected])) if selected else None,
            next30s_losses_over50=int(sum(x['reward']<np.log(.5) for x in selected)),
            positive_value_negative_remaining=sum(x['predicted_chosen']>0 and x['realized_remaining_log_return']<0 for x in selected),
            states_with_clipped_inputs=sum(bool(x['clipped_features']) for x in selected))
    assert all(digest(p)==h for p,h in hashes.items())
    atomic_json(OUT/'RESULTS.json',dict(groups=groups,coins=coins,hashes_unchanged=True,
               limitation='State-weighted summaries; correlated decisions, not independent samples. No causal attribution from these associations.'))
    print(json.dumps(groups),flush=True)


if __name__=='__main__':main()
