use std::{
    collections::HashMap,
    sync::{
        Arc,
        atomic::{AtomicU64, Ordering},
    },
    time::Duration,
};

use anchor_lang::prelude::Pubkey;
use anyhow::{Context, Result, bail};
use base64::{Engine as _, engine::general_purpose::STANDARD};
use chrono::{DateTime, Utc};
use futures_util::{Sink, SinkExt, StreamExt};
use reqwest::Client;
use serde::{Deserialize, de::DeserializeOwned};
use serde_json::{Value, json};
use tokio::{
    sync::mpsc,
    time::{Instant, interval, sleep},
};
use tokio_tungstenite::{connect_async, tungstenite::Message};
use tracing::{error, info, warn};

use crate::config::Config;

#[derive(Clone, Debug)]
pub struct CandidateSpec {
    pub mint: String,
    pub price_usd: f64,
}

#[derive(Clone, Debug)]
pub struct ExactFlowEvent {
    pub mint: String,
    pub signature: String,
    pub slot: u64,
    pub observed_at: DateTime<Utc>,
    pub buy: bool,
    pub token_amount: f64,
    pub price_usd: f64,
    pub notional_usd: f64,
    /// Actual swap participant when full transaction metadata is available.
    /// The compact live vault stream intentionally leaves this unset.
    pub trader: Option<String>,
}

#[derive(Clone, Debug)]
pub enum FlowUpdate {
    Ready { mint: String, pools: Vec<String> },
    NotReady { mint: String, reason: String },
    Event(ExactFlowEvent),
    Fatal { message: String },
}

#[derive(Clone, Copy, Debug, Default)]
pub struct FlowTelemetrySnapshot {
    pub connections: u64,
    pub messages: u64,
    pub bytes: u64,
    pub decoded_swaps: u64,
}

impl FlowTelemetrySnapshot {
    pub fn estimated_credits(self) -> f64 {
        self.connections as f64 + self.bytes as f64 / 100_000.0 * 2.0
    }
}

#[derive(Default)]
struct FlowTelemetry {
    connections: AtomicU64,
    messages: AtomicU64,
    bytes: AtomicU64,
    decoded_swaps: AtomicU64,
}

#[derive(Clone)]
pub struct FlowController {
    command_tx: mpsc::UnboundedSender<FlowCommand>,
    telemetry: Arc<FlowTelemetry>,
}

impl FlowController {
    pub fn sync_candidates(&self, candidates: Vec<CandidateSpec>) {
        let _ = self.command_tx.send(FlowCommand::Sync(candidates));
    }

    pub fn telemetry(&self) -> FlowTelemetrySnapshot {
        FlowTelemetrySnapshot {
            connections: self.telemetry.connections.load(Ordering::Relaxed),
            messages: self.telemetry.messages.load(Ordering::Relaxed),
            bytes: self.telemetry.bytes.load(Ordering::Relaxed),
            decoded_swaps: self.telemetry.decoded_swaps.load(Ordering::Relaxed),
        }
    }
}

enum FlowCommand {
    Sync(Vec<CandidateSpec>),
}

#[derive(Clone, Debug)]
struct Pool {
    address: String,
    dex: String,
    label: Option<String>,
    volume_5m: f64,
    liquidity: f64,
}

#[derive(Clone, Debug)]
enum PriceModel {
    ConstantProduct,
    RaydiumClmm {
        initial_sqrt_price_x64: f64,
        current_sqrt_price_x64: f64,
        candidate_is_token_0: bool,
        pool_subscription_id: Option<u64>,
        pool_subscribe_pending: bool,
    },
}

#[derive(Clone, Debug)]
struct Vault {
    address: String,
    pool_address: String,
    dex: String,
    decimals: i32,
    raw_amount: f64,
    initial_raw_amount: f64,
    price_model: PriceModel,
    subscription_id: Option<u64>,
    subscribe_pending: bool,
}

#[derive(Debug)]
struct CandidateState {
    vaults: Vec<Vault>,
    anchor_price_usd: f64,
    last_attempt: Instant,
}

#[derive(Clone, Debug)]
struct SubscriptionRef {
    mint: String,
    vault_index: usize,
    kind: SubscriptionKind,
}

#[derive(Clone, Copy, Debug)]
enum SubscriptionKind {
    CandidateVault,
    ClmmPool,
}

#[derive(Debug)]
enum PendingRequest {
    Subscribe(SubscriptionRef),
    Unsubscribe,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DexPair {
    chain_id: String,
    dex_id: String,
    pair_address: String,
    base_token: DexToken,
    quote_token: DexToken,
    labels: Option<Vec<String>>,
    liquidity: Option<DexLiquidity>,
    volume: Option<DexVolume>,
}

#[derive(Debug, Deserialize)]
struct DexToken {
    address: String,
}

#[derive(Debug, Deserialize)]
struct DexLiquidity {
    usd: Option<f64>,
}

#[derive(Debug, Deserialize)]
struct DexVolume {
    m5: Option<f64>,
}

pub fn spawn(config: &Config) -> (FlowController, mpsc::UnboundedReceiver<FlowUpdate>) {
    let (command_tx, command_rx) = mpsc::unbounded_channel();
    let (update_tx, update_rx) = mpsc::unbounded_channel();
    let telemetry = Arc::new(FlowTelemetry::default());
    let controller = FlowController {
        command_tx,
        telemetry: telemetry.clone(),
    };
    let wss_url = config.helius_wss_url.clone();
    let rpc_url = config.helius_rpc_url.clone();
    let dex_base = config.dexscreener_api_base.clone();
    let max_pools = config.max_candidate_pools;
    tokio::spawn(async move {
        let fatal_tx = update_tx.clone();
        if let Err(error) = run_manager(
            wss_url, rpc_url, dex_base, max_pools, command_rx, update_tx, telemetry,
        )
        .await
        {
            let message = format!("{error:#}");
            error!(error = %message, "exact-flow manager failed");
            let _ = fatal_tx.send(FlowUpdate::Fatal { message });
        }
    });
    (controller, update_rx)
}

#[allow(clippy::too_many_arguments)]
async fn run_manager(
    wss_url: String,
    rpc_url: String,
    dex_base: String,
    max_pools: usize,
    mut command_rx: mpsc::UnboundedReceiver<FlowCommand>,
    update_tx: mpsc::UnboundedSender<FlowUpdate>,
    telemetry: Arc<FlowTelemetry>,
) -> Result<()> {
    let http = Client::builder()
        .timeout(Duration::from_secs(15))
        .user_agent("kill-trenches-strategy4-vault-flow/0.1")
        .build()?;
    let mut desired: HashMap<String, CandidateSpec> = HashMap::new();
    let mut reconnect_delay = Duration::from_secs(1);

    loop {
        let (socket, _) = match connect_async(&wss_url).await {
            Ok(connection) => connection,
            Err(error) => {
                warn!(%error, "Helius vault-flow connection failed");
                sleep(reconnect_delay).await;
                reconnect_delay = (reconnect_delay * 2).min(Duration::from_secs(30));
                continue;
            }
        };
        reconnect_delay = Duration::from_secs(1);
        telemetry.connections.fetch_add(1, Ordering::Relaxed);
        info!("Helius candidate-vault flow stream connected");
        let (mut writer, mut reader) = socket.split();
        let mut states: HashMap<String, CandidateState> = HashMap::new();
        let mut pending: HashMap<u64, PendingRequest> = HashMap::new();
        let mut subscriptions: HashMap<u64, SubscriptionRef> = HashMap::new();
        let mut next_request_id = 10_000_u64;
        let mut next_event_id = 1_u64;
        let mut ping = interval(Duration::from_secs(30));

        if !desired.is_empty() {
            sync_subscriptions(
                &http,
                &rpc_url,
                &dex_base,
                max_pools,
                &desired,
                &mut states,
                &mut pending,
                &mut next_request_id,
                &mut writer,
                &update_tx,
            )
            .await?;
        }

        let disconnected = loop {
            tokio::select! {
                command = command_rx.recv() => {
                    let Some(FlowCommand::Sync(candidates)) = command else { return Ok(()); };
                    desired = candidates.into_iter()
                        .map(|candidate| (candidate.mint.clone(), candidate)).collect();
                    sync_subscriptions(
                        &http, &rpc_url, &dex_base, max_pools, &desired, &mut states,
                        &mut pending, &mut next_request_id, &mut writer, &update_tx,
                    ).await?;
                }
                message = reader.next() => {
                    let Some(message) = message else { break true; };
                    let message = match message {
                        Ok(message) => message,
                        Err(error) => { warn!(%error, "Helius vault-flow read failed"); break true; }
                    };
                    match message {
                        Message::Text(text) => {
                            telemetry.messages.fetch_add(1, Ordering::Relaxed);
                            telemetry.bytes.fetch_add(text.len() as u64, Ordering::Relaxed);
                            if let Err(error) = handle_text_message(
                                text.as_bytes(), &desired, &mut states, &mut pending,
                                &mut subscriptions, &update_tx, &telemetry, &mut next_event_id,
                            ) { warn!(%error, "ignored malformed vault-flow message"); }
                        }
                        Message::Binary(bytes) => {
                            telemetry.messages.fetch_add(1, Ordering::Relaxed);
                            telemetry.bytes.fetch_add(bytes.len() as u64, Ordering::Relaxed);
                        }
                        Message::Ping(payload) => writer.send(Message::Pong(payload)).await?,
                        Message::Close(_) => break true,
                        _ => {}
                    }
                }
                _ = ping.tick() => writer.send(Message::Ping(Vec::new().into())).await?,
            }
        };

        if disconnected {
            for mint in states.keys() {
                let _ = update_tx.send(FlowUpdate::NotReady {
                    mint: mint.clone(),
                    reason: "helius_disconnected".into(),
                });
            }
            sleep(reconnect_delay).await;
            reconnect_delay = (reconnect_delay * 2).min(Duration::from_secs(30));
        }
    }
}

#[allow(clippy::too_many_arguments)]
async fn sync_subscriptions<S>(
    http: &Client,
    rpc_url: &str,
    dex_base: &str,
    max_pools: usize,
    desired: &HashMap<String, CandidateSpec>,
    states: &mut HashMap<String, CandidateState>,
    pending: &mut HashMap<u64, PendingRequest>,
    next_request_id: &mut u64,
    writer: &mut S,
    update_tx: &mpsc::UnboundedSender<FlowUpdate>,
) -> Result<()>
where
    S: Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    let removals = states
        .keys()
        .filter(|mint| !desired.contains_key(*mint))
        .cloned()
        .collect::<Vec<_>>();
    for mint in removals {
        if let Some(state) = states.remove(&mint) {
            for vault in state.vaults {
                if let Some(subscription_id) = vault.subscription_id {
                    let request_id = take_request_id(next_request_id);
                    send_json(
                        writer,
                        json!({
                            "jsonrpc":"2.0", "id":request_id,
                            "method":"accountUnsubscribe", "params":[subscription_id]
                        }),
                    )
                    .await?;
                    pending.insert(request_id, PendingRequest::Unsubscribe);
                }
                if let PriceModel::RaydiumClmm {
                    pool_subscription_id: Some(subscription_id),
                    ..
                } = vault.price_model
                {
                    let request_id = take_request_id(next_request_id);
                    send_json(
                        writer,
                        json!({
                            "jsonrpc":"2.0", "id":request_id,
                            "method":"accountUnsubscribe", "params":[subscription_id]
                        }),
                    )
                    .await?;
                    pending.insert(request_id, PendingRequest::Unsubscribe);
                }
            }
        }
    }

    for mint in desired.keys() {
        let retry = states.get(mint).is_some_and(|state| {
            state.vaults.is_empty() && state.last_attempt.elapsed() >= Duration::from_secs(30)
        });
        if states.contains_key(mint) && !retry {
            continue;
        }

        let pools = match resolve_pools(http, dex_base, mint, max_pools).await {
            Ok(pools) => pools,
            Err(error) => {
                warn!(mint, error=%format!("{error:#}"), "candidate pool resolution deferred after retries");
                states.insert(
                    mint.clone(),
                    CandidateState {
                        vaults: Vec::new(),
                        anchor_price_usd: desired
                            .get(mint)
                            .map(|candidate| candidate.price_usd)
                            .unwrap_or(0.0),
                        last_attempt: Instant::now(),
                    },
                );
                continue;
            }
        };
        if pools.is_empty() {
            states.insert(
                mint.clone(),
                CandidateState {
                    vaults: Vec::new(),
                    anchor_price_usd: desired
                        .get(mint)
                        .map(|candidate| candidate.price_usd)
                        .unwrap_or(0.0),
                    last_attempt: Instant::now(),
                },
            );
            let _ = update_tx.send(FlowUpdate::NotReady {
                mint: mint.clone(),
                reason: "no_supported_pool".into(),
            });
            continue;
        }
        let vaults = match resolve_vaults(http, rpc_url, mint, &pools).await {
            Ok(vaults) => vaults,
            Err(error) => {
                warn!(mint, error=%format!("{error:#}"), "candidate vault resolution deferred after retries");
                states.insert(
                    mint.clone(),
                    CandidateState {
                        vaults: Vec::new(),
                        anchor_price_usd: desired
                            .get(mint)
                            .map(|candidate| candidate.price_usd)
                            .unwrap_or(0.0),
                        last_attempt: Instant::now(),
                    },
                );
                continue;
            }
        };
        let anchor_price_usd = desired
            .get(mint)
            .map(|candidate| candidate.price_usd)
            .unwrap_or(0.0);
        if vaults.is_empty() {
            states.insert(
                mint.clone(),
                CandidateState {
                    vaults,
                    anchor_price_usd,
                    last_attempt: Instant::now(),
                },
            );
            let _ = update_tx.send(FlowUpdate::NotReady {
                mint: mint.clone(),
                reason: "no_candidate_vault_resolved".into(),
            });
            continue;
        }
        states.insert(
            mint.clone(),
            CandidateState {
                vaults,
                anchor_price_usd,
                last_attempt: Instant::now(),
            },
        );
        let count = states[mint].vaults.len();
        for vault_index in 0..count {
            let request_id = take_request_id(next_request_id);
            let address = states[mint].vaults[vault_index].address.clone();
            send_json(
                writer,
                json!({
                    "jsonrpc":"2.0", "id":request_id, "method":"accountSubscribe",
                    "params":[address, {"commitment":"processed", "encoding":"base64"}]
                }),
            )
            .await?;
            let reference = SubscriptionRef {
                mint: mint.clone(),
                vault_index,
                kind: SubscriptionKind::CandidateVault,
            };
            pending.insert(request_id, PendingRequest::Subscribe(reference));
            states.get_mut(mint).unwrap().vaults[vault_index].subscribe_pending = true;

            let clmm_pool = match &states[mint].vaults[vault_index].price_model {
                PriceModel::RaydiumClmm { .. } => {
                    Some(states[mint].vaults[vault_index].pool_address.clone())
                }
                PriceModel::ConstantProduct => None,
            };
            if let Some(pool_address) = clmm_pool {
                let request_id = take_request_id(next_request_id);
                send_json(
                    writer,
                    json!({
                        "jsonrpc":"2.0", "id":request_id, "method":"accountSubscribe",
                        "params":[pool_address, {"commitment":"processed", "encoding":"base64"}]
                    }),
                )
                .await?;
                pending.insert(
                    request_id,
                    PendingRequest::Subscribe(SubscriptionRef {
                        mint: mint.clone(),
                        vault_index,
                        kind: SubscriptionKind::ClmmPool,
                    }),
                );
                if let PriceModel::RaydiumClmm {
                    pool_subscribe_pending,
                    ..
                } = &mut states.get_mut(mint).unwrap().vaults[vault_index].price_model
                {
                    *pool_subscribe_pending = true;
                }
            }
        }
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn handle_text_message(
    payload: &[u8],
    desired: &HashMap<String, CandidateSpec>,
    states: &mut HashMap<String, CandidateState>,
    pending: &mut HashMap<u64, PendingRequest>,
    subscriptions: &mut HashMap<u64, SubscriptionRef>,
    update_tx: &mpsc::UnboundedSender<FlowUpdate>,
    telemetry: &FlowTelemetry,
    next_event_id: &mut u64,
) -> Result<()> {
    let value: Value = serde_json::from_slice(payload)?;
    if let Some(error) = value.get("error") {
        bail!("Helius subscription error: {error}");
    }

    if let Some(request_id) = value.get("id").and_then(Value::as_u64) {
        let Some(request) = pending.remove(&request_id) else {
            return Ok(());
        };
        if let PendingRequest::Subscribe(reference) = request {
            let subscription_id = value
                .get("result")
                .and_then(Value::as_u64)
                .context("accountSubscribe response missing subscription id")?;
            let Some(state) = states.get_mut(&reference.mint) else {
                return Ok(());
            };
            let Some(vault) = state.vaults.get_mut(reference.vault_index) else {
                return Ok(());
            };
            match reference.kind {
                SubscriptionKind::CandidateVault => {
                    vault.subscription_id = Some(subscription_id);
                    vault.subscribe_pending = false;
                }
                SubscriptionKind::ClmmPool => {
                    if let PriceModel::RaydiumClmm {
                        pool_subscription_id,
                        pool_subscribe_pending,
                        ..
                    } = &mut vault.price_model
                    {
                        *pool_subscription_id = Some(subscription_id);
                        *pool_subscribe_pending = false;
                    }
                }
            }
            subscriptions.insert(subscription_id, reference.clone());
            if state.vaults.iter().all(vault_subscriptions_ready) {
                let pools = state
                    .vaults
                    .iter()
                    .map(|vault| {
                        format!(
                            "{}:{}:vault={}",
                            vault.dex, vault.pool_address, vault.address
                        )
                    })
                    .collect();
                let _ = update_tx.send(FlowUpdate::Ready {
                    mint: reference.mint,
                    pools,
                });
            }
        }
        return Ok(());
    }
    if value.get("method").and_then(Value::as_str) != Some("accountNotification") {
        return Ok(());
    }
    let subscription_id = value
        .pointer("/params/subscription")
        .and_then(Value::as_u64)
        .context("account notification missing subscription id")?;
    let Some(reference) = subscriptions.get(&subscription_id) else {
        return Ok(());
    };
    let Some(spec) = desired.get(&reference.mint) else {
        return Ok(());
    };
    let state = states
        .get_mut(&reference.mint)
        .context("candidate state missing")?;
    let vault = state
        .vaults
        .get_mut(reference.vault_index)
        .context("vault missing")?;
    if matches!(reference.kind, SubscriptionKind::ClmmPool) {
        let sqrt_price_x64 = decode_clmm_sqrt_price(&value)?;
        if let PriceModel::RaydiumClmm {
            current_sqrt_price_x64,
            ..
        } = &mut vault.price_model
        {
            *current_sqrt_price_x64 = sqrt_price_x64;
        }
        return Ok(());
    }
    let raw_amount = decode_token_account_amount(&value)? as f64;
    let previous_raw_amount = vault.raw_amount;
    let raw_delta = raw_amount - previous_raw_amount;
    vault.raw_amount = raw_amount;
    if raw_delta.abs() < 0.5
        || state.anchor_price_usd <= 0.0
        || vault.initial_raw_amount <= 0.0
        || raw_amount <= 0.0
    {
        return Ok(());
    }

    let token_amount = raw_delta.abs() / 10_f64.powi(vault.decimals);
    let (before_price, price_usd) = match &vault.price_model {
        PriceModel::ConstantProduct => derive_constant_product_prices(
            state.anchor_price_usd,
            vault.initial_raw_amount,
            previous_raw_amount,
            raw_amount,
        )
        .context("invalid constant-product reserve state")?,
        PriceModel::RaydiumClmm {
            initial_sqrt_price_x64,
            current_sqrt_price_x64,
            candidate_is_token_0,
            ..
        } => {
            let ratio = current_sqrt_price_x64 / initial_sqrt_price_x64;
            let price_ratio = if *candidate_is_token_0 {
                ratio.powi(2)
            } else {
                ratio.powi(-2)
            };
            let price = state.anchor_price_usd * price_ratio;
            (price, price)
        }
    };
    let execution_price = (before_price + price_usd) / 2.0;
    let slot = value
        .pointer("/params/result/context/slot")
        .and_then(Value::as_u64)
        .unwrap_or(0);
    let signature = format!("vault:{}:{slot}:{}", vault.address, *next_event_id);
    *next_event_id = next_event_id.saturating_add(1);
    telemetry.decoded_swaps.fetch_add(1, Ordering::Relaxed);
    let _ = update_tx.send(FlowUpdate::Event(ExactFlowEvent {
        mint: spec.mint.clone(),
        signature,
        slot,
        observed_at: Utc::now(),
        // Candidate tokens leaving the pool vault means a trader bought them.
        buy: raw_delta < 0.0,
        token_amount,
        price_usd,
        notional_usd: token_amount * execution_price,
        trader: None,
    }));
    Ok(())
}

fn derive_constant_product_prices(
    anchor_price_usd: f64,
    initial_token_reserve: f64,
    previous_token_reserve: f64,
    current_token_reserve: f64,
) -> Option<(f64, f64)> {
    if !anchor_price_usd.is_finite()
        || !initial_token_reserve.is_finite()
        || !previous_token_reserve.is_finite()
        || !current_token_reserve.is_finite()
        || anchor_price_usd <= 0.0
        || initial_token_reserve <= 0.0
        || previous_token_reserve <= 0.0
        || current_token_reserve <= 0.0
    {
        return None;
    }
    let previous_ratio = initial_token_reserve / previous_token_reserve;
    let current_ratio = initial_token_reserve / current_token_reserve;
    Some((
        anchor_price_usd * previous_ratio.powi(2),
        anchor_price_usd * current_ratio.powi(2),
    ))
}

fn decode_token_account_amount(value: &Value) -> Result<u64> {
    let data = decode_account_data(value)?;
    let amount = data
        .get(64..72)
        .context("SPL token account data is too short")?;
    Ok(u64::from_le_bytes(
        amount.try_into().expect("eight-byte amount"),
    ))
}

fn decode_clmm_sqrt_price(value: &Value) -> Result<f64> {
    let data = decode_account_data(value)?;
    let bytes = data
        .get(253..269)
        .context("Raydium CLMM pool account is too short")?;
    let raw = u128::from_le_bytes(bytes.try_into().expect("sixteen-byte sqrt price"));
    if raw == 0 {
        bail!("Raydium CLMM sqrt price is zero");
    }
    Ok(raw as f64)
}

fn decode_account_data(value: &Value) -> Result<Vec<u8>> {
    let encoded = value
        .pointer("/params/result/value/data/0")
        .and_then(Value::as_str)
        .context("account notification missing base64 data")?;
    STANDARD
        .decode(encoded)
        .context("invalid base64 account data")
}

fn vault_subscriptions_ready(vault: &Vault) -> bool {
    vault.subscription_id.is_some()
        && match &vault.price_model {
            PriceModel::ConstantProduct => true,
            PriceModel::RaydiumClmm {
                pool_subscription_id,
                ..
            } => pool_subscription_id.is_some(),
        }
}

async fn resolve_vaults(
    http: &Client,
    rpc_url: &str,
    mint: &str,
    pools: &[Pool],
) -> Result<Vec<Vault>> {
    let mut vaults = Vec::new();
    let mut successful_queries = 0_usize;
    for pool in pools {
        if pool.dex.eq_ignore_ascii_case("raydium") {
            let data = match fetch_account_bytes(http, rpc_url, &pool.address).await {
                Ok(data) => data,
                Err(error) => {
                    warn!(mint, pool=%pool.address, error=%format!("{error:#}"), "Raydium pool-state lookup failed");
                    continue;
                }
            };
            successful_queries += 1;
            let descriptor = match decode_raydium_pool(&data, pool.label.as_deref(), mint) {
                Ok(descriptor) => descriptor,
                Err(error) => {
                    warn!(mint, pool=%pool.address, error=%format!("{error:#}"), "unsupported Raydium pool layout");
                    continue;
                }
            };
            let (raw_amount, decimals) = match fetch_token_account(
                http,
                rpc_url,
                &descriptor.candidate_vault,
            )
            .await
            {
                Ok(account) => account,
                Err(error) => {
                    warn!(mint, pool=%pool.address, error=%format!("{error:#}"), "Raydium candidate vault lookup failed");
                    continue;
                }
            };
            vaults.push(Vault {
                address: descriptor.candidate_vault,
                pool_address: pool.address.clone(),
                dex: format!(
                    "{}{}",
                    pool.dex,
                    pool.label
                        .as_deref()
                        .map(|label| format!("-{label}"))
                        .unwrap_or_default()
                ),
                decimals,
                raw_amount,
                initial_raw_amount: raw_amount,
                price_model: match descriptor.sqrt_price_x64 {
                    Some(sqrt_price_x64) => PriceModel::RaydiumClmm {
                        initial_sqrt_price_x64: sqrt_price_x64,
                        current_sqrt_price_x64: sqrt_price_x64,
                        candidate_is_token_0: descriptor.candidate_is_token_0,
                        pool_subscription_id: None,
                        pool_subscribe_pending: false,
                    },
                    None => PriceModel::ConstantProduct,
                },
                subscription_id: None,
                subscribe_pending: false,
            });
            continue;
        }

        let payload = json!({
            "jsonrpc":"2.0", "id":1, "method":"getTokenAccountsByOwner",
            "params":[pool.address, {"mint":mint}, {"encoding":"jsonParsed", "commitment":"processed"}]
        });
        let response = match post_json_with_retry::<Value>(http, rpc_url, &payload).await {
            Ok(response) => response,
            Err(error) => {
                warn!(mint, pool=%pool.address, error=%format!("{error:#}"), "candidate-vault RPC retries exhausted");
                continue;
            }
        };
        successful_queries += 1;
        if let Some(error) = response.get("error") {
            warn!(mint, pool=%pool.address, %error, "candidate-vault lookup failed");
            continue;
        }
        for item in response
            .pointer("/result/value")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
        {
            let Some(address) = item.get("pubkey").and_then(Value::as_str) else {
                continue;
            };
            let Some(amount) = item
                .pointer("/account/data/parsed/info/tokenAmount/amount")
                .and_then(Value::as_str)
                .and_then(|amount| amount.parse::<f64>().ok())
            else {
                continue;
            };
            let decimals = item
                .pointer("/account/data/parsed/info/tokenAmount/decimals")
                .and_then(Value::as_i64)
                .unwrap_or(0) as i32;
            vaults.push(Vault {
                address: address.to_owned(),
                pool_address: pool.address.clone(),
                dex: pool.dex.clone(),
                decimals,
                raw_amount: amount,
                initial_raw_amount: amount,
                price_model: PriceModel::ConstantProduct,
                subscription_id: None,
                subscribe_pending: false,
            });
        }
    }
    if successful_queries == 0 && !pools.is_empty() {
        bail!("all candidate-vault RPC requests failed after retries");
    }
    Ok(vaults)
}

#[derive(Debug)]
pub(crate) struct RaydiumPoolDescriptor {
    pub candidate_vault: String,
    pub quote_vault: String,
    pub quote_mint: String,
    pub candidate_is_token_0: bool,
    pub sqrt_price_x64: Option<f64>,
}

pub(crate) fn decode_raydium_pool(
    data: &[u8],
    label: Option<&str>,
    candidate_mint: &str,
) -> Result<RaydiumPoolDescriptor> {
    let label = label.unwrap_or_default().to_ascii_lowercase();
    let (vault_0_offset, vault_1_offset, mint_0_offset, mint_1_offset, sqrt_offset) =
        if label.contains("clmm") {
            (137, 169, 73, 105, Some(253))
        } else if label.contains("cpmm") {
            (72, 104, 168, 200, None)
        } else {
            // Raydium AMM v4 has no Anchor discriminator.
            (336, 368, 400, 432, None)
        };
    let vault_0 = read_pubkey(data, vault_0_offset)?;
    let vault_1 = read_pubkey(data, vault_1_offset)?;
    let mint_0 = read_pubkey(data, mint_0_offset)?;
    let mint_1 = read_pubkey(data, mint_1_offset)?;
    let (candidate_vault, quote_vault, quote_mint, candidate_is_token_0) =
        if mint_0 == candidate_mint {
            (vault_0, vault_1, mint_1, true)
        } else if mint_1 == candidate_mint {
            (vault_1, vault_0, mint_0, false)
        } else {
            bail!("candidate mint is not present in decoded Raydium pool state");
        };
    let sqrt_price_x64 = sqrt_offset
        .map(|offset| read_u128(data, offset))
        .transpose()?
        .map(|value| value as f64);
    if sqrt_price_x64 == Some(0.0) {
        bail!("Raydium CLMM sqrt price is zero");
    }
    Ok(RaydiumPoolDescriptor {
        candidate_vault,
        quote_vault,
        quote_mint,
        candidate_is_token_0,
        sqrt_price_x64,
    })
}

fn read_pubkey(data: &[u8], offset: usize) -> Result<String> {
    let bytes = data
        .get(offset..offset + 32)
        .with_context(|| format!("pool account missing pubkey at offset {offset}"))?;
    Ok(Pubkey::new_from_array(bytes.try_into().expect("32-byte pubkey")).to_string())
}

fn read_u128(data: &[u8], offset: usize) -> Result<u128> {
    let bytes = data
        .get(offset..offset + 16)
        .with_context(|| format!("pool account missing u128 at offset {offset}"))?;
    Ok(u128::from_le_bytes(
        bytes.try_into().expect("16-byte integer"),
    ))
}

pub(crate) async fn fetch_account_bytes(
    http: &Client,
    rpc_url: &str,
    address: &str,
) -> Result<Vec<u8>> {
    let response = post_json_with_retry::<Value>(
        http,
        rpc_url,
        &json!({
            "jsonrpc":"2.0", "id":1, "method":"getAccountInfo",
            "params":[address, {"encoding":"base64", "commitment":"processed"}]
        }),
    )
    .await?;
    if let Some(error) = response.get("error") {
        bail!("getAccountInfo failed: {error}");
    }
    let encoded = response
        .pointer("/result/value/data/0")
        .and_then(Value::as_str)
        .context("getAccountInfo response missing account data")?;
    STANDARD
        .decode(encoded)
        .context("invalid base64 pool account")
}

async fn fetch_token_account(http: &Client, rpc_url: &str, address: &str) -> Result<(f64, i32)> {
    let response = post_json_with_retry::<Value>(
        http,
        rpc_url,
        &json!({
            "jsonrpc":"2.0", "id":1, "method":"getAccountInfo",
            "params":[address, {"encoding":"jsonParsed", "commitment":"processed"}]
        }),
    )
    .await?;
    if let Some(error) = response.get("error") {
        bail!("token-account lookup failed: {error}");
    }
    let amount = response
        .pointer("/result/value/data/parsed/info/tokenAmount/amount")
        .and_then(Value::as_str)
        .context("token account response missing raw amount")?
        .parse::<f64>()?;
    let decimals = response
        .pointer("/result/value/data/parsed/info/tokenAmount/decimals")
        .and_then(Value::as_i64)
        .context("token account response missing decimals")? as i32;
    Ok((amount, decimals))
}

async fn resolve_pools(
    http: &Client,
    dex_base: &str,
    mint: &str,
    limit: usize,
) -> Result<Vec<Pool>> {
    let url = format!(
        "{}/token-pairs/v1/solana/{}",
        dex_base.trim_end_matches('/'),
        mint
    );
    let mut pairs = get_json_with_retry::<Vec<DexPair>>(http, &url)
        .await?
        .into_iter()
        .filter(|pair| {
            pair.chain_id == "solana"
                && (pair.dex_id.eq_ignore_ascii_case("pumpswap")
                    || pair.dex_id.eq_ignore_ascii_case("raydium"))
                && (pair.base_token.address == mint || pair.quote_token.address == mint)
                && !pair.pair_address.is_empty()
        })
        .map(|pair| Pool {
            address: pair.pair_address,
            dex: pair.dex_id,
            label: pair.labels.and_then(|labels| labels.into_iter().next()),
            volume_5m: pair.volume.and_then(|volume| volume.m5).unwrap_or(0.0),
            liquidity: pair
                .liquidity
                .and_then(|liquidity| liquidity.usd)
                .unwrap_or(0.0),
        })
        .collect::<Vec<_>>();
    pairs.sort_by(|left, right| {
        right
            .volume_5m
            .total_cmp(&left.volume_5m)
            .then_with(|| right.liquidity.total_cmp(&left.liquidity))
    });
    pairs.dedup_by(|left, right| left.address == right.address);
    pairs.truncate(limit);
    Ok(pairs)
}

async fn get_json_with_retry<T: DeserializeOwned>(http: &Client, url: &str) -> Result<T> {
    let mut delay = Duration::from_millis(500);
    let mut last_error = None;
    for attempt in 1..=4 {
        match http.get(url).send().await {
            Ok(response) => match response.error_for_status() {
                Ok(response) => match response.json::<T>().await {
                    Ok(value) => return Ok(value),
                    Err(error) => last_error = Some(anyhow::Error::from(error)),
                },
                Err(error) => last_error = Some(anyhow::Error::from(error)),
            },
            Err(error) => last_error = Some(anyhow::Error::from(error)),
        }
        if attempt < 4 {
            sleep(delay).await;
            delay *= 2;
        }
    }
    Err(last_error.unwrap_or_else(|| anyhow::anyhow!("GET failed without an error")))
        .with_context(|| format!("GET {url} failed after four attempts"))
}

async fn post_json_with_retry<T: DeserializeOwned>(
    http: &Client,
    url: &str,
    payload: &Value,
) -> Result<T> {
    let mut delay = Duration::from_millis(500);
    let mut last_error = None;
    for attempt in 1..=4 {
        match http.post(url).json(payload).send().await {
            Ok(response) => match response.error_for_status() {
                Ok(response) => match response.json::<T>().await {
                    Ok(value) => return Ok(value),
                    Err(error) => last_error = Some(anyhow::Error::from(error)),
                },
                Err(error) => last_error = Some(anyhow::Error::from(error)),
            },
            Err(error) => last_error = Some(anyhow::Error::from(error)),
        }
        if attempt < 4 {
            sleep(delay).await;
            delay *= 2;
        }
    }
    Err(last_error.unwrap_or_else(|| anyhow::anyhow!("POST failed without an error")))
        .with_context(|| format!("POST {url} failed after four attempts"))
}

fn take_request_id(next: &mut u64) -> u64 {
    let request_id = *next;
    *next = next.saturating_add(1);
    request_id
}

async fn send_json<S>(writer: &mut S, value: Value) -> Result<()>
where
    S: Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    writer
        .send(Message::Text(value.to_string().into()))
        .await
        .map_err(anyhow::Error::from)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn telemetry_uses_current_streaming_rate() {
        let snapshot = FlowTelemetrySnapshot {
            connections: 1,
            bytes: 1_000_000,
            ..Default::default()
        };
        assert_eq!(snapshot.estimated_credits(), 21.0);
    }

    #[test]
    fn decodes_spl_token_amount() {
        let mut data = vec![0_u8; 165];
        data[64..72].copy_from_slice(&42_000_u64.to_le_bytes());
        let value =
            json!({"params":{"result":{"value":{"data":[STANDARD.encode(data),"base64"]}}}});
        assert_eq!(decode_token_account_amount(&value).unwrap(), 42_000);
    }

    #[test]
    fn derives_constant_product_price_from_candidate_reserve() {
        let (before, after) = derive_constant_product_prices(1.0, 1_000.0, 1_000.0, 900.0).unwrap();
        assert!((before - 1.0).abs() < 1e-12);
        assert!((after - 1.234_567_901).abs() < 1e-9);
    }
}
