use std::collections::{HashMap, HashSet, VecDeque};

use anyhow::Result;
use chrono::{DateTime, Duration as ChronoDuration, Utc};
use tracing::{debug, info, warn};

use crate::{
    config::{Config, EntryProfile},
    helius::{CandidateSpec, ExactFlowEvent, FlowUpdate},
    model::{
        Candidate, HeikinAshiCandle, HeikinAshiState, Position, RadarState, RawCandle,
        TokenSnapshot, Variant, Worker,
    },
    storage::{ClosedTrade, EntryEvaluationRecord, LatestClosedTrade, Storage},
};

#[derive(Clone, Debug)]
struct FlowSample {
    at: DateTime<Utc>,
    token: TokenSnapshot,
}

#[derive(Clone, Debug)]
struct ReentryWatch {
    started_at: DateTime<Utc>,
    expires_at: DateTime<Utc>,
    qualifying_from_candle_ts: i64,
    consecutive_green_5m: usize,
    heikin_ashi_5m: HeikinAshiState,
    heikin_ashi_1m: HeikinAshiState,
    latest: TokenSnapshot,
    kind: ReentryKind,
    reclaim_started_at: Option<DateTime<Utc>>,
    post_reclaim_high_price: f64,
}

#[derive(Clone, Debug)]
struct CollectionCampaignLatch {
    id: i64,
    last_seen_at: DateTime<Utc>,
    last_fresh_activity_at: DateTime<Utc>,
    below_gate_since: Option<DateTime<Utc>>,
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum ReentryKind {
    Mature,
    FailedStart { failed_entry_price: f64 },
    CostBasisReset { reclaim_price: f64 },
    FreshHighReset { reclaim_price: f64 },
}

#[derive(Clone, Debug)]
pub struct FingerprintRequest {
    pub episode_id: i64,
    pub mint: String,
}

#[derive(Clone, Debug, Default)]
pub struct FlowMetrics {
    pub history_seconds: f64,
    pub buy_usd: f64,
    pub sell_usd: f64,
    pub buy_share: f64,
    pub largest_buy_share: f64,
    pub active_buckets: usize,
    pub sell_active_buckets: usize,
    pub price_return_pct: f64,
    pub runup_from_low_pct: f64,
    pub buy_transactions: u64,
    pub unique_traders: u64,
    pub net_buyers: i64,
}

#[derive(Clone, Debug)]
struct EntryEvaluation {
    qualifies: bool,
    minimum_buy_usd: f64,
    metrics: FlowMetrics,
    reasons: Vec<&'static str>,
}

#[derive(Clone, Copy, Debug)]
struct BreadthGate {
    available: bool,
    qualifies: bool,
    buy_transactions: u64,
    traders: u64,
    net_buyers: i64,
    required_buy_transactions: u64,
    required_traders: u64,
    required_net_buyers: u64,
}

pub struct Engine {
    config: Config,
    pulse: u64,
    radar: HashMap<String, RadarState>,
    variants: Vec<Variant>,
    flow_history: HashMap<String, VecDeque<FlowSample>>,
    exact_flow: HashMap<String, VecDeque<ExactFlowEvent>>,
    exact_ready_at: HashMap<String, DateTime<Utc>>,
    last_helius_persisted: HashMap<String, DateTime<Utc>>,
    observed_until: HashMap<String, DateTime<Utc>>,
    observed_order: Vec<String>,
    observer_cursor: usize,
    reentry_watches: HashMap<String, ReentryWatch>,
    reentry_qualifications: usize,
    pending_fingerprints: Vec<FingerprintRequest>,
    collection_campaigns: HashMap<String, CollectionCampaignLatch>,
}

const HEIKIN_ASHI_5M_CANDLE_SECONDS: i64 = 300;
const HEIKIN_ASHI_1M_CANDLE_SECONDS: i64 = 60;
const CATASTROPHIC_COLLAPSE_WINDOW_SECONDS: i64 = 5;
const CATASTROPHIC_COLLAPSE_DRAWDOWN_PCT: f64 = 50.0;
const COLLECTION_BELOW_GATE_RESET_SECONDS: i64 = 15 * 60;
const COLLECTION_INACTIVITY_RESET_SECONDS: i64 = 30 * 60;

impl Engine {
    pub fn new(config: Config) -> Self {
        let variants = config
            .entry_profiles
            .iter()
            .cloned()
            .map(Variant::new)
            .collect();
        Self {
            config,
            pulse: 0,
            radar: HashMap::new(),
            variants,
            flow_history: HashMap::new(),
            exact_flow: HashMap::new(),
            exact_ready_at: HashMap::new(),
            last_helius_persisted: HashMap::new(),
            observed_until: HashMap::new(),
            observed_order: Vec::new(),
            observer_cursor: 0,
            reentry_watches: HashMap::new(),
            reentry_qualifications: 0,
            pending_fingerprints: Vec::new(),
            collection_campaigns: HashMap::new(),
        }
    }

    pub fn restore_collection_campaigns(&mut self, storage: &Storage) -> Result<()> {
        if !self.config.collection_only {
            return Ok(());
        }
        self.collection_campaigns = storage
            .load_open_collection_campaigns()?
            .into_iter()
            .map(|campaign| {
                (
                    campaign.mint,
                    CollectionCampaignLatch {
                        id: campaign.id,
                        last_seen_at: campaign.last_seen_at,
                        last_fresh_activity_at: campaign.last_fresh_activity_at,
                        below_gate_since: campaign.below_gate_since,
                    },
                )
            })
            .collect();
        Ok(())
    }

    pub fn restore_outcome_watches(&mut self, now: DateTime<Utc>, storage: &Storage) -> Result<()> {
        if !self.config.collection_only {
            return Ok(());
        }
        for (mint, until) in storage.load_pending_outcome_watches(now)? {
            if !self.observed_until.contains_key(&mint) {
                self.observed_order.push(mint.clone());
            }
            self.observed_until.insert(mint, until);
        }
        Ok(())
    }

    pub fn drain_fingerprint_requests(&mut self) -> Vec<FingerprintRequest> {
        std::mem::take(&mut self.pending_fingerprints)
    }

    pub fn next_pulse(&mut self) -> u64 {
        self.pulse += 1;
        self.pulse
    }

    pub fn pulse(&self) -> u64 {
        self.pulse
    }

    pub fn reentry_qualifications(&self) -> usize {
        self.reentry_qualifications
    }

    pub fn active_mints(&self) -> Vec<String> {
        let mut mints = HashSet::new();
        for variant in &self.variants {
            mints.extend(variant.workers.keys().cloned());
        }
        mints.into_iter().collect()
    }

    pub fn active_candidate_specs(&self) -> Vec<CandidateSpec> {
        let mut specs: HashMap<String, (CandidateSpec, bool, f64)> = HashMap::new();
        for variant in &self.variants {
            for (mint, worker) in &variant.workers {
                let (token, position) = match worker {
                    Worker::Candidate(candidate) => (&candidate.latest, false),
                    Worker::Position(position) => (&position.latest, true),
                };
                if let Some(price_usd) = token.usd_price.filter(|price| *price > 0.0) {
                    let liquidity = token.liquidity.unwrap_or(0.0);
                    let stats = token.stats5m.as_ref();
                    let buy_volume = stats.and_then(|stats| stats.buy_volume).unwrap_or(0.0);
                    let sell_volume = stats.and_then(|stats| stats.sell_volume).unwrap_or(0.0);
                    let buy_share = if buy_volume + sell_volume > 0.0 {
                        buy_volume / (buy_volume + sell_volume)
                    } else {
                        0.0
                    };
                    let change = stats
                        .and_then(|stats| stats.price_change)
                        .unwrap_or(0.0)
                        .clamp(-20.0, 40.0);
                    let liquidity_activity = if liquidity > 0.0 {
                        (buy_volume / liquidity).min(5.0)
                    } else {
                        0.0
                    };
                    let score = buy_volume.ln_1p()
                        * (0.5 + buy_share)
                        * (1.0 + change.max(0.0) / 20.0)
                        * (1.0 + liquidity_activity);
                    let replacement = (
                        CandidateSpec {
                            mint: mint.clone(),
                            price_usd,
                        },
                        position,
                        score,
                    );
                    specs
                        .entry(mint.clone())
                        .and_modify(|current| {
                            current.1 |= position;
                            current.2 = current.2.max(score);
                            current.0.price_usd = price_usd;
                        })
                        .or_insert(replacement);
                }
            }
        }
        for (mint, watch) in &self.reentry_watches {
            if let Some(price_usd) = watch.latest.usd_price.filter(|price| *price > 0.0) {
                // Re-entry watches are deliberately kept on the exact stream
                // for only 25 minutes. Give them position priority so the
                // evidence needed for two complete 5m HA candles is not lost.
                specs.insert(
                    mint.clone(),
                    (
                        CandidateSpec {
                            mint: mint.clone(),
                            price_usd,
                        },
                        true,
                        f64::MAX,
                    ),
                );
            }
        }
        let mut specs = specs.into_values().collect::<Vec<_>>();
        specs.sort_by(|left, right| {
            right
                .1
                .cmp(&left.1)
                .then_with(|| right.2.total_cmp(&left.2))
        });
        specs.truncate(self.config.max_exact_candidates);
        specs.into_iter().map(|(spec, _, _)| spec).collect()
    }

    pub fn ingest_flow_updates(
        &mut self,
        updates: impl IntoIterator<Item = FlowUpdate>,
        storage: &Storage,
    ) -> Result<()> {
        self.ingest_flow_updates_at(Utc::now(), updates, storage)
    }

    pub fn ingest_flow_updates_at(
        &mut self,
        now: DateTime<Utc>,
        updates: impl IntoIterator<Item = FlowUpdate>,
        storage: &Storage,
    ) -> Result<()> {
        let mut latest = HashMap::new();
        for update in updates {
            match update {
                FlowUpdate::Ready { mint, pools } => {
                    // Keep the time exact-flow monitoring first became ready. Repeated
                    // readiness notifications must not restart the confirmation clock.
                    self.exact_ready_at.entry(mint.clone()).or_insert(now);
                    storage.flow_status(&mint, true, &pools.join("|"))?;
                }
                FlowUpdate::NotReady { mint, reason } => {
                    self.exact_ready_at.remove(&mint);
                    storage.flow_status(&mint, false, &reason)?;
                    if matches!(
                        reason.as_str(),
                        "no_supported_pool" | "no_candidate_vault_resolved"
                    ) {
                        if let Some(watch) = self.reentry_watches.remove(&mint) {
                            storage.event(
                                self.pulse,
                                now,
                                self.config.entry_profiles[0].id,
                                &watch.latest,
                                "reentry_watch_unsupported",
                                &reason,
                            )?;
                        }
                        let mut ended = false;
                        for variant in &mut self.variants {
                            let Some(Worker::Candidate(candidate)) = variant.workers.remove(&mint)
                            else {
                                continue;
                            };
                            storage.finish_candidate_episode(
                                candidate.episode_id,
                                "unsupported",
                                now,
                                None,
                            )?;
                            storage.event(
                                self.pulse,
                                now,
                                variant.profile.id,
                                &candidate.latest,
                                "candidate_unsupported",
                                &reason,
                            )?;
                            ended = true;
                        }
                        if ended {
                            reset_radar_streak(&mut self.radar, &mint, self.pulse);
                        }
                    }
                }
                FlowUpdate::Event(event) => {
                    storage.exact_flow_event(&event)?;
                    if let Some(snapshot) = self.reprice_worker(&event.mint, event.price_usd) {
                        let persist_price =
                            self.last_helius_persisted
                                .get(&event.mint)
                                .is_none_or(|last| {
                                    event
                                        .observed_at
                                        .signed_duration_since(*last)
                                        .to_std()
                                        .is_ok_and(|elapsed| {
                                            elapsed >= self.config.metric_persist_interval
                                        })
                                });
                        if persist_price {
                            storage.helius_observation(event.observed_at, &snapshot)?;
                            self.last_helius_persisted
                                .insert(event.mint.clone(), event.observed_at);
                        }
                        self.push_price_sample(event.observed_at, &snapshot);
                        latest.insert(event.mint.clone(), snapshot);
                    }
                    let history = self.exact_flow.entry(event.mint.clone()).or_default();
                    history.push_back(event);
                }
                FlowUpdate::Fatal { message } => {
                    anyhow::bail!("Helius exact-flow subsystem failed: {message}");
                }
            }
        }
        let longest = self
            .config
            .entry_profiles
            .iter()
            .map(|profile| profile.confirmation_seconds)
            .max()
            .unwrap_or(90)
            .max(self.config.flow_window.as_secs())
            .max(self.config.exit_fast_window.as_secs())
            .max(self.config.heikin_ashi_warmup.as_secs())
            .max(HEIKIN_ASHI_5M_CANDLE_SECONDS as u64) as i64;
        let cutoff = now - ChronoDuration::seconds(longest + 10);
        for history in self.exact_flow.values_mut() {
            while history
                .front()
                .is_some_and(|event| event.observed_at < cutoff)
            {
                history.pop_front();
            }
        }
        if !latest.is_empty() {
            let histories = &self.flow_history;
            let exact_flow = &self.exact_flow;
            let exact_ready_at = &self.exact_ready_at;
            let mut ended_mints = Vec::new();
            for variant in &mut self.variants {
                ended_mints.extend(process_workers(
                    &self.config,
                    self.pulse,
                    now,
                    variant,
                    &latest,
                    histories,
                    exact_flow,
                    exact_ready_at,
                    storage,
                )?);
            }
            for ended in ended_mints {
                self.apply_ended_worker_state(ended, now);
            }
        }
        self.process_reentry_watches(now, storage)?;
        Ok(())
    }

    pub fn inject_candidate(
        &mut self,
        promoted_at: DateTime<Utc>,
        token: TokenSnapshot,
        storage: &Storage,
    ) -> Result<()> {
        self.inject_candidate_with_recent_gate(promoted_at, token, None, storage)
    }

    /// Replay-only position-management hook. This deliberately bypasses the
    /// candidate/entry gate so a historical live fill can be replayed through
    /// the current sizing and exit logic without entry drift contaminating the
    /// comparison.
    pub fn inject_funded_position(
        &mut self,
        opened_at: DateTime<Utc>,
        token: TokenSnapshot,
        entry_price: f64,
        notional_usd: f64,
        storage: &Storage,
    ) -> Result<()> {
        if self.pulse == 0 {
            self.pulse = 1;
        }
        let mark_price = token.usd_price.unwrap_or(entry_price);
        let warmup_start = opened_at
            - ChronoDuration::from_std(self.config.heikin_ashi_warmup)
                .unwrap_or(ChronoDuration::zero());
        let exact_events = self.exact_flow.get(&token.id);
        let mut heikin_ashi_5m = HeikinAshiState::default();
        let mut heikin_ashi_1m = HeikinAshiState::default();
        let _ = update_heikin_ashi_state(
            &mut heikin_ashi_5m,
            exact_events,
            warmup_start,
            opened_at,
            HEIKIN_ASHI_5M_CANDLE_SECONDS,
        );
        let _ = update_heikin_ashi_state(
            &mut heikin_ashi_1m,
            exact_events,
            warmup_start,
            opened_at,
            HEIKIN_ASHI_1M_CANDLE_SECONDS,
        );
        self.push_price_sample(opened_at, &token);
        for variant in &mut self.variants {
            let trade_id = storage.open_trade(
                self.pulse,
                opened_at,
                variant.profile.id,
                &token,
                entry_price,
                notional_usd,
            )?;
            storage.event(
                self.pulse,
                opened_at,
                variant.profile.id,
                &token,
                "paper_forced_replay_buy",
                &format!(
                    "profile={}; entry_price={entry_price:.12}; notional_usd={notional_usd:.2}; source=historical_live_fill",
                    variant.profile.name,
                ),
            )?;
            variant.workers.insert(
                token.id.clone(),
                Worker::Position(Position {
                    trade_id,
                    opened_at,
                    probe_entry_price: entry_price,
                    probe_signal_buy_usd: 0.0,
                    probe_signal_buy_share: 0.0,
                    probe_signal_price_return_pct: 0.0,
                    entry_price,
                    high_price: mark_price,
                    peak_mark_return_pct: 0.0,
                    peak_rolling_buy_usd: 0.0,
                    exhaustion_started_at: None,
                    probe_scale_started_at: None,
                    probe_scale_anchor_price: 0.0,
                    scale_breakout_started_at: None,
                    scale_breakout_anchor_price: 0.0,
                    // Reproduce the live first funded tranche. The ordinary
                    // second-tranche rule remains available afterward.
                    scale_stage: 1,
                    last_scale_at: opened_at,
                    last_scale_price: entry_price,
                    deployed_notional_usd: notional_usd,
                    gross_deployed_notional_usd: notional_usd,
                    realized_partial_gross_pnl_usd: 0.0,
                    realized_partial_pnl_usd: 0.0,
                    profit_shock_deleveraged: false,
                    scaled_in: true,
                    funded_probation_started_at: Some(opened_at),
                    funded_probation_graduated: false,
                    cost_basis_reset_used: false,
                    last_flow_check_second: None,
                    heikin_ashi_5m: heikin_ashi_5m.clone(),
                    heikin_ashi_1m: heikin_ashi_1m.clone(),
                    consecutive_green_5m_heikin_ashi: 0,
                    consecutive_red_1m_heikin_ashi: 0,
                    last_persisted_at: Some(opened_at),
                    latest: token.clone(),
                }),
            );
        }
        Ok(())
    }

    pub fn inject_reentry_candidate(
        &mut self,
        promoted_at: DateTime<Utc>,
        token: TokenSnapshot,
        recent_window_seconds: u64,
        recent_min_buy_share: f64,
        storage: &Storage,
    ) -> Result<()> {
        self.inject_candidate_with_recent_gate(
            promoted_at,
            token,
            Some((recent_window_seconds, recent_min_buy_share)),
            storage,
        )
    }

    fn inject_candidate_with_recent_gate(
        &mut self,
        promoted_at: DateTime<Utc>,
        token: TokenSnapshot,
        recent_min_buy_share: Option<(u64, f64)>,
        storage: &Storage,
    ) -> Result<()> {
        if self.pulse == 0 {
            self.pulse = 1;
        }
        self.push_price_sample(promoted_at, &token);
        for variant in &mut self.variants {
            let episode_id = storage.open_candidate_episode(
                self.pulse,
                promoted_at,
                variant.profile.id,
                1,
                &token,
            )?;
            storage.event(
                self.pulse,
                promoted_at,
                variant.profile.id,
                &token,
                "candidate_injected_replay",
                "candidate supplied directly; Jupiter discovery intentionally bypassed",
            )?;
            variant.workers.insert(
                token.id.clone(),
                Worker::Candidate(Candidate {
                    episode_id,
                    promoted_at,
                    promoted_pulse: self.pulse,
                    evaluation_count: 0,
                    last_persisted_at: None,
                    high_price: token.usd_price.unwrap_or(0.0),
                    recent_min_buy_share,
                    heikin_ashi_5m: HeikinAshiState::default(),
                    heikin_ashi_1m: HeikinAshiState::default(),
                    latest: token.clone(),
                }),
            );
        }
        Ok(())
    }

    pub fn has_active_workers(&self) -> bool {
        self.variants
            .iter()
            .any(|variant| !variant.workers.is_empty())
    }

    pub fn process_maintenance(&mut self, now: DateTime<Utc>, storage: &Storage) -> Result<()> {
        let latest = HashMap::new();
        let histories = &self.flow_history;
        let exact_flow = &self.exact_flow;
        let exact_ready_at = &self.exact_ready_at;
        let mut ended_mints = Vec::new();
        for variant in &mut self.variants {
            ended_mints.extend(process_workers(
                &self.config,
                self.pulse,
                now,
                variant,
                &latest,
                histories,
                exact_flow,
                exact_ready_at,
                storage,
            )?);
        }
        for ended in ended_mints {
            self.apply_ended_worker_state(ended, now);
        }
        self.process_reentry_watches(now, storage)?;
        Ok(())
    }

    pub fn observer_batch(&mut self, now: DateTime<Utc>, limit: usize) -> Vec<String> {
        self.observed_until.retain(|_, until| *until > now);
        self.observed_order
            .retain(|mint| self.observed_until.contains_key(mint));
        if self.observed_order.is_empty() {
            self.observer_cursor = 0;
            return Vec::new();
        }

        // Entry Evaluation collection has a dedicated outcome watchlist. Every
        // completed candidate is refreshed on every one-minute observer tick;
        // unrelated Jupiter radar coins never enter this list.
        if self.config.collection_only {
            return self.observed_order.clone();
        }

        let active = self.active_mints().into_iter().collect::<HashSet<_>>();
        let mut output = Vec::with_capacity(limit);
        let mut inspected = 0;
        while output.len() < limit && inspected < self.observed_order.len() {
            let index = self.observer_cursor % self.observed_order.len();
            let mint = self.observed_order[index].clone();
            self.observer_cursor = (index + 1) % self.observed_order.len();
            inspected += 1;
            if !active.contains(&mint) {
                output.push(mint);
            }
        }
        output
    }

    pub fn process_radar(
        &mut self,
        now: DateTime<Utc>,
        trending: &[TokenSnapshot],
        storage: &Storage,
    ) -> Result<()> {
        self.update_radar(now, trending, storage)?;
        let pending_fingerprints = &mut self.pending_fingerprints;
        let mut quarantined_mints = Vec::new();
        for variant in &mut self.variants {
            quarantined_mints.extend(promote_candidates(
                self.pulse,
                now,
                variant,
                &mut self.radar,
                trending,
                self.config.max_exact_candidates,
                self.config.collection_only,
                &mut self.collection_campaigns,
                storage,
                pending_fingerprints,
            )?);
        }
        if self.config.collection_only {
            let until = now + ChronoDuration::minutes(30);
            for mint in quarantined_mints {
                if !self.observed_until.contains_key(&mint) {
                    self.observed_order.push(mint.clone());
                }
                self.observed_until.insert(mint, until);
            }
        }
        Ok(())
    }

    pub fn apply_candidate_fingerprint_quarantine(
        &mut self,
        now: DateTime<Utc>,
        episode_id: i64,
        mint: &str,
        fingerprint: &kill_trenches::bundle_fingerprint::BundleFingerprint,
        storage: &Storage,
    ) -> Result<bool> {
        if !self.config.collection_only || fingerprint.early_cohort_remaining_supply_pct <= 20.0 {
            return Ok(false);
        }
        let mut removed = false;
        for variant in &mut self.variants {
            let token = match variant.workers.get(mint) {
                Some(Worker::Candidate(candidate)) if candidate.episode_id == episode_id => {
                    candidate.latest.clone()
                }
                _ => continue,
            };
            let mcap = token.mcap.or(token.fdv).unwrap_or(0.0);
            let liquidity = token.liquidity.unwrap_or(0.0);
            if mcap > 0.0 && liquidity / mcap < 0.10 {
                variant.workers.remove(mint);
                let reason = format!(
                    "early_cohort_remaining_supply_pct={:.3}>20; liquidity_mcap_ratio={:.4}<0.10",
                    fingerprint.early_cohort_remaining_supply_pct,
                    liquidity / mcap,
                );
                storage.quarantine_candidate_episode(episode_id, now, &reason)?;
                storage.event(
                    self.pulse,
                    now,
                    variant.profile.id,
                    &token,
                    "candidate_quarantined_obvious_churn",
                    &reason,
                )?;
                removed = true;
            }
            break;
        }
        if removed {
            let until = now + ChronoDuration::minutes(30);
            if !self.observed_until.contains_key(mint) {
                self.observed_order.push(mint.to_owned());
            }
            self.observed_until.insert(mint.to_owned(), until);
        }
        Ok(removed)
    }

    pub fn variant_profiles(&self) -> impl Iterator<Item = &EntryProfile> {
        self.variants.iter().map(|variant| &variant.profile)
    }

    fn update_radar(
        &mut self,
        now: DateTime<Utc>,
        trending: &[TokenSnapshot],
        storage: &Storage,
    ) -> Result<()> {
        let until = now + ChronoDuration::from_std(self.config.observer_retention)?;
        for (index, token) in trending.iter().enumerate() {
            let stats = token.stats5m.as_ref();
            let buy_volume = stats.and_then(|stats| stats.buy_volume).unwrap_or(0.0);
            let sell_volume = stats.and_then(|stats| stats.sell_volume).unwrap_or(0.0);
            let total_volume = buy_volume + sell_volume;
            let buy_share = if total_volume > 0.0 {
                buy_volume / total_volume
            } else {
                0.0
            };
            let minimum_buy =
                minimum_entry_buy_usd(&self.config, &self.config.entry_profiles[0], token);
            let mcap = token.mcap.unwrap_or(0.0);
            let buy_mcap_ratio = buy_volume_mcap_ratio(token);
            let candidate_universe = mcap > 0.0
                && mcap <= self.config.max_candidate_mcap_usd
                && (!self.config.collection_only || mcap >= self.config.min_entry_mcap_usd)
                && buy_mcap_ratio >= self.config.discovery_min_buy_mcap_ratio;
            let state = self.radar.entry(token.id.clone()).or_insert(RadarState {
                streak: 0,
                recent_qualifications: VecDeque::new(),
                last_pulse: 0,
                last_buy_volume_5m: 0.0,
                last_num_buys_5m: None,
                last_mcap: None,
                last_liquidity: None,
                quarantine_reasons: Vec::new(),
                cooldown_until: None,
                awaiting_reentry_confirmation: false,
                reentry_used: false,
                failed_start_resets: 0,
            });
            if state.awaiting_reentry_confirmation {
                state.streak = 0;
                state.recent_qualifications.clear();
                state.last_pulse = self.pulse;
                state.last_buy_volume_5m = buy_volume;
                state.last_num_buys_5m = stats.and_then(|stats| stats.num_buys);
                continue;
            }
            if state.cooldown_until.is_some_and(|until| until > now) {
                state.streak = 0;
                state.recent_qualifications.clear();
                state.last_pulse = self.pulse;
                state.last_buy_volume_5m = buy_volume;
                state.last_num_buys_5m = stats.and_then(|stats| stats.num_buys);
                continue;
            }
            let first_sample = state.last_pulse == 0;
            let counter_advanced = stats
                .and_then(|stats| stats.num_buys)
                .zip(state.last_num_buys_5m)
                .is_some_and(|(current, previous)| current > previous);
            let volume_advanced =
                buy_volume >= state.last_buy_volume_5m + self.config.discovery_min_buy_delta_usd;
            let campaign_locked = self.collection_campaigns.contains_key(&token.id);
            let fresh_activity =
                (first_sample && !campaign_locked) || counter_advanced || volume_advanced;
            let price_change_pct = stats.and_then(|stats| stats.price_change).unwrap_or(0.0);
            let normal_directional_flow = buy_share >= self.config.discovery_min_buy_share;
            let overwhelming_turnover = !self.config.collection_only
                && index + 1 <= self.config.discovery_turnover_max_rank
                && buy_share >= self.config.discovery_turnover_min_buy_share
                && buy_volume >= minimum_buy * self.config.discovery_turnover_buy_multiple
                && buy_mcap_ratio >= self.config.discovery_turnover_mcap_ratio
                && price_change_pct >= self.config.discovery_turnover_min_price_change_pct;
            let base_qualifies = buy_volume >= minimum_buy
                && (normal_directional_flow || overwhelming_turnover)
                && candidate_universe;
            if self.config.collection_only
                && collection_campaign_is_locked(
                    &mut self.collection_campaigns,
                    &token.id,
                    now,
                    base_qualifies,
                    fresh_activity,
                    storage,
                )?
            {
                state.streak = 0;
                state.recent_qualifications.clear();
                state.last_pulse = self.pulse;
                state.last_buy_volume_5m = buy_volume;
                state.last_num_buys_5m = stats.and_then(|stats| stats.num_buys);
                continue;
            }
            // A cached Jupiter sample is neither evidence for nor against the
            // move. Record only fresh activity or a genuine failed gate, then
            // promote on three positive decisions among the last four.
            if fresh_activity || !base_qualifies {
                state
                    .recent_qualifications
                    .push_back(base_qualifies && fresh_activity);
                while state.recent_qualifications.len() > 4 {
                    state.recent_qualifications.pop_front();
                }
            }
            state.streak = state
                .recent_qualifications
                .iter()
                .filter(|qualifies| **qualifies)
                .count() as u32;
            state.last_pulse = self.pulse;
            state.last_buy_volume_5m = buy_volume;
            state.last_num_buys_5m = stats.and_then(|stats| stats.num_buys);
            state.quarantine_reasons = if self.config.collection_only {
                obvious_churn_reasons(token, state.last_mcap, state.last_liquidity)
            } else {
                Vec::new()
            };
            state.last_mcap = token.mcap;
            state.last_liquidity = token.liquidity;

            if !self.config.collection_only {
                if !self.observed_until.contains_key(&token.id) {
                    self.observed_order.push(token.id.clone());
                }
                self.observed_until.insert(token.id.clone(), until);
            }
        }
        Ok(())
    }

    fn push_price_sample(&mut self, now: DateTime<Utc>, token: &TokenSnapshot) {
        let longest_window = self
            .config
            .entry_profiles
            .iter()
            .map(|profile| profile.confirmation_seconds)
            .max()
            .unwrap_or(self.config.flow_window.as_secs())
            .max(self.config.flow_window.as_secs());
        let cutoff = now - ChronoDuration::seconds(longest_window as i64 + 10);
        let history = self.flow_history.entry(token.id.clone()).or_default();
        history.push_back(FlowSample {
            at: now,
            token: token.clone(),
        });
        while history.len() > 2 && history.get(1).is_some_and(|sample| sample.at < cutoff) {
            history.pop_front();
        }
    }

    fn reprice_worker(&mut self, mint: &str, price_usd: f64) -> Option<TokenSnapshot> {
        let token = if let Some(worker) = self
            .variants
            .iter_mut()
            .find_map(|variant| variant.workers.get_mut(mint))
        {
            match worker {
                Worker::Candidate(candidate) => &mut candidate.latest,
                Worker::Position(position) => &mut position.latest,
            }
        } else {
            &mut self.reentry_watches.get_mut(mint)?.latest
        };
        let previous = token.usd_price.filter(|price| *price > 0.0);
        if let Some(previous) = previous {
            let ratio = price_usd / previous;
            token.mcap = token.mcap.map(|value| value * ratio);
            token.fdv = token.fdv.map(|value| value * ratio);
            // For a constant-product pool, quote reserve (and therefore
            // two-sided USD liquidity) scales approximately with sqrt(price).
            token.liquidity = token.liquidity.map(|value| value * ratio.sqrt());
        }
        token.usd_price = Some(price_usd);
        Some(token.clone())
    }

    fn apply_ended_worker_state(&mut self, ended: EndedWorker, now: DateTime<Utc>) {
        apply_ended_worker_radar_state(&mut self.radar, &ended, self.pulse, now);
        if self.config.collection_only {
            if !self.observed_until.contains_key(&ended.mint) {
                self.observed_order.push(ended.mint.clone());
            }
            self.observed_until
                .insert(ended.mint, now + ChronoDuration::minutes(30));
            return;
        }
        let closed_trade = ended.latest_closed_trade.as_ref();
        let funded_exit = closed_trade.is_some_and(|trade| trade.notional_usd > f64::EPSILON);
        if !funded_exit {
            return;
        }
        let failed_start = closed_trade.and_then(|trade| trade.exit_reason.as_deref())
            == Some("failed_start_no_cushion");
        let radar_state = self.radar.get(&ended.mint);
        if failed_start {
            if radar_state.is_some_and(|state| {
                state.failed_start_resets + u8::from(state.reentry_used)
                    > self.config.failed_start_max_resets
            }) {
                return;
            }
        } else if radar_state.is_some_and(|state| {
            state.reentry_used || state.failed_start_resets >= self.config.failed_start_max_resets
        }) {
            return;
        }
        let expires_at = now
            + ChronoDuration::from_std(self.config.heikin_ashi_reentry_watch)
                .unwrap_or(ChronoDuration::minutes(25));
        let exit_price = ended.latest.usd_price.unwrap_or(0.0);
        self.reentry_watches.insert(
            ended.mint,
            ReentryWatch {
                // Continue the exact same HA series across the exit. Starting
                // a fresh HA chart here can turn ordinary post-exit chop into
                // a false green reset.
                started_at: ended.heikin_ashi_started_at,
                expires_at,
                qualifying_from_candle_ts: first_full_candle_start_after(
                    now.timestamp(),
                    HEIKIN_ASHI_5M_CANDLE_SECONDS,
                ),
                consecutive_green_5m: 0,
                heikin_ashi_5m: ended.heikin_ashi_5m,
                heikin_ashi_1m: ended.heikin_ashi_1m,
                latest: ended.latest,
                kind: reentry_kind_for_exit(
                    closed_trade.and_then(|trade| trade.exit_reason.as_deref()),
                    closed_trade
                        .map(|trade| trade.entry_price)
                        .unwrap_or(exit_price),
                    exit_price,
                )
                .and_then_cost_basis_reset_available(
                    !ended.cost_basis_reset_used,
                    closed_trade
                        .and_then(|trade| trade.high_price)
                        .unwrap_or(exit_price),
                ),
                reclaim_started_at: None,
                post_reclaim_high_price: 0.0,
            },
        );
    }

    fn process_reentry_watches(&mut self, now: DateTime<Utc>, storage: &Storage) -> Result<()> {
        let mints = self.reentry_watches.keys().cloned().collect::<Vec<_>>();
        let mut qualified = Vec::new();
        let mut expired = Vec::new();
        for mint in mints {
            let Some(watch) = self.reentry_watches.get_mut(&mint) else {
                continue;
            };
            if now >= watch.expires_at {
                expired.push(mint);
                continue;
            }
            let closed = update_heikin_ashi_state(
                &mut watch.heikin_ashi_5m,
                self.exact_flow.get(&mint),
                watch.started_at,
                now,
                HEIKIN_ASHI_5M_CANDLE_SECONDS,
            );
            update_heikin_ashi_state(
                &mut watch.heikin_ashi_1m,
                self.exact_flow.get(&mint),
                watch.started_at,
                now,
                HEIKIN_ASHI_1M_CANDLE_SECONDS,
            );
            let immediate_reclaim_anchor = match watch.kind {
                ReentryKind::FailedStart { failed_entry_price } => Some(failed_entry_price),
                ReentryKind::CostBasisReset { reclaim_price } => Some(reclaim_price),
                ReentryKind::FreshHighReset { reclaim_price } => Some(reclaim_price),
                ReentryKind::Mature => None,
            };
            if let Some(reclaim_anchor) = immediate_reclaim_anchor {
                let mark = watch.latest.usd_price.unwrap_or(0.0);
                if mark < reclaim_anchor {
                    watch.reclaim_started_at = None;
                    watch.post_reclaim_high_price = 0.0;
                    continue;
                }
                let reclaim_started_at = *watch.reclaim_started_at.get_or_insert(now);
                watch.post_reclaim_high_price = watch.post_reclaim_high_price.max(mark);
                let reclaim_age = now
                    .signed_duration_since(reclaim_started_at)
                    .num_seconds()
                    .max(0) as u64;
                if reclaim_age < self.config.continuation_hold.as_secs() {
                    continue;
                }
                let has_new_event = self.exact_flow.get(&mint).is_some_and(|events| {
                    events
                        .iter()
                        .any(|event| event.observed_at >= reclaim_started_at)
                });
                let renewed = flow_metrics(
                    self.flow_history.get(&mint),
                    self.exact_flow.get(&mint),
                    now,
                    self.config.continuation_hold.as_secs().max(1),
                    self.config.exit_fast_bucket.as_secs(),
                );
                if has_new_event
                    && renewed.buy_usd > renewed.sell_usd
                    && continuation_quality_qualifies(
                        &self.config,
                        &renewed,
                        mark,
                        watch.post_reclaim_high_price,
                        reclaim_anchor,
                    )
                {
                    qualified.push(mint);
                }
                continue;
            }
            let Some(candle) = closed else {
                continue;
            };
            if candle.start_ts < watch.qualifying_from_candle_ts {
                continue;
            }
            let green = candle.close > candle.open;
            watch.consecutive_green_5m =
                next_reentry_green_count(watch.consecutive_green_5m, green);
            storage.event(
                self.pulse,
                now,
                self.config.entry_profiles[0].id,
                &watch.latest,
                "reentry_watch_5m_close",
                &format!(
                    "green={green}; consecutive_green_5m={}; required={}",
                    watch.consecutive_green_5m, self.config.heikin_ashi_reentry_green_candles
                ),
            )?;
            if watch.consecutive_green_5m >= self.config.heikin_ashi_reentry_green_candles {
                qualified.push(mint);
            }
        }
        for mint in expired {
            if let Some(watch) = self.reentry_watches.remove(&mint) {
                storage.event(
                    self.pulse,
                    now,
                    self.config.entry_profiles[0].id,
                    &watch.latest,
                    "reentry_watch_expired",
                    "25-minute exact-flow watch ended without the required green 5m HA close",
                )?;
            }
        }
        for mint in qualified {
            let Some(watch) = self.reentry_watches.remove(&mint) else {
                continue;
            };
            let state = self.radar.entry(mint.clone()).or_insert(RadarState {
                streak: 0,
                recent_qualifications: VecDeque::new(),
                last_pulse: self.pulse,
                last_buy_volume_5m: 0.0,
                last_num_buys_5m: None,
                last_mcap: None,
                last_liquidity: None,
                quarantine_reasons: Vec::new(),
                cooldown_until: None,
                awaiting_reentry_confirmation: false,
                reentry_used: false,
                failed_start_resets: 0,
            });
            state.awaiting_reentry_confirmation = false;
            let preserves_two_tranches = matches!(watch.kind, ReentryKind::FailedStart { .. });
            if matches!(
                watch.kind,
                ReentryKind::Mature | ReentryKind::FreshHighReset { .. }
            ) {
                state.reentry_used = true;
            }
            state.cooldown_until = None;
            state.streak = 0;
            state.recent_qualifications.clear();
            let desired_notional_usd = self.config.scale_stage_one_usd;
            let available_cash_usd = storage.paper_account()?.available_cash_usd().max(0.0);
            let Some(mark_price) = watch.latest.usd_price.filter(|price| *price > 0.0) else {
                storage.event(
                    self.pulse,
                    now,
                    self.config.entry_profiles[0].id,
                    &watch.latest,
                    "reentry_watch_no_price",
                    "green 5m HA re-entry qualified, but no executable mark price was available",
                )?;
                continue;
            };
            if available_cash_usd + f64::EPSILON < desired_notional_usd {
                storage.event(
                    self.pulse,
                    now,
                    self.config.entry_profiles[0].id,
                    &watch.latest,
                    "reentry_watch_insufficient_cash",
                    &format!(
                        "required_notional_usd={desired_notional_usd:.2}; available_cash_usd={available_cash_usd:.2}"
                    ),
                )?;
                continue;
            }
            storage.event(
                self.pulse,
                now,
                self.config.entry_profiles[0].id,
                &watch.latest,
                "reentry_watch_qualified",
                match watch.kind {
                    ReentryKind::Mature => "completed green 5m HA candle within 25 minutes; funded re-entry opened immediately",
                    ReentryKind::FailedStart { .. } => "failed entry reclaimed and retained with fresh positive flow; funded reset opened immediately",
                    ReentryKind::CostBasisReset { .. } => "cost-basis defensive exit reclaimed and retained with fresh positive flow; one-tranche funded reset opened immediately",
                    ReentryKind::FreshHighReset { .. } => "the one immediate cost-basis reset failed; its actual high was reclaimed and retained with fresh positive flow; final one-tranche funded reset opened",
                },
            )?;
            for variant in &mut self.variants {
                let entry_price = mark_price * (1.0 + self.config.entry_slippage_bps / 10_000.0);
                let trigger = match watch.kind {
                    ReentryKind::Mature => "completed_green_5m_ha_within_25m",
                    ReentryKind::FailedStart { .. } => "failed_start_retained_reclaim",
                    ReentryKind::CostBasisReset { .. } => "cost_basis_retained_reclaim",
                    ReentryKind::FreshHighReset { .. } => "cost_basis_fresh_high_reclaim",
                };
                let trade_id = storage.open_trade(
                    self.pulse,
                    now,
                    variant.profile.id,
                    &watch.latest,
                    entry_price,
                    desired_notional_usd,
                )?;
                storage.event(
                    self.pulse,
                    now,
                    variant.profile.id,
                    &watch.latest,
                    "paper_reentry_buy",
                    &format!(
                        "profile={}; entry_price={entry_price:.12}; notional_usd={desired_notional_usd:.2}; trigger={trigger}",
                        variant.profile.name,
                    ),
                )?;
                variant.workers.insert(
                    mint.clone(),
                    Worker::Position(Position {
                        trade_id,
                        opened_at: now,
                        probe_entry_price: entry_price,
                        probe_signal_buy_usd: 0.0,
                        probe_signal_buy_share: 0.0,
                        probe_signal_price_return_pct: 0.0,
                        entry_price,
                        high_price: mark_price,
                        peak_mark_return_pct: 0.0,
                        peak_rolling_buy_usd: 0.0,
                        exhaustion_started_at: None,
                        probe_scale_started_at: None,
                        probe_scale_anchor_price: 0.0,
                        scale_breakout_started_at: None,
                        scale_breakout_anchor_price: 0.0,
                        // Only a failed-start reset preserves both tranches.
                        // Cost-basis and mature re-entries remain one tranche.
                        scale_stage: if preserves_two_tranches { 1 } else { 2 },
                        last_scale_at: now,
                        last_scale_price: entry_price,
                        deployed_notional_usd: desired_notional_usd,
                        gross_deployed_notional_usd: desired_notional_usd,
                        realized_partial_gross_pnl_usd: 0.0,
                        realized_partial_pnl_usd: 0.0,
                        profit_shock_deleveraged: false,
                        scaled_in: true,
                        funded_probation_started_at: Some(now),
                        funded_probation_graduated: false,
                        cost_basis_reset_used: matches!(
                            watch.kind,
                            ReentryKind::CostBasisReset { .. }
                        ),
                        last_flow_check_second: None,
                        heikin_ashi_5m: watch.heikin_ashi_5m.clone(),
                        heikin_ashi_1m: watch.heikin_ashi_1m.clone(),
                        consecutive_green_5m_heikin_ashi: 0,
                        consecutive_red_1m_heikin_ashi: 0,
                        last_persisted_at: Some(now),
                        latest: watch.latest.clone(),
                    }),
                );
            }
            self.reentry_qualifications += 1;
        }
        Ok(())
    }
}

fn promote_candidates(
    pulse: u64,
    now: DateTime<Utc>,
    variant: &mut Variant,
    radar: &mut HashMap<String, RadarState>,
    trending: &[TokenSnapshot],
    max_candidates: usize,
    collection_only: bool,
    collection_campaigns: &mut HashMap<String, CollectionCampaignLatch>,
    storage: &Storage,
    pending_fingerprints: &mut Vec<FingerprintRequest>,
) -> Result<Vec<String>> {
    let mut quarantined = Vec::new();
    for (index, token) in trending.iter().enumerate() {
        if variant.workers.len() >= max_candidates {
            break;
        }
        let streak = radar.get(&token.id).map(|state| state.streak).unwrap_or(0);
        if streak < variant.profile.discovery_pulses
            || variant.workers.contains_key(&token.id)
            || (collection_only && collection_campaigns.contains_key(&token.id))
        {
            continue;
        }
        let episode_id =
            storage.open_candidate_episode(pulse, now, variant.profile.id, index + 1, token)?;
        if collection_only {
            let campaign_id = storage.open_collection_campaign(&token.id, now, episode_id)?;
            collection_campaigns.insert(
                token.id.clone(),
                CollectionCampaignLatch {
                    id: campaign_id,
                    last_seen_at: now,
                    last_fresh_activity_at: now,
                    below_gate_since: None,
                },
            );
        }
        let quarantine_reasons = radar
            .get(&token.id)
            .map(|state| state.quarantine_reasons.clone())
            .unwrap_or_default();
        if collection_only && !quarantine_reasons.is_empty() {
            let reason = quarantine_reasons.join("; ");
            storage.quarantine_candidate_episode(episode_id, now, &reason)?;
            storage.event(
                pulse,
                now,
                variant.profile.id,
                token,
                "candidate_quarantined_obvious_churn",
                &reason,
            )?;
            warn!(mint = token.id, %reason, "obvious manufactured-churn candidate quarantined");
            quarantined.push(token.id.clone());
            continue;
        }
        storage.mark_candidate_fingerprint_pending(episode_id)?;
        pending_fingerprints.push(FingerprintRequest {
            episode_id,
            mint: token.id.clone(),
        });
        let buy_volume = token
            .stats5m
            .as_ref()
            .and_then(|stats| stats.buy_volume)
            .unwrap_or(0.0);
        let buy_share = {
            let total = token.total_volume_5m();
            if total > 0.0 { buy_volume / total } else { 0.0 }
        };
        let buy_mcap_ratio = buy_volume_mcap_ratio(token);
        storage.event(
            pulse,
            now,
            variant.profile.id,
            token,
            "candidate_promoted",
            &format!(
                "profile={}; consecutive_volume_qualified_pulses={streak}; buy_volume_5m_usd={buy_volume:.2}; buy_share={buy_share:.3}; buy_mcap_ratio={buy_mcap_ratio:.6}",
                variant.profile.name,
            ),
        )?;
        debug!(
            profile = variant.profile.name,
            token = token.label(),
            mint = token.id,
            streak,
            "candidate promoted"
        );
        variant.workers.insert(
            token.id.clone(),
            Worker::Candidate(Candidate {
                episode_id,
                promoted_at: now,
                promoted_pulse: pulse,
                evaluation_count: 0,
                last_persisted_at: None,
                high_price: token.usd_price.unwrap_or(0.0),
                recent_min_buy_share: None,
                heikin_ashi_5m: HeikinAshiState::default(),
                heikin_ashi_1m: HeikinAshiState::default(),
                latest: token.clone(),
            }),
        );
    }
    Ok(quarantined)
}

#[allow(clippy::too_many_arguments)]
fn process_workers(
    config: &Config,
    pulse: u64,
    now: DateTime<Utc>,
    variant: &mut Variant,
    latest: &HashMap<String, TokenSnapshot>,
    histories: &HashMap<String, VecDeque<FlowSample>>,
    exact_flow: &HashMap<String, VecDeque<ExactFlowEvent>>,
    exact_ready_at: &HashMap<String, DateTime<Utc>>,
    storage: &Storage,
) -> Result<Vec<EndedWorker>> {
    let mut ended_mints = Vec::new();
    let mints = variant.workers.keys().cloned().collect::<Vec<_>>();
    for mint in mints {
        let Some(worker) = variant.workers.remove(&mint) else {
            continue;
        };
        let ended_latest = match &worker {
            Worker::Candidate(candidate) => candidate.latest.clone(),
            Worker::Position(position) => position.latest.clone(),
        };
        let (
            ended_heikin_ashi_5m,
            ended_heikin_ashi_1m,
            ended_heikin_ashi_started_at,
            ended_cost_basis_reset_used,
        ) = match &worker {
            Worker::Candidate(candidate) => (
                candidate.heikin_ashi_5m.clone(),
                candidate.heikin_ashi_1m.clone(),
                candidate.promoted_at,
                false,
            ),
            Worker::Position(position) => (
                position.heikin_ashi_5m.clone(),
                position.heikin_ashi_1m.clone(),
                position.opened_at,
                position.cost_basis_reset_used,
            ),
        };
        let next = match worker {
            Worker::Candidate(candidate) => process_candidate(
                config,
                pulse,
                now,
                &variant.profile,
                candidate,
                latest.get(&mint),
                histories.get(&mint),
                exact_flow.get(&mint),
                exact_ready_at.get(&mint).copied(),
                storage,
            )?,
            Worker::Position(position) => process_position(
                config,
                pulse,
                now,
                &variant.profile,
                position,
                latest.get(&mint),
                histories.get(&mint),
                exact_flow.get(&mint),
                storage,
            )?,
        };
        if let Some(worker) = next {
            variant.workers.insert(mint.clone(), worker);
        } else {
            let latest_closed_trade = storage.latest_closed_trade(&mint)?;
            ended_mints.push(EndedWorker {
                mint,
                latest_closed_trade,
                latest: ended_latest,
                heikin_ashi_5m: ended_heikin_ashi_5m,
                heikin_ashi_1m: ended_heikin_ashi_1m,
                heikin_ashi_started_at: ended_heikin_ashi_started_at,
                cost_basis_reset_used: ended_cost_basis_reset_used,
            });
        }
    }
    Ok(ended_mints)
}

struct EndedWorker {
    mint: String,
    latest_closed_trade: Option<LatestClosedTrade>,
    latest: TokenSnapshot,
    heikin_ashi_5m: HeikinAshiState,
    heikin_ashi_1m: HeikinAshiState,
    heikin_ashi_started_at: DateTime<Utc>,
    cost_basis_reset_used: bool,
}

fn apply_ended_worker_radar_state(
    radar: &mut HashMap<String, RadarState>,
    ended: &EndedWorker,
    pulse: u64,
    _now: DateTime<Utc>,
) {
    let exit_reason = ended
        .latest_closed_trade
        .as_ref()
        .and_then(|trade| trade.exit_reason.as_deref());
    reset_radar_streak(radar, &ended.mint, pulse);
    let funded_exit = ended
        .latest_closed_trade
        .as_ref()
        .is_some_and(|trade| trade.notional_usd > f64::EPSILON);
    if funded_exit {
        let state = radar.entry(ended.mint.clone()).or_insert(RadarState {
            streak: 0,
            recent_qualifications: VecDeque::new(),
            last_pulse: pulse,
            last_buy_volume_5m: 0.0,
            last_num_buys_5m: None,
            last_mcap: None,
            last_liquidity: None,
            quarantine_reasons: Vec::new(),
            cooldown_until: None,
            awaiting_reentry_confirmation: true,
            reentry_used: false,
            failed_start_resets: 0,
        });
        state.awaiting_reentry_confirmation = true;
        state.cooldown_until = None;
        if exit_reason == Some("failed_start_no_cushion") {
            state.failed_start_resets = state.failed_start_resets.saturating_add(1);
        }
    } else if exit_reason.as_deref().is_some_and(collapse_style_exit) {
        // Virtual/candidate collapse gets the ordinary radar reset. Funded
        // exits are handled only by the 25-minute exact-flow HA watcher.
        reset_radar_streak(radar, &ended.mint, pulse);
    }
}

fn collapse_style_exit(reason: &str) -> bool {
    matches!(
        reason,
        "heikin_ashi_cost_basis_guard"
            | "heikin_ashi_collapse_guard"
            | "negative_flow_catalyst"
            | "virtual_probe_invalidated"
            | "virtual_probe_expired"
    )
}

fn reentry_kind_for_exit(
    exit_reason: Option<&str>,
    entry_price: f64,
    exit_price: f64,
) -> ReentryKind {
    match exit_reason {
        Some("failed_start_no_cushion") => ReentryKind::FailedStart {
            failed_entry_price: entry_price,
        },
        // A defensive cost-basis exit is intentionally reversible. Reclaim
        // whichever is higher—the old cost basis or the defensive exit—then
        // prove that the reclaim is retained.
        Some("heikin_ashi_cost_basis_guard") => ReentryKind::CostBasisReset {
            reclaim_price: entry_price.max(exit_price),
        },
        _ => ReentryKind::Mature,
    }
}

impl ReentryKind {
    fn and_then_cost_basis_reset_available(self, available: bool, prior_trade_high: f64) -> Self {
        if !available && matches!(self, Self::CostBasisReset { .. }) {
            Self::FreshHighReset {
                reclaim_price: prior_trade_high,
            }
        } else {
            self
        }
    }
}

fn next_reentry_green_count(previous: usize, green: bool) -> usize {
    if green { previous + 1 } else { 0 }
}

fn first_full_candle_start_after(timestamp: i64, candle_seconds: i64) -> i64 {
    let current_start = candle_start_ts(timestamp, candle_seconds);
    if timestamp == current_start {
        current_start
    } else {
        current_start + candle_seconds
    }
}

fn reset_radar_streak(radar: &mut HashMap<String, RadarState>, mint: &str, pulse: u64) {
    if let Some(state) = radar.get_mut(mint) {
        // The previous episode cannot donate its Jupiter streak to the next
        // one. Three newly-qualified decisions must accrue before re-promotion.
        state.streak = 0;
        state.recent_qualifications.clear();
        state.last_pulse = pulse;
    }
}

fn collection_campaign_is_locked(
    campaigns: &mut HashMap<String, CollectionCampaignLatch>,
    mint: &str,
    now: DateTime<Utc>,
    base_qualifies: bool,
    fresh_activity: bool,
    storage: &Storage,
) -> Result<bool> {
    let Some(campaign) = campaigns.get_mut(mint) else {
        return Ok(false);
    };
    let unseen_seconds = now
        .signed_duration_since(campaign.last_seen_at)
        .num_seconds();
    let inactive_seconds = now
        .signed_duration_since(campaign.last_fresh_activity_at)
        .num_seconds();
    let below_gate_seconds = campaign
        .below_gate_since
        .map(|started| now.signed_duration_since(started).num_seconds())
        .unwrap_or(0);
    let reset_reason = if unseen_seconds >= COLLECTION_INACTIVITY_RESET_SECONDS {
        Some("not_seen_for_30m")
    } else if inactive_seconds >= COLLECTION_INACTIVITY_RESET_SECONDS {
        Some("no_fresh_activity_for_30m")
    } else if below_gate_seconds >= COLLECTION_BELOW_GATE_RESET_SECONDS {
        Some("below_observation_gate_for_15m")
    } else {
        None
    };
    if let Some(reason) = reset_reason {
        storage.close_collection_campaign(campaign.id, now, reason)?;
        campaigns.remove(mint);
        return Ok(false);
    }

    campaign.last_seen_at = now;
    if fresh_activity {
        campaign.last_fresh_activity_at = now;
    }
    if base_qualifies {
        campaign.below_gate_since = None;
    } else if campaign.below_gate_since.is_none() {
        campaign.below_gate_since = Some(now);
    }
    storage.update_collection_campaign(
        campaign.id,
        campaign.last_seen_at,
        campaign.last_fresh_activity_at,
        campaign.below_gate_since,
    )?;
    Ok(true)
}

#[allow(clippy::too_many_arguments)]
fn process_candidate(
    config: &Config,
    pulse: u64,
    now: DateTime<Utc>,
    profile: &EntryProfile,
    mut candidate: Candidate,
    snapshot: Option<&TokenSnapshot>,
    history: Option<&VecDeque<FlowSample>>,
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    exact_ready_at: Option<DateTime<Utc>>,
    storage: &Storage,
) -> Result<Option<Worker>> {
    if let Some(snapshot) = snapshot {
        candidate.latest = snapshot.clone();
    }
    let current_price = candidate.latest.usd_price.unwrap_or(0.0);
    candidate.high_price = candidate.high_price.max(current_price);
    candidate.evaluation_count += 1;
    let heikin_ashi_warmup_start = candidate.promoted_at
        - ChronoDuration::from_std(config.heikin_ashi_warmup).unwrap_or(ChronoDuration::zero());
    let _ = update_heikin_ashi_state(
        &mut candidate.heikin_ashi_5m,
        exact_events,
        heikin_ashi_warmup_start,
        now,
        HEIKIN_ASHI_5M_CANDLE_SECONDS,
    );
    let _ = update_heikin_ashi_state(
        &mut candidate.heikin_ashi_1m,
        exact_events,
        heikin_ashi_warmup_start,
        now,
        HEIKIN_ASHI_1M_CANDLE_SECONDS,
    );

    // Every promotion/re-promotion must earn a fresh confirmation window.
    // An already-open Helius stream proves transport readiness, not that the
    // current resurgence has persisted long enough to trade.
    let confirmation_started_at =
        exact_ready_at.map(|ready_at| ready_at.max(candidate.promoted_at));
    let mut evaluation = evaluate_entry(
        config,
        profile,
        &candidate.latest,
        history,
        exact_events,
        confirmation_started_at,
        now,
    );
    if let Some((window_seconds, minimum_share)) = candidate.recent_min_buy_share {
        let recent = flow_metrics(
            history,
            exact_events,
            now,
            window_seconds,
            config.flow_bucket.as_secs().min(window_seconds).max(1),
        );
        if recent.buy_share < minimum_share {
            evaluation.qualifies = false;
            evaluation.reasons.push("weak_recent_reentry_flow");
        }
    }
    if evaluation.qualifies {
        let required_cash = config.notional_usd * config.probe_fraction;
        if storage.paper_account()?.available_cash_usd() + f64::EPSILON < required_cash {
            evaluation.qualifies = false;
            evaluation.reasons.push("insufficient_paper_cash");
        }
    }
    let persist = evaluation.qualifies
        || candidate.last_persisted_at.is_none_or(|last| {
            now.signed_duration_since(last)
                .to_std()
                .is_ok_and(|elapsed| elapsed >= config.metric_persist_interval)
        });
    if persist {
        storage.worker_observation(
            pulse,
            now,
            profile.id,
            "candidate",
            evaluation.qualifies,
            &candidate.latest,
        )?;
        storage.update_candidate_episode(
            candidate.episode_id,
            &candidate.latest,
            evaluation.qualifies,
        )?;
        storage.entry_evaluation(EntryEvaluationRecord {
            pulse,
            observed_at: now,
            profile_id: profile.id,
            profile_name: profile.name,
            token: &candidate.latest,
            qualifies: evaluation.qualifies,
            minimum_buy_usd: evaluation.minimum_buy_usd,
            metrics: &evaluation.metrics,
            rejection_reasons: &evaluation.reasons,
        })?;
        candidate.last_persisted_at = Some(now);
    }

    if evaluation.qualifies
        && !config.collection_only
        && let Some(mark_price) = candidate.latest.usd_price.filter(|price| *price > 0.0)
    {
        let entry_price = mark_price * (1.0 + config.entry_slippage_bps / 10_000.0);
        let initial_notional_usd = config.notional_usd * config.probe_fraction;
        let trade_id = storage.open_trade(
            pulse,
            now,
            profile.id,
            &candidate.latest,
            entry_price,
            initial_notional_usd,
        )?;
        storage.finish_candidate_episode(candidate.episode_id, "entered", now, Some(trade_id))?;
        let entry_event = if initial_notional_usd > 0.0 {
            "paper_buy"
        } else {
            "virtual_probe_started"
        };
        storage.event(
                pulse,
                now,
                profile.id,
                &candidate.latest,
                entry_event,
                &format!(
                    "profile={}; entry_price={entry_price:.12}; notional_usd={:.2}; exact_buy_rolling_usd={:.2}; buy_share={:.3}; active_buckets={}; price_return_pct={:.3}",
                    profile.name,
                    initial_notional_usd,
                    evaluation.metrics.buy_usd,
                    evaluation.metrics.buy_share,
                    evaluation.metrics.active_buckets,
                    evaluation.metrics.price_return_pct,
                ),
            )?;
        info!(
            profile = profile.name,
            token = candidate.latest.label(),
            mint = candidate.latest.id,
            entry_price,
            notional_usd = initial_notional_usd,
            exact_buy_usd = evaluation.metrics.buy_usd,
            buy_share = evaluation.metrics.buy_share,
            "virtual probe / paper entry"
        );
        return Ok(Some(Worker::Position(Position {
            trade_id,
            opened_at: now,
            probe_entry_price: entry_price,
            probe_signal_buy_usd: evaluation.metrics.buy_usd,
            probe_signal_buy_share: evaluation.metrics.buy_share,
            probe_signal_price_return_pct: evaluation.metrics.price_return_pct,
            entry_price,
            high_price: mark_price,
            peak_mark_return_pct: 0.0,
            peak_rolling_buy_usd: evaluation.metrics.buy_usd,
            exhaustion_started_at: None,
            probe_scale_started_at: None,
            probe_scale_anchor_price: 0.0,
            scale_breakout_started_at: None,
            scale_breakout_anchor_price: 0.0,
            scale_stage: if config.probe_fraction >= 1.0 { 2 } else { 0 },
            last_scale_at: now,
            last_scale_price: entry_price,
            deployed_notional_usd: initial_notional_usd,
            gross_deployed_notional_usd: initial_notional_usd,
            realized_partial_gross_pnl_usd: 0.0,
            realized_partial_pnl_usd: 0.0,
            profit_shock_deleveraged: false,
            scaled_in: config.probe_fraction >= 1.0,
            funded_probation_started_at: (config.probe_fraction >= 1.0).then_some(now),
            funded_probation_graduated: false,
            cost_basis_reset_used: false,
            last_flow_check_second: None,
            heikin_ashi_5m: candidate.heikin_ashi_5m,
            heikin_ashi_1m: candidate.heikin_ashi_1m,
            consecutive_green_5m_heikin_ashi: 0,
            consecutive_red_1m_heikin_ashi: 0,
            last_persisted_at: Some(now),
            latest: candidate.latest,
        })));
    }

    if now.signed_duration_since(candidate.promoted_at).to_std()? >= config.candidate_timeout {
        let outcome = if config.collection_only {
            "observation_complete"
        } else {
            "expired"
        };
        storage.finish_candidate_episode(candidate.episode_id, outcome, now, None)?;
        storage.event(
            pulse,
            now,
            profile.id,
            &candidate.latest,
            if config.collection_only {
                "observation_complete"
            } else {
                "candidate_expired"
            },
            &format!(
                "profile={}; promoted_pulse={}; evaluations={}; last_rejections={}",
                profile.name,
                candidate.promoted_pulse,
                candidate.evaluation_count,
                evaluation.reasons.join("|")
            ),
        )?;
        return Ok(None);
    }
    Ok(Some(Worker::Candidate(candidate)))
}

#[allow(clippy::too_many_arguments)]
fn process_position(
    config: &Config,
    pulse: u64,
    now: DateTime<Utc>,
    profile: &EntryProfile,
    mut position: Position,
    snapshot: Option<&TokenSnapshot>,
    history: Option<&VecDeque<FlowSample>>,
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    storage: &Storage,
) -> Result<Option<Worker>> {
    if let Some(snapshot) = snapshot {
        position.latest = snapshot.clone();
    }
    let Some(mark_price) = position.latest.usd_price.filter(|price| *price > 0.0) else {
        warn!(
            profile = profile.name,
            mint = position.latest.id,
            "position has no current price"
        );
        return Ok(Some(Worker::Position(position)));
    };
    let previous_high_price = position.high_price;
    position.high_price = position.high_price.max(mark_price);
    let closed_heikin_ashi_5m = update_heikin_ashi_state(
        &mut position.heikin_ashi_5m,
        exact_events,
        position.opened_at,
        now,
        HEIKIN_ASHI_5M_CANDLE_SECONDS,
    );
    let previous_closed_heikin_ashi_1m = position.heikin_ashi_1m.previous;
    let closed_heikin_ashi_1m = update_heikin_ashi_state(
        &mut position.heikin_ashi_1m,
        exact_events,
        position.opened_at,
        now,
        HEIKIN_ASHI_1M_CANDLE_SECONDS,
    );
    if let Some(candle) = closed_heikin_ashi_5m {
        if candle.close > candle.open {
            position.consecutive_green_5m_heikin_ashi += 1;
        } else {
            position.consecutive_green_5m_heikin_ashi = 0;
        }
        storage.event(
            pulse,
            now,
            profile.id,
            &position.latest,
            "paper_heikin_ashi_5m_close",
            &format!(
                "profile={}; start_ts={}; open={:.12}; high={:.12}; low={:.12}; close={:.12}; color={}; consecutive_green_5m={}",
                profile.name,
                candle.start_ts,
                candle.open,
                candle.high,
                candle.low,
                candle.close,
                if candle.close < candle.open { "red" } else { "green" },
                position.consecutive_green_5m_heikin_ashi,
            ),
        )?;
    }
    if let Some(candle) = closed_heikin_ashi_1m {
        let is_red = candle.close < candle.open;
        let is_meaningful_red = meaningful_red_heikin_ashi(
            candle,
            previous_closed_heikin_ashi_1m,
            &position.heikin_ashi_1m.recent_green_body_returns,
            config.heikin_ashi_red_body_vs_green_ratio,
            config.heikin_ashi_red_max_upper_wick_body_ratio,
        );
        if is_meaningful_red {
            position.consecutive_red_1m_heikin_ashi += 1;
        } else {
            position.consecutive_red_1m_heikin_ashi = 0;
        }
        storage.event(
            pulse,
            now,
            profile.id,
            &position.latest,
            "paper_heikin_ashi_1m_close",
            &format!(
                "profile={}; start_ts={}; open={:.12}; high={:.12}; low={:.12}; close={:.12}; color={}; meaningful_red={is_meaningful_red}; consecutive_meaningful_red_1m={}",
                profile.name,
                candle.start_ts,
                candle.open,
                candle.high,
                candle.low,
                candle.close,
                if is_red { "red" } else { "green" },
                position.consecutive_red_1m_heikin_ashi,
            ),
        )?;
    }
    let heikin_ashi_5m_red_close =
        closed_heikin_ashi_5m.is_some_and(|candle| candle.close < candle.open);
    if !heikin_ashi_5m_red_close && position.last_flow_check_second == Some(now.timestamp()) {
        return Ok(Some(Worker::Position(position)));
    }
    position.last_flow_check_second = Some(now.timestamp());
    let flow_now = now - ChronoDuration::seconds(1);
    let metrics = flow_metrics(
        history,
        exact_events,
        flow_now,
        config.flow_window.as_secs(),
        config.flow_bucket.as_secs(),
    );
    let fast_metrics = flow_metrics(
        history,
        exact_events,
        flow_now,
        config.exit_fast_window.as_secs(),
        config.exit_fast_bucket.as_secs(),
    );
    let continuation_metrics = flow_metrics(
        history,
        exact_events,
        flow_now,
        config.continuation_hold.as_secs(),
        config.exit_fast_bucket.as_secs(),
    );
    position.peak_rolling_buy_usd = position.peak_rolling_buy_usd.max(metrics.buy_usd);

    let total_flow = metrics.buy_usd + metrics.sell_usd;
    let buy_share = if total_flow > 0.0 {
        metrics.buy_usd / total_flow
    } else {
        0.0
    };
    let fast_total_flow = fast_metrics.buy_usd + fast_metrics.sell_usd;
    let fast_sell_share = if fast_total_flow > 0.0 {
        fast_metrics.sell_usd / fast_total_flow
    } else {
        0.0
    };
    let fast_net_sell_usd = (fast_metrics.sell_usd - fast_metrics.buy_usd).max(0.0);
    let required_net_sell_usd = config
        .exit_min_net_sell_usd
        .max(position.latest.liquidity.unwrap_or(0.0) * config.exit_min_net_sell_liquidity_ratio);
    let buy_exhausted = position.peak_rolling_buy_usd > 0.0
        && metrics.buy_usd <= position.peak_rolling_buy_usd * config.exit_buy_exhaustion_ratio;
    let exhaustion_signal = buy_exhausted && buy_share <= config.exit_exhaustion_max_buy_share;
    let mut mark_return_pct = (mark_price / position.entry_price - 1.0) * 100.0;
    position.peak_mark_return_pct = position.peak_mark_return_pct.max(mark_return_pct);
    if position.scaled_in
        && !position.funded_probation_graduated
        && mark_return_pct >= config.failed_start_cushion_pct
    {
        position.funded_probation_graduated = true;
    }
    let funded_probation_age = position
        .funded_probation_started_at
        .and_then(|started| flow_now.signed_duration_since(started).to_std().ok());
    let seconds_at_or_below_entry = position
        .funded_probation_started_at
        .map(|started| {
            seconds_at_or_below_price(
                exact_events,
                flow_now,
                started,
                config.failed_start_residence_window,
                position.entry_price,
                mark_price,
            )
        })
        .unwrap_or_default();
    let failed_start_no_cushion = position.scaled_in
        && !position.funded_probation_graduated
        && funded_probation_age.is_some_and(|age| {
            age >= config.failed_start_probation
                || (age >= config.failed_start_grace
                    && mark_price <= position.entry_price
                    && seconds_at_or_below_entry
                        >= config.failed_start_max_at_or_below_entry.as_secs_f64())
        });
    let probe_runup_pct = (mark_price / position.probe_entry_price - 1.0) * 100.0;
    let probe_age = flow_now
        .signed_duration_since(position.opened_at)
        .to_std()
        .unwrap_or_default();
    let next_scale_stage = position.scale_stage + 1;
    let fresh_stage_metrics = FlowMetrics::default();
    let fresh_stage_minimum_buy_usd = 0.0;
    // The violent lane uses the already-qualified rolling signal and funds
    // immediately when price response itself is overwhelming. The ordinary
    // lane observes one fixed window; individual weak ticks never reset it.
    let probe_signal = FlowMetrics {
        buy_usd: position.probe_signal_buy_usd,
        buy_share: position.probe_signal_buy_share,
        price_return_pct: position.probe_signal_price_return_pct,
        ..FlowMetrics::default()
    };
    let overwhelming_flow = overwhelming_flow_qualifies(config, &probe_signal);
    let renewed_positive_flow = renewed_positive_flow_qualifies(config, &fast_metrics);
    let breadth_gate = BreadthGate {
        available: false,
        qualifies: true,
        buy_transactions: 0,
        traders: 0,
        net_buyers: 0,
        required_buy_transactions: 0,
        required_traders: 0,
        required_net_buyers: 0,
    };
    let (mut scale_in_now, scale_trigger) = if position.scale_stage == 0 {
        position.scale_breakout_started_at = None;
        position.scale_breakout_anchor_price = 0.0;
        if overwhelming_flow {
            position.probe_scale_started_at = None;
            position.probe_scale_anchor_price = 0.0;
            (true, "overwhelming_flow")
        } else {
            if position.probe_scale_started_at.is_none() {
                position.probe_scale_started_at = Some(flow_now);
                position.probe_scale_anchor_price = position.probe_entry_price;
            }
            let started_at = position.probe_scale_started_at.unwrap();
            let held = flow_now
                .signed_duration_since(started_at)
                .to_std()
                .is_ok_and(|duration| duration >= config.continuation_hold);
            let qualifies = held
                && continuation_quality_qualifies(
                    config,
                    &continuation_metrics,
                    mark_price,
                    position.high_price,
                    position.probe_scale_anchor_price,
                );
            (qualifies, "retained_displacement")
        }
    } else {
        position.probe_scale_started_at = None;
        position.probe_scale_anchor_price = 0.0;
        if position.scale_stage != 1 {
            position.scale_breakout_started_at = None;
            position.scale_breakout_anchor_price = 0.0;
            (false, "none")
        } else {
            if position.scale_breakout_started_at.is_none()
                && renewed_positive_flow
                && mark_price > previous_high_price
            {
                position.scale_breakout_started_at = Some(flow_now);
                position.scale_breakout_anchor_price = mark_price;
            }
            let breakout_holds = position.scale_breakout_started_at.is_some()
                && renewed_positive_flow
                && mark_price
                    >= position.scale_breakout_anchor_price
                        * (1.0 - config.scale_breakout_max_pullback_pct / 100.0);
            if !breakout_holds {
                position.scale_breakout_started_at = None;
                position.scale_breakout_anchor_price = 0.0;
                (false, "none")
            } else {
                let held = flow_now
                    .signed_duration_since(position.scale_breakout_started_at.unwrap())
                    .to_std()
                    .is_ok_and(|duration| duration >= config.scale_breakout_hold)
                    && funded_scale_is_accretive(
                        mark_price,
                        position.entry_price,
                        position.last_scale_price,
                    );
                (held, "renewed_flow_breakout")
            }
        }
    };
    if failed_start_no_cushion {
        scale_in_now = false;
    }
    if scale_in_now {
        let available_cash_usd = storage.paper_account()?.available_cash_usd().max(0.0);
        let next_stage = if config.compound_portfolio_after_probe {
            next_scale_stage
        } else {
            2
        };
        let desired_total_notional_usd = if config.compound_portfolio_after_probe {
            let liquidity_cap_usd =
                position.latest.liquidity.unwrap_or(0.0) * config.compound_scale_liquidity_fraction;
            let portfolio_cap_usd = position.deployed_notional_usd + available_cash_usd;
            let stage_target_usd = match next_stage {
                1 => config.scale_stage_one_usd,
                2 => config.scale_stage_two_usd,
                _ => portfolio_cap_usd,
            };
            stage_target_usd
                .min(portfolio_cap_usd)
                .min(liquidity_cap_usd)
        } else {
            config.notional_usd
        };
        let added_notional_usd =
            (desired_total_notional_usd - position.deployed_notional_usd).max(0.0);
        if added_notional_usd <= f64::EPSILON {
            position.probe_scale_started_at = Some(flow_now);
        } else if available_cash_usd + f64::EPSILON < added_notional_usd {
            position.probe_scale_started_at = Some(flow_now);
        } else {
            let pre_scale_return_pct = mark_return_pct;
            let scale_price = mark_price * (1.0 + config.entry_slippage_bps / 10_000.0);
            let total_notional_usd = position.deployed_notional_usd + added_notional_usd;
            let weighted_units = position.deployed_notional_usd / position.entry_price
                + added_notional_usd / scale_price;
            position.entry_price = total_notional_usd / weighted_units;
            position.deployed_notional_usd = total_notional_usd;
            position.gross_deployed_notional_usd += added_notional_usd;
            position.scaled_in = true;
            // Every material change to weighted cost gets its own short proof
            // period. This prevents a late add from inheriting an old cushion.
            position.funded_probation_started_at = Some(flow_now);
            position.funded_probation_graduated = false;
            position.scale_stage = next_stage;
            position.last_scale_at = flow_now;
            position.last_scale_price = scale_price;
            position.consecutive_green_5m_heikin_ashi = 0;
            position.probe_scale_started_at = None;
            position.probe_scale_anchor_price = 0.0;
            position.scale_breakout_started_at = None;
            position.scale_breakout_anchor_price = 0.0;
            mark_return_pct = (mark_price / position.entry_price - 1.0) * 100.0;
            position.high_price = mark_price;
            position.peak_mark_return_pct = mark_return_pct;
            storage.scale_trade(
                position.trade_id,
                position.entry_price,
                position.deployed_notional_usd,
            )?;
            storage.event(
                pulse,
                now,
                profile.id,
                &position.latest,
                "paper_scale_in",
                &format!(
                    "profile={}; stage={next_stage}; trigger={scale_trigger}; scale_price={scale_price:.12}; added_notional_usd={:.2}; total_notional_usd={:.2}; weighted_entry_price={:.12}; probe_runup_pct={probe_runup_pct:.4}; probe_age_seconds={:.1}; pre_scale_return_pct={pre_scale_return_pct:.4}; mark_return_pct={mark_return_pct:.4}; five_minute_buy_usd={:.2}; five_minute_buy_share={buy_share:.4}; overwhelming_buy_usd={:.2}; overwhelming_buy_share={:.4}; overwhelming_price_return_pct={:.4}; breadth_available={}; buy_transactions_5m={}; traders_5m={}; net_buyers_5m={}; required_buy_transactions_5m={}; required_traders_5m={}; required_net_buyers_5m={}; fresh_buy_usd={:.2}; fresh_minimum_buy_usd={fresh_stage_minimum_buy_usd:.2}; fresh_buy_share={:.4}; fresh_active_buckets={}; fresh_price_return_pct={:.4}",
                    profile.name,
                    added_notional_usd,
                    position.deployed_notional_usd,
                    position.entry_price,
                    probe_age.as_secs_f64(),
                    metrics.buy_usd,
                    metrics.buy_usd,
                    metrics.buy_share,
                    metrics.price_return_pct,
                    breadth_gate.available,
                    breadth_gate.buy_transactions,
                    breadth_gate.traders,
                    breadth_gate.net_buyers,
                    breadth_gate.required_buy_transactions,
                    breadth_gate.required_traders,
                    breadth_gate.required_net_buyers,
                    fresh_stage_metrics.buy_usd,
                    fresh_stage_metrics.buy_share,
                    fresh_stage_metrics.active_buckets,
                    fresh_stage_metrics.price_return_pct,
                ),
            )?;
        }
    }
    let virtual_probe = position.deployed_notional_usd <= f64::EPSILON;
    let virtual_probe_stop = virtual_probe
        && config.probe_hard_stop_loss_pct > 0.0
        && mark_return_pct <= -config.probe_hard_stop_loss_pct;
    let pullback_from_high_pct = if position.high_price > 0.0 {
        (mark_price / position.high_price - 1.0) * 100.0
    } else {
        0.0
    };
    let weak_flow_for_cost_basis = if config.cost_basis_require_both_flow_signals {
        buy_share <= config.exit_exhaustion_max_buy_share
            && fast_sell_share >= config.exit_min_sell_share
    } else {
        buy_share <= config.exit_exhaustion_max_buy_share
            || fast_sell_share >= config.exit_min_sell_share
    };
    let probe_profit_guard = !position.scaled_in
        && position.peak_mark_return_pct >= config.probe_profit_guard_trigger_pct
        && pullback_from_high_pct <= -config.probe_profit_guard_max_pullback_pct
        && (buy_share <= config.exit_exhaustion_max_buy_share
            || fast_sell_share >= config.exit_min_sell_share);
    let exhaustion = if exhaustion_signal {
        let started_at = position.exhaustion_started_at.get_or_insert(flow_now);
        flow_now
            .signed_duration_since(*started_at)
            .to_std()
            .is_ok_and(|duration| duration >= config.exit_exhaustion_confirmation)
    } else {
        position.exhaustion_started_at = None;
        false
    };
    let exhaustion_exit = exhaustion && virtual_probe;
    // Calculate the exact raw-price boundary at which the currently forming
    // 5m HA candle would turn red. This replaces the old arbitrary "another
    // 7.5% down" forecast and tells us what waiting for HA confirmation would
    // actually mean for this candle and this cost basis.
    let projected_ha_red_price =
        heikin_ashi_red_close_boundary(&position.heikin_ashi_5m, mark_price);
    let projected_ha_exit_price = projected_ha_red_price.map(|boundary| mark_price.min(boundary));
    let projected_ha_exit_return_pct = projected_ha_exit_price.map(|exit_mark| {
        projected_exit_net_return_pct(
            position.entry_price,
            exit_mark,
            config.exit_slippage_bps,
            config.round_trip_fee_bps,
        )
    });
    let closed_1m_meaningful_red = closed_heikin_ashi_1m.is_some_and(|candle| {
        meaningful_red_heikin_ashi(
            candle,
            previous_closed_heikin_ashi_1m,
            &position.heikin_ashi_1m.recent_green_body_returns,
            config.heikin_ashi_red_body_vs_green_ratio,
            config.heikin_ashi_red_max_upper_wick_body_ratio,
        )
    });
    let unabsorbed_selling = fast_sell_share >= config.exit_min_sell_share
        && fast_metrics.price_return_pct < 0.0
        && fast_metrics.sell_active_buckets >= 2;
    let cost_basis_flow_weak = weak_flow_for_cost_basis && unabsorbed_selling;
    let trailing_raw_high = trailing_high_price(
        exact_events,
        flow_now,
        config.exit_fast_window.as_secs() as i64,
        mark_price,
    );
    let raw_deterioration_drawdown_pct = (mark_price / trailing_raw_high - 1.0) * 100.0;
    let raw_deterioration = raw_deterioration_holds(
        mark_price,
        trailing_raw_high,
        config.exit_raw_deterioration_drawdown_pct,
    );
    let projected_exit_has_safe_cushion = projected_ha_exit_return_pct
        .is_some_and(|value| value >= config.heikin_ashi_safe_exit_return_pct);
    // Regime one dynamically owns every inadequately cushioned position. A
    // trade that once graduated from failed-start probation can return here if
    // its cushion later disappears; graduation is not permanent immunity from
    // cost-basis protection. It exits only when unabsorbed selling accompanies
    // either confirmed lower-timeframe HA deterioration or a material raw-price
    // break. Raw price alone is never a fifth exit guard.
    let projected_cost_basis_guard = cost_basis_guard_holds(
        position.scaled_in,
        projected_ha_red_price.is_some(),
        projected_exit_has_safe_cushion,
        position.consecutive_red_1m_heikin_ashi >= 2,
        raw_deterioration,
        cost_basis_flow_weak,
        heikin_ashi_5m_red_close,
    );
    // Regime zero: a near-instant 50% collapse is not ordinary volatility and
    // gets no HA or flow grace period.
    let catastrophic_trailing_high = trailing_high_price(
        exact_events,
        flow_now,
        CATASTROPHIC_COLLAPSE_WINDOW_SECONDS,
        mark_price,
    );
    let catastrophic_drawdown_pct = (mark_price / catastrophic_trailing_high - 1.0) * 100.0;
    let catastrophic_collapse = catastrophic_collapse_holds(
        position.scaled_in,
        mark_price,
        catastrophic_trailing_high,
        CATASTROPHIC_COLLAPSE_DRAWDOWN_PCT,
    );
    let funded_exit_reason = funded_position_exit_reason(
        position.scaled_in,
        catastrophic_collapse,
        failed_start_no_cushion,
        projected_cost_basis_guard,
        heikin_ashi_5m_red_close,
    );

    // Regime two owns every adequately cushioned position. If waiting for 5m
    // HA would surrender most MFE, unabsorbed selling plus either a defended
    // structure break or material raw deterioration cuts risk in half once.
    // The remainder keeps riding under normal HA management.
    let defended_green_5m_low = position
        .heikin_ashi_5m
        .previous
        .filter(|candle| candle.close >= candle.open)
        .map(|candle| candle.low);
    let mfe_retention_ratio = projected_ha_exit_return_pct
        .filter(|_| position.peak_mark_return_pct > 0.0)
        .map(|value| value.max(0.0) / position.peak_mark_return_pct);
    let profit_shock_now = funded_exit_reason.is_none()
        && profit_shock_holds(
            position.scaled_in,
            position.profit_shock_deleveraged,
            projected_exit_has_safe_cushion,
            mfe_retention_ratio,
            config.profit_shock_min_retention_ratio,
            defended_green_5m_low,
            mark_price,
            raw_deterioration,
            unabsorbed_selling,
            heikin_ashi_5m_red_close,
        );

    if profit_shock_now {
        let trim_cost_usd = position.deployed_notional_usd * config.profit_shock_exit_fraction;
        let trim_price = mark_price * (1.0 - config.exit_slippage_bps / 10_000.0);
        let trim_gross_return = trim_price / position.entry_price - 1.0;
        let trim_net_return = trim_gross_return - config.round_trip_fee_bps / 10_000.0;
        let trim_gross_pnl_usd = trim_cost_usd * trim_gross_return;
        let trim_pnl_usd = trim_cost_usd * trim_net_return;
        position.deployed_notional_usd -= trim_cost_usd;
        position.realized_partial_gross_pnl_usd += trim_gross_pnl_usd;
        position.realized_partial_pnl_usd += trim_pnl_usd;
        position.profit_shock_deleveraged = true;
        storage.record_partial_exit(
            position.trade_id,
            position.deployed_notional_usd,
            position.realized_partial_gross_pnl_usd,
            position.realized_partial_pnl_usd,
            now,
            trim_price,
        )?;
        storage.event(
            pulse,
            now,
            profile.id,
            &position.latest,
            "paper_profit_shock_deleveraging",
            &format!(
                "profile={}; exit_fraction={:.4}; exit_cost_usd={trim_cost_usd:.2}; exit_price={trim_price:.12}; exit_net_return_pct={:.4}; exit_pnl_usd={trim_pnl_usd:.4}; remaining_notional_usd={:.2}; peak_mark_return_pct={:.4}; projected_ha_exit_return_pct={:.4}; mfe_retention_ratio={:.4}; defended_green_5m_low={:.12}",
                profile.name,
                config.profit_shock_exit_fraction,
                trim_net_return * 100.0,
                position.deployed_notional_usd,
                position.peak_mark_return_pct,
                projected_ha_exit_return_pct.unwrap_or_default(),
                mfe_retention_ratio.unwrap_or_default(),
                defended_green_5m_low.unwrap_or_default(),
            ),
        )?;
    }

    if catastrophic_collapse {
        storage.event(
            pulse,
            now,
            profile.id,
            &position.latest,
            "paper_catastrophic_collapse",
            &format!(
                "profile={}; mark_price={mark_price:.12}; trailing_5s_high={catastrophic_trailing_high:.12}; trailing_5s_drawdown_pct={catastrophic_drawdown_pct:.4}; threshold_pct={CATASTROPHIC_COLLAPSE_DRAWDOWN_PCT:.4}",
                profile.name,
            ),
        )?;
    }

    if failed_start_no_cushion {
        storage.event(
            pulse,
            now,
            profile.id,
            &position.latest,
            "paper_failed_start_exit",
            &format!(
                "profile={}; weighted_entry_price={:.12}; mark_price={mark_price:.12}; mark_return_pct={mark_return_pct:.4}; probation_age_seconds={:.1}; seconds_at_or_below_entry={seconds_at_or_below_entry:.1}; required_cushion_pct={:.4}",
                profile.name,
                position.entry_price,
                funded_probation_age.map(|age| age.as_secs_f64()).unwrap_or_default(),
                config.failed_start_cushion_pct,
            ),
        )?;
    }

    if projected_cost_basis_guard {
        storage.event(
            pulse,
            now,
            profile.id,
            &position.latest,
            "paper_heikin_ashi_cost_basis_guard",
            &format!(
                "profile={}; weighted_entry_price={:.12}; mark_price={mark_price:.12}; mark_return_pct={mark_return_pct:.4}; projected_ha_red_price={:.12}; projected_ha_exit_price={:.12}; projected_ha_exit_return_pct={:.4}; required_safe_exit_return_pct={:.4}; closed_1m_meaningful_red={closed_1m_meaningful_red}; consecutive_meaningful_red_1m={}; raw_deterioration={raw_deterioration}; trailing_raw_high={trailing_raw_high:.12}; raw_deterioration_drawdown_pct={raw_deterioration_drawdown_pct:.4}; weak_flow_now={cost_basis_flow_weak}; five_minute_buy_share={buy_share:.4}; fast_sell_share={fast_sell_share:.4}; fast_price_return_pct={:.4}; fast_sell_active_buckets={}",
                profile.name,
                position.entry_price,
                projected_ha_red_price.unwrap_or_default(),
                projected_ha_exit_price.unwrap_or_default(),
                projected_ha_exit_return_pct.unwrap_or_default(),
                config.heikin_ashi_safe_exit_return_pct,
                position.consecutive_red_1m_heikin_ashi,
                fast_metrics.price_return_pct,
                fast_metrics.sell_active_buckets,
            ),
        )?;
    }

    let persist = position.last_persisted_at.is_none_or(|last| {
        now.signed_duration_since(last)
            .to_std()
            .is_ok_and(|elapsed| elapsed >= config.metric_persist_interval)
    });
    if persist {
        storage.worker_observation(
            pulse,
            now,
            profile.id,
            "position",
            !(virtual_probe_stop
                || probe_profit_guard
                || funded_exit_reason.is_some()
                || exhaustion_exit),
            &position.latest,
        )?;
        position.last_persisted_at = Some(now);
    }

    let exit_reason = if virtual_probe_stop {
        Some("virtual_probe_invalidated")
    } else if probe_profit_guard {
        Some("probe_profit_guard")
    } else if let Some(reason) = funded_exit_reason {
        Some(reason)
    } else if exhaustion_exit {
        Some("virtual_probe_expired")
    } else {
        None
    };

    let Some(reason) = exit_reason else {
        return Ok(Some(Worker::Position(position)));
    };

    let exit_price = mark_price * (1.0 - config.exit_slippage_bps / 10_000.0);
    let realized_gross = exit_price / position.entry_price - 1.0;
    let realized_net = realized_gross - config.round_trip_fee_bps / 10_000.0;
    let remaining_gross_pnl_usd = position.deployed_notional_usd * realized_gross;
    let remaining_pnl_usd = position.deployed_notional_usd * realized_net;
    let total_gross_pnl_usd = position.realized_partial_gross_pnl_usd + remaining_gross_pnl_usd;
    let pnl_usd = position.realized_partial_pnl_usd + remaining_pnl_usd;
    let realized_gross = if position.gross_deployed_notional_usd > f64::EPSILON {
        total_gross_pnl_usd / position.gross_deployed_notional_usd
    } else {
        realized_gross
    };
    let realized_net = if position.gross_deployed_notional_usd > f64::EPSILON {
        pnl_usd / position.gross_deployed_notional_usd
    } else {
        realized_net
    };
    storage.close_trade(ClosedTrade {
        trade_id: position.trade_id,
        closed_at: now,
        exit_price,
        high_price: position.high_price,
        gross_return_pct: realized_gross * 100.0,
        net_return_pct: realized_net * 100.0,
        pnl_usd,
        reason,
    })?;
    storage.event(
        pulse,
        now,
        profile.id,
        &position.latest,
        "paper_sell",
        &format!(
            "profile={}; reason={reason}; exit_price={exit_price:.12}; net_return_pct={:.4}; pnl_usd={pnl_usd:.4}; peak_mark_return_pct={:.4}; pullback_from_high_pct={pullback_from_high_pct:.4}; five_minute_buy_usd={:.2}; five_minute_sell_usd={:.2}; five_minute_buy_share={buy_share:.4}; peak_five_minute_buy_usd={:.2}; fast_buy_usd={:.2}; fast_sell_usd={:.2}; fast_sell_share={fast_sell_share:.4}; fast_net_sell_usd={fast_net_sell_usd:.2}; required_net_sell_usd={required_net_sell_usd:.2}",
            profile.name,
            realized_net * 100.0,
            position.peak_mark_return_pct,
            metrics.buy_usd,
            metrics.sell_usd,
            position.peak_rolling_buy_usd,
            fast_metrics.buy_usd,
            fast_metrics.sell_usd,
        ),
    )?;
    info!(
        profile = profile.name,
        token = position.latest.label(),
        mint = position.latest.id,
        reason,
        net_return_pct = realized_net * 100.0,
        pnl_usd,
        "paper sell"
    );
    Ok(None)
}

fn profit_shock_holds(
    funded: bool,
    already_completed: bool,
    safe_ha_exit_cushion: bool,
    mfe_retention_ratio: Option<f64>,
    minimum_retention_ratio: f64,
    defended_green_5m_low: Option<f64>,
    mark_price: f64,
    raw_deterioration: bool,
    unabsorbed_selling: bool,
    completed_red_5m_heikin_ashi: bool,
) -> bool {
    funded
        && !already_completed
        && safe_ha_exit_cushion
        && mfe_retention_ratio.is_some_and(|ratio| ratio < minimum_retention_ratio)
        && (raw_deterioration || defended_green_5m_low.is_some_and(|low| mark_price < low))
        && unabsorbed_selling
        && !completed_red_5m_heikin_ashi
}

#[allow(clippy::too_many_arguments)]
fn fresh_scale_stage_gate(
    config: &Config,
    profile: &EntryProfile,
    token: &TokenSnapshot,
    history: Option<&VecDeque<FlowSample>>,
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    now: DateTime<Utc>,
    last_scale_at: DateTime<Utc>,
    last_scale_price: f64,
    mark_price: f64,
) -> (bool, FlowMetrics, f64) {
    let window_seconds = config.scale_stage_fresh_window.as_secs().max(1);
    let metrics = flow_metrics(
        history,
        exact_events,
        now,
        window_seconds,
        config.flow_bucket.as_secs(),
    );
    let minimum_buy_usd = minimum_entry_buy_usd(config, profile, token) * window_seconds as f64
        / profile.confirmation_seconds.max(1) as f64;
    let available_buckets = window_seconds.div_ceil(config.flow_bucket.as_secs().max(1)) as usize;
    let required_buckets = config.scale_stage_min_active_buckets.min(available_buckets);
    let elapsed = now
        .signed_duration_since(last_scale_at)
        .to_std()
        .unwrap_or_default();
    let return_since_scale_pct = if last_scale_price > 0.0 {
        (mark_price / last_scale_price - 1.0) * 100.0
    } else {
        0.0
    };
    let qualifies = fresh_scale_stage_qualifies(
        &metrics,
        minimum_buy_usd,
        config.scale_stage_min_buy_share,
        required_buckets,
        config.scale_stage_min_price_return_pct,
        return_since_scale_pct,
        elapsed,
        config.scale_stage_fresh_window,
    );
    (qualifies, metrics, minimum_buy_usd)
}

#[allow(clippy::too_many_arguments)]
fn fresh_scale_stage_qualifies(
    metrics: &FlowMetrics,
    minimum_buy_usd: f64,
    minimum_buy_share: f64,
    minimum_active_buckets: usize,
    minimum_price_return_pct: f64,
    return_since_scale_pct: f64,
    elapsed: std::time::Duration,
    fresh_window: std::time::Duration,
) -> bool {
    elapsed >= fresh_window
        && metrics.buy_usd >= minimum_buy_usd
        && metrics.buy_share >= minimum_buy_share
        && metrics.active_buckets >= minimum_active_buckets
        && metrics.price_return_pct >= minimum_price_return_pct
        && return_since_scale_pct >= minimum_price_return_pct
}

fn scale_stage_return_hurdle_holds(
    current_stage: u8,
    mark_return_pct: f64,
    stage_two_min_return_pct: f64,
) -> bool {
    match current_stage {
        0 => true,
        1 => mark_return_pct >= stage_two_min_return_pct,
        _ => false,
    }
}

fn scale_stage_is_not_late(
    current_stage: u8,
    mark_return_pct: f64,
    maximum_pre_scale_return_pct: f64,
) -> bool {
    current_stage == 0 || mark_return_pct <= maximum_pre_scale_return_pct
}

fn funded_scale_is_accretive(
    mark_price: f64,
    weighted_entry_price: f64,
    last_scale_price: f64,
) -> bool {
    mark_price >= weighted_entry_price && mark_price >= last_scale_price
}

fn overwhelming_flow_qualifies(config: &Config, metrics: &FlowMetrics) -> bool {
    metrics.buy_usd >= config.overwhelming_flow_min_buy_usd
        && metrics.buy_share >= config.overwhelming_flow_min_buy_share
        && metrics.price_return_pct >= config.overwhelming_flow_min_price_return_pct
}

fn continuation_quality_qualifies(
    config: &Config,
    metrics: &FlowMetrics,
    mark_price: f64,
    high_price: f64,
    anchor_price: f64,
) -> bool {
    if anchor_price <= 0.0 || high_price <= anchor_price || mark_price <= anchor_price {
        return false;
    }
    let peak_advance = high_price / anchor_price - 1.0;
    let retained_advance = mark_price / anchor_price - 1.0;
    let retention_ratio = retained_advance / peak_advance;
    metrics.buy_share >= config.continuation_min_buy_share
        && retained_advance * 100.0 >= config.continuation_min_price_return_pct
        && retention_ratio >= config.continuation_min_high_retention_ratio
}

fn renewed_positive_flow_qualifies(config: &Config, metrics: &FlowMetrics) -> bool {
    metrics.buy_usd > metrics.sell_usd
        && metrics.buy_share >= config.continuation_min_buy_share
        && metrics.price_return_pct > 0.0
}

fn scale_breadth_gate(
    config: &Config,
    next_stage: u8,
    token: &TokenSnapshot,
    metrics: &FlowMetrics,
) -> BreadthGate {
    let (required_buy_transactions, required_traders, required_net_buyers) = if next_stage == 2 {
        (
            config.scale_stage_two_min_buy_transactions,
            config.scale_stage_two_min_traders,
            config.scale_stage_two_min_net_buyers,
        )
    } else {
        (0, 0, 0)
    };

    if next_stage == 1 {
        let stats = token.stats5m.as_ref();
        return BreadthGate {
            available: stats.is_some(),
            qualifies: true,
            buy_transactions: stats.and_then(|value| value.num_buys).unwrap_or(0),
            traders: stats.and_then(|value| value.num_traders).unwrap_or(0),
            net_buyers: stats.and_then(|value| value.num_net_buyers).unwrap_or(0),
            required_buy_transactions,
            required_traders,
            required_net_buyers,
        };
    }

    if metrics.unique_traders > 0 {
        return BreadthGate {
            available: true,
            qualifies: metrics.buy_transactions >= required_buy_transactions
                && metrics.unique_traders >= required_traders
                && metrics.net_buyers >= required_net_buyers as i64,
            buy_transactions: metrics.buy_transactions,
            traders: metrics.unique_traders,
            net_buyers: metrics.net_buyers,
            required_buy_transactions,
            required_traders,
            required_net_buyers,
        };
    }

    let Some(stats) = token.stats5m.as_ref() else {
        // Historical Helius replays currently lack Jupiter's historical
        // breadth fields. Preserve replay behavior until those are decoded.
        return BreadthGate {
            available: false,
            qualifies: true,
            buy_transactions: 0,
            traders: 0,
            net_buyers: 0,
            required_buy_transactions,
            required_traders,
            required_net_buyers,
        };
    };
    let (Some(buy_transactions), Some(traders), Some(net_buyers)) =
        (stats.num_buys, stats.num_traders, stats.num_net_buyers)
    else {
        return BreadthGate {
            available: false,
            qualifies: false,
            buy_transactions: stats.num_buys.unwrap_or(0),
            traders: stats.num_traders.unwrap_or(0),
            net_buyers: stats.num_net_buyers.unwrap_or(0),
            required_buy_transactions,
            required_traders,
            required_net_buyers,
        };
    };
    BreadthGate {
        available: true,
        qualifies: buy_transactions >= required_buy_transactions
            && traders >= required_traders
            && net_buyers >= required_net_buyers as i64,
        buy_transactions,
        traders,
        net_buyers,
        required_buy_transactions,
        required_traders,
        required_net_buyers,
    }
}

fn funded_position_exit_reason(
    funded: bool,
    catastrophic_collapse: bool,
    failed_start_no_cushion: bool,
    cost_basis_at_risk: bool,
    completed_red_5m_heikin_ashi: bool,
) -> Option<&'static str> {
    if !funded {
        return None;
    }
    if catastrophic_collapse {
        Some("catastrophic_collapse")
    } else if failed_start_no_cushion {
        Some("failed_start_no_cushion")
    } else if completed_red_5m_heikin_ashi {
        Some("heikin_ashi_5m_red_close")
    } else if cost_basis_at_risk {
        Some("heikin_ashi_cost_basis_guard")
    } else {
        None
    }
}

fn seconds_at_or_below_price(
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    now: DateTime<Utc>,
    probation_started_at: DateTime<Utc>,
    window: std::time::Duration,
    threshold_price: f64,
    fallback_price: f64,
) -> f64 {
    let cutoff =
        (now - ChronoDuration::from_std(window).unwrap_or_default()).max(probation_started_at);
    let mut cursor = cutoff;
    let mut price = exact_events
        .into_iter()
        .flatten()
        .filter(|event| event.observed_at <= cutoff && event.price_usd > 0.0)
        .next_back()
        .map(|event| event.price_usd)
        .unwrap_or(fallback_price);
    let mut below_seconds = 0.0;
    for event in exact_events.into_iter().flatten().filter(|event| {
        event.observed_at > cutoff && event.observed_at <= now && event.price_usd > 0.0
    }) {
        if price <= threshold_price {
            below_seconds += event
                .observed_at
                .signed_duration_since(cursor)
                .num_milliseconds()
                .max(0) as f64
                / 1_000.0;
        }
        cursor = event.observed_at;
        price = event.price_usd;
    }
    if price <= threshold_price {
        below_seconds +=
            now.signed_duration_since(cursor).num_milliseconds().max(0) as f64 / 1_000.0;
    }
    below_seconds
}

fn trailing_high_price(
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    now: DateTime<Utc>,
    window_seconds: i64,
    fallback_price: f64,
) -> f64 {
    let cutoff = now - ChronoDuration::seconds(window_seconds);
    exact_events
        .into_iter()
        .flatten()
        .filter(|event| event.observed_at >= cutoff && event.observed_at <= now)
        .map(|event| event.price_usd)
        .filter(|price| price.is_finite() && *price > 0.0)
        .fold(fallback_price, f64::max)
}

fn catastrophic_collapse_holds(
    funded: bool,
    mark_price: f64,
    trailing_high_price: f64,
    maximum_drawdown_pct: f64,
) -> bool {
    funded
        && mark_price > 0.0
        && trailing_high_price > 0.0
        && (mark_price / trailing_high_price - 1.0) * 100.0 <= -maximum_drawdown_pct
}

fn raw_deterioration_holds(
    mark_price: f64,
    trailing_high_price: f64,
    maximum_drawdown_pct: f64,
) -> bool {
    mark_price > 0.0
        && trailing_high_price > 0.0
        && maximum_drawdown_pct > 0.0
        && (mark_price / trailing_high_price - 1.0) * 100.0 <= -maximum_drawdown_pct
}

fn evaluate_entry(
    config: &Config,
    profile: &EntryProfile,
    token: &TokenSnapshot,
    history: Option<&VecDeque<FlowSample>>,
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    exact_ready_at: Option<DateTime<Utc>>,
    now: DateTime<Utc>,
) -> EntryEvaluation {
    let mut metrics = flow_metrics(
        history,
        exact_events,
        now,
        profile.confirmation_seconds,
        config.flow_bucket.as_secs(),
    );
    // Confirmation is elapsed monitoring time, not the spacing between the
    // oldest and newest swaps in the rolling window. Sparse swaps should not
    // make a fully observed window appear younger than it is.
    metrics.history_seconds = exact_ready_at
        .map(|ready_at| monitoring_seconds(ready_at, now))
        .unwrap_or(0.0);
    let liquidity = token.liquidity.unwrap_or(0.0);
    let minimum_buy_usd = minimum_entry_buy_usd(config, profile, token);
    let available_buckets = profile
        .confirmation_seconds
        .div_ceil(config.flow_bucket.as_secs()) as usize;
    let required_buckets = profile.min_active_buckets.min(available_buckets);

    let mut reasons = Vec::new();
    if exact_ready_at.is_none() {
        reasons.push("exact_flow_not_ready");
    }
    if !token.usd_price.is_some_and(|price| price > 0.0) {
        reasons.push("no_price");
    }
    if token.mcap.unwrap_or(0.0) < config.min_entry_mcap_usd {
        reasons.push("below_entry_mcap_floor");
    }
    if token.mcap.unwrap_or(f64::INFINITY) > config.max_entry_mcap_usd {
        reasons.push("above_entry_mcap_ceiling");
    }
    if liquidity < config.min_liquidity_usd {
        reasons.push("low_liquidity");
    }
    if metrics.history_seconds + 0.5 < profile.confirmation_seconds as f64 {
        reasons.push("insufficient_history");
    }
    if metrics.buy_usd < minimum_buy_usd {
        reasons.push("low_rolling_buy_volume");
    }
    if metrics.buy_share < profile.min_buy_share {
        reasons.push("low_buy_share");
    }
    if metrics.active_buckets < required_buckets {
        reasons.push("insufficient_active_buckets");
    }
    if metrics.price_return_pct < profile.min_price_return_pct {
        reasons.push("price_not_advancing");
    }
    EntryEvaluation {
        qualifies: reasons.is_empty(),
        minimum_buy_usd,
        metrics,
        reasons,
    }
}

fn monitoring_seconds(ready_at: DateTime<Utc>, now: DateTime<Utc>) -> f64 {
    now.signed_duration_since(ready_at)
        .num_milliseconds()
        .max(0) as f64
        / 1_000.0
}

fn minimum_entry_buy_usd(config: &Config, profile: &EntryProfile, token: &TokenSnapshot) -> f64 {
    let mcap_floor = token
        .mcap
        .filter(|mcap| *mcap > 0.0)
        .map(|mcap| mcap * config.discovery_min_buy_mcap_ratio)
        .unwrap_or(0.0);
    profile.buy_floor_usd.max(mcap_floor)
}

fn buy_volume_mcap_ratio(token: &TokenSnapshot) -> f64 {
    let buy_volume = token
        .stats5m
        .as_ref()
        .and_then(|stats| stats.buy_volume)
        .unwrap_or(0.0);
    token
        .mcap
        .filter(|mcap| *mcap > 0.0)
        .map(|mcap| buy_volume / mcap)
        .unwrap_or(0.0)
}

/// Deliberately narrow sanitation for economically absurd activity. These are
/// quarantines, not entry gates: plausible failures remain in the dataset.
fn obvious_churn_reasons(
    token: &TokenSnapshot,
    previous_mcap: Option<f64>,
    previous_liquidity: Option<f64>,
) -> Vec<String> {
    let mut reasons = Vec::new();
    let mcap = token.mcap.or(token.fdv).unwrap_or(0.0);
    let liquidity = token.liquidity.unwrap_or(0.0);
    let volume_5m = token.total_volume_5m();
    if liquidity > 0.0 && liquidity < 10_000.0 {
        reasons.push(format!("liquidity_usd={liquidity:.2}<10000"));
    }
    if mcap > 0.0 && liquidity / mcap < 0.01 {
        reasons.push(format!("liquidity_mcap_ratio={:.5}<0.01", liquidity / mcap));
    }
    if mcap > 0.0 && volume_5m / mcap > 3.0 {
        reasons.push(format!("volume_5m_mcap_ratio={:.3}>3", volume_5m / mcap));
    }
    if liquidity > 0.0 && volume_5m / liquidity > 30.0 {
        reasons.push(format!(
            "volume_5m_liquidity_ratio={:.3}>30",
            volume_5m / liquidity
        ));
    }
    if let Some(volume_24h) = token.total_volume_24h()
        && mcap > 0.0
        && volume_24h / mcap > 100.0
    {
        reasons.push(format!(
            "volume_24h_mcap_ratio={:.3}>100",
            volume_24h / mcap
        ));
    }
    if let Some(stats) = token.stats5m.as_ref() {
        let organic_volume =
            stats.buy_organic_volume.unwrap_or(0.0) + stats.sell_organic_volume.unwrap_or(0.0);
        let organic_data_available =
            stats.buy_organic_volume.is_some() || stats.sell_organic_volume.is_some();
        if organic_data_available
            && mcap > 0.0
            && volume_5m / mcap > 1.0
            && volume_5m > 0.0
            && organic_volume / volume_5m < 0.01
            && token.organic_score.is_some_and(|score| score < 20.0)
        {
            reasons.push(format!(
                "extreme_turnover_with_organic_share={:.5}_and_score_below_20",
                organic_volume / volume_5m
            ));
        }
    }
    if let (Some(previous_mcap), Some(previous_liquidity)) = (previous_mcap, previous_liquidity)
        && previous_mcap > 0.0
        && previous_liquidity > 0.0
        && mcap / previous_mcap <= 0.60
        && liquidity / previous_liquidity <= 0.60
    {
        reasons.push(format!(
            "mcap_and_liquidity_collapsed_40pct;mcap_ratio={:.3};liquidity_ratio={:.3}",
            mcap / previous_mcap,
            liquidity / previous_liquidity
        ));
    }
    reasons
}

fn flow_metrics(
    history: Option<&VecDeque<FlowSample>>,
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    now: DateTime<Utc>,
    window_seconds: u64,
    bucket_seconds: u64,
) -> FlowMetrics {
    let Some(history) = history else {
        return FlowMetrics::default();
    };
    let cutoff = now - ChronoDuration::seconds(window_seconds as i64);
    let samples = history
        .iter()
        .filter(|sample| sample.at >= cutoff && sample.at <= now)
        .collect::<Vec<_>>();
    if samples.is_empty() {
        return FlowMetrics::default();
    }
    let events = exact_events
        .into_iter()
        .flatten()
        .filter(|event| event.observed_at >= cutoff && event.observed_at <= now)
        .collect::<Vec<_>>();
    let buys = events
        .iter()
        .filter(|event| event.buy)
        .map(|event| event.notional_usd)
        .sum::<f64>();
    let sells = events
        .iter()
        .filter(|event| !event.buy)
        .map(|event| event.notional_usd)
        .sum::<f64>();
    let largest_buy = events
        .iter()
        .filter(|event| event.buy)
        .map(|event| event.notional_usd)
        .fold(0.0_f64, f64::max);
    let mut active_buckets = HashSet::new();
    let mut sell_active_buckets = HashSet::new();
    let mut trader_flow: HashMap<&str, f64> = HashMap::new();
    let mut buy_signatures = HashSet::new();
    for event in &events {
        let age = now
            .signed_duration_since(event.observed_at)
            .num_seconds()
            .max(0) as u64;
        if event.buy {
            active_buckets.insert(age / bucket_seconds.max(1));
            buy_signatures.insert(event.signature.as_str());
        } else {
            sell_active_buckets.insert(age / bucket_seconds.max(1));
        }
        if let Some(trader) = event.trader.as_deref() {
            *trader_flow.entry(trader).or_default() += if event.buy {
                event.notional_usd
            } else {
                -event.notional_usd
            };
        }
    }

    let first_price = samples
        .first()
        .and_then(|sample| sample.token.usd_price)
        .unwrap_or(0.0);
    let last_price = samples
        .last()
        .and_then(|sample| sample.token.usd_price)
        .unwrap_or(0.0);
    let minimum_price = samples
        .iter()
        .filter_map(|sample| sample.token.usd_price.filter(|price| *price > 0.0))
        .fold(f64::INFINITY, f64::min);
    let total = buys + sells;
    FlowMetrics {
        history_seconds: samples
            .last()
            .unwrap()
            .at
            .signed_duration_since(samples.first().unwrap().at)
            .num_milliseconds() as f64
            / 1_000.0,
        buy_usd: buys,
        sell_usd: sells,
        buy_share: if total > 0.0 { buys / total } else { 0.0 },
        largest_buy_share: if buys > 0.0 { largest_buy / buys } else { 1.0 },
        active_buckets: active_buckets.len(),
        sell_active_buckets: sell_active_buckets.len(),
        price_return_pct: if first_price > 0.0 && last_price > 0.0 {
            (last_price / first_price - 1.0) * 100.0
        } else {
            0.0
        },
        runup_from_low_pct: if minimum_price.is_finite() && minimum_price > 0.0 && last_price > 0.0
        {
            (last_price / minimum_price - 1.0) * 100.0
        } else {
            0.0
        },
        buy_transactions: buy_signatures.len() as u64,
        unique_traders: trader_flow.len() as u64,
        net_buyers: trader_flow.values().filter(|flow| **flow > 0.0).count() as i64,
    }
}

fn update_heikin_ashi_state(
    state: &mut HeikinAshiState,
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    opened_at: DateTime<Utc>,
    now: DateTime<Utc>,
    candle_seconds: i64,
) -> Option<HeikinAshiCandle> {
    let mut last_closed = None;
    if let Some(exact_events) = exact_events {
        let mut new_events = Vec::new();
        for event in exact_events.iter().rev() {
            // Historical replays keep the whole decoded window in memory.
            // Never let the HA state see a swap that had not happened yet.
            if event.observed_at > now {
                continue;
            }
            if event.observed_at < opened_at {
                break;
            }
            if state.processed_signatures.contains(&event.signature) {
                break;
            }
            if event.price_usd > 0.0 {
                new_events.push(event);
            }
        }
        for event in new_events.into_iter().rev() {
            close_completed_heikin_ashi_candles(
                state,
                candle_start_ts(event.observed_at.timestamp(), candle_seconds),
                &mut last_closed,
            );
            apply_price_to_raw_candle(state, event.observed_at, event.price_usd, candle_seconds);
            state.processed_signatures.insert(event.signature.clone());
        }
    }
    close_completed_heikin_ashi_candles(
        state,
        candle_start_ts(now.timestamp(), candle_seconds),
        &mut last_closed,
    );
    if let Some(raw) = state.raw
        && raw.start_ts + candle_seconds <= now.timestamp()
    {
        last_closed = Some(close_raw_heikin_ashi_candle(state, raw));
        state.raw = None;
    }
    last_closed
}

fn apply_price_to_raw_candle(
    state: &mut HeikinAshiState,
    observed_at: DateTime<Utc>,
    price: f64,
    candle_seconds: i64,
) {
    let start_ts = candle_start_ts(observed_at.timestamp(), candle_seconds);
    match &mut state.raw {
        Some(raw) if raw.start_ts == start_ts => {
            raw.high = raw.high.max(price);
            raw.low = raw.low.min(price);
            raw.close = price;
        }
        Some(raw) if raw.start_ts > start_ts => {}
        _ => {
            state.raw = Some(RawCandle {
                start_ts,
                open: price,
                high: price,
                low: price,
                close: price,
            });
        }
    }
}

fn close_completed_heikin_ashi_candles(
    state: &mut HeikinAshiState,
    next_start_ts: i64,
    last_closed: &mut Option<HeikinAshiCandle>,
) {
    if let Some(raw) = state.raw
        && raw.start_ts < next_start_ts
    {
        *last_closed = Some(close_raw_heikin_ashi_candle(state, raw));
        state.raw = None;
    }
}

fn close_raw_heikin_ashi_candle(state: &mut HeikinAshiState, raw: RawCandle) -> HeikinAshiCandle {
    let close = (raw.open + raw.high + raw.low + raw.close) / 4.0;
    let open = state
        .previous
        .map(|previous| (previous.open + previous.close) / 2.0)
        .unwrap_or((raw.open + raw.close) / 2.0);
    let candle = HeikinAshiCandle {
        start_ts: raw.start_ts,
        open,
        high: raw.high.max(open).max(close),
        low: raw.low.min(open).min(close),
        close,
    };
    state.previous = Some(candle);
    if candle.close > candle.open && candle.open > 0.0 {
        state
            .recent_green_body_returns
            .push_back((candle.close / candle.open - 1.0).abs());
        while state.recent_green_body_returns.len() > 3 {
            state.recent_green_body_returns.pop_front();
        }
    }
    candle
}

fn project_heikin_ashi_candle(
    state: &HeikinAshiState,
    projected_close_price: f64,
) -> Option<HeikinAshiCandle> {
    let mut raw = state.raw?;
    if projected_close_price <= 0.0 {
        return None;
    }
    raw.high = raw.high.max(projected_close_price);
    raw.low = raw.low.min(projected_close_price);
    raw.close = projected_close_price;
    let close = (raw.open + raw.high + raw.low + raw.close) / 4.0;
    let open = state
        .previous
        .map(|previous| (previous.open + previous.close) / 2.0)
        .unwrap_or((raw.open + raw.close) / 2.0);
    Some(HeikinAshiCandle {
        start_ts: raw.start_ts,
        open,
        high: raw.high.max(open).max(close),
        low: raw.low.min(open).min(close),
        close,
    })
}

/// Exact raw close at which the active 5m HA candle changes from red to green.
/// Prices below the returned boundary project red; prices above it project
/// green. This is intentionally candle-state-derived rather than a fixed
/// percentage forecast.
fn heikin_ashi_red_close_boundary(state: &HeikinAshiState, reference_price: f64) -> Option<f64> {
    let raw = state.raw?;
    if !reference_price.is_finite() || reference_price <= 0.0 {
        return None;
    }
    let epsilon = (raw.low.min(reference_price) * 1e-9).max(f64::MIN_POSITIVE);
    let is_red = |price: f64| {
        project_heikin_ashi_candle(state, price).is_some_and(|candle| candle.close < candle.open)
    };
    if !is_red(epsilon) {
        // Even a near-zero close would leave this highly smoothed candle green.
        // Waiting for this candle cannot protect the position at any positive
        // price, so its effective executable boundary is zero—not "unknown."
        return Some(0.0);
    }
    let mut high = reference_price
        .max(raw.high)
        .max(state.previous.map(|candle| candle.high).unwrap_or(0.0))
        .max(epsilon * 2.0);
    for _ in 0..32 {
        if !is_red(high) {
            break;
        }
        high *= 2.0;
    }
    if is_red(high) {
        return None;
    }
    let mut low = epsilon;
    for _ in 0..64 {
        let midpoint = (low + high) / 2.0;
        if is_red(midpoint) {
            low = midpoint;
        } else {
            high = midpoint;
        }
    }
    Some(high)
}

fn projected_exit_net_return_pct(
    entry_price: f64,
    projected_mark_price: f64,
    exit_slippage_bps: f64,
    round_trip_fee_bps: f64,
) -> f64 {
    if entry_price <= 0.0 || projected_mark_price <= 0.0 {
        return f64::NEG_INFINITY;
    }
    let exit_price = projected_mark_price * (1.0 - exit_slippage_bps / 10_000.0);
    ((exit_price / entry_price - 1.0) - round_trip_fee_bps / 10_000.0) * 100.0
}

fn candle_start_ts(timestamp: i64, candle_seconds: i64) -> i64 {
    timestamp.div_euclid(candle_seconds) * candle_seconds
}

fn cost_basis_guard_holds(
    funded: bool,
    active_5m_has_red_boundary: bool,
    projected_exit_has_safe_cushion: bool,
    two_consecutive_meaningful_red_1m: bool,
    raw_deterioration: bool,
    unabsorbed_weak_flow: bool,
    completed_red_5m_heikin_ashi: bool,
) -> bool {
    funded
        && !projected_exit_has_safe_cushion
        && ((active_5m_has_red_boundary && two_consecutive_meaningful_red_1m) || raw_deterioration)
        && unabsorbed_weak_flow
        && !completed_red_5m_heikin_ashi
}

fn meaningful_red_heikin_ashi(
    candle: HeikinAshiCandle,
    previous: Option<HeikinAshiCandle>,
    recent_green_body_returns: &VecDeque<f64>,
    minimum_body_vs_green_ratio: f64,
    maximum_upper_wick_body_ratio: f64,
) -> bool {
    if candle.close >= candle.open || candle.open <= 0.0 {
        return false;
    }

    let body = candle.open - candle.close;
    let body_return = body / candle.open;
    let mut green_bodies: Vec<f64> = recent_green_body_returns.iter().copied().collect();
    green_bodies.sort_by(f64::total_cmp);
    let median_green_body = green_bodies.get(green_bodies.len() / 2).copied();
    let body_is_material = median_green_body
        .is_some_and(|green| green > 0.0 && body_return >= green * minimum_body_vs_green_ratio);
    let upper_wick = (candle.high - candle.open).max(0.0);
    let strong_bearish_shape = body > 0.0 && upper_wick / body <= maximum_upper_wick_body_ratio;
    let broke_prior_structure = previous.is_some_and(|prior| candle.close < prior.low);

    body_is_material && (strong_bearish_shape || broke_prior_structure)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::WindowStats;
    use crate::{config::Config, helius::FlowUpdate, storage::Storage};
    use chrono::TimeZone;
    use rusqlite::OptionalExtension;
    use tempfile::NamedTempFile;

    #[derive(Debug)]
    struct TradeRow {
        status: String,
        entry_price: f64,
        exit_price: Option<f64>,
        high_price: Option<f64>,
        notional_usd: f64,
        net_return_pct: Option<f64>,
        pnl_usd: Option<f64>,
    }

    impl TradeRow {
        fn mfe_pct(&self) -> f64 {
            self.high_price
                .filter(|high| *high > 0.0 && self.entry_price > 0.0)
                .map(|high| (high / self.entry_price - 1.0) * 100.0)
                .unwrap_or(0.0)
        }

        fn mfe_capture_ratio(&self) -> f64 {
            let mfe = self.mfe_pct();
            if mfe > 0.0 {
                self.net_return_pct.unwrap_or(0.0) / mfe
            } else {
                0.0
            }
        }
    }

    /// Drives the real Strategy 4 decision engine with a deterministic clock
    /// and synthetic exact-flow swaps. SQLite is only the engine's required
    /// paper-state fixture; its implementation is not under test here.
    struct ScenarioHarness {
        engine: Engine,
        storage: Storage,
        _database: NamedTempFile,
        start: DateTime<Utc>,
        mint: String,
        base_mcap: f64,
        next_signature: u64,
    }

    impl ScenarioHarness {
        fn new() -> Self {
            Self::with_config(Config::test_defaults())
        }

        fn with_config(config: Config) -> Self {
            let database = NamedTempFile::new().expect("temporary strategy database");
            let storage = Storage::open(database.path(), "synthetic-scenario", 500.0)
                .expect("open synthetic strategy database");
            Self {
                engine: Engine::new(config),
                storage,
                _database: database,
                start: Utc.with_ymd_and_hms(2026, 1, 1, 0, 0, 0).unwrap(),
                mint: "synthetic-mint".into(),
                base_mcap: 500_000.0,
                next_signature: 0,
            }
        }

        fn snapshot(&self, price: f64, buy_5m: f64, sell_5m: f64) -> TokenSnapshot {
            TokenSnapshot {
                id: self.mint.clone(),
                name: Some("Synthetic scenario".into()),
                symbol: Some("SYNTH".into()),
                usd_price: Some(price),
                mcap: Some(self.base_mcap * price),
                fdv: None,
                liquidity: Some(100_000.0 * price.sqrt()),
                organic_score: None,
                audit: None,
                stats5m: Some(WindowStats {
                    price_change: Some(5.0),
                    buy_volume: Some(buy_5m),
                    sell_volume: Some(sell_5m),
                    num_buys: Some(self.next_signature),
                    num_traders: Some(self.next_signature),
                    num_net_buyers: Some(self.next_signature as i64),
                    ..WindowStats::default()
                }),
                stats1h: None,
                stats24h: None,
                discovery_source: "jupiter".into(),
            }
        }

        fn inject_candidate(&mut self, price: f64) {
            let token = self.snapshot(price, 20_000.0, 5_000.0);
            self.engine
                .inject_candidate(self.start, token, &self.storage)
                .expect("inject candidate");
            self.engine
                .ingest_flow_updates_at(
                    self.start,
                    [FlowUpdate::Ready {
                        mint: self.mint.clone(),
                        pools: vec!["synthetic-pool".into()],
                    }],
                    &self.storage,
                )
                .expect("mark exact flow ready");
        }

        fn tick(&mut self, seconds: i64, price: f64, buy_usd: f64, sell_usd: f64) {
            let now = self.start + ChronoDuration::seconds(seconds);
            let mut updates = Vec::new();
            if buy_usd > 0.0 {
                updates.push(self.flow_event(now, price, true, buy_usd));
            }
            if sell_usd > 0.0 {
                updates.push(self.flow_event(now, price, false, sell_usd));
            }
            self.engine
                .ingest_flow_updates_at(now, updates, &self.storage)
                .expect("process synthetic tick");
        }

        fn flow_event(
            &mut self,
            observed_at: DateTime<Utc>,
            price: f64,
            buy: bool,
            notional_usd: f64,
        ) -> FlowUpdate {
            self.next_signature += 1;
            FlowUpdate::Event(ExactFlowEvent {
                mint: self.mint.clone(),
                signature: format!("synthetic-{}", self.next_signature),
                slot: self.next_signature,
                observed_at,
                buy,
                token_amount: notional_usd / price,
                price_usd: price,
                notional_usd,
                trader: Some(format!("trader-{}", self.next_signature)),
            })
        }

        fn qualify_virtual_probe(&mut self) {
            if !self.engine.has_active_workers() {
                self.inject_candidate(1.0);
            }
            for (seconds, price) in [(0, 1.00), (15, 1.02), (30, 1.04), (45, 1.06)] {
                self.tick(seconds, price, 3_500.0, 500.0);
            }
            let trade = self.latest_trade().expect("virtual probe trade");
            assert_eq!(trade.status, "open");
            assert_eq!(trade.notional_usd, 0.0);
        }

        fn fund_first_tranche(&mut self) {
            self.qualify_virtual_probe();
            self.tick(60, 1.10, 3_500.0, 500.0);
            self.tick(76, 1.14, 3_500.0, 500.0);
            let trade = self.latest_trade().expect("funded trade");
            assert_eq!(trade.status, "open");
            assert!((trade.notional_usd - 150.0).abs() < 1e-6);
        }

        fn latest_trade(&self) -> Option<TradeRow> {
            self.storage
                .connection()
                .query_row(
                    "SELECT status, entry_price, exit_price, high_price,
                            notional_usd, net_return_pct, pnl_usd
                     FROM paper_trades WHERE run_id=?1 ORDER BY id DESC LIMIT 1",
                    rusqlite::params![self.storage.run_id],
                    |row| {
                        Ok(TradeRow {
                            status: row.get(0)?,
                            entry_price: row.get(1)?,
                            exit_price: row.get(2)?,
                            high_price: row.get(3)?,
                            notional_usd: row.get(4)?,
                            net_return_pct: row.get(5)?,
                            pnl_usd: row.get(6)?,
                        })
                    },
                )
                .optional()
                .expect("query latest synthetic trade")
        }

        fn realized_pnl(&self) -> f64 {
            self.storage.paper_account().unwrap().realized_pnl_usd
        }
    }

    fn assert_winner_quality(
        trade: &TradeRow,
        minimum_mfe_pct: f64,
        minimum_net_return_pct: f64,
        minimum_mfe_capture_ratio: f64,
    ) {
        assert_eq!(trade.status, "closed");
        assert!(trade.exit_price.is_some_and(|price| price > 0.0));
        assert!(
            trade.mfe_pct() >= minimum_mfe_pct,
            "scenario did not provide the intended opportunity: mfe={:.2}%",
            trade.mfe_pct(),
        );
        assert!(
            trade.net_return_pct.unwrap_or(f64::NEG_INFINITY) >= minimum_net_return_pct,
            "under-harvested winner: net={:.2}% mfe={:.2}% capture={:.1}%",
            trade.net_return_pct.unwrap_or_default(),
            trade.mfe_pct(),
            trade.mfe_capture_ratio() * 100.0,
        );
        assert!(
            trade.mfe_capture_ratio() >= minimum_mfe_capture_ratio,
            "gave back too much MFE: net={:.2}% mfe={:.2}% capture={:.1}%",
            trade.net_return_pct.unwrap_or_default(),
            trade.mfe_pct(),
            trade.mfe_capture_ratio() * 100.0,
        );
    }

    fn assert_loss_quality(trade: &TradeRow, maximum_loss_pct: f64, maximum_dollar_loss: f64) {
        assert_eq!(trade.status, "closed");
        let net = trade.net_return_pct.unwrap_or(f64::NEG_INFINITY);
        let pnl = trade.pnl_usd.unwrap_or(f64::NEG_INFINITY);
        assert!(
            net >= -maximum_loss_pct,
            "loss percentage exceeded budget: net={net:.2}% budget=-{maximum_loss_pct:.2}%",
        );
        assert!(
            pnl >= -maximum_dollar_loss,
            "dollar loss exceeded budget: pnl={pnl:.2} budget=-{maximum_dollar_loss:.2}",
        );
    }

    #[test]
    fn virtual_probe_cannot_be_closed_by_funded_exit_guards() {
        assert_eq!(
            funded_position_exit_reason(false, true, true, true, true),
            None
        );
    }

    #[test]
    fn funded_exit_hierarchy_keeps_regimes_distinct() {
        assert_eq!(
            funded_position_exit_reason(true, true, true, true, true),
            Some("catastrophic_collapse")
        );
        assert_eq!(
            funded_position_exit_reason(true, false, true, true, true),
            Some("failed_start_no_cushion")
        );
        assert_eq!(
            funded_position_exit_reason(true, false, false, false, true),
            Some("heikin_ashi_5m_red_close")
        );
    }

    #[test]
    fn funded_exit_truth_table_covers_every_guard_combination() {
        for funded in [false, true] {
            for collapse in [false, true] {
                for failed_start in [false, true] {
                    for cost_basis in [false, true] {
                        for red_5m in [false, true] {
                            let expected = if !funded {
                                None
                            } else if collapse {
                                Some("catastrophic_collapse")
                            } else if failed_start {
                                Some("failed_start_no_cushion")
                            } else if red_5m {
                                Some("heikin_ashi_5m_red_close")
                            } else if cost_basis {
                                Some("heikin_ashi_cost_basis_guard")
                            } else {
                                None
                            };
                            assert_eq!(
                                funded_position_exit_reason(
                                    funded,
                                    collapse,
                                    failed_start,
                                    cost_basis,
                                    red_5m,
                                ),
                                expected,
                                "funded={funded} collapse={collapse} failed={failed_start} cost={cost_basis} red5m={red_5m}",
                            );
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn catastrophic_collapse_uses_price_without_flow_confirmation() {
        assert!(catastrophic_collapse_holds(true, 50.0, 100.0, 50.0));
        assert!(!catastrophic_collapse_holds(true, 50.1, 100.0, 50.0));
        assert!(!catastrophic_collapse_holds(false, 1.0, 100.0, 50.0));
        assert!(!catastrophic_collapse_holds(true, f64::NAN, 100.0, 50.0));
    }

    #[test]
    fn profit_shock_requires_cushion_giveback_structure_and_selling() {
        assert!(profit_shock_holds(
            true,
            false,
            true,
            Some(0.49),
            0.50,
            Some(90.0),
            89.0,
            false,
            true,
            false,
        ));
        assert!(!profit_shock_holds(
            true,
            false,
            true,
            Some(0.51),
            0.50,
            Some(90.0),
            89.0,
            false,
            true,
            false,
        ));
        assert!(!profit_shock_holds(
            true,
            false,
            true,
            Some(0.49),
            0.50,
            Some(90.0),
            91.0,
            false,
            true,
            false,
        ));
        assert!(!profit_shock_holds(
            true,
            false,
            true,
            Some(0.49),
            0.50,
            Some(90.0),
            89.0,
            false,
            false,
            false,
        ));
        assert!(!profit_shock_holds(
            true,
            true,
            true,
            Some(0.10),
            0.50,
            Some(90.0),
            50.0,
            false,
            true,
            false,
        ));
    }

    #[test]
    fn profit_shock_accepts_raw_deterioration_as_structure_confirmation() {
        assert!(profit_shock_holds(
            true,
            false,
            true,
            Some(0.49),
            0.50,
            Some(90.0),
            91.0,
            true,
            true,
            false,
        ));
        assert!(!profit_shock_holds(
            true,
            false,
            true,
            Some(0.49),
            0.50,
            Some(90.0),
            91.0,
            true,
            false,
            false,
        ));
    }

    #[test]
    fn cost_basis_guard_exits_on_completed_red_1m_before_5m_close() {
        assert!(cost_basis_guard_holds(
            true, true, false, true, false, true, false
        ));
    }

    #[test]
    fn cost_basis_guard_requires_two_meaningful_reds_and_weak_flow() {
        assert!(!cost_basis_guard_holds(
            true, true, false, false, false, true, false
        ));
        assert!(!cost_basis_guard_holds(
            true, true, false, true, false, false, false
        ));
    }

    #[test]
    fn cost_basis_guard_requires_projected_red_5m_structure() {
        assert!(!cost_basis_guard_holds(
            true, false, false, true, false, true, false
        ));
    }

    #[test]
    fn cost_basis_guard_accepts_raw_deterioration_without_projected_ha_boundary() {
        assert!(cost_basis_guard_holds(
            true, false, false, false, true, true, false
        ));
        assert!(!cost_basis_guard_holds(
            true, false, false, false, true, false, false
        ));
    }

    #[test]
    fn cost_basis_guard_defers_to_5m_ha_when_cushion_is_safe() {
        assert!(!cost_basis_guard_holds(
            true, true, true, true, true, true, false
        ));
        assert!(!cost_basis_guard_holds(
            false, true, false, true, true, true, false
        ));
        assert!(!cost_basis_guard_holds(
            true, true, false, true, true, true, true
        ));
    }

    #[test]
    fn raw_deterioration_is_context_evidence() {
        assert!(raw_deterioration_holds(75.0, 100.0, 25.0));
        assert!(!raw_deterioration_holds(75.1, 100.0, 25.0));
        assert!(!raw_deterioration_holds(f64::NAN, 100.0, 25.0));
    }

    #[test]
    fn active_ha_red_boundary_is_derived_from_candle_state() {
        let state = HeikinAshiState {
            raw: Some(RawCandle {
                start_ts: 0,
                open: 100.0,
                high: 120.0,
                low: 90.0,
                close: 110.0,
            }),
            previous: Some(HeikinAshiCandle {
                start_ts: -300,
                open: 100.0,
                high: 115.0,
                low: 95.0,
                close: 110.0,
            }),
            ..HeikinAshiState::default()
        };
        let boundary = heikin_ashi_red_close_boundary(&state, 110.0).unwrap();
        assert!((boundary - 110.0).abs() < 1e-6, "boundary={boundary}");
        assert!(
            project_heikin_ashi_candle(&state, boundary * 0.99)
                .is_some_and(|candle| candle.close < candle.open)
        );
        assert!(
            project_heikin_ashi_candle(&state, boundary * 1.01)
                .is_some_and(|candle| candle.close >= candle.open)
        );
    }

    #[test]
    fn weak_red_pause_is_not_meaningful_against_stronger_green_bodies() {
        let candle = HeikinAshiCandle {
            start_ts: 0,
            open: 110.0,
            high: 111.0,
            low: 107.0,
            close: 108.9,
        };
        let prior = HeikinAshiCandle {
            start_ts: -60,
            open: 100.0,
            high: 112.0,
            low: 105.0,
            close: 110.0,
        };
        assert!(!meaningful_red_heikin_ashi(
            candle,
            Some(prior),
            &VecDeque::from([0.04, 0.05, 0.06]),
            0.75,
            0.25,
        ));
    }

    #[test]
    fn large_red_body_relative_to_recent_greens_is_meaningful() {
        let candle = HeikinAshiCandle {
            start_ts: 0,
            open: 110.0,
            high: 111.0,
            low: 104.0,
            close: 105.0,
        };
        assert!(meaningful_red_heikin_ashi(
            candle,
            None,
            &VecDeque::from([0.04, 0.05, 0.06]),
            0.75,
            0.25,
        ));
    }

    #[test]
    fn red_doji_or_red_with_large_upper_wick_is_only_noise() {
        let greens = VecDeque::from([0.04, 0.05, 0.06]);
        let doji = HeikinAshiCandle {
            start_ts: 0,
            open: 100.0,
            high: 101.0,
            low: 99.8,
            close: 99.9,
        };
        let rejection = HeikinAshiCandle {
            start_ts: 60,
            open: 100.0,
            high: 110.0,
            low: 95.0,
            close: 96.0,
        };
        assert!(!meaningful_red_heikin_ashi(doji, None, &greens, 0.75, 0.25));
        assert!(!meaningful_red_heikin_ashi(
            rejection, None, &greens, 0.75, 0.25,
        ));
    }

    fn token(at_price: f64, buys: f64, sells: f64, liquidity: f64) -> TokenSnapshot {
        TokenSnapshot {
            id: "mint".into(),
            name: None,
            symbol: Some("TEST".into()),
            usd_price: Some(at_price),
            mcap: Some(1_000_000.0),
            fdv: None,
            liquidity: Some(liquidity),
            organic_score: None,
            audit: None,
            stats5m: Some(WindowStats {
                price_change: Some(10.0),
                buy_volume: Some(buys),
                sell_volume: Some(sells),
                ..WindowStats::default()
            }),
            stats1h: None,
            stats24h: None,
            discovery_source: "jupiter".into(),
        }
    }

    #[test]
    fn sanitation_quarantines_absurd_turnover_but_keeps_plausible_false_positives() {
        let plausible = token(1.0, 70_000.0, 30_000.0, 100_000.0);
        assert!(obvious_churn_reasons(&plausible, None, None).is_empty());

        let manufactured = token(1.0, 3_500_000.0, 600_000.0, 50_000.0);
        let reasons = obvious_churn_reasons(&manufactured, None, None).join(";");
        assert!(reasons.contains("volume_5m_mcap_ratio"));
        assert!(reasons.contains("volume_5m_liquidity_ratio"));
    }

    #[test]
    fn first_discovery_source_owns_campaign_without_duplicate_observation() {
        let database = NamedTempFile::new().expect("temporary strategy database");
        let storage =
            Storage::open(database.path(), "dual-source-test", 500.0).expect("temporary storage");
        let mut config = Config::test_defaults();
        config.collection_only = true;
        let mut engine = Engine::new(config);
        let started = Utc.with_ymd_and_hms(2026, 1, 1, 0, 0, 0).unwrap();

        for pulse in 0..4 {
            engine.next_pulse();
            let mut snapshot = token(1.0, 20_000.0 + pulse as f64 * 1_000.0, 5_000.0, 100_000.0);
            snapshot.discovery_source = "jupiter".into();
            engine
                .process_radar(
                    started + ChronoDuration::seconds(pulse * 30),
                    &[snapshot],
                    &storage,
                )
                .unwrap();
        }
        for pulse in 4..8 {
            engine.next_pulse();
            let mut snapshot = token(1.0, 30_000.0 + pulse as f64 * 1_000.0, 5_000.0, 100_000.0);
            snapshot.discovery_source = "pumpfun_laserstream_24h".into();
            engine
                .process_radar(
                    started + ChronoDuration::seconds(pulse * 30),
                    &[snapshot],
                    &storage,
                )
                .unwrap();
        }

        let (episodes, source): (i64, String) = storage
            .connection()
            .query_row(
                "SELECT COUNT(*), MIN(discovery_source) FROM candidate_episodes",
                [],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .unwrap();
        assert_eq!(episodes, 1);
        assert_eq!(source, "jupiter");
    }

    fn exact_event(signature: &str, timestamp: i64, price: f64) -> ExactFlowEvent {
        ExactFlowEvent {
            mint: "mint".into(),
            signature: signature.into(),
            slot: timestamp as u64,
            observed_at: Utc.timestamp_opt(timestamp, 0).single().unwrap(),
            buy: true,
            token_amount: 1.0,
            price_usd: price,
            notional_usd: price,
            trader: None,
        }
    }

    #[test]
    fn heikin_ashi_state_closes_first_red_candle_once() {
        let opened_at = Utc.timestamp_opt(0, 0).single().unwrap();
        let mut state = HeikinAshiState::default();
        let mut events = VecDeque::new();

        events.push_back(exact_event("a", 1, 1.0));
        events.push_back(exact_event("b", 60, 1.2));
        events.push_back(exact_event("c", 299, 1.4));
        let closed = update_heikin_ashi_state(
            &mut state,
            Some(&events),
            opened_at,
            Utc.timestamp_opt(300, 0).single().unwrap(),
            HEIKIN_ASHI_5M_CANDLE_SECONDS,
        )
        .unwrap();
        assert!(closed.close >= closed.open);

        events.push_back(exact_event("d", 301, 1.4));
        events.push_back(exact_event("e", 420, 1.1));
        events.push_back(exact_event("f", 599, 0.9));
        let closed = update_heikin_ashi_state(
            &mut state,
            Some(&events),
            opened_at,
            Utc.timestamp_opt(600, 0).single().unwrap(),
            HEIKIN_ASHI_5M_CANDLE_SECONDS,
        )
        .unwrap();
        assert!(closed.close < closed.open);

        let duplicate = update_heikin_ashi_state(
            &mut state,
            Some(&events),
            opened_at,
            Utc.timestamp_opt(601, 0).single().unwrap(),
            HEIKIN_ASHI_5M_CANDLE_SECONDS,
        );
        assert!(duplicate.is_none());
    }

    #[test]
    fn heikin_ashi_state_ignores_future_replay_events() {
        let opened_at = Utc.timestamp_opt(0, 0).single().unwrap();
        let mut state = HeikinAshiState::default();
        let events = VecDeque::from([
            exact_event("visible", 30, 1.0),
            exact_event("future", 90, 2.0),
        ]);

        let closed = update_heikin_ashi_state(
            &mut state,
            Some(&events),
            opened_at,
            Utc.timestamp_opt(59, 0).single().unwrap(),
            HEIKIN_ASHI_1M_CANDLE_SECONDS,
        );

        assert!(closed.is_none());
        let raw = state.raw.expect("visible candle should remain open");
        assert_eq!(raw.high, 1.0);
        assert!(!state.processed_signatures.contains("future"));
    }

    #[test]
    fn rolling_flow_uses_positive_changes_and_counts_buckets() {
        let now = Utc::now();
        let mut history = VecDeque::new();
        for (seconds_ago, price, buys, sells) in [
            (60, 1.00, 1_000.0, 1_000.0),
            (45, 1.01, 3_000.0, 1_500.0),
            (30, 1.03, 5_000.0, 2_000.0),
            (15, 1.05, 7_000.0, 2_500.0),
            (0, 1.08, 9_000.0, 3_000.0),
        ] {
            history.push_back(FlowSample {
                at: now - ChronoDuration::seconds(seconds_ago),
                token: token(price, buys, sells, 100_000.0),
            });
        }
        let mut events = VecDeque::new();
        for (seconds_ago, buy, notional_usd) in [
            (45, true, 2_000.0),
            (30, true, 2_000.0),
            (15, true, 2_000.0),
            (0, true, 2_000.0),
            (0, false, 2_000.0),
        ] {
            events.push_back(ExactFlowEvent {
                mint: "mint".into(),
                signature: seconds_ago.to_string(),
                slot: 0,
                observed_at: now - ChronoDuration::seconds(seconds_ago),
                buy,
                token_amount: notional_usd,
                price_usd: 1.0,
                notional_usd,
                trader: None,
            });
        }
        let metrics = flow_metrics(Some(&history), Some(&events), now, 60, 15);
        assert_eq!(metrics.buy_usd, 8_000.0);
        assert_eq!(metrics.sell_usd, 2_000.0);
        assert_eq!(metrics.active_buckets, 4);
        assert!((metrics.buy_share - 0.8).abs() < 1e-9);
        assert!((metrics.price_return_pct - 8.0).abs() < 1e-9);
    }

    #[test]
    fn confirmation_uses_elapsed_monitoring_time() {
        let now = Utc::now();
        let ready_at = now - ChronoDuration::seconds(45);

        assert_eq!(monitoring_seconds(ready_at, now), 45.0);
    }

    #[test]
    fn relative_volume_separates_plansem_shape_from_large_cap_noise() {
        let mut plansem = token(1.0, 52_000.0, 49_000.0, 33_000.0);
        plansem.mcap = Some(525_000.0);
        let mut large_cap = token(1.0, 52_000.0, 49_000.0, 13_000_000.0);
        large_cap.mcap = Some(200_000_000.0);

        assert!(buy_volume_mcap_ratio(&plansem) > 0.005);
        assert!(buy_volume_mcap_ratio(&large_cap) < 0.005);
    }

    #[test]
    fn ending_an_episode_requires_a_fresh_radar_streak() {
        let mut radar = HashMap::from([(
            "mint".to_owned(),
            RadarState {
                streak: 12,
                recent_qualifications: VecDeque::from([true, true, true, true]),
                last_pulse: 40,
                last_buy_volume_5m: 50_000.0,
                last_num_buys_5m: Some(100),
                last_mcap: None,
                last_liquidity: None,
                quarantine_reasons: Vec::new(),
                cooldown_until: None,
                awaiting_reentry_confirmation: false,
                reentry_used: false,
                failed_start_resets: 0,
            },
        )]);

        reset_radar_streak(&mut radar, "mint", 41);

        assert_eq!(radar["mint"].streak, 0);
        assert!(radar["mint"].recent_qualifications.is_empty());
        assert_eq!(radar["mint"].last_pulse, 41);
        assert_eq!(radar["mint"].last_buy_volume_5m, 50_000.0);
    }

    #[test]
    fn funded_exit_locks_radar_until_ha_reentry_confirmation() {
        let now = Utc::now();
        let ended = EndedWorker {
            mint: "mint".to_owned(),
            latest_closed_trade: Some(LatestClosedTrade {
                exit_reason: Some("heikin_ashi_cost_basis_guard".to_owned()),
                entry_price: 1.0,
                high_price: Some(1.5),
                notional_usd: 20.0,
            }),
            latest: token(1.0, 10_000.0, 5_000.0, 100_000.0),
            heikin_ashi_5m: HeikinAshiState::default(),
            heikin_ashi_1m: HeikinAshiState::default(),
            heikin_ashi_started_at: now - ChronoDuration::minutes(5),
            cost_basis_reset_used: false,
        };
        let mut radar = HashMap::from([(
            "mint".to_owned(),
            RadarState {
                streak: 3,
                recent_qualifications: VecDeque::from([true, true, true]),
                last_pulse: 6,
                last_buy_volume_5m: 50_000.0,
                last_num_buys_5m: Some(100),
                last_mcap: None,
                last_liquidity: None,
                quarantine_reasons: Vec::new(),
                cooldown_until: None,
                awaiting_reentry_confirmation: false,
                reentry_used: false,
                failed_start_resets: 0,
            },
        )]);
        apply_ended_worker_radar_state(&mut radar, &ended, 7, now);

        let state = radar.get("mint").unwrap();
        assert_eq!(state.streak, 0);
        assert!(state.recent_qualifications.is_empty());
        assert_eq!(state.last_pulse, 7);
        assert!(state.cooldown_until.is_none());
        assert!(state.awaiting_reentry_confirmation);
    }

    #[test]
    fn reentry_green_count_requires_consecutive_candles() {
        let first = next_reentry_green_count(0, true);
        let second = next_reentry_green_count(first, true);
        assert_eq!(second, 2);
        assert_eq!(next_reentry_green_count(second, false), 0);
        assert_eq!(first_full_candle_start_after(307, 300), 600);
        assert_eq!(first_full_candle_start_after(600, 300), 600);
    }

    #[test]
    fn cost_basis_exit_uses_immediate_one_tranche_reset() {
        assert_eq!(
            reentry_kind_for_exit(Some("heikin_ashi_cost_basis_guard"), 1.0, 0.98),
            ReentryKind::CostBasisReset { reclaim_price: 1.0 }
        );
        assert_eq!(
            reentry_kind_for_exit(Some("heikin_ashi_cost_basis_guard"), 1.0, 1.20),
            ReentryKind::CostBasisReset {
                reclaim_price: 1.20
            }
        );
        assert_eq!(
            reentry_kind_for_exit(Some("heikin_ashi_5m_red_close"), 1.0, 1.20),
            ReentryKind::Mature
        );
        assert_eq!(
            ReentryKind::CostBasisReset { reclaim_price: 1.0 }
                .and_then_cost_basis_reset_available(false, 1.35),
            ReentryKind::FreshHighReset {
                reclaim_price: 1.35
            }
        );
    }

    #[test]
    fn later_scale_stage_rejects_a_decaying_inherited_burst() {
        let decaying = FlowMetrics {
            buy_usd: 4_563.0,
            sell_usd: 8_280.0,
            buy_share: 0.355,
            largest_buy_share: 0.20,
            active_buckets: 2,
            price_return_pct: -1.0,
            ..FlowMetrics::default()
        };
        let replenished = FlowMetrics {
            buy_usd: 12_000.0,
            sell_usd: 5_000.0,
            buy_share: 12.0 / 17.0,
            largest_buy_share: 0.25,
            active_buckets: 2,
            price_return_pct: 4.0,
            ..FlowMetrics::default()
        };
        let check = |metrics: &FlowMetrics, return_since_scale_pct| {
            fresh_scale_stage_qualifies(
                metrics,
                8_000.0,
                0.52,
                2,
                2.0,
                return_since_scale_pct,
                std::time::Duration::from_secs(30),
                std::time::Duration::from_secs(30),
            )
        };

        assert!(!check(&decaying, -1.0));
        assert!(check(&replenished, 4.0));
    }

    #[test]
    fn each_position_tranche_must_earn_the_next_one() {
        assert!(scale_stage_return_hurdle_holds(0, 0.0, 10.0));
        assert!(!scale_stage_return_hurdle_holds(1, 9.99, 10.0));
        assert!(scale_stage_return_hurdle_holds(1, 10.0, 10.0));
        assert!(!scale_stage_return_hurdle_holds(2, 20.0, 10.0));
    }

    #[test]
    fn funded_position_is_not_averaged_up_after_the_early_window() {
        assert!(scale_stage_is_not_late(0, 80.0, 30.0));
        assert!(scale_stage_is_not_late(1, 30.0, 30.0));
        assert!(!scale_stage_is_not_late(1, 30.01, 30.0));
    }

    #[test]
    fn funded_position_never_scales_while_losing_or_below_the_previous_fill() {
        assert!(funded_scale_is_accretive(1.10, 1.00, 1.05));
        assert!(!funded_scale_is_accretive(0.99, 1.00, 0.95));
        assert!(!funded_scale_is_accretive(1.02, 1.00, 1.05));
    }

    #[test]
    fn radar_requires_three_fresh_qualifications_but_ignores_cached_samples() {
        let mut harness = ScenarioHarness::new();
        for (pulse, buys) in [(1_u64, 10), (2, 11)] {
            harness.engine.next_pulse();
            let mut token = harness.snapshot(1.0 + pulse as f64 * 0.01, 12_000.0, 6_000.0);
            token.stats5m.as_mut().unwrap().num_buys = Some(buys);
            harness
                .engine
                .process_radar(
                    harness.start + ChronoDuration::seconds(pulse as i64 * 30),
                    &[token],
                    &harness.storage,
                )
                .unwrap();
        }
        assert!(harness.engine.active_mints().is_empty());

        // Identical Jupiter data is neutral: it neither qualifies nor resets.
        harness.engine.next_pulse();
        let mut cached = harness.snapshot(1.02, 12_000.0, 6_000.0);
        cached.stats5m.as_mut().unwrap().num_buys = Some(11);
        harness
            .engine
            .process_radar(
                harness.start + ChronoDuration::seconds(90),
                &[cached],
                &harness.storage,
            )
            .unwrap();
        assert!(harness.engine.active_mints().is_empty());

        harness.engine.next_pulse();
        let mut fresh = harness.snapshot(1.04, 12_500.0, 6_000.0);
        fresh.stats5m.as_mut().unwrap().num_buys = Some(12);
        harness
            .engine
            .process_radar(
                harness.start + ChronoDuration::seconds(120),
                &[fresh],
                &harness.storage,
            )
            .unwrap();
        assert_eq!(harness.engine.active_mints(), vec![harness.mint.clone()]);
    }

    #[test]
    fn radar_rejects_every_candidate_universe_boundary_violation() {
        let mut engine = Engine::new(Config::test_defaults());
        let database = NamedTempFile::new().expect("temporary strategy database");
        let storage = Storage::open(database.path(), "radar-boundary-test", 500.0)
            .expect("temporary storage");
        let now = Utc.with_ymd_and_hms(2026, 1, 1, 0, 0, 0).unwrap();
        let cases = [
            ("below-volume", 1_000_000.0, 9_999.0, 1_000.0),
            ("below-relative-volume", 9_000_000.0, 20_000.0, 5_000.0),
            ("above-cap", 10_000_001.0, 100_000.0, 5_000.0),
            ("sell-heavy", 1_000_000.0, 12_000.0, 20_000.0),
        ];
        for (id, mcap, buys, sells) in cases {
            let token = TokenSnapshot {
                id: id.into(),
                name: None,
                symbol: Some(id.into()),
                usd_price: Some(1.0),
                mcap: Some(mcap),
                fdv: None,
                liquidity: Some(100_000.0),
                organic_score: None,
                audit: None,
                stats5m: Some(WindowStats {
                    price_change: Some(3.0),
                    buy_volume: Some(buys),
                    sell_volume: Some(sells),
                    num_buys: Some(1),
                    ..WindowStats::default()
                }),
                stats1h: None,
                stats24h: None,
                discovery_source: "jupiter".into(),
            };
            for pulse in 1..=4 {
                engine.next_pulse();
                engine
                    .update_radar(
                        now + ChronoDuration::seconds(pulse * 30),
                        &[token.clone()],
                        &storage,
                    )
                    .unwrap();
            }
            assert_eq!(engine.radar[id].streak, 0, "{id} must never qualify");
        }
    }

    #[test]
    fn collection_campaign_stays_locked_until_fifteen_minutes_below_gate() {
        let database = NamedTempFile::new().expect("temporary strategy database");
        let storage = Storage::open(database.path(), "campaign-latch-test", 500.0)
            .expect("temporary storage");
        let started = Utc.with_ymd_and_hms(2026, 1, 1, 0, 0, 0).unwrap();
        let snapshot = token(1.0, 20_000.0, 5_000.0, 100_000.0);
        let episode_id = storage
            .open_candidate_episode(1, started, 1, 1, &snapshot)
            .expect("candidate episode");
        let campaign_id = storage
            .open_collection_campaign(&snapshot.id, started, episode_id)
            .expect("collection campaign");
        let mut campaigns = HashMap::from([(
            snapshot.id.clone(),
            CollectionCampaignLatch {
                id: campaign_id,
                last_seen_at: started,
                last_fresh_activity_at: started,
                below_gate_since: None,
            },
        )]);

        assert!(
            collection_campaign_is_locked(
                &mut campaigns,
                &snapshot.id,
                started + ChronoDuration::minutes(1),
                false,
                false,
                &storage,
            )
            .unwrap()
        );
        assert!(
            collection_campaign_is_locked(
                &mut campaigns,
                &snapshot.id,
                started + ChronoDuration::minutes(15),
                false,
                false,
                &storage,
            )
            .unwrap()
        );
        assert!(
            !collection_campaign_is_locked(
                &mut campaigns,
                &snapshot.id,
                started + ChronoDuration::minutes(16),
                false,
                false,
                &storage,
            )
            .unwrap()
        );
        assert!(!campaigns.contains_key(&snapshot.id));
        let reason: String = storage
            .connection()
            .query_row(
                "SELECT end_reason FROM collection_campaigns WHERE id=?1",
                [campaign_id],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(reason, "below_observation_gate_for_15m");
    }

    #[test]
    fn exact_entry_gate_reports_each_failed_dimension() {
        let config = Config::test_defaults();
        let profile = &config.entry_profiles[0];
        let now = Utc.with_ymd_and_hms(2026, 1, 1, 0, 0, 45).unwrap();
        let current_token = token(1.05, 20_000.0, 5_000.0, 100_000.0);
        let ready = now - ChronoDuration::seconds(45);
        let history = VecDeque::from([
            FlowSample {
                at: ready,
                token: token(1.00, 0.0, 0.0, 100_000.0),
            },
            FlowSample {
                at: now,
                token: current_token.clone(),
            },
        ]);
        let events = VecDeque::from([
            ExactFlowEvent {
                mint: "mint".into(),
                signature: "a".into(),
                slot: 1,
                observed_at: ready,
                buy: true,
                token_amount: 4_000.0,
                price_usd: 1.0,
                notional_usd: 4_000.0,
                trader: Some("a".into()),
            },
            ExactFlowEvent {
                mint: "mint".into(),
                signature: "b".into(),
                slot: 2,
                observed_at: ready + ChronoDuration::seconds(15),
                buy: true,
                token_amount: 4_000.0,
                price_usd: 1.02,
                notional_usd: 4_000.0,
                trader: Some("b".into()),
            },
            ExactFlowEvent {
                mint: "mint".into(),
                signature: "c".into(),
                slot: 3,
                observed_at: ready + ChronoDuration::seconds(30),
                buy: true,
                token_amount: 4_000.0,
                price_usd: 1.04,
                notional_usd: 4_000.0,
                trader: Some("c".into()),
            },
        ]);

        let passing = evaluate_entry(
            &config,
            profile,
            &current_token,
            Some(&history),
            Some(&events),
            Some(ready),
            now,
        );
        assert!(
            passing.qualifies,
            "unexpected failures: {:?}",
            passing.reasons
        );

        let no_ready = evaluate_entry(
            &config,
            profile,
            &current_token,
            Some(&history),
            Some(&events),
            None,
            now,
        );
        assert!(no_ready.reasons.contains(&"exact_flow_not_ready"));

        let too_young = evaluate_entry(
            &config,
            profile,
            &current_token,
            Some(&history),
            Some(&events),
            Some(now - ChronoDuration::seconds(44)),
            now,
        );
        assert!(too_young.reasons.contains(&"insufficient_history"));

        let low_flow = evaluate_entry(
            &config,
            profile,
            &current_token,
            Some(&history),
            Some(&VecDeque::new()),
            Some(ready),
            now,
        );
        assert!(low_flow.reasons.contains(&"low_rolling_buy_volume"));
        assert!(low_flow.reasons.contains(&"low_buy_share"));
        assert!(low_flow.reasons.contains(&"insufficient_active_buckets"));

        let mut below_cap = current_token.clone();
        below_cap.mcap = Some(config.min_entry_mcap_usd - 1.0);
        let rejected = evaluate_entry(
            &config,
            profile,
            &below_cap,
            Some(&history),
            Some(&events),
            Some(ready),
            now,
        );
        assert!(rejected.reasons.contains(&"below_entry_mcap_floor"));
    }

    #[test]
    fn exact_entry_gate_includes_its_documented_boundaries() {
        let config = Config::test_defaults();
        let profile = &config.entry_profiles[0];
        let now = Utc.with_ymd_and_hms(2026, 1, 1, 0, 0, 45).unwrap();
        let ready = now - ChronoDuration::seconds(profile.confirmation_seconds as i64);
        let mut current = token(1.02, 10_000.0, 10_000.0, 100_000.0);
        current.mcap = Some(config.min_entry_mcap_usd);
        let history = VecDeque::from([
            FlowSample {
                at: ready,
                token: token(1.00, 0.0, 0.0, 100_000.0),
            },
            FlowSample {
                at: now,
                token: current.clone(),
            },
        ]);
        let events = VecDeque::from([
            ExactFlowEvent {
                mint: "mint".into(),
                signature: "boundary-a".into(),
                slot: 1,
                observed_at: ready,
                buy: true,
                token_amount: 3_334.0,
                price_usd: 1.0,
                notional_usd: 3_334.0,
                trader: None,
            },
            ExactFlowEvent {
                mint: "mint".into(),
                signature: "boundary-b".into(),
                slot: 2,
                observed_at: ready + ChronoDuration::seconds(15),
                buy: true,
                token_amount: 3_333.0,
                price_usd: 1.01,
                notional_usd: 3_333.0,
                trader: None,
            },
            ExactFlowEvent {
                mint: "mint".into(),
                signature: "boundary-c".into(),
                slot: 3,
                observed_at: ready + ChronoDuration::seconds(30),
                buy: true,
                token_amount: 3_333.0,
                price_usd: 1.02,
                notional_usd: 3_333.0,
                trader: None,
            },
            ExactFlowEvent {
                mint: "mint".into(),
                signature: "boundary-sell".into(),
                slot: 4,
                observed_at: now,
                buy: false,
                token_amount: 10_000.0 / 1.02,
                price_usd: 1.02,
                notional_usd: 10_000.0,
                trader: None,
            },
        ]);

        let result = evaluate_entry(
            &config,
            profile,
            &current,
            Some(&history),
            Some(&events),
            Some(ready),
            now,
        );
        assert!(
            result.qualifies,
            "boundary should pass: {:?}",
            result.reasons
        );
    }

    #[test]
    fn unsupported_candidate_is_removed_without_disturbing_other_candidates() {
        let mut harness = ScenarioHarness::new();
        harness.inject_candidate(1.0);
        let mut other = harness.snapshot(1.0, 20_000.0, 5_000.0);
        other.id = "other-synthetic-mint".into();
        harness
            .engine
            .inject_candidate(harness.start, other, &harness.storage)
            .unwrap();
        harness
            .engine
            .ingest_flow_updates_at(
                harness.start,
                [
                    FlowUpdate::Ready {
                        mint: "other-synthetic-mint".into(),
                        pools: vec!["other-pool".into()],
                    },
                    FlowUpdate::NotReady {
                        mint: harness.mint.clone(),
                        reason: "no_supported_pool".into(),
                    },
                ],
                &harness.storage,
            )
            .unwrap();

        assert_eq!(
            harness.engine.active_mints(),
            vec!["other-synthetic-mint".to_owned()]
        );
    }

    #[test]
    fn candidate_that_never_passes_exact_flow_expires_without_funding() {
        let mut harness = ScenarioHarness::new();
        harness.inject_candidate(1.0);
        harness.tick(301, 1.0, 100.0, 100.0);

        assert!(harness.engine.active_mints().is_empty());
        assert!(harness.latest_trade().is_none());
        assert_eq!(harness.realized_pnl(), 0.0);
    }

    #[test]
    fn collection_only_records_full_window_without_opening_a_trade() {
        let mut config = Config::test_defaults();
        config.collection_only = true;
        config.candidate_timeout = std::time::Duration::from_secs(240);
        let mut harness = ScenarioHarness::with_config(config);
        harness.inject_candidate(1.0);
        for (seconds, price) in [(0, 1.00), (15, 1.02), (30, 1.04), (45, 1.06)] {
            harness.tick(seconds, price, 3_500.0, 500.0);
        }

        assert!(harness.engine.has_active_workers());
        assert!(harness.latest_trade().is_none());

        harness.tick(241, 1.08, 100.0, 100.0);
        assert!(!harness.engine.has_active_workers());
        assert!(harness.latest_trade().is_none());
        assert_eq!(
            harness
                .engine
                .observer_batch(harness.start + ChronoDuration::seconds(242), 100),
            vec![harness.mint.clone()]
        );
        assert_eq!(
            harness.engine.observer_batch(
                harness.start + ChronoDuration::seconds(241) + ChronoDuration::minutes(29),
                100,
            ),
            vec![harness.mint.clone()]
        );
        assert!(
            harness
                .engine
                .observer_batch(
                    harness.start + ChronoDuration::seconds(241) + ChronoDuration::minutes(31),
                    100,
                )
                .is_empty()
        );
        let outcome: String = harness
            .storage
            .connection()
            .query_row(
                "SELECT status FROM candidate_episodes ORDER BY id DESC LIMIT 1",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(outcome, "observation_complete");
    }

    #[test]
    fn end_to_end_virtual_probe_funds_only_after_age_and_continuing_flow() {
        let mut harness = ScenarioHarness::new();
        harness.qualify_virtual_probe();
        harness.tick(60, 1.10, 3_500.0, 500.0);
        assert_eq!(harness.latest_trade().unwrap().notional_usd, 0.0);
        harness.tick(76, 1.14, 3_500.0, 500.0);
        assert!((harness.latest_trade().unwrap().notional_usd - 150.0).abs() < 1e-6);
    }

    #[test]
    fn overwhelming_flow_funds_immediately_without_a_fixed_wait() {
        let mut harness = ScenarioHarness::new();
        harness.inject_candidate(1.0);
        for (seconds, price) in [(0, 1.00), (15, 1.05), (30, 1.10), (45, 1.25)] {
            harness.tick(seconds, price, 3_500.0, 500.0);
        }
        // The next completed second processes the exact signal that created
        // the probe; later inherited five-minute flow is not consulted.
        harness.tick(46, 1.25, 1.0, 0.0);
        assert!((harness.latest_trade().unwrap().notional_usd - 150.0).abs() < 1e-6);
    }

    #[test]
    fn high_volume_without_price_displacement_stays_virtual() {
        let mut harness = ScenarioHarness::new();
        harness.qualify_virtual_probe();
        harness.tick(50, 1.06, 25_000.0, 500.0);
        harness.tick(51, 1.06, 1.0, 0.0);
        harness.tick(70, 1.06, 1_000.0, 500.0);
        assert_eq!(harness.latest_trade().unwrap().notional_usd, 0.0);
    }

    #[test]
    fn violent_lane_accepts_large_displacement_but_not_volume_alone() {
        let config = &ScenarioHarness::new().engine.config;
        let runner = FlowMetrics {
            buy_usd: 10_500.0,
            buy_share: 0.615,
            price_return_pct: 22.9,
            ..FlowMetrics::default()
        };
        let churn = FlowMetrics {
            price_return_pct: 8.0,
            ..runner.clone()
        };
        assert!(overwhelming_flow_qualifies(config, &runner));
        assert!(!overwhelming_flow_qualifies(config, &churn));
    }

    #[test]
    fn ordinary_lane_requires_retained_advance_not_tick_by_tick_perfection() {
        let config = &ScenarioHarness::new().engine.config;
        let flow = FlowMetrics {
            buy_usd: 4_000.0,
            sell_usd: 3_700.0,
            buy_share: 0.519,
            ..FlowMetrics::default()
        };
        assert!(continuation_quality_qualifies(
            config, &flow, 1.07, 1.10, 1.00
        ));
        assert!(!continuation_quality_qualifies(
            config, &flow, 1.02, 1.10, 1.00
        ));
    }

    #[test]
    fn green_heikin_ashi_alone_cannot_authorize_the_second_tranche() {
        let mut harness = ScenarioHarness::new();
        harness.fund_first_tranche();
        harness.tick(300, 1.30, 0.0, 0.0);
        assert!((harness.latest_trade().unwrap().notional_usd - 150.0).abs() < 1e-6);
    }

    #[test]
    fn end_to_end_false_impulse_dies_as_virtual_probe_without_capital_loss() {
        let mut harness = ScenarioHarness::new();
        harness.qualify_virtual_probe();
        harness.tick(60, 0.49, 0.0, 8_000.0);
        let trade = harness.latest_trade().unwrap();
        assert_eq!(trade.status, "closed");
        assert_eq!(trade.notional_usd, 0.0);
        assert_eq!(trade.pnl_usd, Some(0.0));
    }

    #[test]
    fn end_to_end_virtual_probe_banks_no_imaginary_profit_after_a_round_trip() {
        let mut harness = ScenarioHarness::new();
        // This test isolates virtual-ledger accounting rather than the violent
        // funding lane exercised above.
        harness.engine.config.overwhelming_flow_min_buy_usd = 1_000_000.0;
        harness.qualify_virtual_probe();
        harness.tick(60, 1.40, 5_000.0, 500.0);
        harness.tick(61, 1.08, 0.0, 10_000.0);
        // Decisions intentionally use flow through the prior completed second.
        harness.tick(62, 1.08, 0.0, 1.0);

        let trade = harness.latest_trade().unwrap();
        assert_eq!(trade.status, "closed");
        assert_eq!(trade.notional_usd, 0.0);
        assert_eq!(trade.pnl_usd, Some(0.0));
    }

    #[test]
    fn end_to_end_runner_scales_then_banks_a_large_winner() {
        let mut harness = ScenarioHarness::new();
        harness.fund_first_tranche();
        for (seconds, price) in [
            (105, 1.25),
            (106, 1.27),
            (107, 1.29),
            (123, 1.32),
            (135, 1.38),
            (165, 1.52),
            (195, 1.68),
            (225, 1.86),
            (255, 2.04),
            (285, 2.22),
            (300, 2.30),
            (330, 2.65),
            (360, 3.20),
            (390, 4.10),
            (420, 5.00),
        ] {
            harness.tick(seconds, price, 4_000.0, 700.0);
        }
        assert!((harness.latest_trade().unwrap().notional_usd - 300.0).abs() < 1e-6);
        // A genuine five-second collapse bypasses HA smoothing, but the early
        // cost basis leaves the campaign strongly profitable.
        harness.tick(421, 2.40, 0.0, 15_000.0);
        let trade = harness.latest_trade().unwrap();
        // Even after a deliberately catastrophic 52% one-second crash, an
        // early entry must still bank at least an 80% winner. MFE capture is
        // necessarily lower here because the scenario itself gaps through
        // roughly half the peak; ordinary trend exits are covered separately.
        assert_winner_quality(&trade, 200.0, 80.0, 0.30);
    }

    #[test]
    fn end_to_end_instant_rug_is_bounded_to_the_funded_tranche() {
        let mut harness = ScenarioHarness::new();
        harness.fund_first_tranche();
        harness.tick(77, 0.40, 0.0, 30_000.0);
        let trade = harness.latest_trade().unwrap();
        // This path rugs after all observable confirmation has passed. Until
        // bundle fingerprinting becomes an entry rule, the executable
        // contract is that only the first tranche is exposed.
        assert_loss_quality(&trade, 70.0, 105.0);
    }

    #[test]
    fn end_to_end_orderly_flow_reversal_cuts_before_a_large_loss() {
        let mut config = Config::test_defaults();
        // Isolate the exit contract: this scenario is about managing the
        // first funded tranche, not testing the separate scale-in decision.
        config.scale_stage_two_usd = config.scale_stage_one_usd;
        let mut harness = ScenarioHarness::with_config(config);
        harness.fund_first_tranche();
        for (seconds, price, buys, sells) in [
            (90, 1.15, 3_000.0, 500.0),
            (119, 1.16, 3_000.0, 500.0),
            (120, 1.17, 3_000.0, 500.0),
            (150, 1.18, 3_000.0, 500.0),
            (179, 1.19, 3_000.0, 500.0),
            (180, 1.20, 3_000.0, 500.0),
            (210, 1.21, 3_000.0, 500.0),
            (239, 1.22, 3_000.0, 500.0),
            (240, 1.20, 500.0, 3_000.0),
            (270, 1.12, 0.0, 3_000.0),
            (299, 1.08, 0.0, 3_000.0),
            (300, 1.06, 0.0, 3_000.0),
            (330, 0.99, 0.0, 3_000.0),
            (359, 0.95, 0.0, 3_000.0),
            (360, 0.94, 0.0, 3_000.0),
            (390, 0.95, 0.0, 3_000.0),
            (419, 0.96, 0.0, 3_000.0),
            (420, 0.96, 0.0, 3_000.0),
            // Price stabilized briefly, so the contextual cost guard correctly
            // stayed out. The completed red 5m HA owns the eventual exit.
            (600, 0.96, 0.0, 1.0),
        ] {
            harness.tick(seconds, price, buys, sells);
            if harness.latest_trade().unwrap().status == "closed" {
                break;
            }
        }
        let trade = harness.latest_trade().unwrap();
        assert_loss_quality(&trade, 20.0, 30.0);
    }

    #[test]
    fn end_to_end_reentry_requires_one_fresh_green_5m_candle_and_uses_one_tranche() {
        let mut harness = ScenarioHarness::new();
        harness.fund_first_tranche();
        harness.tick(77, 0.40, 0.0, 30_000.0);
        assert_eq!(harness.latest_trade().unwrap().status, "closed");

        // The watcher starts after the exit. The first post-collapse candle
        // may remain red because HA carries its prior state. The first fresh
        // completed green candle after that opens exactly one tranche.
        for (seconds, price) in [
            (300, 0.42),
            (450, 0.55),
            (599, 0.70),
            (600, 0.72),
            (750, 0.90),
            (899, 1.10),
        ] {
            harness.tick(seconds, price, 4_000.0, 500.0);
        }
        assert_eq!(harness.latest_trade().unwrap().status, "closed");

        harness.tick(900, 1.12, 4_000.0, 500.0);
        let reentry = harness.latest_trade().unwrap();
        assert_eq!(reentry.status, "open");
        assert!((reentry.notional_usd - 150.0).abs() < 1e-6);
    }

    #[test]
    fn synthetic_benchmark_winners_pay_for_false_starts_and_rugs() {
        let winner = {
            let mut harness = ScenarioHarness::new();
            harness.fund_first_tranche();
            for (seconds, price) in [
                (105, 1.25),
                (135, 1.38),
                (165, 1.52),
                (195, 1.68),
                (225, 1.86),
                (255, 2.04),
                (285, 2.22),
                (300, 2.30),
                (330, 2.65),
                (360, 3.20),
                (390, 4.10),
                (420, 5.00),
            ] {
                harness.tick(seconds, price, 4_000.0, 700.0);
            }
            harness.tick(421, 2.40, 0.0, 15_000.0);
            harness.realized_pnl()
        };
        let rug = {
            let mut harness = ScenarioHarness::new();
            harness.fund_first_tranche();
            harness.tick(77, 0.40, 0.0, 30_000.0);
            harness.realized_pnl()
        };
        let false_start = {
            let mut harness = ScenarioHarness::new();
            harness.qualify_virtual_probe();
            harness.tick(60, 0.49, 0.0, 8_000.0);
            harness.realized_pnl()
        };
        assert!(winner > 0.0 && rug < 0.0 && false_start.abs() < 1e-9);
        assert!(
            winner + rug + false_start > 0.0,
            "synthetic benchmark regressed: winner={winner:.2}, rug={rug:.2}, false_start={false_start:.2}"
        );
    }
}
