"""Pool-matched, ordered trade flows plus final real/virtual transaction state."""
from __future__ import annotations

from dataclasses import dataclass
import math

from decode_enrichment_windows import decode_pool_state_with_reason, decode_swap_with_reason, normalize_quote_mint, token_deltas

from .pumpswap_events import transaction_events


@dataclass(frozen=True)
class CurveSwap:
    ordinal: int
    side: str
    token_amount: float
    quote_usd: float
    execution_price_usd: float
    trader: str
    total_fee_fraction: float | None
    price_usable: bool = True


@dataclass(frozen=True)
class CurveTransaction:
    signature: str
    timestamp_ms: int
    slot: int
    token_reserve: float
    real_quote_reserve_usd: float
    # None requires a previous causally known curve state, never zero filling.
    virtual_quote_reserve_usd: float | None
    total_supply: float | None
    swaps: tuple[CurveSwap, ...]


def _decimals(transaction: dict, mint: str) -> int:
    values = {
        int(row["uiTokenAmount"]["decimals"])
        for group in ("preTokenBalances", "postTokenBalances")
        for row in transaction.get("meta", {}).get(group, []) or []
        if row.get("mint") == mint
    }
    if len(values) != 1:
        raise ValueError("missing or inconsistent on-chain mint decimals")
    value = values.pop()
    if not 0 <= value <= 18:
        raise ValueError("unsupported mint decimals")
    return value


def decode_curve_transaction(transaction: dict, mint: str, pool: str,
                             quote_mint: str, quote_usd: float, *,
                             retain_unpriced_flow: bool = False) -> CurveTransaction | None:
    if not math.isfinite(quote_usd) or quote_usd <= 0:
        raise ValueError("invalid causal quote conversion")
    if transaction.get("archiveProjection") == "swap-decoder-input-v1":
        raise ValueError("compact v1 archive discarded required curve events; rehydrate full transactions")
    quote_mint = normalize_quote_mint(quote_mint)
    events = [event for event in transaction_events(transaction) if event.get("pool") == pool]
    physical, _ = decode_pool_state_with_reason(
        transaction, mint, pool, quote_mint, include_unchanged=bool(events))
    if physical is None:
        if events:
            raise ValueError("authenticated curve event lacks verifiable final physical reserves")
        return None
    if not events and decode_swap_with_reason(transaction, mint, pool, quote_mint)[0] is not None:
        raise ValueError("pool trade lacks authenticated curve events; do not interpret it as inactivity")
    for token_mint in (mint, quote_mint):
        vaults = [row for row in token_deltas(transaction, token_mint) if row["owner"] == pool]
        if len(vaults) != 1:
            raise ValueError("curve reconstruction requires uniquely identified PumpSwap vaults")
    base_scale = 10 ** _decimals(transaction, mint)
    quote_scale = 10 ** _decimals(transaction, quote_mint)
    virtual = None
    supply = None
    swaps = []
    for ordinal, event in enumerate(events):
        if "virtual_quote_reserves" in event:
            virtual = event["virtual_quote_reserves"] / quote_scale * quote_usd
        if "base_supply" in event:
            supply = event["base_supply"] / base_scale
        kind = event["event"]
        if kind not in {"BuyEvent", "SellEvent"}:
            continue
        buy = kind == "BuyEvent"
        amount = event["base_amount_out" if buy else "base_amount_in"] / base_scale
        quote = event["quote_amount_in" if buy else "quote_amount_out"] / quote_scale * quote_usd
        if amount <= 0 or quote < 0 or (quote == 0 and not retain_unpriced_flow):
            raise ValueError("nonpositive authenticated swap amounts")
        raw_quote = event["quote_amount_in" if buy else "quote_amount_out"]
        # Actual charged amounts avoid treating buyback splits as extra fees.
        charged = sum(event.get(key, 0) for key in ("lp_fee", "protocol_fee", "coin_creator_fee"))
        fraction = charged / raw_quote if raw_quote else None
        # This is the ACTUAL charged/raw ratio, not a configured fee rate.
        # Confirmed dust swaps can pay 1 lamport to each fee recipient on a
        # 1-lamport trade. A ratio >= 1 is therefore valid; never clamp it or
        # reject the entire coin on that basis. Observed execution does not
        # use this ratio as its assumed slippage/fee parameter.
        if fraction is not None and (not math.isfinite(fraction) or fraction < 0):
            raise ValueError("unsupported authenticated swap fees")
        swaps.append(CurveSwap(ordinal, "buy" if buy else "sell", amount, quote,
                               quote / amount, event["user"], fraction,
                               price_usable=(quote >= .01 if retain_unpriced_flow else True)))
    return CurveTransaction(physical.signature, physical.block_time * 1000, physical.slot,
                            physical.token_reserve, physical.quote_reserve * quote_usd,
                            virtual, supply, tuple(swaps))
