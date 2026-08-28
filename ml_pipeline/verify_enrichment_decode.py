#!/usr/bin/env python3
"""Fail-closed integrity verification for a decoded enrichment pilot."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
import zlib
from collections import Counter, OrderedDict
from datetime import date
from pathlib import Path
from typing import Any

from backfill_daily import day_window, descending_dates
from decode_enrichment_windows import DECODER_VERSION, transaction_signature
from spool_enrichment_pages import DEFAULT_SPOOL, window_dir
from spool_enrichment_pages import decode_page_bytes, load_meta


DEFAULT_DB = Path("data/ml_universe/universe.sqlite")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--spool-dir", type=Path, default=DEFAULT_SPOOL)
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument(
        "--verify-blobs",
        choices=("none", "sample", "all"),
        default="sample",
    )
    parser.add_argument("--blob-sample-size", type=int, default=1_000)
    parser.add_argument(
        "--global-db-check",
        choices=("none", "quick", "full"),
        default="none",
        help="whole-database SQLite check; targeted cohort checks always run",
    )
    parser.add_argument("--progress", action="store_true")
    return parser.parse_args()


def scalar(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...]) -> int:
    return int(conn.execute(sql, params).fetchone()[0])


def main() -> int:
    args = parse_args()
    if args.days <= 0:
        raise SystemExit("--days must be positive")
    ranges = [
        day_window(value, args.timezone)
        for value in descending_dates(args.start_date, args.days)
    ]
    lower = min(row.start_epoch for row in ranges)
    upper = max(row.end_epoch_exclusive for row in ranges)
    uri = f"file:{args.ml_db.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    params = (args.policy_version, lower, upper)
    target = """
        FROM enrichment_windows w
        JOIN graduated_mints g ON g.mint=w.mint
        LEFT JOIN enrichment_window_scans s ON s.window_id=w.id
        WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
    """
    windows = scalar(conn, "SELECT COUNT(*) " + target, params)
    errors: list[str] = []
    if windows == 0:
        errors.append("no target windows")

    status_counts = {
        str(row[0] or "missing"): int(row[1])
        for row in conn.execute(
            "SELECT s.status, COUNT(*) " + target + " GROUP BY s.status", params
        )
    }
    bad_statuses = {
        key: value
        for key, value in status_counts.items()
        if key != "complete"
    }
    if bad_statuses:
        errors.append(f"unfinished/error scan statuses: {bad_statuses}")

    checks = {
        "scan_page_count_mismatch": """
            SELECT COUNT(*) FROM (
                SELECT w.id
                FROM enrichment_windows w
                JOIN graduated_mints g ON g.mint=w.mint
                JOIN enrichment_window_scans s ON s.window_id=w.id
                LEFT JOIN enrichment_window_pages p ON p.window_id=w.id
                WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
                GROUP BY w.id HAVING COUNT(p.page_ordinal) != s.pages
            )
        """,
        "page_transaction_count_mismatch": """
            SELECT COUNT(*) FROM (
                SELECT w.id
                FROM enrichment_windows w
                JOIN graduated_mints g ON g.mint=w.mint
                JOIN enrichment_window_scans s ON s.window_id=w.id
                LEFT JOIN enrichment_window_pages p ON p.window_id=w.id
                WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
                GROUP BY w.id
                HAVING COALESCE(SUM(p.transactions_received),0) != s.transactions_fetched
            )
        """,
        "membership_count_mismatch": """
            SELECT COUNT(*) FROM (
                SELECT w.id
                FROM enrichment_windows w
                JOIN graduated_mints g ON g.mint=w.mint
                JOIN enrichment_window_scans s ON s.window_id=w.id
                LEFT JOIN enrichment_window_transactions m ON m.window_id=w.id
                WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
                GROUP BY w.id HAVING COUNT(m.signature) != s.transactions_fetched
            )
        """,
        "missing_raw_transactions": """
            SELECT COUNT(*)
            FROM enrichment_windows w
            JOIN graduated_mints g ON g.mint=w.mint
            JOIN enrichment_window_transactions m ON m.window_id=w.id
            LEFT JOIN exact_transactions t ON t.signature=m.signature
            WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
              AND t.signature IS NULL
        """,
        "transactions_outside_window": """
            SELECT COUNT(*)
            FROM enrichment_windows w
            JOIN graduated_mints g ON g.mint=w.mint
            JOIN enrichment_window_transactions m ON m.window_id=w.id
            JOIN exact_transactions t ON t.signature=m.signature
            WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
              AND (t.block_time<w.start_epoch OR t.block_time>=w.end_epoch_exclusive)
        """,
        "raw_transaction_metadata_mismatch": """
            SELECT COUNT(*)
            FROM enrichment_windows w
            JOIN graduated_mints g ON g.mint=w.mint
            JOIN enrichment_window_transactions m ON m.window_id=w.id
            JOIN exact_transactions t ON t.signature=m.signature
            WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
              AND (t.mint!=w.mint OR t.pool!=w.pool)
        """,
        "missing_decode_audits": """
            SELECT COUNT(*)
            FROM enrichment_windows w
            JOIN graduated_mints g ON g.mint=w.mint
            JOIN enrichment_window_transactions m ON m.window_id=w.id
            LEFT JOIN exact_transaction_decode_audits a
              ON a.signature=m.signature AND a.mint=w.mint AND a.decoder_version=?
            WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
              AND a.signature IS NULL
        """,
        "unsupported_decode_audits": """
            SELECT COUNT(*)
            FROM enrichment_windows w
            JOIN graduated_mints g ON g.mint=w.mint
            JOIN enrichment_window_transactions m ON m.window_id=w.id
            JOIN exact_transaction_decode_audits a
              ON a.signature=m.signature AND a.mint=w.mint AND a.decoder_version=?
            WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
              AND a.status='unsupported'
        """,
        "decoded_swap_missing_normalized_row": """
            SELECT COUNT(*)
            FROM enrichment_windows w
            JOIN graduated_mints g ON g.mint=w.mint
            JOIN enrichment_window_transactions m ON m.window_id=w.id
            JOIN exact_transaction_decode_audits a
              ON a.signature=m.signature AND a.mint=w.mint AND a.decoder_version=?
            LEFT JOIN exact_swaps x
              ON x.signature=m.signature AND x.mint=w.mint AND x.decoder_version=a.decoder_version
            WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
              AND a.status='decoded_swap' AND x.signature IS NULL
        """,
        "nonswap_with_normalized_row": """
            SELECT COUNT(*)
            FROM enrichment_windows w
            JOIN graduated_mints g ON g.mint=w.mint
            JOIN enrichment_window_transactions m ON m.window_id=w.id
            JOIN exact_transaction_decode_audits a
              ON a.signature=m.signature AND a.mint=w.mint AND a.decoder_version=?
            JOIN exact_swaps x
              ON x.signature=m.signature AND x.mint=w.mint AND x.decoder_version=a.decoder_version
            WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
              AND a.status!='decoded_swap'
        """,
        "invalid_complete_state": """
            SELECT COUNT(*) FROM (
                SELECT w.id, s.status, p.response_token,
                       ROW_NUMBER() OVER (PARTITION BY w.id ORDER BY p.page_ordinal DESC) AS rn
                FROM enrichment_windows w
                JOIN graduated_mints g ON g.mint=w.mint
                JOIN enrichment_window_scans s ON s.window_id=w.id
                JOIN enrichment_window_pages p ON p.window_id=w.id
                WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
            ) WHERE rn=1 AND (status!='complete' OR response_token IS NOT NULL)
        """,
        "broken_pagination_chain": """
            SELECT COUNT(*) FROM (
                SELECT p.window_id, p.page_ordinal, p.request_token,
                       LAG(p.response_token) OVER (
                           PARTITION BY p.window_id ORDER BY p.page_ordinal
                       ) AS previous_response
                FROM enrichment_window_pages p
                JOIN enrichment_windows w ON w.id=p.window_id
                JOIN graduated_mints g ON g.mint=w.mint
                WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
            ) WHERE page_ordinal>0 AND request_token IS NOT previous_response
        """,
        "invalid_first_page_token": """
            SELECT COUNT(*)
            FROM enrichment_window_pages p
            JOIN enrichment_windows w ON w.id=p.window_id
            JOIN graduated_mints g ON g.mint=w.mint
            WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
              AND p.page_ordinal=0 AND p.request_token IS NOT NULL
        """,
        "noncontiguous_page_ordinals": """
            SELECT COUNT(*) FROM (
                SELECT p.window_id, MIN(p.page_ordinal) AS first_ordinal,
                       MAX(p.page_ordinal) AS last_ordinal, COUNT(*) AS page_count
                FROM enrichment_window_pages p
                JOIN enrichment_windows w ON w.id=p.window_id
                JOIN graduated_mints g ON g.mint=w.mint
                WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
                GROUP BY p.window_id
            ) WHERE first_ordinal!=0 OR last_ordinal!=page_count-1
        """,
        "completed_without_page_evidence": """
            SELECT COUNT(*) FROM (
                SELECT w.id
                FROM enrichment_windows w
                JOIN graduated_mints g ON g.mint=w.mint
                JOIN enrichment_window_scans s ON s.window_id=w.id
                LEFT JOIN enrichment_window_pages p ON p.window_id=w.id
                WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
                  AND s.status='complete'
                GROUP BY w.id HAVING COUNT(p.page_ordinal)=0
            )
        """,
        "nonmonotonic_pages": """
            SELECT COUNT(*) FROM (
                SELECT p.window_id, p.page_ordinal, p.first_block_time, p.last_block_time,
                       LAG(p.last_block_time) OVER (
                           PARTITION BY p.window_id ORDER BY p.page_ordinal
                       ) AS previous_last
                FROM enrichment_window_pages p
                JOIN enrichment_windows w ON w.id=p.window_id
                JOIN graduated_mints g ON g.mint=w.mint
                WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
            ) WHERE (first_block_time>last_block_time)
               OR (page_ordinal>0 AND first_block_time<previous_last)
        """,
    }
    check_results: dict[str, int] = {}
    for name, sql in checks.items():
        started = time.monotonic()
        query_params: tuple[Any, ...] = params
        if name in {
            "missing_decode_audits",
            "unsupported_decode_audits",
            "decoded_swap_missing_normalized_row",
            "nonswap_with_normalized_row",
        }:
            query_params = (DECODER_VERSION, *params)
        value = scalar(conn, sql, query_params)
        check_results[name] = value
        if value:
            errors.append(f"{name}: {value}")
        if args.progress:
            print(
                f"{name}: {value} ({time.monotonic() - started:.2f}s)",
                file=sys.stderr,
                flush=True,
            )

    integrity = "skipped"
    foreign_key_errors: int | str = "skipped"
    if args.global_db_check != "none":
        pragma = "quick_check" if args.global_db_check == "quick" else "integrity_check"
        integrity = str(conn.execute(f"PRAGMA {pragma}").fetchone()[0])
        foreign_key_errors = len(list(conn.execute("PRAGMA foreign_key_check")))
        if integrity != "ok":
            errors.append(f"sqlite {pragma}: {integrity}")
        if foreign_key_errors:
            errors.append(f"foreign key errors: {foreign_key_errors}")

    decode_reasons = Counter(
        {
            str(row[0]): int(row[1])
            for row in conn.execute(
                """
                SELECT a.reason, COUNT(*)
                FROM enrichment_windows w
                JOIN graduated_mints g ON g.mint=w.mint
                JOIN enrichment_window_transactions m ON m.window_id=w.id
                JOIN exact_transaction_decode_audits a
                  ON a.signature=m.signature AND a.mint=w.mint AND a.decoder_version=?
                WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
                GROUP BY a.reason
                """,
                (DECODER_VERSION, *params),
            )
        }
    )

    blob_errors = 0
    blobs_checked = 0
    if args.verify_blobs != "none":
        blob_sql = """
            SELECT DISTINCT t.signature, t.raw_codec, t.raw_bytes, t.compressed_bytes,
                            t.raw_blob
            FROM enrichment_windows w
            JOIN graduated_mints g ON g.mint=w.mint
            JOIN enrichment_window_transactions m ON m.window_id=w.id
            JOIN exact_transactions t ON t.signature=m.signature
            WHERE w.policy_version=? AND g.migrated_epoch>=? AND g.migrated_epoch<?
            ORDER BY t.raw_codec, t.raw_blob, t.signature
        """
        blob_params: list[Any] = list(params)
        if args.verify_blobs == "sample":
            blob_sql += " LIMIT ?"
            blob_params.append(args.blob_sample_size)
        page_cache: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        for row in conn.execute(blob_sql, blob_params):
            blobs_checked += 1
            try:
                codec = str(row["raw_codec"])
                if codec == "zlib-json-v1":
                    raw = zlib.decompress(row["raw_blob"])
                    payload = json.loads(raw)
                    valid = (
                        len(raw) == int(row["raw_bytes"])
                        and len(row["raw_blob"]) == int(row["compressed_bytes"])
                        and transaction_signature(payload) == row["signature"]
                    )
                elif codec == "spool-page-ref-v1":
                    reference_bytes = bytes(row["raw_blob"])
                    reference = json.loads(reference_bytes)
                    directory = window_dir(
                        args.spool_dir,
                        str(reference["policy"]),
                        int(reference["window_id"]),
                    )
                    path = directory / str(reference["data_file"])
                    cache_key = str(path)
                    transactions = page_cache.get(cache_key)
                    if transactions is None:
                        compressed = path.read_bytes()
                        if hashlib.sha256(compressed).hexdigest() != reference["sha256"]:
                            raise RuntimeError("spool reference checksum mismatch")
                        meta_path = directory / f"{int(reference['page_ordinal']):08d}.meta.json"
                        meta = load_meta(meta_path)
                        if meta.data_file != reference["data_file"] or meta.sha256 != reference["sha256"]:
                            raise RuntimeError("spool reference metadata mismatch")
                        page_payload = decode_page_bytes(compressed, meta.compression_codec)
                        transactions = page_payload["transactions"]
                        page_cache[cache_key] = transactions
                        if len(page_cache) > 8:
                            page_cache.popitem(last=False)
                    offset = int(reference["transaction_offset"])
                    valid = (
                        len(reference_bytes) == int(row["compressed_bytes"])
                        and 0 <= offset < len(transactions)
                        and transaction_signature(transactions[offset]) == row["signature"]
                    )
                else:
                    valid = False
                if not valid:
                    blob_errors += 1
            except Exception:
                blob_errors += 1
        if blob_errors:
            errors.append(f"raw blob verification failures: {blob_errors}")

    summary = {
        "policy_version": args.policy_version,
        "start_date": args.start_date.isoformat(),
        "days": args.days,
        "windows": windows,
        "status_counts": status_counts,
        "checks": check_results,
        "sqlite_integrity": integrity,
        "foreign_key_errors": foreign_key_errors,
        "decode_reasons": dict(decode_reasons),
        "blobs_checked": blobs_checked,
        "blob_errors": blob_errors,
        "verified": not errors,
        "errors": errors,
    }
    print(json.dumps(summary, sort_keys=True))
    conn.close()
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
