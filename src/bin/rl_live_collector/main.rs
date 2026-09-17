mod config;
#[path = "../strategy4_live_paper/graduations.rs"]
mod graduations;
mod jupiter;
mod storage;

use std::collections::{HashMap, HashSet, VecDeque};

use anyhow::{Result, bail};
use chrono::{DateTime, Duration as ChronoDuration, Utc};
use config::Config;
use graduations::{GraduatePool, GraduatePoolState, GraduateTrade, GraduateUpdate};
use jupiter::{JupiterClient, TokenSnapshot};
use kill_trenches::bundle_fingerprint::{BundleFingerprint, fetch_bundle_fingerprint};
use reqwest::Client;
use serde::Deserialize;
use storage::Storage;
use tokio::time::{MissedTickBehavior, interval};
use tracing::{error, info, warn};
use tracing_subscriber::EnvFilter;

const WSOL_MINT: &str = "So11111111111111111111111111111111111111112";
const STREAM_FRESHNESS_SECONDS: i64 = 5;
type BundleSender = tokio::sync::mpsc::UnboundedSender<(String, String, std::result::Result<BundlePoint, String>)>;

#[derive(Clone, Debug)]
pub struct GatePoint {
    pub at: DateTime<Utc>,
    pub price_usd: f64,
    pub mcap_usd: f64,
    pub liquidity_usd: f64,
    pub buy_usd: f64,
    pub sell_usd: f64,
    pub buy_share: f64,
}

#[derive(Clone, Debug)]
pub struct BundlePoint {
    pub launch_supply_pct: f64,
    pub remaining_supply_pct: f64,
    pub sold_or_transferred_pct: f64,
    pub wallet_count: usize,
    pub estimator_version: &'static str,
}

#[derive(Debug)]
struct Watch {
    pool: String,
    quote_mint: String,
    supply: f64,
    expires_at: DateTime<Utc>,
    trades: VecDeque<GraduateTrade>,
    pool_state: Option<GraduatePoolState>,
    complete_since: DateTime<Utc>,
    zero_history_before_start: bool,
    dirty: bool,
}

#[derive(Debug)]
struct ActiveCampaign {
    id: String,
    mint: String,
    below_floor_since: Option<DateTime<Utc>>,
    last_meaningful_at: DateTime<Utc>,
    bundle_in_flight: bool,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DexPair {
    chain_id: String,
    dex_id: String,
    pair_address: String,
    base_token: DexToken,
    quote_token: DexToken,
    liquidity: Option<DexLiquidity>,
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
struct DexResponse {
    pairs: Option<Vec<DexPair>>,
}

#[tokio::main]
async fn main() -> Result<()> {
    rustls::crypto::ring::default_provider()
        .install_default()
        .map_err(|_| anyhow::anyhow!("failed to install rustls provider"))?;
    dotenvy::dotenv().ok();
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info")),
        )
        .with_target(false)
        .compact()
        .init();
    if let Err(error) = run().await {
        error!(error=%format!("{error:#}"), "RL live collector failed");
        return Err(error);
    }
    Ok(())
}

async fn run() -> Result<()> {
    let config = Config::from_env()?;
    if let Ok(seconds) = std::env::var("RL_STREAM_PROBE_SECONDS") {
        return probe_stream(&config, seconds.parse()?).await;
    }
    let storage = Storage::open(&config.database_path, &format!("{config:#?}"))?;
    let interrupted = storage.interrupt_open_campaigns()?;
    if interrupted > 0 {
        warn!(
            interrupted,
            "prior incomplete RL campaigns marked invalid after restart"
        );
    }
    let jupiter = JupiterClient::new(&config)?;
    // Network retries must not suspend consumption of the market stream.
    // At most one radar request is in flight; the one-slot result channel
    // provides backpressure rather than accumulating obsolete radar snapshots.
    let (radar_sender, mut radar_updates) = tokio::sync::mpsc::channel(1);
    let mut radar_in_flight = false;
    let (supply_sender, mut supply_updates) = tokio::sync::mpsc::channel(64);
    let mut pending_supplies = HashSet::new();
    let (watch_sender, mut watch_updates) = tokio::sync::mpsc::channel::<(String, GatePoint, Result<Watch>)>(16);
    let mut pending_watches = HashSet::<String>::new();
    let http = Client::builder()
        .timeout(std::time::Duration::from_secs(20))
        .user_agent("kill-trenches-rl-collector/0.1")
        .build()?;
    let (bundle_sender, mut bundle_updates) = tokio::sync::mpsc::unbounded_channel::<(
        String,
        String,
        std::result::Result<BundlePoint, String>,
    )>();
    let now = Utc::now();
    let mut watches = storage
        .unexpired_graduates(now)?
        .into_iter()
        .map(|graduate| {
            (
                graduate.mint,
                Watch {
                    pool: graduate.pool,
                    quote_mint: graduate.quote_mint,
                    supply: graduate.token_supply,
                    expires_at: graduate.expires_at,
                    trades: VecDeque::new(),
                    pool_state: None,
                    complete_since: now,
                    zero_history_before_start: false,
                    dirty: false,
                },
            )
        })
        .collect::<HashMap<_, _>>();
    let (graduate_controller, mut graduate_updates) =
        graduations::spawn(&config, pool_map(&watches, &HashMap::new()))?;
    let mut active = HashMap::<String, ActiveCampaign>::new();
    // A technical restart must not turn the same uninterrupted market move
    // into a second campaign. A mint becomes eligible again only after the
    // complete funnel first observes it as non-qualifying and it later passes.
    let mut qualification_latches = storage.interrupted_campaign_mints()?;
    let mut last_jupiter = HashMap::<String, (f64, Option<u64>)>::new();
    let mut sol_usd = 0.0;
    let mut last_stream_observed_at: Option<DateTime<Utc>> = None;

    let mut radar_tick = interval(config.radar_interval);
    let mut graduate_tick = interval(config.graduate_evaluation_interval);
    let mut maintenance_tick = interval(std::time::Duration::from_secs(1));
    let mut bundle_tick = interval(config.bundle_refresh_interval);
    for ticker in [
        &mut radar_tick,
        &mut graduate_tick,
        &mut maintenance_tick,
        &mut bundle_tick,
    ] {
        ticker.set_missed_tick_behavior(MissedTickBehavior::Skip);
    }
    let mut shutdown = Box::pin(tokio::signal::ctrl_c());
    let mut terminate = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())?;
    info!(database=%config.database_path.display(), min_mcap=config.min_mcap_usd,
        max_mcap=config.max_mcap_usd, min_buy_share=config.min_buy_share,
        "RL live collector started; paper data only, no trade execution");

    let outcome: Result<()> = async {
        loop {
            tokio::select! {
                _ = &mut shutdown => break,
                _ = terminate.recv() => break,
                update = graduate_updates.recv() => {
                    let Some(update) = update else { bail!("LaserStream graduate channel closed") };
                    match update {
                        GraduateUpdate::Graduated(event) => {
                            if event.quote_mint != WSOL_MINT { continue; }
                            if watches.contains_key(&event.mint) { continue; }
                            let now = Utc::now();
                            let expires = now + ChronoDuration::from_std(config.graduate_watch_duration)?;
                            // Zero is an internal pending marker, not an assumed
                            // token supply: gate_from_watch rejects it. Swaps
                            // continue accumulating while RPC resolves supply.
                            storage.record_graduate(&event, now, expires, 0.0)?;
                            watches.insert(event.mint.clone(), Watch {
                                pool: event.pool.clone(), quote_mint: event.quote_mint.clone(), supply: 0.0,
                                expires_at: expires, trades: VecDeque::new(), pool_state: None,
                                complete_since: now, zero_history_before_start: true,
                                dirty: false,
                            });
                            graduate_controller.set_pools(pool_map(&watches, &active));
                            if pending_supplies.len() < 16 {
                                pending_supplies.insert(event.mint.clone());
                                request_supply(&http, &config.helius_rpc_url, &supply_sender,
                                    event.mint, event.pool);
                            }
                        }
                        GraduateUpdate::Market(state, trade) => {
                            // Preserve producer receipt time. FIFO heartbeats
                            // cannot certify later seconds while events queue.
                            if let Some(watch) = watches.get_mut(&state.mint) {
                                watch.dirty = true;
                                watch.pool_state = Some(state.clone());
                                if let Some(event) = trade.as_ref() {
                                    watch.trades.push_back(event.clone());
                                }
                                trim_trades(watch, Utc::now());
                            }
                            if let Some(campaign) = active.get(&state.mint) {
                                if sol_usd > 0.0 {
                                    storage.record_pool_state(&campaign.id, &state, sol_usd)?;
                                    if let Some(event) = trade.as_ref() {
                                        storage.record_swap(&campaign.id, event, sol_usd)?;
                                    }
                                }
                            }
                        }
                        GraduateUpdate::StreamHeartbeat { slot, observed_at, source_created_at } => {
                            last_stream_observed_at = Some(observed_at);
                            // A heartbeat is a causal stream watermark. It must
                            // not advance merely because the process is alive.
                            storage.heartbeat(observed_at, source_created_at, slot, active.len())?;
                        }
                        GraduateUpdate::StreamGap { mints, reason } => {
                            let now = Utc::now();
                            let mut invalidated = 0usize;
                            for mint in mints {
                                if let Some(watch) = watches.get_mut(&mint) {
                                    watch.trades.clear();
                                    watch.pool_state = None;
                                    watch.complete_since = now;
                                    watch.zero_history_before_start = false;
                                    watch.dirty = false;
                                }
                                if let Some(campaign) = active.remove(&mint) {
                                    storage.invalidate_campaign(
                                        &campaign.id, now, "laserstream_data_gap"
                                    )?;
                                    qualification_latches.insert(mint);
                                    invalidated += 1;
                                }
                            }
                            last_stream_observed_at = None;
                            warn!(invalidated, %reason,
                                "LaserStream gap invalidated affected active campaigns");
                        }
                    }
                }
                update = supply_updates.recv() => {
                    let Some((mint, pool, result)) = update else {
                        bail!("supply result channel closed");
                    };
                    pending_supplies.remove(&mint);
                    if let Some(watch) = watches.get_mut(&mint) {
                        match result {
                            Ok(supply) if watch.pool == pool => {
                                watch.supply = supply;
                                watch.dirty = true;
                                storage.update_graduate_supply(&mint, &pool, supply)?;
                            }
                            Ok(_) => {}
                            Err(error) => warn!(%mint, %error,
                                "supply unavailable; graduate remains ineligible rather than guessed"),
                        }
                    }
                }
                update = bundle_updates.recv() => {
                    let Some((campaign_id, mint, result)) = update else { continue };
                    let Some(campaign) = active.get_mut(&mint).filter(|c| c.id == campaign_id) else { continue };
                    campaign.bundle_in_flight = false;
                    match result {
                        Ok(bundle) => storage.record_bundle(&campaign_id, Utc::now(), &bundle)?,
                        Err(error) => warn!(%mint, %error,
                            "bundle refresh failed; prior point retained"),
                    }
                }
                update = watch_updates.recv() => {
                    let Some((mint, gate, result)) = update else { bail!("pool lookup channel closed") };
                    pending_watches.remove(&mint);
                    match result {
                        Ok(watch) => {
                            // A graduation or another discovery source may have
                            // installed the watch while HTTP was outstanding.
                            watches.entry(mint.clone()).or_insert(watch);
                            graduate_controller.set_pools(pool_map(&watches, &active));
                            if !active.contains_key(&mint) && !qualification_latches.contains(&mint) {
                                let watch = &watches[&mint];
                                activate(&config, &http, &storage, &mint, "jupiter_toptrending_5m",
                                    gate, watch, &mut active, sol_usd, &bundle_sender)?;
                                qualification_latches.insert(mint);
                            }
                        }
                        Err(error) => warn!(%mint, %error, "Jupiter pool lookup failed; no campaign opened"),
                    }
                }
                _ = radar_tick.tick(), if !radar_in_flight => {
                    radar_in_flight = true;
                    let client = jupiter.clone();
                    let sender = radar_sender.clone();
                    tokio::spawn(async move {
                        let sol = client.lookup(WSOL_MINT).await;
                        let snapshots = client.trending().await;
                        let _ = sender.send((sol, snapshots)).await;
                    });
                }
                update = radar_updates.recv() => {
                    let Some((sol_result, snapshots_result)) = update else {
                        bail!("radar result channel closed");
                    };
                    radar_in_flight = false;
                    match sol_result {
                        Ok(Some(snapshot)) => {
                            if let Some(sol) = snapshot.usd_price.filter(|value| *value > 0.0) {
                                sol_usd = sol;
                            }
                        }
                        Ok(None) => warn!("Jupiter returned no SOL price; prior price retained"),
                        Err(error) => warn!(%error, "Jupiter SOL lookup failed; prior price retained"),
                    }
                    if sol_usd <= 0.0 { continue; }
                    let snapshots = match snapshots_result {
                        Ok(snapshots) => snapshots,
                        Err(error) => {
                            warn!(%error, "Jupiter trending lookup failed; this radar tick was skipped");
                            continue;
                        }
                    };
                    for snapshot in snapshots {
                        if snapshot.id == WSOL_MINT { continue; }
                        let gate = match gate_from_jupiter(&snapshot) { Some(gate) => gate, None => continue };
                        let qualifies = qualifies(&config, &gate);
                        storage.record_gate(&snapshot.id, "jupiter_toptrending_5m", &gate, qualifies)?;
                        if !qualifies {
                            qualification_latches.remove(&snapshot.id);
                        }
                        let prior = last_jupiter.insert(snapshot.id.clone(), (
                            snapshot.buy_volume(), snapshot.stats5m.as_ref().and_then(|s| s.num_buys)
                        ));
                        let fresh = prior.is_none_or(|(volume, count)| {
                            snapshot.buy_volume() > volume || snapshot.stats5m.as_ref().and_then(|s| s.num_buys) > count
                        });
                        if qualifies && fresh && !active.contains_key(&snapshot.id)
                            && !qualification_latches.contains(&snapshot.id) {
                            if !watches.contains_key(&snapshot.id) {
                                if pending_watches.len() < 16 && pending_watches.insert(snapshot.id.clone()) {
                                    let config = config.clone();
                                    let http = http.clone();
                                    let sender = watch_sender.clone();
                                    tokio::spawn(async move {
                                        let result = fetch_watch(&config, &http, &snapshot).await;
                                        let _ = sender.send((snapshot.id, gate, result)).await;
                                    });
                                }
                                continue;
                            }
                            if let Some(watch) = watches.get(&snapshot.id) {
                                if let Err(error) = activate(&config, &http, &storage, &snapshot.id,
                                    "jupiter_toptrending_5m", gate, watch, &mut active, sol_usd, &bundle_sender) {
                                    warn!(mint=snapshot.id, %error, "Jupiter RL activation rejected");
                                } else {
                                    qualification_latches.insert(snapshot.id.clone());
                                }
                            }
                        }
                    }
                }
                _ = graduate_tick.tick() => {
                    if sol_usd <= 0.0 { continue; }
                    let now = Utc::now();
                    let mints = watches.keys().cloned().collect::<Vec<_>>();
                    for mint in mints {
                        let Some(watch) = watches.get_mut(&mint) else { continue };
                        trim_trades(watch, now);
                        if !watch.dirty || active.contains_key(&mint) { continue; }
                        watch.dirty = false;
                        let Some(gate) = gate_from_watch(watch, now, sol_usd) else { continue };
                        let accepted = qualifies(&config, &gate);
                        storage.record_gate(&mint, "pumpfun_laserstream_24h", &gate, accepted)?;
                        if !accepted {
                            qualification_latches.remove(&mint);
                        } else if !qualification_latches.contains(&mint) {
                            if let Err(error) = activate(&config, &http, &storage, &mint,
                                "pumpfun_laserstream_24h", gate, watch, &mut active, sol_usd, &bundle_sender) {
                                warn!(%mint, %error, "graduate RL activation rejected");
                            } else {
                                qualification_latches.insert(mint.clone());
                            }
                        }
                    }
                }
                _ = maintenance_tick.tick() => {
                    let wall_now = Utc::now();
                    // During a reconnect, apparent inactivity is not market
                    // inactivity. Wait for the SDK's replay to catch up to a
                    // fresh confirmed slot before retiring any campaign.
                    let Some(now) = last_stream_observed_at else { continue };
                    let stream_is_fresh = (0..=STREAM_FRESHNESS_SECONDS * 1_000)
                        .contains(&wall_now.signed_duration_since(now).num_milliseconds());
                    if !stream_is_fresh {
                        continue;
                    }
                    let mut retired = Vec::new();
                    for (mint, campaign) in &mut active {
                        let Some(watch) = watches.get_mut(mint) else { continue };
                        // Do not combine a newer pool state with an older
                        // watermark or retire a newly activated campaign before
                        // that activation is covered by persisted stream progress.
                        if now < campaign.last_meaningful_at
                            || watch.pool_state.as_ref().is_some_and(|state| state.observed_at > now) {
                            continue;
                        }
                        trim_trades(watch, now);
                        let Some(gate) = gate_from_watch(watch, now, sol_usd) else {
                            if now.signed_duration_since(campaign.last_meaningful_at).to_std()? >= config.inactivity_duration {
                                retired.push((mint.clone(), "no_meaningful_volume_for_30m"));
                            }
                            continue;
                        };
                        let meaningful = gate.buy_usd + gate.sell_usd
                            >= config.min_buy_volume_usd.max(config.min_buy_mcap_ratio * gate.mcap_usd);
                        if meaningful { campaign.last_meaningful_at = now; }
                        if gate.mcap_usd < config.below_floor_mcap_usd {
                            let start = campaign.below_floor_since.get_or_insert(now);
                            if now.signed_duration_since(*start).to_std()? >= config.below_floor_duration {
                                retired.push((mint.clone(), "below_70k_for_5m"));
                            }
                        } else { campaign.below_floor_since = None; }
                        if now.signed_duration_since(campaign.last_meaningful_at).to_std()? >= config.inactivity_duration {
                            retired.push((mint.clone(), "no_meaningful_volume_for_30m"));
                        }
                        storage.update_retirement_state(&campaign.id, campaign.below_floor_since,
                            campaign.last_meaningful_at)?;
                    }
                    retired.sort(); retired.dedup_by(|left, right| left.0 == right.0);
                    for (mint, reason) in retired {
                        if let Some(campaign) = active.remove(&mint) {
                            storage.retire(&campaign.id, now, reason)?;
                            qualification_latches.remove(&mint);
                            info!(%mint, campaign_id=campaign.id, reason, "RL campaign retired");
                        }
                    }
                    watches.retain(|mint, watch| watch.expires_at > now || active.contains_key(mint));
                    graduate_controller.set_pools(pool_map(&watches, &active));
                }
                _ = bundle_tick.tick() => {
                    // Retry failed/pending supplies, including watches restored
                    // after a restart. Bound concurrency independently of volume.
                    for (mint, watch) in &watches {
                        if pending_supplies.len() >= 16 { break; }
                        if watch.supply <= 0.0 && pending_supplies.insert(mint.clone()) {
                            request_supply(&http, &config.helius_rpc_url, &supply_sender,
                                mint.clone(), watch.pool.clone());
                        }
                    }
                    for campaign in active.values_mut() {
                        if campaign.bundle_in_flight { continue; }
                        campaign.bundle_in_flight = true;
                        let sender = bundle_sender.clone();
                        let http = http.clone();
                        let rpc_url = config.helius_rpc_url.clone();
                        let campaign_id = campaign.id.clone();
                        let mint = campaign.mint.clone();
                        tokio::spawn(async move {
                            let result = fetch_bundle_fingerprint(&http, &rpc_url, &mint)
                                .await
                                .map(|fingerprint| bundle_point(&fingerprint))
                                .map_err(|error| format!("{error:#}"));
                            let _ = sender.send((campaign_id, mint, result));
                        });
                    }
                }
            }
        }
        Ok(())
    }.await;
    storage.finish_run(if outcome.is_ok() { "stopped" } else { "failed" })?;
    outcome
}

async fn probe_stream(config: &Config, seconds: u64) -> Result<()> {
    if !(1..=60).contains(&seconds) { bail!("stream probe must be 1..60 seconds"); }
    let mut pools = HashMap::new();
    if std::env::var("RL_STREAM_PROBE_USE_WATCHLIST").as_deref() == Ok("1") {
        let database = rusqlite::Connection::open_with_flags(&config.database_path,
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        let mut query = database.prepare(
            "SELECT pool,mint,quote_mint FROM rl_graduates WHERE expires_at>?1 UNION
             SELECT pool,mint,?2 FROM rl_campaigns WHERE status='active'")?;
        let rows = query.query_map(rusqlite::params![Utc::now().to_rfc3339(), WSOL_MINT], |r| {
            Ok((r.get::<_, String>(0)?, GraduatePool { mint: r.get(1)?, quote_mint: r.get(2)? }))
        })?;
        for row in rows { let (pool, descriptor) = row?; pools.insert(pool, descriptor); }
    }
    let initial_pools = pools.len();
    let (_controller, mut updates) = graduations::spawn(config, pools)?;
    let deadline = tokio::time::sleep(std::time::Duration::from_secs(seconds));
    tokio::pin!(deadline);
    let (mut heartbeats, mut gaps, mut markets, mut migrations) = (0, 0, 0, 0);
    let mut gap_reasons = Vec::new();
    let mut source_lags_ms = Vec::new();
    let mut slot_samples = Vec::new();
    let mut max_consumer_lag_ms = 0;
    loop {
        tokio::select! {
            _ = &mut deadline => break,
            update = updates.recv() => match update {
                Some(GraduateUpdate::StreamHeartbeat { slot, observed_at, source_created_at }) => {
                    heartbeats += 1;
                    source_lags_ms.push(observed_at.signed_duration_since(source_created_at).num_milliseconds());
                    if slot_samples.len() < 20 {
                        slot_samples.push(serde_json::json!({"slot": slot,
                            "source_created_at": source_created_at, "received_at": observed_at}));
                    }
                    max_consumer_lag_ms = max_consumer_lag_ms.max(
                        Utc::now().signed_duration_since(observed_at).num_milliseconds());
                }
                Some(GraduateUpdate::StreamGap { reason, .. }) => {
                    gaps += 1;
                    if gap_reasons.len() < 5 { gap_reasons.push(reason); }
                }
                Some(GraduateUpdate::Market(_, _)) => markets += 1,
                Some(GraduateUpdate::Graduated(_)) => migrations += 1,
                None => bail!("probe stream closed"),
            }
        }
    }
    source_lags_ms.sort_unstable();
    println!("{}", serde_json::json!({
        "probe_seconds": seconds, "heartbeats": heartbeats, "gaps": gaps, "gap_reasons": gap_reasons,
        "initial_pools": initial_pools,
        "skip_decode": std::env::var("RL_STREAM_PROBE_SKIP_DECODE").as_deref() == Ok("1"),
        "market_events": markets, "migrations": migrations,
        "max_consumer_lag_ms": max_consumer_lag_ms,
        "source_lag_min_ms": source_lags_ms.first(),
        "source_lag_max_ms": source_lags_ms.last(),
        "source_lag_median_ms": source_lags_ms.get(source_lags_ms.len() / 2),
        "slot_samples": slot_samples,
        "writes_campaigns": false, "trades": false,
    }));
    if heartbeats == 0 || gaps > 0 { bail!("stream probe did not establish uninterrupted freshness"); }
    Ok(())
}

fn request_supply(
    http: &Client,
    rpc: &str,
    sender: &tokio::sync::mpsc::Sender<(String, String, Result<f64>)>,
    mint: String,
    pool: String,
) {
    let http = http.clone();
    let rpc = rpc.to_owned();
    let sender = sender.clone();
    tokio::spawn(async move {
        let result = graduations::fetch_token_supply(&http, &rpc, &mint).await;
        let _ = sender.send((mint, pool, result)).await;
    });
}

fn activate(
    config: &Config,
    http: &Client,
    storage: &Storage,
    mint: &str,
    source: &str,
    gate: GatePoint,
    watch: &Watch,
    active: &mut HashMap<String, ActiveCampaign>,
    sol_usd: f64,
    bundle_sender: &BundleSender,
) -> Result<()> {
    if active.contains_key(mint) {
        return Ok(());
    }
    // Explicit database-only pending marker. No bundle snapshot (and therefore
    // no model-ready state) exists until the asynchronous estimate returns.
    let bundle = BundlePoint {
        launch_supply_pct: 0.0, remaining_supply_pct: 0.0,
        sold_or_transferred_pct: 0.0, wallet_count: 0,
        estimator_version: "pending_not_model_input",
    };
    let id = format!("{}-{}", mint, gate.at.timestamp_millis());
    storage.open_campaign(&id, mint, &watch.pool, source, watch.supply, &gate, &bundle)?;
    if let Some(state) = &watch.pool_state {
        storage.record_pool_state(&id, state, sol_usd)?;
    }
    for trade in watch
        .trades
        .iter()
        .filter(|trade| trade.observed_at >= gate.at)
    {
        storage.record_swap(&id, trade, sol_usd)?;
    }
    active.insert(
        mint.to_owned(),
        ActiveCampaign {
            id: id.clone(),
            mint: mint.to_owned(),
            below_floor_since: None,
            last_meaningful_at: gate.at,
            bundle_in_flight: true,
        },
    );
    let sender = bundle_sender.clone();
    let http = http.clone();
    let rpc = config.helius_rpc_url.clone();
    let bundle_id = id.clone();
    let bundle_mint = mint.to_owned();
    tokio::spawn(async move {
        let result = fetch_bundle_fingerprint(&http, &rpc, &bundle_mint).await
            .map(|fingerprint| bundle_point(&fingerprint))
            .map_err(|error| format!("{error:#}"));
        let _ = sender.send((bundle_id, bundle_mint, result));
    });
    info!(%mint, campaign_id=id, source, mcap=gate.mcap_usd,
        launch_bundle_pct=bundle.launch_supply_pct,
        remaining_bundle_pct=bundle.remaining_supply_pct,
        "RL campaign recording started; bundle lookup pending, not policy-ready");
    Ok(())
}

fn bundle_point(fingerprint: &BundleFingerprint) -> BundlePoint {
    let wallets = fingerprint
        .buys
        .iter()
        .map(|buy| buy.buyer.as_str())
        .collect::<HashSet<_>>();
    let remaining_tokens = fingerprint
        .early_buyers
        .iter()
        .filter(|buyer| wallets.contains(buyer.buyer.as_str()))
        .map(|buyer| buyer.tokens_remaining)
        .sum::<f64>();
    let remaining = if fingerprint.total_supply > 0.0 {
        remaining_tokens / fingerprint.total_supply * 100.0
    } else {
        0.0
    };
    BundlePoint {
        launch_supply_pct: fingerprint.bundled_supply_pct.clamp(0.0, 100.0),
        remaining_supply_pct: remaining.clamp(0.0, fingerprint.bundled_supply_pct),
        sold_or_transferred_pct: (fingerprint.bundled_supply_pct - remaining).max(0.0),
        wallet_count: wallets.len(),
        estimator_version: "launch-slot-known-wallet-v1",
    }
}

fn qualifies(config: &Config, gate: &GatePoint) -> bool {
    gate.mcap_usd >= config.min_mcap_usd
        && gate.mcap_usd <= config.max_mcap_usd
        && gate.buy_usd
            >= config
                .min_buy_volume_usd
                .max(config.min_buy_mcap_ratio * gate.mcap_usd)
        && gate.buy_share >= config.min_buy_share
}

fn gate_from_jupiter(snapshot: &TokenSnapshot) -> Option<GatePoint> {
    let price = snapshot.usd_price.filter(|value| *value > 0.0)?;
    let mcap = snapshot.market_cap().filter(|value| *value > 0.0)?;
    Some(GatePoint {
        at: Utc::now(),
        price_usd: price,
        mcap_usd: mcap,
        liquidity_usd: snapshot.liquidity.unwrap_or(0.0).max(0.0),
        buy_usd: snapshot.buy_volume(),
        sell_usd: snapshot.sell_volume(),
        buy_share: snapshot.buy_share(),
    })
}

fn gate_from_watch(watch: &Watch, now: DateTime<Utc>, sol_usd: f64) -> Option<GatePoint> {
    if !watch.supply.is_finite() || watch.supply <= 0.0 { return None; }
    if !watch.zero_history_before_start
        && now.signed_duration_since(watch.complete_since) < ChronoDuration::minutes(5)
    {
        return None;
    }
    let latest = watch.pool_state.as_ref()?;
    let cutoff = now - ChronoDuration::minutes(5);
    let buy = watch
        .trades
        .iter()
        .filter(|trade| trade.buy && trade.observed_at >= cutoff && trade.observed_at <= now)
        .map(|trade| trade.quote_amount * sol_usd)
        .sum::<f64>();
    let sell = watch
        .trades
        .iter()
        .filter(|trade| !trade.buy && trade.observed_at >= cutoff && trade.observed_at <= now)
        .map(|trade| trade.quote_amount * sol_usd)
        .sum::<f64>();
    let total = buy + sell;
    let price = if latest.token_reserve > 0.0 && latest.quote_reserve > 0.0 {
        latest.quote_reserve / latest.token_reserve * sol_usd
    } else { 0.0 };
    Some(GatePoint {
        at: now,
        price_usd: price,
        mcap_usd: price * watch.supply,
        liquidity_usd: 2.0 * latest.quote_reserve * sol_usd,
        buy_usd: buy,
        sell_usd: sell,
        buy_share: if total > 0.0 { buy / total } else { 0.0 },
    })
}

fn trim_trades(watch: &mut Watch, now: DateTime<Utc>) {
    // Keep modest headroom for a watermark slightly behind wall time. The gate
    // itself selects the exact five-minute interval, including its upper bound.
    let cutoff = now - ChronoDuration::minutes(6);
    while watch
        .trades
        .front()
        .is_some_and(|trade| trade.observed_at < cutoff)
    {
        watch.trades.pop_front();
    }
}

fn pool_map(
    watches: &HashMap<String, Watch>,
    active: &HashMap<String, ActiveCampaign>,
) -> HashMap<String, GraduatePool> {
    let now = Utc::now();
    watches
        .iter()
        .filter(|(mint, watch)| watch.expires_at > now || active.contains_key(*mint))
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

async fn fetch_watch(
    config: &Config,
    http: &Client,
    snapshot: &TokenSnapshot,
) -> Result<Watch> {
    let pool = discover_pool(http, &config.dexscreener_base, &snapshot.id).await?;
    let supply = match (snapshot.market_cap(), snapshot.usd_price) {
        (Some(mcap), Some(price)) if price > 0.0 => mcap / price,
        _ => graduations::fetch_token_supply(http, &config.helius_rpc_url, &snapshot.id).await?,
    };
    Ok(Watch {
            pool,
            quote_mint: WSOL_MINT.into(),
            supply,
            expires_at: Utc::now() + ChronoDuration::from_std(config.graduate_watch_duration)?,
            trades: VecDeque::new(),
            pool_state: None,
            complete_since: Utc::now(),
            zero_history_before_start: false,
            dirty: false,
    })
}

async fn discover_pool(http: &Client, base: &str, mint: &str) -> Result<String> {
    let url = format!("{}/latest/dex/tokens/{}", base.trim_end_matches('/'), mint);
    let response = http
        .get(url)
        .send()
        .await?
        .error_for_status()?
        .json::<DexResponse>()
        .await?;
    response
        .pairs
        .unwrap_or_default()
        .into_iter()
        .filter(|pair| pair.chain_id == "solana")
        .filter(|pair| pair.base_token.address == mint || pair.quote_token.address == mint)
        .filter(|pair| {
            pair.base_token.address == WSOL_MINT || pair.quote_token.address == WSOL_MINT
        })
        // The shared causal decoder currently understands PumpSwap only.
        // Accepting a Raydium pool here would create a subscribed campaign with
        // no decodable swaps, which is worse than explicitly rejecting it.
        .filter(|pair| matches!(pair.dex_id.as_str(), "pumpfun" | "pumpswap"))
        .max_by(|left, right| {
            left.liquidity
                .as_ref()
                .and_then(|v| v.usd)
                .unwrap_or(0.0)
                .total_cmp(&right.liquidity.as_ref().and_then(|v| v.usd).unwrap_or(0.0))
        })
        .map(|pair| pair.pair_address)
        .ok_or_else(|| anyhow::anyhow!("no supported WSOL pool found for {mint}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn supply_lookup_does_not_block_market_consumer() {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let server = tokio::spawn(async move {
            let (mut socket, _) = listener.accept().await.unwrap();
            let mut buffer = [0u8; 4096];
            socket.read(&mut buffer).await.unwrap();
            tokio::time::sleep(std::time::Duration::from_millis(100)).await;
            let body = r#"{"result":{"value":{"uiAmountString":"1000000000"}}}"#;
            let response = format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", body.len(), body);
            socket.write_all(response.as_bytes()).await.unwrap();
        });
        let (sender, mut results) = tokio::sync::mpsc::channel(1);
        request_supply(&Client::new(), &format!("http://{address}"), &sender,
            "mint".into(), "pool".into());
        // A queued market event can be consumed before the RPC completes.
        let (market_sender, mut market) = tokio::sync::mpsc::channel(1);
        market_sender.send(42).await.unwrap();
        assert_eq!(market.recv().await, Some(42));
        assert!(results.try_recv().is_err());
        let (mint, pool, result) = tokio::time::timeout(
            std::time::Duration::from_secs(2), results.recv()).await.unwrap().unwrap();
        assert_eq!((mint.as_str(), pool.as_str()), ("mint", "pool"));
        assert_eq!(result.unwrap(), 1_000_000_000.0);
        server.await.unwrap();
    }

    #[test]
    fn activation_gate_is_exactly_the_agreed_permissive_funnel() {
        let mut config = Config {
            helius_wss_url: String::new(),
            helius_rpc_url: String::new(),
            database_path: "x".into(),
            jupiter_base: String::new(),
            jupiter_api_key: None,
            dexscreener_base: String::new(),
            radar_interval: std::time::Duration::from_secs(30),
            graduate_evaluation_interval: std::time::Duration::from_secs(120),
            bundle_refresh_interval: std::time::Duration::from_secs(60),
            graduate_watch_duration: std::time::Duration::from_secs(86_400),
            min_mcap_usd: 120_000.0,
            max_mcap_usd: 7_000_000.0,
            min_buy_volume_usd: 10_000.0,
            min_buy_mcap_ratio: 0.005,
            min_buy_share: 0.48,
            below_floor_mcap_usd: 70_000.0,
            below_floor_duration: std::time::Duration::from_secs(300),
            inactivity_duration: std::time::Duration::from_secs(1_800),
        };
        let mut gate = GatePoint {
            at: Utc::now(),
            price_usd: 1.0,
            mcap_usd: 120_000.0,
            liquidity_usd: 1.0,
            buy_usd: 10_000.0,
            sell_usd: 10_000.0,
            buy_share: 0.5,
        };
        assert!(qualifies(&config, &gate));
        gate.buy_share = 0.479;
        assert!(!qualifies(&config, &gate));
        gate.buy_share = 0.5;
        gate.mcap_usd = 3_000_000.0;
        gate.buy_usd = 14_999.0;
        assert!(!qualifies(&config, &gate));
        gate.buy_usd = 15_000.0;
        assert!(qualifies(&config, &gate));
        config.max_mcap_usd = 2_000_000.0;
        assert!(!qualifies(&config, &gate));
    }
}
