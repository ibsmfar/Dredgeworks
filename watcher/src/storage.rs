use std::{
    fs,
    net::{SocketAddr, UdpSocket},
    path::PathBuf,
};

use anyhow::{Context, Result};
use rusqlite::{Connection, OptionalExtension, Transaction, params};
use tokio::{sync::mpsc, task::JoinHandle};
use tracing::info;

use crate::model::{ObservedTransaction, WRAPPED_SOL_MINT, WalletTransaction};

const SCHEMA: &str = include_str!("../schema.sql");

#[derive(Default)]
pub struct WriterStats {
    pub received: u64,
    pub inserted: u64,
    pub duplicates: u64,
    pub wallet_matches: u64,
    pub known_pnl_events: u64,
}

pub fn spawn_writer(
    path: PathBuf,
    wallets: Vec<String>,
    commitment: String,
    paper_wake_addr: Option<SocketAddr>,
    mut receiver: mpsc::Receiver<ObservedTransaction>,
) -> JoinHandle<Result<WriterStats>> {
    tokio::task::spawn_blocking(move || {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)
                .with_context(|| format!("could not create {}", parent.display()))?;
        }
        let mut connection = Connection::open(&path)
            .with_context(|| format!("could not open {}", path.display()))?;
        connection.pragma_update(None, "journal_mode", "WAL")?;
        connection.pragma_update(None, "synchronous", "NORMAL")?;
        connection.pragma_update(None, "busy_timeout", 5_000)?;
        connection.pragma_update(None, "foreign_keys", "ON")?;
        connection.execute_batch(SCHEMA)?;
        ensure_compatibility_columns(&connection)?;
        let paper_waker = paper_wake_addr
            .map(|address| {
                let bind_address = if address.is_ipv4() {
                    "127.0.0.1:0"
                } else {
                    "[::1]:0"
                };
                UdpSocket::bind(bind_address).map(|socket| (socket, address))
            })
            .transpose()
            .context("could not create paper wake socket")?;
        let now = chrono::Utc::now().timestamp_millis();
        for wallet in wallets {
            connection.execute(
                "INSERT OR IGNORE INTO watched_wallets (address, added_at_ms) VALUES (?1, ?2)",
                params![wallet, now],
            )?;
        }

        let mut stats = WriterStats::default();
        while let Some(observation) = receiver.blocking_recv() {
            stats.received += 1;
            let sql = connection.transaction()?;
            if store_observation(&sql, &observation, &commitment, &mut stats)? {
                stats.inserted += 1;
            } else {
                stats.duplicates += 1;
            }
            sql.commit()?;
            if let Some((socket, address)) = &paper_waker {
                let _ = socket.send_to(b"watcher", address);
            }
        }
        Ok(stats)
    })
}

fn store_observation(
    sql: &Transaction<'_>,
    observation: &ObservedTransaction,
    commitment: &str,
    stats: &mut WriterStats,
) -> Result<bool> {
    let compressed = zstd::stream::encode_all(observation.raw_json.as_slice(), 3)
        .context("could not compress wallet transaction")?;
    let inserted = sql.execute(
        "INSERT OR IGNORE INTO raw_transactions
         (signature, slot, transaction_index, observed_at_ms, fee_lamports,
          compute_units, matched_wallets, payload_zstd, commitment)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
        params![
            observation.signature,
            observation.slot as i64,
            observation.transaction_index.map(|value| value as i64),
            observation.observed_at_ms,
            observation.fee_lamports.map(|value| value as i64),
            observation.compute_units.map(|value| value as i64),
            observation.wallets.len() as i64,
            compressed,
            commitment,
        ],
    )?;
    if inserted == 0 {
        return Ok(false);
    }

    for program in &observation.programs {
        sql.execute(
            "INSERT OR IGNORE INTO transaction_programs (signature, program_id)
             VALUES (?1, ?2)",
            params![observation.signature, program],
        )?;
    }

    for wallet in &observation.wallets {
        stats.wallet_matches += 1;
        sql.execute(
            "INSERT INTO wallet_transactions
             (signature, wallet, slot, transaction_index, observed_at_ms, is_fee_payer,
              sol_delta_lamports, wrapped_sol_delta_lamports, net_quote_flow_lamports,
              token_change_count)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
            params![
                observation.signature,
                wallet.wallet,
                observation.slot as i64,
                observation.transaction_index.map(|value| value as i64),
                observation.observed_at_ms,
                i64::from(wallet.is_fee_payer),
                wallet.sol_delta_lamports.to_string(),
                wallet.wrapped_sol_delta_lamports().to_string(),
                wallet.net_quote_flow_lamports().to_string(),
                wallet.token_changes.len() as i64,
            ],
        )?;
        for token in &wallet.token_changes {
            sql.execute(
                "INSERT INTO token_balance_changes
                 (signature, wallet, mint, decimals, pre_amount_raw, post_amount_raw, delta_raw)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
                params![
                    observation.signature,
                    wallet.wallet,
                    token.mint,
                    i64::from(token.decimals),
                    token.pre_amount_raw.to_string(),
                    token.post_amount_raw.to_string(),
                    token.delta_raw().to_string(),
                ],
            )?;
        }
        if let Some(pnl) = infer_pnl(sql, observation, wallet)? {
            stats.known_pnl_events += u64::from(pnl.basis_known);
            info!(
                wallet = %wallet.wallet,
                signature = %observation.signature,
                slot = observation.slot,
                mint = %pnl.mint,
                action = pnl.action,
                net_sol_flow_lamports = %wallet.sol_delta_lamports,
                net_quote_flow_lamports = %wallet.net_quote_flow_lamports(),
                realized_pnl_lamports = ?pnl.realized_pnl,
                basis_known = pnl.basis_known,
                "watched wallet trade"
            );
        } else {
            info!(
                wallet = %wallet.wallet,
                signature = %observation.signature,
                slot = observation.slot,
                sol_delta_lamports = %wallet.sol_delta_lamports,
                token_changes = wallet.token_changes.len(),
                "watched wallet transaction"
            );
        }
    }
    Ok(true)
}

struct PnlInference {
    mint: String,
    action: &'static str,
    realized_pnl: Option<i128>,
    basis_known: bool,
}

#[derive(Default)]
struct Position {
    quantity: i128,
    remaining_cost: i128,
    cumulative_realized: i128,
    basis_known: bool,
}

fn infer_pnl(
    sql: &Transaction<'_>,
    observation: &ObservedTransaction,
    wallet: &WalletTransaction,
) -> Result<Option<PnlInference>> {
    let non_native = wallet
        .token_changes
        .iter()
        .filter(|token| token.mint != WRAPPED_SOL_MINT && token.delta_raw() != 0)
        .collect::<Vec<_>>();
    if non_native.len() != 1 {
        return Ok(None);
    }
    let token = non_native[0];
    let delta = token.delta_raw();
    let quote_flow = wallet.net_quote_flow_lamports();
    let (action, cash_flow_is_trade) = if delta > 0 {
        ("buy", quote_flow < 0)
    } else {
        ("sell", quote_flow > 0)
    };
    if !cash_flow_is_trade {
        return Ok(None);
    }

    let existing = load_position(sql, &wallet.wallet, &token.mint)?;
    let mut position = existing.unwrap_or_else(|| Position {
        quantity: token.pre_amount_raw,
        basis_known: token.pre_amount_raw == 0,
        ..Position::default()
    });
    if position.quantity != token.pre_amount_raw {
        position.quantity = token.pre_amount_raw;
        position.remaining_cost = 0;
        position.basis_known = token.pre_amount_raw == 0;
    }

    let mut realized = None;
    if action == "buy" {
        if position.basis_known {
            position.remaining_cost += -quote_flow;
        }
    } else if position.basis_known && position.quantity > 0 {
        let sold = -delta;
        if sold <= position.quantity {
            let allocated_cost = position.remaining_cost * sold / position.quantity;
            let event_pnl = quote_flow - allocated_cost;
            position.remaining_cost -= allocated_cost;
            position.cumulative_realized += event_pnl;
            realized = Some(event_pnl);
        } else {
            position.basis_known = false;
            position.remaining_cost = 0;
        }
    }
    position.quantity = token.post_amount_raw;
    if position.quantity == 0 {
        position.remaining_cost = 0;
        // Once unknown historical inventory is fully gone, the next fresh buy can
        // establish a complete session cost basis.
        position.basis_known = true;
    }

    sql.execute(
        "INSERT INTO positions
         (wallet, mint, quantity_raw, remaining_cost_lamports,
          cumulative_realized_lamports, basis_known, updated_at_ms)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)
         ON CONFLICT(wallet, mint) DO UPDATE SET
           quantity_raw=excluded.quantity_raw,
           remaining_cost_lamports=excluded.remaining_cost_lamports,
           cumulative_realized_lamports=excluded.cumulative_realized_lamports,
           basis_known=excluded.basis_known,
           updated_at_ms=excluded.updated_at_ms",
        params![
            wallet.wallet,
            token.mint,
            position.quantity.to_string(),
            position.remaining_cost.to_string(),
            position.cumulative_realized.to_string(),
            i64::from(position.basis_known),
            observation.observed_at_ms,
        ],
    )?;
    let event_basis_known = if action == "sell" {
        realized.is_some()
    } else {
        position.basis_known
    };
    sql.execute(
        "INSERT INTO pnl_events
         (signature, wallet, mint, action, token_delta_raw, net_sol_flow_lamports,
          net_quote_flow_lamports, realized_pnl_lamports, basis_known, inference_reason)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
        params![
            observation.signature,
            wallet.wallet,
            token.mint,
            action,
            delta.to_string(),
            wallet.sol_delta_lamports.to_string(),
            quote_flow.to_string(),
            realized.map(|value| value.to_string()),
            i64::from(event_basis_known),
            "one non-native token changed opposite net native-plus-wrapped SOL",
        ],
    )?;

    Ok(Some(PnlInference {
        mint: token.mint.clone(),
        action,
        realized_pnl: realized,
        basis_known: event_basis_known,
    }))
}

fn ensure_compatibility_columns(connection: &Connection) -> Result<()> {
    ensure_column(
        connection,
        "raw_transactions",
        "commitment",
        "TEXT NOT NULL DEFAULT 'confirmed'",
    )?;
    ensure_column(
        connection,
        "wallet_transactions",
        "wrapped_sol_delta_lamports",
        "TEXT NOT NULL DEFAULT '0'",
    )?;
    ensure_column(
        connection,
        "wallet_transactions",
        "net_quote_flow_lamports",
        "TEXT NOT NULL DEFAULT '0'",
    )?;
    ensure_column(
        connection,
        "pnl_events",
        "net_quote_flow_lamports",
        "TEXT NOT NULL DEFAULT '0'",
    )?;
    Ok(())
}

fn ensure_column(
    connection: &Connection,
    table: &str,
    column: &str,
    definition: &str,
) -> Result<()> {
    let mut statement = connection.prepare(&format!("PRAGMA table_info({table})"))?;
    let exists = statement
        .query_map([], |row| row.get::<_, String>(1))?
        .filter_map(Result::ok)
        .any(|name| name == column);
    if !exists {
        connection.execute_batch(&format!(
            "ALTER TABLE {table} ADD COLUMN {column} {definition}"
        ))?;
    }
    Ok(())
}

fn load_position(sql: &Transaction<'_>, wallet: &str, mint: &str) -> Result<Option<Position>> {
    sql.query_row(
        "SELECT quantity_raw, remaining_cost_lamports,
                cumulative_realized_lamports, basis_known
         FROM positions WHERE wallet=?1 AND mint=?2",
        params![wallet, mint],
        |row| {
            let quantity: String = row.get(0)?;
            let remaining: String = row.get(1)?;
            let realized: String = row.get(2)?;
            Ok((quantity, remaining, realized, row.get::<_, i64>(3)? != 0))
        },
    )
    .optional()?
    .map(|(quantity, remaining, realized, basis_known)| {
        Ok(Position {
            quantity: quantity.parse()?,
            remaining_cost: remaining.parse()?,
            cumulative_realized: realized.parse()?,
            basis_known,
        })
    })
    .transpose()
}
