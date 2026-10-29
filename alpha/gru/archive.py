"""Read-only Emerald adapter. Imports existing decoders only when used."""
from collections import Counter
from dataclasses import dataclass, field
import json
import sqlite3
from .features import Swap
from core.decoding.transfers import direct_base_donation
from core.readers.coins import CoinSource as _CoinSource
from core.readers.transactions import ordered_transactions, flush, iter_window_pages


def helpers():
    from alpha import summarize_first10
    return summarize_first10


class CoinSource(_CoinSource):
    """Legacy adapter keeps the historical helper hook and pickle class name."""
    def _helpers(self):
        return helpers()


def earliest_candidates():
    """Frozen earliest day only, all coins ordered by graduation; no outcomes."""
    s = helpers()
    parts = json.loads((s.ROOT/'acquisition_sprint_20260907/continuous_first12h/parts.json').read_text())['parts']
    day = min(p['cohort_local_date'] for p in parts)
    policies = [p['policy_version'] for p in parts if p['cohort_local_date'] == day]
    with sqlite3.connect(f'file:{s.ROOT}/data/ml_universe/universe.sqlite?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        windows = [dict(r) for r in db.execute('''SELECT g.mint,g.pool,g.quote_mint,g.migrated_epoch,g.migrated_slot,
            w.id,w.policy_version,w.start_epoch,w.end_epoch_exclusive FROM graduated_mints g
            JOIN enrichment_windows w ON w.mint=g.mint WHERE w.policy_version IN (%s)
            ORDER BY g.migrated_epoch,g.migrated_slot,g.mint,w.start_epoch''' % ','.join('?' for _ in policies), policies)]
    grouped = {}
    for w in windows:
        grouped.setdefault(w['mint'], []).append(w)
    for ws in grouped.values():
        if s.normalize_quote_mint(ws[0]['quote_mint']) != s.WSOL_MINT:
            raise ValueError('Next chronological coin is non-SOL; eligibility policy unresolved')
        locations = s.locate(day, ws)
        yield CoinSource(day, ws[0], ws, locations)


def select_one(candidates):
    skipped = []
    for source in candidates:
        iterator = source.transactions()
        try:
            first = next(iterator, None)
        finally:
            iterator.close()
        if not first:
            raise ValueError('Next coin has no decoded opening; do not silently skip it')
        if any(s.buy and s.quote_lamports >= 100_000_000_000 for s in first):
            skipped.append(dict(mint=source.coin['mint'], reason='opening_buy_ge_100_SOL'))
            continue
        return source, skipped
    raise ValueError('No eligible coin in earliest cohort')


def convenient_first_day_candidates():
    """User-authorized arbitrary first-day coin; select by storage, not outcomes.

    Index the smallest first-day shard once with sequential reads. Retain only
    offsets; selected pages still undergo checksum and chain validation.
    """
    from datetime import datetime
    from collections import defaultdict
    s = helpers()
    parts = json.loads((s.ROOT/'acquisition_sprint_20260907/continuous_first12h/parts.json').read_text())['parts']
    day = min(p['cohort_local_date'] for p in parts)
    policies = [p['policy_version'] for p in parts if p['cohort_local_date'] == day]
    options = []
    for policy in policies:
        manifest = s.validate_existing(s.ARCHIVE, policy, datetime.fromisoformat(day).date(), deep=False)
        path = s.ARCHIVE/'raw_day_shards'/policy/day/manifest['shard']['file']
        options.append((path.stat().st_size, policy, path))
    size, policy, path = min(options)
    with sqlite3.connect(f'file:{s.ROOT}/data/ml_universe/universe.sqlite?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        windows = [dict(r) for r in db.execute('''SELECT g.mint,g.pool,g.quote_mint,g.migrated_epoch,g.migrated_slot,
            w.id,w.policy_version,w.start_epoch,w.end_epoch_exclusive FROM graduated_mints g
            JOIN enrichment_windows w ON w.mint=g.mint WHERE w.policy_version IN (%s)
            ORDER BY g.migrated_epoch,g.migrated_slot,g.mint,w.start_epoch''' % ','.join('?' for _ in policies), policies)]
    grouped = {}
    for w in windows:
        grouped.setdefault(w['mint'], []).append(w)
    eligible = [ws for ws in grouped.values() if all(w['policy_version'] == policy for w in ws)
                and s.normalize_quote_mint(ws[0]['quote_mint']) == s.WSOL_MINT]
    if not eligible:
        raise ValueError('Smallest shard has no self-contained SOL coin')
    selected_ids = {w['id'] for ws in eligible for w in ws}
    locations = defaultdict(list)
    print(f'Sequential lookup: {size/1e6:.1f} MB, {len(eligible)} candidate coins', flush=True)
    with path.open('rb', buffering=8*1024*1024) as f:
        offset = 0
        next_progress = 100_000_000
        while offset < size:
            prefix = f.read(s.PREFIX.size)
            if len(prefix) != s.PREFIX.size:
                raise ValueError('Truncated archive prefix')
            magic, hs, ps = s.PREFIX.unpack(prefix)
            if magic != s.MAGIC or hs > 1_000_000 or ps > 512*1024**2:
                raise ValueError('Invalid archive header')
            h = json.loads(f.read(hs))
            if h['window_id'] in selected_ids:
                locations[h['window_id']].append((h['page_ordinal'], path, offset))
            remaining = ps+s.DIGEST_BYTES
            while remaining:
                data = f.read(min(remaining, 8*1024*1024))
                if not data:
                    raise ValueError('Truncated archive payload')
                remaining -= len(data)
            offset += s.PREFIX.size+hs+ps+s.DIGEST_BYTES
            if offset >= next_progress:
                print(f'Lookup {offset/size:.0%}', flush=True)
                next_progress += 100_000_000
        if offset != size:
            raise ValueError('Archive size mismatch')
    for ws in eligible:
        yield CoinSource(day, ws[0], ws, locations)
