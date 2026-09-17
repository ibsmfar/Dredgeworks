#!/usr/bin/env python3
"""Reconstruct known launch-owner inventory causally through selected campaigns.

This is deliberately separate from the pool archive.  It follows both the
identified owner addresses and their known token accounts, because pool-only
history cannot see wallet transfers.  A mint is marked complete only after the
entire discovered address frontier has been paginated through the requested
end time.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from backfill_daily import RpcClient, day_window, descending_dates
from bundle_state import BUNDLE_STATE_VERSION
from ml_db import connect
from probe_pump_migrations_helius import get_api_key


DEFAULT_DB = Path("data/ml_universe/universe.sqlite")
PAGE_LIMIT = 100
RPC_CREDITS_PER_PAGE = 50
SOURCE = "helius_known_owner_history_v1"


@dataclass(frozen=True)
class ParsedBundleTransaction:
    balance_events: tuple[tuple[int, int, int, str, str, str, float], ...]
    outflows: tuple[tuple[int, int, int, str, str, None, float], ...]
    discovered_accounts: tuple[str, ...]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--retries", type=int, default=5)
    parser.add_argument("--mint")
    parser.add_argument("--policy-version")
    parser.add_argument("--candidate-manifest", type=Path)
    parser.add_argument("--horizon-seconds", type=int, default=3_600)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def account_keys(transaction: dict[str, Any]) -> list[str]:
    rows = transaction.get("transaction", {}).get("message", {}).get("accountKeys") or []
    return [str(row.get("pubkey")) if isinstance(row, dict) else str(row) for row in rows]


def token_amount(balance: dict[str, Any]) -> float:
    value = balance.get("uiTokenAmount") or {}
    if value.get("uiAmountString") is not None:
        return float(value["uiAmountString"])
    raw = float(value.get("amount") or 0)
    return raw / (10 ** int(value.get("decimals") or 0))


def token_balances(
    transaction: dict[str, Any], field: str, mint: str
) -> dict[str, tuple[str | None, float]]:
    keys = account_keys(transaction)
    result: dict[str, tuple[str | None, float]] = {}
    for row in transaction.get("meta", {}).get(field) or []:
        if row.get("mint") != mint:
            continue
        index = int(row["accountIndex"])
        if not 0 <= index < len(keys):
            raise ValueError("token balance account index is outside account keys")
        result[keys[index]] = (
            str(row["owner"]) if row.get("owner") else None,
            token_amount(row),
        )
    return result


def transaction_signature(transaction: dict[str, Any]) -> str:
    signatures = transaction.get("transaction", {}).get("signatures") or []
    if not signatures:
        raise ValueError("transaction lacks a signature")
    return str(signatures[0])


def parse_bundle_transaction(
    transaction: dict[str, Any], mint: str, known_owners: set[str]
) -> ParsedBundleTransaction:
    epoch = int(transaction["blockTime"])
    slot = int(transaction["slot"])
    index = int(transaction.get("transactionIndex", -1))
    signature = transaction_signature(transaction)
    pre = token_balances(transaction, "preTokenBalances", mint)
    post = token_balances(transaction, "postTokenBalances", mint)

    affected_accounts = set(pre) | set(post)
    balance_events: list[tuple[int, int, int, str, str, str, float]] = []
    discovered: set[str] = set()
    pre_by_owner: dict[str, float] = {}
    post_by_owner: dict[str, float] = {}
    for token_account in affected_accounts:
        pre_owner, pre_amount = pre.get(token_account, (None, 0.0))
        post_owner, post_amount = post.get(token_account, (pre_owner, 0.0))
        owner = post_owner or pre_owner
        if owner not in known_owners:
            continue
        discovered.add(token_account)
        pre_by_owner[owner] = pre_by_owner.get(owner, 0.0) + pre_amount
        post_by_owner[owner] = post_by_owner.get(owner, 0.0) + post_amount
        balance_events.append(
            (epoch, slot, index, signature, owner, token_account, post_amount)
        )

    cohort_outflow = max(
        0.0, sum(pre_by_owner.values()) - sum(post_by_owner.values())
    )
    outflows: list[tuple[int, int, int, str, str, None, float]] = []
    if cohort_outflow > 0:
        declines = {
            owner: max(0.0, pre_by_owner.get(owner, 0.0) - post_by_owner.get(owner, 0.0))
            for owner in known_owners
        }
        total_declines = sum(declines.values())
        if total_declines <= 0:
            raise ValueError("cohort outflow has no attributable declining owner")
        remaining = cohort_outflow
        nonzero = [(owner, value) for owner, value in sorted(declines.items()) if value > 0]
        for ordinal, (owner, decline) in enumerate(nonzero):
            allocation = (
                remaining
                if ordinal == len(nonzero) - 1
                else cohort_outflow * decline / total_declines
            )
            remaining -= allocation
            outflows.append((epoch, slot, index, signature, owner, None, allocation))
    return ParsedBundleTransaction(
        tuple(balance_events), tuple(outflows), tuple(sorted(discovered))
    )


def selected_mints(
    connection: sqlite3.Connection,
    lower: int,
    upper: int,
    mint: str | None,
    policy_version: str | None,
) -> list[tuple[str, int]]:
    policy_clause = "" if policy_version is None else " AND w.policy_version=?"
    parameters: list[object] = [lower, upper, mint, mint]
    if policy_version is not None:
        parameters.append(policy_version)
    rows = connection.execute(
        """
        SELECT f.mint,MAX(w.end_epoch_exclusive) AS end_epoch
        FROM bundle_fingerprints f
        JOIN graduated_mints g ON g.mint=f.mint
        JOIN enrichment_windows w ON w.mint=f.mint
        WHERE g.migrated_epoch>=? AND g.migrated_epoch<?
          AND f.initial_bundled_supply_pct>0
          AND EXISTS (
              SELECT 1 FROM bundle_initial_accounts a WHERE a.mint=f.mint
          )
          AND (? IS NULL OR f.mint=?)
        """ + policy_clause + """
        GROUP BY f.mint ORDER BY g.migrated_epoch,f.mint
        """,
        parameters,
    ).fetchall()
    return [(str(row["mint"]), int(row["end_epoch"])) for row in rows]


def manifest_mints(
    connection: sqlite3.Connection,
    path: Path,
    lower: int,
    upper: int,
    horizon_seconds: int,
    mint: str | None,
) -> list[tuple[str, int]]:
    payload = json.loads(path.read_text())
    end_by_mint = {
        str(row["mint"]): int(row["trigger_epoch"]) + horizon_seconds
        for row in payload["candidates_detail"]
        if lower <= int(row["migrated_epoch"]) < upper
        and (mint is None or str(row["mint"]) == mint)
    }
    if not end_by_mint:
        return []
    placeholders = ",".join("?" for _ in end_by_mint)
    rows = connection.execute(
        f"SELECT f.mint,c.status,c.complete_through_epoch "
        f"FROM bundle_fingerprints f "
        f"LEFT JOIN bundle_state_coverage c ON c.mint=f.mint "
        f"WHERE f.mint IN ({placeholders}) AND f.initial_bundled_supply_pct>0 "
        "AND EXISTS (SELECT 1 FROM bundle_initial_accounts a WHERE a.mint=f.mint)",
        tuple(end_by_mint),
    ).fetchall()
    return sorted(
        (
            (str(row["mint"]), end_by_mint[str(row["mint"])])
            for row in rows
            if not (
                str(row["status"] or "") == "complete"
                and int(row["complete_through_epoch"] or 0)
                >= end_by_mint[str(row["mint"])]
            )
        ),
        key=lambda item: item[0],
    )


def fetch_address_history(
    rpc: RpcClient,
    address: str,
    mint: str,
    start_epoch: int,
    end_epoch: int,
) -> Iterable[list[dict[str, Any]]]:
    token: str | None = None
    seen_tokens: set[str] = set()
    while True:
        options: dict[str, Any] = {
            "transactionDetails": "full",
            "sortOrder": "asc",
            "limit": PAGE_LIMIT,
            "commitment": "finalized",
            "encoding": "jsonParsed",
            "maxSupportedTransactionVersion": 0,
            "filters": {
                "blockTime": {"gte": start_epoch, "lt": end_epoch},
                "status": "succeeded",
                "tokenTransfer": {"mint": mint},
            },
        }
        if token:
            options["paginationToken"] = token
        result = rpc.call("getTransactionsForAddress", [address, options]) or {}
        rows = result.get("data") or []
        next_token = result.get("paginationToken")
        if not isinstance(rows, list):
            raise RuntimeError("bundle history RPC data is not a list")
        if next_token and (next_token == token or next_token in seen_tokens):
            raise RuntimeError("bundle history pagination token repeated")
        yield rows
        if not next_token:
            return
        seen_tokens.add(str(next_token))
        token = str(next_token)


def mark_coverage(
    connection: sqlite3.Connection,
    mint: str,
    end_epoch: int,
    status: str,
    error: str | None = None,
) -> None:
    complete = int(status == "complete")
    connection.execute(
        """
        INSERT INTO bundle_state_coverage (
            mint,reconstruction_version,complete_through_epoch,
            owner_discovery_complete,transfer_history_complete,
            accounts_truncated,status,last_error
        ) VALUES (?,?,?,?,?,?,?,?)
        ON CONFLICT(mint) DO UPDATE SET
            reconstruction_version=excluded.reconstruction_version,
            complete_through_epoch=excluded.complete_through_epoch,
            owner_discovery_complete=excluded.owner_discovery_complete,
            transfer_history_complete=excluded.transfer_history_complete,
            accounts_truncated=excluded.accounts_truncated,
            status=excluded.status,last_error=excluded.last_error,
            updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
        """,
        (mint, BUNDLE_STATE_VERSION, end_epoch, complete, complete, 0, status, error),
    )


def reconstruct_mint(
    connection: sqlite3.Connection,
    rpc: RpcClient,
    mint: str,
    end_epoch: int,
) -> dict[str, int | str]:
    fingerprint = connection.execute(
        "SELECT creation_epoch FROM bundle_fingerprints WHERE mint=?", (mint,)
    ).fetchone()
    accounts = connection.execute(
        "SELECT owner,token_account FROM bundle_initial_accounts WHERE mint=?",
        (mint,),
    ).fetchall()
    if fingerprint is None or fingerprint["creation_epoch"] is None or not accounts:
        raise RuntimeError("static bundle fingerprint/accounts are incomplete")
    start_epoch = int(fingerprint["creation_epoch"])
    known_owners = {str(row["owner"]) for row in accounts}
    frontier = deque(sorted(known_owners | {str(row["token_account"]) for row in accounts}))
    seen_addresses: set[str] = set()
    seen_signatures: set[str] = set()
    balance_count = transfer_count = pages = 0
    # Rebuild one mint atomically from a clean event set. Mixing parser versions
    # or a changed owner frontier would be worse than refetching this bounded job.
    with connection:
        connection.execute("DELETE FROM bundle_balance_events WHERE mint=?", (mint,))
        connection.execute("DELETE FROM bundle_transfer_events WHERE mint=?", (mint,))
        connection.execute("DELETE FROM bundle_state_snapshots WHERE mint=?", (mint,))
        mark_coverage(connection, mint, start_epoch, "pending")
    try:
        while frontier:
            address = frontier.popleft()
            if address in seen_addresses:
                continue
            seen_addresses.add(address)
            for rows in fetch_address_history(rpc, address, mint, start_epoch, end_epoch):
                pages += 1
                for transaction in rows:
                    signature = transaction_signature(transaction)
                    if signature in seen_signatures:
                        continue
                    seen_signatures.add(signature)
                    parsed = parse_bundle_transaction(transaction, mint, known_owners)
                    for token_account in parsed.discovered_accounts:
                        if token_account not in seen_addresses:
                            frontier.append(token_account)
                    connection.executemany(
                        """INSERT OR REPLACE INTO bundle_balance_events
                           (mint,epoch,slot,transaction_index,signature,owner,
                            token_account,post_balance,source)
                           VALUES (?,?,?,?,?,?,?,?,?)""",
                        ((mint, *row, SOURCE) for row in parsed.balance_events),
                    )
                    connection.executemany(
                        """INSERT OR REPLACE INTO bundle_transfer_events
                           (mint,signature,event_ordinal,epoch,slot,transaction_index,
                            source_owner,destination_owner,tokens,source)
                           VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (
                            (mint, row[3], ordinal, row[0], row[1], row[2], row[4], row[5], row[6], SOURCE)
                            for ordinal, row in enumerate(parsed.outflows)
                        ),
                    )
                    balance_count += len(parsed.balance_events)
                    transfer_count += len(parsed.outflows)
                connection.commit()
        mark_coverage(connection, mint, end_epoch, "complete")
        connection.commit()
        return {
            "mint": mint, "status": "complete", "addresses": len(seen_addresses),
            "signatures": len(seen_signatures), "pages": pages,
            "balance_events": balance_count, "outflows": transfer_count,
            "rpc_credits": pages * RPC_CREDITS_PER_PAGE,
        }
    except Exception as error:
        connection.rollback()
        mark_coverage(connection, mint, start_epoch, "error", str(error)[:2000])
        connection.commit()
        raise


def main() -> int:
    args = parse_args()
    if (
        args.days <= 0
        or not 1 <= args.workers <= 32
        or args.horizon_seconds < 300
    ):
        raise SystemExit("invalid --days/--workers")
    windows = [day_window(value, args.timezone) for value in descending_dates(args.start_date, args.days)]
    lower = min(window.start_epoch for window in windows)
    upper = max(window.end_epoch_exclusive for window in windows)
    connection = connect(args.db)
    if args.candidate_manifest is not None:
        work = manifest_mints(
            connection,
            args.candidate_manifest,
            lower,
            upper,
            args.horizon_seconds,
            args.mint,
        )
    else:
        work = selected_mints(
            connection, lower, upper, args.mint, args.policy_version
        )
    if not args.execute:
        print(json.dumps({
            "execute": False, "mints": len(work),
            "warning": "RPC cost depends on identified owners and their token-account histories",
        }, indent=2))
        connection.close()
        return 0
    api_key = get_api_key()
    if not api_key:
        raise SystemExit("HELIUS_API_KEY (or a Helius RPC URL) is required")
    results = []
    failures = []
    connection.close()
    output_lock = threading.Lock()

    def worker(item: tuple[str, int]) -> dict[str, int | str]:
        mint, end_epoch = item
        worker_connection = connect(args.db)
        worker_connection.execute("PRAGMA busy_timeout=60000")
        try:
            return reconstruct_mint(
                worker_connection,
                RpcClient(api_key, args.timeout, args.retries),
                mint,
                end_epoch,
            )
        finally:
            worker_connection.close()

    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(worker, item): item[0] for item in work}
        for future in as_completed(futures):
            mint = futures[future]
            try:
                result = future.result()
                results.append(result)
                with output_lock:
                    print(json.dumps(result, separators=(",", ":")), flush=True)
            except Exception as error:
                failures.append({"mint": mint, "error": str(error)})
    print(json.dumps({
        "status": "complete" if not failures else "partial",
        "results": results, "failures": failures,
    }, indent=2))
    return 0 if not failures else 2


if __name__ == "__main__":
    raise SystemExit(main())
