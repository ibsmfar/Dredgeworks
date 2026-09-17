"""Bounded synthetic pullback/reversal diagnostic, isolated from real trading."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np
import torch

from .config import AgentConfig, EnvironmentConfig, OBSERVED_CLEAN_SCHEMA, OBSERVED_EXECUTION
from .controlled_learning import price_features
from .corpus_queue import atomic_json
from .counterfactual import generate_counterfactuals, rollout_action_policy
from .replay import PersistentReplayBuffer
from .scaler import FeatureScaler
from .synthetic import synthetic_trajectory
from .trainer import Trainer, rollout_episode
from .trajectory import TrajectoryStore


def features_from_history(prices, buys, sells):
    names, features = price_features(prices)
    for window in (5, 15, 30, 60, 120, 300):
        def rolling(values):
            c = np.r_[0., np.cumsum(values)]
            ends = np.arange(1, len(values) + 1)
            return c[ends] - c[np.maximum(0, ends - window)]
        b, s = rolling(buys), rolling(sells)
        for suffix, values in dict(log_buy_usd=np.log1p(b), log_sell_usd=np.log1p(s),
            log_total_usd=np.log1p(b+s), net_flow_fraction=(b-s)/(b+s), buy_share=b/(b+s)).items():
            features[:, names.index(f'w{window}_{suffix}')] = values
    return names, features


def make_pairs(partition, seed, pairs):
    rng = np.random.default_rng(seed)
    paths, metadata = [], {}
    for pair in range(pairs):
        seconds = 480
        turn = int(rng.integers(100, 171))
        recovery = turn + int(rng.integers(65, 111))
        initial = rng.uniform(.00015, .0006)
        up, down = rng.uniform(.0025, .004), rng.uniform(.0025, .004)
        noise = rng.normal(0, .0005, seconds)
        total_flow = rng.uniform(100, 300, seconds)
        flow_noise = rng.normal(0, .03, seconds)
        for kind in ('pullback', 'reversal'):
            # Generative assumption: present participation persists in pullbacks
            # and weakens at reversal onset. This is an intentionally informative
            # contemporaneous cue, not evidence such a cue exists in real coins.
            drift = np.full(seconds, up)
            drift[turn:] = -down
            if kind == 'pullback':
                drift[recovery:] = up
            changes = drift + noise
            changes[0] = 0
            prices = initial * np.exp(np.cumsum(changes))
            share = np.full(seconds, .68)
            if kind == 'reversal':
                share[turn:] = .32
            share += flow_noise
            buys, sells = total_flow * share, total_flow * (1-share)
            # IDs do not disclose kind and are never network inputs.
            index = pair * 2 + int(kind == 'reversal')
            t = synthetic_trajectory(f'synthetic-reversal-{partition}-{index}', seconds=seconds)
            t.feature_schema_version = OBSERVED_CLEAN_SCHEMA
            t.feature_names, t.features = features_from_history(prices, buys, sells)
            t.mark_prices_usd = prices.copy()
            t.buy_prices_usd = prices.copy()
            t.sell_prices_usd = prices.copy()
            t.quote_reserves_usd[:] = 100000.
            t.token_reserves = 100000. / prices
            t.virtual_quote_reserves_usd = None
            t.activation['market_cap_usd'] = float(initial * 1e9)
            t.activation['liquidity_usd'] = 100000.
            t.validate()
            paths.append(t)
            metadata[t.campaign_id] = dict(pair=pair, kind=kind, turn=turn, recovery=recovery)
    return paths, metadata


def causal_reference_actions(t):
    column = t.feature_names.index('w30_net_flow_fraction')
    return [4 if t.features[i, column] > 0 else 0 for i in range(29, len(t.features)-1, 30)]


def pass_score(s):
    return bool(s['reference_mean_log_return'] > 0 and s['reference_capture'] >= .5
        and s['pre_turn_exposure'] >= .5 and s['recovery_exposure'] >= .5
        and s['late_reversal_exposure'] <= .25
        and s['pullback_mean_log_return'] > 0 and s['reversal_mean_log_return'] > 0)


def evaluate(paths, metadata, trainer, scaler):
    rows = []
    for t in paths:
        diag = {}
        ep = rollout_episode(t, trainer.online, trainer.environment_config, epsilon=0,
            policy_version='synthetic-reversal-eval', device=trainer.device,
            rng=random.Random(0), scaler=scaler, diagnostics=diag)
        times = 29 + np.arange(len(ep.actions))*30
        targets = np.asarray(trainer.environment_config.exposure_levels)[ep.actions]
        m = metadata[t.campaign_id]
        def exposure(start, end):
            selected = targets[(times >= start) & (times < end)]
            if not len(selected):
                raise ValueError('empty scoring region')
            return float(selected.mean())
        reference_actions = causal_reference_actions(t)
        reference = rollout_action_policy(t, trainer.environment_config, variant='reference-eval-only',
            choose_action=lambda i, prev: reference_actions[i])
        row = dict(campaign_id=t.campaign_id, **m, **diag,
            log_return=float(ep.rewards.astype(np.float64).sum()),
            reference_log_return=float(reference.rewards.astype(np.float64).sum()),
            pre_turn_exposure=exposure(29, m['turn']),
            matched_decline_exposure=exposure(m['turn']+30, m['recovery']),
            late_reversal_exposure=exposure(m['turn']+60, 480),
            recovery_exposure=exposure(m['recovery']+30, 480),
            decision_seconds=times.tolist(), actions=ep.actions.tolist(),
            targets=targets.tolist(), rewards=ep.rewards.tolist())
        row['return_fraction'] = math.expm1(row['log_return'])
        row['fixed_log_returns'] = []
        for action in range(5):
            base = rollout_action_policy(t, trainer.environment_config, variant=f'fixed-eval-{action}',
                choose_action=lambda i, prev, action=action: action)
            row['fixed_log_returns'].append(float(base.rewards.astype(np.float64).sum()))
        rows.append(row)
    pb = [r for r in rows if r['kind']=='pullback']
    rv = [r for r in rows if r['kind']=='reversal']
    avg = lambda records, key: float(np.mean([r[key] for r in records]))
    summary = dict(mean_log_return=avg(rows,'log_return'), mean_return=avg(rows,'return_fraction'),
        reference_mean_log_return=avg(rows,'reference_log_return'),
        pre_turn_exposure=avg(rows,'pre_turn_exposure'), recovery_exposure=avg(pb,'recovery_exposure'),
        late_reversal_exposure=avg(rv,'late_reversal_exposure'),
        pullback_mean_log_return=avg(pb,'log_return'), reversal_mean_log_return=avg(rv,'log_return'),
        pullback_mean_return=avg(pb,'return_fraction'), reversal_mean_return=avg(rv,'return_fraction'),
        matched_decline_exposure_difference=avg(pb,'matched_decline_exposure')-avg(rv,'matched_decline_exposure'))
    summary['reference_capture'] = summary['mean_log_return']/summary['reference_mean_log_return']
    summary['passed'] = pass_score(summary)
    return dict(summary=summary, per_campaign=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--name', default='pullback_reversal_v1')
    args = parser.parse_args()
    if not args.name.replace('_','').isalnum():
        raise ValueError('invalid sandbox name')
    repo = Path(__file__).resolve().parent.parent
    out = repo/'data/rl_diagnostics'/args.name
    out.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(4)
    env = EnvironmentConfig(execution_model=OBSERVED_EXECUTION,
        network_fee_usd_per_swap=.001, pool_fee_fraction=.003, slippage_fraction=.005)
    configs = [AgentConfig(batch_size=8, importance_beta=1., random_seed=s) for s in (7,19)]
    protected = repo/'data/rl_coin_agent_v6/training/cohort_seed7/models/final.pt'
    digest = hashlib.sha256(protected.read_bytes()).hexdigest()
    protocol = dict(purpose='Synthetic dynamic control only, not real trading evidence',
        seeds=[7,19], steps_per_seed=2400, train_pairs=8, heldout_pairs=4, seconds=480,
        generator_seeds=dict(train=503,heldout=607), env=asdict(env), agents=[asdict(c) for c in configs],
        protected_checkpoint_sha256=digest,
        source_sha256={name:hashlib.sha256((repo/'rl_trader'/name).read_bytes()).hexdigest()
            for name in ('reversal_learning.py','controlled_learning.py','trainer.py','model.py','observed_environment.py','replay.py')},
        cue_assumption='Present buying share stays near68% in temporary pullbacks and drops to32% at sustained reversal onset. Prices of a matched pair remain identical until recovery begins. This intentionally informative synthetic cue is not a finding about real markets.',
        pass_criteria='Both seeds on train and heldout at final2400: >=50% reference mean log return; >=50% pre-turn and recovery exposure; <=25% reversal exposure after60s; positive mean log return in EACH subtype. Holding a pullback is not mandatory; profitable exit/re-entry is allowed.',
        reference='Evaluation only: full exposure if currently observed trailing30s net flow positive, otherwise flat. Same costs/fills. No future turn/recovery times in policy inputs. Metadata only for scoring.',
        schedule='Counterfactual8 per TRAIN path plus epsilon1/.7/.4/.1 rollouts at0/600/1200/1800. Train eval0/600/1200/1800/2400; heldout only final. Unchanged target interval2000, exercised once plus400 furtherupdates.',
        exclusions='No real data access except protected model hash, no live deploy, no reward shaping, no synthetic admission into real stores, no early-stop selection or budget extension. Toy features do not validate actual collectors. Balanced pairs do not test real runner rarity.')
    atomic_json(out/'protocol.json',protocol)
    start=time.time()
    def status(**fields):
        v=dict(pid=os.getpid(),updated_at_unix=time.time(),elapsed_seconds=time.time()-start,**fields)
        atomic_json(out/'status.json',v)
        print(json.dumps(v),flush=True)
    paths, metadata=make_pairs('train',503,8)
    store=TrajectoryStore(out/'synthetic_trajectories')
    for t in paths: store.put(t)
    atomic_json(out/'train_metadata.json',metadata)
    scaler=FeatureScaler.fit(paths)
    scaler.save(out/'scaler.npz')
    results=[]
    try:
        for config in configs:
            run=out/f'seed{config.random_seed}'
            replay=PersistentReplayBuffer(run/'replay')
            trainer=Trainer(len(scaler.feature_names),env,config,replay,run,device='cpu',scaler=scaler)
            trainer.save_checkpoint(run/'initial.pt',{})
            for t in paths: replay.add_many(generate_counterfactuals(t,env))
            first=evaluate(paths,metadata,trainer,scaler)
            atomic_json(run/'train_0000.json',first)
            status(state='training',seed=config.random_seed,step=0,summary=first['summary'])
            for epsilon in (1.,.7,.4,.1):
                trainer.collect_rollouts(paths,epsilon)
                for _ in range(600):
                    metrics=trainer.train_step()
                    if trainer.step_count%50==0:
                        status(state='training',seed=config.random_seed,step=trainer.step_count,metrics=metrics)
                    if trainer.step_count==2000:
                        equal=all(torch.equal(trainer.online.state_dict()[k],trainer.target.state_dict()[k]) for k in trainer.online.state_dict())
                        if not equal: raise RuntimeError('target refresh failed')
                        atomic_json(run/'target_refresh_2000.json',dict(step=2000,online_equals_target=equal))
                report=evaluate(paths,metadata,trainer,scaler)
                atomic_json(run/f'train_{trainer.step_count:04d}.json',report)
                status(state='training',seed=config.random_seed,step=trainer.step_count,summary=report['summary'])
            trainer.save_checkpoint(run/'final.pt',report['summary'])
            heldout, heldmeta=make_pairs('heldout',607,4)
            for t in heldout: store.put(t)
            test=evaluate(heldout,heldmeta,trainer,scaler)
            atomic_json(run/'heldout_final.json',test)
            result=dict(seed=config.random_seed,initial=first['summary'],train=report['summary'],heldout=test['summary'],
                passed=report['summary']['passed'] and test['summary']['passed'])
            results.append(result)
            replay.close()
            status(state='seed_complete',**result)
        unchanged=hashlib.sha256(protected.read_bytes()).hexdigest()==digest
        if not unchanged: raise RuntimeError('protected real model changed externally')
        atomic_json(out/'RESULTS.json',dict(passed=all(r['passed'] for r in results),seeds=results,
            protected_checkpoint_unchanged=unchanged,elapsed_seconds=time.time()-start))
        status(state='complete',passed=all(r['passed'] for r in results))
    except Exception as error:
        status(state='failed',error=repr(error))
        raise
    finally:
        store.close()


if __name__=='__main__': main()
