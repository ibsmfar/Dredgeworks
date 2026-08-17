use std::{collections::HashSet, env, fs, net::SocketAddr, path::PathBuf};

use anyhow::{Context, Result, bail};
use url::Url;

#[derive(Clone, Debug)]
pub struct Config {
    pub websocket_url: String,
    pub database_path: PathBuf,
    pub wallets: Vec<String>,
    pub commitment: String,
    pub channel_capacity: usize,
    pub paper_wake_addr: Option<SocketAddr>,
}

impl Config {
    pub fn from_env() -> Result<Self> {
        let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        let repository_dir = manifest_dir
            .parent()
            .context("watcher must live directly under the repository root")?;

        // Reuse the repository's private Helius endpoint without copying its API key.
        dotenvy::from_path(repository_dir.join(".env")).ok();

        let websocket_url = env::var("SOLANA_WSS_URL")
            .context("SOLANA_WSS_URL is required in the repository .env")?;
        let parsed = Url::parse(&websocket_url).context("SOLANA_WSS_URL is not a valid URL")?;
        if !matches!(parsed.scheme(), "ws" | "wss") {
            bail!("SOLANA_WSS_URL must use ws:// or wss://");
        }

        let wallet_path = env::var("WATCHER_WALLETS_FILE")
            .map(PathBuf::from)
            .unwrap_or_else(|_| manifest_dir.join("wallets.txt"));
        let wallets = read_wallets(&wallet_path)?;

        let commitment = env::var("WATCHER_COMMITMENT").unwrap_or_else(|_| "confirmed".into());
        if !matches!(commitment.as_str(), "processed" | "confirmed" | "finalized") {
            bail!("WATCHER_COMMITMENT must be processed, confirmed, or finalized");
        }

        let database_path = env::var("WATCHER_DB_PATH")
            .map(PathBuf::from)
            .unwrap_or_else(|_| repository_dir.join("data/watcher.sqlite"));
        let channel_capacity = env::var("WATCHER_CHANNEL_CAPACITY")
            .unwrap_or_else(|_| "10000".into())
            .parse::<usize>()
            .context("WATCHER_CHANNEL_CAPACITY must be a positive integer")?;
        if channel_capacity == 0 {
            bail!("WATCHER_CHANNEL_CAPACITY must be greater than zero");
        }
        let paper_wake_addr = match env::var("KT_PAPER_WAKE_ADDR") {
            Ok(value) => {
                let address = value.parse::<SocketAddr>().context(
                    "KT_PAPER_WAKE_ADDR must be an IP socket address such as 127.0.0.1:9471",
                )?;
                if !address.ip().is_loopback() {
                    bail!("KT_PAPER_WAKE_ADDR must use a loopback address");
                }
                Some(address)
            }
            Err(_) => None,
        };

        Ok(Self {
            websocket_url,
            database_path,
            wallets,
            commitment,
            channel_capacity,
            paper_wake_addr,
        })
    }
}

fn read_wallets(path: &PathBuf) -> Result<Vec<String>> {
    let contents = fs::read_to_string(path)
        .with_context(|| format!("could not read wallet list {}", path.display()))?;
    let mut seen = HashSet::new();
    let mut wallets = Vec::new();

    for (line_number, line) in contents.lines().enumerate() {
        let address = line.split('#').next().unwrap_or_default().trim();
        if address.is_empty() {
            continue;
        }
        let bytes = bs58::decode(address)
            .into_vec()
            .with_context(|| format!("invalid base58 wallet on line {}", line_number + 1))?;
        if bytes.len() != 32 {
            bail!(
                "wallet on line {} decodes to {} bytes instead of 32",
                line_number + 1,
                bytes.len()
            );
        }
        if seen.insert(address.to_owned()) {
            wallets.push(address.to_owned());
        }
    }

    if wallets.is_empty() {
        bail!("wallet list is empty");
    }
    Ok(wallets)
}
