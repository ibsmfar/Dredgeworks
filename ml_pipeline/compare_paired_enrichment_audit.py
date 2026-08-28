#!/usr/bin/env python3
"""Compare a fully decoded audit cohort with selective enrichment windows."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any


DEFAULT_DB = Path("data/ml_universe/universe.sqlite")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ml-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--audit-policy", required=True)
    parser.add_argument("--selective-policy", required=True)
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    uri = f"file:{args.ml_db.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    audit_status = {
        str(row[0] or "missing"): int(row[1])
        for row in conn.execute(
            """
            SELECT s.status,COUNT(*) FROM enrichment_windows w
            LEFT JOIN enrichment_window_scans s ON s.window_id=w.id
            WHERE w.policy_version=? GROUP BY s.status
            """,
            (args.audit_policy,),
        )
    }
    if not audit_status or set(audit_status) != {"complete"}:
        raise SystemExit(f"full audit decode is not complete: {audit_status}")

    rows = conn.execute(
        """
        WITH audit_mints AS (
            SELECT DISTINCT mint FROM enrichment_windows WHERE policy_version=?
        ), truth AS (
            SELECT w.mint,t.signature,t.block_time
            FROM enrichment_windows w
            JOIN enrichment_window_transactions m ON m.window_id=w.id
            JOIN exact_transactions t ON t.signature=m.signature
            WHERE w.policy_version=?
        ), covered AS (
            SELECT DISTINCT t.mint,t.signature
            FROM truth t
            JOIN enrichment_windows s
              ON s.policy_version=? AND s.mint=t.mint
             AND t.block_time>=s.start_epoch AND t.block_time<s.end_epoch_exclusive
        )
        SELECT a.mint,
               COUNT(DISTINCT t.signature) AS full_transactions,
               COUNT(DISTINCT c.signature) AS selective_transactions
        FROM audit_mints a
        LEFT JOIN truth t ON t.mint=a.mint
        LEFT JOIN covered c ON c.mint=t.mint AND c.signature=t.signature
        GROUP BY a.mint ORDER BY a.mint
        """,
        (args.audit_policy, args.audit_policy, args.selective_policy),
    ).fetchall()
    reason_rows = conn.execute(
        """
        SELECT w.selection_reason,COUNT(*) windows,SUM(w.estimated_transactions) estimated_transactions
        FROM enrichment_windows w
        WHERE w.policy_version=? AND w.mint IN (
            SELECT mint FROM enrichment_windows WHERE policy_version=?
        ) GROUP BY w.selection_reason ORDER BY estimated_transactions DESC
        """,
        (args.selective_policy, args.audit_policy),
    ).fetchall()
    conn.close()

    coins = []
    total_full = 0
    total_selective = 0
    for row in rows:
        full = int(row["full_transactions"])
        selective = int(row["selective_transactions"])
        total_full += full
        total_selective += selective
        coins.append(
            {
                "mint": row["mint"],
                "full_transactions": full,
                "selective_transactions": selective,
                "omitted_transactions": full - selective,
                "transaction_coverage": selective / full if full else None,
            }
        )
    report: dict[str, Any] = {
        "version": "paired-enrichment-comparison-v1",
        "audit_policy": args.audit_policy,
        "selective_policy": args.selective_policy,
        "coins": len(coins),
        "full_transactions": total_full,
        "selective_transactions": total_selective,
        "omitted_transactions": total_full - total_selective,
        "transaction_coverage": total_selective / total_full if total_full else None,
        "selective_reason_summary": [dict(row) for row in reason_rows],
        "per_coin": coins,
        "note": (
            "Transaction coverage is necessary but not sufficient. Feature-state and "
            "transition coverage must be added before selective decoding is approved."
        ),
    }
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
