"""Threshold counts for individual buys in the first observed swap transaction.

Read-only archives; one compact result per coin. No full-history transaction store.
Run: .venv/bin/python alpha/opening_buy_audit.py
"""
import json
import sqlite3
from collections import Counter
import summarize_first10 as s

OUT = s.HERE / 'generated/opening_buy_thresholds'
DAYS = ['2026-08-04', '2026-08-05']


def above(amount_lamports, threshold_sol):
    return amount_lamports > threshold_sol * 10**9


def opening(coin, windows, locations):
    result = dict(mint=coin['mint'], graduation=coin['migrated_epoch'])
    if s.normalize_quote_mint(coin['quote_mint']) != s.WSOL_MINT:
        return dict(result, status='non_SOL_quote')
    candidates = []
    first_slot = None
    previous_slot = None
    seen = set()
    for w in sorted(windows, key=lambda x: x['start_epoch']):
        pages = sorted(locations[w['id']])
        if not pages:
            raise ValueError('missing window')
        cursor = None
        with pages[0][1].open('rb') as f:
            for n, (_, _, offset) in enumerate(pages):
                h, raw, _ = s.decode_record(f, offset)
                assert h['page_ordinal'] == n and h.get('request_token') == cursor
                data = json.loads(s.zstandard.ZstdDecompressor().decompress(raw))
                assert len(data['transactions']) == h['transactions']
                for tx in data['transactions']:
                    slot = tx['slot']
                    assert previous_slot is None or slot >= previous_slot
                    previous_slot = slot
                    if first_slot is not None and slot > first_slot:
                        return finish(result, candidates)
                    assert w['start_epoch'] <= tx['blockTime'] < w['end_epoch_exclusive']
                    sig = s.transaction_signature(tx)
                    if sig in seen:
                        continue
                    seen.add(sig)
                    if tx['meta'].get('err') is not None:
                        continue
                    events = [e for e in s.transaction_events(tx)
                              if e.get('pool') == coin['pool'] and e['event'] in ('BuyEvent', 'SellEvent')]
                    if not events:
                        continue
                    decimals = {b['uiTokenAmount']['decimals'] for field in ('preTokenBalances', 'postTokenBalances')
                                for b in tx['meta'].get(field, []) if b['mint'] == s.WSOL_MINT}
                    assert decimals == {9}, decimals
                    first_slot = slot
                    candidates.append((tx.get('transactionIndex'), sig, tx['blockTime'], slot,
                                       [int(e['quote_amount_in']) for e in events if e['event'] == 'BuyEvent']))
                cursor = h.get('response_token')
        assert cursor is None
    return finish(result, candidates)


def finish(result, candidates):
    if not candidates:
        return dict(result, status='no_decoded_swap')
    indices = [c[0] for c in candidates]
    if any(i is None for i in indices) or len(indices) != len(set(indices)):
        return dict(result, status='unresolved_order')
    index, signature, timestamp, slot, amounts = min(candidates, key=lambda c: c[0])
    return dict(result, status='ok', signature=signature, slot=slot, transaction_index=index,
                seconds_after_graduation=timestamp-result['graduation'],
                buy_amounts_sol=[a / 10**9 for a in amounts],
                max_buy_lamports=max(amounts, default=0))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    parts = json.loads((s.ROOT / 'acquisition_sprint_20260907/continuous_first12h/parts.json').read_text())['parts']
    db = sqlite3.connect(f'file:{s.ROOT}/data/ml_universe/universe.sqlite?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    all_results = []
    for day in DAYS:
        policies = [p['policy_version'] for p in parts if p['cohort_local_date'] == day]
        windows = [dict(r) for r in db.execute('''SELECT g.mint,g.pool,g.quote_mint,g.migrated_epoch,
            w.id,w.policy_version,w.start_epoch,w.end_epoch_exclusive FROM graduated_mints g
            JOIN enrichment_windows w ON w.mint=g.mint WHERE w.policy_version IN (%s)'''
            % ','.join('?' for _ in policies), policies)]
        by_mint = {}
        for w in windows:
            by_mint.setdefault(w['mint'], []).append(w)
        print(f'{day}: indexing {len(by_mint)} coins', flush=True)
        locations = s.locate(day, windows)
        for n, ws in enumerate(by_mint.values(), 1):
            all_results.append(dict(day=day, **opening(ws[0], ws, locations)))
            if n % 100 == 0:
                print(f'{day}: {n}/{len(by_mint)}', flush=True)
        (OUT / 'coins.json').write_text(json.dumps(all_results, indent=2)+'\n')
    db.close()
    tables = {}
    for day in [*DAYS, 'combined']:
        rows = [r for r in all_results if day == 'combined' or r['day'] == day]
        valid = [r for r in rows if r['status'] == 'ok']
        tables[day] = dict(total=len(rows), status=dict(Counter(r['status'] for r in rows)),
            thresholds=[dict(over_SOL=t, coins=sum(above(r['max_buy_lamports'], t) for r in valid),
                             percent_of_evaluable=100*sum(above(r['max_buy_lamports'], t) for r in valid)/len(valid))
                        for t in range(100, 1001, 100)])
    summary = dict(definition='Largest individual fee-exclusive SOL buy in first observed decoded swap transaction; strict > threshold. Not sum of buys. First swap transaction need not equal graduation transaction. No later history examined.',
                   tables=tables, output_coins=len(all_results))
    (OUT / 'summary.json').write_text(json.dumps(summary, indent=2)+'\n')
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == '__main__':
    assert not above(100*10**9, 100)
    assert above(100*10**9+1, 100)
    main()
