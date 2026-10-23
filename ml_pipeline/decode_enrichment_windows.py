#!/usr/bin/env python3
"""Fetch, compress, and normalize exact transactions for planned windows.

Safety defaults:

* Without ``--execute`` this performs no network calls or database writes.
* Execution requires an explicit positive ``--max-rpc-credits``.
* Progress is checkpointed after every page and can be resumed idempotently.
* Worker count is bounded and one process-wide credit budget gates requests.
"""

from __future__ import annotations

# Keep direct scripts and PYTHONPATH=ml_pipeline imports working.
if __package__ in (None, ""):
    import sys as _sys
    from pathlib import Path as _Path
    _root = str(_Path(__file__).resolve().parents[1])
    if _root not in _sys.path:
        _sys.path.insert(0, _root)

from core.readers.retained import transaction_signature

import argparse
import json
import sqlite3
import threading
import zlib
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed

from backfill_daily import RpcClient, day_window, descending_dates
from ml_db import connect
from probe_pump_migrations_helius import get_api_key


DEFAULT_DB = Path("data/ml_universe/universe.sqlite")
DECODER_VERSION = "pool_balance_delta_v2_native_sol_normalized"
SWAP_DECODER_PROJECTION_VERSION = "swap-decoder-input-v1"
WSOL_MINT = "So11111111111111111111111111111111111111112"
NATIVE_SOL_SENTINEL = "11111111111111111111111111111111"
# Business-plan historical backfills are network-bound. Keep a generous CLI
# ceiling so separate coin/window streams can overlap while each window still
# paginates causally in order.
MAX_WORKERS = 128
# Helius permits at most 100 records when transactionDetails="full" and bills
# getTransactionsForAddress per request, regardless of the number returned.
PAGE_LIMIT = 100
RPC_CREDITS_PER_REQUEST = 50
UTC = timezone.utc
DB_WRITE_LOCK = threading.Lock()


@dataclass(frozen=True)
class PlannedWindow:
    id: int
    mint: str
    pool: str
    quote_mint: str
    start_epoch: int
    end_epoch_exclusive: int
    estimated_transactions: int
    priority: int
    pagination_token: str | None
    transactions_fetched: int
    pages: int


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


class CreditBudget:
    def __init__(self, maximum: int | None) -> None:
        self.maximum = maximum
        self.spent = 0
        self._lock = threading.Lock()
        self._thread = threading.local()

    def begin_request_group(self) -> None:
        self._thread.group_credits = 0

    def charge_attempt(self) -> None:
        with self._lock:
            if (
                self.maximum is not None
                and self.spent + RPC_CREDITS_PER_REQUEST > self.maximum
            ):
                raise RpcCreditBudgetExceeded
            self.spent += RPC_CREDITS_PER_REQUEST
        self._thread.group_credits = (
            int(getattr(self._thread, "group_credits", 0)) + RPC_CREDITS_PER_REQUEST
        )

    def end_request_group(self) -> int:
        value = int(getattr(self._thread, "group_credits", 0))
        self._thread.group_credits = 0
        return value


class RpcCreditBudgetExceeded(RuntimeError):
    pass


def normalize_quote_mint(quote_mint: str) -> str:
    """Map the discovery-layer native-SOL sentinel to its token-balance mint."""
    return WSOL_MINT if quote_mint == NATIVE_SOL_SENTINEL else quote_mint


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--start-date", type=date.fromisoformat)
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-windows", type=int)
    parser.add_argument(
        "--window-id",
        type=int,
        help="Restrict the run to one exact enrichment window (pilot/debug use).",
    )
    parser.add_argument("--max-rpc-credits", type=int)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--retries", type=int, default=5)
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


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
    for key in transaction.get("transaction", {}).get("message", {}).get("accountKeys") or []:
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
    return max(non_signer or changed, key=lambda row: abs(float(row["delta"])), default=None)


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
    transaction: dict[str, Any], mint: str, token_pool_delta: float, pool_owner: str | None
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
    transaction: dict[str, Any], mint: str, pool: str, quote_mint: str,
    *, include_unchanged: bool = False,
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
    direct_tokens = [row for row in token_rows if row["owner"] == pool or row["address"] == pool]
    token_leg = (max(direct_tokens, key=lambda row: (abs(float(row["delta"])), float(row["post"])))
                 if direct_tokens else choose_pool_leg(token_rows, pool, signers))
    if token_leg is None:
        return None, "missing_token_pool_leg"

    # Unlike swap decoding, the quote leg may move in the same direction or
    # remain unchanged.  Prefer the vault sharing the token-vault authority;
    # PumpSwap vaults use this relationship even when neither vault address is
    # the pool account itself.
    same_owner = [
        row for row in quote_rows
        if token_leg["owner"] is not None and row["owner"] == token_leg["owner"]
    ]
    direct = [row for row in quote_rows if row["owner"] == pool or row["address"] == pool]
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
    quote_leg = choose_quote_leg(token_deltas(transaction, quote_mint), token_leg, signers)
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


def compress_transaction(transaction: dict[str, Any]) -> tuple[bytes, int]:
    raw = json.dumps(transaction, separators=(",", ":"), sort_keys=True).encode()
    return zlib.compress(raw, level=6), len(raw)


def load_windows(
    conn: sqlite3.Connection,
    policy_version: str,
    limit: int | None,
    migration_start_epoch: int | None = None,
    migration_end_epoch_exclusive: int | None = None,
    window_id: int | None = None,
) -> list[PlannedWindow]:
    sql = """
        SELECT w.id, w.mint, w.pool, COALESCE(g.quote_mint, ?) AS quote_mint,
               w.start_epoch, w.end_epoch_exclusive, w.estimated_transactions,
               w.priority,
               s.pagination_token, COALESCE(s.transactions_fetched, 0) AS transactions_fetched,
               COALESCE(s.pages, 0) AS pages
        FROM enrichment_windows w
        JOIN graduated_mints g ON g.mint=w.mint
        LEFT JOIN enrichment_window_scans s ON s.window_id=w.id
        WHERE w.policy_version=?
          AND COALESCE(s.status, 'pending') IN ('pending', 'running', 'retry', 'complete_budget')
    """
    params: list[Any] = [WSOL_MINT, policy_version]
    if migration_start_epoch is not None:
        sql += " AND g.migrated_epoch>=?"
        params.append(migration_start_epoch)
    if migration_end_epoch_exclusive is not None:
        sql += " AND g.migrated_epoch<?"
        params.append(migration_end_epoch_exclusive)
    if window_id is not None:
        sql += " AND w.id=?"
        params.append(window_id)
    sql += " ORDER BY w.priority DESC, w.trigger_epoch, w.id"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    return [PlannedWindow(**dict(row)) for row in conn.execute(sql, params)]


def initialize_scan(conn: sqlite3.Connection, window_id: int) -> None:
    with conn:
        conn.execute(
            """
            INSERT INTO enrichment_window_scans (window_id, status)
            VALUES (?, 'pending') ON CONFLICT(window_id) DO NOTHING
            """,
            (window_id,),
        )


def prior_pagination_tokens(conn: sqlite3.Connection, window_id: int) -> set[str]:
    """Return every persisted token so a resumed scan cannot enter a token loop."""
    result: set[str] = set()
    for row in conn.execute(
        """
        SELECT request_token, response_token
        FROM enrichment_window_pages WHERE window_id=?
        """,
        (window_id,),
    ):
        result.update(str(value) for value in row if value)
    return result


def store_page(
    db_path: Path,
    window: PlannedWindow,
    transactions: Sequence[dict[str, Any]],
    swaps: Sequence[Swap],
    decode_reasons: dict[str, str],
    page_ordinal: int,
    request_token: str | None,
    pagination_token: str | None,
    credits: int,
    complete: bool,
) -> None:
    conn = connect(db_path)
    now = datetime.now(UTC).isoformat()
    swap_by_signature = {row.signature: row for row in swaps}
    with DB_WRITE_LOCK, conn:
        for transaction in transactions:
            signature = transaction_signature(transaction)
            block_time = transaction.get("blockTime")
            if not signature or block_time is None:
                raise RuntimeError("validated transaction lost signature/blockTime before storage")
            blob, raw_size = compress_transaction(transaction)
            conn.execute(
                """
                INSERT OR IGNORE INTO exact_transactions (
                    signature, mint, pool, block_time, slot, transaction_index, succeeded,
                    raw_codec, raw_bytes, compressed_bytes, raw_blob
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'zlib-json-v1', ?, ?, ?)
                """,
                (
                    signature,
                    window.mint,
                    window.pool,
                    int(block_time),
                    int(transaction.get("slot") or 0),
                    (
                        int(transaction["transactionIndex"])
                        if transaction.get("transactionIndex") is not None
                        else -1
                    ),
                    int(transaction.get("meta", {}).get("err") is None),
                    raw_size,
                    len(blob),
                    sqlite3.Binary(blob),
                ),
            )
            membership = conn.execute(
                "INSERT OR IGNORE INTO enrichment_window_transactions (window_id, signature) VALUES (?, ?)",
                (window.id, signature),
            )
            if membership.rowcount != 1:
                raise RuntimeError(
                    f"duplicate signature {signature} encountered across pages for window {window.id}"
                )
            reason = decode_reasons[str(signature)]
            audit_status = (
                "decoded_swap"
                if reason == "decoded_swap"
                else ("not_swap" if reason == "non_swap_flow" else "unsupported")
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO exact_transaction_decode_audits (
                    signature, mint, decoder_version, status, reason
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    signature,
                    window.mint,
                    DECODER_VERSION,
                    audit_status,
                    reason,
                ),
            )
            swap = swap_by_signature.get(str(signature))
            if swap:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO exact_swaps (
                        signature, mint, pool, block_time, slot, side,
                        token_amount, quote_mint, quote_amount,
                        execution_price_quote, pool_price_quote, trader, decoder_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        swap.signature, swap.mint, swap.pool, swap.block_time, swap.slot,
                        swap.side, swap.token_amount, swap.quote_mint, swap.quote_amount,
                        swap.execution_price_quote, swap.pool_price_quote, swap.trader,
                        DECODER_VERSION,
                    ),
                )
        block_times = [int(row["blockTime"]) for row in transactions]
        conn.execute(
            """
            INSERT INTO enrichment_window_pages (
                window_id, page_ordinal, request_token, response_token,
                transactions_received, first_block_time, last_block_time, rpc_credits
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                window.id,
                page_ordinal,
                request_token,
                pagination_token,
                len(transactions),
                min(block_times) if block_times else None,
                max(block_times) if block_times else None,
                credits,
            ),
        )
        status = "complete" if complete else "running"
        conn.execute(
            """
            UPDATE enrichment_window_scans SET
                pagination_token=?, pages=pages+1,
                transactions_fetched=transactions_fetched+?,
                decoded_swaps=decoded_swaps+?, rpc_credits=rpc_credits+?,
                status=?, started_at_utc=COALESCE(started_at_utc, ?),
                completed_at_utc=CASE WHEN ? THEN ? ELSE completed_at_utc END,
                last_error=NULL,
                updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE window_id=?
            """,
            (
                pagination_token,
                len(transactions),
                len(swaps),
                credits,
                status,
                now,
                int(complete),
                now,
                window.id,
            ),
        )
        conn.execute(
            "UPDATE enrichment_windows SET status=?, updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
            (status, window.id),
        )
    conn.close()


def mark_error(db_path: Path, window_id: int, error: str) -> None:
    conn = connect(db_path)
    with DB_WRITE_LOCK, conn:
        conn.execute(
            """
            UPDATE enrichment_window_scans SET status='retry', last_error=?,
                updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE window_id=?
            """,
            (error[:2_000], window_id),
        )
        conn.execute("UPDATE enrichment_windows SET status='retry' WHERE id=?", (window_id,))
    conn.close()


def fetch_window(
    db_path: Path,
    rpc: RpcClient,
    window: PlannedWindow,
    budget: CreditBudget,
) -> dict[str, Any]:
    conn = connect(db_path)
    initialize_scan(conn, window.id)
    seen_tokens = prior_pagination_tokens(conn, window.id)
    conn.close()
    token = window.pagination_token
    fetched = window.transactions_fetched
    total_swaps = 0
    pages = 0
    if token:
        seen_tokens.add(token)
    try:
        while True:
            limit = PAGE_LIMIT
            options: dict[str, Any] = {
                "transactionDetails": "full",
                "sortOrder": "asc",
                "limit": limit,
                "commitment": "finalized",
                "encoding": "jsonParsed",
                "maxSupportedTransactionVersion": 0,
                "filters": {
                    "blockTime": {
                        "gte": window.start_epoch,
                        "lt": window.end_epoch_exclusive,
                    },
                    "status": "succeeded",
                    "tokenTransfer": {"mint": window.mint},
                },
            }
            if token:
                options["paginationToken"] = token
            budget.begin_request_group()
            try:
                result = rpc.call("getTransactionsForAddress", [window.pool, options]) or {}
            except RpcCreditBudgetExceeded:
                budget.end_request_group()
                return {"window_id": window.id, "status": "global_budget", "transactions": fetched}
            except Exception:
                budget.end_request_group()
                raise
            actual_credits = budget.end_request_group()
            if not isinstance(result, dict):
                raise RuntimeError("RPC result is not an object")
            transactions = result.get("data") or []
            if not isinstance(transactions, list):
                raise RuntimeError("RPC data is not a transaction list")
            if len(transactions) > limit:
                raise RuntimeError(
                    f"RPC returned {len(transactions)} transactions for limit {limit}"
                )
            next_token = result.get("paginationToken")
            if not transactions and next_token:
                raise RuntimeError("RPC returned an empty page with a continuation token")
            if next_token and next_token in seen_tokens:
                raise RuntimeError("RPC repeated a pagination token")
            signatures: list[str] = []
            order_keys: list[tuple[int, int, int]] = []
            for transaction in transactions:
                signature = transaction_signature(transaction)
                block_time = transaction.get("blockTime")
                if not signature or block_time is None:
                    raise RuntimeError("RPC returned a transaction without signature/blockTime")
                block_time = int(block_time)
                if not window.start_epoch <= block_time < window.end_epoch_exclusive:
                    raise RuntimeError(
                        f"transaction {signature} blockTime {block_time} outside window"
                    )
                signatures.append(str(signature))
                order_keys.append(
                    (
                        block_time,
                        int(transaction.get("slot") or 0),
                        (
                            int(transaction["transactionIndex"])
                            if transaction.get("transactionIndex") is not None
                            else -1
                        ),
                    )
                )
            if len(signatures) != len(set(signatures)):
                raise RuntimeError("RPC returned duplicate signatures within one page")
            if order_keys != sorted(order_keys):
                raise RuntimeError("RPC ascending page is not ordered causally")
            swaps: list[Swap] = []
            decode_reasons: dict[str, str] = {}
            for transaction in transactions:
                swap, reason = decode_swap_with_reason(
                    transaction, window.mint, window.pool, window.quote_mint
                )
                signature = str(transaction_signature(transaction))
                decode_reasons[signature] = reason
                if swap is not None:
                    swaps.append(swap)
            fetched += len(transactions)
            total_swaps += len(swaps)
            pages += 1
            complete = next_token is None
            store_page(
                db_path,
                window,
                transactions,
                swaps,
                decode_reasons,
                window.pages + pages - 1,
                token,
                next_token,
                actual_credits,
                complete,
            )
            token = next_token
            if token:
                seen_tokens.add(token)
            if complete:
                return {
                    "window_id": window.id,
                    "status": "complete",
                    "transactions": fetched,
                    "swaps": total_swaps,
                    "pages": pages,
                }
    except Exception as exc:
        mark_error(db_path, window.id, str(exc))
        return {"window_id": window.id, "status": "retry", "error": str(exc)}


def dry_run_summary(windows: Sequence[PlannedWindow], policy_version: str) -> dict[str, Any]:
    remaining = [max(0, row.estimated_transactions - row.transactions_fetched) for row in windows]
    remaining_requests = sum(
        (value + PAGE_LIMIT - 1) // PAGE_LIMIT for value in remaining if value > 0
    )
    return {
        "policy_version": policy_version,
        "windows_ready": len(windows),
        "estimated_remaining_transactions": sum(remaining),
        "estimated_rpc_requests": remaining_requests,
        "rpc_credits_per_request": RPC_CREDITS_PER_REQUEST,
        "estimated_rpc_credits": remaining_requests * RPC_CREDITS_PER_REQUEST,
        "window_transaction_caps_enforced": False,
        "execute": False,
        "helius_credits_spent": 0,
    }


def main() -> int:
    args = parse_args()
    if not 1 <= args.workers <= MAX_WORKERS:
        raise SystemExit(f"workers must be between 1 and {MAX_WORKERS}")
    if args.days <= 0:
        raise SystemExit("--days must be positive")
    migration_start_epoch: int | None = None
    migration_end_epoch_exclusive: int | None = None
    if args.start_date:
        ranges = [
            day_window(value, args.timezone)
            for value in descending_dates(args.start_date, args.days)
        ]
        migration_start_epoch = min(row.start_epoch for row in ranges)
        migration_end_epoch_exclusive = max(row.end_epoch_exclusive for row in ranges)
    conn = connect(args.ml_db)
    windows = load_windows(
        conn,
        args.policy_version,
        args.max_windows,
        migration_start_epoch,
        migration_end_epoch_exclusive,
        args.window_id,
    )
    conn.close()
    if not args.execute:
        print(json.dumps(dry_run_summary(windows, args.policy_version), sort_keys=True))
        return 0
    if args.max_rpc_credits is None or args.max_rpc_credits <= 0:
        raise SystemExit("--execute requires a positive --max-rpc-credits safety bound")
    if not windows:
        print(json.dumps({"windows": 0, "status": "nothing_to_do", "credits": 0}))
        return 0

    budget = CreditBudget(args.max_rpc_credits)
    api_key = get_api_key()
    if not api_key:
        raise SystemExit(
            "HELIUS_API_KEY, HELIUS_RPC_URL, SOLANA_RPC_URL, or SOLANA_WSS_URL is required"
        )
    rpc = RpcClient(
        api_key,
        timeout=args.timeout,
        retries=args.retries,
        before_request=budget.charge_attempt,
    )
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(fetch_window, args.ml_db, rpc, row, budget) for row in windows]
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            print(json.dumps(result, sort_keys=True), flush=True)
    summary = {
        "policy_version": args.policy_version,
        "windows_attempted": len(results),
        "status_counts": {
            status: sum(row.get("status") == status for row in results)
            for status in sorted({str(row.get("status")) for row in results})
        },
        "transactions_fetched": sum(int(row.get("transactions", 0)) for row in results),
        "decoded_swaps": sum(int(row.get("swaps", 0)) for row in results),
        "rpc_credits_spent": budget.spent,
        "rpc_credit_limit": budget.maximum,
    }
    print(json.dumps(summary, sort_keys=True))
    accepted = {"complete"}
    return int(any(row.get("status") not in accepted for row in results))


if __name__ == "__main__":
    raise SystemExit(main())
