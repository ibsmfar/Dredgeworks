mod collector;
mod config;
mod decoder;
mod model;
mod storage;

use anyhow::Result;
use config::Config;
use tokio::sync::{mpsc, watch};
use tracing::{error, info};
use tracing_subscriber::EnvFilter;

#[tokio::main]
async fn main() -> Result<()> {
    rustls::crypto::ring::default_provider()
        .install_default()
        .map_err(|_| anyhow::anyhow!("failed to install the rustls crypto provider"))?;

    dotenvy::dotenv().ok();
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
        capture_scope = %config.capture_scope,
        subscription_accounts = ?config.subscription_accounts,
        commitment = %config.commitment,
        stream_mode = %config.stream_mode,
        price_watch_seconds = config.price_watch_seconds,
        detailed_watch_seconds = config.detailed_watch_seconds,
        candidate_detailed_watch_seconds = config.candidate_detailed_watch_seconds,
        control_sample_percent = config.control_sample_percent,
        promotion_multiple = config.promotion_multiple_bps as f64 / 10_000.0,
        promotion_detail_seconds = config.promotion_detail_seconds,
        "starting collector"
    );

    let (event_tx, event_rx) = mpsc::channel(config.channel_capacity);
    let (discovered_mint_tx, discovered_mint_rx) = mpsc::unbounded_channel();
    let mint_sender = config
        .capture_scope
        .tracks_new_mints()
        .then_some(discovered_mint_tx);
    let writer = storage::spawn_writer(
        config.database_path.clone(),
        config.batch_size,
        config.capture_scope,
        config.commitment.clone(),
        config.paper_wake_addr,
        config.price_watch_seconds,
        mint_sender,
        event_rx,
    );

    let (shutdown_tx, shutdown_rx) = watch::channel(false);
    let collector_config = config.clone();
    let collector_task = tokio::spawn(async move {
        collector::run(collector_config, event_tx, discovered_mint_rx, shutdown_rx).await
    });

    tokio::signal::ctrl_c().await?;
    info!("shutdown requested; draining queued transactions");
    let _ = shutdown_tx.send(true);

    match collector_task.await {
        Ok(Ok(())) => {}
        Ok(Err(error)) => error!(%error, "collector stopped with an error"),
        Err(error) => error!(%error, "collector task failed"),
    }

    let stats = writer.await??;
    info!(
        received = stats.received,
        inserted = stats.inserted,
        duplicates = stats.duplicates,
        decoded_events = stats.decoded_events,
        decode_warnings = stats.decode_warnings,
        curve_updates = stats.curve_updates,
        curve_decode_warnings = stats.curve_decode_warnings,
        "collector stopped cleanly"
    );
    Ok(())
}
