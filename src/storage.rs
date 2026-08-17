use std::{
    fs,
    net::{SocketAddr, UdpSocket},
    path::PathBuf,
};

use anyhow::{Context, Result};
use chrono::Utc;
use rusqlite::{Connection, Transaction, params};
use tokio::{sync::mpsc, task::JoinHandle};
use tracing::warn;

use crate::{
    config::CaptureScope,
    decoder::{PumpEvent, decode_notification},
    model::{CollectedRecord, MintWatchRequest, RawCurveAccountUpdate, RawTransaction},
};

mod pump_events;

use pump_events::insert_pump_event;

const SCHEMA: &str = include_str!("storage/schema.sql");

#[derive(Debug, Default)]
pub struct WriterStats {
    pub received: u64,
    pub inserted: u64,
    pub duplicates: u64,
    pub decoded_events: u64,
    pub decode_warnings: u64,
    pub curve_updates: u64,
    pub curve_decode_warnings: u64,
}

pub fn spawn_writer(
    database_path: PathBuf,
    batch_size: usize,
    capture_scope: CaptureScope,
    commitment: String,
    paper_wake_addr: Option<SocketAddr>,
    price_watch_seconds: u64,
    discovered_mints: Option<mpsc::UnboundedSender<MintWatchRequest>>,
    receiver: mpsc::Receiver<CollectedRecord>,
) -> JoinHandle<Result<WriterStats>> {
    tokio::task::spawn_blocking(move || {
        writer_loop(
            database_path,
            batch_size,
            capture_scope,
            commitment,
            paper_wake_addr,
            price_watch_seconds,
            discovered_mints,
            receiver,
        )
    })
}

fn writer_loop(
    database_path: PathBuf,
    batch_size: usize,
    capture_scope: CaptureScope,
    commitment: String,
    paper_wake_addr: Option<SocketAddr>,
    price_watch_seconds: u64,
    discovered_mints: Option<mpsc::UnboundedSender<MintWatchRequest>>,
    mut receiver: mpsc::Receiver<CollectedRecord>,
) -> Result<WriterStats> {
    if let Some(parent) = database_path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
    {
        fs::create_dir_all(parent)
            .with_context(|| format!("could not create {}", parent.display()))?;
    }

    let mut connection = Connection::open(&database_path)
        .with_context(|| format!("could not open {}", database_path.display()))?;
    connection.pragma_update(None, "journal_mode", "WAL")?;
    connection.pragma_update(None, "synchronous", "NORMAL")?;
    connection.pragma_update(None, "busy_timeout", 5_000)?;
    connection.pragma_update(None, "foreign_keys", "ON")?;
    connection.execute_batch(SCHEMA)?;
    ensure_compatibility_columns(&connection)?;
    if let Some(sender) = &discovered_mints {
        seed_recent_mints(&connection, price_watch_seconds, sender)?;
    }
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

    let mut stats = WriterStats::default();
    while let Some(first) = receiver.blocking_recv() {
        let mut batch = Vec::with_capacity(batch_size);
        batch.push(first);
        while batch.len() < batch_size {
            match receiver.try_recv() {
                Ok(transaction) => batch.push(transaction),
                Err(_) => break,
            }
        }

        let sql_transaction = connection.transaction()?;
        for record in batch {
            stats.received += 1;
            match record {
                CollectedRecord::Transaction(transaction) => store_transaction(
                    &sql_transaction,
                    capture_scope,
                    &commitment,
                    &discovered_mints,
                    &mut stats,
                    transaction,
                )?,
                CollectedRecord::CurveAccount(update) => {
                    stats.curve_updates +=
                        store_curve_update(&sql_transaction, &update, &commitment)? as u64;
                    if pump_rust_client::accounts::decode_bonding_curve(&update.account_data)
                        .is_err()
                    {
                        stats.curve_decode_warnings += 1;
                    }
                }
            }
        }
        sql_transaction.commit()?;
        if let Some((socket, address)) = &paper_waker {
            let _ = socket.send_to(b"main", address);
        }
    }

    Ok(stats)
}

fn store_transaction(
    sql_transaction: &Transaction<'_>,
    capture_scope: CaptureScope,
    commitment: &str,
    discovered_mints: &Option<mpsc::UnboundedSender<MintWatchRequest>>,
    stats: &mut WriterStats,
    transaction: RawTransaction,
) -> Result<()> {
    let decoded = decode_notification(&transaction);
    let compressed = zstd::stream::encode_all(transaction.payload.as_slice(), 3)
        .context("could not compress transaction JSON")?;
    let changed = sql_transaction.execute(
        "INSERT OR IGNORE INTO raw_transactions
                 (signature, slot, transaction_index, observed_at_ms, commitment, payload_zstd,
                  payload_kind, capture_scope)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
        params![
            transaction.signature,
            transaction.slot as i64,
            transaction.transaction_index.map(|value| value as i64),
            transaction.observed_at_ms,
            commitment,
            compressed,
            transaction.payload_kind.as_str(),
            capture_scope.as_str(),
        ],
    )?;
    if let Some(target) = &transaction.subscription_target {
        sql_transaction.execute(
            "INSERT OR IGNORE INTO raw_transaction_targets
                     (signature, target_kind, target_address) VALUES (?1, ?2, ?3)",
            params![transaction.signature, target.kind(), target.address(),],
        )?;
    }
    if changed == 1 {
        stats.inserted += 1;
        match decoded {
            Ok(outcome) => {
                for warning in outcome.warnings {
                    stats.decode_warnings += insert_decode_warning(
                        sql_transaction,
                        &transaction.signature,
                        warning.log_index as i64,
                        &warning.reason,
                    )? as u64;
                }
                for event in outcome.events {
                    let discovered_mint = match &event {
                        PumpEvent::Launch(launch) => Some(MintWatchRequest {
                            mint: launch.mint.clone(),
                            bonding_curve: launch.bonding_curve.clone(),
                            launched_at: launch.timestamp,
                            uri: launch.uri.clone(),
                            is_mayhem_mode: launch.is_mayhem_mode,
                            initial_virtual_token_reserves: launch.virtual_token_reserves,
                            initial_virtual_quote_reserves: launch.virtual_quote_reserves,
                        }),
                        _ => None,
                    };
                    let inserted = insert_pump_event(sql_transaction, event)?;
                    stats.decoded_events += inserted as u64;
                    if inserted == 1
                        && let (Some(sender), Some(request)) = (&discovered_mints, discovered_mint)
                    {
                        let _ = sender.send(request);
                    }
                }
            }
            Err(error) => {
                warn!(signature = %transaction.signature, %error, "could not decode transaction logs");
                stats.decode_warnings += insert_decode_warning(
                    sql_transaction,
                    &transaction.signature,
                    -1,
                    &error.to_string(),
                )? as u64;
            }
        }
    } else {
        stats.duplicates += 1;
    }
    Ok(())
}

fn store_curve_update(
    transaction: &Transaction<'_>,
    update: &RawCurveAccountUpdate,
    commitment: &str,
) -> Result<usize> {
    let decoded = pump_rust_client::accounts::decode_bonding_curve(&update.account_data).ok();
    Ok(transaction.execute(
        "INSERT OR IGNORE INTO curve_snapshots
         (mint, bonding_curve, slot, observed_at_ms, commitment, lamports, owner, account_data,
          virtual_token_reserves, virtual_quote_reserves, real_token_reserves,
          real_quote_reserves, token_total_supply, complete, creator, is_mayhem_mode,
          is_cashback_coin, quote_mint)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14,
                 ?15, ?16, ?17, ?18)",
        params![
            update.mint,
            update.bonding_curve,
            update.slot as i64,
            update.observed_at_ms,
            commitment,
            update.lamports.to_string(),
            update.owner,
            update.account_data,
            decoded
                .as_ref()
                .map(|v| v.virtual_token_reserves.to_string()),
            decoded
                .as_ref()
                .map(|v| v.virtual_quote_reserves.to_string()),
            decoded.as_ref().map(|v| v.real_token_reserves.to_string()),
            decoded.as_ref().map(|v| v.real_quote_reserves.to_string()),
            decoded.as_ref().map(|v| v.token_total_supply.to_string()),
            decoded.as_ref().map(|v| i64::from(v.complete)),
            decoded.as_ref().map(|v| v.creator.to_string()),
            decoded.as_ref().map(|v| i64::from(v.is_mayhem_mode)),
            decoded.as_ref().map(|v| i64::from(v.is_cashback_coin)),
            decoded.as_ref().map(|v| v.quote_mint.to_string()),
        ],
    )?)
}

fn seed_recent_mints(
    connection: &Connection,
    price_watch_seconds: u64,
    sender: &mpsc::UnboundedSender<MintWatchRequest>,
) -> Result<()> {
    let since = Utc::now().timestamp() - price_watch_seconds as i64;
    let mut statement = connection.prepare(
        "SELECT mint, bonding_curve, event_timestamp, uri, is_mayhem_mode,
                virtual_token_reserves, virtual_quote_reserves FROM launches
         WHERE event_timestamp >= ?1 ORDER BY event_timestamp",
    )?;
    let mints = statement.query_map([since], |row| {
        Ok(MintWatchRequest {
            mint: row.get(0)?,
            bonding_curve: row.get(1)?,
            launched_at: row.get(2)?,
            uri: row.get(3)?,
            is_mayhem_mode: row.get::<_, i64>(4)? != 0,
            initial_virtual_token_reserves: row.get::<_, String>(5)?.parse().unwrap_or(0),
            initial_virtual_quote_reserves: row.get::<_, String>(6)?.parse().unwrap_or(0),
        })
    })?;
    for request in mints {
        let _ = sender.send(request?);
    }
    Ok(())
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
        "curve_snapshots",
        "commitment",
        "TEXT NOT NULL DEFAULT 'confirmed'",
    )?;
    let payload_kind_exists: bool = connection.query_row(
        "SELECT EXISTS(
            SELECT 1 FROM pragma_table_info('raw_transactions') WHERE name = 'payload_kind'
         )",
        [],
        |row| row.get(0),
    )?;
    if !payload_kind_exists {
        connection.execute(
            "ALTER TABLE raw_transactions
             ADD COLUMN payload_kind TEXT NOT NULL DEFAULT 'full_transaction'",
            [],
        )?;
    }
    let capture_scope_exists: bool = connection.query_row(
        "SELECT EXISTS(
            SELECT 1 FROM pragma_table_info('raw_transactions') WHERE name = 'capture_scope'
         )",
        [],
        |row| row.get(0),
    )?;
    if !capture_scope_exists {
        // Every record predating this column came from the original full-program stream.
        connection.execute(
            "ALTER TABLE raw_transactions
             ADD COLUMN capture_scope TEXT NOT NULL DEFAULT 'all_pump'",
            [],
        )?;
    }
    Ok(())
}

fn ensure_column(
    connection: &Connection,
    table: &str,
    column: &str,
    definition: &str,
) -> Result<()> {
    let exists: bool = connection.query_row(
        &format!("SELECT EXISTS(SELECT 1 FROM pragma_table_info('{table}') WHERE name = ?1)"),
        [column],
        |row| row.get(0),
    )?;
    if !exists {
        connection.execute(
            &format!("ALTER TABLE {table} ADD COLUMN {column} {definition}"),
            [],
        )?;
    }
    Ok(())
}

fn insert_decode_warning(
    transaction: &Transaction<'_>,
    signature: &str,
    log_index: i64,
    reason: &str,
) -> Result<usize> {
    Ok(transaction.execute(
        "INSERT OR IGNORE INTO decode_warnings (signature, log_index, reason)
         VALUES (?1, ?2, ?3)",
        params![signature, log_index, reason],
    )?)
}

#[cfg(test)]
mod tests {
    use std::fs;

    use rusqlite::Connection;
    use serde_json::json;
    use tempfile::tempdir;
    use tokio::sync::mpsc;

    use super::spawn_writer;
    use crate::{
        config::CaptureScope,
        decoder::REAL_TRADE_EVENT_FIXTURE,
        model::{CollectedRecord, RawPayloadKind, RawTransaction},
    };

    #[tokio::test]
    async fn stores_compressed_payload_and_deduplicates_signature() {
        let directory = tempdir().unwrap();
        let database_path = directory.path().join("events.sqlite");
        let (sender, receiver) = mpsc::channel(4);
        let writer = spawn_writer(
            database_path.clone(),
            10,
            CaptureScope::Launches,
            "processed".to_owned(),
            None,
            600,
            None,
            receiver,
        );

        for _ in 0..2 {
            sender
                .send(CollectedRecord::Transaction(RawTransaction {
                    signature: "same-signature".to_owned(),
                    slot: 10,
                    transaction_index: Some(2),
                    observed_at_ms: 100,
                    payload: br#"{"useful":"raw data"}"#.to_vec(),
                    payload_kind: RawPayloadKind::FullTransaction,
                    subscription_id: 1,
                    subscription_target: None,
                }))
                .await
                .unwrap();
        }
        drop(sender);

        let stats = writer.await.unwrap().unwrap();
        assert_eq!(stats.received, 2);
        assert_eq!(stats.inserted, 1);
        assert_eq!(stats.duplicates, 1);

        let connection = Connection::open(database_path).unwrap();
        let compressed: Vec<u8> = connection
            .query_row("SELECT payload_zstd FROM raw_transactions", [], |row| {
                row.get(0)
            })
            .unwrap();
        let payload = zstd::stream::decode_all(compressed.as_slice()).unwrap();
        assert_eq!(payload, br#"{"useful":"raw data"}"#);
        let scope: String = connection
            .query_row("SELECT capture_scope FROM raw_transactions", [], |row| {
                row.get(0)
            })
            .unwrap();
        assert_eq!(scope, "launches");
        let commitment: String = connection
            .query_row("SELECT commitment FROM raw_transactions", [], |row| {
                row.get(0)
            })
            .unwrap();
        assert_eq!(commitment, "processed");
        drop(connection);
        fs::remove_dir_all(directory).unwrap();
    }

    #[tokio::test]
    async fn persists_decoded_trade_beside_raw_transaction() {
        let directory = tempdir().unwrap();
        let database_path = directory.path().join("events.sqlite");
        let (sender, receiver) = mpsc::channel(1);
        let writer = spawn_writer(
            database_path.clone(),
            10,
            CaptureScope::AllPump,
            "confirmed".to_owned(),
            None,
            600,
            None,
            receiver,
        );
        let payload = json!({
            "params": {"result": {"transaction": {"meta": {"logMessages": [
                format!("Program data: {REAL_TRADE_EVENT_FIXTURE}")
            ]}}}}
        })
        .to_string()
        .into_bytes();

        sender
            .send(CollectedRecord::Transaction(RawTransaction {
                signature: "real-mainnet-trade".to_owned(),
                slot: 438_330_512,
                transaction_index: Some(27),
                observed_at_ms: 0,
                payload,
                payload_kind: RawPayloadKind::FullTransaction,
                subscription_id: 1,
                subscription_target: None,
            }))
            .await
            .unwrap();
        drop(sender);

        let stats = writer.await.unwrap().unwrap();
        assert_eq!(stats.inserted, 1);
        assert_eq!(stats.decoded_events, 1);
        assert_eq!(stats.decode_warnings, 0);

        let connection = Connection::open(database_path).unwrap();
        let trade: (String, bool, String, String) = connection
            .query_row(
                "SELECT mint, is_buy, sol_amount, token_amount FROM trades",
                [],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?)),
            )
            .unwrap();
        assert_eq!(trade.0, "98P2VsJvo9KUx6sW1LeZotTTn2ANhev9gNksSoZjpump");
        assert!(!trade.1);
        assert_eq!(trade.2, "3406766");
        assert_eq!(trade.3, "3942171811176");
        drop(connection);
        fs::remove_dir_all(directory).unwrap();
    }
}
