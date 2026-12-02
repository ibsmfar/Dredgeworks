#!/usr/bin/env python3
"""Backfill static launch fingerprints without querying present-day balances."""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path
from typing import Any

from backfill_daily import day_window, descending_dates
from ml_db import connect


FINGERPRINT_VERSION = "same_slot_consecutive_v2"
DEFAULT_DB = Path("data/ml_universe/universe.sqlite")
DEFAULT_BINARY = Path("target/release/bundle_fingerprint")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--policy-version")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def select_mints(
    path: Path,
    lower: int,
    upper: int,
    replace: bool,
    policy_version: str | None,
) -> list[str]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    query = (
        "SELECT g.mint FROM graduated_mints g "
        "LEFT JOIN bundle_fingerprints f ON f.mint=g.mint "
        "WHERE g.migrated_epoch>=? AND g.migrated_epoch<? "
        + ("" if replace else "AND f.mint IS NULL ")
        + (
            "" if policy_version is None else
            "AND EXISTS (SELECT 1 FROM enrichment_windows w "
            "WHERE w.mint=g.mint AND w.policy_version=?) "
        )
        + "ORDER BY g.migrated_epoch,g.mint"
    )
    parameters: list[object] = [lower, upper]
    if policy_version is not None:
        parameters.append(policy_version)
    rows = [str(row[0]) for row in connection.execute(query, parameters)]
    connection.close()
    return rows


def fetch(binary: Path, mint: str) -> dict[str, Any]:
    error = "unknown bundle fingerprint failure"
    for attempt in range(3):
        completed = subprocess.run(
            [str(binary), mint, "--json", "--initial-only"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=60,
        )
        if completed.returncode == 0:
            return json.loads(completed.stdout)
        error = completed.stderr.strip() or completed.stdout.strip() or error
        if attempt < 2:
            time.sleep(2.0**attempt)
    raise RuntimeError(error)


def store(connection: sqlite3.Connection, value: dict[str, Any]) -> None:
    mint = str(value["mint"])
    bundled_pct = float(value["bundled_supply_pct"])
    complete = bool(value["bundle_sequence_complete"])
    confidence = 1.0 if complete else 0.0
    buys = value.get("buys") or []
    accounts: dict[str, tuple[str, float]] = {}
    for buy in buys:
        token_account = str(buy["token_account"])
        owner = str(buy["buyer"])
        previous_owner, previous_tokens = accounts.get(token_account, (owner, 0.0))
        if previous_owner != owner:
            raise ValueError(f"token account owner changed inside launch fingerprint: {mint}")
        accounts[token_account] = (owner, previous_tokens + float(buy["tokens_received"]))
    total_supply = float(value["total_supply"])
    connection.execute(
        """
        INSERT INTO bundle_fingerprints (
            mint,fingerprint_version,creation_signature,creation_slot,creation_epoch,
            total_supply,initial_bundled_tokens,initial_bundled_supply_pct,
            initial_largest_cluster_pct,initial_cluster_wallet_count,confidence,
            bundle_sequence_complete,accounts_truncated,raw_summary_json
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(mint) DO UPDATE SET
            fingerprint_version=excluded.fingerprint_version,
            creation_signature=excluded.creation_signature,
            creation_slot=excluded.creation_slot,
            creation_epoch=excluded.creation_epoch,
            total_supply=excluded.total_supply,
            initial_bundled_tokens=excluded.initial_bundled_tokens,
            initial_bundled_supply_pct=excluded.initial_bundled_supply_pct,
            initial_largest_cluster_pct=excluded.initial_largest_cluster_pct,
            initial_cluster_wallet_count=excluded.initial_cluster_wallet_count,
            confidence=excluded.confidence,
            bundle_sequence_complete=excluded.bundle_sequence_complete,
            accounts_truncated=excluded.accounts_truncated,
            raw_summary_json=excluded.raw_summary_json
        """,
        (
            mint, FINGERPRINT_VERSION, value["creation_signature"],
            int(value["creation_slot"]), int(value["creation_block_time"]), total_supply,
            float(value["bundled_tokens"]), bundled_pct, bundled_pct,
            int(value["bundled_buyers"]), confidence, int(complete), 0,
            json.dumps(value, separators=(",", ":"), sort_keys=True),
        ),
    )
    connection.execute("DELETE FROM bundle_initial_accounts WHERE mint=?", (mint,))
    connection.executemany(
        """INSERT INTO bundle_initial_accounts
           (mint,owner,token_account,initial_tokens,initial_supply_pct,cohort)
           VALUES (?,?,?,?,?,?)""",
        (
            (mint, owner, token_account, tokens, tokens / total_supply * 100.0,
             "same_slot_bundle")
            for token_account, (owner, tokens) in accounts.items()
        ),
    )


def main() -> int:
    args = parse_args()
    if args.days <= 0 or not 1 <= args.workers <= 32:
        raise SystemExit("invalid --days/--workers")
    windows = [day_window(value, args.timezone) for value in descending_dates(args.start_date, args.days)]
    lower = min(window.start_epoch for window in windows)
    upper = max(window.end_epoch_exclusive for window in windows)
    # Install the additive schema before opening the read-only selection handle.
    schema_connection = connect(args.db)
    schema_connection.close()
    mints = select_mints(
        args.db, lower, upper, args.replace, args.policy_version
    )
    if args.dry_run:
        print(json.dumps({"mints": len(mints), "lower": lower, "upper": upper}, indent=2))
        return 0
    if not args.binary.exists():
        raise SystemExit(f"bundle fingerprint binary is missing: {args.binary}")
    connection = connect(args.db)
    failures: list[dict[str, str]] = []
    complete = 0
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(fetch, args.binary, mint): mint for mint in mints}
        for future in as_completed(futures):
            mint = futures[future]
            try:
                value = future.result()
                with connection:
                    store(connection, value)
                complete += 1
            except Exception as error:  # one mint cannot erase successful independent work
                failures.append({"mint": mint, "error": str(error)})
    connection.close()
    print(json.dumps({
        "status": "complete" if not failures else "partial",
        "mints_selected": len(mints),
        "mints_complete": complete,
        "failures": failures,
    }, indent=2))
    return 0 if not failures else 2


if __name__ == "__main__":
    raise SystemExit(main())
