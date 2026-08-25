use std::collections::{HashMap, VecDeque};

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
    /// Recent determinate radar decisions. Cached Jupiter samples are neutral
    /// and do not erase an otherwise valid Strategy 4 qualification sequence.
    pub recent_qualifications: VecDeque<bool>,
    pub last_pulse: u64,
    pub last_buy_volume_5m: f64,
    pub last_num_buys_5m: Option<u64>,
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
    pub latest: TokenSnapshot,
}

#[derive(Clone, Debug)]
pub struct Position {
    pub trade_id: i64,
    pub opened_at: DateTime<Utc>,
    pub entry_price: f64,
    pub high_price: f64,
    pub peak_mark_return_pct: f64,
    pub peak_rolling_buy_usd: f64,
    pub deployed_notional_usd: f64,
    pub last_flow_check_second: Option<i64>,
    pub last_persisted_at: Option<DateTime<Utc>>,
    pub latest: TokenSnapshot,
}

#[derive(Clone, Debug)]
pub struct ReentryWatch {
    pub started_at: DateTime<Utc>,
    pub last_flow_check_second: Option<i64>,
    pub last_persisted_at: Option<DateTime<Utc>>,
    pub latest: TokenSnapshot,
}

#[derive(Clone, Debug)]
pub enum Worker {
    Candidate(Candidate),
    Position(Position),
    ReentryWatch(ReentryWatch),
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
