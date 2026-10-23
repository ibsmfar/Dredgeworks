"""Read-only Emerald adapter. Imports existing decoders only when used."""
from collections import Counter
from dataclasses import dataclass, field
import json
import sqlite3
from .features import Swap
from core.readers.transactions import ordered_transactions, flush, iter_window_pages


def helpers():
    from alpha import summarize_first10
    return summarize_first10


def direct_base_donation(tx, coin):
    """Prove a single external SPL-token transfer into the base vault, not a swap.

    No CPI, other state-changing instruction, or pool authority use is accepted. Exact integer
    pre/post balance deltas must reconcile the parsed transfer amount.
    """
    message=tx.get('transaction',{}).get('message',{})
    instructions=message.get('instructions',[])
    # Account-free compute-budget settings cannot mutate token/pool state.
    instructions=[ix for ix in instructions if not (
        ix.get('programId')=='ComputeBudget111111111111111111111111111111'
        and ix.get('accounts')==[])]
    if len(instructions)!=1 or tx['meta'].get('innerInstructions'):return None
    ix=instructions[0]
    if ix.get('programId') not in ('TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA','TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'):return None
    parsed=ix.get('parsed',{})
    if parsed.get('type') not in ('transfer','transferChecked'):return None
    info=parsed.get('info',{})
    checked=parsed.get('type')=='transferChecked'
    try:amount=int(info['tokenAmount']['amount'] if checked else info['amount'])
    except (KeyError,ValueError,TypeError):return None
    if amount<=0:return None
    keys=[k['pubkey'] if isinstance(k,dict) else k for k in message.get('accountKeys',[])]
    pre={b['accountIndex']:b for b in tx['meta'].get('preTokenBalances',[])}
    post={b['accountIndex']:b for b in tx['meta'].get('postTokenBalances',[])}
    if pre.keys()!=post.keys():return None
    changed={}
    for i,b in pre.items():
        a=post[i]
        if b['mint']!=a['mint'] or b.get('owner')!=a.get('owner') or b['uiTokenAmount']['decimals']!=a['uiTokenAmount']['decimals']:return None
        delta=int(a['uiTokenAmount']['amount'])-int(b['uiTokenAmount']['amount'])
        if delta:changed[keys[i]]=(b,delta)
    if set(changed)!={info.get('source'),info.get('destination')}:return None
    src,ds=changed[info['source']];dest,dd=changed[info['destination']]
    if checked and (info.get('mint')!=coin['mint'] or info.get('tokenAmount',{}).get('decimals')!=dest['uiTokenAmount']['decimals']):return None
    if src['mint']!=coin['mint'] or dest['mint']!=coin['mint'] or src.get('owner')==coin['pool'] or dest.get('owner')!=coin['pool']:return None
    if ds!=-amount or dd!=amount or info.get('authority')==coin['pool'] or info.get('multisigAuthority')==coin['pool'] or coin['pool'] in info.get('signers',[]):return None
    return dict(signature=tx['transaction']['signatures'][0],raw_base_amount=amount,decimals=dest['uiTokenAmount']['decimals'],reason='verified_direct_base_donation_without_swap')


@dataclass
class CoinSource:
    day: str
    coin: dict
    windows: list
    locations: dict
    non_swap_transfers: list = field(default_factory=list)

    @property
    def graduation(self):
        return self.coin['migrated_epoch']

    @property
    def coverage_end(self):
        return max(w['end_epoch_exclusive'] for w in self.windows)

    def pages(self):
        s = helpers()
        yield from iter_window_pages(
            self.windows, self.locations, self.graduation,
            decode_record=s.decode_record,
            decode_payload=lambda raw: json.loads(s.zstandard.ZstdDecompressor().decompress(raw)),
        )

    def transactions(self):
        self.non_swap_transfers.clear()
        s = helpers()
        for tx in ordered_transactions(self.pages()):
            if tx['meta'].get('err') is not None:
                continue
            events = [e for e in s.transaction_events(tx) if e.get('pool') == self.coin['pool']]
            expected = sum(e['event'] in ('BuyEvent', 'SellEvent') for e in events)
            audit = Counter()
            decoded = s.events(tx, self.coin, audit)
            if len(decoded) != expected:
                raise ValueError(f'Incomplete swap decoding: {dict(audit)}')
            if not decoded:
                # Pool-mutating unrecognized records cannot silently disappear.
                if not events and any(b.get('owner') == self.coin['pool'] for b in tx['meta'].get('postTokenBalances', [])):
                    donation=direct_base_donation(tx,self.coin)
                    if donation is None:
                        raise ValueError('Pool transaction without supported events; inspect before training')
                    self.non_swap_transfers.append(donation)
                continue
            result = []
            scales = {b['uiTokenAmount']['decimals'] for field in ('preTokenBalances','postTokenBalances')
                      for b in tx['meta'].get(field,[]) if b['mint'] == self.coin['mint']}
            if len(scales) != 1:
                raise ValueError('Ambiguous base decimals')
            scale = 10 ** next(iter(scales))
            for ei, buy, q, price, reserve in decoded:
                e = events[ei]
                lamports = int(e['quote_amount_in_with_lp_fee'] - e['lp_fee']) if buy else int(e['quote_amount_out'])
                tokens = (e['base_amount_out'] if buy else e['base_amount_in']) / scale
                result.append(Swap(s.transaction_signature(tx), tx['slot'], tx['transactionIndex'], ei,
                                   tx['blockTime'], bool(buy), q, tokens, reserve, lamports))
            yield result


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
