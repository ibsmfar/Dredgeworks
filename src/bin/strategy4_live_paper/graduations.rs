use std::collections::{HashMap, HashSet, VecDeque};

use anchor_lang::{AnchorDeserialize, Discriminator};
use anyhow::{Result, bail};
use base64::{Engine as _, engine::general_purpose::STANDARD};
use chrono::{DateTime, Utc};
use futures_util::StreamExt;
use helius_laserstream::{
    ChannelOptions, CompressionEncoding, LaserstreamConfig, StreamHandle,
    grpc::{
        CommitmentLevel, SubscribeRequest, SubscribeRequestFilterSlots,
        SubscribeRequestFilterTransactions, SubscribeUpdateTransactionInfo,
        subscribe_update::UpdateOneof,
    },
    subscribe,
};
use pump_rust_client::pump::events::CompletePumpAmmMigrationEvent;
use tokio::sync::mpsc;
use tracing::{info, warn};

use crate::config::Config;

const PUMP_PROGRAM: &str = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P";
const PUMPSWAP_PROGRAM: &str = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA";
const DEFAULT_PUBKEY: &str = "11111111111111111111111111111111";
const WSOL_MINT: &str = "So11111111111111111111111111111111111111112";

// Reconnect replay and overlapping subscriptions may deliver an event twice.
// Deduplicate emitted events, not entire transactions: one transaction may
// legitimately contain both a graduation and a watched-pool update.
struct RecentEvents {
    keys: HashSet<(String, String)>,
    order: VecDeque<(String, String)>,
    capacity: usize,
}

impl RecentEvents {
    fn new(capacity: usize) -> Self {
        assert!(capacity > 0);
        Self { keys: HashSet::new(), order: VecDeque::new(), capacity }
    }

    fn first(&mut self, signature: &str, event: String) -> bool {
        let key = (signature.to_owned(), event);
        if !self.keys.insert(key.clone()) { return false; }
        self.order.push_back(key);
        if self.order.len() > self.capacity {
            if let Some(expired) = self.order.pop_front() {
                self.keys.remove(&expired);
            }
        }
        true
    }
}

fn normalized_quote_mint(quote_mint: &str) -> String {
    if quote_mint == DEFAULT_PUBKEY {
        WSOL_MINT.to_owned()
    } else {
        quote_mint.to_owned()
    }
}

#[derive(Clone, Debug)]
pub struct GraduateEvent {
    pub mint: String,
    pub pool: String,
    pub bonding_curve: String,
    pub quote_mint: String,
    pub graduated_epoch: i64,
    pub signature: String,
    pub slot: u64,
}

#[derive(Clone, Debug)]
pub struct GraduateTrade {
    pub mint: String,
    pub pool: String,
    pub observed_at: DateTime<Utc>,
    pub signature: String,
    pub slot: u64,
    pub buy: bool,
    pub token_amount: f64,
    pub quote_amount: f64,
    pub price_quote: f64,
    pub liquidity_quote: f64,
    pub token_reserve: f64,
    pub quote_reserve: f64,
    pub trader: Option<String>,
}

#[derive(Clone, Debug)]
pub struct GraduatePoolState {
    pub mint: String,
    pub pool: String,
    pub observed_at: DateTime<Utc>,
    pub source_created_at: DateTime<Utc>,
    pub transaction_index: u64,
    pub signature: String,
    pub slot: u64,
    pub token_reserve: f64,
    pub quote_reserve: f64,
}

#[derive(Clone, Debug)]
pub enum GraduateUpdate {
    Graduated(GraduateEvent),
    Market(GraduatePoolState, Option<GraduateTrade>),
    StreamHeartbeat { slot: u64, observed_at: DateTime<Utc>, source_created_at: DateTime<Utc> },
    StreamGap { mints: Vec<String>, reason: String },
}

#[derive(Clone)]
pub struct GraduateController {
    sender: mpsc::UnboundedSender<HashMap<String, GraduatePool>>,
}

impl GraduateController {
    pub fn set_pools(&self, pools: HashMap<String, GraduatePool>) {
        let _ = self.sender.send(pools);
    }
}

#[derive(Clone, Debug)]
pub struct GraduatePool {
    pub mint: String,
    pub quote_mint: String,
}

pub fn spawn(
    config: &Config,
    initial_pools: HashMap<String, GraduatePool>,
) -> Result<(GraduateController, mpsc::Receiver<GraduateUpdate>)> {
    let api_key = laserstream_api_key(config)?;
    let endpoint = std::env::var("LASERSTREAM_PRODUCTION_ENDPOINT")
        .or_else(|_| std::env::var("LASERSTREAM_ENDPOINT"))
        .unwrap_or_else(|_| "https://laserstream-mainnet-ewr.helius-rpc.com".into());
    let channel_options = ChannelOptions {
        // A 24-hour graduate watchlist can burst far above the crate's 64 KiB
        // transport buffer. Keep enough local headroom and request compressed
        // responses so valid market events are not discarded under churn.
        buffer_size: Some(16 * 1024 * 1024),
        initial_stream_window_size: Some(32 * 1024 * 1024),
        initial_connection_window_size: Some(64 * 1024 * 1024),
        accept_compression: Some(vec![CompressionEncoding::Zstd, CompressionEncoding::Gzip]),
        ..Default::default()
    };
    let (stream, handle) = subscribe(
        LaserstreamConfig::new(endpoint, api_key).with_channel_options(channel_options),
        subscription_request(initial_pools.keys()),
    );
    // Overflow closes the stream instead of silently dropping market events.
    let (update_sender, update_receiver) = mpsc::channel(65_536);
    let (pool_sender, mut pool_receiver) = mpsc::unbounded_channel();

    tokio::spawn(async move {
        tokio::pin!(stream);
        let mut pools = initial_pools;
        let mut recent_events = RecentEvents::new(100_000);
        let mut last_received: Option<tokio::time::Instant> = None;
        let mut gap_reported = false;
        // Read-only diagnostic: separate transport backlog from local decoding.
        // Cannot suppress capture in a normal collector process.
        let probe_skip_decode = std::env::var("RL_STREAM_PROBE_SECONDS").is_ok()
            && std::env::var("RL_STREAM_PROBE_SKIP_DECODE").as_deref() == Ok("1");
        let mut health_tick = tokio::time::interval(std::time::Duration::from_secs(1));
        info!(
            watched_pools = pools.len(),
            "LaserStream graduate monitor started"
        );
        'watch: loop {
            tokio::select! {
                _ = health_tick.tick() => {
                    // The pinned SDK always waits five seconds before an
                    // internal reconnect. A three-second no-message gap
                    // therefore catches hidden reconnects even without Err.
                    if last_received.is_some_and(|received| received.elapsed() >= std::time::Duration::from_secs(3)) && !gap_reported {
                        gap_reported = true;
                        let mints = pools.values().map(|p| p.mint.clone()).collect();
                        if update_sender.try_send(GraduateUpdate::StreamGap {
                            mints, reason: "confirmed stream stalled; continuity unverified".into(),
                        }).is_err() { break 'watch; }
                    }
                }
                Some(replacement) = pool_receiver.recv() => {
                    pools = replacement;
                    if let Err(error) = write_subscription(&handle, &pools).await {
                        warn!(%error, "failed to update LaserStream graduate watchlist");
                    }
                }
                item = stream.next() => {
                    let Some(item) = item else {
                        warn!("LaserStream graduate monitor ended");
                        break;
                    };
                    let update = match item {
                        Ok(update) => update,
                        Err(error) => {
                            warn!(%error, "LaserStream graduate monitor error");
                            let mut affected = pools.values()
                                .map(|pool| pool.mint.clone())
                                .collect::<Vec<_>>();
                            affected.sort();
                            affected.dedup();
                            if update_sender.try_send(GraduateUpdate::StreamGap {
                                mints: affected,
                                reason: error.to_string(),
                            }).is_err() { break 'watch; }
                            continue;
                        }
                    };
                    last_received = Some(tokio::time::Instant::now());
                    let observed_at = Utc::now();
                    let source_at = update.created_at.as_ref().and_then(|timestamp| {
                        u32::try_from(timestamp.nanos).ok()
                            .and_then(|nanos| DateTime::<Utc>::from_timestamp(timestamp.seconds, nanos))
                    });
                    if !fresh_source_time(source_at, observed_at) {
                        if !gap_reported {
                            gap_reported = true;
                            let mints = pools.values().map(|p| p.mint.clone()).collect();
                            if update_sender.try_send(GraduateUpdate::StreamGap {
                                mints, reason: format!("stale or missing stream source timestamp: source={source_at:?}, received={observed_at:?}"),
                            }).is_err() { break 'watch; }
                        }
                        continue;
                    }
                    gap_reported = false;
                    let filters = update.filters;
                    if let Some(UpdateOneof::Slot(slot_update)) = update.update_oneof.as_ref() {
                        if update_sender.try_send(GraduateUpdate::StreamHeartbeat {
                            slot: slot_update.slot, observed_at, source_created_at: source_at.expect("validated source timestamp"),
                        }).is_err() { break 'watch; }
                        continue;
                    }
                    let Some(UpdateOneof::Transaction(transaction)) = update.update_oneof else {
                        continue;
                    };
                    if probe_skip_decode { continue; }
                    let slot = transaction.slot;
                    let Some(info) = transaction.transaction else { continue };
                    let Ok(signature) = signature_of(&info) else { continue };

                    if filters.iter().any(|filter| filter == "pump-migrations") {
                        let mut changed = false;
                        for event in migrations(&info) {
                            if !recent_events.first(&signature, format!("graduated:{}", event.mint)) {
                                continue;
                            }
                            let quote_mint = event.quote_mint.to_string();
                            let graduate = GraduateEvent {
                                mint: event.mint.to_string(),
                                pool: event.pool.to_string(),
                                bonding_curve: event.bonding_curve.to_string(),
                                // Pump v2 represents its standard native-SOL
                                // quote as Pubkey::default() in the migration
                                // event. The PumpSwap pool itself holds WSOL,
                                // so normalize before filtering and decoding
                                // token-balance deltas.
                                quote_mint: normalized_quote_mint(&quote_mint),
                                graduated_epoch: event.timestamp,
                                signature: signature.clone(),
                                slot,
                            };
                            let descriptor = GraduatePool {
                                mint: graduate.mint.clone(),
                                quote_mint: graduate.quote_mint.clone(),
                            };
                            changed |= pools.insert(graduate.pool.clone(), descriptor).is_none();
                            if update_sender.try_send(GraduateUpdate::Graduated(graduate)).is_err() {
                                break 'watch;
                            }
                        }
                        if changed && let Err(error) = write_subscription(&handle, &pools).await {
                            warn!(%error, "failed to append newly graduated pool to LaserStream watchlist");
                        }
                    }

                    if filters.iter().any(|filter| filter == "graduate-pools") {
                        let accounts = account_keys(&info);
                        let mut emitted = HashSet::new();
                        for account in accounts {
                            let Some(pool) = pools.get(&account) else { continue };
                            if !emitted.insert(pool.mint.clone()) { continue }
                            if let Some((state, trade)) = decode_market(&info, slot, &account, pool,
                                observed_at, source_at.expect("validated source timestamp")) {
                                if !recent_events.first(&signature, format!("market:{account}")) {
                                    continue;
                                }
                                if update_sender.try_send(GraduateUpdate::Market(state, trade)).is_err() {
                                    break 'watch;
                                }
                            }
                        }
                    }
                }
            }
        }
    });

    Ok((
        GraduateController {
            sender: pool_sender,
        },
        update_receiver,
    ))
}

fn fresh_source_time(source: Option<DateTime<Utc>>, received: DateTime<Utc>) -> bool {
    source.is_some_and(|source| {
        let lag = received.signed_duration_since(source).num_milliseconds();
        // Confirmed updates naturally arrive several seconds after creation.
        // This is a hard stale-replay budget, not assumed execution latency.
        // Local inter-arrival continuity is checked separately at three seconds.
        (-2_000..=30_000).contains(&lag)
    })
}

pub async fn fetch_token_supply(http: &reqwest::Client, rpc_url: &str, mint: &str) -> Result<f64> {
    let response = http
        .post(rpc_url)
        .json(&serde_json::json!({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "getTokenSupply",
            "params": [mint, {"commitment": "confirmed"}]
        }))
        .send()
        .await?
        .error_for_status()?
        .json::<serde_json::Value>()
        .await?;
    if let Some(error) = response.get("error") {
        bail!("getTokenSupply failed for {mint}: {error}");
    }
    response
        .pointer("/result/value/uiAmountString")
        .and_then(serde_json::Value::as_str)
        .and_then(|value| value.parse::<f64>().ok())
        .filter(|value| value.is_finite() && *value > 0.0)
        .ok_or_else(|| anyhow::anyhow!("getTokenSupply returned no usable supply for {mint}"))
}

async fn write_subscription(
    handle: &StreamHandle,
    pools: &HashMap<String, GraduatePool>,
) -> Result<()> {
    handle
        .write(subscription_request(pools.keys()))
        .await
        .map_err(anyhow::Error::from)
}

fn subscription_request<'a>(pools: impl Iterator<Item = &'a String>) -> SubscribeRequest {
    let mut request = SubscribeRequest {
        commitment: Some(CommitmentLevel::Confirmed as i32),
        ..Default::default()
    };
    // The SDK's internal replay slot subscription is hidden from consumers.
    // This explicit slot feed lets the collector use delivered chain progress,
    // rather than wall time, as its causal database watermark.
    request.slots.insert(
        "stream-health".into(),
        SubscribeRequestFilterSlots {
            filter_by_commitment: Some(true),
            ..Default::default()
        },
    );
    request.transactions.insert(
        "pump-migrations".into(),
        SubscribeRequestFilterTransactions {
            vote: Some(false),
            failed: Some(false),
            account_include: vec![PUMP_PROGRAM.into()],
            // Migration invokes PumpSwap; ordinary bonding-curve trades do not.
            // Subscribing to every Pump transaction creates an ever-growing
            // backlog before a graduation can even be decoded.
            account_required: vec![PUMPSWAP_PROGRAM.into()],
            ..Default::default()
        },
    );
    let pools = pools.cloned().collect::<Vec<_>>();
    if !pools.is_empty() {
        request.transactions.insert(
            "graduate-pools".into(),
            SubscribeRequestFilterTransactions {
                vote: Some(false),
                failed: Some(false),
                account_include: pools,
                account_required: vec![PUMPSWAP_PROGRAM.into()],
                ..Default::default()
            },
        );
    }
    request
}

fn migrations(info: &SubscribeUpdateTransactionInfo) -> Vec<CompletePumpAmmMigrationEvent> {
    let mut output = Vec::new();
    let Some(meta) = info.meta.as_ref() else {
        return output;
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
                output.push(event);
            }
        }
    }
    output
}

fn decode_market(
    info: &SubscribeUpdateTransactionInfo,
    slot: u64,
    pool_address: &str,
    pool: &GraduatePool,
    observed_at: DateTime<Utc>,
    source_created_at: DateTime<Utc>,
) -> Option<(GraduatePoolState, Option<GraduateTrade>)> {
    let meta = info.meta.as_ref()?;
    let (pre_token, post_token) = pool_balance_pair(
        &meta.pre_token_balances,
        &meta.post_token_balances,
        pool_address,
        &pool.mint,
    )?;
    let (pre_quote, post_quote) = pool_balance_pair(
        &meta.pre_token_balances,
        &meta.post_token_balances,
        pool_address,
        &pool.quote_mint,
    )?;
    let token_delta = post_token - pre_token;
    let quote_delta = post_quote - pre_quote;
    if token_delta.abs() <= f64::EPSILON && quote_delta.abs() <= f64::EPSILON {
        return None;
    }
    let signature = signature_of(info).ok()?;
    let state = GraduatePoolState {
        mint: pool.mint.clone(),
        pool: pool_address.to_owned(),
        observed_at,
        source_created_at,
        transaction_index: info.index,
        signature: signature.clone(),
        slot,
        token_reserve: post_token.max(0.0),
        quote_reserve: post_quote.max(0.0),
    };
    let buy = token_delta < 0.0 && quote_delta > 0.0;
    let sell = token_delta > 0.0 && quote_delta < 0.0;
    let trade = if (buy || sell)
        && pre_token > 0.0
        && post_token > 0.0
        && pre_quote > 0.0
        && post_quote > 0.0
    {
        let pre_price = pre_quote / pre_token;
        let post_price = post_quote / post_token;
        Some(GraduateTrade {
            mint: pool.mint.clone(),
            pool: pool_address.to_owned(),
            observed_at,
            signature,
            slot,
            buy,
            token_amount: token_delta.abs(),
            quote_amount: quote_delta.abs(),
            price_quote: (pre_price + post_price) / 2.0,
            liquidity_quote: 2.0 * post_quote,
            token_reserve: post_token,
            quote_reserve: post_quote,
            trader: participant_owner(meta, pool_address, &pool.mint, buy),
        })
    } else {
        None
    };
    Some((state, trade))
}

fn participant_owner(
    meta: &helius_laserstream::solana::storage::confirmed_block::TransactionStatusMeta,
    pool_address: &str,
    mint: &str,
    buy: bool,
) -> Option<String> {
    let mut pre = HashMap::<u32, f64>::new();
    for balance in &meta.pre_token_balances {
        if balance.mint == mint {
            pre.insert(balance.account_index, token_balance_amount(balance)?);
        }
    }
    let mut best: Option<(f64, String)> = None;
    for balance in &meta.post_token_balances {
        if balance.mint != mint || balance.owner.is_empty() || balance.owner == pool_address {
            continue;
        }
        let delta = token_balance_amount(balance)?
            - pre.get(&balance.account_index).copied().unwrap_or(0.0);
        let matches_side = if buy { delta > 0.0 } else { delta < 0.0 };
        if matches_side
            && best
                .as_ref()
                .is_none_or(|(amount, _)| delta.abs() > *amount)
        {
            best = Some((delta.abs(), balance.owner.clone()));
        }
    }
    best.map(|(_, owner)| owner)
}

fn token_balance_amount(
    balance: &helius_laserstream::solana::storage::confirmed_block::TokenBalance,
) -> Option<f64> {
    let amount = balance.ui_token_amount.as_ref()?;
    amount
        .amount
        .parse::<f64>()
        .ok()
        .map(|raw| raw / 10_f64.powi(amount.decimals as i32))
}

fn pool_balance_pair(
    pre: &[helius_laserstream::solana::storage::confirmed_block::TokenBalance],
    post: &[helius_laserstream::solana::storage::confirmed_block::TokenBalance],
    owner: &str,
    mint: &str,
) -> Option<(f64, f64)> {
    let pre_balance = pre
        .iter()
        .find(|balance| balance.owner == owner && balance.mint == mint);
    let post_balance = post
        .iter()
        .find(|balance| balance.owner == owner && balance.mint == mint);
    let index = pre_balance
        .map(|row| row.account_index)
        .or_else(|| post_balance.map(|row| row.account_index))?;
    let pre_amount = pre
        .iter()
        .find(|row| row.account_index == index && row.mint == mint)
        .and_then(token_balance_amount)
        .unwrap_or(0.0);
    let post_amount = post
        .iter()
        .find(|row| row.account_index == index && row.mint == mint)
        .and_then(token_balance_amount)
        .unwrap_or(0.0);
    Some((pre_amount, post_amount))
}

fn account_keys(info: &SubscribeUpdateTransactionInfo) -> Vec<String> {
    let mut output = Vec::new();
    if let Some(message) = info.transaction.as_ref().and_then(|tx| tx.message.as_ref()) {
        output.extend(
            message
                .account_keys
                .iter()
                .map(|key| bs58::encode(key).into_string()),
        );
    }
    if let Some(meta) = info.meta.as_ref() {
        output.extend(
            meta.loaded_writable_addresses
                .iter()
                .chain(&meta.loaded_readonly_addresses)
                .map(|key| bs58::encode(key).into_string()),
        );
    }
    output
}

fn signature_of(info: &SubscribeUpdateTransactionInfo) -> Result<String> {
    if info.signature.is_empty() {
        bail!("missing LaserStream transaction signature")
    }
    Ok(bs58::encode(&info.signature).into_string())
}

fn laserstream_api_key(config: &Config) -> Result<String> {
    for name in ["LASERSTREAM_PRODUCTION_API_KEY", "HELIUS_API_KEY"] {
        if let Ok(value) = std::env::var(name)
            && !value.trim().is_empty()
        {
            return Ok(value);
        }
    }
    for value in [&config.helius_rpc_url, &config.helius_wss_url] {
        for marker in ["api-key=", "api_key="] {
            if let Some(rest) = value.split(marker).nth(1) {
                let key = rest.split(['&', '#']).next().unwrap_or("");
                if !key.is_empty() {
                    return Ok(key.to_owned());
                }
            }
        }
    }
    anyhow::bail!("LaserStream requires HELIUS_API_KEY or a Helius URL containing api-key")
}

#[cfg(test)]
mod tests {
    use std::collections::HashMap;

    use super::{
        DEFAULT_PUBKEY, GraduatePool, RecentEvents, WSOL_MINT, fresh_source_time,
        normalized_quote_mint, subscription_request,
    };

    #[test]
    fn replay_deduplicates_events_without_losing_other_events_in_transaction() {
        let mut seen = RecentEvents::new(3);
        assert!(seen.first("tx1", "graduated:mint".into()));
        assert!(seen.first("tx1", "market:pool1".into()));
        assert!(!seen.first("tx1", "market:pool1".into()));
        assert!(seen.first("tx1", "market:pool2".into()));
        assert!(!seen.first("tx1", "graduated:mint".into()));
        assert!(seen.first("tx2", "market:pool1".into()));
        assert_eq!(seen.keys.len(), 3);
        assert_eq!(seen.order.len(), 3);
        assert!(!seen.first("tx1", "market:pool1".into()));
    }

    #[test]
    fn stale_replay_or_unknown_source_time_cannot_advance_watermark() {
        let now = chrono::Utc::now();
        assert!(fresh_source_time(Some(now), now));
        assert!(fresh_source_time(Some(now - chrono::Duration::seconds(2)), now));
        assert!(fresh_source_time(Some(now - chrono::Duration::seconds(4)), now));
        assert!(!fresh_source_time(Some(now - chrono::Duration::seconds(31)), now));
        assert!(!fresh_source_time(Some(now + chrono::Duration::seconds(3)), now));
        assert!(!fresh_source_time(None, now));
    }

    #[test]
    fn empty_watchlist_does_not_subscribe_to_every_pumpswap_transaction() {
        let pools = HashMap::<String, GraduatePool>::new();
        let request = subscription_request(pools.keys());
        assert!(request.transactions.contains_key("pump-migrations"));
        assert!(!request.transactions.contains_key("graduate-pools"));
        let migrations = &request.transactions["pump-migrations"];
        assert_eq!(migrations.account_include, vec![super::PUMP_PROGRAM.to_owned()]);
        assert_eq!(migrations.account_required, vec![super::PUMPSWAP_PROGRAM.to_owned()]);
    }

    #[test]
    fn pump_default_quote_is_normalized_to_wsol() {
        assert_eq!(normalized_quote_mint(DEFAULT_PUBKEY), WSOL_MINT);
        assert_eq!(
            normalized_quote_mint("EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"),
            "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
        );
    }
}
