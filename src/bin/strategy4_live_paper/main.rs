mod config;
mod engine;
mod helius;
mod jupiter;
mod model;
mod report;
mod storage;

use anyhow::{Context, Result, bail};
use chrono::{Duration as ChronoDuration, Utc};
use config::Config;
use engine::Engine;
use jupiter::JupiterClient;
use kill_trenches::bundle_fingerprint::{BundleFingerprint, fetch_bundle_fingerprint};
use storage::Storage;
use tokio::sync::mpsc;
use tokio::time::{MissedTickBehavior, interval};
use tracing::{error, info, warn};
use tracing_subscriber::EnvFilter;

struct FingerprintUpdate {
    episode_id: i64,
    mint: String,
    result: std::result::Result<BundleFingerprint, String>,
}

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

    if let Err(error) = run().await {
        error!(error = %format!("{error:#}"), "Strategy 4 stopped with a fatal error");
        eprintln!("Strategy 4 failed:\n{error:#}");
        return Err(error);
    }
    Ok(())
}

async fn run() -> Result<()> {
    let config = Config::from_env().context("invalid Strategy 4 configuration")?;
    let mut storage = Storage::open(
        &config.database_path,
        &format!("{config:#?}"),
        config.starting_balance_usd,
    )?;
    let client = JupiterClient::new(&config)?;
    let fingerprint_http = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(5))
        .build()
        .context("failed to build bundle-fingerprint HTTP client")?;
    let (fingerprint_tx, mut fingerprint_updates) = mpsc::unbounded_channel::<FingerprintUpdate>();
    let mut engine = Engine::new(config.clone());
    let (flow_controller, mut flow_updates) = helius::spawn(&config);
    let mut radar_ticker = interval(config.poll_interval);
    let mut maintenance_ticker = interval(std::time::Duration::from_secs(1));
    let mut observer_ticker = interval(config.observer_interval);
    radar_ticker.set_missed_tick_behavior(MissedTickBehavior::Skip);
    maintenance_ticker.set_missed_tick_behavior(MissedTickBehavior::Skip);
    observer_ticker.set_missed_tick_behavior(MissedTickBehavior::Skip);
    // Keep one signal future alive for the entire run. Recreating it each pulse
    // can miss Ctrl-C while the selected polling branch is doing network work.
    let mut shutdown = Box::pin(tokio::signal::ctrl_c());

    info!(
        run_id = storage.run_id,
        database = %config.database_path.display(),
        radar_seconds = config.poll_interval.as_secs(),
        radar_limit = config.radar_limit,
        discovery_pulses = config.entry_profiles[0].discovery_pulses,
        min_entry_mcap_usd = config.min_entry_mcap_usd,
        max_entry_mcap_usd = config.max_entry_mcap_usd,
        max_candidate_mcap_usd = config.max_candidate_mcap_usd,
        discovery_min_buy_mcap_ratio = config.discovery_min_buy_mcap_ratio,
        notional_usd = config.notional_usd,
        starting_balance_usd = config.starting_balance_usd,
        compound_portfolio_after_probe = config.compound_portfolio_after_probe,
        compound_scale_liquidity_fraction = config.compound_scale_liquidity_fraction,
        max_candidates = config.max_exact_candidates,
        "starting Strategy 4 HELIUS-EVENT LIVE PAPER ONLY"
    );

    let outcome: Result<()> = async {
      loop {
        tokio::select! {
            _ = &mut shutdown => {
                info!("shutdown requested");
                break;
            }
            update = flow_updates.recv() => {
                let Some(update) = update else {
                    bail!("Helius exact-flow channel closed unexpectedly");
                };
                let mut updates = vec![update];
                while updates.len() < 10_000 {
                    match flow_updates.try_recv() {
                        Ok(update) => updates.push(update),
                        Err(_) => break,
                    }
                }
                engine.ingest_flow_updates(updates, &storage)?;
                flow_controller.sync_candidates(engine.active_candidate_specs());
            }
            update = fingerprint_updates.recv() => {
                let Some(update) = update else {
                    bail!("bundle-fingerprint result channel closed unexpectedly");
                };
                match update.result {
                    Ok(fingerprint) => {
                        storage.record_candidate_fingerprint(update.episode_id, &fingerprint)?;
                        info!(
                            mint = update.mint,
                            initial_bundled_supply_pct = fingerprint.bundled_supply_pct,
                            early_cohort_supply_pct = fingerprint.early_cohort_supply_pct,
                            remaining_bundled_supply_pct = fingerprint.early_cohort_remaining_supply_pct,
                            runtime_ms = fingerprint.runtime_ms,
                            "candidate bundle fingerprint recorded"
                        );
                    }
                    Err(detail) => {
                        storage.record_candidate_fingerprint_error(update.episode_id, &detail)?;
                        warn!(mint = update.mint, error = %detail, "candidate bundle fingerprint failed");
                    }
                }
            }
            _ = radar_ticker.tick() => {
                let trending = match client.trending(config.radar_limit).await {
                    Ok(trending) => trending,
                    Err(error) => {
                        warn!(
                            error = %format!("{error:#}"),
                            "Jupiter discovery radar pulse skipped after retries; exact-flow monitoring remains active"
                        );
                        continue;
                    }
                };

                let pulse = engine.next_pulse();
                let now = Utc::now();
                if let Err(error) = storage.record_radar_pulse(pulse, now, &trending) {
                    return Err(error).context("failed to persist radar pulse");
                }
                storage.record_coin_observations(now, "radar", &trending)?;
                engine
                    .process_radar(now, &trending, &storage)
                    .context("paper engine failed to process radar pulse")?;
                for request in engine.drain_fingerprint_requests() {
                    let http = fingerprint_http.clone();
                    let rpc_url = config.helius_rpc_url.clone();
                    let updates = fingerprint_tx.clone();
                    tokio::spawn(async move {
                        let result = fetch_bundle_fingerprint(&http, &rpc_url, &request.mint)
                            .await
                            .map_err(|error| format!("{error:#}"));
                        let _ = updates.send(FingerprintUpdate {
                            episode_id: request.episode_id,
                            mint: request.mint,
                            result,
                        });
                    });
                }
                flow_controller.sync_candidates(engine.active_candidate_specs());
                if let Err(error) = report::write_live_status(
                    &storage, &config, pulse, now, flow_controller.telemetry()
                ) {
                    warn!(error = %format!("{error:#}"), "failed to refresh compact live status");
                }

                let leader = trending.first().map(|token| token.label()).unwrap_or("none");
                let flow = flow_controller.telemetry();
                if flow.estimated_credits() >= config.max_helius_credits {
                    bail!(
                        "Helius streaming credit ceiling reached: {:.1} >= {:.1}",
                        flow.estimated_credits(),
                        config.max_helius_credits,
                    );
                }
                info!(
                    pulse,
                    radar_tokens = trending.len(),
                    leader,
                    exact_flow_messages = flow.messages,
                    exact_flow_mb = flow.bytes as f64 / 1_000_000.0,
                    estimated_helius_credits = flow.estimated_credits(),
                    "radar pulse"
                );

                if pulse.is_multiple_of(120) {
                    let cutoff = now - ChronoDuration::from_std(config.radar_retention)?;
                    let deleted = storage.prune_radar_before(cutoff)?;
                    if deleted > 0 {
                        info!(deleted_pulses = deleted, "pruned old raw radar observations");
                    }
                }
            }
            _ = maintenance_ticker.tick() => {
                engine
                    .process_maintenance(Utc::now(), &storage)
                    .context("candidate maintenance failed")?;
                flow_controller.sync_candidates(engine.active_candidate_specs());
            }
            _ = observer_ticker.tick() => {
                let batch = engine.observer_batch(Utc::now(), config.observer_batch_size);
                if batch.is_empty() {
                    continue;
                }
                match client.lookup_many(&batch).await {
                    Ok(tokens) => {
                        storage.record_coin_observations(Utc::now(), "observer", &tokens)?;
                    }
                    Err(error) => {
                        warn!(%error, requested = batch.len(), "observer-path refresh failed");
                    }
                }
            }
        }
      }
      Ok(())
    }.await;

    match outcome {
        Ok(()) => {
            if let Err(error) = report::write_reports(
                &storage,
                &config,
                engine.pulse(),
                Utc::now(),
                flow_controller.telemetry(),
            ) {
                warn!(error = %format!("{error:#}"), "failed to write final report");
            }
            storage.finish("stopped")?;
            for profile in engine.variant_profiles() {
                let (trades, pnl) = storage.totals(profile.id)?;
                info!(
                    profile = profile.name,
                    closed_trades = trades,
                    pnl_usd = pnl,
                    "paper totals"
                );
            }
            Ok(())
        }
        Err(error) => {
            let detail = format!("{error:#}");
            if let Err(storage_error) = storage.finish_error(&detail) {
                error!(error = %format!("{storage_error:#}"), "failed to persist fatal error");
            }
            Err(error)
        }
    }
}
