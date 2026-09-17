"""Verify completed diagnostic reports and replay DEVELOPMENT paper fills only."""
import hashlib
import json
import math
import sqlite3
from pathlib import Path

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
    out = repo/'data/rl_diagnostics/real_one_step_comparison_v1'
    if (out/'FINAL_AUDIT.json').exists():
        raise ValueError('Final audit already exists')
    run = out/'training'
    old = repo/'data/rl_coin_agent_v6/training/cohort_seed7'
    manifest_path = repo/'data/rl_coin_agent_v6/split_cohort_v1.json'
    manifest = json.loads(manifest_path.read_text())
    protocol = json.loads((out/'protocol.json').read_text())
    protected = dict(original_final=old/'models/final.pt', original_scaler=old/'scaler.npz', split=manifest_path)
    assert all(hashlib.sha256(p.read_bytes()).hexdigest()==protocol['hashes'][k] for k,p in protected.items())
    assert all(hashlib.sha256((repo/'rl_trader'/n).read_bytes()).hexdigest()==h for n,h in protocol['source_hashes'].items())
    ck = torch.load(run/'models/final.pt', map_location='cpu', weights_only=False)
    assert ck['optimizer_step']==4000
    events = [json.loads(x) for x in (run/'models/training_ledger.jsonl').read_text().splitlines()]
    events = [e for e in events if e.get('event')=='optimizer_step']
    assert [e['optimizer_step'] for e in events]==list(range(1,4001))
    connection = sqlite3.connect(f'file:{run}/replay/replay.sqlite?mode=ro', uri=True)
    records = connection.execute('SELECT episode_id,campaign_id FROM episodes').fetchall()
    connection.close()
    ids = {r[0] for r in records}
    assert len(records)==1428 and {r[1] for r in records}==set(manifest['train'])
    assert all(i in ids for e in events for i in e['sampled_episode_ids'])
    summaries = {}
    for partition in ('train','development'):
        report = json.loads((out/f'{partition}_final.json').read_text())
        rows = report['per_campaign']
        assert {r['campaign_id'] for r in rows}==set(manifest[partition])
        for r in rows:
            d = r['diagnostics']
            assert math.isclose(500*(1+r['return_fraction']),d['final_equity_usd'],abs_tol=.001)
            assert math.isclose(d['terminal_cash_usd']+d['terminal_inventory_value_usd'],d['final_equity_usd'],abs_tol=1e-6)
        returns = np.sort([r['return_fraction'] for r in rows])
        drawdowns = [r['diagnostics']['maximum_drawdown'] for r in rows]
        summaries[partition] = dict(**report['summary'],
            mean_without_best=float(returns[:-1].mean()), mean_without_best_two=float(returns[:-2].mean()),
            worst_return=float(returns[0]), best_return=float(returns[-1]),
            mean_drawdown=float(np.mean(drawdowns)), median_drawdown=float(np.median(drawdowns)), worst_drawdown=min(drawdowns),
            residual_inventory_coins=sum(r['diagnostics']['terminal_inventory_mark_only'] for r in rows),
            residual_inventory_mark_usd=sum(r['diagnostics']['terminal_inventory_value_usd'] for r in rows),
            buys=sum(r['diagnostics']['paper_buy_count'] for r in rows), sells=sum(r['diagnostics']['paper_sell_count'] for r in rows),
            coins_requested_full_exposure=sum(r['max_target']==1 for r in rows),
            largest_fill_usd=max(r['diagnostics']['maximum_trade_notional_usd'] for r in rows),
            original_mean_target=float(np.mean([r['original']['mean_target'] for r in rows])),
            original_fills=sum(sum(r['original']['fills_by_request_type'].values()) for r in rows))
    torch.set_num_threads(1)
    scaler = FeatureScaler.load(run/'scaler.npz')
    model, config = _load_policy(run/'models/final.pt', len(scaler.feature_names), torch.device('cpu'))
    expected = {r['campaign_id']:r for r in json.loads((out/'development_final.json').read_text())['per_campaign']}
    store = TrajectoryStore(repo/'data/rl_coin_agent_v6/frozen_cohort_v1')
    traced = []
    try:
        for t in verified_partition(store, manifest, 'development'):
            env = ReplayEnvironment(t, config)
            obs, hidden, trades, rewards = env.reset(), None, [], []
            while obs is not None:
                action, hidden, _ = model.greedy_action(torch.from_numpy(scaler.transform(obs.frame_block)).float(),
                    torch.from_numpy(obs.position_state).float(), hidden)
                cash, tokens = env.cash, env.tokens
                result = env.step(action)
                rewards.append(result.reward)
                if result.info['traded_usd']>0:
                    timestamp = result.info['fill_timestamp_ms']
                    assert obs.timestamp_ms < timestamp <= obs.timestamp_ms+30000
                    index = int(np.searchsorted(t.timestamps_ms,timestamp))
                    price = float(t.mark_prices_usd[index])
                    notional = result.info['traded_usd']
                    buy = env.tokens>tokens
                    assert notional <= float(t.quote_reserves_usd[index])*.05+1e-6
                    predicted_tokens = tokens+(notional/price if buy else -notional/price)
                    multiplier = ((1+.005)*(1+.003)) if buy else ((1-.005)*(1-.003))
                    predicted_cash = cash+(-notional*multiplier if buy else notional*multiplier)-.001
                    assert math.isclose(env.tokens,predicted_tokens,rel_tol=1e-8,abs_tol=1e-6)
                    assert math.isclose(env.cash,max(0,predicted_cash),abs_tol=1e-6)
                    trades.append(dict(decision_ms=obs.timestamp_ms,fill_ms=timestamp,side='buy' if buy else 'sell',
                        target=config.exposure_levels[action],reference_price_usd=price,notional_usd=notional,
                        cash_before=cash,cash_after=env.cash,tokens_before=tokens,tokens_after=env.tokens))
                obs = result.observation
            actual = math.expm1(float(np.asarray(rewards,dtype=np.float64).sum()))
            row = expected[t.campaign_id]
            assert math.isclose(actual,row['return_fraction'],abs_tol=1e-6)
            assert len(trades)==row['diagnostics']['paper_trade_count']
            base = float(t.mark_prices_usd[29])
            future = t.mark_prices_usd[29:]
            traced.append(dict(**row, peak_upside_from_first_decision=float(future.max()/base-1),
                minimum_return_from_first_decision=float(future.min()/base-1),
                first_decision_price_usd=base,trades=trades))
    finally:
        store.close()
    atomic_json(out/'FINAL_AUDIT.json', dict(summary=summaries, development_fills_verified=sum(len(r['trades']) for r in traced),
        development=traced, training_steps=4000,replay_episodes=1428,train_campaigns=119,
        training_membership_exact=True, source_and_original_hashes_unchanged=True,
        no_test_replay=True,no_optimizer_calls=True,
        caveat='Reused development, not fresh validation; independent $500 accounts, not a portfolio; residual inventory is marked not sold.'))
    lines = ['# One-step diagnostic: reused development coins', '',
        'Frozen final4000 checkpoint; same21 reused development coins. Not an untouched test or live execution.',
        'Each coin starts with its own$500 account. Mean target includes flat decisions; maximum target can still be100%.',
        'Peak is relative to the first decision price, not the lowest later entry. Fills count buys and sells, not completed round trips.',
        'DD means maximum marked account drawdown. Residual means unsold inventory remains in the reported result.', '',
        '| Contract address | Peak | Original return | One-step return | Mean target | Fills | DD | Residual |',
        '|---|---:|---:|---:|---:|---:|---:|---|']
    for r in traced:
        d=r['diagnostics']
        lines.append(f"| {r['mint']} | {r['peak_upside_from_first_decision']:+.1%} | {r['original']['return_fraction']:+.2%} | {r['return_fraction']:+.2%} | {r['mean_target']:.2%} | {d['paper_trade_count']} | {d['maximum_drawdown']:.2%} | {'yes' if d['terminal_inventory_mark_only'] else 'no'} |")
    (out/'DEVELOPMENT_COINS.md').write_text('\n'.join(lines)+'\n')
    print(json.dumps(dict(summary=summaries, fills_verified=sum(len(r['trades']) for r in traced))),flush=True)


if __name__=='__main__':
    main()
