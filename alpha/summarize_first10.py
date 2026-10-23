"""First ten frozen Emerald graduations: streaming events, summary files only.

Run from repository: .venv/bin/python alpha/summarize_first10.py
No database is created. Compact float arrays exist only in RAM for exact quantiles;
raw transactions are released after their slot. A 128 MiB numeric-buffer cap fails
explicitly rather than spilling a transaction dataset to disk.
"""
from array import array
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from zoneinfo import ZoneInfo

import numpy as np
import zstandard

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / 'ml_pipeline'), str(ROOT)]
from core.readers.hsp3 import PREFIX, MAGIC, DIGEST_BYTES, decode_record
from core.readers.manifests import validate_existing
from decode_enrichment_windows import WSOL_MINT, normalize_quote_mint, transaction_signature
from core.decoding.pumpswap import transaction_events

OUT = HERE / 'generated/first10'
ARCHIVE = Path('/Volumes/Seagate Backup Plus Drive/ML')
FEATURES = ['buy_direction', 'sol_amount', 'price_change', 'elapsed_seconds',
            'quote_reserve_sol', 'age_seconds', 'cumulative_sol', 'return_since_start',
            'drawdown', 'initial_cohort_share', 'current_cohort_share']
QS = [0, .01, .05, .25, .5, .75, .95, .99, .999, 1]
NAMES = ['min', 'p1', 'p5', 'p25', 'p50', 'p75', 'p95', 'p99', 'p99.9', 'max']


def save(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')


def select(offset=0, count=10):
    control = ROOT / 'acquisition_sprint_20260907/continuous_first12h'
    parts = json.loads((control / 'parts.json').read_text())['parts']
    first_day = min(p['cohort_local_date'] for p in parts)
    policies = [p['policy_version'] for p in parts if p['cohort_local_date'] == first_day]
    db = sqlite3.connect(f'file:{ROOT}/data/ml_universe/universe.sqlite?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    rows = db.execute('''SELECT g.mint,g.pool,g.quote_mint,g.migrated_epoch,g.migrated_slot,
                        w.id,w.policy_version,w.start_epoch,w.end_epoch_exclusive
                        FROM graduated_mints g JOIN enrichment_windows w ON w.mint=g.mint
                        WHERE w.policy_version IN (%s)
                        ORDER BY g.migrated_epoch,g.migrated_slot,g.mint''' %
                      ','.join('?' for _ in policies), policies).fetchall()
    selected = []
    seen = set()
    for row in rows:
        if row['mint'] not in seen:
            selected.append(dict(row)); seen.add(row['mint'])
        if len(selected) == offset + count:
            break
    selected = selected[offset:offset + count]
    if len(selected) != count:
        raise ValueError('requested cohort range exceeds available coins')
    seen = {row['mint'] for row in selected}
    # Include all part windows belonging to selected mints, even if split.
    windows = [dict(row) for row in rows if row['mint'] in seen]
    db.close()
    return first_day, selected, windows


def locate(day, windows):
    selected_ids = {w['id'] for w in windows}
    locations = defaultdict(list)
    for policy in sorted({w['policy_version'] for w in windows}):
        manifest = validate_existing(ARCHIVE, policy, datetime.fromisoformat(day).date(), deep=False)
        path = ARCHIVE / 'raw_day_shards' / policy / day / manifest['shard']['file']
        with path.open('rb') as f:
            offset = 0
            while offset < path.stat().st_size:
                f.seek(offset)
                magic, hs, ps = PREFIX.unpack(f.read(PREFIX.size))
                if magic != MAGIC or hs > 1_000_000 or ps > 512 * 1024**2:
                    raise ValueError('invalid HSP3 header')
                h = json.loads(f.read(hs))
                if h['window_id'] in selected_ids:
                    locations[h['window_id']].append((h['page_ordinal'], path, offset))
                offset += PREFIX.size + hs + ps + DIGEST_BYTES
            if offset != path.stat().st_size:
                raise ValueError('shard size mismatch')
    return locations


def events(tx, coin, audit):
    if tx['meta'].get('err') is not None:
        audit['failed_transactions'] += 1
        return []
    if normalize_quote_mint(coin['quote_mint']) != WSOL_MINT:
        audit['non_sol_quote_transactions_unavailable'] += 1
        return []
    balances = tx['meta'].get('preTokenBalances', []) + tx['meta'].get('postTokenBalances', [])
    scales = {}
    for mint in (coin['mint'], WSOL_MINT):
        ds = {b['uiTokenAmount']['decimals'] for b in balances if b['mint'] == mint}
        if len(ds) != 1:
            audit['transactions_missing_decimals'] += 1
            return []
        scales[mint] = 10 ** next(iter(ds))
    if scales[WSOL_MINT] != 10**9:
        raise ValueError('WSOL decimal mismatch')
    for b in balances:
        if b['mint'] in scales:
            t = b['uiTokenAmount']
            if Decimal(t['uiAmountString']) != Decimal(t['amount']) / scales[b['mint']]:
                raise ValueError('raw/UI token decimal mismatch')
    all_events = [e for e in transaction_events(tx) if e.get('pool') == coin['pool']]
    swaps = []
    for ei, e in enumerate(all_events):
        if e['event'] not in ('BuyEvent', 'SellEvent'):
            continue
        buy = e['event'] == 'BuyEvent'
        # Actual quote exchanged with AMM excluding fees. Exact-quote buys have
        # a requested amount in quote_amount_in; use the realized LP-inclusive
        # transfer less the separately reported LP fee for both buy variants.
        quote = (e['quote_amount_in_with_lp_fee'] - e['lp_fee']) if buy else e['quote_amount_out']
        base = e['base_amount_out'] if buy else e['base_amount_in']
        post_quote = (e['pool_quote_token_reserves'] + e['quote_amount_in_with_lp_fee']) if buy else (
            e['pool_quote_token_reserves'] - e['quote_amount_out'] + e['lp_fee'])
        if quote < 0 or base < 0 or post_quote < 0:
            raise ValueError('negative swap amounts/reserves')
        # Verify the reconstructed post-event physical reserve against the next
        # event's pre-reserve, or final transaction balance when it is last.
        next_e = all_events[ei+1] if ei+1 < len(all_events) else None
        check = next_e.get('pool_quote_token_reserves') if next_e else None
        # Boost wraps its already-emitted buy in a buy-and-burn event. This
        # event reports AFTER reserves under a different field name. Match the
        # mint and amounts to this buy before using it as corroboration.
        if (buy and next_e and next_e.get('event') == 'BoostBuyAndBurnEvent'
                and next_e.get('mint') == coin['mint']
                and next_e.get('base_amount_burned') == base
                and next_e.get('quote_amount_in_used') == quote
                and e['lp_fee'] == 0):
            check = next_e.get('real_quote_reserves_after')
        if next_e is None:
            final = [int(b['uiTokenAmount']['amount']) for b in tx['meta'].get('postTokenBalances', [])
                     if b['mint'] == WSOL_MINT and b.get('owner') == coin['pool']]
            check = final[0] if len(final) == 1 else None
        reserve = post_quote / 1e9 if check == post_quote else None
        audit['reserve_verified' if reserve is not None else 'reserve_unverified'] += 1
        q = quote / 1e9
        price = q / (base / scales[coin['mint']]) if quote > 0 and base > 0 else None
        audit['valid_price' if price is not None else 'invalid_zero_amount_price'] += 1
        swaps.append((ei, int(buy), q, price, reserve))
    audit['multi_swap_transactions'] += int(len(swaps) > 1)
    audit['transactions_without_swap_events'] += int(not swaps)
    return swaps


def run_coin(coin, windows, locations, used_bytes):
    values = {f: array('d') for f in FEATURES}
    audit = Counter()
    tails = {}
    state = dict(volume=0., first=None, high=None, prev_price=None, prev_time=None)
    slot_buffer = []
    last_slot = None
    def flush():
        if not slot_buffer:
            return
        indices = [t.get('transactionIndex') for t in slot_buffer]
        if any(i is None for i in indices) or len(set(indices)) != len(indices):
            raise ValueError('unresolved same-slot transaction ordering; no arbitrary signature order used')
        seen = set()
        for tx in sorted(slot_buffer, key=lambda t: t['transactionIndex']):
            sig = transaction_signature(tx)
            if sig in seen:
                audit['duplicate_transactions'] += 1
                continue
            seen.add(sig)
            audit['unique_transactions'] += 1
            bt = tx['blockTime']
            for ei, buy, q, p, reserve in events(tx, coin, audit):
                audit['swaps'] += 1
                state['volume'] += q
                if state['first'] is None and p is not None:
                    state['first'] = p
                if p is not None:
                    state['high'] = max(state['high'] or p, p)
                gap = None if state['prev_time'] is None else bt-state['prev_time']
                if gap is not None and gap < 0:
                    raise ValueError('timestamp reversal')
                row = [buy, q,
                       p/state['prev_price']-1 if p is not None and state['prev_price'] is not None else None,
                       gap, reserve, bt-coin['migrated_epoch'], state['volume'],
                       p/state['first']-1 if p is not None else None,
                       p/state['high']-1 if p is not None else None, None, None]
                for feature, val in zip(FEATURES, row):
                    if val is None:
                        continue
                    values[feature].append(val)
                    used_bytes[0] += 8
                    if used_bytes[0] > 128*1024**2:
                        raise MemoryError('128 MiB numeric-buffer cap reached')
                    if feature not in tails or abs(val) > abs(tails[feature]['value']):
                        tails[feature] = dict(value=val, mint=coin['mint'], signature=sig,
                                              slot=tx['slot'], transaction_index=tx['transactionIndex'],
                                              event_index=ei, sol_amount=q, execution_price_sol=p)
                state['prev_time'] = bt
                if p is not None:
                    state['prev_price'] = p
        slot_buffer.clear()
    for window in sorted(windows, key=lambda w: w['start_epoch']):
        cursor = None
        pages = sorted(locations[window['id']], key=lambda r: r[0])
        if not pages:
            raise ValueError('selected window missing from archive')
        with pages[0][1].open('rb') as f:
            for ordinal, (_, _, offset) in enumerate(pages):
                h, raw, _ = decode_record(f, offset)
                if h['page_ordinal'] != ordinal or h.get('request_token') != cursor:
                    raise ValueError('pagination chain mismatch')
                data = json.loads(zstandard.ZstdDecompressor().decompress(raw))
                txs = data['transactions']
                if len(txs) != h['transactions']:
                    raise ValueError('page record count mismatch')
                for tx in txs:
                    audit['raw_transactions'] += 1
                    if not window['start_epoch'] <= tx['blockTime'] < window['end_epoch_exclusive']:
                        raise ValueError('transaction outside window')
                    slot = tx['slot']
                    if last_slot is not None and slot < last_slot:
                        raise ValueError('non-monotonic slots; streaming order cannot be assumed')
                    if last_slot is not None and slot != last_slot:
                        flush()
                    last_slot = slot
                    slot_buffer.append(tx)
                cursor = h.get('response_token')
                audit['pages'] += 1
        if cursor is not None:
            raise ValueError('selected window not terminal')
    flush()
    return values, dict(audit), tails


def stats(values, total):
    a = np.asarray(values, dtype='float64')
    return dict(count=len(a), missing=total-len(a), zero=int(np.count_nonzero(a == 0)),
                **(dict(zip(NAMES, map(float, np.quantile(a, QS, method='inverted_cdf')))) if len(a) else {}))


def main():
    global OUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--count', type=int, default=10)
    args = parser.parse_args()
    if args.offset < 0 or args.count < 1:
        parser.error('offset must be nonnegative and count positive')
    first, last = args.offset + 1, args.offset + args.count
    OUT = HERE / ('generated/first10' if (first, last) == (1, 10) else f'generated/coins_{first}_{last}')
    OUT.mkdir(parents=True, exist_ok=True)
    day, coins, windows = select(args.offset, args.count)
    save('selection.json', dict(day=day, selection=f'coins {first}-{last} by graduation epoch, slot, mint; before feature inspection',
                                coins=coins, windows=windows))
    locations = locate(day, windows)
    all_values = []
    results = []
    used_bytes = [0]
    for i, coin in enumerate(coins):
        values, audit, tails = run_coin(coin, [w for w in windows if w['mint']==coin['mint']], locations, used_bytes)
        all_values.append(values)
        results.append(dict(mint=coin['mint'], quote_mint=coin['quote_mint'],
                            coverage=('SOL swap features' if normalize_quote_mint(coin['quote_mint']) == WSOL_MINT
                                      else 'unavailable: non-SOL quote; no historical FX conversion performed'),
                            audit=audit, tails=tails,
                            features={f:stats(values[f], audit.get('swaps',0)) for f in FEATURES}))
        save('status.json', dict(status='running', coins_complete=i+1, coins_total=len(coins), numeric_buffer_bytes=used_bytes[0]))
        print(json.dumps(dict(coin=i+1, **audit)), flush=True)
    total = sum(r['audit'].get('swaps',0) for r in results)
    pooled = {}
    balanced = {}
    for f in FEATURES:
        a = np.concatenate([np.asarray(v[f]) for v in all_values])
        pooled[f] = stats(a, total)
        if len(a):
            weights = np.concatenate([np.full(len(v[f]), 1/len(v[f])) for v in all_values if len(v[f])])
            order = np.argsort(a)
            cs = np.cumsum(weights[order])
            ids = np.minimum(np.searchsorted(cs, np.array(QS)*cs[-1]), len(a)-1)
            balanced[f] = dict(zip(NAMES, map(float, a[order][ids])))
    summary = dict(day=day, coins=results, total_swaps=total, pooled=pooled, coin_balanced=balanced,
                   selected_coins=len(coins), coins_with_SOL_swaps=sum(r['audit'].get('swaps',0)>0 for r in results),
                   numeric_buffer_bytes=used_bytes[0], quantiles='exact inverse empirical CDF',
                   price_policy='positive actual fee-exclusive swap execution price; no dust cutoff or clipping',
                   cohort_features='unavailable: launch buys and complete historical wallet transfer/balance coverage absent',
                   units='amount/reserve/volume SOL; elapsed/age seconds; returns fractions',
                   decoder_sha256=hashlib.sha256((ROOT/'core/decoding/pumpswap.py').read_bytes()).hexdigest(),
                   decoder_schema='september_2026',
                   decoder_source_sha256={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
                                          for name in ('core/decoding/pumpswap.py','core/util/base58.py')})
    save('summary.json', summary)
    lines = [f'# Emerald coins {first}-{last} — {day}', '',
             f'{total:,} SOL-pool swaps; coins {first}-{last} by graduation time (America/Toronto), full available first 12 hours.', '',
             f"{len(coins)} selected coins; {summary['coins_with_SOL_swaps']} with decoded SOL-pool swaps. "
             'Non-SOL quote coins stay in selection but are unavailable for this SOL-feature summary.', '',
             'Exact percentiles over swap observations. Returns are fractions: 0.10 means +10%.', '',
             '| Feature | Min | p1 | p5 | p25 | p50 | p75 | p95 | p99 | p99.9 | Max | Missing |',
             '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for f in FEATURES:
        r=pooled[f]
        lines.append('| '+f+' | '+' | '.join(f'{r[n]:.6g}' if n in r else 'unavailable' for n in NAMES)+f" | {r['missing']:,} |")
    lines += ['', 'Prices: actual fee-exclusive execution SOL/token, positive amounts only; no dust filtering or clipping. '
              'Reserve: physical quote reserve after each event, only when reconciled against next event/final balance. '
              'Separate events within the same transaction are retained in event order. '
              'Cumulative volume and observed highs carry through every page. '
              'Coin-balanced percentiles (each coin receives equal total valid-feature weight), per-coin counts, '
              'missing/zero counts and extreme-event identifiers are in summary.json.', '',
              'The two cohort ownership features are unavailable because this post-graduation pool history does not '
              'supply the first launch buys or complete historical holder transfers/balances.', '',
              'Nonnegative amount/reserve/time/cumulative-volume features are candidates for log1p if the measured '
              'tails warrant it. Keep direction binary; treat signed returns and bounded drawdown separately. '
              'These early coins are a diagnostic sample, not a final scaling specification.', '',
              'No transaction database or per-swap output is saved. Exact-quantile numeric buffers lived only in RAM.']
    (OUT/'report.md').write_text('\n'.join(lines)+'\n')
    save('status.json', dict(status='complete', coins_complete=len(coins), total_swaps=total,
                             numeric_buffer_bytes=used_bytes[0]))


if __name__ == '__main__':
    main()
