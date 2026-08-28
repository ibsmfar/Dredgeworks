#!/usr/bin/env python3
"""SQLite persistence for causal bundle fingerprints and state reconstruction."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict

from bundle_state import (
    BundleBalanceEvent,
    BundleCoverage,
    BundleStateSnapshot,
    BundleTransferEvent,
    CausalBundleTracker,
    InitialBundleAccount,
)


def load_tracker(connection: sqlite3.Connection, mint: str) -> CausalBundleTracker:
    fingerprint = connection.execute(
        "SELECT total_supply FROM bundle_fingerprints WHERE mint=?", (mint,)
    ).fetchone()
    if fingerprint is None:
        raise KeyError(f"bundle fingerprint missing for {mint}")
    coverage_row = connection.execute(
        "SELECT * FROM bundle_state_coverage WHERE mint=?", (mint,)
    ).fetchone()
    if coverage_row is None:
        raise KeyError(f"bundle coverage missing for {mint}")

    accounts = tuple(
        InitialBundleAccount(row["owner"], row["token_account"], row["initial_tokens"])
        for row in connection.execute(
            "SELECT owner, token_account, initial_tokens "
            "FROM bundle_initial_accounts WHERE mint=? ORDER BY token_account",
            (mint,),
        )
    )
    balances = tuple(
        BundleBalanceEvent(
            row["epoch"], row["slot"], row["transaction_index"], row["signature"],
            row["owner"], row["token_account"], row["post_balance"],
        )
        for row in connection.execute(
            "SELECT epoch, slot, transaction_index, signature, owner, token_account, post_balance "
            "FROM bundle_balance_events WHERE mint=? "
            "ORDER BY epoch, slot, transaction_index, signature, token_account",
            (mint,),
        )
    )
    transfers = tuple(
        BundleTransferEvent(
            row["epoch"], row["slot"], row["transaction_index"], row["signature"],
            row["source_owner"], row["destination_owner"], row["tokens"],
        )
        for row in connection.execute(
            "SELECT epoch, slot, transaction_index, signature, source_owner, destination_owner, tokens "
            "FROM bundle_transfer_events WHERE mint=? "
            "ORDER BY epoch, slot, transaction_index, signature, event_ordinal",
            (mint,),
        )
    )
    coverage = BundleCoverage(
        complete_through_epoch=coverage_row["complete_through_epoch"],
        accounts_truncated=bool(coverage_row["accounts_truncated"]),
        owner_discovery_complete=bool(coverage_row["owner_discovery_complete"]),
        transfer_history_complete=(
            bool(coverage_row["transfer_history_complete"])
            and coverage_row["status"] == "complete"
        ),
    )
    return CausalBundleTracker(
        total_supply=fingerprint["total_supply"],
        initial_accounts=accounts,
        balance_events=balances,
        transfer_events=transfers,
        coverage=coverage,
    )


def save_snapshot(
    connection: sqlite3.Connection, mint: str, snapshot: BundleStateSnapshot
) -> None:
    values = asdict(snapshot)
    connection.execute(
        """
        INSERT INTO bundle_state_snapshots (
            mint, observation_epoch, reconstruction_version, available,
            known_owner_remaining_tokens, known_owner_remaining_supply_pct,
            known_owner_retention_pct, unattributed_outflow_tokens,
            unattributed_outflow_supply_pct, tracked_owner_count,
            tracked_account_count, seconds_since_last_bundle_event,
            coverage_complete_through_epoch
        ) VALUES (
            :mint, :observation_epoch, :reconstruction_version, :available,
            :known_owner_remaining_tokens, :known_owner_remaining_supply_pct,
            :known_owner_retention_pct, :unattributed_outflow_tokens,
            :unattributed_outflow_supply_pct, :tracked_owner_count,
            :tracked_account_count, :seconds_since_last_bundle_event,
            :coverage_complete_through_epoch
        )
        ON CONFLICT(mint, observation_epoch, reconstruction_version) DO UPDATE SET
            available=excluded.available,
            known_owner_remaining_tokens=excluded.known_owner_remaining_tokens,
            known_owner_remaining_supply_pct=excluded.known_owner_remaining_supply_pct,
            known_owner_retention_pct=excluded.known_owner_retention_pct,
            unattributed_outflow_tokens=excluded.unattributed_outflow_tokens,
            unattributed_outflow_supply_pct=excluded.unattributed_outflow_supply_pct,
            tracked_owner_count=excluded.tracked_owner_count,
            tracked_account_count=excluded.tracked_account_count,
            seconds_since_last_bundle_event=excluded.seconds_since_last_bundle_event,
            coverage_complete_through_epoch=excluded.coverage_complete_through_epoch
        """,
        {"mint": mint, **values, "available": int(snapshot.available)},
    )
