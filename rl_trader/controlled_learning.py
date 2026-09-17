"""Isolated synthetic learnability check; never evidence of a trading edge."""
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

from .config import AgentConfig, EnvironmentConfig, FeatureConfig, OBSERVED_CLEAN_SCHEMA, OBSERVED_EXECUTION
from .counterfactual import generate_counterfactuals, rollout_action_policy
from .corpus_queue import atomic_json
from .features import feature_names
from .replay import PersistentReplayBuffer
from .scaler import FeatureScaler
from .synthetic import synthetic_trajectory
from .trainer import Trainer, rollout_episode
from .trajectory import TrajectoryStore


def price_features(prices):
    """Only current/past prices; no path identity, direction label or future peak."""
    prices = np.asarray(prices, dtype=np.float64)
    names = feature_names(FeatureConfig(schema_version=OBSERVED_CLEAN_SCHEMA))
    values = np.zeros((len(prices), len(names)), dtype=np.float32)
    def set_column(name, column):
        values[:, names.index(name)] = column
    set_column('log_price_usd', np.log1p(prices))
    set_column('log_market_cap_usd', np.log1p(prices * 1e9))
    set_column('log_liquidity_usd', np.log1p(100000.))
    set_column('return_1s', np.r_[0., prices[1:] / prices[:-1] - 1])
    set_column('return_from_activation', prices / prices[0] - 1)
    set_column('current_to_activation_mcap_ratio', prices / prices[0])
    set_column('drawdown_from_campaign_high', prices / np.maximum.accumulate(prices) - 1)
    set_column('distance_from_campaign_low', prices / np.minimum.accumulate(prices) - 1)
    set_column('log_campaign_age_seconds', np.log1p(np.arange(len(prices))))
    for window in FeatureConfig().rolling_windows_seconds:
        past = prices[np.maximum(0, np.arange(len(prices)) - window)]
        set_column(f'w{window}_price_return', prices / past - 1)
    return names, values


def make_paths(partition, seed):
    rng = np.random.default_rng(seed)
    result = []
    for index in range(8):
        sign = 1 if index % 2 == 0 else -1
        drift = sign * rng.uniform(.0012, .0022)
        increments = drift + rng.normal(0, .00035, 360)
        increments[0] = 0
        prices = rng.uniform(.00015, .0006) * np.exp(np.cumsum(increments))
        t = synthetic_trajectory(f'synthetic-learning-{partition}-{index}', seconds=360)
        t.feature_schema_version = OBSERVED_CLEAN_SCHEMA
        t.feature_names, t.features = price_features(prices)
        t.mark_prices_usd = prices.copy()
        t.buy_prices_usd = prices.copy()
        t.sell_prices_usd = prices.copy()
        t.quote_reserves_usd[:] = 100000.
        t.token_reserves = 100000. / prices
        t.virtual_quote_reserves_usd = None
        t.activation['market_cap_usd'] = float(prices[0] * 1e9)
        t.activation['liquidity_usd'] = 100000.
        t.validate()
        result.append(t)
    return result


def episode_stats(episode, config):
    return dict(log_return=float(episode.rewards.astype(np.float64).sum()),
                mean_target=float(np.asarray(config.exposure_levels)[episode.actions].mean()),
                actions=episode.actions.tolist())


def evaluate(paths, trainer, scaler):
    rows = []
    for t in paths:
        ep = rollout_episode(t, trainer.online, trainer.environment_config, epsilon=0,
            policy_version='synthetic-diagnostic-only', device=trainer.device,
            rng=random.Random(0), scaler=scaler)
        row = dict(campaign_id=t.campaign_id, **episode_stats(ep, trainer.environment_config))
        # These baselines are evaluation only, not replay admissions or labels.
        row['fixed_log_returns'] = []
        for action in range(5):
            baseline = rollout_action_policy(t, trainer.environment_config, variant=f'eval-{action}',
                choose_action=lambda _i, _p, action=action: action)
            row['fixed_log_returns'].append(float(baseline.rewards.astype(np.float64).sum()))
        # In this monotonic toy market, the sign of the already-observed return
        # identifies the persistent regime before the first decision.
        row['rising'] = bool(t.mark_prices_usd[29] > t.mark_prices_usd[0])
        row['reference_log_return'] = row['fixed_log_returns'][4 if row['rising'] else 0]
        row['return_fraction'] = math.expm1(row['log_return'])
        rows.append(row)
    rising, falling = [r for r in rows if r['rising']], [r for r in rows if not r['rising']]
    mean_log = float(np.mean([r['log_return'] for r in rows]))
    reference = float(np.mean([r['reference_log_return'] for r in rows]))
    summary = dict(mean_log_return=mean_log, reference_mean_log_return=reference,
        opportunity_capture=mean_log / reference,
        rising_mean_target=float(np.mean([r['mean_target'] for r in rising])),
        falling_mean_target=float(np.mean([r['mean_target'] for r in falling])),
        falling_mean_return=float(np.mean([r['return_fraction'] for r in falling])),
        mean_return=float(np.mean([r['return_fraction'] for r in rows])))
    summary['passed'] = passes(summary)
    return dict(summary=summary, per_campaign=rows)


def passes(s):
    return bool(s['opportunity_capture'] >= .5 and s['rising_mean_target'] >= .75
        and s['falling_mean_target'] <= .25 and s['falling_mean_return'] >= -.05)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--name', default='predictable_prices_v1')
    args = parser.parse_args()
    if not args.name.replace('_', '').isalnum():
        raise ValueError('sandbox name must contain only letters, numbers and underscores')
    repo = Path(__file__).resolve().parent.parent
    out = repo / 'data/rl_diagnostics' / args.name
    out.mkdir(parents=True, exist_ok=False)  # Refuse to overwrite any prior investigation.
    torch.set_num_threads(4)
    env = EnvironmentConfig(execution_model=OBSERVED_EXECUTION,
        network_fee_usd_per_swap=.001, pool_fee_fraction=.003, slippage_fraction=.005)
    configs = [AgentConfig(batch_size=8, importance_beta=1., random_seed=seed) for seed in (7, 19)]
    protected = repo / 'data/rl_coin_agent_v6/training/cohort_seed7/models/final.pt'
    protected_hash = hashlib.sha256(protected.read_bytes()).hexdigest()
    protocol = dict(purpose='SYNTHETIC BASIC LEARNABILITY ONLY; NOT REAL-MARKET EDGE',
        seeds=[7, 19], updates_per_seed=1000, paths_per_partition=8, seconds_per_path=360,
        generator_seeds=dict(train=301, heldout=401), environment=asdict(env),
        agents=[asdict(c) for c in configs], protected_checkpoint_sha256=protected_hash,
        source_sha256={name: hashlib.sha256((repo/'rl_trader'/name).read_bytes()).hexdigest()
            for name in ('controlled_learning.py','trainer.py','model.py','observed_environment.py','replay.py')},
        pass_criteria='Both seeds must pass on training AND heldout at update 1000: >=50% causal-reference mean log-return; rising mean target >=75%; falling mean target <=25%; falling mean return >=-5%.',
        collection='8 standard counterfactual variants per training path; one exploratory rollout per training path at updates 0/250/500/750, epsilon 1/.7/.4/.1. No heldout replay admission.',
        limitations='Only easy persistent trends, not reversals, rare-event discovery, real flow features or collector correctness. Zero unused features intentional. Same production trainer/network/reward; batch8 and beta1 match real run. Fixed1000-step budget is shorter than real4000; target update interval2000 unchanged, so this short check does not exercise target refresh.',
        evaluation='Training diagnostics at 0/250/500/750/1000; heldout only after final1000. No checkpoint selection, reward changes, real test access, deployment or synthetic admission into live stores.')
    atomic_json(out/'protocol.json', protocol)  # Written before any optimizer step.
    started = time.time()
    def status(**fields):
        value = dict(pid=os.getpid(), updated_at_unix=time.time(), elapsed_seconds=time.time()-started, **fields)
        atomic_json(out/'status.json', value)
        print(json.dumps(value), flush=True)
    train = make_paths('train', 301)
    store = TrajectoryStore(out/'synthetic_trajectories')
    for t in train:
        store.put(t)
    scaler = FeatureScaler.fit(train)
    scaler.save(out/'scaler.npz')
    results = []
    try:
        for config in configs:
            run = out/f'seed{config.random_seed}'
            replay = PersistentReplayBuffer(run/'replay', capacity_episodes=config.replay_capacity_episodes)
            trainer = Trainer(len(scaler.feature_names), env, config, replay, run, device='cpu', scaler=scaler)
            trainer.save_checkpoint(run/'initial.pt', {})
            for t in train:
                replay.add_many(generate_counterfactuals(t, env))
            initial = evaluate(train, trainer, scaler)
            atomic_json(run/'train_0000.json', initial)
            status(state='training', seed=config.random_seed, step=0, initial=initial['summary'])
            for cycle, epsilon in enumerate((1., .7, .4, .1)):
                trainer.collect_rollouts(train, epsilon)
                for _ in range(250):
                    metrics = trainer.train_step()
                    if trainer.step_count % 25 == 0:
                        status(state='training', seed=config.random_seed, step=trainer.step_count, metrics=metrics)
                report = evaluate(train, trainer, scaler)
                atomic_json(run/f'train_{trainer.step_count:04d}.json', report)
                status(state='training', seed=config.random_seed, step=trainer.step_count, summary=report['summary'])
            trainer.save_checkpoint(run/'final.pt', report['summary'])
            heldout = make_paths('heldout', 401)
            for t in heldout:
                store.put(t)
            test = evaluate(heldout, trainer, scaler)
            atomic_json(run/'heldout_final.json', test)
            result = dict(seed=config.random_seed, initial=initial['summary'], train=report['summary'],
                          heldout=test['summary'], passed=report['summary']['passed'] and test['summary']['passed'])
            results.append(result)
            status(state='seed_complete', **result)
        unchanged = hashlib.sha256(protected.read_bytes()).hexdigest() == protected_hash
        if not unchanged:
            raise RuntimeError('protected real checkpoint changed externally during check')
        atomic_json(out/'RESULTS.json', dict(passed=all(r['passed'] for r in results), seeds=results,
            protected_checkpoint_unchanged=unchanged, elapsed_seconds=time.time()-started,
            interpretation='Basic synthetic control only; no evidence of real trading profitability.'))
        status(state='complete', passed=all(r['passed'] for r in results))
    except Exception as error:
        status(state='failed', error=repr(error))
        raise
    finally:
        store.close()


if __name__ == '__main__':
    main()
