use anchor_lang::{AnchorDeserialize, Discriminator};
use anyhow::{anyhow, bail, Context, Result};
use base64::{engine::general_purpose::STANDARD, Engine as _};
use chrono::{TimeZone, Utc};
use flate2::{write::ZlibEncoder, Compression};
use futures_util::StreamExt;
use helius_laserstream::grpc::{
    subscribe_update::UpdateOneof, CommitmentLevel, SubscribeRequest,
    SubscribeRequestFilterBlocksMeta, SubscribeRequestFilterSlots,
    SubscribeRequestFilterTransactions,
};
use helius_laserstream::{subscribe, LaserstreamConfig};
use pump_rust_client::pump::events::CompletePumpAmmMigrationEvent;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use std::{env, fs, io::Write};
use tracing::{debug, error, info, warn};

const PUMP_PROGRAM: &str = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P";
const PUMPSWAP_PROGRAM: &str = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA";
// Match the historical corpus codec exactly so every existing verifier/archive
// tool can consume live rows without a transport-specific code path.
const CANONICAL_CODEC: &str = "zlib-json-v1";
const CANONICALIZER_VERSION: &str = "laserstream_json_v1";
const CHECKPOINT_LAG_SLOTS: u64 = 64;

const SCHEMA: &str = r#"
PRAGMA journal_mode=WAL;
PRAGMA synchronous=FULL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS graduated_mints (
 mint TEXT PRIMARY KEY,pool TEXT NOT NULL,bonding_curve TEXT,quote_mint TEXT,
 migrated_at_utc TEXT NOT NULL,migrated_epoch INTEGER NOT NULL,migrated_slot INTEGER,
 migration_events INTEGER NOT NULL DEFAULT 1,source TEXT NOT NULL,source_db TEXT,
 first_seen_at_utc TEXT NOT NULL DEFAULT(strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 updated_at_utc TEXT NOT NULL DEFAULT(strftime('%Y-%m-%dT%H:%M:%fZ','now')));
CREATE INDEX IF NOT EXISTS graduated_mints_pool_idx ON graduated_mints(pool);
CREATE TABLE IF NOT EXISTS exact_transactions (
 signature TEXT PRIMARY KEY,mint TEXT NOT NULL,pool TEXT NOT NULL,block_time INTEGER NOT NULL,
 slot INTEGER NOT NULL,transaction_index INTEGER NOT NULL DEFAULT -1,succeeded INTEGER NOT NULL,
 raw_codec TEXT NOT NULL,raw_bytes INTEGER NOT NULL,compressed_bytes INTEGER NOT NULL,
 raw_blob BLOB NOT NULL,fetched_at_utc TEXT NOT NULL DEFAULT(strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 FOREIGN KEY(mint) REFERENCES graduated_mints(mint));
CREATE INDEX IF NOT EXISTS exact_transactions_mint_time_idx ON exact_transactions(mint,block_time,slot,transaction_index);
CREATE TABLE IF NOT EXISTS exact_transaction_decode_audits (
 signature TEXT NOT NULL,mint TEXT NOT NULL,decoder_version TEXT NOT NULL,status TEXT NOT NULL,
 reason TEXT NOT NULL,decoded_at_utc TEXT NOT NULL DEFAULT(strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 PRIMARY KEY(signature,mint,decoder_version),CHECK(status IN('decoded_swap','not_swap','unsupported')),
 FOREIGN KEY(signature) REFERENCES exact_transactions(signature),FOREIGN KEY(mint) REFERENCES graduated_mints(mint));
CREATE TABLE IF NOT EXISTS exact_swaps (
 signature TEXT NOT NULL,mint TEXT NOT NULL,pool TEXT NOT NULL,block_time INTEGER NOT NULL,
 slot INTEGER NOT NULL,side TEXT NOT NULL,token_amount REAL NOT NULL,quote_mint TEXT NOT NULL,
 quote_amount REAL NOT NULL,execution_price_quote REAL NOT NULL,pool_price_quote REAL,trader TEXT,
 decoder_version TEXT NOT NULL,PRIMARY KEY(signature,mint,decoder_version),CHECK(side IN('buy','sell')),
 FOREIGN KEY(signature) REFERENCES exact_transactions(signature),FOREIGN KEY(mint) REFERENCES graduated_mints(mint));
CREATE INDEX IF NOT EXISTS exact_swaps_mint_time_idx ON exact_swaps(mint,block_time,slot);
-- Transport metadata is quarantined so it cannot leak into historical/live model features.
CREATE TABLE IF NOT EXISTS live_transaction_provenance (
 signature TEXT PRIMARY KEY,observed_at_ms INTEGER NOT NULL,commitment TEXT NOT NULL,
 source_filters TEXT NOT NULL,replayed INTEGER NOT NULL,canonicalizer_version TEXT NOT NULL,
 FOREIGN KEY(signature) REFERENCES exact_transactions(signature));
-- A routed transaction may touch more than one tracked pool.  The canonical raw
-- transaction remains stored once, while this relation lets exact_swaps retain
-- every (signature,mint) observation its historical primary key supports.
CREATE TABLE IF NOT EXISTS live_transaction_pool_matches (
 signature TEXT NOT NULL,mint TEXT NOT NULL,pool TEXT NOT NULL,primary_match INTEGER NOT NULL,
 PRIMARY KEY(signature,mint),FOREIGN KEY(signature) REFERENCES exact_transactions(signature),
 FOREIGN KEY(mint) REFERENCES graduated_mints(mint));
CREATE TABLE IF NOT EXISTS live_stream_state (
 key TEXT PRIMARY KEY,value TEXT NOT NULL,
 updated_at_utc TEXT NOT NULL DEFAULT(strftime('%Y-%m-%dT%H:%M:%fZ','now')));
CREATE TABLE IF NOT EXISTS live_block_times (
 slot INTEGER PRIMARY KEY,block_time INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS live_schema_contract (
 schema_version TEXT PRIMARY KEY,canonical_transaction_codec TEXT NOT NULL,
 model_columns_exclude TEXT NOT NULL,created_at_utc TEXT NOT NULL);
"#;

#[derive(Clone, Debug)]
struct PoolInfo {
    mint: String,
    pool: String,
}
#[derive(Debug)]
struct PendingTx {
    slot: u64,
    index: u64,
    observed_at_ms: i64,
    filters: String,
    update: helius_laserstream::grpc::SubscribeUpdateTransactionInfo,
}
struct Store {
    conn: Connection,
    pools: HashMap<String, PoolInfo>,
}

impl Store {
    fn open(path: &Path, universe: Option<&Path>) -> Result<Self> {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?
        }
        let conn = Connection::open(path)?;
        conn.busy_timeout(Duration::from_secs(30))?;
        conn.execute_batch(SCHEMA)?;
        conn.execute(
            "INSERT OR IGNORE INTO live_schema_contract VALUES('ml_exact_schema_v1',?1,?2,?3)",
            params![
                CANONICAL_CODEC,
                "observed_at_ms,commitment,source_filters,replayed,canonicalizer_version",
                Utc::now().to_rfc3339()
            ],
        )?;
        if let Some(source) = universe.filter(|p| p.exists()) {
            let quoted = source.to_string_lossy().replace('\'', "''");
            conn.execute_batch(&format!(
                "ATTACH DATABASE '{quoted}' AS universe;
    INSERT OR IGNORE INTO graduated_mints SELECT mint,pool,bonding_curve,quote_mint,migrated_at_utc,
    migrated_epoch,migrated_slot,migration_events,source,source_db,first_seen_at_utc,updated_at_utc
    FROM universe.graduated_mints;DETACH DATABASE universe;"
            ))?;
        }
        conn.execute_batch(
            "INSERT OR IGNORE INTO live_transaction_pool_matches(signature,mint,pool,primary_match)
             SELECT signature,mint,pool,1 FROM exact_transactions;",
        )?;
        let mut pools = HashMap::new();
        {
            let mut stmt=conn.prepare("SELECT mint,pool,COALESCE(quote_mint,'So11111111111111111111111111111111111111112') FROM graduated_mints")?;
            for row in stmt.query_map([], |r| {
                Ok(PoolInfo {
                    mint: r.get(0)?,
                    pool: r.get(1)?,
                })
            })? {
                let p = row?;
                pools.insert(p.pool.clone(), p);
            }
        }
        Ok(Self { conn, pools })
    }
    fn checkpoint(&self) -> Result<Option<u64>> {
        Ok(self
            .conn
            .query_row(
                "SELECT value FROM live_stream_state WHERE key='last_durable_slot'",
                [],
                |r| r.get::<_, String>(0),
            )
            .optional()?
            .and_then(|v| v.parse().ok()))
    }
    fn has_signature(&self, signature: &str) -> Result<bool> {
        Ok(self.conn.query_row(
            "SELECT EXISTS(SELECT 1 FROM exact_transactions WHERE signature=?1)",
            [signature],
            |row| row.get(0),
        )?)
    }
    fn block_time(&self, slot: u64) -> Result<Option<i64>> {
        Ok(self
            .conn
            .query_row(
                "SELECT block_time FROM live_block_times WHERE slot=?1",
                [slot],
                |row| row.get(0),
            )
            .optional()?)
    }
    fn remember_block_time(&self, slot: u64, block_time: i64) -> Result<()> {
        self.conn.execute(
            "INSERT INTO live_block_times(slot,block_time) VALUES(?1,?2)
             ON CONFLICT(slot) DO UPDATE SET block_time=excluded.block_time",
            params![slot, block_time],
        )?;
        Ok(())
    }
    fn prune_block_times(&self, keep_from: u64) -> Result<()> {
        self.conn
            .execute("DELETE FROM live_block_times WHERE slot<?1", [keep_from])?;
        Ok(())
    }
    fn retain_existing_matches(&self, signature: &str, accounts: &[String]) -> Result<()> {
        for (index, matched) in self.pool_matches(accounts).iter().enumerate() {
            self.conn.execute(
                "INSERT OR IGNORE INTO live_transaction_pool_matches VALUES(?1,?2,?3,?4)",
                params![signature, matched.mint, matched.pool, (index == 0) as i32],
            )?;
        }
        Ok(())
    }
    fn set_checkpoint(&self, slot: u64) -> Result<()> {
        let old = self.checkpoint()?.unwrap_or(0);
        if slot <= old {
            return Ok(());
        }
        self.conn.execute("INSERT INTO live_stream_state(key,value) VALUES('last_durable_slot',?1)
   ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')",[slot.to_string()])?;
        Ok(())
    }
    fn insert_migration(&mut self, event: &CompletePumpAmmMigrationEvent, slot: u64) -> Result<()> {
        let epoch = event.timestamp;
        let utc = Utc
            .timestamp_opt(epoch, 0)
            .single()
            .ok_or_else(|| anyhow!("invalid migration epoch"))?
            .to_rfc3339();
        let mint = event.mint.to_string();
        let pool = event.pool.to_string();
        let quote = event.quote_mint.to_string();
        self.conn.execute("INSERT INTO graduated_mints(mint,pool,bonding_curve,quote_mint,migrated_at_utc,migrated_epoch,migrated_slot,source)
   VALUES(?1,?2,?3,?4,?5,?6,?7,'laserstream_complete_pump_amm_migration') ON CONFLICT(mint) DO UPDATE SET
   pool=excluded.pool,bonding_curve=excluded.bonding_curve,quote_mint=excluded.quote_mint,migrated_slot=excluded.migrated_slot,
   migration_events=graduated_mints.migration_events+1,updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')",
   params![mint,pool,event.bonding_curve.to_string(),quote,utc,epoch,slot])?;
        self.pools.insert(pool.clone(), PoolInfo { mint, pool });
        Ok(())
    }
    fn pool_matches(&self, accounts: &[String]) -> Vec<PoolInfo> {
        let mut seen = HashSet::new();
        accounts
            .iter()
            .filter_map(|a| self.pools.get(a).cloned())
            .filter(|pool| seen.insert(pool.mint.clone()))
            .collect()
    }
    fn store_exact(
        &mut self,
        row: &PendingTx,
        bt: i64,
        canonical: &Value,
        pools: &[PoolInfo],
    ) -> Result<bool> {
        let pool = pools.first().context("store_exact called without a pool")?;
        let signature = signature_of(&row.update)?;
        let raw = serde_json::to_vec(canonical)?;
        let mut encoder = ZlibEncoder::new(Vec::new(), Compression::new(6));
        encoder.write_all(&raw)?;
        let compressed = encoder.finish()?;
        let succeeded = row
            .update
            .meta
            .as_ref()
            .map(|m| m.err.is_none())
            .unwrap_or(false);
        let replayed = self.checkpoint()?.map(|s| row.slot <= s).unwrap_or(false);
        let tx = self.conn.transaction()?;
        let inserted=tx.execute("INSERT OR IGNORE INTO exact_transactions(signature,mint,pool,block_time,slot,transaction_index,succeeded,raw_codec,raw_bytes,compressed_bytes,raw_blob)
   VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11)",params![signature,pool.mint,pool.pool,bt,row.slot,row.index,succeeded as i32,CANONICAL_CODEC,raw.len(),compressed.len(),compressed])?>0;
        if inserted {
            tx.execute(
                "INSERT INTO live_transaction_provenance VALUES(?1,?2,'confirmed',?3,?4,?5)",
                params![
                    signature,
                    row.observed_at_ms,
                    row.filters,
                    replayed as i32,
                    CANONICALIZER_VERSION
                ],
            )?;
        }
        for (index, matched) in pools.iter().enumerate() {
            tx.execute(
                "INSERT OR IGNORE INTO live_transaction_pool_matches VALUES(?1,?2,?3,?4)",
                params![signature, matched.mint, matched.pool, (index == 0) as i32],
            )?;
        }
        tx.commit()?;
        Ok(inserted)
    }
}

fn b58(bytes: &[u8]) -> String {
    bs58::encode(bytes).into_string()
}
fn signature_of(info: &helius_laserstream::grpc::SubscribeUpdateTransactionInfo) -> Result<String> {
    if info.signature.is_empty() {
        bail!("missing signature")
    }
    Ok(b58(&info.signature))
}
fn account_keys(info: &helius_laserstream::grpc::SubscribeUpdateTransactionInfo) -> Vec<String> {
    let mut out = Vec::new();
    if let Some(msg) = info.transaction.as_ref().and_then(|t| t.message.as_ref()) {
        out.extend(msg.account_keys.iter().map(|v| b58(v)))
    }
    if let Some(meta) = info.meta.as_ref() {
        out.extend(meta.loaded_writable_addresses.iter().map(|v| b58(v)));
        out.extend(meta.loaded_readonly_addresses.iter().map(|v| b58(v)))
    }
    out
}
fn token_balance_json(
    b: &helius_laserstream::solana::storage::confirmed_block::TokenBalance,
) -> Value {
    let amount = b.ui_token_amount.as_ref();
    json!({"accountIndex":b.account_index,"mint":b.mint,"owner":b.owner,"programId":b.program_id,"uiTokenAmount":amount.map(|a|json!({"uiAmount":a.ui_amount,"decimals":a.decimals,"amount":a.amount,"uiAmountString":a.ui_amount_string})).unwrap_or(Value::Null)})
}
fn canonical_json(
    info: &helius_laserstream::grpc::SubscribeUpdateTransactionInfo,
    slot: u64,
    index: u64,
    bt: i64,
) -> Result<Value> {
    let tx = info.transaction.as_ref().context("missing transaction")?;
    let msg = tx.message.as_ref().context("missing message")?;
    let meta = info.meta.as_ref().context("missing meta")?;
    let h = msg.header.as_ref();
    let req = h.map(|x| x.num_required_signatures as usize).unwrap_or(0);
    let ros = h
        .map(|x| x.num_readonly_signed_accounts as usize)
        .unwrap_or(0);
    let rou = h
        .map(|x| x.num_readonly_unsigned_accounts as usize)
        .unwrap_or(0);
    let n = msg.account_keys.len();
    let keys = msg
        .account_keys
        .iter()
        .enumerate()
        .map(|(i, k)| {
            let signer = i < req;
            let writable = if signer {
                i < req.saturating_sub(ros)
            } else {
                i < n.saturating_sub(rou)
            };
            json!({"pubkey":b58(k),"signer":signer,"writable":writable,"source":"transaction"})
        })
        .collect::<Vec<_>>();
    let instructions=msg.instructions.iter().map(|x|json!({"programIdIndex":x.program_id_index,"accounts":x.accounts,"data":b58(&x.data)})).collect::<Vec<_>>();
    let inner=meta.inner_instructions.iter().map(|set|json!({"index":set.index,"instructions":set.instructions.iter().map(|x|json!({"programIdIndex":x.program_id_index,"accounts":x.accounts,"data":b58(&x.data),"stackHeight":x.stack_height})).collect::<Vec<_>>() })).collect::<Vec<_>>();
    Ok(
        json!({"blockTime":bt,"slot":slot,"transactionIndex":index,"transaction":{"signatures":tx.signatures.iter().map(|v|b58(v)).collect::<Vec<_>>(),"message":{"accountKeys":keys,"recentBlockhash":b58(&msg.recent_blockhash),"instructions":instructions,"addressTableLookups":msg.address_table_lookups.iter().map(|l|json!({"accountKey":b58(&l.account_key),"writableIndexes":l.writable_indexes,"readonlyIndexes":l.readonly_indexes})).collect::<Vec<_>>() }},"meta":{"err":meta.err.as_ref().map(|e|STANDARD.encode(&e.err)),"fee":meta.fee,"preBalances":meta.pre_balances,"postBalances":meta.post_balances,"innerInstructions":inner,"logMessages":meta.log_messages,"preTokenBalances":meta.pre_token_balances.iter().map(token_balance_json).collect::<Vec<_>>(),"postTokenBalances":meta.post_token_balances.iter().map(token_balance_json).collect::<Vec<_>>(),"loadedAddresses":{"writable":meta.loaded_writable_addresses.iter().map(|v|b58(v)).collect::<Vec<_>>(),"readonly":meta.loaded_readonly_addresses.iter().map(|v|b58(v)).collect::<Vec<_>>()},"computeUnitsConsumed":meta.compute_units_consumed}}),
    )
}
fn migrations(
    info: &helius_laserstream::grpc::SubscribeUpdateTransactionInfo,
) -> Vec<CompletePumpAmmMigrationEvent> {
    let mut out = Vec::new();
    let Some(meta) = info.meta.as_ref() else {
        return out;
    };
    for line in &meta.log_messages {
        let Some(encoded) = line.strip_prefix("Program data: ") else {
            continue;
        };
        for field in encoded.split_whitespace() {
            let Ok(bytes) = STANDARD.decode(field) else {
                continue;
            };
            let Some(mut body) = bytes.strip_prefix(CompletePumpAmmMigrationEvent::DISCRIMINATOR)
            else {
                continue;
            };
            if let Ok(event) = CompletePumpAmmMigrationEvent::deserialize(&mut body) {
                out.push(event)
            }
        }
    }
    out
}
fn now_ms() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as i64
}

async fn shutdown_signal() {
    #[cfg(unix)]
    {
        use tokio::signal::unix::{signal, SignalKind};
        let mut terminate = signal(SignalKind::terminate()).expect("install SIGTERM handler");
        tokio::select! {
            _ = tokio::signal::ctrl_c() => {}
            _ = terminate.recv() => {}
        }
    }
    #[cfg(not(unix))]
    tokio::signal::ctrl_c()
        .await
        .expect("install Ctrl-C handler");
}
fn paths() -> (PathBuf, Option<PathBuf>) {
    (
        env::var("ML_LIVE_DB")
            .map(PathBuf::from)
            .unwrap_or_else(|_| PathBuf::from("data/ml_universe/live_stream.sqlite")),
        env::var("ML_UNIVERSE_DB")
            .ok()
            .map(PathBuf::from)
            .or_else(|| Some(PathBuf::from("data/ml_universe/universe.sqlite"))),
    )
}
fn api_key() -> Result<String> {
    if let Ok(value) =
        env::var("LASERSTREAM_PRODUCTION_API_KEY").or_else(|_| env::var("HELIUS_API_KEY"))
    {
        if !value.trim().is_empty() {
            return Ok(value);
        }
    }
    for name in ["HELIUS_RPC_URL", "SOLANA_RPC_URL", "SOLANA_WSS_URL"] {
        let Ok(value) = env::var(name) else { continue };
        for marker in ["api-key=", "api_key="] {
            if let Some(rest) = value.split(marker).nth(1) {
                let key = rest.split(['&', '#']).next().unwrap_or("");
                if !key.is_empty() {
                    return Ok(key.to_string());
                }
            }
        }
    }
    bail!("HELIUS_API_KEY or a Helius RPC/WSS URL containing api-key is required")
}
fn validate_contract(conn: &Connection) -> Result<()> {
    for (table, want) in [
        (
            "exact_transactions",
            vec![
                "signature",
                "mint",
                "pool",
                "block_time",
                "slot",
                "transaction_index",
                "succeeded",
                "raw_codec",
                "raw_bytes",
                "compressed_bytes",
                "raw_blob",
                "fetched_at_utc",
            ],
        ),
        (
            "exact_swaps",
            vec![
                "signature",
                "mint",
                "pool",
                "block_time",
                "slot",
                "side",
                "token_amount",
                "quote_mint",
                "quote_amount",
                "execution_price_quote",
                "pool_price_quote",
                "trader",
                "decoder_version",
            ],
        ),
    ] {
        let mut stmt = conn.prepare(&format!("PRAGMA table_info({table})"))?;
        let got = stmt
            .query_map([], |r| r.get::<_, String>(1))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        if got != want {
            bail!("schema mismatch {table}: {got:?}")
        }
    }
    Ok(())
}

fn durable_checkpoint(confirmed_slot: u64, pending_min_slot: Option<u64>) -> Option<u64> {
    let candidate = confirmed_slot.saturating_sub(CHECKPOINT_LAG_SLOTS);
    if pending_min_slot.is_some_and(|slot| slot <= candidate) {
        None
    } else {
        Some(candidate)
    }
}

#[derive(Debug)]
struct ProcessOutcome {
    matched: bool,
    migrations: usize,
}

fn is_pump_amm_row(row: &PendingTx) -> bool {
    row.filters.split(',').any(|value| value == "pump-amm")
}

fn retry_deferred(
    store: &mut Store,
    deferred: &mut BTreeMap<u64, Vec<(PendingTx, i64)>>,
) -> Result<()> {
    let slots = deferred.keys().copied().collect::<Vec<_>>();
    for slot in slots {
        let mut still_unknown = Vec::new();
        for (row, block_time) in deferred.remove(&slot).unwrap_or_default() {
            if !process(store, &row, block_time)?.matched {
                still_unknown.push((row, block_time));
            }
        }
        if !still_unknown.is_empty() {
            deferred.insert(slot, still_unknown);
        }
    }
    Ok(())
}

fn handle_ready(
    store: &mut Store,
    row: PendingTx,
    block_time: i64,
    deferred: &mut BTreeMap<u64, Vec<(PendingTx, i64)>>,
) -> Result<()> {
    let is_amm = is_pump_amm_row(&row);
    let outcome = process(store, &row, block_time)?;
    if !outcome.matched && is_amm {
        deferred
            .entry(row.slot)
            .or_default()
            .push((row, block_time));
    }
    if outcome.migrations > 0 {
        retry_deferred(store, deferred)?;
    }
    Ok(())
}

#[tokio::main]
async fn main() -> Result<()> {
    dotenvy::dotenv().ok();
    dotenvy::from_path("../../.env").ok();
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::from_default_env())
        .init();
    let check = env::args().any(|a| a == "--check");
    let (db, universe) = paths();
    let mut store = Store::open(&db, universe.as_deref())?;
    validate_contract(&store.conn)?;
    if check {
        info!(db=%db.display(),pools=store.pools.len(),"schema/config valid; no network used");
        return Ok(());
    }
    let key = api_key()?;
    let endpoint = env::var("LASERSTREAM_PRODUCTION_ENDPOINT")
        .or_else(|_| env::var("LASERSTREAM_ENDPOINT"))
        .unwrap_or_else(|_| "https://laserstream-mainnet-ewr.helius-rpc.com".into());
    let last = store.checkpoint()?;
    let mut req = SubscribeRequest::default();
    req.commitment = Some(CommitmentLevel::Confirmed as i32);
    req.from_slot = last.map(|s| s.saturating_sub(1));
    req.transactions.insert(
        "pump-migrations".into(),
        SubscribeRequestFilterTransactions {
            vote: Some(false),
            failed: Some(false),
            account_include: vec![PUMP_PROGRAM.into()],
            ..Default::default()
        },
    );
    req.transactions.insert(
        "pump-amm".into(),
        SubscribeRequestFilterTransactions {
            vote: Some(false),
            failed: Some(false),
            account_include: vec![PUMPSWAP_PROGRAM.into()],
            ..Default::default()
        },
    );
    req.blocks_meta.insert(
        "block-meta".into(),
        SubscribeRequestFilterBlocksMeta::default(),
    );
    req.slots.insert(
        "checkpoint-slots".into(),
        SubscribeRequestFilterSlots {
            filter_by_commitment: Some(true),
            interslot_updates: Some(false),
        },
    );
    info!(db=%db.display(),pools=store.pools.len(),from_slot=?req.from_slot,"starting LaserStream collector");
    let (stream, _handle) = subscribe(LaserstreamConfig::new(endpoint, key), req);
    tokio::pin!(stream);
    let shutdown = shutdown_signal();
    tokio::pin!(shutdown);
    let mut times = BTreeMap::new();
    let mut pending: BTreeMap<u64, Vec<PendingTx>> = BTreeMap::new();
    let mut deferred: BTreeMap<u64, Vec<(PendingTx, i64)>> = BTreeMap::new();
    loop {
        tokio::select! {biased; _=&mut shutdown=>{info!("shutdown requested; checkpoint preserved");break},item=stream.next()=>{let Some(item)=item else{bail!("LaserStream ended")};let update=match item{Ok(x)=>x,Err(e)=>{error!(error=?e,"LaserStream error");return Err(e.into())}};let filters=update.filters.join(",");match update.update_oneof{
        Some(UpdateOneof::BlockMeta(meta))=>{if let Some(bt)=meta.block_time{times.insert(meta.slot,bt.timestamp);store.remember_block_time(meta.slot,bt.timestamp)?}if let Some(rows)=pending.remove(&meta.slot){let bt=times[&meta.slot];for row in rows{handle_ready(&mut store,row,bt,&mut deferred)?}}}
        Some(UpdateOneof::Transaction(tx))=>{let Some(info)=tx.transaction else{warn!(slot=tx.slot,"missing transaction body");continue};let signature=signature_of(&info)?;if store.has_signature(&signature)?{store.retain_existing_matches(&signature,&account_keys(&info))?;continue}let row=PendingTx{slot:tx.slot,index:info.index,observed_at_ms:now_ms(),filters,update:info};if let Some(bt)=times.get(&tx.slot).copied().or(store.block_time(tx.slot)?){handle_ready(&mut store,row,bt,&mut deferred)?}else{pending.entry(tx.slot).or_default().push(row)}}
        Some(UpdateOneof::Slot(slot))=>{if let Some(checkpoint)=durable_checkpoint(slot.slot,pending.keys().next().copied()){deferred.retain(|seen_slot,_|*seen_slot>checkpoint);store.set_checkpoint(checkpoint)?}let keep_from=slot.slot.saturating_sub(5_000);times.retain(|seen_slot,_|*seen_slot>=keep_from);store.prune_block_times(keep_from)?;}
        _=>{}}}}
    }
    Ok(())
}
fn process(store: &mut Store, row: &PendingTx, bt: i64) -> Result<ProcessOutcome> {
    let events = migrations(&row.update);
    for e in &events {
        store.insert_migration(&e, row.slot)?
    }
    let accounts = account_keys(&row.update);
    let matches = store.pool_matches(&accounts);
    if matches.is_empty() {
        return Ok(ProcessOutcome {
            matched: false,
            migrations: events.len(),
        });
    }
    let canonical = canonical_json(&row.update, row.slot, row.index, bt)?;
    if matches.len() > 1 {
        debug!(signature=%signature_of(&row.update)?,count=matches.len(),"multi-pool route retained")
    };
    if store.store_exact(row, bt, &canonical, &matches)? {
        debug!(signature=%signature_of(&row.update)?,mint=%matches[0].mint,slot=row.slot,"stored")
    };
    Ok(ProcessOutcome {
        matched: true,
        migrations: events.len(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn schema_contract() {
        let d = tempfile::tempdir().unwrap();
        let s = Store::open(&d.path().join("x.sqlite"), None).unwrap();
        validate_contract(&s.conn).unwrap()
    }
    #[test]
    fn checkpoint_round_trip() {
        let d = tempfile::tempdir().unwrap();
        let s = Store::open(&d.path().join("x.sqlite"), None).unwrap();
        s.set_checkpoint(42).unwrap();
        s.set_checkpoint(41).unwrap();
        assert_eq!(s.checkpoint().unwrap(), Some(42))
    }
    #[test]
    fn checkpoint_keeps_reordering_margin() {
        assert_eq!(durable_checkpoint(1_000, None), Some(936));
        assert_eq!(durable_checkpoint(1_000, Some(937)), Some(936));
        assert_eq!(durable_checkpoint(1_000, Some(936)), None);
        assert_eq!(durable_checkpoint(20, None), Some(0));
    }
    #[test]
    fn block_times_survive_restart_and_prune() {
        let d = tempfile::tempdir().unwrap();
        let path = d.path().join("x.sqlite");
        {
            let s = Store::open(&path, None).unwrap();
            s.remember_block_time(100, 1_700_000_000).unwrap();
            s.remember_block_time(200, 1_700_000_100).unwrap();
        }
        let s = Store::open(&path, None).unwrap();
        assert_eq!(s.block_time(100).unwrap(), Some(1_700_000_000));
        s.prune_block_times(150).unwrap();
        assert_eq!(s.block_time(100).unwrap(), None);
        assert_eq!(s.block_time(200).unwrap(), Some(1_700_000_100));
    }
}
