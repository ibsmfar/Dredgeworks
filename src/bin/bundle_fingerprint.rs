use std::{env, time::Duration};

use anyhow::{Context, Result, bail};
use kill_trenches::bundle_fingerprint::{
    fetch_bundle_fingerprint, fetch_initial_bundle_fingerprint,
};
use reqwest::Client;
use url::Url;

#[tokio::main]
async fn main() -> Result<()> {
    dotenvy::dotenv().ok();
    let mint = env::args()
        .nth(1)
        .context("usage: bundle-fingerprint MINT [--json]")?;
    let json_output = env::args().any(|argument| argument == "--json");
    let rpc_url = helius_rpc_url()?;
    let http = Client::builder()
        .timeout(Duration::from_secs(10))
        .build()
        .context("failed to build HTTP client")?;
    let initial_only = env::args().any(|argument| argument == "--initial-only");
    let fingerprint = if initial_only {
        fetch_initial_bundle_fingerprint(&http, &rpc_url, &mint).await?
    } else {
        fetch_bundle_fingerprint(&http, &rpc_url, &mint).await?
    };

    if json_output {
        println!("{}", serde_json::to_string_pretty(&fingerprint)?);
        return Ok(());
    }

    println!("mint: {}", fingerprint.mint);
    println!("creation_slot: {}", fingerprint.creation_slot);
    println!("creation_tx: {}", fingerprint.creation_signature);
    println!(
        "creation_buy: {:.2}% of supply",
        fingerprint.creation_buy_supply_pct
    );
    println!(
        "bundled_supply: {:.2}% ({} buyers across {} consecutive transactions)",
        fingerprint.bundled_supply_pct,
        fingerprint.bundled_buyers,
        fingerprint.bundled_transactions
    );
    println!(
        "bundle_sequence_complete: {}",
        fingerprint.bundle_sequence_complete
    );
    println!(
        "early_launch_snapshot: {:.2}% ({} buyers, {} buy transactions; target={}s)",
        fingerprint.early_cohort_supply_pct,
        fingerprint.early_cohort_buyers,
        fingerprint.early_cohort_transactions,
        fingerprint.early_window_seconds
    );
    println!(
        "early_cohort_remaining: {:.2}% ({:.1}% of launch-snapshot inventory)",
        fingerprint.early_cohort_remaining_supply_pct, fingerprint.early_cohort_retention_pct
    );
    println!(
        "scan: {} accounts; observed={}s/{}s; window_complete={}; truncated={}; runtime={}ms",
        fingerprint.early_accounts_checked,
        fingerprint.early_window_observed_seconds,
        fingerprint.early_window_seconds,
        fingerprint.early_window_complete,
        fingerprint.early_accounts_truncated,
        fingerprint.runtime_ms
    );
    for buy in &fingerprint.buys {
        println!(
            "  tx_index={} buyer={} supply={:.2}%{}",
            buy.transaction_index,
            buy.buyer,
            buy.supply_pct,
            if buy.is_creation_transaction {
                " [creation]"
            } else {
                ""
            }
        );
    }
    Ok(())
}

fn helius_rpc_url() -> Result<String> {
    if let Ok(rpc_url) = env::var("HELIUS_RPC_URL") {
        return Ok(rpc_url);
    }
    let websocket_url =
        env::var("SOLANA_WSS_URL").context("HELIUS_RPC_URL or SOLANA_WSS_URL is required")?;
    let mut url = Url::parse(&websocket_url).context("SOLANA_WSS_URL is invalid")?;
    let scheme = match url.scheme() {
        "wss" => "https",
        "ws" => "http",
        "https" | "http" => return Ok(websocket_url),
        scheme => bail!("unsupported RPC URL scheme: {scheme}"),
    };
    url.set_scheme(scheme)
        .map_err(|_| anyhow::anyhow!("failed to convert WebSocket RPC URL"))?;
    Ok(url.to_string())
}
