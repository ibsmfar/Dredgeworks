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
}

const HEIKIN_ASHI_5M_CANDLE_SECONDS: i64 = 300;
const HEIKIN_ASHI_1M_CANDLE_SECONDS: i64 = 60;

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
                apply_ended_worker_radar_state(
                    &mut self.radar,
                    &ended,
                    self.pulse,
                    now,
                    self.config.heikin_ashi_reentry_cooldown,
                );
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
            apply_ended_worker_radar_state(
                &mut self.radar,
                &ended,
                self.pulse,
                now,
                self.config.heikin_ashi_reentry_cooldown,
            );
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
                recent_qualifications: VecDeque::new(),
                last_pulse: 0,
                last_buy_volume_5m: 0.0,
                last_num_buys_5m: None,
                cooldown_until: None,
            });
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
                heikin_ashi_5m: HeikinAshiState::default(),
                heikin_ashi_1m: HeikinAshiState::default(),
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
) -> Result<Vec<EndedWorker>> {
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
            let exit_reason = storage.latest_trade_exit_reason(&mint)?;
            ended_mints.push(EndedWorker { mint, exit_reason });
        }
    }
    Ok(ended_mints)
}

struct EndedWorker {
    mint: String,
    exit_reason: Option<String>,
}

fn apply_ended_worker_radar_state(
    radar: &mut HashMap<String, RadarState>,
    ended: &EndedWorker,
    pulse: u64,
    _now: DateTime<Utc>,
    _heikin_ashi_cooldown: std::time::Duration,
) {
    if ended
        .exit_reason
        .as_deref()
        .is_some_and(|reason| reason.starts_with("heikin_ashi_"))
    {
        reset_radar_streak(radar, &ended.mint, pulse);
    } else {
        reset_radar_streak(radar, &ended.mint, pulse);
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

fn apply_radar_cooldown(
    radar: &mut HashMap<String, RadarState>,
    mint: &str,
    pulse: u64,
    until: DateTime<Utc>,
) {
    let state = radar.entry(mint.to_owned()).or_insert(RadarState {
        streak: 0,
        recent_qualifications: VecDeque::new(),
        last_pulse: pulse,
        last_buy_volume_5m: 0.0,
        last_num_buys_5m: None,
        cooldown_until: None,
    });
    state.streak = 0;
    state.recent_qualifications.clear();
    state.last_pulse = pulse;
    state.cooldown_until = Some(until);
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
    let heikin_ashi_warmup_start = candidate.promoted_at
        - ChronoDuration::from_std(config.heikin_ashi_warmup)
            .unwrap_or(ChronoDuration::zero());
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
            notional_usd = initial_notional_usd,
            exact_buy_usd = evaluation.metrics.buy_usd,
            buy_share = evaluation.metrics.buy_share,
            "virtual probe / paper entry"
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
            profit_guard_started_at: None,
            probe_scale_started_at: None,
            scale_stage: if config.probe_fraction >= 1.0 { 4 } else { 0 },
            last_scale_at: now,
            last_scale_price: entry_price,
            full_scale_armed_at: None,
            full_scale_armed_high_price: 0.0,
            full_scale_pullback_seen: false,
            deployed_fraction: config.probe_fraction,
            deployed_notional_usd: initial_notional_usd,
            scaled_in: config.probe_fraction >= 1.0,
            remaining_fraction: 1.0,
            realized_proceeds_multiple: 0.0,
            runner_scaled_out: false,
            profit_guard_scaled_out: false,
            last_flow_check_second: None,
            heikin_ashi_5m: candidate.heikin_ashi_5m,
            heikin_ashi_1m: candidate.heikin_ashi_1m,
            consecutive_red_1m_heikin_ashi: 0,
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
    let closed_heikin_ashi_5m = update_heikin_ashi_state(
        &mut position.heikin_ashi_5m,
        exact_events,
        position.opened_at,
        now,
        HEIKIN_ASHI_5M_CANDLE_SECONDS,
    );
    let closed_heikin_ashi_1m = update_heikin_ashi_state(
        &mut position.heikin_ashi_1m,
        exact_events,
        position.opened_at,
        now,
        HEIKIN_ASHI_1M_CANDLE_SECONDS,
    );
    if let Some(candle) = closed_heikin_ashi_5m {
        storage.event(
            pulse,
            now,
            profile.id,
            &position.latest,
            "paper_heikin_ashi_5m_close",
            &format!(
                "profile={}; start_ts={}; open={:.12}; high={:.12}; low={:.12}; close={:.12}; color={}",
                profile.name,
                candle.start_ts,
                candle.open,
                candle.high,
                candle.low,
                candle.close,
                if candle.close < candle.open { "red" } else { "green" },
            ),
        )?;
    }
    if let Some(candle) = closed_heikin_ashi_1m {
        let is_red = candle.close < candle.open;
        if is_red {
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
                "profile={}; start_ts={}; open={:.12}; high={:.12}; low={:.12}; close={:.12}; color={}; consecutive_red_1m={}",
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
    let heikin_ashi_5m_red_close = closed_heikin_ashi_5m
        .is_some_and(|candle| candle.close < candle.open);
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
    let next_scale_stage = (position.scale_stage + 1).min(4);
    let (fresh_stage_ready, fresh_stage_metrics, fresh_stage_minimum_buy_usd) =
        if config.compound_portfolio_after_probe && position.scale_stage <= 3 {
            fresh_scale_stage_gate(
                config,
                profile,
                &position.latest,
                history,
                exact_events,
                flow_now,
                position.last_scale_at,
                position.last_scale_price,
                mark_price,
            )
        } else {
            (false, FlowMetrics::default(), 0.0)
        };
    let probe_scale_ready = position.scale_stage == 0
        && mark_return_pct >= config.probe_scale_trigger_pct
        && probe_runup_pct <= config.probe_scale_max_runup_pct
        && probe_age >= config.probe_scale_min_age
        && buy_share >= config.probe_scale_min_buy_share
        && probe_flow_holds
        && fresh_stage_ready;
    let stage_return_hurdle_holds = scale_stage_return_hurdle_holds(
        position.scale_stage,
        mark_return_pct,
        config.scale_stage_two_min_return_pct,
        config.full_scale_min_return_pct,
    );
    let full_scale_stage_is_fresh = full_scale_stage_is_fresh(
        next_scale_stage,
        position.last_scale_at,
        flow_now,
        config.full_scale_max_stage_age,
    );
    let breadth_gate = scale_breadth_gate(
        config,
        next_scale_stage,
        &position.latest,
        &metrics,
        &fresh_stage_metrics,
    );
    let full_scale_rearm_enabled = config.full_scale_rearm_pullback_pct > 0.0;
    if full_scale_rearm_enabled
        && position.scale_stage == 3
        && mark_return_pct >= config.full_scale_min_return_pct
    {
        if position.full_scale_armed_at.is_none() {
            position.full_scale_armed_at = Some(flow_now);
            position.full_scale_armed_high_price = mark_price;
            storage.event(
                pulse,
                now,
                profile.id,
                &position.latest,
                "paper_full_scale_armed",
                &format!(
                    "profile={}; mark_price={mark_price:.12}; weighted_return_pct={mark_return_pct:.4}; required_pullback_pct={:.4}",
                    profile.name,
                    config.full_scale_rearm_pullback_pct,
                ),
            )?;
        } else if !position.full_scale_pullback_seen {
            position.full_scale_armed_high_price =
                position.full_scale_armed_high_price.max(mark_price);
        }
    }
    if full_scale_rearm_enabled
        && position.scale_stage == 3
        && position.full_scale_armed_at.is_some()
        && !position.full_scale_pullback_seen
        && position.full_scale_armed_high_price > 0.0
    {
        let pullback_pct = (mark_price / position.full_scale_armed_high_price - 1.0) * 100.0;
        if pullback_pct <= -config.full_scale_rearm_pullback_pct {
            position.full_scale_pullback_seen = true;
            storage.event(
                pulse,
                now,
                profile.id,
                &position.latest,
                "paper_full_scale_pullback",
                &format!(
                    "profile={}; armed_high_price={:.12}; mark_price={mark_price:.12}; pullback_pct={pullback_pct:.4}",
                    profile.name,
                    position.full_scale_armed_high_price,
                ),
            )?;
        }
    }
    let full_scale_reclaim_holds = !full_scale_rearm_enabled
        || position.scale_stage != 3
        || (position.full_scale_pullback_seen
            && mark_price >= position.full_scale_armed_high_price);
    let scale_in_now = if probe_scale_ready {
        let started_at = position.probe_scale_started_at.get_or_insert(flow_now);
        flow_now
            .signed_duration_since(*started_at)
            .to_std()
            .is_ok_and(|duration| duration >= config.probe_scale_confirmation)
    } else {
        position.probe_scale_started_at = None;
        fresh_stage_ready
            && !exhaustion_signal
            && stage_return_hurdle_holds
            && full_scale_stage_is_fresh
            && full_scale_reclaim_holds
            && breadth_gate.qualifies
    };
    if scale_in_now {
        let available_cash_usd = storage.paper_account()?.available_cash_usd().max(0.0);
        let next_stage = if config.compound_portfolio_after_probe {
            next_scale_stage
        } else {
            3
        };
        let desired_total_notional_usd = if config.compound_portfolio_after_probe {
            let liquidity_cap_usd =
                position.latest.liquidity.unwrap_or(0.0) * config.compound_scale_liquidity_fraction;
            let portfolio_cap_usd = position.deployed_notional_usd + available_cash_usd;
            let stage_target_usd = match next_stage {
                1 => config.scale_stage_one_usd,
                2 => config.scale_stage_two_usd,
                3 => config.scale_stage_three_usd,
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
            position.deployed_fraction = total_notional_usd / config.notional_usd;
            position.scaled_in = true;
            position.scale_stage = next_stage;
            position.last_scale_at = flow_now;
            position.last_scale_price = scale_price;
            if next_stage == 3 {
                position.full_scale_armed_at = None;
                position.full_scale_armed_high_price = 0.0;
                position.full_scale_pullback_seen = false;
            }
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
                    "profile={}; stage={next_stage}; scale_price={scale_price:.12}; added_notional_usd={:.2}; total_notional_usd={:.2}; weighted_entry_price={:.12}; probe_runup_pct={probe_runup_pct:.4}; probe_age_seconds={:.1}; pre_scale_return_pct={pre_scale_return_pct:.4}; mark_return_pct={mark_return_pct:.4}; five_minute_buy_usd={:.2}; five_minute_buy_share={buy_share:.4}; breadth_available={}; buy_transactions_5m={}; traders_5m={}; net_buyers_5m={}; required_buy_transactions_5m={}; required_traders_5m={}; required_net_buyers_5m={}; fresh_buy_usd={:.2}; fresh_minimum_buy_usd={fresh_stage_minimum_buy_usd:.2}; fresh_buy_share={:.4}; fresh_active_buckets={}; fresh_price_return_pct={:.4}",
                    profile.name,
                    added_notional_usd,
                    position.deployed_notional_usd,
                    position.entry_price,
                    probe_age.as_secs_f64(),
                    metrics.buy_usd,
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
    let active_hard_stop_pct = if position.scaled_in {
        config.hard_stop_loss_pct
    } else {
        config.probe_hard_stop_loss_pct
    };
    let hard_stop = active_hard_stop_pct > 0.0 && mark_return_pct <= -active_hard_stop_pct;
    let virtual_probe = position.deployed_notional_usd <= f64::EPSILON;
    let hard_stop_exit = hard_stop && virtual_probe;
    let pullback_from_high_pct = if position.high_price > 0.0 {
        (mark_price / position.high_price - 1.0) * 100.0
    } else {
        0.0
    };
    let weak_flow_for_profit_guard = if config.profit_guard_require_both_flow_signals {
        buy_share <= config.exit_exhaustion_max_buy_share
            && fast_sell_share >= config.exit_min_sell_share
    } else {
        buy_share <= config.exit_exhaustion_max_buy_share
            || fast_sell_share >= config.exit_min_sell_share
    };
    let profit_guard_signal = position.scale_stage >= 4
        && position.peak_mark_return_pct >= config.profit_guard_trigger_pct
        && pullback_from_high_pct <= -config.profit_guard_max_pullback_pct
        && weak_flow_for_profit_guard;
    let profit_guard = if profit_guard_signal {
        let started_at = position.profit_guard_started_at.get_or_insert(flow_now);
        flow_now
            .signed_duration_since(*started_at)
            .to_std()
            .is_ok_and(|duration| duration >= config.profit_guard_confirmation)
    } else {
        position.profit_guard_started_at = None;
        false
    };
    let profit_guard_scaleout_now = profit_guard
        && !position.profit_guard_scaled_out
        && config.profit_guard_scaleout_fraction > 0.0;
    if profit_guard_scaleout_now {
        let fraction = config
            .profit_guard_scaleout_fraction
            .min(position.remaining_fraction);
        let scale_price = mark_price * (1.0 - config.exit_slippage_bps / 10_000.0);
        position.realized_proceeds_multiple += fraction * scale_price / position.entry_price;
        position.remaining_fraction -= fraction;
        position.profit_guard_scaled_out = true;
        position.profit_guard_started_at = None;
        storage.event(
            pulse,
            now,
            profile.id,
            &position.latest,
            "paper_profit_guard_scale_out",
            &format!(
                "profile={}; scale_price={scale_price:.12}; sold_fraction={fraction:.4}; remaining_fraction={:.4}; mark_return_pct={mark_return_pct:.4}; peak_mark_return_pct={:.4}; pullback_from_high_pct={pullback_from_high_pct:.4}; five_minute_buy_share={buy_share:.4}",
                profile.name,
                position.remaining_fraction,
                position.peak_mark_return_pct,
            ),
        )?;
    }
    let profit_guard_exit = profit_guard && config.profit_guard_scaleout_fraction <= 0.0;
    let probe_profit_guard = !position.scaled_in
        && position.peak_mark_return_pct >= config.probe_profit_guard_trigger_pct
        && pullback_from_high_pct <= -config.probe_profit_guard_max_pullback_pct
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
    let exhaustion_exit = exhaustion && virtual_probe;
    let current_mcap_usd = position.latest.mcap.unwrap_or(f64::INFINITY);
    let projected_guard_min_return_pct = if current_mcap_usd <= config.heikin_ashi_small_mcap_usd {
        config.heikin_ashi_small_min_projected_return_pct
    } else if current_mcap_usd < config.heikin_ashi_large_mcap_usd {
        config.heikin_ashi_mid_min_projected_return_pct
    } else {
        config.heikin_ashi_large_min_projected_return_pct
    };
    let projected_guard_price =
        mark_price * (1.0 - config.heikin_ashi_projected_guard_drift_pct / 100.0);
    let projected_guard_return_pct = (projected_guard_price / position.entry_price - 1.0) * 100.0;
    let projected_5m_red = project_heikin_ashi_candle(&position.heikin_ashi_5m, projected_guard_price)
        .is_some_and(|candle| candle.close < candle.open);
    let projected_5m_guard = position.peak_mark_return_pct
        >= config.heikin_ashi_projected_guard_min_peak_return_pct
        && projected_5m_red
        && projected_guard_return_pct <= projected_guard_min_return_pct;
    let heikin_ashi_exit_reason = if projected_5m_guard {
        Some("heikin_ashi_projected_5m_red_guard")
    } else if heikin_ashi_5m_red_close {
        Some("heikin_ashi_5m_red_close")
    } else {
        None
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
            !(hard_stop_exit
                || profit_guard_exit
                || probe_profit_guard
                || heikin_ashi_exit_reason.is_some()
                || negative_catalyst
                || exhaustion_exit),
            &position.latest,
        )?;
        position.last_persisted_at = Some(now);
    }

    let held = now.signed_duration_since(position.opened_at).to_std()?;
    let exit_reason = if hard_stop_exit {
        Some("virtual_probe_invalidated")
    } else if probe_profit_guard {
        Some("probe_profit_guard")
    } else if profit_guard_exit {
        Some("profit_guard")
    } else if let Some(reason) = heikin_ashi_exit_reason {
        Some(reason)
    } else if negative_catalyst {
        Some("negative_flow_catalyst")
    } else if exhaustion_exit {
        Some("virtual_probe_expired")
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
    let minimum_buy_usd = profile.minimum_buy_volume(token.liquidity.unwrap_or(0.0))
        * window_seconds as f64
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
        profile.max_single_batch_share,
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
    maximum_single_buy_share: f64,
    minimum_price_return_pct: f64,
    return_since_scale_pct: f64,
    elapsed: std::time::Duration,
    fresh_window: std::time::Duration,
) -> bool {
    elapsed >= fresh_window
        && metrics.buy_usd >= minimum_buy_usd
        && metrics.buy_share >= minimum_buy_share
        && metrics.active_buckets >= minimum_active_buckets
        && metrics.largest_buy_share <= maximum_single_buy_share
        && metrics.price_return_pct >= minimum_price_return_pct
        && return_since_scale_pct >= minimum_price_return_pct
}

fn scale_stage_return_hurdle_holds(
    current_stage: u8,
    mark_return_pct: f64,
    stage_two_min_return_pct: f64,
    full_scale_min_return_pct: f64,
) -> bool {
    match current_stage {
        0 => true,
        1 => mark_return_pct >= stage_two_min_return_pct,
        2 => mark_return_pct >= stage_two_min_return_pct,
        3 => mark_return_pct >= full_scale_min_return_pct,
        _ => false,
    }
}

fn full_scale_stage_is_fresh(
    next_stage: u8,
    last_scale_at: DateTime<Utc>,
    now: DateTime<Utc>,
    maximum_age: std::time::Duration,
) -> bool {
    next_stage < 4
        || now
            .signed_duration_since(last_scale_at)
            .to_std()
            .is_ok_and(|elapsed| elapsed <= maximum_age)
}

fn scale_breadth_gate(
    config: &Config,
    next_stage: u8,
    token: &TokenSnapshot,
    metrics: &FlowMetrics,
    fresh_metrics: &FlowMetrics,
) -> BreadthGate {
    if next_stage >= 4 {
        let required_buy_transactions = config.full_scale_min_fresh_buy_transactions;
        let exact_traders_available = fresh_metrics.unique_traders > 0;
        let stats = token.stats5m.as_ref();
        // A compact live stream has exact transaction velocity but not wallet
        // owners. Its Jupiter wallet totals cover five minutes, so retain the
        // stricter five-minute floors rather than treating them as fresh 30s
        // breadth. Historical full-transaction replay can use true fresh
        // wallet counts directly.
        let required_traders = if exact_traders_available {
            config.full_scale_min_fresh_traders
        } else {
            config
                .full_scale_min_fresh_traders
                .max(config.full_scale_min_traders_5m)
        };
        let required_net_buyers = if exact_traders_available {
            config.full_scale_min_fresh_net_buyers
        } else {
            config
                .full_scale_min_fresh_net_buyers
                .max(config.full_scale_min_net_buyers_5m)
        };
        let traders = if exact_traders_available {
            fresh_metrics.unique_traders
        } else {
            stats.and_then(|value| value.num_traders).unwrap_or(0)
        };
        let net_buyers = if exact_traders_available {
            fresh_metrics.net_buyers
        } else {
            stats.and_then(|value| value.num_net_buyers).unwrap_or(0)
        };
        let wallet_breadth_available = exact_traders_available
            || stats
                .is_some_and(|value| value.num_traders.is_some() && value.num_net_buyers.is_some());
        return BreadthGate {
            available: wallet_breadth_available,
            qualifies: wallet_breadth_available
                && fresh_metrics.buy_transactions >= required_buy_transactions
                && traders >= required_traders
                && net_buyers >= required_net_buyers as i64,
            buy_transactions: fresh_metrics.buy_transactions,
            traders,
            net_buyers,
            required_buy_transactions,
            required_traders,
            required_net_buyers,
        };
    }

    let stage_fraction = match next_stage {
        1 => 0.0,
        2 => 0.25,
        3 => 0.50,
        _ => 1.00,
    };
    let required_buy_transactions =
        (config.full_scale_min_buy_transactions_5m as f64 * stage_fraction).ceil() as u64;
    let required_traders = (config.full_scale_min_traders_5m as f64 * stage_fraction).ceil() as u64;
    let required_net_buyers =
        (config.full_scale_min_net_buyers_5m as f64 * stage_fraction).ceil() as u64;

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

fn close_raw_heikin_ashi_candle(
    state: &mut HeikinAshiState,
    raw: RawCandle,
) -> HeikinAshiCandle {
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

fn candle_start_ts(timestamp: i64, candle_seconds: i64) -> i64 {
    timestamp.div_euclid(candle_seconds) * candle_seconds
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::WindowStats;
    use chrono::TimeZone;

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
        )
        .unwrap();
        assert!(closed.close < closed.open);

        let duplicate = update_heikin_ashi_state(
            &mut state,
            Some(&events),
            opened_at,
            Utc.timestamp_opt(601, 0).single().unwrap(),
        );
        assert!(duplicate.is_none());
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
                recent_qualifications: VecDeque::from([true, true, true, true]),
                last_pulse: 40,
                last_buy_volume_5m: 50_000.0,
                last_num_buys_5m: Some(100),
                cooldown_until: None,
            },
        )]);

        reset_radar_streak(&mut radar, "mint", 41);

        assert_eq!(radar["mint"].streak, 0);
        assert!(radar["mint"].recent_qualifications.is_empty());
        assert_eq!(radar["mint"].last_pulse, 41);
        assert_eq!(radar["mint"].last_buy_volume_5m, 50_000.0);
    }

    #[test]
    fn heikin_ashi_exit_applies_reentry_cooldown() {
        let now = Utc::now();
        let ended = EndedWorker {
            mint: "mint".to_owned(),
            exit_reason: Some("heikin_ashi_red_close".to_owned()),
        };
        let mut radar = HashMap::new();
        apply_ended_worker_radar_state(
            &mut radar,
            &ended,
            7,
            now,
            std::time::Duration::from_secs(1_200),
        );

        let state = radar.get("mint").unwrap();
        assert_eq!(state.streak, 0);
        assert!(state.recent_qualifications.is_empty());
        assert_eq!(state.last_pulse, 7);
        assert!(state
            .cooldown_until
            .is_some_and(|until| until >= now + ChronoDuration::minutes(20)));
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
                0.40,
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
        assert!(scale_stage_return_hurdle_holds(0, 0.0, 10.0, 20.0));
        assert!(!scale_stage_return_hurdle_holds(1, 9.99, 10.0, 20.0));
        assert!(scale_stage_return_hurdle_holds(1, 10.0, 10.0, 20.0));
        assert!(!scale_stage_return_hurdle_holds(2, 9.99, 10.0, 20.0));
        assert!(scale_stage_return_hurdle_holds(2, 10.0, 10.0, 20.0));
        assert!(!scale_stage_return_hurdle_holds(3, 19.99, 10.0, 20.0));
        assert!(scale_stage_return_hurdle_holds(3, 20.0, 10.0, 20.0));
    }

    #[test]
    fn final_throttle_must_belong_to_the_same_expansion_campaign() {
        let now = Utc::now();
        let maximum_age = std::time::Duration::from_secs(120);

        assert!(full_scale_stage_is_fresh(
            4,
            now - ChronoDuration::seconds(120),
            now,
            maximum_age,
        ));
        assert!(!full_scale_stage_is_fresh(
            4,
            now - ChronoDuration::seconds(121),
            now,
            maximum_age,
        ));
        assert!(full_scale_stage_is_fresh(
            3,
            now - ChronoDuration::hours(1),
            now,
            maximum_age,
        ));
    }
}
