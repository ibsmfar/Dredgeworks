#!/usr/bin/env python3
"""Decode one committed archive day into a temporary auditable SQLite source.

The external archive remains the immutable source of truth.  This compact day
database exists only to reuse the already-tested trajectory materializer; it
stores tiny raw-source references rather than duplicating transaction JSON.
The final database is published atomically only after full reconciliation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from archive_training_source import SourcePage, iter_day_pages
from backfill_daily import day_window
from import_enrichment_spool import ImportWindow, prepare_page
from ml_db import connect
from spool_enrichment_pages import PageMeta


DEFAULT_POLICY = "causal_enrichment_v4_information"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universe-db", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--policy-version", default=DEFAULT_POLICY)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--legacy-snapshot", type=Path)
    parser.add_argument("--output-db", type=Path, required=True)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--replace", action="store_true")
    parser.add_argument(
        "--batch-pages",
        type=int,
        default=250,
        help="Validate pages individually, then write this many pages per SQLite batch.",
    )
    return parser.parse_args()


def _columns(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [
        str(row[1])
        for row in conn.execute(f"PRAGMA {schema}.table_info({table})").fetchall()
    ]


def _table_exists(conn: sqlite3.Connection, schema: str, table: str) -> bool:
    return conn.execute(
        f"SELECT 1 FROM {schema}.sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone() is not None


def _copy_table(
    conn: sqlite3.Connection,
    table: str,
    where_sql: str,
    parameters: tuple[Any, ...],
) -> int:
    if not _table_exists(conn, "source", table):
        return 0
    destination = _columns(conn, "main", table)
    source = set(_columns(conn, "source", table))
    names = [name for name in destination if name in source]
    if not names:
        raise RuntimeError(f"no shared columns for {table}")
    quoted = ",".join(f'"{name}"' for name in names)
    before = conn.total_changes
    conn.execute(
        f"INSERT OR IGNORE INTO main.{table}({quoted}) "
        f"SELECT {quoted} FROM source.{table} WHERE {where_sql}",
        parameters,
    )
    return conn.total_changes - before


def initialize_metadata(
    output_db: Path,
    universe_db: Path,
    policy: str,
    lower: int,
    upper: int,
) -> dict[str, int]:
    conn = connect(output_db)
    conn.execute("ATTACH DATABASE ? AS source", (str(universe_db.resolve()),))
    counts: dict[str, int] = {}
    with conn:
        counts["graduated_mints"] = _copy_table(
            conn,
            "graduated_mints",
            "migrated_epoch>=? AND migrated_epoch<?",
            (lower, upper),
        )
        counts["enrichment_windows"] = _copy_table(
            conn,
            "enrichment_windows",
            "policy_version=? AND mint IN (SELECT mint FROM main.graduated_mints)",
            (policy,),
        )
        counts["bundle_fingerprints"] = _copy_table(
            conn,
            "bundle_fingerprints",
            "mint IN (SELECT mint FROM main.graduated_mints)",
            (),
        )
        counts["bundle_state_snapshots"] = _copy_table(
            conn,
            "bundle_state_snapshots",
            "mint IN (SELECT mint FROM main.graduated_mints)",
            (),
        )
        conn.execute(
            "INSERT OR IGNORE INTO enrichment_window_scans(window_id,status) "
            "SELECT id,'pending' FROM enrichment_windows"
        )
    conn.execute("DETACH DATABASE source")
    conn.close()
    return counts


def load_windows(db_path: Path) -> dict[int, ImportWindow]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT w.id,w.mint,w.pool,COALESCE(g.quote_mint,?) AS quote_mint,
               w.start_epoch,w.end_epoch_exclusive,0 AS pages,
               0 AS transactions_fetched,NULL AS pagination_token
        FROM enrichment_windows w JOIN graduated_mints g ON g.mint=w.mint
        ORDER BY w.id
        """,
        ("So11111111111111111111111111111111111111112",),
    ).fetchall()
    conn.close()
    return {int(row["id"]): ImportWindow(**dict(row)) for row in rows}


def _page_meta(page: SourcePage) -> PageMeta:
    return PageMeta(
        window_id=page.window_id,
        page_ordinal=page.page_ordinal,
        request_token=page.request_token,
        response_token=page.response_token,
        transactions_received=page.transactions_received,
        first_block_time=page.first_block_time,
        last_block_time=page.last_block_time,
        rpc_credits=page.rpc_credits,
        compressed_bytes=0,
        sha256=hashlib.sha256(page.source_reference.encode()).hexdigest(),
        data_file=page.source_reference,
        compression_codec="external-archive-reference-v1",
    )


def store_batch(
    conn: sqlite3.Connection,
    windows: dict[int, ImportWindow],
    pages: list[SourcePage],
    policy: str,
    scan_state: dict[int, tuple[int, str | None, str]],
) -> tuple[int, int, int]:
    """Validate each page in source order, then write one atomic SQLite batch.

    Batching removes thousands of tiny SQLite calls without weakening the
    pagination, identity, or terminal-page checks.  The in-memory scan state is
    authoritative only inside this run; any exception aborts the whole staging
    artifact, so it can never be used to resume a partially committed day.
    """
    transaction_rows = []
    membership_rows = []
    audit_rows = []
    swap_rows = []
    page_rows = []
    scan_updates = []
    window_updates = []
    unsupported = 0
    for page in pages:
        window = windows.get(page.window_id)
        if window is None:
            raise RuntimeError(f"archive contains unplanned window {page.window_id}")
        current = scan_state.get(window.id)
        if current is None:
            row = conn.execute(
                "SELECT pages,pagination_token,status FROM enrichment_window_scans "
                "WHERE window_id=?",
                (window.id,),
            ).fetchone()
            if row is None:
                raise RuntimeError(f"missing scan state for window {window.id}")
            current = (int(row[0]), row[1], str(row[2]))
        expected_ordinal, expected_token, current_status = current
        if current_status == "complete":
            raise RuntimeError(f"page appeared after exhausted window {window.id}")
        if expected_ordinal != page.page_ordinal:
            raise RuntimeError(
                f"page ordinal mismatch window={window.id} "
                f"expected={expected_ordinal} got={page.page_ordinal}"
            )
        if expected_token != page.request_token:
            raise RuntimeError(f"page token mismatch window={window.id}")

        meta = _page_meta(page)
        prepared = prepare_page(window, meta, page.transactions, policy)
        transaction_rows.extend(prepared.transaction_rows)
        membership_rows.extend(prepared.membership_rows)
        audit_rows.extend(prepared.audit_rows)
        swap_rows.extend(prepared.swap_rows)
        unsupported += sum(1 for row in prepared.audit_rows if row[3] == "unsupported")
        status = "complete" if page.response_token is None else "running"
        scan_state[window.id] = (
            page.page_ordinal + 1,
            page.response_token,
            status,
        )
        page_rows.append((
            window.id,
            page.page_ordinal,
            page.request_token,
            page.response_token,
            page.transactions_received,
            page.first_block_time,
            page.last_block_time,
            page.rpc_credits,
        ))
        scan_updates.append((
            page.response_token,
            page.transactions_received,
            len(prepared.swap_rows),
            page.rpc_credits,
            status,
            window.id,
        ))
        window_updates.append((status, window.id))

    conn.executemany(
        """
        INSERT OR IGNORE INTO exact_transactions(
            signature,mint,pool,block_time,slot,transaction_index,succeeded,
            raw_codec,raw_bytes,compressed_bytes,raw_blob
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
        """,
        transaction_rows,
    )
    conn.executemany(
        "INSERT INTO enrichment_window_transactions(window_id,signature) VALUES(?,?)",
        membership_rows,
    )
    conn.executemany(
        """
        INSERT OR REPLACE INTO exact_transaction_decode_audits(
            signature,mint,decoder_version,status,reason
        ) VALUES(?,?,?,?,?)
        """,
        audit_rows,
    )
    if swap_rows:
        conn.executemany(
            """
            INSERT OR REPLACE INTO exact_swaps(
                signature,mint,pool,block_time,slot,side,token_amount,
                quote_mint,quote_amount,execution_price_quote,pool_price_quote,
                trader,decoder_version
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            swap_rows,
        )
    conn.executemany(
        """
        INSERT INTO enrichment_window_pages(
            window_id,page_ordinal,request_token,response_token,
            transactions_received,first_block_time,last_block_time,rpc_credits
        ) VALUES(?,?,?,?,?,?,?,?)
        """,
        page_rows,
    )
    conn.executemany(
        """
        UPDATE enrichment_window_scans SET pagination_token=?,pages=pages+1,
            transactions_fetched=transactions_fetched+?,
            decoded_swaps=decoded_swaps+?,rpc_credits=rpc_credits+?,status=?,
            updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
        WHERE window_id=?
        """,
        scan_updates,
    )
    conn.executemany(
        "UPDATE enrichment_windows SET status=? WHERE id=?", window_updates
    )
    return len(membership_rows), len(swap_rows), unsupported


def materialize(args: argparse.Namespace, temporary: Path) -> dict[str, Any]:
    batch_pages = int(getattr(args, "batch_pages", 250))
    if not 1 <= batch_pages <= 2_000:
        raise RuntimeError("--batch-pages must be between 1 and 2000")
    bounds = day_window(args.date, args.timezone)
    metadata = initialize_metadata(
        temporary,
        args.universe_db,
        args.policy_version,
        bounds.start_epoch,
        bounds.end_epoch_exclusive,
    )
    windows = load_windows(temporary)
    if not windows:
        raise RuntimeError(f"no planned windows for {args.date}")
    conn = connect(temporary)
    conn.execute("PRAGMA synchronous=FULL")
    page_count = memberships = swaps = unsupported = 0
    seen_windows: set[int] = set()
    scan_state: dict[int, tuple[int, str | None, str]] = {}
    pending_pages: list[SourcePage] = []
    conn.execute("BEGIN IMMEDIATE")
    try:
        for source_page in iter_day_pages(
            archive_root=args.archive_root,
            policy=args.policy_version,
            process_date=args.date,
            legacy_snapshot=args.legacy_snapshot,
        ):
            seen_windows.add(source_page.window_id)
            pending_pages.append(source_page)
            if len(pending_pages) >= batch_pages:
                tx_count, swap_count, unsupported_count = store_batch(
                    conn, windows, pending_pages, args.policy_version, scan_state
                )
                page_count += len(pending_pages)
                memberships += tx_count
                swaps += swap_count
                unsupported += unsupported_count
                pending_pages.clear()
                conn.commit()
                conn.execute("BEGIN IMMEDIATE")
                print(json.dumps({
                    "date": args.date.isoformat(),
                    "pages": page_count,
                    "memberships": memberships,
                    "swaps": swaps,
                }), flush=True)
        if pending_pages:
            tx_count, swap_count, unsupported_count = store_batch(
                conn, windows, pending_pages, args.policy_version, scan_state
            )
            page_count += len(pending_pages)
            memberships += tx_count
            swaps += swap_count
            unsupported += unsupported_count
            pending_pages.clear()
        conn.commit()
    except BaseException:
        conn.rollback()
        conn.close()
        raise
    missing = set(windows) - seen_windows
    extra = seen_windows - set(windows)
    incomplete = conn.execute(
        "SELECT COUNT(*) FROM enrichment_window_scans WHERE status!='complete'"
    ).fetchone()[0]
    page_rows = conn.execute("SELECT COUNT(*) FROM enrichment_window_pages").fetchone()[0]
    membership_rows = conn.execute(
        "SELECT COUNT(*) FROM enrichment_window_transactions"
    ).fetchone()[0]
    audit_missing = conn.execute(
        """
        SELECT COUNT(*) FROM (
          SELECT DISTINCT t.signature,w.mint
          FROM enrichment_window_transactions t
          JOIN enrichment_windows w ON w.id=t.window_id
          LEFT JOIN exact_transaction_decode_audits a
            ON a.signature=t.signature AND a.mint=w.mint
          WHERE a.signature IS NULL
        )
        """
    ).fetchone()[0]
    integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
    conn.close()
    if missing or extra or incomplete or audit_missing:
        raise RuntimeError(
            f"staging reconciliation failed missing={sorted(missing)[:10]} "
            f"extra={sorted(extra)[:10]} incomplete={incomplete} "
            f"audit_missing={audit_missing}"
        )
    if page_rows != page_count or membership_rows != memberships:
        raise RuntimeError("staging row totals disagree with streamed totals")
    if integrity != "ok":
        raise RuntimeError(f"SQLite integrity check failed: {integrity}")
    return {
        "schema_version": "archived-training-day-v1",
        "status": "complete",
        "date": args.date.isoformat(),
        "policy_version": args.policy_version,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "universe_db": str(args.universe_db.resolve()),
        "archive_root": str(args.archive_root),
        "legacy_snapshot": (
            str(args.legacy_snapshot.resolve()) if args.legacy_snapshot else None
        ),
        "windows": len(windows),
        "pages": page_count,
        "transaction_memberships": memberships,
        "decoded_swaps_with_overlap": swaps,
        "unsupported_memberships": unsupported,
        "metadata_rows": metadata,
        "sqlite_integrity": integrity,
    }


def main() -> int:
    args = parse_args()
    if args.output_db.exists() and not args.replace:
        raise RuntimeError(f"output exists: {args.output_db}; use --replace")
    args.output_db.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        prefix=f".{args.output_db.name}.", suffix=".partial", dir=args.output_db.parent
    )
    os.close(fd)
    temporary = Path(name)
    temporary.unlink()
    try:
        summary = materialize(args, temporary)
        with temporary.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(temporary, args.output_db)
        manifest = args.output_db.with_suffix(".manifest.json")
        encoded = (json.dumps(summary, indent=2, sort_keys=True) + "\n").encode()
        manifest.write_bytes(encoded)
        print(json.dumps({
            **summary,
            "output_db": str(args.output_db),
            "manifest": str(manifest),
            "manifest_sha256": hashlib.sha256(encoded).hexdigest(),
        }, sort_keys=True))
        return 0
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
