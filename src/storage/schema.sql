CREATE TABLE IF NOT EXISTS raw_transactions (
    signature          TEXT PRIMARY KEY,
    slot               INTEGER NOT NULL,
    transaction_index  INTEGER,
    observed_at_ms     INTEGER NOT NULL,
    commitment         TEXT NOT NULL DEFAULT 'confirmed',
    payload_zstd       BLOB NOT NULL,
    payload_encoding   TEXT NOT NULL DEFAULT 'zstd+json',
    payload_kind       TEXT NOT NULL DEFAULT 'full_transaction',
    capture_scope      TEXT NOT NULL DEFAULT 'all_pump'
);

CREATE INDEX IF NOT EXISTS raw_transactions_slot_idx
    ON raw_transactions (slot, transaction_index);

CREATE TABLE IF NOT EXISTS raw_transaction_targets (
    signature       TEXT NOT NULL,
    target_kind     TEXT NOT NULL,
    target_address  TEXT NOT NULL,
    PRIMARY KEY (signature, target_kind, target_address),
    FOREIGN KEY (signature) REFERENCES raw_transactions(signature)
);

CREATE INDEX IF NOT EXISTS raw_transaction_targets_address_idx
    ON raw_transaction_targets (target_kind, target_address);

CREATE TABLE IF NOT EXISTS launches (
    signature                 TEXT NOT NULL,
    log_index                 INTEGER NOT NULL,
    slot                      INTEGER NOT NULL,
    transaction_index         INTEGER,
    event_timestamp           INTEGER NOT NULL,
    mint                      TEXT NOT NULL,
    bonding_curve             TEXT NOT NULL,
    user                      TEXT NOT NULL,
    creator                   TEXT NOT NULL,
    name                      TEXT NOT NULL,
    symbol                    TEXT NOT NULL,
    uri                       TEXT NOT NULL,
    virtual_token_reserves    TEXT NOT NULL,
    virtual_sol_reserves      TEXT NOT NULL,
    virtual_quote_reserves    TEXT NOT NULL,
    real_token_reserves       TEXT NOT NULL,
    token_total_supply        TEXT NOT NULL,
    token_program             TEXT NOT NULL,
    quote_mint                TEXT NOT NULL,
    is_mayhem_mode            INTEGER NOT NULL,
    is_cashback_enabled       INTEGER NOT NULL,
    PRIMARY KEY (signature, log_index),
    FOREIGN KEY (signature) REFERENCES raw_transactions(signature)
);

CREATE UNIQUE INDEX IF NOT EXISTS launches_mint_idx ON launches (mint);
CREATE INDEX IF NOT EXISTS launches_time_idx ON launches (event_timestamp);

CREATE TABLE IF NOT EXISTS trades (
    signature                    TEXT NOT NULL,
    log_index                    INTEGER NOT NULL,
    slot                         INTEGER NOT NULL,
    transaction_index            INTEGER,
    event_timestamp              INTEGER NOT NULL,
    mint                         TEXT NOT NULL,
    user                         TEXT NOT NULL,
    creator                      TEXT NOT NULL,
    is_buy                       INTEGER NOT NULL,
    instruction_name             TEXT NOT NULL,
    sol_amount                   TEXT NOT NULL,
    quote_amount                 TEXT NOT NULL,
    token_amount                 TEXT NOT NULL,
    virtual_sol_reserves         TEXT NOT NULL,
    virtual_quote_reserves       TEXT NOT NULL,
    virtual_token_reserves       TEXT NOT NULL,
    real_sol_reserves            TEXT NOT NULL,
    real_quote_reserves          TEXT NOT NULL,
    real_token_reserves          TEXT NOT NULL,
    fee_recipient                TEXT NOT NULL,
    fee_basis_points             INTEGER NOT NULL,
    protocol_fee                 TEXT NOT NULL,
    creator_fee_basis_points     INTEGER NOT NULL,
    creator_fee                  TEXT NOT NULL,
    cashback_fee_basis_points    INTEGER NOT NULL,
    cashback                     TEXT NOT NULL,
    buyback_fee_basis_points     INTEGER NOT NULL,
    buyback_fee                  TEXT NOT NULL,
    quote_mint                   TEXT NOT NULL,
    mayhem_mode                  INTEGER NOT NULL,
    track_volume                 INTEGER NOT NULL,
    current_sol_volume           TEXT NOT NULL,
    total_unclaimed_tokens       TEXT NOT NULL,
    total_claimed_tokens         TEXT NOT NULL,
    last_update_timestamp        INTEGER NOT NULL,
    PRIMARY KEY (signature, log_index),
    FOREIGN KEY (signature) REFERENCES raw_transactions(signature)
);

CREATE INDEX IF NOT EXISTS trades_mint_time_idx
    ON trades (mint, event_timestamp, slot, transaction_index);
CREATE INDEX IF NOT EXISTS trades_user_time_idx
    ON trades (user, event_timestamp);

CREATE TABLE IF NOT EXISTS trade_fee_shares (
    signature          TEXT NOT NULL,
    log_index          INTEGER NOT NULL,
    shareholder        TEXT NOT NULL,
    share_basis_points INTEGER NOT NULL,
    PRIMARY KEY (signature, log_index, shareholder),
    FOREIGN KEY (signature, log_index) REFERENCES trades(signature, log_index)
);

CREATE TABLE IF NOT EXISTS completions (
    signature          TEXT NOT NULL,
    log_index          INTEGER NOT NULL,
    slot               INTEGER NOT NULL,
    transaction_index  INTEGER,
    event_timestamp    INTEGER NOT NULL,
    mint               TEXT NOT NULL,
    bonding_curve      TEXT NOT NULL,
    user               TEXT NOT NULL,
    quote_mint         TEXT NOT NULL,
    PRIMARY KEY (signature, log_index),
    FOREIGN KEY (signature) REFERENCES raw_transactions(signature)
);

CREATE INDEX IF NOT EXISTS completions_mint_idx ON completions (mint);

-- Compact, exact bonding-curve state. This replaces most of the expensive
-- per-mint transaction-log stream after the initial detailed window.
CREATE TABLE IF NOT EXISTS curve_snapshots (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    mint                     TEXT NOT NULL,
    bonding_curve            TEXT NOT NULL,
    slot                     INTEGER NOT NULL,
    observed_at_ms           INTEGER NOT NULL,
    commitment                TEXT NOT NULL DEFAULT 'confirmed',
    lamports                 TEXT NOT NULL,
    owner                    TEXT NOT NULL,
    account_data             BLOB NOT NULL,
    virtual_token_reserves   TEXT,
    virtual_quote_reserves   TEXT,
    real_token_reserves      TEXT,
    real_quote_reserves      TEXT,
    token_total_supply       TEXT,
    complete                 INTEGER,
    creator                  TEXT,
    is_mayhem_mode           INTEGER,
    is_cashback_coin         INTEGER,
    quote_mint               TEXT,
    UNIQUE (bonding_curve, slot, account_data)
);

CREATE INDEX IF NOT EXISTS curve_snapshots_mint_time_idx
    ON curve_snapshots (mint, observed_at_ms, slot);

CREATE TABLE IF NOT EXISTS migrations (
    signature           TEXT NOT NULL,
    log_index           INTEGER NOT NULL,
    slot                INTEGER NOT NULL,
    transaction_index   INTEGER,
    event_timestamp     INTEGER NOT NULL,
    mint                TEXT NOT NULL,
    bonding_curve       TEXT NOT NULL,
    pool                TEXT NOT NULL,
    user                TEXT NOT NULL,
    mint_amount         TEXT NOT NULL,
    sol_amount          TEXT NOT NULL,
    pool_migration_fee  TEXT NOT NULL,
    quote_mint          TEXT NOT NULL,
    PRIMARY KEY (signature, log_index),
    FOREIGN KEY (signature) REFERENCES raw_transactions(signature)
);

CREATE INDEX IF NOT EXISTS migrations_mint_idx ON migrations (mint);

CREATE TABLE IF NOT EXISTS decode_warnings (
    signature   TEXT NOT NULL,
    log_index   INTEGER NOT NULL,
    reason      TEXT NOT NULL,
    PRIMARY KEY (signature, log_index, reason),
    FOREIGN KEY (signature) REFERENCES raw_transactions(signature)
);
