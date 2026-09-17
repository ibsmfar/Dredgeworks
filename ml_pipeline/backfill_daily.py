#!/usr/bin/env python3
"""Backfill Pump.fun graduates and cheap lifetime activity maps by local day.

The default invocation is a dry run. Pass --execute to spend RPC credits.
Days are processed newest-first and use half-open local calendar intervals:
``[00:00:00, next 00:00:00)``.
"""

from __future__ import annotations

import argparse
import gzip
import http.client
import json
import os
import ssl
import sqlite3
import sys
import threading
import time
import urllib.parse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

from ml_db import connect
from probe_pump_migrations_helius import (
    PUMP_MIGRATION_ACCOUNT,
    MigrationEvent,
    decode_events_from_tx,
    decode_migrate_instructions_from_tx,
    get_api_key,
)


MIGRATION_RPC_CREDITS = 50
SIGNATURE_RPC_CREDITS = 1
DEFAULT_DB = Path("data/ml_universe/universe.sqlite")
DEFAULT_ACTIVITY_WORKERS = 10
MAX_ACTIVITY_WORKERS = 16
DEFAULT_SIGNATURE_PAGE_BUDGET = 500
UTC = timezone.utc
DB_WRITE_LOCK = threading.Lock()


@dataclass(frozen=True)
class DayWindow:
    local_date: date
    timezone_name: str
    start_epoch: int
    end_epoch_exclusive: int

    @property
    def start_utc(self) -> str:
        return datetime.fromtimestamp(self.start_epoch, UTC).isoformat()

    @property
    def end_utc_exclusive(self) -> str:
        return datetime.fromtimestamp(self.end_epoch_exclusive, UTC).isoformat()


def descending_dates(start_date: date, days: int) -> list[date]:
    if days < 1:
        raise ValueError("days must be positive")
    return [start_date - timedelta(days=offset) for offset in range(days)]


def day_window(local_date: date, timezone_name: str) -> DayWindow:
    tz = ZoneInfo(timezone_name)
    start = datetime.combine(local_date, datetime_time.min, tzinfo=tz)
    end = datetime.combine(local_date + timedelta(days=1), datetime_time.min, tzinfo=tz)
    return DayWindow(
        local_date=local_date,
        timezone_name=timezone_name,
        start_epoch=int(start.timestamp()),
        end_epoch_exclusive=int(end.timestamp()),
    )


def default_start_date(timezone_name: str) -> date:
    return datetime.now(ZoneInfo(timezone_name)).date() - timedelta(days=1)


class RpcClient:
    def __init__(
        self,
        api_key: str,
        timeout: float,
        retries: int,
        before_request: Callable[[], None] | None = None,
    ) -> None:
        self.host = "mainnet.helius-rpc.com"
        self.path = f"/?api-key={urllib.parse.quote(api_key)}"
        self.timeout = timeout
        self.retries = retries
        self._ids = 0
        self._lock = threading.Lock()
        self._connections = threading.local()
        self._ssl_context = self._create_ssl_context()
        self._before_request = before_request

    @staticmethod
    def _create_ssl_context() -> ssl.SSLContext:
        candidates = [
            os.environ.get("SSL_CERT_FILE"),
            ssl.get_default_verify_paths().cafile,
            "/etc/ssl/cert.pem",
            "/opt/homebrew/etc/openssl@3/cert.pem",
        ]
        for candidate in candidates:
            if candidate and Path(candidate).is_file():
                return ssl.create_default_context(cafile=candidate)
        return ssl.create_default_context()

    def _connection(self) -> http.client.HTTPSConnection:
        connection = getattr(self._connections, "connection", None)
        if connection is None:
            connection = http.client.HTTPSConnection(
                self.host,
                timeout=self.timeout,
                context=self._ssl_context,
            )
            self._connections.connection = connection
        return connection

    def _drop_connection(self) -> None:
        connection = getattr(self._connections, "connection", None)
        if connection is not None:
            try:
                connection.close()
            finally:
                self._connections.connection = None

    def call(self, method: str, params: list[Any]) -> Any:
        with self._lock:
            self._ids += 1
            request_id = self._ids
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": f"ml-backfill-{request_id}", "method": method, "params": params}
        ).encode()
        for attempt in range(self.retries + 1):
            try:
                if self._before_request is not None:
                    self._before_request()
                connection = self._connection()
                connection.request(
                    "POST",
                    self.path,
                    body=payload,
                    # The same machine also consumes the causal live stream.
                    # Uncompressed full-transaction JSON can saturate its link
                    # and turn live arrivals into a delayed backlog.
                    headers={"Content-Type": "application/json", "Accept-Encoding": "gzip"},
                )
                response = connection.getresponse()
                status = response.status
                raw_body = response.read()
                encoding = (response.getheader("Content-Encoding") or "identity").strip().lower()
                if encoding == "gzip":
                    raw_body = gzip.decompress(raw_body)
                elif encoding != "identity":
                    raise RuntimeError(f"unsupported RPC content encoding: {encoding}")
            except (OSError, EOFError, TimeoutError, http.client.HTTPException) as exc:
                self._drop_connection()
                if attempt >= self.retries:
                    raise RuntimeError(f"RPC transport failure: {exc}") from exc
                time.sleep(min(2**attempt, 16))
                continue

            if status == 200:
                try:
                    body = json.loads(raw_body)
                except json.JSONDecodeError:
                    self._drop_connection()
                    if attempt >= self.retries:
                        raise RuntimeError("RPC returned malformed JSON")
                    time.sleep(min(2**attempt, 16))
                    continue
                if body.get("error"):
                    error = body["error"]
                    error_text = json.dumps(error, sort_keys=True)
                    retryable_rpc = any(
                        marker in error_text.lower()
                        for marker in ("429", "rate limit", "timeout", "temporarily unavailable")
                    )
                    if not retryable_rpc or attempt >= self.retries:
                        raise RuntimeError(f"RPC error: {error}")
                    time.sleep(min(2**attempt, 16))
                    continue
                return body.get("result")
            detail = raw_body.decode(errors="replace").strip()
            retryable = status == 429 or status >= 500
            if not retryable or attempt >= self.retries:
                raise RuntimeError(f"RPC HTTP {status}: {detail}".rstrip())
            self._drop_connection()
            time.sleep(min(2**attempt, 16))
        raise RuntimeError("RPC retry loop exhausted")


def ensure_day_row(conn: sqlite3.Connection, window: DayWindow) -> None:
    with conn:
        conn.execute(
            """
            INSERT INTO daily_backfills (
                local_date, timezone_name, start_epoch, end_epoch_exclusive
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(local_date, timezone_name) DO UPDATE SET
                start_epoch=excluded.start_epoch,
                end_epoch_exclusive=excluded.end_epoch_exclusive,
                updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            """,
            (
                window.local_date.isoformat(),
                window.timezone_name,
                window.start_epoch,
                window.end_epoch_exclusive,
            ),
        )


def decode_migrations(txs: Iterable[dict[str, Any]], window: DayWindow) -> list[MigrationEvent]:
    by_mint: dict[str, MigrationEvent] = {}
    for tx in txs:
        events = decode_events_from_tx(tx) or decode_migrate_instructions_from_tx(tx)
        for event in events:
            block_time = event.block_time or event.timestamp
            if block_time is None or not (window.start_epoch <= block_time < window.end_epoch_exclusive):
                continue
            by_mint[event.mint] = event
    return list(by_mint.values())


def store_migration_page(
    conn: sqlite3.Connection,
    window: DayWindow,
    events: list[MigrationEvent],
    next_cursor: str | None,
) -> None:
    now = datetime.now(UTC).isoformat()
    with conn:
        for event in events:
            epoch = int(event.block_time or event.timestamp)
            conn.execute(
                """
                INSERT INTO graduated_mints (
                    mint, pool, bonding_curve, quote_mint, migrated_at_utc,
                    migrated_epoch, migrated_slot, migration_events, source, source_db
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 'helius_pump_migration', NULL)
                ON CONFLICT(mint) DO UPDATE SET
                    pool=excluded.pool,
                    bonding_curve=COALESCE(excluded.bonding_curve, graduated_mints.bonding_curve),
                    quote_mint=COALESCE(excluded.quote_mint, graduated_mints.quote_mint),
                    migrated_at_utc=excluded.migrated_at_utc,
                    migrated_epoch=excluded.migrated_epoch,
                    migrated_slot=COALESCE(excluded.migrated_slot, graduated_mints.migrated_slot),
                    source=excluded.source,
                    updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                """,
                (
                    event.mint,
                    event.pool,
                    event.bonding_curve,
                    event.quote_mint,
                    datetime.fromtimestamp(epoch, UTC).isoformat(),
                    epoch,
                    event.slot,
                ),
            )
        conn.execute(
            """
            UPDATE daily_backfills SET
                migration_status=?, migration_cursor=?,
                migration_pages=migration_pages+1,
                migration_rpc_credits=migration_rpc_credits+?,
                migrations_found=(
                    SELECT COUNT(*) FROM graduated_mints
                    WHERE migrated_epoch >= ? AND migrated_epoch < ?
                ),
                started_at_utc=COALESCE(started_at_utc, ?),
                last_error=NULL,
                updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE local_date=? AND timezone_name=?
            """,
            (
                "running" if next_cursor else "complete",
                next_cursor,
                MIGRATION_RPC_CREDITS,
                window.start_epoch,
                window.end_epoch_exclusive,
                now,
                window.local_date.isoformat(),
                window.timezone_name,
            ),
        )


def fetch_migrations_for_day(
    conn: sqlite3.Connection,
    rpc: RpcClient,
    window: DayWindow,
    page_limit: int,
    max_pages: int | None,
) -> None:
    row = conn.execute(
        "SELECT * FROM daily_backfills WHERE local_date=? AND timezone_name=?",
        (window.local_date.isoformat(), window.timezone_name),
    ).fetchone()
    if row["migration_status"] == "complete":
        return
    cursor = row["migration_cursor"]
    pages_this_run = 0
    while max_pages is None or pages_this_run < max_pages:
        options: dict[str, Any] = {
            "transactionDetails": "full",
            "sortOrder": "asc",
            "limit": page_limit,
            "encoding": "json",
            "maxSupportedTransactionVersion": 0,
            "filters": {
                "blockTime": {"gte": window.start_epoch, "lt": window.end_epoch_exclusive},
                "status": "succeeded",
            },
        }
        if cursor:
            options["paginationToken"] = cursor
        result = rpc.call("getTransactionsForAddress", [PUMP_MIGRATION_ACCOUNT, options]) or {}
        txs = result.get("data") or []
        next_cursor = result.get("paginationToken") if txs else None
        events = decode_migrations(txs, window)
        store_migration_page(conn, window, events, next_cursor)
        pages_this_run += 1
        print(
            json.dumps(
                {
                    "day": window.local_date.isoformat(),
                    "phase": "migrations",
                    "transactions": len(txs),
                    "migrations": len(events),
                    "more": bool(next_cursor),
                    "estimated_credits": MIGRATION_RPC_CREDITS,
                }
            ),
            flush=True,
        )
        cursor = next_cursor
        if not cursor:
            return


def aggregate_signature_page(
    rows: Iterable[dict[str, Any]],
    migrated_epoch: int,
    bucket_seconds: int,
    scan_upper_epoch: int | None = None,
) -> tuple[dict[int, dict[str, int | None]], int, int | None, int | None]:
    buckets: dict[int, dict[str, int | None]] = defaultdict(
        lambda: {"total": 0, "success": 0, "failed": 0, "min_slot": None, "max_slot": None}
    )
    included = 0
    oldest: int | None = None
    newest: int | None = None
    for row in rows:
        block_time = row.get("blockTime")
        if (
            block_time is None
            or block_time < migrated_epoch
            or (scan_upper_epoch is not None and block_time > scan_upper_epoch)
        ):
            continue
        block_time = int(block_time)
        slot = int(row["slot"])
        bucket_start = block_time - (block_time % bucket_seconds)
        bucket = buckets[bucket_start]
        bucket["total"] = int(bucket["total"] or 0) + 1
        if row.get("err") is None:
            bucket["success"] = int(bucket["success"] or 0) + 1
        else:
            bucket["failed"] = int(bucket["failed"] or 0) + 1
        bucket["min_slot"] = slot if bucket["min_slot"] is None else min(int(bucket["min_slot"]), slot)
        bucket["max_slot"] = slot if bucket["max_slot"] is None else max(int(bucket["max_slot"]), slot)
        included += 1
        oldest = block_time if oldest is None else min(oldest, block_time)
        newest = block_time if newest is None else max(newest, block_time)
    return dict(buckets), included, oldest, newest


def initialize_activity_scan(
    conn: sqlite3.Connection, mint: str, pool: str, migrated_epoch: int, scan_upper_epoch: int
) -> sqlite3.Row:
    with conn:
        conn.execute(
            """
            INSERT INTO pool_activity_scans (
                mint, pool, migrated_epoch, scan_upper_epoch, status
            ) VALUES (?, ?, ?, ?, 'pending')
            ON CONFLICT(mint) DO NOTHING
            """,
            (mint, pool, migrated_epoch, scan_upper_epoch),
        )
    return conn.execute("SELECT * FROM pool_activity_scans WHERE mint=?", (mint,)).fetchone()


def store_activity_page(
    conn: sqlite3.Connection,
    mint: str,
    pool: str,
    bucket_seconds: int,
    buckets: dict[int, dict[str, int | None]],
    included: int,
    oldest: int | None,
    newest: int | None,
    next_before: str | None,
    complete: bool,
) -> None:
    now = datetime.now(UTC).isoformat()
    with conn:
        for bucket_start, values in buckets.items():
            conn.execute(
                """
                INSERT INTO pool_activity_buckets (
                    mint, pool, bucket_seconds, bucket_start_epoch,
                    transaction_count, successful_count, failed_count, min_slot, max_slot
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(mint, bucket_seconds, bucket_start_epoch) DO UPDATE SET
                    transaction_count=transaction_count+excluded.transaction_count,
                    successful_count=successful_count+excluded.successful_count,
                    failed_count=failed_count+excluded.failed_count,
                    min_slot=CASE WHEN min_slot IS NULL THEN excluded.min_slot ELSE MIN(min_slot, excluded.min_slot) END,
                    max_slot=CASE WHEN max_slot IS NULL THEN excluded.max_slot ELSE MAX(max_slot, excluded.max_slot) END
                """,
                (
                    mint,
                    pool,
                    bucket_seconds,
                    bucket_start,
                    values["total"],
                    values["success"],
                    values["failed"],
                    values["min_slot"],
                    values["max_slot"],
                ),
            )
        conn.execute(
            """
            UPDATE pool_activity_scans SET
                before_signature=?,
                oldest_block_time=CASE
                    WHEN ? IS NULL THEN oldest_block_time
                    WHEN oldest_block_time IS NULL THEN ?
                    ELSE MIN(oldest_block_time, ?)
                END,
                newest_block_time=CASE
                    WHEN ? IS NULL THEN newest_block_time
                    WHEN newest_block_time IS NULL THEN ?
                    ELSE MAX(newest_block_time, ?)
                END,
                pages=pages+1, signatures_seen=signatures_seen+?,
                rpc_credits=rpc_credits+?, status=?,
                started_at_utc=COALESCE(started_at_utc, ?),
                completed_at_utc=CASE WHEN ? THEN ? ELSE completed_at_utc END,
                last_error=NULL,
                updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE mint=?
            """,
            (
                next_before,
                oldest,
                oldest,
                oldest,
                newest,
                newest,
                newest,
                included,
                SIGNATURE_RPC_CREDITS,
                "complete" if complete else "running",
                now,
                int(complete),
                now,
                mint,
            ),
        )


def scan_pool_activity(
    db_path: Path,
    rpc: RpcClient,
    mint: str,
    pool: str,
    migrated_epoch: int,
    scan_upper_epoch: int,
    bucket_seconds: int,
    page_limit: int,
    max_pages: int | None,
    resume_deferred: bool = False,
) -> dict[str, Any]:
    with DB_WRITE_LOCK:
        # connect() also applies the schema, so serialize it with every other
        # SQLite writer. Network reads remain concurrent across different pools.
        conn = connect(db_path)
        state = initialize_activity_scan(conn, mint, pool, migrated_epoch, scan_upper_epoch)
    if state["status"] == "complete":
        conn.close()
        return {"mint": mint, "status": "cached", "pages": 0, "signatures": 0}
    if state["status"] == "deferred_active" and not resume_deferred:
        conn.close()
        return {"mint": mint, "status": "deferred_active", "pages": 0, "signatures": 0}
    # A resumed scan must keep the original upper boundary. Otherwise activity
    # arriving between runs could make an interrupted scan differ from a single
    # uninterrupted pass.
    scan_upper_epoch = int(state["scan_upper_epoch"])
    before = state["before_signature"]
    pages = 0
    signatures = 0
    try:
        while max_pages is None or pages < max_pages:
            options: dict[str, Any] = {"limit": page_limit, "commitment": "finalized"}
            if before:
                options["before"] = before
            rows = rpc.call("getSignaturesForAddress", [pool, options]) or []
            buckets, included, oldest, newest = aggregate_signature_page(
                rows, migrated_epoch, bucket_seconds, scan_upper_epoch
            )
            reached_migration = any(
                row.get("blockTime") is not None and int(row["blockTime"]) < migrated_epoch for row in rows
            )
            complete = not rows or len(rows) < page_limit or reached_migration
            next_before = None if complete else rows[-1]["signature"]
            with DB_WRITE_LOCK:
                store_activity_page(
                    conn,
                    mint,
                    pool,
                    bucket_seconds,
                    buckets,
                    included,
                    oldest,
                    newest,
                    next_before,
                    complete,
                )
            pages += 1
            signatures += included
            before = next_before
            if complete:
                break
        status = "complete"
        if before:
            status = "deferred_active"
            with DB_WRITE_LOCK, conn:
                conn.execute(
                    """
                    UPDATE pool_activity_scans SET status='deferred_active',
                        updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                    WHERE mint=?
                    """,
                    (mint,),
                )
        return {"mint": mint, "status": status, "pages": pages, "signatures": signatures}
    except Exception as exc:
        with DB_WRITE_LOCK, conn:
            conn.execute(
                """
                UPDATE pool_activity_scans SET status='error', last_error=?,
                    updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE mint=?
                """,
                (str(exc), mint),
            )
        raise
    finally:
        conn.close()


def graduates_for_day(
    conn: sqlite3.Connection,
    window: DayWindow,
    max_pools: int | None,
    incomplete_only: bool = False,
) -> list[sqlite3.Row]:
    sql = """
        SELECT g.mint, g.pool, g.migrated_epoch FROM graduated_mints g
        LEFT JOIN pool_activity_scans s ON s.mint=g.mint
        WHERE g.migrated_epoch >= ? AND g.migrated_epoch < ?
    """
    params: list[Any] = [window.start_epoch, window.end_epoch_exclusive]
    if incomplete_only:
        sql += " AND (s.status IS NULL OR s.status != 'complete')"
    sql += " ORDER BY g.migrated_epoch ASC"
    if max_pools is not None:
        sql += " LIMIT ?"
        params.append(max_pools)
    return conn.execute(sql, params).fetchall()


def update_day_activity_summary(conn: sqlite3.Connection, window: DayWindow) -> None:
    with conn:
        conn.execute(
            """
            UPDATE daily_backfills SET
                activity_pools_complete=(
                    SELECT COUNT(*) FROM pool_activity_scans s
                    JOIN graduated_mints g ON g.mint=s.mint
                    WHERE g.migrated_epoch >= ? AND g.migrated_epoch < ? AND s.status='complete'
                ),
                activity_pages=(
                    SELECT COALESCE(SUM(s.pages), 0) FROM pool_activity_scans s
                    JOIN graduated_mints g ON g.mint=s.mint
                    WHERE g.migrated_epoch >= ? AND g.migrated_epoch < ?
                ),
                activity_rpc_credits=(
                    SELECT COALESCE(SUM(s.rpc_credits), 0) FROM pool_activity_scans s
                    JOIN graduated_mints g ON g.mint=s.mint
                    WHERE g.migrated_epoch >= ? AND g.migrated_epoch < ?
                ),
                activity_status=CASE
                  WHEN NOT EXISTS (
                    SELECT 1 FROM graduated_mints g
                    LEFT JOIN pool_activity_scans s ON s.mint=g.mint
                    WHERE g.migrated_epoch >= ? AND g.migrated_epoch < ?
                      AND (s.status IS NULL OR s.status != 'complete')
                  ) THEN 'complete'
                  WHEN EXISTS (
                    SELECT 1 FROM graduated_mints g
                    JOIN pool_activity_scans s ON s.mint=g.mint
                    WHERE g.migrated_epoch >= ? AND g.migrated_epoch < ?
                      AND s.status='error'
                  ) THEN 'error'
                  WHEN NOT EXISTS (
                    SELECT 1 FROM graduated_mints g
                    LEFT JOIN pool_activity_scans s ON s.mint=g.mint
                    WHERE g.migrated_epoch >= ? AND g.migrated_epoch < ?
                      AND (s.status IS NULL OR s.status NOT IN ('complete', 'deferred_active'))
                  ) THEN 'deferred_active'
                  ELSE 'running'
                END,
                updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE local_date=? AND timezone_name=?
            """,
            (
                window.start_epoch,
                window.end_epoch_exclusive,
                window.start_epoch,
                window.end_epoch_exclusive,
                window.start_epoch,
                window.end_epoch_exclusive,
                window.start_epoch,
                window.end_epoch_exclusive,
                window.start_epoch,
                window.end_epoch_exclusive,
                window.start_epoch,
                window.end_epoch_exclusive,
                window.local_date.isoformat(),
                window.timezone_name,
            ),
        )


def print_plan(conn: sqlite3.Connection, windows: list[DayWindow], phases: set[str]) -> None:
    print("dry_run: true")
    print(f"phases: {','.join(sorted(phases))}")
    for window in windows:
        row = conn.execute(
            "SELECT * FROM daily_backfills WHERE local_date=? AND timezone_name=?",
            (window.local_date.isoformat(), window.timezone_name),
        ).fetchone()
        print(
            json.dumps(
                {
                    "local_date": window.local_date.isoformat(),
                    "timezone": window.timezone_name,
                    "start_utc": window.start_utc,
                    "end_utc_exclusive": window.end_utc_exclusive,
                    "migration_status": row["migration_status"] if row else "pending",
                    "activity_status": row["activity_status"] if row else "pending",
                }
            )
        )
    print("pass --execute to query Helius")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--start-date", type=date.fromisoformat)
    parser.add_argument("--days", type=int, default=3)
    parser.add_argument("--phase", choices=("all", "migrations", "activity"), default="all")
    parser.add_argument("--bucket-seconds", type=int, default=300)
    parser.add_argument("--migration-page-limit", type=int, default=100)
    parser.add_argument("--signature-page-limit", type=int, default=1000)
    parser.add_argument("--max-migration-pages", type=int)
    parser.add_argument(
        "--max-signature-pages-per-pool",
        type=int,
        default=DEFAULT_SIGNATURE_PAGE_BUDGET,
        help=(
            "soft per-run page budget for each pool; pools that exceed it are "
            "checkpointed as deferred_active (default: %(default)s)"
        ),
    )
    parser.add_argument(
        "--resume-deferred",
        action="store_true",
        help="continue pools previously checkpointed as deferred_active",
    )
    parser.add_argument("--max-pools", type=int)
    parser.add_argument("--workers", type=int, default=DEFAULT_ACTIVITY_WORKERS)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--retries", type=int, default=4)
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.bucket_seconds < 1:
        raise SystemExit("bucket-seconds must be positive")
    if not 1 <= args.workers <= MAX_ACTIVITY_WORKERS:
        raise SystemExit(f"workers must be between 1 and {MAX_ACTIVITY_WORKERS}")
    if args.max_signature_pages_per_pool is not None and args.max_signature_pages_per_pool < 1:
        raise SystemExit("max-signature-pages-per-pool must be positive")
    start_date = args.start_date or default_start_date(args.timezone)
    windows = [day_window(value, args.timezone) for value in descending_dates(start_date, args.days)]
    phases = {"migrations", "activity"} if args.phase == "all" else {args.phase}
    conn = connect(args.ml_db)
    if not args.execute:
        print_plan(conn, windows, phases)
        return 0

    for window in windows:
        ensure_day_row(conn, window)

    api_key = get_api_key()
    if not api_key:
        raise SystemExit("HELIUS_API_KEY or a Helius RPC URL environment variable is required")
    rpc = RpcClient(api_key, args.timeout, args.retries)
    scan_upper_epoch = int(datetime.now(UTC).timestamp())

    if "migrations" in phases:
        for window in windows:
            try:
                fetch_migrations_for_day(
                    conn,
                    rpc,
                    window,
                    args.migration_page_limit,
                    args.max_migration_pages,
                )
            except Exception as exc:
                with conn:
                    conn.execute(
                        """
                        UPDATE daily_backfills SET migration_status='error', last_error=?,
                            updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                        WHERE local_date=? AND timezone_name=?
                        """,
                        (str(exc), window.local_date.isoformat(), window.timezone_name),
                    )
                raise
    if "activity" in phases:
        targets: list[tuple[DayWindow, sqlite3.Row]] = []
        failed_by_day: dict[DayWindow, int] = defaultdict(int)
        for window in windows:
            day_row = conn.execute(
                "SELECT migration_status FROM daily_backfills WHERE local_date=? AND timezone_name=?",
                (window.local_date.isoformat(), window.timezone_name),
            ).fetchone()
            if day_row["migration_status"] != "complete":
                print(f"skip activity for {window.local_date}: migration scan is incomplete", file=sys.stderr)
                continue
            graduates = graduates_for_day(
                conn,
                window,
                args.max_pools,
                incomplete_only=args.resume_deferred,
            )
            targets.extend((window, row) for row in graduates)

        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = {
                executor.submit(
                    scan_pool_activity,
                    args.ml_db,
                    rpc,
                    row["mint"],
                    row["pool"],
                    row["migrated_epoch"],
                    scan_upper_epoch,
                    args.bucket_seconds,
                    args.signature_page_limit,
                    args.max_signature_pages_per_pool,
                    args.resume_deferred,
                ): window
                for window, row in targets
            }
            for future in as_completed(futures):
                window = futures[future]
                try:
                    result = future.result()
                except Exception as exc:
                    failed_by_day[window] += 1
                    print(
                        json.dumps(
                            {
                                "day": window.local_date.isoformat(),
                                "phase": "activity",
                                "status": "worker_error",
                                "error": str(exc),
                            }
                        ),
                        file=sys.stderr,
                        flush=True,
                    )
                    continue
                print(json.dumps({"day": window.local_date.isoformat(), "phase": "activity", **result}), flush=True)
        for window in windows:
            update_day_activity_summary(conn, window)
            if failed_by_day[window]:
                print(
                    f"{window.local_date}: {failed_by_day[window]} pool scan(s) failed; "
                    "rerun resumes only incomplete pools",
                    file=sys.stderr,
                )

    rows = conn.execute(
        """
        SELECT local_date, timezone_name, migration_status, migrations_found,
               migration_pages, migration_rpc_credits, activity_status,
               activity_pools_complete, activity_pages, activity_rpc_credits
        FROM daily_backfills
        WHERE local_date IN (%s)
        ORDER BY local_date DESC
        """ % ",".join("?" for _ in windows),
        [window.local_date.isoformat() for window in windows],
    ).fetchall()
    for row in rows:
        print(json.dumps(dict(row), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
