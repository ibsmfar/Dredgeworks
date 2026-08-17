use std::collections::{HashMap, HashSet, VecDeque};

use anyhow::Result;
use chrono::{DateTime, Duration as ChronoDuration, Utc};
use tracing::{debug, info, warn};

use crate::{
    config::{Config, EntryProfile},
    helius::{CandidateSpec, ExactFlowEvent, FlowUpdate},
    model::{Candidate, Position, RadarState, TokenSnapshot, Variant, Worker},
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
            .max(self.config.exit_fast_window.as_secs()) as i64;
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
            promote_candidates(
                self.pulse,
                now,
                variant,
                &self.radar,
                trending,
                self.config.max_exact_candidates,
                storage,
            )?;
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
                self.config.entry_profiles[0].minimum_buy_volume(token.liquidity.unwrap_or(0.0));
            let mcap = token.mcap.unwrap_or(0.0);
            let buy_mcap_ratio = buy_volume_mcap_ratio(token);
            let candidate_universe = mcap > 0.0
                && mcap <= self.config.max_candidate_mcap_usd
                && buy_mcap_ratio >= self.config.discovery_min_buy_mcap_ratio;
            let state = self.radar.entry(token.id.clone()).or_insert(RadarState {
                streak: 0,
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
            let qualifies = buy_volume >= minimum_buy
                && (normal_directional_flow || overwhelming_turnover)
                && candidate_universe
                && fresh_activity;
            state.streak = if qualifies && state.last_pulse + 1 == self.pulse {
                state.streak + 1
            } else if qualifies {
                1
            } else {
                0
            };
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
    max_candidates: usize,
    storage: &Storage,
) -> Result<()> {
    for (index, token) in trending.iter().enumerate() {
        if variant.workers.len() >= max_candidates {
            break;
        }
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
        // The previous episode cannot donate its Jupiter streak to the next
        // one. Four newly-qualified pulses must accrue before re-promotion.
        state.streak = 0;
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
    let drawdown_from_candidate_high_pct = if candidate.high_price > 0.0 && current_price > 0.0 {
        (current_price / candidate.high_price - 1.0) * 100.0
    } else {
        0.0
    };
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
    if config.rebound_drawdown_trigger_pct > 0.0
        && drawdown_from_candidate_high_pct <= -config.rebound_drawdown_trigger_pct
    {
        let window_seconds = config.rebound_confirmation.as_secs().max(1);
        let recent = flow_metrics(
            history,
            exact_events,
            now,
            window_seconds,
            config.exit_fast_bucket.as_secs().min(window_seconds).max(1),
        );
        let rebound_confirmed = rebound_flow_confirmed(
            &recent,
            window_seconds,
            config.exit_fast_bucket.as_secs(),
            config.rebound_min_buy_share,
            config.rebound_min_price_return_pct,
        );
        if !rebound_confirmed {
            evaluation.qualifies = false;
            evaluation
                .reasons
                .push("sharp_drawdown_rebound_unconfirmed");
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
        storage.event(
                pulse,
                now,
                profile.id,
                &candidate.latest,
                "paper_buy",
                &format!(
                    "profile={}; entry_price={entry_price:.12}; notional_usd={:.2}; exact_buy_rolling_usd={:.2}; buy_share={:.3}; active_buckets={}; price_return_pct={:.3}; drawdown_from_candidate_high_pct={drawdown_from_candidate_high_pct:.3}",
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
            exact_buy_usd = evaluation.metrics.buy_usd,
            buy_share = evaluation.metrics.buy_share,
            "paper buy"
        );
        return Ok(Some(Worker::Position(Position {
            trade_id,
            opened_at: now,
            probe_entry_price: entry_price,
            entry_price,
            high_price: mark_price,
            peak_mark_return_pct: 0.0,
            peak_rolling_buy_usd: evaluation.metrics.buy_usd,
            adverse_flow_started_at: None,
            exhaustion_started_at: None,
            probe_scale_started_at: None,
            deployed_fraction: config.probe_fraction,
            deployed_notional_usd: initial_notional_usd,
            scaled_in: config.probe_fraction >= 1.0,
            remaining_fraction: 1.0,
            realized_proceeds_multiple: 0.0,
            runner_scaled_out: false,
            last_flow_check_second: None,
            last_persisted_at: Some(now),
            latest: candidate.latest,
        })));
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

fn rebound_flow_confirmed(
    metrics: &FlowMetrics,
    window_seconds: u64,
    bucket_seconds: u64,
    minimum_buy_share: f64,
    minimum_price_return_pct: f64,
) -> bool {
    let bucket_seconds = bucket_seconds.min(window_seconds).max(1);
    let required_buckets = 2_usize.min(window_seconds.div_ceil(bucket_seconds) as usize);
    metrics.history_seconds + 0.5 >= window_seconds as f64
        && metrics.buy_share >= minimum_buy_share
        && metrics.price_return_pct >= minimum_price_return_pct
        && metrics.active_buckets >= required_buckets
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
    let fast_metrics = flow_metrics(
        history,
        exact_events,
        flow_now,
        config.exit_fast_window.as_secs(),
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
    let adverse_flow = fast_sell_share >= config.exit_min_sell_share
        && fast_net_sell_usd >= required_net_sell_usd
        && fast_metrics.sell_active_buckets >= config.exit_min_active_buckets;
    let negative_catalyst = if adverse_flow {
        let started_at = position.adverse_flow_started_at.get_or_insert(flow_now);
        flow_now
            .signed_duration_since(*started_at)
            .to_std()
            .is_ok_and(|duration| duration >= config.exit_negative_confirmation)
    } else {
        position.adverse_flow_started_at = None;
        false
    };
    let buy_exhausted = position.peak_rolling_buy_usd > 0.0
        && metrics.buy_usd <= position.peak_rolling_buy_usd * config.exit_buy_exhaustion_ratio;
    let exhaustion_signal = buy_exhausted && buy_share <= config.exit_exhaustion_max_buy_share;
    let mut mark_return_pct = (mark_price / position.entry_price - 1.0) * 100.0;
    position.peak_mark_return_pct = position.peak_mark_return_pct.max(mark_return_pct);
    let probe_runup_pct = (mark_price / position.probe_entry_price - 1.0) * 100.0;
    let probe_age = flow_now
        .signed_duration_since(position.opened_at)
        .to_std()
        .unwrap_or_default();
    let probe_flow_holds = !exhaustion_signal && buy_share >= profile.min_buy_share;
    let scale_entry_gate_holds = !config.compound_scale_requires_entry_gate
        || compound_scale_entry_gate_holds(
            config,
            profile,
            &position.latest,
            history,
            exact_events,
            flow_now,
        );
    let probe_scale_ready = !position.scaled_in
        && mark_return_pct >= config.probe_scale_trigger_pct
        && probe_runup_pct <= config.probe_scale_max_runup_pct
        && probe_age >= config.probe_scale_min_age
        && buy_share >= config.probe_scale_min_buy_share
        && probe_flow_holds
        && scale_entry_gate_holds;
    let scale_in_now = if probe_scale_ready {
        let started_at = position.probe_scale_started_at.get_or_insert(flow_now);
        flow_now
            .signed_duration_since(*started_at)
            .to_std()
            .is_ok_and(|duration| duration >= config.probe_scale_confirmation)
    } else {
        position.probe_scale_started_at = None;
        false
    };
    if scale_in_now {
        let added_fraction = 1.0 - position.deployed_fraction;
        let available_cash_usd = storage.paper_account()?.available_cash_usd().max(0.0);
        let added_notional_usd = if config.compound_portfolio_after_probe {
            let liquidity_cap_usd =
                position.latest.liquidity.unwrap_or(0.0) * config.compound_scale_liquidity_fraction;
            let capacity_usd = (liquidity_cap_usd - position.deployed_notional_usd).max(0.0);
            available_cash_usd.min(capacity_usd)
        } else {
            config.notional_usd * added_fraction
        };
        if added_notional_usd <= f64::EPSILON {
            position.probe_scale_started_at = Some(flow_now);
        } else if available_cash_usd + f64::EPSILON < added_notional_usd {
            position.probe_scale_started_at = Some(flow_now);
        } else {
            let scale_price = mark_price * (1.0 + config.entry_slippage_bps / 10_000.0);
            let total_notional_usd = position.deployed_notional_usd + added_notional_usd;
            let weighted_units = position.deployed_notional_usd / position.entry_price
                + added_notional_usd / scale_price;
            position.entry_price = total_notional_usd / weighted_units;
            position.deployed_notional_usd = total_notional_usd;
            position.deployed_fraction = 1.0;
            position.scaled_in = true;
            position.probe_scale_started_at = None;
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
                    "profile={}; scale_price={scale_price:.12}; added_notional_usd={:.2}; total_notional_usd={:.2}; weighted_entry_price={:.12}; probe_runup_pct={probe_runup_pct:.4}; probe_age_seconds={:.1}; mark_return_pct={mark_return_pct:.4}; five_minute_buy_usd={:.2}; five_minute_buy_share={buy_share:.4}",
                    profile.name,
                    added_notional_usd,
                    position.deployed_notional_usd,
                    position.entry_price,
                    probe_age.as_secs_f64(),
                    metrics.buy_usd,
                ),
            )?;
        }
    }
    let hard_stop =
        config.hard_stop_loss_pct > 0.0 && mark_return_pct <= -config.hard_stop_loss_pct;
    let pullback_from_high_pct = if position.high_price > 0.0 {
        (mark_price / position.high_price - 1.0) * 100.0
    } else {
        0.0
    };
    let profit_guard = position.scaled_in
        && position.peak_mark_return_pct >= config.profit_guard_trigger_pct
        && pullback_from_high_pct <= -config.profit_guard_max_pullback_pct
        && (buy_share <= config.exit_exhaustion_max_buy_share
            || fast_sell_share >= config.exit_min_sell_share);
    let scale_out_now = !negative_catalyst
        && exhaustion_signal
        && !position.runner_scaled_out
        && config.runner_scaleout_trigger_pct > 0.0
        && config.runner_scaleout_fraction > 0.0
        && mark_return_pct >= config.runner_scaleout_trigger_pct;
    if scale_out_now {
        let fraction = config
            .runner_scaleout_fraction
            .min(position.remaining_fraction);
        let scale_price = mark_price * (1.0 - config.exit_slippage_bps / 10_000.0);
        position.realized_proceeds_multiple += fraction * scale_price / position.entry_price;
        position.remaining_fraction -= fraction;
        position.runner_scaled_out = true;
        position.exhaustion_started_at = Some(flow_now);
        storage.event(
            pulse,
            now,
            profile.id,
            &position.latest,
            "paper_scale_out",
            &format!(
                "profile={}; scale_price={scale_price:.12}; sold_fraction={fraction:.4}; remaining_fraction={:.4}; mark_return_pct={mark_return_pct:.4}; five_minute_buy_usd={:.2}; five_minute_buy_share={buy_share:.4}",
                profile.name,
                position.remaining_fraction,
                metrics.buy_usd,
            ),
        )?;
    }
    let exhaustion_confirmation = if position.runner_scaled_out {
        config.runner_exhaustion_confirmation
    } else {
        config.exit_exhaustion_confirmation
    };
    let exhaustion = if exhaustion_signal {
        let started_at = position.exhaustion_started_at.get_or_insert(flow_now);
        flow_now
            .signed_duration_since(*started_at)
            .to_std()
            .is_ok_and(|duration| duration >= exhaustion_confirmation)
    } else {
        position.exhaustion_started_at = None;
        false
    };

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
            !(hard_stop || profit_guard || negative_catalyst || exhaustion),
            &position.latest,
        )?;
        position.last_persisted_at = Some(now);
    }

    let held = now.signed_duration_since(position.opened_at).to_std()?;
    let exit_reason = if hard_stop {
        Some("hard_loss_cap")
    } else if profit_guard {
        Some("profit_guard")
    } else if negative_catalyst {
        Some("negative_flow_catalyst")
    } else if exhaustion {
        Some("buy_volume_exhausted")
    } else if held >= config.max_hold {
        Some("max_hold")
    } else {
        None
    };

    let Some(reason) = exit_reason else {
        return Ok(Some(Worker::Position(position)));
    };

    let exit_price = mark_price * (1.0 - config.exit_slippage_bps / 10_000.0);
    let realized_gross = blended_gross_return(
        position.realized_proceeds_multiple,
        position.remaining_fraction,
        position.entry_price,
        exit_price,
    );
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
            "profile={}; reason={reason}; exit_price={exit_price:.12}; net_return_pct={:.4}; pnl_usd={pnl_usd:.4}; runner_scaled_out={}; remaining_fraction={:.4}; realized_proceeds_multiple={:.4}; peak_mark_return_pct={:.4}; pullback_from_high_pct={pullback_from_high_pct:.4}; five_minute_buy_usd={:.2}; five_minute_sell_usd={:.2}; five_minute_buy_share={buy_share:.4}; peak_five_minute_buy_usd={:.2}; fast_buy_usd={:.2}; fast_sell_usd={:.2}; fast_sell_share={fast_sell_share:.4}; fast_net_sell_usd={fast_net_sell_usd:.2}; required_net_sell_usd={required_net_sell_usd:.2}",
            profile.name,
            realized_net * 100.0,
            position.runner_scaled_out,
            position.remaining_fraction,
            position.realized_proceeds_multiple,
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

fn compound_scale_entry_gate_holds(
    config: &Config,
    profile: &EntryProfile,
    token: &TokenSnapshot,
    history: Option<&VecDeque<FlowSample>>,
    exact_events: Option<&VecDeque<ExactFlowEvent>>,
    now: DateTime<Utc>,
) -> bool {
    let metrics = flow_metrics(
        history,
        exact_events,
        now,
        profile.confirmation_seconds,
        config.flow_bucket.as_secs(),
    );
    let minimum_buy_usd = profile.minimum_buy_volume(token.liquidity.unwrap_or(0.0));
    let available_buckets = profile
        .confirmation_seconds
        .div_ceil(config.flow_bucket.as_secs()) as usize;
    let required_buckets = profile.min_active_buckets.min(available_buckets);

    metrics.buy_usd >= minimum_buy_usd
        && metrics.buy_share >= profile.min_buy_share
        && metrics.active_buckets >= required_buckets
        && metrics.largest_buy_share <= profile.max_single_batch_share
        && metrics.price_return_pct >= profile.min_price_return_pct
}

fn blended_gross_return(
    realized_proceeds_multiple: f64,
    remaining_fraction: f64,
    entry_price: f64,
    final_exit_price: f64,
) -> f64 {
    realized_proceeds_multiple + remaining_fraction * final_exit_price / entry_price - 1.0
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
    let minimum_buy_usd = profile.minimum_buy_volume(liquidity);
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
    if metrics.largest_buy_share > profile.max_single_batch_share {
        reasons.push("concentrated_buy_flow");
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
    for event in &events {
        let age = now
            .signed_duration_since(event.observed_at)
            .num_seconds()
            .max(0) as u64;
        if event.buy {
            active_buckets.insert(age / bucket_seconds.max(1));
        } else {
            sell_active_buckets.insert(age / bucket_seconds.max(1));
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
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::WindowStats;

    #[test]
    fn staged_exit_combines_realized_and_remaining_proceeds() {
        // Half sold at 2x realizes 1.0x initial capital; the other half sold
        // at 4x realizes another 2.0x, for 3.0x proceeds and +200% profit.
        let gross = blended_gross_return(1.0, 0.5, 1.0, 4.0);
        assert!((gross - 2.0).abs() < 1e-9);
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
    fn dynamic_minimum_scales_and_caps() {
        let profile = &crate::config::default_profile();
        assert_eq!(profile.minimum_buy_volume(35_000.0), 5_000.0);
        assert_eq!(profile.minimum_buy_volume(200_000.0), 10_000.0);
        assert_eq!(profile.minimum_buy_volume(1_000_000.0), 20_000.0);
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
                last_pulse: 40,
                last_buy_volume_5m: 50_000.0,
                last_num_buys_5m: Some(100),
            },
        )]);

        reset_radar_streak(&mut radar, "mint", 41);

        assert_eq!(radar["mint"].streak, 0);
        assert_eq!(radar["mint"].last_pulse, 41);
        assert_eq!(radar["mint"].last_buy_volume_5m, 50_000.0);
    }

    #[test]
    fn sharp_drawdown_rebound_needs_renewed_buy_pressure() {
        let weak_bounce = FlowMetrics {
            history_seconds: 30.0,
            buy_share: 0.459,
            price_return_pct: 11.0,
            active_buckets: 5,
            ..FlowMetrics::default()
        };
        let recovered = FlowMetrics {
            buy_share: 0.58,
            ..weak_bounce.clone()
        };

        assert!(!rebound_flow_confirmed(&weak_bounce, 30, 5, 0.55, 2.0));
        assert!(rebound_flow_confirmed(&recovered, 30, 5, 0.55, 2.0));
    }
}
