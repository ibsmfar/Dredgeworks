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
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn
