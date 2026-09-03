use std::collections::{HashMap, HashSet, VecDeque};

use chrono::{DateTime, Utc};
use serde::Deserialize;

use crate::config::EntryProfile;

#[derive(Clone, Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TokenSnapshot {
    pub id: String,
    pub name: Option<String>,
    pub symbol: Option<String>,
    pub usd_price: Option<f64>,
    pub mcap: Option<f64>,
    pub fdv: Option<f64>,
    pub liquidity: Option<f64>,
    pub organic_score: Option<f64>,
    pub audit: Option<Audit>,
    pub stats5m: Option<WindowStats>,
    pub stats1h: Option<WindowStats>,
    pub stats24h: Option<WindowStats>,
    #[serde(skip, default = "default_discovery_source")]
    pub discovery_source: String,
}

fn default_discovery_source() -> String {
    "jupiter".into()
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Audit {
    pub is_sus: Option<bool>,
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WindowStats {
    pub price_change: Option<f64>,
    pub volume_change: Option<f64>,
    pub buy_volume: Option<f64>,
    pub sell_volume: Option<f64>,
    pub buy_organic_volume: Option<f64>,
    pub sell_organic_volume: Option<f64>,
    pub num_buys: Option<u64>,
    pub num_traders: Option<u64>,
    pub num_organic_buyers: Option<u64>,
    pub num_net_buyers: Option<i64>,
}

impl TokenSnapshot {
    pub fn label(&self) -> &str {
        self.symbol
            .as_deref()
            .or(self.name.as_deref())
            .unwrap_or("?")
    }

    pub fn total_volume_5m(&self) -> f64 {
        let stats = self.stats5m.as_ref();
        stats.and_then(|s| s.buy_volume).unwrap_or(0.0)
            + stats.and_then(|s| s.sell_volume).unwrap_or(0.0)
    }

    pub fn total_volume_24h(&self) -> Option<f64> {
        let stats = self.stats24h.as_ref()?;
        Some(stats.buy_volume.unwrap_or(0.0) + stats.sell_volume.unwrap_or(0.0))
    }

    pub fn buy_sell_ratio(&self) -> f64 {
        let stats = self.stats5m.as_ref();
        let buys = stats.and_then(|s| s.buy_volume).unwrap_or(0.0);
        let sells = stats.and_then(|s| s.sell_volume).unwrap_or(0.0);
        if sells <= 0.0 {
            if buys > 0.0 { f64::INFINITY } else { 0.0 }
        } else {
            buys / sells
        }
    }
}

#[derive(Clone, Debug)]
pub struct RadarState {
    pub streak: u32,
    /// Recent determinate radar decisions. A repeated/cached Jupiter sample is
    /// neutral and therefore does not erase a real sequence.
    pub recent_qualifications: VecDeque<bool>,
    pub last_pulse: u64,
    pub last_buy_volume_5m: f64,
    pub last_num_buys_5m: Option<u64>,
    pub last_mcap: Option<f64>,
    pub last_liquidity: Option<f64>,
    pub quarantine_reasons: Vec<String>,
    pub cooldown_until: Option<DateTime<Utc>>,
    /// A funded campaign has ended. Ordinary Jupiter qualification is locked
    /// while the exact-flow re-entry watcher looks for renewed 5m HA strength.
    pub awaiting_reentry_confirmation: bool,
    /// One renewed leg is allowed; repeated re-entry loops are not.
    pub reentry_used: bool,
    /// Failed starts are cheap resets, but only a bounded number are allowed
    /// inside one volume campaign so chop cannot create an entry loop.
    pub failed_start_resets: u8,
}

#[derive(Clone, Debug)]
pub struct Candidate {
    pub episode_id: i64,
    pub promoted_at: DateTime<Utc>,
    pub promoted_pulse: u64,
    pub evaluation_count: u64,
    pub last_persisted_at: Option<DateTime<Utc>>,
    /// Highest observed price since this promotion. Used to distinguish a
    /// fresh advance from a weak bounce after a sharp candidate-level dump.
    pub high_price: f64,
    /// Replay-only confirmation gate. Live candidates leave this unset.
    pub recent_min_buy_share: Option<(u64, f64)>,
    /// Built while a promoted candidate is under Helius investigation, then
    /// carried into the position so HA exits are not cold-started at entry.
    pub heikin_ashi_5m: HeikinAshiState,
    pub heikin_ashi_1m: HeikinAshiState,
    pub latest: TokenSnapshot,
}

#[derive(Clone, Debug)]
pub struct Position {
    pub trade_id: i64,
    pub opened_at: DateTime<Utc>,
    pub probe_entry_price: f64,
    /// Exact-flow signal that created the virtual probe. This prevents the
    /// violent funding lane from borrowing stale displacement later.
    pub probe_signal_buy_usd: f64,
    pub probe_signal_buy_share: f64,
    pub probe_signal_price_return_pct: f64,
    pub entry_price: f64,
    pub high_price: f64,
    pub peak_mark_return_pct: f64,
    pub peak_rolling_buy_usd: f64,
    pub exhaustion_started_at: Option<DateTime<Utc>>,
    /// When a funded position lacks enough cushion to safely wait for a 5m HA
    /// close, this tracks how long intraminute flow has remained weak.
    pub probe_scale_started_at: Option<DateTime<Utc>>,
    pub probe_scale_anchor_price: f64,
    /// First fresh post-entry breakout awaiting confirmation for the next
    /// tranche. The anchor does not chase every subsequent tick upward.
    pub scale_breakout_started_at: Option<DateTime<Utc>>,
    pub scale_breakout_anchor_price: f64,
    pub scale_stage: u8,
    pub last_scale_at: DateTime<Utc>,
    pub last_scale_price: f64,
    pub deployed_notional_usd: f64,
    /// Total cost deployed before any partial profit protection.
    pub gross_deployed_notional_usd: f64,
    pub realized_partial_gross_pnl_usd: f64,
    pub realized_partial_pnl_usd: f64,
    pub profit_shock_deleveraged: bool,
    pub scaled_in: bool,
    /// The most recent change to funded weighted cost starts a short probation:
    /// price must separate from cost quickly or the start is abandoned.
    pub funded_probation_started_at: Option<DateTime<Utc>>,
    pub funded_probation_graduated: bool,
    /// One immediate, one-tranche reset is allowed after a cost-basis exit.
    /// If that reset also fails, the campaign must wait for the slower green
    /// 5m HA re-entry instead of repeatedly chopping itself up.
    pub cost_basis_reset_used: bool,
    pub last_flow_check_second: Option<i64>,
    pub heikin_ashi_5m: HeikinAshiState,
    pub heikin_ashi_1m: HeikinAshiState,
    /// Green 5m HA closes completed after the current funded entry/scale.
    pub consecutive_green_5m_heikin_ashi: u32,
    pub consecutive_red_1m_heikin_ashi: u32,
    pub last_persisted_at: Option<DateTime<Utc>>,
    pub latest: TokenSnapshot,
}

#[derive(Clone, Debug, Default)]
pub struct HeikinAshiState {
    pub raw: Option<RawCandle>,
    pub previous: Option<HeikinAshiCandle>,
    /// Body returns from the three most recent green candles. Red candles are
    /// judged against the strength that immediately preceded them, rather
    /// than against an arbitrary absolute price or market-cap percentage.
    pub recent_green_body_returns: VecDeque<f64>,
    pub processed_signatures: HashSet<String>,
}

#[derive(Clone, Copy, Debug)]
pub struct RawCandle {
    pub start_ts: i64,
    pub open: f64,
    pub high: f64,
    pub low: f64,
    pub close: f64,
}

#[derive(Clone, Copy, Debug)]
pub struct HeikinAshiCandle {
    pub start_ts: i64,
    pub open: f64,
    pub high: f64,
    pub low: f64,
    pub close: f64,
}

#[derive(Clone, Debug)]
pub enum Worker {
    Candidate(Candidate),
    Position(Position),
}

#[derive(Clone, Debug)]
pub struct Variant {
    pub profile: EntryProfile,
    pub workers: HashMap<String, Worker>,
}

impl Variant {
    pub fn new(profile: EntryProfile) -> Self {
        Self {
            profile,
            workers: HashMap::new(),
        }
    }
}
