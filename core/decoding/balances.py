"""Decode swaps and pool reserves from Solana token balance changes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence
from .quotes import normalize_quote_mint
from .transactions import transaction_signature

DECODER_VERSION = "pool_balance_delta_v2_native_sol_normalized"


SWAP_DECODER_PROJECTION_VERSION = "swap-decoder-input-v1"


@dataclass(frozen=True)
class Swap:
    signature: str
    mint: str
    pool: str
    block_time: int
    slot: int
    side: str
    token_amount: float
    quote_mint: str
    quote_amount: float
    execution_price_quote: float
    pool_price_quote: float | None
    pool_mid_price_quote: float | None
    pool_token_reserve: float
    pool_quote_reserve: float
    trader: str | None


@dataclass(frozen=True)
class PoolState:
    """Post-transaction AMM reserves, whether or not the transaction was a swap."""

    signature: str
    mint: str
    pool: str
    block_time: int
    slot: int
    quote_mint: str
    token_reserve: float
    quote_reserve: float


def project_transaction_for_swap_decoder(transaction: dict[str, Any]) -> dict[str, Any]:
    """Retain exactly the causal fields required to decode a pool swap.

    Full Helius responses contain instructions and logs that dominate archive
    size but are not read by this decoder.  The explicit version marker makes
    clear that this is a decoder input archive, not a generic raw transaction
    archive.
    """
    raw_transaction = transaction.get("transaction") or {}
    message = raw_transaction.get("message") or {}
    meta = transaction.get("meta") or {}
    return {
        "archiveProjection": SWAP_DECODER_PROJECTION_VERSION,
        "signature": transaction.get("signature"),
        "blockTime": transaction.get("blockTime"),
        "slot": transaction.get("slot"),
        "transactionIndex": transaction.get("transactionIndex"),
        "transaction": {
            "signatures": raw_transaction.get("signatures") or [],
            "message": {"accountKeys": message.get("accountKeys") or []},
        },
        "meta": {
            "err": meta.get("err"),
            "loadedAddresses": meta.get("loadedAddresses") or {},
            "preTokenBalances": meta.get("preTokenBalances") or [],
            "postTokenBalances": meta.get("postTokenBalances") or [],
        },
    }


def amount(balance: dict[str, Any]) -> float | None:
    token = balance.get("uiTokenAmount") or {}
    text = token.get("uiAmountString")
    if text is not None:
        try:
            return float(text)
        except (TypeError, ValueError):
            return None
    raw = token.get("amount")
    decimals = token.get("decimals")
    try:
        return int(raw) / (10 ** int(decimals))
    except (TypeError, ValueError):
        return None


def account_keys(transaction: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    raw_keys = (
        transaction.get("transaction", {}).get("message", {}).get("accountKeys") or []
    )
    for key in raw_keys:
        value = key if isinstance(key, str) else key.get("pubkey")
        if value:
            keys.append(str(value))
    loaded = transaction.get("meta", {}).get("loadedAddresses") or {}
    keys.extend(str(value) for value in loaded.get("writable") or [])
    keys.extend(str(value) for value in loaded.get("readonly") or [])
    return keys


def signer_keys(transaction: dict[str, Any]) -> set[str]:
    result: set[str] = set()
    for key in (
        transaction.get("transaction", {}).get("message", {}).get("accountKeys") or []
    ):
        if isinstance(key, dict) and key.get("signer") and key.get("pubkey"):
            result.add(str(key["pubkey"]))
    if not result:
        keys = account_keys(transaction)
        if keys:
            result.add(keys[0])
    return result


def token_deltas(transaction: dict[str, Any], mint: str) -> list[dict[str, Any]]:
    keys = account_keys(transaction)
    combined: dict[tuple[int, str | None], list[float]] = {}
    for field, side in (("preTokenBalances", 0), ("postTokenBalances", 1)):
        for row in transaction.get("meta", {}).get(field) or []:
            if row.get("mint") != mint:
                continue
            index = row.get("accountIndex")
            value = amount(row)
            if index is None or value is None:
                continue
            owner = row.get("owner")
            key = (int(index), str(owner) if owner else None)
            combined.setdefault(key, [0.0, 0.0])[side] = value
    result = []
    for (index, owner), (pre, post) in combined.items():
        result.append(
            {
                "index": index,
                "address": keys[index] if index < len(keys) else None,
                "owner": owner,
                "pre": pre,
                "post": post,
                "delta": post - pre,
            }
        )
    return result


def choose_pool_leg(
    rows: Sequence[dict[str, Any]], pool: str, signers: set[str]
) -> dict[str, Any] | None:
    changed = [row for row in rows if abs(float(row["delta"])) > 1e-15]
    direct = [row for row in changed if row["owner"] == pool or row["address"] == pool]
    if direct:
        return max(direct, key=lambda row: abs(float(row["delta"])))
    non_signer = [row for row in changed if row["owner"] not in signers]
    return max(
        non_signer or changed, key=lambda row: abs(float(row["delta"])), default=None
    )


def choose_quote_leg(
    rows: Sequence[dict[str, Any]], token_leg: dict[str, Any], signers: set[str]
) -> dict[str, Any] | None:
    opposite = [
        row
        for row in rows
        if float(row["delta"]) * float(token_leg["delta"]) < 0
        and abs(float(row["delta"])) > 1e-15
    ]
    same_owner = [row for row in opposite if row["owner"] == token_leg["owner"]]
    non_signer = [row for row in opposite if row["owner"] not in signers]
    candidates = same_owner or non_signer or opposite
    return max(candidates, key=lambda row: abs(float(row["delta"])), default=None)


def trader_from_deltas(
    transaction: dict[str, Any],
    mint: str,
    token_pool_delta: float,
    pool_owner: str | None,
) -> str | None:
    desired_positive = token_pool_delta < 0
    candidates = [
        row
        for row in token_deltas(transaction, mint)
        if row["owner"] != pool_owner
        and ((float(row["delta"]) > 0) == desired_positive)
    ]
    if candidates:
        row = max(candidates, key=lambda value: abs(float(value["delta"])))
        return row["owner"] or row["address"]
    signers = signer_keys(transaction)
    return sorted(signers)[0] if signers else None


def decode_swap(
    transaction: dict[str, Any], mint: str, pool: str, quote_mint: str
) -> Swap | None:
    return decode_swap_with_reason(transaction, mint, pool, quote_mint)[0]


def decode_pool_state_with_reason(
    transaction: dict[str, Any],
    mint: str,
    pool: str,
    quote_mint: str,
    *,
    include_unchanged: bool = False,
) -> tuple[PoolState | None, str]:
    """Decode causal pool reserves from swaps *and* liquidity operations.

    Liquidity removal/addition moves both pool legs in the same direction, so
    it must not be represented as buy/sell flow.  It still changes execution
    capacity and, for a drain, can make the position worthless immediately.
    """
    quote_mint = normalize_quote_mint(quote_mint)
    signature = transaction_signature(transaction)
    block_time = transaction.get("blockTime")
    if not signature:
        return None, "missing_signature"
    if block_time is None:
        return None, "missing_block_time"
    if transaction.get("meta", {}).get("err") is not None:
        return None, "failed_transaction"
    if pool not in account_keys(transaction):
        return None, "pool_not_referenced"

    signers = signer_keys(transaction)
    token_rows = token_deltas(transaction, mint)
    quote_rows = token_deltas(transaction, quote_mint)
    direct_tokens = [
        row for row in token_rows if row["owner"] == pool or row["address"] == pool
    ]
    token_leg = (
        max(
            direct_tokens,
            key=lambda row: (abs(float(row["delta"])), float(row["post"])),
        )
        if direct_tokens
        else choose_pool_leg(token_rows, pool, signers)
    )
    if token_leg is None:
        return None, "missing_token_pool_leg"

    # Unlike swap decoding, the quote leg may move in the same direction or
    # remain unchanged.  Prefer the vault sharing the token-vault authority;
    # PumpSwap vaults use this relationship even when neither vault address is
    # the pool account itself.
    same_owner = [
        row
        for row in quote_rows
        if token_leg["owner"] is not None and row["owner"] == token_leg["owner"]
    ]
    direct = [
        row for row in quote_rows if row["owner"] == pool or row["address"] == pool
    ]
    candidates = same_owner or direct
    if not candidates:
        # Last-resort parity with the established swap decoder.  This is safe
        # only for a transaction explicitly referencing the watched pool.
        changed = [row for row in quote_rows if abs(float(row["delta"])) > 1e-15]
        non_signer = [row for row in changed if row["owner"] not in signers]
        candidates = non_signer or changed
    if not candidates:
        return None, "missing_quote_pool_leg"
    quote_leg = max(
        candidates,
        key=lambda row: (
            abs(float(row["delta"])),
            float(row["pre"]),
            float(row["post"]),
        ),
    )
    if not include_unchanged and (
        abs(float(token_leg["delta"])) <= 1e-15
        and abs(float(quote_leg["delta"])) <= 1e-15
    ):
        return None, "unchanged_pool_state"
    return PoolState(
        signature=str(signature),
        mint=mint,
        pool=pool,
        block_time=int(block_time),
        slot=int(transaction.get("slot") or 0),
        quote_mint=quote_mint,
        token_reserve=max(0.0, float(token_leg["post"])),
        quote_reserve=max(0.0, float(quote_leg["post"])),
    ), "decoded_pool_state"


def decode_swap_with_reason(
    transaction: dict[str, Any], mint: str, pool: str, quote_mint: str
) -> tuple[Swap | None, str]:
    # Upstream discovery represents native SOL pools with the System Program
    # sentinel.  PumpSwap settles those legs through wrapped-SOL token
    # accounts, so token-balance decoding must use the canonical WSOL mint.
    # Keep this normalization at the decoder boundary so historical and live
    # callers cannot accidentally diverge.
    quote_mint = normalize_quote_mint(quote_mint)
    signature = transaction_signature(transaction)
    block_time = transaction.get("blockTime")
    if not signature:
        return None, "missing_signature"
    if block_time is None:
        return None, "missing_block_time"
    if transaction.get("meta", {}).get("err") is not None:
        return None, "failed_transaction"
    signers = signer_keys(transaction)
    token_leg = choose_pool_leg(token_deltas(transaction, mint), pool, signers)
    if token_leg is None:
        return None, "missing_token_pool_leg"
    quote_leg = choose_quote_leg(
        token_deltas(transaction, quote_mint), token_leg, signers
    )
    if quote_leg is None:
        return None, "missing_quote_pool_leg"
    token_delta = float(token_leg["delta"])
    quote_delta = float(quote_leg["delta"])
    buy = token_delta < 0 and quote_delta > 0
    sell = token_delta > 0 and quote_delta < 0
    if not (buy or sell):
        return None, "non_swap_flow"
    token_amount = abs(token_delta)
    quote_amount = abs(quote_delta)
    if token_amount <= 0 or quote_amount <= 0:
        return None, "nonpositive_swap_amount"
    post_token = float(token_leg["post"])
    post_quote = float(quote_leg["post"])
    pool_price = post_quote / post_token if post_token > 0 and post_quote > 0 else None
    pre_token = float(token_leg["pre"])
    pre_quote = float(quote_leg["pre"])
    pool_mid_price = (
        (pre_quote / pre_token + post_quote / post_token) / 2.0
        if pre_token > 0 and pre_quote > 0 and post_token > 0 and post_quote > 0
        else pool_price
    )
    return Swap(
        signature=str(signature),
        mint=mint,
        pool=pool,
        block_time=int(block_time),
        slot=int(transaction.get("slot") or 0),
        side="buy" if buy else "sell",
        token_amount=token_amount,
        quote_mint=quote_mint,
        quote_amount=quote_amount,
        execution_price_quote=quote_amount / token_amount,
        pool_price_quote=pool_price,
        pool_mid_price_quote=pool_mid_price,
        pool_token_reserve=post_token,
        pool_quote_reserve=post_quote,
        trader=trader_from_deltas(transaction, mint, token_delta, token_leg["owner"]),
    ), "decoded_swap"
