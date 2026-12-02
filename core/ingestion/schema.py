"""SQLite schema and migrations for the research corpus."""

from __future__ import annotations

import sqlite3
from pathlib import Path


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS graduated_mints (
    mint                TEXT PRIMARY KEY,
    pool                TEXT NOT NULL,
    bonding_curve       TEXT,
    quote_mint          TEXT,
    migrated_at_utc     TEXT NOT NULL,
    migrated_epoch      INTEGER NOT NULL,
    migrated_slot       INTEGER,
    migration_events    INTEGER NOT NULL DEFAULT 1,
    source              TEXT NOT NULL,
    source_db           TEXT,
    first_seen_at_utc   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX IF NOT EXISTS graduated_mints_migrated_epoch_idx
    ON graduated_mints (migrated_epoch);

CREATE INDEX IF NOT EXISTS graduated_mints_pool_idx
    ON graduated_mints (pool);

CREATE TABLE IF NOT EXISTS peak_mcap_screens (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    mint                TEXT NOT NULL,
    pool                TEXT NOT NULL,
    screened_at_utc     TEXT NOT NULL,
    since_epoch         INTEGER NOT NULL,
    until_epoch         INTEGER NOT NULL,
    source              TEXT NOT NULL,
    peak_mcap_usd       REAL,
    peak_price_usd      REAL,
    peak_epoch          INTEGER,
    peak_time_utc       TEXT,
    qualifies_150k      INTEGER NOT NULL,
    min_peak_mcap_usd   REAL NOT NULL,
    ohlcv_rows          INTEGER NOT NULL DEFAULT 0,
    supply              REAL NOT NULL,
    supply_source       TEXT NOT NULL,
    current_mcap_usd    REAL,
    current_fdv_usd     REAL,
    current_price_usd   REAL,
    error               TEXT,
    raw_summary_json    TEXT,
    FOREIGN KEY (mint) REFERENCES graduated_mints(mint)
);

CREATE INDEX IF NOT EXISTS peak_mcap_screens_mint_idx
    ON peak_mcap_screens (mint);

CREATE INDEX IF NOT EXISTS peak_mcap_screens_qualifies_idx
    ON peak_mcap_screens (qualifies_150k, peak_mcap_usd);

CREATE TABLE IF NOT EXISTS daily_backfills (
    local_date              TEXT NOT NULL,
    timezone_name           TEXT NOT NULL,
    start_epoch             INTEGER NOT NULL,
    end_epoch_exclusive     INTEGER NOT NULL,
    migration_status        TEXT NOT NULL DEFAULT 'pending',
    migration_cursor        TEXT,
    migration_pages         INTEGER NOT NULL DEFAULT 0,
    migration_rpc_credits   INTEGER NOT NULL DEFAULT 0,
    migrations_found        INTEGER NOT NULL DEFAULT 0,
    activity_status         TEXT NOT NULL DEFAULT 'pending',
    activity_pools_complete INTEGER NOT NULL DEFAULT 0,
    activity_pages          INTEGER NOT NULL DEFAULT 0,
    activity_rpc_credits    INTEGER NOT NULL DEFAULT 0,
    last_error              TEXT,
    started_at_utc          TEXT,
    completed_at_utc        TEXT,
    updated_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    PRIMARY KEY (local_date, timezone_name)
);

CREATE TABLE IF NOT EXISTS pool_activity_scans (
    mint                    TEXT PRIMARY KEY,
    pool                    TEXT NOT NULL,
    migrated_epoch          INTEGER NOT NULL,
    scan_upper_epoch        INTEGER NOT NULL,
    before_signature        TEXT,
    oldest_block_time       INTEGER,
    newest_block_time       INTEGER,
    pages                   INTEGER NOT NULL DEFAULT 0,
    signatures_seen         INTEGER NOT NULL DEFAULT 0,
    rpc_credits             INTEGER NOT NULL DEFAULT 0,
    status                  TEXT NOT NULL DEFAULT 'pending',
    last_error              TEXT,
    started_at_utc          TEXT,
    completed_at_utc        TEXT,
    updated_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    FOREIGN KEY (mint) REFERENCES graduated_mints(mint)
);

CREATE INDEX IF NOT EXISTS pool_activity_scans_status_idx
    ON pool_activity_scans (status);

CREATE TABLE IF NOT EXISTS pool_activity_buckets (
    mint                    TEXT NOT NULL,
    pool                    TEXT NOT NULL,
    bucket_seconds          INTEGER NOT NULL,
    bucket_start_epoch      INTEGER NOT NULL,
    transaction_count       INTEGER NOT NULL DEFAULT 0,
    successful_count        INTEGER NOT NULL DEFAULT 0,
    failed_count            INTEGER NOT NULL DEFAULT 0,
    min_slot                INTEGER,
    max_slot                INTEGER,
    PRIMARY KEY (mint, bucket_seconds, bucket_start_epoch),
    FOREIGN KEY (mint) REFERENCES graduated_mints(mint)
);

CREATE INDEX IF NOT EXISTS pool_activity_buckets_time_idx
    ON pool_activity_buckets (bucket_start_epoch);

CREATE TABLE IF NOT EXISTS activity_campaigns (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    mint                    TEXT NOT NULL,
    pool                    TEXT NOT NULL,
    algorithm_version       TEXT NOT NULL,
    campaign_ordinal        INTEGER NOT NULL,
    start_epoch             INTEGER NOT NULL,
    end_epoch               INTEGER NOT NULL,
    peak_epoch              INTEGER NOT NULL,
    transaction_count       INTEGER NOT NULL,
    successful_count        INTEGER NOT NULL,
    failed_count            INTEGER NOT NULL,
    active_buckets          INTEGER NOT NULL,
    span_seconds            INTEGER NOT NULL,
    peak_bucket_transactions INTEGER NOT NULL,
    mean_active_bucket_transactions REAL NOT NULL,
    preceding_gap_seconds   INTEGER,
    split_reason            TEXT NOT NULL,
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE (mint, algorithm_version, campaign_ordinal),
    FOREIGN KEY (mint) REFERENCES graduated_mints(mint)
);

CREATE INDEX IF NOT EXISTS activity_campaigns_mint_time_idx
    ON activity_campaigns (mint, start_epoch);

CREATE INDEX IF NOT EXISTS activity_campaigns_peak_idx
    ON activity_campaigns (peak_bucket_transactions, transaction_count);

CREATE TABLE IF NOT EXISTS enrichment_windows (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_version          TEXT NOT NULL,
    mint                    TEXT NOT NULL,
    pool                    TEXT NOT NULL,
    campaign_ordinal        INTEGER,
    trigger_epoch           INTEGER NOT NULL,
    start_epoch             INTEGER NOT NULL,
    end_epoch_exclusive     INTEGER NOT NULL,
    decision_eligible_epoch INTEGER NOT NULL,
    selection_reason        TEXT NOT NULL,
    estimated_transactions  INTEGER NOT NULL,
    max_transactions        INTEGER NOT NULL,
    priority                INTEGER NOT NULL DEFAULT 0,
    status                  TEXT NOT NULL DEFAULT 'planned',
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE (policy_version, mint, trigger_epoch),
    CHECK (start_epoch < end_epoch_exclusive),
    CHECK (decision_eligible_epoch >= start_epoch),
    CHECK (decision_eligible_epoch < end_epoch_exclusive),
    CHECK (max_transactions > 0),
    FOREIGN KEY (mint) REFERENCES graduated_mints(mint)
);

CREATE INDEX IF NOT EXISTS enrichment_windows_status_idx
    ON enrichment_windows (policy_version, status, priority DESC, trigger_epoch);

CREATE INDEX IF NOT EXISTS enrichment_windows_mint_time_idx
    ON enrichment_windows (mint, start_epoch, end_epoch_exclusive);

CREATE TABLE IF NOT EXISTS bundle_fingerprints (
    mint                    TEXT PRIMARY KEY,
    fingerprint_version     TEXT NOT NULL,
    creation_signature      TEXT NOT NULL,
    creation_slot           INTEGER NOT NULL,
    creation_epoch          INTEGER,
    total_supply            REAL NOT NULL,
    initial_bundled_tokens  REAL NOT NULL,
    initial_bundled_supply_pct REAL NOT NULL,
    initial_largest_cluster_pct REAL NOT NULL,
    initial_cluster_wallet_count INTEGER NOT NULL,
    confidence              REAL NOT NULL,
    bundle_sequence_complete INTEGER NOT NULL,
    accounts_truncated      INTEGER NOT NULL,
    raw_summary_json        TEXT,
    fingerprinted_at_utc    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    CHECK (total_supply > 0),
    CHECK (initial_bundled_tokens >= 0),
    CHECK (initial_bundled_supply_pct BETWEEN 0 AND 100),
    CHECK (initial_largest_cluster_pct BETWEEN 0 AND 100),
    CHECK (initial_cluster_wallet_count >= 0),
    CHECK (confidence BETWEEN 0 AND 1),
    CHECK (bundle_sequence_complete IN (0, 1)),
    CHECK (accounts_truncated IN (0, 1)),
    FOREIGN KEY (mint) REFERENCES graduated_mints(mint)
);

CREATE TABLE IF NOT EXISTS bundle_initial_accounts (
    mint                    TEXT NOT NULL,
    owner                   TEXT NOT NULL,
    token_account           TEXT NOT NULL,
    initial_tokens          REAL NOT NULL,
    initial_supply_pct      REAL NOT NULL,
    cohort                  TEXT NOT NULL,
    PRIMARY KEY (mint, token_account),
    CHECK (initial_tokens >= 0),
    CHECK (initial_supply_pct BETWEEN 0 AND 100),
    CHECK (cohort IN ('creation', 'same_slot_bundle', 'early_cohort')),
    FOREIGN KEY (mint) REFERENCES bundle_fingerprints(mint)
);

CREATE INDEX IF NOT EXISTS bundle_initial_accounts_owner_idx
    ON bundle_initial_accounts (mint, owner);

CREATE TABLE IF NOT EXISTS bundle_balance_events (
    mint                    TEXT NOT NULL,
    epoch                   INTEGER NOT NULL,
    slot                    INTEGER NOT NULL,
    transaction_index       INTEGER NOT NULL DEFAULT -1,
    signature               TEXT NOT NULL,
    owner                   TEXT NOT NULL,
    token_account           TEXT NOT NULL,
    post_balance            REAL NOT NULL,
    source                  TEXT NOT NULL,
    PRIMARY KEY (mint, signature, token_account),
    CHECK (epoch > 0),
    CHECK (slot >= 0),
    CHECK (transaction_index >= -1),
    CHECK (post_balance >= 0),
    FOREIGN KEY (mint) REFERENCES bundle_fingerprints(mint)
);

CREATE INDEX IF NOT EXISTS bundle_balance_events_causal_idx
    ON bundle_balance_events (mint, epoch, slot, transaction_index, signature);

CREATE TABLE IF NOT EXISTS bundle_transfer_events (
    mint                    TEXT NOT NULL,
    signature               TEXT NOT NULL,
    event_ordinal           INTEGER NOT NULL,
    epoch                   INTEGER NOT NULL,
    slot                    INTEGER NOT NULL,
    transaction_index       INTEGER NOT NULL DEFAULT -1,
    source_owner            TEXT NOT NULL,
    destination_owner       TEXT,
    tokens                  REAL NOT NULL,
    source                  TEXT NOT NULL,
    PRIMARY KEY (mint, signature, event_ordinal),
    CHECK (event_ordinal >= 0),
    CHECK (epoch > 0),
    CHECK (slot >= 0),
    CHECK (transaction_index >= -1),
    CHECK (tokens >= 0),
    FOREIGN KEY (mint) REFERENCES bundle_fingerprints(mint)
);

CREATE INDEX IF NOT EXISTS bundle_transfer_events_causal_idx
    ON bundle_transfer_events (mint, epoch, slot, transaction_index, signature);

CREATE TABLE IF NOT EXISTS bundle_state_coverage (
    mint                    TEXT PRIMARY KEY,
    reconstruction_version TEXT NOT NULL,
    complete_through_epoch  INTEGER NOT NULL,
    owner_discovery_complete INTEGER NOT NULL,
    transfer_history_complete INTEGER NOT NULL,
    accounts_truncated      INTEGER NOT NULL,
    status                  TEXT NOT NULL,
    last_error              TEXT,
    updated_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    CHECK (complete_through_epoch > 0),
    CHECK (owner_discovery_complete IN (0, 1)),
    CHECK (transfer_history_complete IN (0, 1)),
    CHECK (accounts_truncated IN (0, 1)),
    CHECK (status IN ('pending', 'complete', 'partial', 'error')),
    FOREIGN KEY (mint) REFERENCES bundle_fingerprints(mint)
);

CREATE TABLE IF NOT EXISTS bundle_state_snapshots (
    mint                    TEXT NOT NULL,
    observation_epoch       INTEGER NOT NULL,
    reconstruction_version TEXT NOT NULL,
    available               INTEGER NOT NULL,
    known_owner_remaining_tokens REAL,
    known_owner_remaining_supply_pct REAL,
    known_owner_retention_pct REAL,
    unattributed_outflow_tokens REAL,
    unattributed_outflow_supply_pct REAL,
    tracked_owner_count     INTEGER NOT NULL,
    tracked_account_count   INTEGER NOT NULL,
    seconds_since_last_bundle_event INTEGER,
    coverage_complete_through_epoch INTEGER NOT NULL,
    PRIMARY KEY (mint, observation_epoch, reconstruction_version),
    CHECK (available IN (0, 1)),
    CHECK (observation_epoch > 0),
    CHECK (tracked_owner_count >= 0),
    CHECK (tracked_account_count >= 0),
    FOREIGN KEY (mint) REFERENCES bundle_fingerprints(mint)
);

CREATE TABLE IF NOT EXISTS enrichment_window_scans (
    window_id               INTEGER PRIMARY KEY,
    pagination_token        TEXT,
    pages                   INTEGER NOT NULL DEFAULT 0,
    transactions_fetched    INTEGER NOT NULL DEFAULT 0,
    decoded_swaps           INTEGER NOT NULL DEFAULT 0,
    rpc_credits             INTEGER NOT NULL DEFAULT 0,
    status                  TEXT NOT NULL DEFAULT 'pending',
    last_error              TEXT,
    started_at_utc          TEXT,
    completed_at_utc        TEXT,
    updated_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    FOREIGN KEY (window_id) REFERENCES enrichment_windows(id)
);

CREATE TABLE IF NOT EXISTS enrichment_window_pages (
    window_id               INTEGER NOT NULL,
    page_ordinal            INTEGER NOT NULL,
    request_token           TEXT,
    response_token          TEXT,
    transactions_received   INTEGER NOT NULL,
    first_block_time        INTEGER,
    last_block_time         INTEGER,
    rpc_credits             INTEGER NOT NULL,
    fetched_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    PRIMARY KEY (window_id, page_ordinal),
    FOREIGN KEY (window_id) REFERENCES enrichment_windows(id),
    CHECK (transactions_received >= 0),
    CHECK (rpc_credits >= 0)
);

CREATE TABLE IF NOT EXISTS exact_transactions (
    signature               TEXT PRIMARY KEY,
    mint                    TEXT NOT NULL,
    pool                    TEXT NOT NULL,
    block_time              INTEGER NOT NULL,
    slot                    INTEGER NOT NULL,
    transaction_index       INTEGER NOT NULL DEFAULT -1,
    succeeded               INTEGER NOT NULL,
    raw_codec               TEXT NOT NULL,
    raw_bytes               INTEGER NOT NULL,
    compressed_bytes        INTEGER NOT NULL,
    raw_blob                BLOB NOT NULL,
    fetched_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    FOREIGN KEY (mint) REFERENCES graduated_mints(mint)
);

CREATE INDEX IF NOT EXISTS exact_transactions_mint_time_idx
    ON exact_transactions (mint, block_time, slot, transaction_index);

CREATE TABLE IF NOT EXISTS enrichment_window_transactions (
    window_id               INTEGER NOT NULL,
    signature               TEXT NOT NULL,
    PRIMARY KEY (window_id, signature),
    FOREIGN KEY (window_id) REFERENCES enrichment_windows(id),
    FOREIGN KEY (signature) REFERENCES exact_transactions(signature)
);

CREATE TABLE IF NOT EXISTS exact_transaction_decode_audits (
    signature               TEXT NOT NULL,
    mint                    TEXT NOT NULL,
    decoder_version         TEXT NOT NULL,
    status                  TEXT NOT NULL,
    reason                  TEXT NOT NULL,
    decoded_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    PRIMARY KEY (signature, mint, decoder_version),
    CHECK (status IN ('decoded_swap', 'not_swap', 'unsupported')),
    FOREIGN KEY (signature) REFERENCES exact_transactions(signature),
    FOREIGN KEY (mint) REFERENCES graduated_mints(mint)
);

CREATE TABLE IF NOT EXISTS exact_swaps (
    signature               TEXT NOT NULL,
    mint                    TEXT NOT NULL,
    pool                    TEXT NOT NULL,
    block_time              INTEGER NOT NULL,
    slot                    INTEGER NOT NULL,
    side                    TEXT NOT NULL,
    token_amount            REAL NOT NULL,
    quote_mint              TEXT NOT NULL,
    quote_amount            REAL NOT NULL,
    execution_price_quote   REAL NOT NULL,
    pool_price_quote        REAL,
    trader                  TEXT,
    decoder_version         TEXT NOT NULL,
    PRIMARY KEY (signature, mint, decoder_version),
    CHECK (side IN ('buy', 'sell')),
    FOREIGN KEY (signature) REFERENCES exact_transactions(signature),
    FOREIGN KEY (mint) REFERENCES graduated_mints(mint)
);

CREATE INDEX IF NOT EXISTS exact_swaps_mint_time_idx
    ON exact_swaps (mint, block_time, slot);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    columns = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(exact_transactions)")
    }
    if "transaction_index" not in columns:
        conn.execute(
            "ALTER TABLE exact_transactions "
            "ADD COLUMN transaction_index INTEGER NOT NULL DEFAULT -1"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS exact_transactions_causal_order_idx "
        "ON exact_transactions (mint, block_time, slot, transaction_index)"
    )
    conn.commit()
    return conn
