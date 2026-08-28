#!/usr/bin/env python3
"""Fetch exact Helius pages into an immutable, resumable raw spool.

Network fetching is intentionally separated from decoding and SQLite row
materialization.  Each response page is written atomically with a checksum and
pagination metadata.  Existing pages already committed to SQLite remain the
prefix of a window; the spool starts at the next saved pagination token.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import threading
import zlib
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Sequence

import zstandard as zstd

from backfill_daily import RpcClient, day_window, descending_dates
from decode_enrichment_windows import (
    CreditBudget,
    PAGE_LIMIT,
    RPC_CREDITS_PER_REQUEST,
    RpcCreditBudgetExceeded,
    transaction_signature,
)
from ml_db import connect
from probe_pump_migrations_helius import get_api_key


DEFAULT_DB = Path("data/ml_universe/universe.sqlite")
DEFAULT_SPOOL = Path("data/ml_universe/raw_page_spool")
MAX_WORKERS = 256
SPOOL_VERSION = "helius-full-page-v1"
DEFAULT_COMPRESSION_CODEC = "zstd-json-v1"
MIN_FREE_DISK_BYTES = 15 * 1024**3
COMPRESSION_STATE = threading.local()


def zstd_compressor() -> zstd.ZstdCompressor:
    compressor = getattr(COMPRESSION_STATE, "compressor", None)
    if compressor is None:
        compressor = zstd.ZstdCompressor(level=6)
        COMPRESSION_STATE.compressor = compressor
    return compressor


def zstd_decompressor() -> zstd.ZstdDecompressor:
    decompressor = getattr(COMPRESSION_STATE, "decompressor", None)
    if decompressor is None:
        decompressor = zstd.ZstdDecompressor()
        COMPRESSION_STATE.decompressor = decompressor
    return decompressor


@dataclass(frozen=True)
class Window:
    id: int
    mint: str
    pool: str
    start_epoch: int
    end_epoch_exclusive: int
    db_pages: int
    db_transactions: int
    db_token: str | None


@dataclass(frozen=True)
class PageMeta:
    window_id: int
    page_ordinal: int
    request_token: str | None
    response_token: str | None
    transactions_received: int
    first_block_time: int | None
    last_block_time: int | None
    rpc_credits: int
    compressed_bytes: int
    sha256: str
    data_file: str
    compression_codec: str = "zlib-json-v1"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--spool-dir", type=Path, default=DEFAULT_SPOOL)
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--workers", type=int, default=96)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--retries", type=int, default=5)
    parser.add_argument("--max-rpc-credits", type=int)
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def safe_policy(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)


def window_dir(root: Path, policy: str, window_id: int) -> Path:
    return root / safe_policy(policy) / str(window_id)


def page_paths(directory: Path, ordinal: int) -> tuple[Path, Path]:
    stem = f"{ordinal:08d}"
    return directory / f"{stem}.json.zst", directory / f"{stem}.meta.json"


def atomic_write(path: Path, payload: bytes, *, durable: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with temporary.open("wb") as handle:
        handle.write(payload)
        handle.flush()
        if durable:
            os.fsync(handle.fileno())
    os.replace(temporary, path)


def encode_page(transactions: Sequence[dict[str, Any]]) -> bytes:
    raw = json.dumps(
        {"version": SPOOL_VERSION, "transactions": transactions},
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    # On real pilot pages zstd-6 was about 32% smaller than zlib-6 while still
    # compressing much faster than the network can deliver pages.
    return zstd_compressor().compress(raw)


def decode_page_bytes(compressed: bytes, codec: str) -> dict[str, Any]:
    if codec == "zstd-json-v1":
        raw = zstd_decompressor().decompress(compressed)
    elif codec == "zlib-json-v1":
        raw = zlib.decompress(compressed)
    else:
        raise RuntimeError(f"unsupported spool compression codec: {codec}")
    return json.loads(raw)


def load_meta(path: Path) -> PageMeta:
    return PageMeta(**json.loads(path.read_text()))


def verify_spooled_page(directory: Path, meta: PageMeta) -> None:
    load_verified_spooled_page(directory, meta)


def load_verified_spooled_page(
    directory: Path,
    meta: PageMeta,
) -> dict[str, Any]:
    """Read, authenticate, and decode a committed page exactly once.

    Archive consumers previously called ``verify_spooled_page`` and then read
    the payload a second time for decoding.  Returning the already-decoded
    payload keeps the same validation contract without doubling external-drive
    I/O.
    """
    _compressed, payload = read_verified_spooled_page(directory, meta)
    return payload


def read_verified_spooled_page(
    directory: Path,
    meta: PageMeta,
) -> tuple[bytes, dict[str, Any]]:
    """Return authenticated compressed bytes and their decoded payload."""
    data_path = directory / meta.data_file
    compressed = data_path.read_bytes()
    if len(compressed) != meta.compressed_bytes:
        raise RuntimeError(f"spool size mismatch: {data_path}")
    if hashlib.sha256(compressed).hexdigest() != meta.sha256:
        raise RuntimeError(f"spool checksum mismatch: {data_path}")
    payload = decode_page_bytes(compressed, meta.compression_codec)
    if payload.get("version") != SPOOL_VERSION:
        raise RuntimeError(f"unsupported spool version: {data_path}")
    if len(payload.get("transactions") or []) != meta.transactions_received:
        raise RuntimeError(f"spool transaction count mismatch: {data_path}")
    return compressed, payload


def existing_spool_prefix(
    directory: Path,
    window: Window,
) -> tuple[int, int, str | None, bool]:
    """Return next ordinal, spooled tx count, token and completion state."""
    ordinal = window.db_pages
    transactions = 0
    token = window.db_token
    while True:
        _, meta_path = page_paths(directory, ordinal)
        if not meta_path.exists():
            break
        meta = load_meta(meta_path)
        if meta.window_id != window.id or meta.page_ordinal != ordinal:
            raise RuntimeError(f"wrong spool metadata at {meta_path}")
        if meta.request_token != token:
            raise RuntimeError(f"broken spool token chain at {meta_path}")
        verify_spooled_page(directory, meta)
        transactions += meta.transactions_received
        token = meta.response_token
        ordinal += 1
        if token is None:
            return ordinal, transactions, token, True
    # A data file without its atomic metadata commit is incomplete and safe to
    # overwrite. A missing data file with committed metadata is corruption.
    data_path, _ = page_paths(directory, ordinal)
    for orphan in (data_path, directory / f"{ordinal:08d}.json.zlib"):
        if orphan.exists():
            orphan.unlink()
    return ordinal, transactions, token, False


def load_windows(
    db_path: Path,
    policy: str,
    lower: int,
    upper: int,
) -> list[Window]:
    conn = connect(db_path)
    rows = conn.execute(
        """
        SELECT w.id,w.mint,w.pool,w.start_epoch,w.end_epoch_exclusive,
               COALESCE(s.pages,0) AS db_pages,
               COALESCE(s.transactions_fetched,0) AS db_transactions,
               s.pagination_token AS db_token
        FROM enrichment_windows w
        JOIN graduated_mints g ON g.mint=w.mint
        LEFT JOIN enrichment_window_scans s ON s.window_id=w.id
        WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
          AND COALESCE(s.status,'pending')!='complete'
        ORDER BY w.priority DESC,w.trigger_epoch,w.id
        """,
        (policy, lower, upper),
    ).fetchall()
    conn.close()
    return [Window(**dict(row)) for row in rows]


def validate_transactions(transactions: Sequence[dict[str, Any]], window: Window) -> None:
    signatures: list[str] = []
    order: list[tuple[int, int, int]] = []
    for transaction in transactions:
        signature = transaction_signature(transaction)
        block_time = transaction.get("blockTime")
        if not signature or block_time is None:
            raise RuntimeError("RPC transaction missing signature/blockTime")
        timestamp = int(block_time)
        if not window.start_epoch <= timestamp < window.end_epoch_exclusive:
            raise RuntimeError(f"transaction {signature} outside enrichment window")
        signatures.append(str(signature))
        order.append(
            (
                timestamp,
                int(transaction.get("slot") or 0),
                (
                    int(transaction["transactionIndex"])
                    if transaction.get("transactionIndex") is not None
                    else -1
                ),
            )
        )
    if len(signatures) != len(set(signatures)):
        raise RuntimeError("RPC returned duplicate signatures within page")
    if order != sorted(order):
        raise RuntimeError("RPC page is not in causal ascending order")


def commit_page(
    directory: Path,
    window: Window,
    ordinal: int,
    request_token: str | None,
    response_token: str | None,
    transactions: Sequence[dict[str, Any]],
    credits: int,
) -> PageMeta:
    directory.mkdir(parents=True, exist_ok=True)
    free_bytes = shutil.disk_usage(directory.parent).free
    if free_bytes < MIN_FREE_DISK_BYTES:
        raise RuntimeError(
            f"spool disk guard: only {free_bytes / 1024**3:.1f} GiB free"
        )
    compressed = encode_page(transactions)
    data_path, meta_path = page_paths(directory, ordinal)
    block_times = [int(row["blockTime"]) for row in transactions]
    meta = PageMeta(
        window_id=window.id,
        page_ordinal=ordinal,
        request_token=request_token,
        response_token=response_token,
        transactions_received=len(transactions),
        first_block_time=min(block_times) if block_times else None,
        last_block_time=max(block_times) if block_times else None,
        rpc_credits=credits,
        compressed_bytes=len(compressed),
        sha256=hashlib.sha256(compressed).hexdigest(),
        data_file=data_path.name,
        compression_codec=DEFAULT_COMPRESSION_CODEC,
    )
    atomic_write(data_path, compressed)
    # The data payload is durable before metadata becomes visible. Losing an
    # un-fsynced metadata rename on power failure merely leaves an orphan data
    # file that resume safely overwrites; it cannot mark a missing page valid.
    atomic_write(
        meta_path,
        json.dumps(meta.__dict__, sort_keys=True, separators=(",", ":")).encode(),
        durable=False,
    )
    return meta


def fetch_window(
    window: Window,
    directory: Path,
    rpc: RpcClient,
    budget: CreditBudget,
) -> dict[str, Any]:
    ordinal, prior_transactions, token, complete = existing_spool_prefix(directory, window)
    if complete:
        return {
            "window_id": window.id,
            "status": "spooled",
            "pages": ordinal - window.db_pages,
            "transactions": prior_transactions,
            "resumed": True,
        }
    start_ordinal = ordinal
    fetched = prior_transactions
    try:
        while True:
            options: dict[str, Any] = {
                "transactionDetails": "full",
                "sortOrder": "asc",
                "limit": PAGE_LIMIT,
                "commitment": "finalized",
                "encoding": "jsonParsed",
                "maxSupportedTransactionVersion": 0,
                "filters": {
                    "blockTime": {"gte": window.start_epoch, "lt": window.end_epoch_exclusive},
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
                return {"window_id": window.id, "status": "global_budget"}
            except Exception:
                budget.end_request_group()
                raise
            credits = budget.end_request_group()
            if not isinstance(result, dict):
                raise RuntimeError("RPC result is not an object")
            transactions = result.get("data") or []
            if not isinstance(transactions, list) or len(transactions) > PAGE_LIMIT:
                raise RuntimeError("RPC returned invalid transaction page")
            next_token = result.get("paginationToken")
            if not transactions and next_token:
                raise RuntimeError("RPC returned empty page with continuation token")
            if next_token == token and next_token is not None:
                raise RuntimeError("RPC repeated pagination token")
            validate_transactions(transactions, window)
            commit_page(directory, window, ordinal, token, next_token, transactions, credits)
            fetched += len(transactions)
            ordinal += 1
            token = next_token
            if token is None:
                return {
                    "window_id": window.id,
                    "status": "spooled",
                    "pages": ordinal - start_ordinal,
                    "transactions": fetched,
                    "resumed": start_ordinal != window.db_pages,
                }
    except Exception as exc:
        return {"window_id": window.id, "status": "error", "error": str(exc)}


def main() -> int:
    args = parse_args()
    if not 1 <= args.workers <= MAX_WORKERS:
        raise SystemExit(f"workers must be between 1 and {MAX_WORKERS}")
    ranges = [day_window(value, args.timezone) for value in descending_dates(args.start_date, args.days)]
    lower = min(row.start_epoch for row in ranges)
    upper = max(row.end_epoch_exclusive for row in ranges)
    windows = load_windows(args.ml_db, args.policy_version, lower, upper)
    summary = {
        "policy_version": args.policy_version,
        "windows": len(windows),
        "workers": args.workers,
        "execute": args.execute,
        "rpc_credits_per_request": RPC_CREDITS_PER_REQUEST,
    }
    if not args.execute:
        print(json.dumps(summary, sort_keys=True))
        return 0
    if args.max_rpc_credits is not None and args.max_rpc_credits <= 0:
        raise SystemExit("--max-rpc-credits must be positive when provided")
    api_key = get_api_key()
    if not api_key:
        raise SystemExit("Helius API key is required")
    budget = CreditBudget(args.max_rpc_credits)
    rpc = RpcClient(api_key, args.timeout, args.retries, before_request=budget.charge_attempt)
    counts: dict[str, int] = {}
    errors = 0
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        future_map = {
            executor.submit(
                fetch_window,
                window,
                window_dir(args.spool_dir, args.policy_version, window.id),
                rpc,
                budget,
            ): window.id
            for window in windows
        }
        for future in as_completed(future_map):
            result = future.result()
            status = str(result.get("status"))
            counts[status] = counts.get(status, 0) + 1
            errors += status not in {"spooled"}
            print(json.dumps(result, sort_keys=True), flush=True)
    print(
        json.dumps(
            {
                **summary,
                "status_counts": counts,
                "rpc_credits_spent": budget.spent,
            },
            sort_keys=True,
        ),
        flush=True,
    )
    return int(errors > 0)


if __name__ == "__main__":
    raise SystemExit(main())
