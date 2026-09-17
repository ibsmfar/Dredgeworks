use std::{env, path::PathBuf, time::Duration};

use anyhow::{Context, Result, bail};

#[derive(Clone, Debug)]
pub struct Config {
    pub helius_wss_url: String,
    pub helius_rpc_url: String,
    pub database_path: PathBuf,
    pub jupiter_base: String,
    pub jupiter_api_key: Option<String>,
    pub dexscreener_base: String,
    pub radar_interval: Duration,
    pub graduate_evaluation_interval: Duration,
    pub bundle_refresh_interval: Duration,
    pub graduate_watch_duration: Duration,
    pub min_mcap_usd: f64,
    pub max_mcap_usd: f64,
    pub min_buy_volume_usd: f64,
    pub min_buy_mcap_ratio: f64,
    pub min_buy_share: f64,
    pub below_floor_mcap_usd: f64,
    pub below_floor_duration: Duration,
    pub inactivity_duration: Duration,
}

impl Config {
    pub fn from_env() -> Result<Self> {
        let helius_wss_url = env::var("SOLANA_WSS_URL").context("SOLANA_WSS_URL is required")?;
        let derived_rpc = if let Some(rest) = helius_wss_url.strip_prefix("wss://") {
            format!("https://{rest}")
        } else if let Some(rest) = helius_wss_url.strip_prefix("ws://") {
            format!("http://{rest}")
        } else {
            bail!("SOLANA_WSS_URL must begin with wss:// or ws://")
        };
        let config = Self {
            helius_wss_url,
            helius_rpc_url: env::var("SOLANA_RPC_URL").unwrap_or(derived_rpc),
            database_path: env::var("RL_LIVE_DB_PATH")
                .map(PathBuf::from)
                .unwrap_or_else(|_| PathBuf::from("data/rl_trader/live.sqlite")),
            jupiter_base: env::var("RL_JUPITER_API_BASE")
                .unwrap_or_else(|_| "https://api.jup.ag/tokens/v2".into()),
            jupiter_api_key: env::var("JUPITER_API_KEY")
                .ok()
                .filter(|v| !v.trim().is_empty()),
            dexscreener_base: env::var("RL_DEXSCREENER_API_BASE")
                .unwrap_or_else(|_| "https://api.dexscreener.com".into()),
            radar_interval: Duration::from_secs(parse_u64("RL_RADAR_SECONDS", 30)?),
            graduate_evaluation_interval: Duration::from_secs(parse_u64(
                "RL_GRADUATE_EVALUATION_SECONDS",
                120,
            )?),
            bundle_refresh_interval: Duration::from_secs(parse_u64(
                "RL_BUNDLE_REFRESH_SECONDS",
                60,
            )?),
            graduate_watch_duration: Duration::from_secs(parse_u64(
                "RL_GRADUATE_WATCH_SECONDS",
                24 * 60 * 60,
            )?),
            min_mcap_usd: parse_f64("RL_MIN_MCAP_USD", 120_000.0)?,
            max_mcap_usd: parse_f64("RL_MAX_MCAP_USD", 7_000_000.0)?,
            min_buy_volume_usd: parse_f64("RL_MIN_BUY_VOLUME_USD", 10_000.0)?,
            min_buy_mcap_ratio: parse_f64("RL_MIN_BUY_MCAP_RATIO", 0.005)?,
            min_buy_share: parse_f64("RL_MIN_BUY_SHARE", 0.48)?,
            below_floor_mcap_usd: parse_f64("RL_RETIRE_MCAP_USD", 70_000.0)?,
            below_floor_duration: Duration::from_secs(parse_u64(
                "RL_RETIRE_BELOW_FLOOR_SECONDS",
                300,
            )?),
            inactivity_duration: Duration::from_secs(parse_u64(
                "RL_RETIRE_INACTIVITY_SECONDS",
                1_800,
            )?),
        };
        if !(0.0..=1.0).contains(&config.min_buy_share) {
            bail!("RL_MIN_BUY_SHARE must be in [0,1]")
        }
        if config.min_mcap_usd <= 0.0 || config.max_mcap_usd <= config.min_mcap_usd {
            bail!("invalid RL market-cap range")
        }
        Ok(config)
    }
}

fn parse_u64(name: &str, default: u64) -> Result<u64> {
    env::var(name)
        .unwrap_or_else(|_| default.to_string())
        .parse()
        .with_context(|| format!("{name} must be an unsigned integer"))
}

fn parse_f64(name: &str, default: f64) -> Result<f64> {
    let value: f64 = env::var(name)
        .unwrap_or_else(|_| default.to_string())
        .parse()
        .with_context(|| format!("{name} must be numeric"))?;
    if !value.is_finite() || value < 0.0 {
        bail!("{name} must be finite and non-negative")
    }
    Ok(value)
}
