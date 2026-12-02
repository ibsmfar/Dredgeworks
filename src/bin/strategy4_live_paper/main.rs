#![allow(dead_code)]

mod config;
mod engine;
mod graduations;
mod helius;
mod jupiter;
mod model;
mod report;
mod storage;

use std::collections::{HashMap, VecDeque};

use anyhow::{Context, Result, bail};
use chrono::{DateTime, Duration as ChronoDuration, Utc};
use config::Config;
use engine::Engine;
use graduations::{GraduatePool, GraduateTrade, GraduateUpdate};
use jupiter::JupiterClient;
use kill_trenches::bundle_fingerprint::{BundleFingerprint, fetch_bundle_fingerprint};
use model::{TokenSnapshot, WindowStats};
use storage::Storage;
use tokio::sync::mpsc;
use tokio::time::{MissedTickBehavior, interval};
use tracing::{error, info, warn};
use tracing_subscriber::EnvFilter;

const WSOL_MINT: &str = "So11111111111111111111111111111111111111112";

struct FingerprintUpdate {
    episode_id: i64,
    mint: String,
    result: std::result::Result<BundleFingerprint, String>,
}

struct GraduateWatch {
    pool: String,
    quote_mint: String,
    token_supply: f64,
    expires_at: DateTime<Utc>,
    trades: VecDeque<GraduateTrade>,
    dirty: bool,
}

impl GraduateWatch {
    fn snapshot(&mut self, mint: &str, now: DateTime<Utc>, sol_usd: f64) -> Option<TokenSnapshot> {
        let cutoff = now - ChronoDuration::minutes(5);
        self.trades.retain(|trade| trade.observed_at >= cutoff);
        let latest = self.trades.back()?;
        let first = self.trades.front()?;
        let buy_volume = self
            .trades
            .iter()
            .filter(|trade| trade.buy)
            .map(|trade| trade.quote_amount * sol_usd)
            .sum::<f64>();
        let sell_volume = self
            .trades
            .iter()
            .filter(|trade| !trade.buy)
            .map(|trade| trade.quote_amount * sol_usd)
            .sum::<f64>();
        let price_usd = latest.price_quote * sol_usd;
        let price_change = (first.price_quote > 0.0)
            .then_some((latest.price_quote / first.price_quote - 1.0) * 100.0);
        Some(TokenSnapshot {
            id: mint.to_owned(),
            name: None,
            symbol: None,
            usd_price: Some(price_usd),
            mcap: Some(price_usd * self.token_supply),
            fdv: Some(price_usd * self.token_supply),
            liquidity: Some(latest.liquidity_quote * sol_usd),
            organic_score: None,
            audit: None,
            stats5m: Some(WindowStats {
                price_change,
                buy_volume: Some(buy_volume),
                sell_volume: Some(sell_volume),
                num_buys: Some(self.trades.iter().filter(|trade| trade.buy).count() as u64),
                ..WindowStats::default()
            }),
            stats1h: None,
            stats24h: None,
            discovery_source: "pumpfun_laserstream_24h".into(),
        })
    }
}

fn graduate_pool_map(
    watches: &HashMap<String, GraduateWatch>,
    now: DateTime<Utc>,
) -> HashMap<String, GraduatePool> {
    watches
        .iter()
        .filter(|(_, watch)| watch.expires_at > now)
        .map(|(mint, watch)| {
            (
                watch.pool.clone(),
                GraduatePool {
                    mint: mint.clone(),
                    quote_mint: watch.quote_mint.clone(),
                },
            )
        })
        .collect()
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
    engine
        .restore_collection_campaigns(&storage)
        .context("failed to restore collection campaign locks")?;
    engine
        .restore_outcome_watches(Utc::now(), &storage)
        .context("failed to restore pending 30-minute outcome watches")?;
    let mut graduate_watch = storage
        .load_active_pumpfun_graduates(Utc::now())?
        .into_iter()
        .filter(|graduate| graduate.quote_mint == WSOL_MINT)
        .map(|graduate| {
            (
                graduate.mint,
                GraduateWatch {
                    pool: graduate.pool,
                    quote_mint: graduate.quote_mint,
                    token_supply: graduate.token_supply,
                    expires_at: graduate.expires_at,
                    trades: VecDeque::new(),
                    dirty: false,
                },
            )
        })
        .collect::<HashMap<_, _>>();
    let initial_graduate_pools = graduate_pool_map(&graduate_watch, Utc::now());
    let (graduate_controller, mut graduation_updates) =
        graduations::spawn(&config, initial_graduate_pools)?;
    let (flow_controller, mut flow_updates) = helius::spawn(&config);
    let mut radar_ticker = interval(config.poll_interval);
    let mut maintenance_ticker = interval(std::time::Duration::from_secs(1));
    let mut observer_ticker = interval(config.observer_interval);
    let mut graduate_ticker = interval(config.graduate_evaluation_interval);
    radar_ticker.set_missed_tick_behavior(MissedTickBehavior::Skip);
    maintenance_ticker.set_missed_tick_behavior(MissedTickBehavior::Skip);
    observer_ticker.set_missed_tick_behavior(MissedTickBehavior::Skip);
    graduate_ticker.set_missed_tick_behavior(MissedTickBehavior::Skip);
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
                        let quarantined = engine.apply_candidate_fingerprint_quarantine(
                            Utc::now(),
                            update.episode_id,
                            &update.mint,
                            &fingerprint,
                            &storage,
                        )?;
                        if quarantined {
                            flow_controller.sync_candidates(engine.active_candidate_specs());
                        }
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
            update = graduation_updates.recv() => {
                let Some(update) = update else {
                    bail!("Pump.fun graduation channel closed unexpectedly");
                };
                match update {
                    GraduateUpdate::Graduated(update) => {
                        let now = Utc::now();
                        if update.quote_mint != WSOL_MINT {
                            warn!(
                                mint = update.mint,
                                quote_mint = update.quote_mint,
                                "non-WSOL Pump.fun graduate ignored because SOL conversion would be invalid"
                            );
                            continue;
                        }
                        let token_supply = match graduations::fetch_token_supply(
                            &fingerprint_http, &config.helius_rpc_url, &update.mint
                        ).await {
                            Ok(supply) => supply,
                            Err(error) => {
                                warn!(mint=update.mint, %error, "token supply lookup failed; using Pump.fun default supply");
                                1_000_000_000.0
                            }
                        };
                        let expires_at = storage.record_pumpfun_graduate(
                            &update, now, config.graduate_watch_duration, token_supply
                        )?;
                        if expires_at > now {
                            graduate_watch.insert(update.mint.clone(), GraduateWatch {
                                pool: update.pool.clone(),
                                quote_mint: update.quote_mint.clone(),
                                token_supply,
                                expires_at,
                                trades: VecDeque::new(),
                                dirty: false,
                            });
                            graduate_controller.set_pools(graduate_pool_map(&graduate_watch, now));
                        }
                        info!(
                            mint = update.mint,
                            pool = update.pool,
                            expires_at = %expires_at,
                            "new Pump.fun graduate added to 24-hour LaserStream watch"
                        );
                    }
                    GraduateUpdate::Market(_, Some(trade)) => {
                        if let Some(watch) = graduate_watch.get_mut(&trade.mint)
                            && watch.expires_at > trade.observed_at
                        {
                            watch.dirty = true;
                            watch.trades.push_back(trade);
                        }
                    }
                    GraduateUpdate::Market(_, None) | GraduateUpdate::StreamHeartbeat { .. } => {}
                    GraduateUpdate::StreamGap { mints, reason } => {
                        for mint in mints {
                            if let Some(watch) = graduate_watch.get_mut(&mint) {
                                watch.trades.clear();
                                watch.dirty = false;
                            }
                        }
                        warn!(%reason, "graduate watch history cleared after stream gap");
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
                if !config.collection_only {
                    storage.record_coin_observations(now, "radar", &trending)?;
                }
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
            _ = graduate_ticker.tick(), if config.monitor_pumpfun_graduates => {
                let now = Utc::now();
                let before = graduate_watch.len();
                graduate_watch.retain(|_, watch| watch.expires_at > now);
                if graduate_watch.len() != before {
                    graduate_controller.set_pools(graduate_pool_map(&graduate_watch, now));
                }
                let dirty = graduate_watch.values().any(|watch| watch.dirty);
                if !dirty {
                    continue;
                }
                let sol_price = match client.lookup_many(&[WSOL_MINT.to_owned()]).await {
                    Ok(tokens) => tokens.into_iter().find(|token| token.id == WSOL_MINT)
                        .and_then(|token| token.usd_price).filter(|price| *price > 0.0),
                    Err(error) => {
                        warn!(%error, "shared SOL/USD refresh failed; graduate evaluation deferred");
                        None
                    }
                };
                let Some(sol_price) = sol_price else { continue };
                let pulse = engine.next_pulse();
                let mut snapshots = Vec::new();
                for (mint, watch) in &mut graduate_watch {
                    if !watch.dirty { continue }
                    if let Some(snapshot) = watch.snapshot(mint, now, sol_price) {
                        storage.record_graduate_gate_snapshot(pulse, now, &snapshot)?;
                        snapshots.push(snapshot);
                    }
                    watch.dirty = false;
                }
                if snapshots.is_empty() { continue }
                storage.record_radar_pulse(pulse, now, &snapshots)?;
                engine.process_radar(now, &snapshots, &storage)
                    .context("paper engine failed to process LaserStream graduate pulse")?;
                for request in engine.drain_fingerprint_requests() {
                    let http = fingerprint_http.clone();
                    let rpc_url = config.helius_rpc_url.clone();
                    let updates = fingerprint_tx.clone();
                    tokio::spawn(async move {
                        let result = fetch_bundle_fingerprint(&http, &rpc_url, &request.mint)
                            .await.map_err(|error| format!("{error:#}"));
                        let _ = updates.send(FingerprintUpdate {
                            episode_id: request.episode_id,
                            mint: request.mint,
                            result,
                        });
                    });
                }
                flow_controller.sync_candidates(engine.active_candidate_specs());
                info!(pulse, evaluated_graduates=snapshots.len(), sol_price,
                    "two-minute LaserStream graduate funnel evaluation");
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
                        let source = if config.collection_only {
                            "outcome_1m"
                        } else {
                            "observer"
                        };
                        storage.record_coin_observations(Utc::now(), source, &tokens)?;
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
