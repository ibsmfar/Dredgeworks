#!/usr/bin/env python3
"""Decode verified raw spool pages and materialize them into SQLite in batches."""

from __future__ import annotations

import argparse
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from backfill_daily import day_window, descending_dates
from decode_enrichment_windows import (
    DECODER_VERSION,
    Swap,
    decode_swap_with_reason,
    transaction_signature,
)
from ml_db import connect
from spool_enrichment_pages import (
    DEFAULT_SPOOL,
    PageMeta,
    decode_page_bytes,
    load_meta,
    page_paths,
    verify_spooled_page,
    window_dir,
)


DEFAULT_DB = Path("data/ml_universe/universe.sqlite")
MAX_WORKERS = 64
DB_WRITE_LOCK = threading.Lock()
UTC = timezone.utc


@dataclass(frozen=True)
class ImportWindow:
    id: int
    mint: str
    pool: str
    quote_mint: str
    start_epoch: int
    end_epoch_exclusive: int
    pages: int
    transactions_fetched: int
    pagination_token: str | None


@dataclass(frozen=True)
class PreparedPage:
    meta: PageMeta
    transaction_rows: list[tuple[Any, ...]]
    membership_rows: list[tuple[Any, ...]]
    audit_rows: list[tuple[Any, ...]]
    swap_rows: list[tuple[Any, ...]]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--spool-dir", type=Path, default=DEFAULT_SPOOL)
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--workers", type=int, default=16)
    return parser.parse_args()


def load_windows(db_path: Path, policy: str, lower: int, upper: int) -> list[ImportWindow]:
    conn = connect(db_path)
    rows = conn.execute(
        """
        SELECT w.id,w.mint,w.pool,COALESCE(g.quote_mint,?) AS quote_mint,
               w.start_epoch,w.end_epoch_exclusive,COALESCE(s.pages,0) AS pages,
               COALESCE(s.transactions_fetched,0) AS transactions_fetched,
               s.pagination_token
        FROM enrichment_windows w
        JOIN graduated_mints g ON g.mint=w.mint
        LEFT JOIN enrichment_window_scans s ON s.window_id=w.id
        WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
          AND COALESCE(s.status,'pending')!='complete'
        ORDER BY w.priority DESC,w.trigger_epoch,w.id
        """,
        ("So11111111111111111111111111111111111111112", policy, lower, upper),
    ).fetchall()
    conn.close()
    return [ImportWindow(**dict(row)) for row in rows]


def read_page(directory: Path, meta: PageMeta) -> list[dict[str, Any]]:
    verify_spooled_page(directory, meta)
    payload = decode_page_bytes(
        (directory / meta.data_file).read_bytes(), meta.compression_codec
    )
    return payload["transactions"]


def prepare_page(
    window: ImportWindow,
    meta: PageMeta,
    transactions: Sequence[dict[str, Any]],
    policy: str,
) -> PreparedPage:
    transaction_rows: list[tuple[Any, ...]] = []
    membership_rows: list[tuple[Any, ...]] = []
    audit_rows: list[tuple[Any, ...]] = []
    swap_rows: list[tuple[Any, ...]] = []
    signatures: set[str] = set()
    order: list[tuple[int, int, int]] = []
    for transaction_offset, transaction in enumerate(transactions):
        signature = transaction_signature(transaction)
        block_time = transaction.get("blockTime")
        if not signature or block_time is None:
            raise RuntimeError("spooled transaction missing signature/blockTime")
        signature = str(signature)
        if signature in signatures:
            raise RuntimeError(f"duplicate signature in spool page: {signature}")
        signatures.add(signature)
        timestamp = int(block_time)
        if not window.start_epoch <= timestamp < window.end_epoch_exclusive:
            raise RuntimeError(f"transaction {signature} outside window")
        slot = int(transaction.get("slot") or 0)
        transaction_index = (
            int(transaction["transactionIndex"])
            if transaction.get("transactionIndex") is not None
            else -1
        )
        order.append((timestamp, slot, transaction_index))
        # The immutable checksummed page is the raw source of truth. Store a
        # tiny reference per transaction rather than duplicating tens of
        # gigabytes of raw JSON inside SQLite.
        reference = json.dumps(
            {
                "data_file": meta.data_file,
                "page_ordinal": meta.page_ordinal,
                "policy": policy,
                "sha256": meta.sha256,
                "transaction_offset": transaction_offset,
                "window_id": window.id,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        transaction_rows.append(
            (
                signature, window.mint, window.pool, timestamp, slot,
                transaction_index, int(transaction.get("meta", {}).get("err") is None),
                "spool-page-ref-v1", 0, len(reference), sqlite3.Binary(reference),
            )
        )
        membership_rows.append((window.id, signature))
        swap, reason = decode_swap_with_reason(
            transaction, window.mint, window.pool, window.quote_mint
        )
        status = (
            "decoded_swap"
            if reason == "decoded_swap"
            else ("not_swap" if reason == "non_swap_flow" else "unsupported")
        )
        audit_rows.append((signature, window.mint, DECODER_VERSION, status, reason))
        if swap is not None:
            swap_rows.append(
                (
                    swap.signature, swap.mint, swap.pool, swap.block_time, swap.slot,
                    swap.side, swap.token_amount, swap.quote_mint, swap.quote_amount,
                    swap.execution_price_quote, swap.pool_price_quote, swap.trader,
                    DECODER_VERSION,
                )
            )
    if order != sorted(order):
        raise RuntimeError(f"noncausal transaction order in page {meta.page_ordinal}")
    return PreparedPage(meta, transaction_rows, membership_rows, audit_rows, swap_rows)


def initialize_scan(conn: sqlite3.Connection, window_id: int) -> None:
    with conn:
        conn.execute(
            "INSERT INTO enrichment_window_scans(window_id,status) VALUES(?,'pending') "
            "ON CONFLICT(window_id) DO NOTHING",
            (window_id,),
        )


def store_prepared(db_path: Path, window: ImportWindow, page: PreparedPage) -> None:
    meta = page.meta
    now = datetime.now(UTC).isoformat()
    conn = connect(db_path)
    with DB_WRITE_LOCK, conn:
        current = conn.execute(
            "SELECT pages,pagination_token FROM enrichment_window_scans WHERE window_id=?",
            (window.id,),
        ).fetchone()
        if current is None:
            raise RuntimeError(f"missing scan row for window {window.id}")
        if int(current["pages"]) != meta.page_ordinal:
            raise RuntimeError(
                f"import ordinal mismatch window={window.id} "
                f"db={current['pages']} spool={meta.page_ordinal}"
            )
        if current["pagination_token"] != meta.request_token:
            raise RuntimeError(f"import token mismatch for window {window.id}")
        conn.executemany(
            """
            INSERT OR IGNORE INTO exact_transactions(
                signature,mint,pool,block_time,slot,transaction_index,succeeded,
                raw_codec,raw_bytes,compressed_bytes,raw_blob
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """,
            page.transaction_rows,
        )
        before = conn.total_changes
        conn.executemany(
            "INSERT INTO enrichment_window_transactions(window_id,signature) VALUES(?,?)",
            page.membership_rows,
        )
        if conn.total_changes - before != len(page.membership_rows):
            raise RuntimeError(f"membership insert mismatch for window {window.id}")
        conn.executemany(
            """
            INSERT OR REPLACE INTO exact_transaction_decode_audits(
                signature,mint,decoder_version,status,reason
            ) VALUES(?,?,?,?,?)
            """,
            page.audit_rows,
        )
        if page.swap_rows:
            conn.executemany(
                """
                INSERT OR REPLACE INTO exact_swaps(
                    signature,mint,pool,block_time,slot,side,token_amount,
                    quote_mint,quote_amount,execution_price_quote,pool_price_quote,
                    trader,decoder_version
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                page.swap_rows,
            )
        conn.execute(
            """
            INSERT INTO enrichment_window_pages(
                window_id,page_ordinal,request_token,response_token,
                transactions_received,first_block_time,last_block_time,rpc_credits
            ) VALUES(?,?,?,?,?,?,?,?)
            """,
            (
                window.id, meta.page_ordinal, meta.request_token, meta.response_token,
                meta.transactions_received, meta.first_block_time, meta.last_block_time,
                meta.rpc_credits,
            ),
        )
        complete = meta.response_token is None
        status = "complete" if complete else "running"
        conn.execute(
            """
            UPDATE enrichment_window_scans SET pagination_token=?,pages=pages+1,
                transactions_fetched=transactions_fetched+?,decoded_swaps=decoded_swaps+?,
                rpc_credits=rpc_credits+?,status=?,
                started_at_utc=COALESCE(started_at_utc,?),
                completed_at_utc=CASE WHEN ? THEN ? ELSE completed_at_utc END,
                last_error=NULL,updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE window_id=?
            """,
            (
                meta.response_token, meta.transactions_received, len(page.swap_rows),
                meta.rpc_credits, status, now, int(complete), now, window.id,
            ),
        )
        conn.execute(
            "UPDATE enrichment_windows SET status=?,updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
            (status, window.id),
        )
    conn.close()


def import_window(
    db_path: Path,
    spool_root: Path,
    policy: str,
    window: ImportWindow,
) -> dict[str, Any]:
    directory = window_dir(spool_root, policy, window.id)
    conn = connect(db_path)
    initialize_scan(conn, window.id)
    conn.close()
    pages = 0
    transactions = 0
    ordinal = window.pages
    expected_token = window.pagination_token
    try:
        while True:
            _, meta_path = page_paths(directory, ordinal)
            if not meta_path.exists():
                raise RuntimeError(f"missing spooled page {ordinal} for window {window.id}")
            meta = load_meta(meta_path)
            if meta.window_id != window.id or meta.page_ordinal != ordinal:
                raise RuntimeError(f"wrong spool metadata for window {window.id}")
            if meta.request_token != expected_token:
                raise RuntimeError(f"broken spool import chain for window {window.id}")
            raw_transactions = read_page(directory, meta)
            prepared = prepare_page(window, meta, raw_transactions, policy)
            store_prepared(db_path, window, prepared)
            pages += 1
            transactions += len(raw_transactions)
            ordinal += 1
            expected_token = meta.response_token
            if expected_token is None:
                return {
                    "window_id": window.id,
                    "status": "complete",
                    "pages": pages,
                    "transactions": transactions,
                }
    except Exception as exc:
        conn = connect(db_path)
        with DB_WRITE_LOCK, conn:
            conn.execute(
                "UPDATE enrichment_window_scans SET status='retry',last_error=? WHERE window_id=?",
                (str(exc)[:2000], window.id),
            )
            conn.execute("UPDATE enrichment_windows SET status='retry' WHERE id=?", (window.id,))
        conn.close()
        return {"window_id": window.id, "status": "error", "error": str(exc)}


def main() -> int:
    args = parse_args()
    if not 1 <= args.workers <= MAX_WORKERS:
        raise SystemExit(f"workers must be between 1 and {MAX_WORKERS}")
    ranges = [day_window(value, args.timezone) for value in descending_dates(args.start_date, args.days)]
    lower = min(row.start_epoch for row in ranges)
    upper = max(row.end_epoch_exclusive for row in ranges)
    windows = load_windows(args.ml_db, args.policy_version, lower, upper)
    counts: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(
                import_window,args.ml_db,args.spool_dir,args.policy_version,window
            ): window.id
            for window in windows
        }
        for future in as_completed(futures):
            result = future.result()
            status = str(result.get("status"))
            counts[status] = counts.get(status, 0) + 1
            print(json.dumps(result, sort_keys=True), flush=True)
    print(json.dumps({"windows": len(windows), "status_counts": counts}, sort_keys=True))
    return int(any(key != "complete" for key in counts))


if __name__ == "__main__":
    raise SystemExit(main())
