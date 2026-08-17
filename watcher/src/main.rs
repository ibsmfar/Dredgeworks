mod config;
mod model;
mod storage;
mod stream;

use anyhow::Result;
use tokio::sync::{mpsc, watch};
use tracing::{error, info};
use tracing_subscriber::EnvFilter;

use config::Config;

#[tokio::main]
async fn main() -> Result<()> {
    rustls::crypto::ring::default_provider()
        .install_default()
        .map_err(|_| anyhow::anyhow!("failed to install the rustls crypto provider"))?;
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info")),
        )
        .with_target(false)
        .compact()
        .init();

    let config = Config::from_env()?;
    info!(
        database = %config.database_path.display(),
        wallets = config.wallets.len(),
        commitment = %config.commitment,
        "starting independent wallet watcher"
    );

    let (event_tx, event_rx) = mpsc::channel(config.channel_capacity);
    let writer = storage::spawn_writer(
        config.database_path.clone(),
        config.wallets.clone(),
        config.commitment.clone(),
        config.paper_wake_addr,
        event_rx,
    );
    let (shutdown_tx, shutdown_rx) = watch::channel(false);
    let stream_config = config.clone();
    let stream_task =
        tokio::spawn(async move { stream::run(stream_config, event_tx, shutdown_rx).await });

    tokio::signal::ctrl_c().await?;
    info!("shutdown requested; draining wallet transactions");
    let _ = shutdown_tx.send(true);

    match stream_task.await {
        Ok(Ok(())) => {}
        Ok(Err(error)) => error!(%error, "wallet stream stopped with an error"),
        Err(error) => error!(%error, "wallet stream task failed"),
    }
    let stats = writer.await??;
    info!(
        received = stats.received,
        inserted = stats.inserted,
        duplicates = stats.duplicates,
        wallet_matches = stats.wallet_matches,
        known_pnl_events = stats.known_pnl_events,
        "wallet watcher stopped cleanly"
    );
    Ok(())
}
