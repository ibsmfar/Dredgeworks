use std::collections::{HashMap, HashSet};

use anchor_lang::{AnchorDeserialize, Discriminator};
use anyhow::{Result, bail};
use base64::{Engine as _, engine::general_purpose::STANDARD};
use chrono::{DateTime, Utc};
use futures_util::StreamExt;
use helius_laserstream::{
    LaserstreamConfig, StreamHandle,
    grpc::{
        CommitmentLevel, SubscribeRequest, SubscribeRequestFilterTransactions,
        SubscribeUpdateTransactionInfo, subscribe_update::UpdateOneof,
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
    pub observed_at: DateTime<Utc>,
    pub signature: String,
    pub buy: bool,
    pub token_amount: f64,
    pub quote_amount: f64,
    pub price_quote: f64,
    pub liquidity_quote: f64,
}

#[derive(Clone, Debug)]
pub enum GraduateUpdate {
    Graduated(GraduateEvent),
    Trade(GraduateTrade),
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
) -> Result<(GraduateController, mpsc::UnboundedReceiver<GraduateUpdate>)> {
    let api_key = laserstream_api_key(config)?;
    let endpoint = std::env::var("LASERSTREAM_PRODUCTION_ENDPOINT")
        .or_else(|_| std::env::var("LASERSTREAM_ENDPOINT"))
        .unwrap_or_else(|_| "https://laserstream-mainnet-ewr.helius-rpc.com".into());
    let (stream, handle) = subscribe(
        LaserstreamConfig::new(endpoint, api_key),
        subscription_request(initial_pools.keys()),
    );
    let (update_sender, update_receiver) = mpsc::unbounded_channel();
    let (pool_sender, mut pool_receiver) = mpsc::unbounded_channel();

    tokio::spawn(async move {
        tokio::pin!(stream);
        let mut pools = initial_pools;
        info!(
            watched_pools = pools.len(),
            "LaserStream graduate monitor started"
        );
        loop {
            tokio::select! {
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
                            continue;
                        }
                    };
                    let filters = update.filters;
                    let Some(UpdateOneof::Transaction(transaction)) = update.update_oneof else {
                        continue;
                    };
                    let slot = transaction.slot;
                    let Some(info) = transaction.transaction else { continue };

                    if filters.iter().any(|filter| filter == "pump-migrations") {
                        let signature = signature_of(&info).unwrap_or_default();
                        let mut changed = false;
                        for event in migrations(&info) {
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
                            let _ = update_sender.send(GraduateUpdate::Graduated(graduate));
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
                            if let Some(trade) = decode_trade(&info, &account, pool) {
                                let _ = update_sender.send(GraduateUpdate::Trade(trade));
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
    request.transactions.insert(
        "pump-migrations".into(),
        SubscribeRequestFilterTransactions {
            vote: Some(false),
            failed: Some(false),
            account_include: vec![PUMP_PROGRAM.into()],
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

fn decode_trade(
    info: &SubscribeUpdateTransactionInfo,
    pool_address: &str,
    pool: &GraduatePool,
) -> Option<GraduateTrade> {
    let meta = info.meta.as_ref()?;
    let pre_token = pool_balance(&meta.pre_token_balances, pool_address, &pool.mint)?;
    let post_token = pool_balance(&meta.post_token_balances, pool_address, &pool.mint)?;
    let pre_quote = pool_balance(&meta.pre_token_balances, pool_address, &pool.quote_mint)?;
    let post_quote = pool_balance(&meta.post_token_balances, pool_address, &pool.quote_mint)?;
    let token_delta = post_token - pre_token;
    if token_delta.abs() <= f64::EPSILON
        || pre_token <= 0.0
        || post_token <= 0.0
        || pre_quote <= 0.0
        || post_quote <= 0.0
    {
        return None;
    }
    let pre_price = pre_quote / pre_token;
    let post_price = post_quote / post_token;
    Some(GraduateTrade {
        mint: pool.mint.clone(),
        observed_at: Utc::now(),
        signature: signature_of(info).ok()?,
        buy: token_delta < 0.0,
        token_amount: token_delta.abs(),
        quote_amount: (post_quote - pre_quote).abs(),
        price_quote: (pre_price + post_price) / 2.0,
        liquidity_quote: 2.0 * post_quote,
    })
}

fn pool_balance(
    balances: &[helius_laserstream::solana::storage::confirmed_block::TokenBalance],
    owner: &str,
    mint: &str,
) -> Option<f64> {
    let balance = balances
        .iter()
        .find(|balance| balance.owner == owner && balance.mint == mint)?;
    let amount = balance.ui_token_amount.as_ref()?;
    amount
        .amount
        .parse::<f64>()
        .ok()
        .map(|raw| raw / 10_f64.powi(amount.decimals as i32))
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
        DEFAULT_PUBKEY, GraduatePool, WSOL_MINT, normalized_quote_mint, subscription_request,
    };

    #[test]
    fn empty_watchlist_does_not_subscribe_to_every_pumpswap_transaction() {
        let pools = HashMap::<String, GraduatePool>::new();
        let request = subscription_request(pools.keys());
        assert!(request.transactions.contains_key("pump-migrations"));
        assert!(!request.transactions.contains_key("graduate-pools"));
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
