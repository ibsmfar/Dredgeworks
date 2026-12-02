#!/usr/bin/env python3
"""Fetch exact Helius pages into a crash-safe append-only day shard.

Each window still paginates serially and validates every response before its
cursor advances. Independent windows fetch concurrently; compression and
sequential archive writes are separated by a bounded queue. A page is reported
as committed only after its checksummed shard record and checkpoint are fsynced.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import signal
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

from backfill_daily import RpcClient, day_window
from decode_enrichment_windows import (
    PAGE_LIMIT,
    RPC_CREDITS_PER_REQUEST,
    CreditBudget,
    RpcCreditBudgetExceeded,
    SWAP_DECODER_PROJECTION_VERSION,
    project_transaction_for_swap_decoder,
)
from ml_db import connect
from probe_pump_migrations_helius import get_api_key
from sharded_spool_v3 import FORMAT_VERSION, BoundedShardPipeline, ShardWriter
from legacy_completion_snapshot import load_snapshot
from spool_enrichment_pages import (
    DEFAULT_DB,
    MAX_WORKERS,
    MIN_FREE_DISK_BYTES,
    Window,
    load_windows,
    validate_transactions,
)

DEFAULT_SPOOL = Path("data/ml_universe/raw_sharded_spool")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--spool-dir", type=Path, default=DEFAULT_SPOOL)
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--workers", type=int, default=64)
    parser.add_argument("--compression-workers", type=int, default=8)
    parser.add_argument("--queue-pages", type=int, default=64)
    parser.add_argument("--commit-pages", type=int, default=16)
    parser.add_argument("--commit-interval-seconds", type=float, default=0.5)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--retries", type=int, default=5)
    parser.add_argument("--max-rpc-credits", type=int)
    parser.add_argument("--window-id", type=int)
    parser.add_argument(
        "--skip-window-ids",
        type=Path,
        help="Committed legacy completion snapshot; completed IDs are not refetched.",
    )
    parser.add_argument(
        "--include-window-ids",
        type=Path,
        help=(
            "Committed legacy completion snapshot; refetch exactly these IDs "
            "from ordinal zero into the shard."
        ),
    )
    parser.add_argument(
        "--refetch-complete",
        action="store_true",
        help="Pilot only: refetch one completed window from ordinal zero.",
    )
    parser.add_argument(
        "--compact-decoder-fields",
        action="store_true",
        help=(
            "Archive only the causal transaction fields required by the swap "
            "decoder; this is not a generic raw-transaction archive."
        ),
    )
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def safe_policy(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)


def shard_directory(root: Path, policy: str) -> Path:
    return root / safe_policy(policy)


def load_one_window(
    db_path: Path,
    policy: str,
    window_id: int,
    *,
    refetch_complete: bool,
) -> Window:
    conn = connect(db_path)
    row = conn.execute(
        """
        SELECT w.id,w.mint,w.pool,w.start_epoch,w.end_epoch_exclusive,
               COALESCE(s.pages,0) AS db_pages,
               COALESCE(s.transactions_fetched,0) AS db_transactions,
               s.pagination_token AS db_token
        FROM enrichment_windows w
        LEFT JOIN enrichment_window_scans s ON s.window_id=w.id
        WHERE w.id=? AND w.policy_version=?
        """,
        (window_id, policy),
    ).fetchone()
    conn.close()
    if row is None:
        raise RuntimeError(f"unknown enrichment window {window_id}")
    values = dict(row)
    if refetch_complete:
        values.update(db_pages=0, db_transactions=0, db_token=None)
    return Window(**values)


def existing_shard_prefix(
    writer,
    window: Window,
) -> tuple[int, int, str | None, bool]:
    headers = writer.window_headers(window.id)
    relevant = [row for row in headers if int(row["page_ordinal"]) >= window.db_pages]
    ordinal = window.db_pages
    token = window.db_token
    transactions = 0
    complete = False
    for index, header in enumerate(relevant):
        if header.get("version") != FORMAT_VERSION:
            raise RuntimeError(f"unsupported shard header for window {window.id}")
        if int(header["window_id"]) != window.id:
            raise RuntimeError(f"shard page belongs to another window: {window.id}")
        if int(header["page_ordinal"]) != ordinal:
            raise RuntimeError(f"shard ordinal gap for window {window.id}")
        if header.get("request_token") != token:
            raise RuntimeError(f"broken shard token chain for window {window.id}")
        first = header.get("first_block_time")
        last = header.get("last_block_time")
        if (
            first is not None
            and not window.start_epoch <= int(first) < window.end_epoch_exclusive
        ):
            raise RuntimeError(f"shard first timestamp outside window {window.id}")
        if (
            last is not None
            and not window.start_epoch <= int(last) < window.end_epoch_exclusive
        ):
            raise RuntimeError(f"shard last timestamp outside window {window.id}")
        transactions += int(header["transactions"])
        token = header.get("response_token")
        ordinal += 1
        if token is None:
            if index != len(relevant) - 1:
                raise RuntimeError(f"pages follow completed window {window.id}")
            complete = True
    return ordinal, transactions, token, complete


def fetch_window(
    window: Window,
    pipeline: BoundedShardPipeline,
    rpc: RpcClient,
    budget: CreditBudget,
    stop: threading.Event,
    compact_decoder_fields: bool = False,
) -> dict[str, Any]:
    try:
        ordinal, prior_transactions, token, complete = existing_shard_prefix(
            pipeline.writer, window
        )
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
        while not stop.is_set():
            free_bytes = shutil.disk_usage(pipeline.writer.directory).free
            if free_bytes < MIN_FREE_DISK_BYTES:
                raise RuntimeError(
                    f"spool disk guard: only {free_bytes / 1024**3:.1f} GiB free"
                )
            options: dict[str, Any] = {
                "transactionDetails": "full",
                "sortOrder": "asc",
                "limit": PAGE_LIMIT,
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
                result = (
                    rpc.call("getTransactionsForAddress", [window.pool, options]) or {}
                )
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
            archived_transactions = (
                [project_transaction_for_swap_decoder(row) for row in transactions]
                if compact_decoder_fields
                else transactions
            )
            # Waiting here is deliberate: the next cursor is not used until
            # this page is durably committed and checksummed.
            pipeline.submit(
                window_id=window.id,
                ordinal=ordinal,
                request_token=token,
                response_token=next_token,
                transactions=archived_transactions,
                rpc_credits=credits,
            ).result()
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
        return {"window_id": window.id, "status": "interrupted"}
    except Exception as exc:
        return {"window_id": window.id, "status": "error", "error": str(exc)}


def verify_completed_shard(
    directory: Path,
    shard_name: str,
    windows: list[Window],
) -> dict[str, int]:
    # Reopening scans every record and validates both its record checksum and
    # compressed payload checksum before reconstructing pagination chains.
    transactions = 0
    pages = 0
    with ShardWriter(directory, shard_name, full_verify=True) as writer:
        for window in windows:
            ordinal, count, _token, complete = existing_shard_prefix(writer, window)
            if not complete:
                raise RuntimeError(
                    f"post-fetch verification found incomplete window {window.id}"
                )
            pages += ordinal - window.db_pages
            transactions += count
    return {"verified_pages": pages, "verified_transactions": transactions}


def main() -> int:
    args = parse_args()
    if args.days != 1:
        raise SystemExit(
            "sharded fetcher requires exactly one calendar day per process"
        )
    if not 1 <= args.workers <= MAX_WORKERS:
        raise SystemExit(f"workers must be between 1 and {MAX_WORKERS}")
    if not 1 <= args.compression_workers <= 32:
        raise SystemExit("compression workers must be between 1 and 32")
    if not 1 <= args.queue_pages <= 1024:
        raise SystemExit("queue pages must be between 1 and 1024")
    if args.refetch_complete and args.window_id is None:
        raise SystemExit("--refetch-complete requires --window-id")
    if args.skip_window_ids is not None and args.include_window_ids is not None:
        raise SystemExit("--skip-window-ids and --include-window-ids are exclusive")
    window = day_window(args.start_date, args.timezone)
    windows = load_windows(
        args.ml_db, args.policy_version, window.start_epoch, window.end_epoch_exclusive
    )
    skipped_windows = 0
    included_windows = 0
    if args.skip_window_ids is not None:
        snapshot = load_snapshot(
            args.skip_window_ids,
            policy=args.policy_version,
            process_date=args.start_date,
        )
        skip_ids = {int(row["window_id"]) for row in snapshot["window_records"]}
        known_ids = {item.id for item in windows}
        unknown = skip_ids - known_ids
        if unknown:
            raise SystemExit(
                f"legacy completion snapshot contains unknown window IDs: {sorted(unknown)[:10]}"
            )
        windows = [item for item in windows if item.id not in skip_ids]
        skipped_windows = len(skip_ids)
    if args.include_window_ids is not None:
        snapshot = load_snapshot(
            args.include_window_ids,
            policy=args.policy_version,
            process_date=args.start_date,
        )
        include_ids = {int(row["window_id"]) for row in snapshot["window_records"]}
        known_ids = {item.id for item in windows}
        unknown = include_ids - known_ids
        if unknown:
            raise SystemExit(
                "legacy completion snapshot contains unknown window IDs: "
                f"{sorted(unknown)[:10]}"
            )
        windows = [
            replace(item, db_pages=0, db_transactions=0, db_token=None)
            for item in windows
            if item.id in include_ids
        ]
        included_windows = len(include_ids)
    if args.window_id is not None:
        selected = load_one_window(
            args.ml_db,
            args.policy_version,
            args.window_id,
            refetch_complete=args.refetch_complete,
        )
        if not window.start_epoch <= selected.start_epoch < window.end_epoch_exclusive:
            raise SystemExit("selected window is outside --start-date")
        windows = [selected]
    summary = {
        "archive_format": FORMAT_VERSION,
        "payload_projection": (
            SWAP_DECODER_PROJECTION_VERSION
            if args.compact_decoder_fields
            else "helius-full-transaction-v1"
        ),
        "execute": args.execute,
        "policy_version": args.policy_version,
        "rpc_credits_per_request": RPC_CREDITS_PER_REQUEST,
        "windows": len(windows),
        "legacy_completed_windows": skipped_windows,
        "included_legacy_windows": included_windows,
        "workers": args.workers,
    }
    if not args.execute:
        print(json.dumps(summary, sort_keys=True))
        return 0
    if args.max_rpc_credits is not None and args.max_rpc_credits <= 0:
        raise SystemExit("--max-rpc-credits must be positive when provided")
    api_key = get_api_key()
    if not api_key:
        raise SystemExit("Helius API key is required")
    directory = shard_directory(args.spool_dir, args.policy_version)
    pipeline = BoundedShardPipeline(
        directory,
        f"{args.start_date.isoformat()}",
        compression_workers=args.compression_workers,
        queue_pages=args.queue_pages,
        commit_pages=args.commit_pages,
        commit_interval_seconds=args.commit_interval_seconds,
    )
    stop = threading.Event()

    def request_stop(_signum, _frame) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    budget = CreditBudget(args.max_rpc_credits)
    rpc = RpcClient(
        api_key, args.timeout, args.retries, before_request=budget.charge_attempt
    )
    counts: dict[str, int] = {}
    verification: dict[str, int] = {}
    try:
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = {
                executor.submit(
                    fetch_window,
                    item,
                    pipeline,
                    rpc,
                    budget,
                    stop,
                    args.compact_decoder_fields,
                ): item.id
                for item in windows
            }
            for future in as_completed(futures):
                result = future.result()
                status = str(result.get("status"))
                counts[status] = counts.get(status, 0) + 1
                print(json.dumps(result, sort_keys=True), flush=True)
    finally:
        pipeline.drain_and_close()
    if counts and all(status == "spooled" for status in counts):
        verification = verify_completed_shard(
            directory, args.start_date.isoformat(), windows
        )
    print(
        json.dumps(
            {
                **summary,
                **verification,
                "archive_verified": bool(verification) or not windows,
                "rpc_credits_spent": budget.spent,
                "status_counts": counts,
            },
            sort_keys=True,
        ),
        flush=True,
    )
    return int(any(status != "spooled" for status in counts))


if __name__ == "__main__":
    raise SystemExit(main())
