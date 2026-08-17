CREATE TABLE IF NOT EXISTS watched_wallets (
    address        TEXT PRIMARY KEY,
    added_at_ms    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_transactions (
    signature          TEXT PRIMARY KEY,
    slot               INTEGER NOT NULL,
    transaction_index  INTEGER,
    observed_at_ms     INTEGER NOT NULL,
    commitment         TEXT NOT NULL DEFAULT 'confirmed',
    fee_lamports       INTEGER,
    compute_units      INTEGER,
    matched_wallets    INTEGER NOT NULL,
    payload_zstd       BLOB NOT NULL,
    payload_encoding   TEXT NOT NULL DEFAULT 'zstd+json'
);

CREATE INDEX IF NOT EXISTS watcher_raw_slot_idx
    ON raw_transactions (slot, transaction_index);

CREATE TABLE IF NOT EXISTS wallet_transactions (
    signature          TEXT NOT NULL,
    wallet             TEXT NOT NULL,
    slot               INTEGER NOT NULL,
    transaction_index  INTEGER,
    observed_at_ms     INTEGER NOT NULL,
    is_fee_payer       INTEGER NOT NULL,
    sol_delta_lamports TEXT NOT NULL,
    wrapped_sol_delta_lamports TEXT NOT NULL DEFAULT '0',
    net_quote_flow_lamports    TEXT NOT NULL DEFAULT '0',
    token_change_count INTEGER NOT NULL,
    PRIMARY KEY (signature, wallet),
    FOREIGN KEY (signature) REFERENCES raw_transactions(signature),
    FOREIGN KEY (wallet) REFERENCES watched_wallets(address)
);

CREATE INDEX IF NOT EXISTS watcher_wallet_time_idx
    ON wallet_transactions (wallet, observed_at_ms);

CREATE TABLE IF NOT EXISTS token_balance_changes (
    signature       TEXT NOT NULL,
    wallet          TEXT NOT NULL,
    mint            TEXT NOT NULL,
    decimals        INTEGER NOT NULL,
    pre_amount_raw  TEXT NOT NULL,
    post_amount_raw TEXT NOT NULL,
    delta_raw       TEXT NOT NULL,
    PRIMARY KEY (signature, wallet, mint),
    FOREIGN KEY (signature, wallet) REFERENCES wallet_transactions(signature, wallet)
);

CREATE INDEX IF NOT EXISTS watcher_token_wallet_idx
    ON token_balance_changes (wallet, mint, signature);

CREATE TABLE IF NOT EXISTS transaction_programs (
    signature   TEXT NOT NULL,
    program_id  TEXT NOT NULL,
    PRIMARY KEY (signature, program_id),
    FOREIGN KEY (signature) REFERENCES raw_transactions(signature)
);

CREATE TABLE IF NOT EXISTS pnl_events (
    signature              TEXT NOT NULL,
    wallet                 TEXT NOT NULL,
    mint                   TEXT NOT NULL,
    action                 TEXT NOT NULL,
    token_delta_raw        TEXT NOT NULL,
    net_sol_flow_lamports  TEXT NOT NULL,
    net_quote_flow_lamports TEXT NOT NULL DEFAULT '0',
    realized_pnl_lamports  TEXT,
    basis_known            INTEGER NOT NULL,
    inference_reason       TEXT NOT NULL,
    PRIMARY KEY (signature, wallet, mint),
    FOREIGN KEY (signature, wallet) REFERENCES wallet_transactions(signature, wallet)
);

CREATE INDEX IF NOT EXISTS watcher_pnl_wallet_idx
    ON pnl_events (wallet, mint, signature);

CREATE TABLE IF NOT EXISTS positions (
    wallet                       TEXT NOT NULL,
    mint                         TEXT NOT NULL,
    quantity_raw                  TEXT NOT NULL,
    remaining_cost_lamports       TEXT NOT NULL,
    cumulative_realized_lamports  TEXT NOT NULL,
    basis_known                   INTEGER NOT NULL,
    updated_at_ms                 INTEGER NOT NULL,
    PRIMARY KEY (wallet, mint),
    FOREIGN KEY (wallet) REFERENCES watched_wallets(address)
);
