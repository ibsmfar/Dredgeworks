use std::collections::{BTreeMap, HashMap, HashSet, VecDeque};

use anyhow::Result;
use chrono::{DateTime, Duration as ChronoDuration, Utc};
use tracing::{debug, info, warn};

use crate::{
    config::{Config, EntryProfile},
    helius::{CandidateSpec, ExactFlowEvent, FlowUpdate},
    model::{Candidate, Position, RadarState, ReentryWatch, TokenSnapshot, Variant, Worker},
    storage::{ClosedTrade, EntryEvaluationRecord, Storage},
};

#[derive(Clone, Debug)]
struct FlowSample {
    at: DateTime<Utc>,
    token: TokenSnapshot,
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
}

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
        }
    }

    pub fn next_pulse(&mut self) -> u64 {
        self.pulse += 1;
        self.pulse
    }

    pub fn pulse(&self) -> u64 {
        self.pulse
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
                    Worker::ReentryWatch(watch) => (&watch.latest, false),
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
        let mut specs = specs.into_values().collect::<Vec<_>>();
        specs.sort_by(|left, right| {
            right
                .1
                .cmp(&left.1)
                .then_with(|| right.2.total_cmp(&left.2))
        });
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
                        let mut ended = false;
                        for variant in &mut self.variants {
                            let Some(worker) = variant.workers.remove(&mint) else {
                                continue;
                            };
                            let (episode_id, latest) = match worker {
                                Worker::Candidate(candidate) => {
                                    (candidate.episode_id, candidate.latest)
                                }
                                Worker::ReentryWatch(watch) => {
                                    storage.event(
                                        self.pulse,
                                        now,
                                        variant.profile.id,
                                        &watch.latest,
                                        "reentry_watch_unsupported",
                                        &reason,
                                    )?;
                                    ended = true;
                                    continue;
                                }
                                position @ Worker::Position(_) => {
                                    variant.workers.insert(mint.clone(), position);
                                    continue;
                                }
                            };
                            storage.finish_candidate_episode(
                                episode_id,
                                "unsupported",
                                now,
                                None,
                            )?;
                            storage.event(
                                self.pulse,
                                now,
                                variant.profile.id,
                                &latest,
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
            .max(self.config.flow_window.as_secs()) as i64;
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
            for mint in ended_mints {
                reset_radar_streak(&mut self.radar, &mint, self.pulse);
            }
        }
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
        for mint in ended_mints {
            reset_radar_streak(&mut self.radar, &mint, self.pulse);
        }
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
        self.update_radar(now, trending)?;
        for variant in &mut self.variants {
            promote_candidates(self.pulse, now, variant, &self.radar, trending, storage)?;
        }
        Ok(())
    }

    pub fn variant_profiles(&self) -> impl Iterator<Item = &EntryProfile> {
        self.variants.iter().map(|variant| &variant.profile)
    }

    fn update_radar(&mut self, now: DateTime<Utc>, trending: &[TokenSnapshot]) -> Result<()> {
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
                && buy_mcap_ratio >= self.config.discovery_min_buy_mcap_ratio;
            let state = self.radar.entry(token.id.clone()).or_insert(RadarState {
                streak: 0,
                recent_qualifications: VecDeque::new(),
                last_pulse: 0,
                last_buy_volume_5m: 0.0,
                last_num_buys_5m: None,
            });
            let first_sample = state.last_pulse == 0;
            let counter_advanced = stats
                .and_then(|stats| stats.num_buys)
                .zip(state.last_num_buys_5m)
                .is_some_and(|(current, previous)| current > previous);
            let volume_advanced =
                buy_volume >= state.last_buy_volume_5m + self.config.discovery_min_buy_delta_usd;
            let fresh_activity = first_sample || counter_advanced || volume_advanced;
            let price_change_pct = stats.and_then(|stats| stats.price_change).unwrap_or(0.0);
            let normal_directional_flow = buy_share >= self.config.discovery_min_buy_share;
            let overwhelming_turnover = index + 1 <= self.config.discovery_turnover_max_rank
                && buy_share >= self.config.discovery_turnover_min_buy_share
                && buy_volume >= minimum_buy * self.config.discovery_turnover_buy_multiple
                && buy_mcap_ratio >= self.config.discovery_turnover_mcap_ratio
                && price_change_pct >= self.config.discovery_turnover_min_price_change_pct;
            let base_qualifies = buy_volume >= minimum_buy
                && (normal_directional_flow || overwhelming_turnover)
                && candidate_universe;
            // Cached Jupiter data is neutral. Two positive determinate pulses
            // among the latest three are enough to start exact-flow vetting.
            if fresh_activity || !base_qualifies {
                state
                    .recent_qualifications
                    .push_back(base_qualifies && fresh_activity);
                while state.recent_qualifications.len() > 3 {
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

            if !self.observed_until.contains_key(&token.id) {
                self.observed_order.push(token.id.clone());
            }
            self.observed_until.insert(token.id.clone(), until);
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
        let worker = self
            .variants
            .iter_mut()
            .find_map(|variant| variant.workers.get_mut(mint))?;
        let token = match worker {
            Worker::Candidate(candidate) => &mut candidate.latest,
            Worker::Position(position) => &mut position.latest,
            Worker::ReentryWatch(watch) => &mut watch.latest,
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
}

fn promote_candidates(
    pulse: u64,
    now: DateTime<Utc>,
    variant: &mut Variant,
    radar: &HashMap<String, RadarState>,
    trending: &[TokenSnapshot],
    storage: &Storage,
) -> Result<()> {
    for (index, token) in trending.iter().enumerate() {
        let streak = radar.get(&token.id).map(|state| state.streak).unwrap_or(0);
        if streak < variant.profile.discovery_pulses || variant.workers.contains_key(&token.id) {
            continue;
        }
        let episode_id =
            storage.open_candidate_episode(pulse, now, variant.profile.id, index + 1, token)?;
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
                "profile={}; qualifying_decisions_last_three={streak}; buy_volume_5m_usd={buy_volume:.2}; buy_share={buy_share:.3}; buy_mcap_ratio={buy_mcap_ratio:.6}",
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
                latest: token.clone(),
            }),
        );
    }
    Ok(())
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
) -> Result<Vec<String>> {
    let mut ended_mints = Vec::new();
    let mints = variant.workers.keys().cloned().collect::<Vec<_>>();
    for mint in mints {
        let Some(worker) = variant.workers.remove(&mint) else {
            continue;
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
            Worker::ReentryWatch(watch) => process_reentry_watch(
                config,
                pulse,
                now,
                &variant.profile,
                watch,
                latest.get(&mint),
                exact_flow.get(&mint),
                storage,
            )?,
        };
        if let Some(worker) = next {
            variant.workers.insert(mint.clone(), worker);
        } else {
            ended_mints.push(mint);
        }
    }
    Ok(ended_mints)
}

fn reset_radar_streak(radar: &mut HashMap<String, RadarState>, mint: &str, pulse: u64) {
    if let Some(state) = radar.get_mut(mint) {
        state.streak = 0;
        state.recent_qualifications.clear();
        state.last_pulse = pulse;
    }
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
        && let Some(mark_price) = candidate.latest.usd_price.filter(|price| *price > 0.0)
    {
        let available_cash = storage.paper_account()?.available_cash_usd().max(0.0);
        if available_cash + f64::EPSILON >= config.notional_usd {
            let entry_price = mark_price * (1.0 + config.entry_slippage_bps / 10_000.0);
            let trade_id = storage.open_trade(
                pulse,
                now,
                profile.id,
                &candidate.latest,
                entry_price,
                config.notional_usd,
            )?;
            storage.finish_candidate_episode(
                candidate.episode_id,
                "entered",
                now,
                Some(trade_id),
            )?;
            storage.event(
                pulse,
                now,
                profile.id,
                &candidate.latest,
                "paper_buy",
                &format!(
                    "profile={}; trigger=exact_15s_gate; entry_price={entry_price:.12}; notional_usd={:.2}; exact_buy_usd={:.2}; buy_share={:.3}; active_buckets={}; price_return_pct={:.3}",
                    profile.name,
                    config.notional_usd,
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
                notional_usd = config.notional_usd,
                "paper entry after exact 15-second gate"
            );
            return Ok(Some(Worker::Position(Position {
                trade_id,
                opened_at: now,
                entry_price,
                high_price: mark_price,
                peak_mark_return_pct: 0.0,
                peak_rolling_buy_usd: evaluation.metrics.buy_usd,
                deployed_notional_usd: config.notional_usd,
                last_flow_check_second: None,
                last_persisted_at: Some(now),
                latest: candidate.latest,
            })));
        }
    }

    if now.signed_duration_since(candidate.promoted_at).to_std()? >= config.candidate_timeout {
        storage.finish_candidate_episode(candidate.episode_id, "expired", now, None)?;
        storage.event(
            pulse,
            now,
            profile.id,
            &candidate.latest,
            "candidate_expired",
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

#[derive(Clone, Copy, Debug)]
struct RawMinuteCandle {
    start_ts: i64,
    open: f64,
    high: f64,
    low: f64,
    close: f64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum HeikinAshiColor {
    Green,
    Red,
}

impl RawMinuteCandle {
    fn new(start_ts: i64, price: f64) -> Self {
        Self {
            start_ts,
            open: price,
            high: price,
            low: price,
            close: price,
        }
    }

    fn update(&mut self, price: f64) {
        self.high = self.high.max(price);
        self.low = self.low.min(price);
        self.close = price;
    }
}

fn current_heikin_ashi_5m_color(
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    now: DateTime<Utc>,
) -> Option<HeikinAshiColor> {
    let events = exact_events?;
    let current_bucket_start = (now.timestamp() / 300) * 300;
    let mut raw_by_bucket: BTreeMap<i64, RawMinuteCandle> = BTreeMap::new();

    for event in events {
        if event.price_usd <= 0.0 || !event.price_usd.is_finite() || event.observed_at > now {
            continue;
        }
        let bucket_start = (event.observed_at.timestamp() / 300) * 300;
        raw_by_bucket
            .entry(bucket_start)
            .and_modify(|candle| candle.update(event.price_usd))
            .or_insert_with(|| RawMinuteCandle::new(bucket_start, event.price_usd));
    }

    let mut previous_ha_open: Option<f64> = None;
    let mut previous_ha_close: Option<f64> = None;
    let mut current_color = None;

    for raw in raw_by_bucket.values() {
        let ha_close = (raw.open + raw.high + raw.low + raw.close) / 4.0;
        let ha_open = match (previous_ha_open, previous_ha_close) {
            (Some(open), Some(close)) => (open + close) / 2.0,
            _ => (raw.open + raw.close) / 2.0,
        };
        previous_ha_open = Some(ha_open);
        previous_ha_close = Some(ha_close);

        if raw.start_ts == current_bucket_start {
            current_color = Some(if ha_close < ha_open {
                HeikinAshiColor::Red
            } else {
                HeikinAshiColor::Green
            });
        }
    }

    current_color
}

fn current_heikin_ashi_1m_color(
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    now: DateTime<Utc>,
) -> Option<HeikinAshiColor> {
    let events = exact_events?;
    let current_bucket_start = (now.timestamp() / 60) * 60;
    let mut raw_by_bucket: BTreeMap<i64, RawMinuteCandle> = BTreeMap::new();

    for event in events {
        if event.price_usd <= 0.0 || !event.price_usd.is_finite() || event.observed_at > now {
            continue;
        }
        let bucket_start = (event.observed_at.timestamp() / 60) * 60;
        raw_by_bucket
            .entry(bucket_start)
            .and_modify(|candle| candle.update(event.price_usd))
            .or_insert_with(|| RawMinuteCandle::new(bucket_start, event.price_usd));
    }

    let mut previous_ha_open: Option<f64> = None;
    let mut previous_ha_close: Option<f64> = None;
    let mut current_color = None;

    for raw in raw_by_bucket.values() {
        let ha_close = (raw.open + raw.high + raw.low + raw.close) / 4.0;
        let ha_open = match (previous_ha_open, previous_ha_close) {
            (Some(open), Some(close)) => (open + close) / 2.0,
            _ => (raw.open + raw.close) / 2.0,
        };
        previous_ha_open = Some(ha_open);
        previous_ha_close = Some(ha_close);

        if raw.start_ts == current_bucket_start {
            current_color = Some(if ha_close < ha_open {
                HeikinAshiColor::Red
            } else {
                HeikinAshiColor::Green
            });
        }
    }

    current_color
}

fn latest_completed_red_heikin_ashi_1m(
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    opened_at: DateTime<Utc>,
    now: DateTime<Utc>,
) -> Option<RawMinuteCandle> {
    let events = exact_events?;
    let current_minute_start = (now.timestamp() / 60) * 60;
    let opened_ts = opened_at.timestamp();
    let mut raw_by_minute: BTreeMap<i64, RawMinuteCandle> = BTreeMap::new();

    for event in events {
        if event.price_usd <= 0.0 || !event.price_usd.is_finite() {
            continue;
        }
        let minute_start = (event.observed_at.timestamp() / 60) * 60;
        if minute_start >= current_minute_start {
            continue;
        }
        raw_by_minute
            .entry(minute_start)
            .and_modify(|candle| candle.update(event.price_usd))
            .or_insert_with(|| RawMinuteCandle::new(minute_start, event.price_usd));
    }

    let mut previous_ha_open: Option<f64> = None;
    let mut previous_ha_close: Option<f64> = None;
    let mut latest_red = None;

    for raw in raw_by_minute.values() {
        let ha_close = (raw.open + raw.high + raw.low + raw.close) / 4.0;
        let ha_open = match (previous_ha_open, previous_ha_close) {
            (Some(open), Some(close)) => (open + close) / 2.0,
            _ => (raw.open + raw.close) / 2.0,
        };
        previous_ha_open = Some(ha_open);
        previous_ha_close = Some(ha_close);

        let candle_closed_after_entry = raw.start_ts + 60 > opened_ts;
        if candle_closed_after_entry && ha_close < ha_open {
            latest_red = Some(*raw);
        } else if candle_closed_after_entry {
            latest_red = None;
        }
    }

    latest_red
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
    position.high_price = position.high_price.max(mark_price);
    if position.last_flow_check_second == Some(now.timestamp()) {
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
    position.peak_rolling_buy_usd = position.peak_rolling_buy_usd.max(metrics.buy_usd);

    let total_flow = metrics.buy_usd + metrics.sell_usd;
    let buy_share = if total_flow > 0.0 {
        metrics.buy_usd / total_flow
    } else {
        0.0
    };
    let mark_return_pct = (mark_price / position.entry_price - 1.0) * 100.0;
    position.peak_mark_return_pct = position.peak_mark_return_pct.max(mark_return_pct);
    let held = now.signed_duration_since(position.opened_at).to_std()?;
    let pullback_from_high_pct = if position.high_price > 0.0 {
        (mark_price / position.high_price - 1.0) * 100.0
    } else {
        0.0
    };
    let red_ha_1m =
        latest_completed_red_heikin_ashi_1m(exact_events, position.opened_at, now).is_some();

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
            !red_ha_1m,
            &position.latest,
        )?;
        position.last_persisted_at = Some(now);
    }

    if !red_ha_1m {
        return Ok(Some(Worker::Position(position)));
    }
    let reason = "heikin_ashi_1m_red_close";

    let exit_price = mark_price * (1.0 - config.exit_slippage_bps / 10_000.0);
    let realized_gross = exit_price / position.entry_price - 1.0;
    let realized_net = realized_gross - config.round_trip_fee_bps / 10_000.0;
    let pnl_usd = position.deployed_notional_usd * realized_net;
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
            "profile={}; reason={reason}; held_seconds={:.1}; exit_price={exit_price:.12}; net_return_pct={:.4}; pnl_usd={pnl_usd:.4}; peak_mark_return_pct={:.4}; pullback_from_high_pct={pullback_from_high_pct:.4}; five_minute_buy_usd={:.2}; five_minute_sell_usd={:.2}; five_minute_buy_share={buy_share:.4}; peak_five_minute_buy_usd={:.2}",
            profile.name,
            held.as_secs_f64(),
            realized_net * 100.0,
            position.peak_mark_return_pct,
            metrics.buy_usd,
            metrics.sell_usd,
            position.peak_rolling_buy_usd,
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
    if current_heikin_ashi_5m_color(exact_events, now) == Some(HeikinAshiColor::Red) {
        storage.event(
            pulse,
            now,
            profile.id,
            &position.latest,
            "scalp_reentry_stopped",
            "current 5m Heikin Ashi appeared red after 1m scalp exit",
        )?;
        return Ok(None);
    }
    Ok(Some(Worker::ReentryWatch(ReentryWatch {
        started_at: now,
        last_flow_check_second: Some(now.timestamp()),
        last_persisted_at: Some(now),
        latest: position.latest,
    })))
}

fn process_reentry_watch(
    config: &Config,
    pulse: u64,
    now: DateTime<Utc>,
    profile: &EntryProfile,
    mut watch: ReentryWatch,
    snapshot: Option<&TokenSnapshot>,
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    storage: &Storage,
) -> Result<Option<Worker>> {
    if let Some(snapshot) = snapshot {
        watch.latest = snapshot.clone();
    }
    if watch.last_flow_check_second == Some(now.timestamp()) {
        return Ok(Some(Worker::ReentryWatch(watch)));
    }
    watch.last_flow_check_second = Some(now.timestamp());

    let stop_color = current_heikin_ashi_5m_color(exact_events, now);
    let reentry_color = current_heikin_ashi_1m_color(exact_events, now);
    let persist = watch.last_persisted_at.is_none_or(|last| {
        now.signed_duration_since(last)
            .to_std()
            .is_ok_and(|elapsed| elapsed >= config.metric_persist_interval)
    });
    if persist {
        storage.worker_observation(
            pulse,
            now,
            profile.id,
            "reentry_watch",
            reentry_color == Some(HeikinAshiColor::Green)
                && stop_color != Some(HeikinAshiColor::Red),
            &watch.latest,
        )?;
        watch.last_persisted_at = Some(now);
    }

    if stop_color == Some(HeikinAshiColor::Red) {
        storage.event(
            pulse,
            now,
            profile.id,
            &watch.latest,
            "scalp_reentry_stopped",
            "current 5m Heikin Ashi appeared red; same-mint scalp loop ended",
        )?;
        return Ok(None);
    }

    match reentry_color {
        Some(HeikinAshiColor::Green) => {
            let Some(mark_price) = watch.latest.usd_price.filter(|price| *price > 0.0) else {
                return Ok(Some(Worker::ReentryWatch(watch)));
            };
            let available_cash = storage.paper_account()?.available_cash_usd().max(0.0);
            if available_cash + f64::EPSILON < config.notional_usd {
                return Ok(Some(Worker::ReentryWatch(watch)));
            }
            let entry_price = mark_price * (1.0 + config.entry_slippage_bps / 10_000.0);
            let trade_id = storage.open_trade(
                pulse,
                now,
                profile.id,
                &watch.latest,
                entry_price,
                config.notional_usd,
            )?;
            storage.event(
                pulse,
                now,
                profile.id,
                &watch.latest,
                "paper_buy",
                &format!(
                    "profile={}; trigger=appearing_green_1m_ha_reentry; entry_price={entry_price:.12}; notional_usd={:.2}",
                    profile.name, config.notional_usd
                ),
            )?;
            info!(
                profile = profile.name,
                token = watch.latest.label(),
                mint = watch.latest.id,
                entry_price,
                notional_usd = config.notional_usd,
                "paper re-entry while current 1m Heikin Ashi is green"
            );
            Ok(Some(Worker::Position(Position {
                trade_id,
                opened_at: now,
                entry_price,
                high_price: mark_price,
                peak_mark_return_pct: 0.0,
                peak_rolling_buy_usd: 0.0,
                deployed_notional_usd: config.notional_usd,
                last_flow_check_second: Some(now.timestamp()),
                last_persisted_at: Some(now),
                latest: watch.latest,
            })))
        }
        Some(HeikinAshiColor::Red) | None => Ok(Some(Worker::ReentryWatch(watch))),
    }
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

fn minimum_entry_buy_usd(config: &Config, profile: &EntryProfile, token: &TokenSnapshot) -> f64 {
    let mcap_floor = token
        .mcap
        .filter(|mcap| *mcap > 0.0)
        .map(|mcap| mcap * config.discovery_min_buy_mcap_ratio)
        .unwrap_or(0.0);
    profile.buy_floor_usd.max(mcap_floor)
}

fn monitoring_seconds(ready_at: DateTime<Utc>, now: DateTime<Utc>) -> f64 {
    now.signed_duration_since(ready_at)
        .num_milliseconds()
        .max(0) as f64
        / 1_000.0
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::WindowStats;

    #[test]
    fn completed_red_one_minute_heikin_ashi_is_the_exit_signal() {
        let base = Utc::now()
            .date_naive()
            .and_hms_opt(12, 0, 0)
            .unwrap()
            .and_utc();
        let mut events = VecDeque::new();
        for (seconds, price) in [
            (0, 1.00),
            (20, 1.10),
            (40, 1.20),
            (60, 1.25),
            (80, 0.80),
            (100, 0.60),
        ] {
            events.push_back(ExactFlowEvent {
                mint: "mint".into(),
                signature: seconds.to_string(),
                slot: seconds,
                observed_at: base + ChronoDuration::seconds(seconds as i64),
                buy: seconds < 60,
                token_amount: 1.0,
                price_usd: price,
                notional_usd: 1.0,
                trader: None,
            });
        }

        let opened_at = base + ChronoDuration::seconds(10);
        assert!(
            latest_completed_red_heikin_ashi_1m(
                Some(&events),
                opened_at,
                base + ChronoDuration::seconds(61),
            )
            .is_none()
        );
        assert!(
            latest_completed_red_heikin_ashi_1m(
                Some(&events),
                opened_at,
                base + ChronoDuration::seconds(121),
            )
            .is_some()
        );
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
        }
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
            },
        )]);

        reset_radar_streak(&mut radar, "mint", 41);

        assert_eq!(radar["mint"].streak, 0);
        assert_eq!(radar["mint"].last_pulse, 41);
        assert_eq!(radar["mint"].last_buy_volume_5m, 50_000.0);
        assert!(radar["mint"].recent_qualifications.is_empty());
    }
}
