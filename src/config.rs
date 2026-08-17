use std::{env, fmt, net::SocketAddr, path::PathBuf};

use anyhow::{Context, Result, bail};
use url::Url;

pub const PUMP_FUN_PROGRAM_ID: &str = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P";

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum CaptureScope {
    /// Transactions containing Pump's mint-authority PDA: create/create_v2 launches.
    Launches,
    /// Launch transactions plus a bounded live watch of each newly created mint.
    LaunchesAndFollowup,
    /// Every transaction containing the Pump bonding-curve program.
    AllPump,
}

impl fmt::Display for CaptureScope {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Launches => formatter.write_str("launches"),
            Self::LaunchesAndFollowup => formatter.write_str("launches_and_followup"),
            Self::AllPump => formatter.write_str("all_pump"),
        }
    }
}

impl CaptureScope {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Launches => "launches",
            Self::LaunchesAndFollowup => "launches_and_followup",
            Self::AllPump => "all_pump",
        }
    }

    pub fn tracks_new_mints(self) -> bool {
        self == Self::LaunchesAndFollowup
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum StreamMode {
    /// Standard Solana logsSubscribe. Works on Helius Free.
    Logs,
    /// Helius transactionSubscribe with complete transaction metadata.
    Transactions,
}

impl fmt::Display for StreamMode {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Logs => formatter.write_str("logs"),
            Self::Transactions => formatter.write_str("transactions"),
        }
    }
}

#[derive(Clone, Debug)]
pub struct Config {
    pub websocket_url: String,
    pub database_path: PathBuf,
    pub subscription_accounts: Vec<String>,
    pub commitment: String,
    pub stream_mode: StreamMode,
    pub capture_scope: CaptureScope,
    /// Compact bonding-curve state remains live for this long.
    pub price_watch_seconds: u64,
    /// Full transaction logs are retained for every launch for this long.
    pub detailed_watch_seconds: u64,
    /// Generic non-Mayhem launches retain detailed logs for this long.
    pub candidate_detailed_watch_seconds: u64,
    /// Deterministic percentage of launches retaining full detailed coverage.
    pub control_sample_percent: u8,
    /// Re-enable detailed logs when price reaches this launch-price multiple.
    pub promotion_multiple_bps: u64,
    /// Duration of the detailed-log burst after a promotion or completion.
    pub promotion_detail_seconds: u64,
    pub channel_capacity: usize,
    pub batch_size: usize,
    /// Optional loopback UDP destination used only to wake the paper process after commits.
    pub paper_wake_addr: Option<SocketAddr>,
}

impl Config {
    pub fn from_env() -> Result<Self> {
        let websocket_url = env::var("SOLANA_WSS_URL")
            .context("SOLANA_WSS_URL is required; copy .env.example to .env")?;
        let parsed = Url::parse(&websocket_url).context("SOLANA_WSS_URL is not a valid URL")?;
        if !matches!(parsed.scheme(), "ws" | "wss") {
            bail!("SOLANA_WSS_URL must use ws:// or wss://");
        }

        let capture_scope = match env::var("KT_CAPTURE_SCOPE")
            .unwrap_or_else(|_| "launches_and_followup".to_owned())
            .to_ascii_lowercase()
            .as_str()
        {
            "launches" | "new_launches" => CaptureScope::Launches,
            "launches_and_followup" | "followup" => CaptureScope::LaunchesAndFollowup,
            "all_pump" | "all" => CaptureScope::AllPump,
            _ => bail!("KT_CAPTURE_SCOPE must be launches, launches_and_followup, or all_pump"),
        };

        let subscription_accounts = match capture_scope {
            CaptureScope::Launches | CaptureScope::LaunchesAndFollowup => {
                vec![pump_rust_client::pda::pump::mint_authority().0.to_string()]
            }
            CaptureScope::AllPump => parse_addresses(
                &env::var("KT_PROGRAM_IDS").unwrap_or_else(|_| PUMP_FUN_PROGRAM_ID.to_owned()),
            )?,
        };

        let commitment = env::var("KT_COMMITMENT").unwrap_or_else(|_| "confirmed".to_owned());
        if !matches!(commitment.as_str(), "processed" | "confirmed" | "finalized") {
            bail!("KT_COMMITMENT must be processed, confirmed, or finalized");
        }

        let stream_mode = match env::var("KT_STREAM_MODE")
            .unwrap_or_else(|_| "logs".to_owned())
            .to_ascii_lowercase()
            .as_str()
        {
            "logs" => StreamMode::Logs,
            "transactions" | "transaction" => StreamMode::Transactions,
            _ => bail!("KT_STREAM_MODE must be logs or transactions"),
        };

        let price_watch_seconds =
            parse_u64_alias("KT_PRICE_WATCH_SECONDS", "KT_WATCH_DURATION_SECONDS", 600)?;
        let detailed_watch_seconds = parse_u64("KT_DETAILED_WATCH_SECONDS", 30)?;
        let candidate_detailed_watch_seconds =
            parse_u64("KT_CANDIDATE_DETAILED_WATCH_SECONDS", 120)?;
        if detailed_watch_seconds > price_watch_seconds {
            bail!("KT_DETAILED_WATCH_SECONDS cannot exceed KT_PRICE_WATCH_SECONDS");
        }
        if candidate_detailed_watch_seconds > price_watch_seconds {
            bail!("KT_CANDIDATE_DETAILED_WATCH_SECONDS cannot exceed KT_PRICE_WATCH_SECONDS");
        }
        let control_sample_percent = parse_u64_allow_zero("KT_CONTROL_SAMPLE_PERCENT", 10)?;
        if control_sample_percent > 100 {
            bail!("KT_CONTROL_SAMPLE_PERCENT cannot exceed 100");
        }
        let promotion_multiple_bps = parse_u64("KT_PROMOTION_MULTIPLE_BPS", 14_000)?;
        if promotion_multiple_bps < 10_000 {
            bail!("KT_PROMOTION_MULTIPLE_BPS must be at least 10000 (1.0x)");
        }
        let promotion_detail_seconds = parse_u64("KT_PROMOTION_DETAIL_SECONDS", 30)?;
        if promotion_detail_seconds > price_watch_seconds {
            bail!("KT_PROMOTION_DETAIL_SECONDS cannot exceed KT_PRICE_WATCH_SECONDS");
        }
        let paper_wake_addr = parse_loopback_addr("KT_PAPER_WAKE_ADDR")?;

        Ok(Self {
            websocket_url,
            database_path: env::var("KT_DB_PATH")
                .map(PathBuf::from)
                .unwrap_or_else(|_| PathBuf::from("./data/kill_trenches.sqlite")),
            subscription_accounts,
            commitment,
            stream_mode,
            capture_scope,
            price_watch_seconds,
            detailed_watch_seconds,
            candidate_detailed_watch_seconds,
            control_sample_percent: control_sample_percent as u8,
            promotion_multiple_bps,
            promotion_detail_seconds,
            channel_capacity: parse_usize("KT_CHANNEL_CAPACITY", 10_000)?,
            batch_size: parse_usize("KT_BATCH_SIZE", 250)?,
            paper_wake_addr,
        })
    }
}

fn parse_loopback_addr(name: &str) -> Result<Option<SocketAddr>> {
    let Ok(value) = env::var(name) else {
        return Ok(None);
    };
    let address = value
        .parse::<SocketAddr>()
        .with_context(|| format!("{name} must be an IP socket address such as 127.0.0.1:9471"))?;
    if !address.ip().is_loopback() {
        bail!("{name} must use a loopback address");
    }
    Ok(Some(address))
}

fn parse_u64_alias(primary: &str, legacy: &str, default: u64) -> Result<u64> {
    match env::var(primary) {
        Ok(_) => parse_u64(primary, default),
        Err(_) => parse_u64(legacy, default),
    }
}

fn parse_u64(name: &str, default: u64) -> Result<u64> {
    let value = match env::var(name) {
        Ok(value) => value
            .parse::<u64>()
            .with_context(|| format!("{name} must be a positive integer"))?,
        Err(_) => default,
    };
    if value == 0 {
        bail!("{name} must be greater than zero");
    }
    Ok(value)
}

fn parse_u64_allow_zero(name: &str, default: u64) -> Result<u64> {
    match env::var(name) {
        Ok(value) => value
            .parse::<u64>()
            .with_context(|| format!("{name} must be a non-negative integer")),
        Err(_) => Ok(default),
    }
}

fn parse_addresses(value: &str) -> Result<Vec<String>> {
    let addresses = value
        .split(',')
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(str::to_owned)
        .collect::<Vec<_>>();
    if addresses.is_empty() {
        bail!("KT_PROGRAM_IDS must contain at least one program address");
    }
    Ok(addresses)
}

fn parse_usize(name: &str, default: usize) -> Result<usize> {
    let value = match env::var(name) {
        Ok(value) => value
            .parse::<usize>()
            .with_context(|| format!("{name} must be a positive integer"))?,
        Err(_) => default,
    };
    if value == 0 {
        bail!("{name} must be greater than zero");
    }
    Ok(value)
}
