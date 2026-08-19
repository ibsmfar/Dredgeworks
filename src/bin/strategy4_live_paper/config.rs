use std::{env, path::PathBuf, time::Duration};

use anyhow::{Context, Result, bail};

#[derive(Clone, Debug)]
pub struct Config {
    pub api_base: String,
    pub api_key: Option<String>,
    pub helius_wss_url: String,
    pub helius_rpc_url: String,
    pub dexscreener_api_base: String,
    pub max_candidate_pools: usize,
    pub max_exact_candidates: usize,
    pub max_helius_credits: f64,
    pub database_path: PathBuf,
    pub report_dir: PathBuf,
    pub poll_interval: Duration,
    pub observer_interval: Duration,
    pub request_spacing: Duration,
    pub radar_limit: usize,
    pub observer_batch_size: usize,
    pub entry_profiles: Vec<EntryProfile>,
    pub discovery_min_buy_share: f64,
    pub discovery_turnover_min_buy_share: f64,
    pub discovery_turnover_buy_multiple: f64,
    pub discovery_turnover_mcap_ratio: f64,
    pub discovery_turnover_min_price_change_pct: f64,
    pub discovery_turnover_max_rank: usize,
    pub discovery_min_buy_delta_usd: f64,
    pub discovery_min_buy_mcap_ratio: f64,
    pub max_candidate_mcap_usd: f64,
    pub flow_window: Duration,
    pub flow_bucket: Duration,
    pub min_entry_mcap_usd: f64,
    pub max_entry_mcap_usd: f64,
    pub min_liquidity_usd: f64,
    pub starting_balance_usd: f64,
    pub notional_usd: f64,
    /// After a fixed probe confirms, advance through staged position targets
    /// before deploying the remaining available paper cash.
    pub compound_portfolio_after_probe: bool,
    /// A probe must repeat the complete entry-flow gate before staged capital
    /// can be added.
    pub compound_scale_requires_entry_gate: bool,
    /// Maximum fraction of reported pool liquidity that compound exposure may
    /// occupy. Ignored unless compound portfolio scaling is enabled.
    pub compound_scale_liquidity_fraction: f64,
    pub entry_slippage_bps: f64,
    pub exit_slippage_bps: f64,
    pub round_trip_fee_bps: f64,
    pub hard_stop_loss_pct: f64,
    pub probe_fraction: f64,
    pub probe_scale_trigger_pct: f64,
    pub probe_scale_confirmation: Duration,
    pub probe_scale_min_age: Duration,
    pub probe_scale_max_runup_pct: f64,
    pub probe_scale_min_buy_share: f64,
    pub scale_stage_one_usd: f64,
    pub scale_stage_two_usd: f64,
    pub scale_stage_three_usd: f64,
    pub scale_stage_fresh_window: Duration,
    pub scale_stage_min_buy_share: f64,
    pub scale_stage_min_active_buckets: usize,
    pub scale_stage_min_price_return_pct: f64,
    pub scale_stage_two_min_return_pct: f64,
    pub full_scale_min_return_pct: f64,
    pub full_scale_rearm_pullback_pct: f64,
    /// Five-minute Jupiter breadth required at the final throttle. The first
    /// $5 -> $50 throttle remains volume-led; $50 -> $100 uses 50% of these
    /// values, and the final portfolio throttle uses all of them.
    pub full_scale_min_traders_5m: u64,
    pub full_scale_min_buy_transactions_5m: u64,
    pub full_scale_min_net_buyers_5m: u64,
    /// Breadth inside the fresh post-stage flow window. These stricter values
    /// apply only to the final portfolio throttle, not probe entry or $50/$100.
    pub full_scale_min_fresh_buy_transactions: u64,
    pub full_scale_min_fresh_traders: u64,
    pub full_scale_min_fresh_net_buyers: u64,
    pub full_scale_max_stage_age: Duration,
    pub probe_hard_stop_loss_pct: f64,
    pub probe_profit_guard_trigger_pct: f64,
    pub probe_profit_guard_max_pullback_pct: f64,
    pub profit_guard_trigger_pct: f64,
    pub profit_guard_max_pullback_pct: f64,
    pub profit_guard_confirmation: Duration,
    pub profit_guard_require_both_flow_signals: bool,
    pub profit_guard_scaleout_fraction: f64,
    pub exit_fast_window: Duration,
    pub exit_fast_bucket: Duration,
    pub exit_min_sell_share: f64,
    pub exit_min_net_sell_usd: f64,
    pub exit_min_net_sell_liquidity_ratio: f64,
    pub exit_min_active_buckets: usize,
    pub exit_negative_confirmation: Duration,
    pub exit_buy_exhaustion_ratio: f64,
    pub exit_exhaustion_max_buy_share: f64,
    pub exit_exhaustion_confirmation: Duration,
    pub heikin_ashi_warmup: Duration,
    pub heikin_ashi_reentry_cooldown: Duration,
    pub heikin_ashi_small_mcap_usd: f64,
    pub heikin_ashi_large_mcap_usd: f64,
    pub heikin_ashi_projected_guard_min_peak_return_pct: f64,
    pub heikin_ashi_projected_guard_drift_pct: f64,
    pub heikin_ashi_small_min_projected_return_pct: f64,
    pub heikin_ashi_mid_min_projected_return_pct: f64,
    pub heikin_ashi_large_min_projected_return_pct: f64,
    pub runner_scaleout_trigger_pct: f64,
    pub runner_scaleout_fraction: f64,
    pub runner_exhaustion_confirmation: Duration,
    pub metric_persist_interval: Duration,
    pub max_hold: Duration,
    pub candidate_timeout: Duration,
    pub rebound_drawdown_trigger_pct: f64,
    pub rebound_confirmation: Duration,
    pub rebound_min_buy_share: f64,
    pub rebound_min_price_return_pct: f64,
    pub radar_retention: Duration,
    pub observer_retention: Duration,
    pub runner_thresholds_pct: Vec<f64>,
}

#[derive(Clone, Debug)]
pub struct EntryProfile {
    pub id: u32,
    pub name: &'static str,
    pub discovery_pulses: u32,
    pub buy_floor_usd: f64,
    pub liquidity_fraction: f64,
    pub buy_cap_usd: f64,
    pub min_buy_share: f64,
    pub confirmation_seconds: u64,
    pub min_active_buckets: usize,
    pub max_single_batch_share: f64,
    pub min_price_return_pct: f64,
}

impl EntryProfile {
    pub fn minimum_buy_volume(&self, liquidity_usd: f64) -> f64 {
        self.buy_floor_usd
            .max((liquidity_usd * self.liquidity_fraction).min(self.buy_cap_usd))
    }
}

impl Config {
    pub fn from_env() -> Result<Self> {
        let poll_seconds = parse_u64("S4_POLL_SECONDS", 30)?;
        let api_key = env::var("JUPITER_API_KEY")
            .ok()
            .filter(|key| !key.trim().is_empty());
        // Keyless access is 0.5 RPS; a free key raises it to 1 RPS.
        let default_spacing_ms = if api_key.is_some() { 1_100 } else { 2_100 };
        let request_spacing_ms = parse_u64("S4_REQUEST_SPACING_MS", default_spacing_ms)?;

        let helius_wss_url = env::var("SOLANA_WSS_URL")
            .context("SOLANA_WSS_URL is required for exact candidate flow")?;
        let derived_rpc_url = if let Some(rest) = helius_wss_url.strip_prefix("wss://") {
            format!("https://{rest}")
        } else if let Some(rest) = helius_wss_url.strip_prefix("ws://") {
            format!("http://{rest}")
        } else {
            bail!("SOLANA_WSS_URL must begin with wss:// or ws://");
        };

        let config = Self {
            api_base: env::var("S4_JUPITER_API_BASE")
                .unwrap_or_else(|_| "https://api.jup.ag/tokens/v2".into()),
            api_key,
            helius_wss_url,
            helius_rpc_url: env::var("SOLANA_RPC_URL").unwrap_or(derived_rpc_url),
            dexscreener_api_base: env::var("S4_DEXSCREENER_API_BASE")
                .unwrap_or_else(|_| "https://api.dexscreener.com".into()),
            max_candidate_pools: parse_usize_range("S4_MAX_CANDIDATE_POOLS", 1, 1, 4)?,
            max_exact_candidates: parse_usize_range("S4_MAX_EXACT_CANDIDATES", 8, 1, 100)?,
            max_helius_credits: parse_f64("S4_MAX_HELIUS_CREDITS", 100_000.0)?,
            database_path: env::var("S4_PAPER_DB_PATH")
                .map(PathBuf::from)
                .unwrap_or_else(|_| PathBuf::from("./data/strategy4_helius_live_paper.sqlite")),
            report_dir: env::var("S4_REPORT_DIR")
                .map(PathBuf::from)
                .unwrap_or_else(|_| PathBuf::from("./data/strategy4_helius_live_report")),
            poll_interval: Duration::from_secs(poll_seconds),
            observer_interval: Duration::from_secs(parse_u64("S4_OBSERVER_INTERVAL_SECONDS", 60)?),
            request_spacing: Duration::from_millis(request_spacing_ms),
            radar_limit: parse_usize_range("S4_RADAR_LIMIT", 100, 1, 100)?,
            observer_batch_size: parse_usize_range("S4_OBSERVER_BATCH_SIZE", 100, 1, 100)?,
            entry_profiles: vec![default_profile()],
            discovery_min_buy_share: parse_f64("S4_DISCOVERY_MIN_BUY_SHARE", 0.55)?,
            discovery_turnover_min_buy_share: parse_f64(
                "S4_DISCOVERY_TURNOVER_MIN_BUY_SHARE",
                0.50,
            )?,
            discovery_turnover_buy_multiple: parse_f64("S4_DISCOVERY_TURNOVER_BUY_MULTIPLE", 2.0)?,
            discovery_turnover_mcap_ratio: parse_f64("S4_DISCOVERY_TURNOVER_MCAP_RATIO", 0.015)?,
            discovery_turnover_min_price_change_pct: parse_f64(
                "S4_DISCOVERY_TURNOVER_MIN_PRICE_CHANGE_PCT",
                10.0,
            )?,
            discovery_turnover_max_rank: parse_usize_range(
                "S4_DISCOVERY_TURNOVER_MAX_RANK",
                10,
                1,
                100,
            )?,
            discovery_min_buy_delta_usd: parse_f64("S4_DISCOVERY_MIN_BUY_DELTA_USD", 250.0)?,
            discovery_min_buy_mcap_ratio: parse_f64("S4_DISCOVERY_MIN_BUY_MCAP_RATIO", 0.005)?,
            max_candidate_mcap_usd: parse_f64("S4_MAX_CANDIDATE_MCAP_USD", 10_000_000.0)?,
            flow_window: Duration::from_secs(parse_u64("S4_FLOW_WINDOW_SECONDS", 300)?),
            flow_bucket: Duration::from_secs(parse_u64("S4_FLOW_BUCKET_SECONDS", 15)?),
            min_entry_mcap_usd: parse_f64("S4_MIN_ENTRY_MCAP_USD", 150_000.0)?,
            max_entry_mcap_usd: parse_f64("S4_MAX_ENTRY_MCAP_USD", 10_000_000.0)?,
            min_liquidity_usd: parse_f64("S4_MIN_LIQUIDITY_USD", 0.0)?,
            starting_balance_usd: parse_f64("S4_STARTING_BALANCE_USD", 500.0)?,
            notional_usd: parse_f64("S4_NOTIONAL_USD", 100.0)?,
            compound_portfolio_after_probe: parse_bool("S4_COMPOUND_PORTFOLIO_AFTER_PROBE", false)?,
            compound_scale_requires_entry_gate: parse_bool(
                "S4_COMPOUND_SCALE_REQUIRES_ENTRY_GATE",
                false,
            )?,
            compound_scale_liquidity_fraction: parse_f64(
                "S4_COMPOUND_SCALE_LIQUIDITY_FRACTION",
                1.0,
            )?,
            entry_slippage_bps: parse_f64("S4_ENTRY_SLIPPAGE_BPS", 50.0)?,
            exit_slippage_bps: parse_f64("S4_EXIT_SLIPPAGE_BPS", 50.0)?,
            round_trip_fee_bps: parse_f64("S4_ROUND_TRIP_FEE_BPS", 30.0)?,
            hard_stop_loss_pct: parse_f64("S4_HARD_STOP_LOSS_PCT", 15.0)?,
            // Zero keeps the initial qualified observation as a virtual probe.
            // Capital is first committed when that probe earns stage one.
            probe_fraction: parse_f64("S4_PROBE_FRACTION", 0.0)?,
            probe_scale_trigger_pct: parse_f64("S4_PROBE_SCALE_TRIGGER_PCT", 15.0)?,
            probe_scale_confirmation: Duration::from_secs(parse_nonnegative_u64(
                "S4_PROBE_SCALE_CONFIRMATION_SECONDS",
                0,
            )?),
            probe_scale_min_age: Duration::from_secs(parse_u64(
                "S4_PROBE_SCALE_MIN_AGE_SECONDS",
                30,
            )?),
            probe_scale_max_runup_pct: parse_f64("S4_PROBE_SCALE_MAX_RUNUP_PCT", 75.0)?,
            probe_scale_min_buy_share: parse_f64("S4_PROBE_SCALE_MIN_BUY_SHARE", 0.515)?,
            scale_stage_one_usd: parse_f64("S4_SCALE_STAGE_ONE_USD", 20.0)?,
            scale_stage_two_usd: parse_f64("S4_SCALE_STAGE_TWO_USD", 50.0)?,
            scale_stage_three_usd: parse_f64("S4_SCALE_STAGE_THREE_USD", 100.0)?,
            scale_stage_fresh_window: Duration::from_secs(parse_u64(
                "S4_SCALE_STAGE_FRESH_WINDOW_SECONDS",
                30,
            )?),
            scale_stage_min_buy_share: parse_f64("S4_SCALE_STAGE_MIN_BUY_SHARE", 0.52)?,
            scale_stage_min_active_buckets: parse_usize_range(
                "S4_SCALE_STAGE_MIN_ACTIVE_BUCKETS",
                2,
                1,
                20,
            )?,
            scale_stage_min_price_return_pct: parse_f64(
                "S4_SCALE_STAGE_MIN_PRICE_RETURN_PCT",
                2.0,
            )?,
            scale_stage_two_min_return_pct: parse_f64("S4_SCALE_STAGE_TWO_MIN_RETURN_PCT", 10.0)?,
            full_scale_min_return_pct: parse_f64("S4_FULL_SCALE_MIN_RETURN_PCT", 20.0)?,
            // Zero disables the pullback-and-reclaim gate. Buyer breadth and
            // fresh post-stage flow then arbitrate the final throttle without
            // forcing us to chase a recovered local high.
            full_scale_rearm_pullback_pct: parse_f64("S4_FULL_SCALE_REARM_PULLBACK_PCT", 0.0)?,
            full_scale_min_traders_5m: parse_nonnegative_u64("S4_FULL_SCALE_MIN_TRADERS_5M", 100)?,
            full_scale_min_buy_transactions_5m: parse_nonnegative_u64(
                "S4_FULL_SCALE_MIN_BUY_TRANSACTIONS_5M",
                100,
            )?,
            full_scale_min_net_buyers_5m: parse_nonnegative_u64(
                "S4_FULL_SCALE_MIN_NET_BUYERS_5M",
                50,
            )?,
            full_scale_min_fresh_buy_transactions: parse_nonnegative_u64(
                "S4_FULL_SCALE_MIN_FRESH_BUY_TRANSACTIONS",
                100,
            )?,
            full_scale_min_fresh_traders: parse_nonnegative_u64(
                "S4_FULL_SCALE_MIN_FRESH_TRADERS",
                50,
            )?,
            full_scale_min_fresh_net_buyers: parse_nonnegative_u64(
                "S4_FULL_SCALE_MIN_FRESH_NET_BUYERS",
                25,
            )?,
            full_scale_max_stage_age: Duration::from_secs(parse_u64(
                "S4_FULL_SCALE_MAX_STAGE_AGE_SECONDS",
                120,
            )?),
            probe_hard_stop_loss_pct: parse_f64("S4_PROBE_HARD_STOP_LOSS_PCT", 50.0)?,
            probe_profit_guard_trigger_pct: parse_f64("S4_PROBE_PROFIT_GUARD_TRIGGER_PCT", 20.0)?,
            probe_profit_guard_max_pullback_pct: parse_f64(
                "S4_PROBE_PROFIT_GUARD_MAX_PULLBACK_PCT",
                20.0,
            )?,
            profit_guard_trigger_pct: parse_f64("S4_PROFIT_GUARD_TRIGGER_PCT", 50.0)?,
            profit_guard_max_pullback_pct: parse_f64("S4_PROFIT_GUARD_MAX_PULLBACK_PCT", 20.0)?,
            profit_guard_confirmation: Duration::from_secs(parse_u64(
                "S4_PROFIT_GUARD_CONFIRMATION_SECONDS",
                1,
            )?),
            profit_guard_require_both_flow_signals: parse_bool(
                "S4_PROFIT_GUARD_REQUIRE_BOTH_FLOW_SIGNALS",
                false,
            )?,
            profit_guard_scaleout_fraction: parse_f64("S4_PROFIT_GUARD_SCALEOUT_FRACTION", 0.40)?,
            exit_fast_window: Duration::from_secs(parse_u64("S4_EXIT_FAST_WINDOW_SECONDS", 30)?),
            exit_fast_bucket: Duration::from_secs(parse_u64("S4_EXIT_FAST_BUCKET_SECONDS", 5)?),
            exit_min_sell_share: parse_f64("S4_EXIT_MIN_SELL_SHARE", 0.53)?,
            exit_min_net_sell_usd: parse_f64("S4_EXIT_MIN_NET_SELL_USD", 2_000.0)?,
            exit_min_net_sell_liquidity_ratio: parse_f64(
                "S4_EXIT_MIN_NET_SELL_LIQUIDITY_RATIO",
                0.05,
            )?,
            exit_min_active_buckets: parse_usize_range("S4_EXIT_MIN_ACTIVE_BUCKETS", 2, 1, 20)?,
            exit_negative_confirmation: Duration::from_secs(parse_u64(
                "S4_EXIT_NEGATIVE_CONFIRMATION_SECONDS",
                30,
            )?),
            exit_buy_exhaustion_ratio: parse_f64("S4_EXIT_BUY_EXHAUSTION_RATIO", 0.70)?,
            exit_exhaustion_max_buy_share: parse_f64("S4_EXIT_EXHAUSTION_MAX_BUY_SHARE", 0.50)?,
            exit_exhaustion_confirmation: Duration::from_secs(parse_nonnegative_u64(
                "S4_EXIT_EXHAUSTION_CONFIRMATION_SECONDS",
                90,
            )?),
            heikin_ashi_warmup: Duration::from_secs(parse_u64(
                "S4_HEIKIN_ASHI_WARMUP_SECONDS",
                1_800,
            )?),
            heikin_ashi_reentry_cooldown: Duration::from_secs(parse_u64(
                "S4_HEIKIN_ASHI_REENTRY_COOLDOWN_SECONDS",
                1_200,
            )?),
            heikin_ashi_small_mcap_usd: parse_f64("S4_HA_SMALL_MCAP_USD", 500_000.0)?,
            heikin_ashi_large_mcap_usd: parse_f64("S4_HA_LARGE_MCAP_USD", 2_000_000.0)?,
            heikin_ashi_projected_guard_min_peak_return_pct: parse_f64(
                "S4_HA_PROJECTED_GUARD_MIN_PEAK_RETURN_PCT",
                20.0,
            )?,
            heikin_ashi_projected_guard_drift_pct: parse_f64(
                "S4_HA_PROJECTED_GUARD_DRIFT_PCT",
                7.5,
            )?,
            heikin_ashi_small_min_projected_return_pct: parse_f64(
                "S4_HA_SMALL_MIN_PROJECTED_RETURN_PCT",
                0.0,
            )?,
            heikin_ashi_mid_min_projected_return_pct: parse_f64(
                "S4_HA_MID_MIN_PROJECTED_RETURN_PCT",
                0.0,
            )?,
            heikin_ashi_large_min_projected_return_pct: parse_f64(
                "S4_HA_LARGE_MIN_PROJECTED_RETURN_PCT",
                10.0,
            )?,
            runner_scaleout_trigger_pct: parse_f64("S4_RUNNER_SCALEOUT_TRIGGER_PCT", 0.0)?,
            runner_scaleout_fraction: parse_f64("S4_RUNNER_SCALEOUT_FRACTION", 0.50)?,
            runner_exhaustion_confirmation: Duration::from_secs(parse_u64(
                "S4_RUNNER_EXHAUSTION_CONFIRMATION_SECONDS",
                90,
            )?),
            metric_persist_interval: Duration::from_secs(parse_u64(
                "S4_METRIC_PERSIST_SECONDS",
                5,
            )?),
            max_hold: Duration::from_secs(parse_u64("S4_MAX_HOLD_SECONDS", 10_800)?),
            candidate_timeout: Duration::from_secs(parse_u64("S4_CANDIDATE_TIMEOUT_SECONDS", 300)?),
            rebound_drawdown_trigger_pct: parse_f64("S4_REBOUND_DRAWDOWN_TRIGGER_PCT", 15.0)?,
            rebound_confirmation: Duration::from_secs(parse_u64(
                "S4_REBOUND_CONFIRMATION_SECONDS",
                30,
            )?),
            rebound_min_buy_share: parse_f64("S4_REBOUND_MIN_BUY_SHARE", 0.55)?,
            rebound_min_price_return_pct: parse_f64("S4_REBOUND_MIN_PRICE_RETURN_PCT", 2.0)?,
            radar_retention: Duration::from_secs(parse_u64("S4_RADAR_RETENTION_DAYS", 3)? * 86_400),
            observer_retention: Duration::from_secs(
                parse_u64("S4_OBSERVER_RETENTION_HOURS", 6)? * 3_600,
            ),
            runner_thresholds_pct: parse_f64_list("S4_RUNNER_THRESHOLDS_PCT", "20,30,50,100")?,
        };
        if config.min_entry_mcap_usd > config.max_entry_mcap_usd {
            bail!("S4_MIN_ENTRY_MCAP_USD cannot exceed S4_MAX_ENTRY_MCAP_USD");
        }
        if config.max_candidate_mcap_usd > config.max_entry_mcap_usd {
            bail!("S4_MAX_CANDIDATE_MCAP_USD cannot exceed S4_MAX_ENTRY_MCAP_USD");
        }
        if config.discovery_min_buy_mcap_ratio > 1.0 || config.discovery_turnover_mcap_ratio > 1.0 {
            bail!("Strategy 4 discovery market-cap ratios cannot exceed 1.0");
        }
        if config.discovery_min_buy_share > 1.0
            || config.discovery_turnover_min_buy_share > 1.0
            || config.rebound_min_buy_share > 1.0
            || config.exit_min_sell_share > 1.0
            || config.exit_min_net_sell_liquidity_ratio > 1.0
            || config.exit_buy_exhaustion_ratio > 1.0
            || config.exit_exhaustion_max_buy_share > 1.0
            || config.runner_scaleout_fraction > 1.0
            || config.profit_guard_scaleout_fraction > 1.0
            || config.compound_scale_liquidity_fraction > 1.0
            || config.probe_scale_min_buy_share > 1.0
            || config.scale_stage_min_buy_share > 1.0
        {
            bail!("Strategy 4 exit ratios and shares cannot exceed 1.0");
        }
        if config.hard_stop_loss_pct < 0.0 {
            bail!("S4_HARD_STOP_LOSS_PCT cannot be negative");
        }
        if config.starting_balance_usd <= 0.0 {
            bail!("S4_STARTING_BALANCE_USD must be greater than zero");
        }
        if config.notional_usd > config.starting_balance_usd {
            bail!("S4_NOTIONAL_USD cannot exceed S4_STARTING_BALANCE_USD");
        }
        if !(0.0..=1.0).contains(&config.probe_fraction) {
            bail!("S4_PROBE_FRACTION must be between 0 and 1 inclusive");
        }
        if config.probe_scale_trigger_pct < 0.0 {
            bail!("S4_PROBE_SCALE_TRIGGER_PCT cannot be negative");
        }
        if config.probe_hard_stop_loss_pct > 100.0 {
            bail!("S4_PROBE_HARD_STOP_LOSS_PCT cannot exceed 100");
        }
        if config.probe_profit_guard_trigger_pct < 0.0 {
            bail!("S4_PROBE_PROFIT_GUARD_TRIGGER_PCT cannot be negative");
        }
        if config.probe_profit_guard_max_pullback_pct > 100.0 {
            bail!("S4_PROBE_PROFIT_GUARD_MAX_PULLBACK_PCT cannot exceed 100");
        }
        if config.probe_scale_max_runup_pct < config.probe_scale_trigger_pct {
            bail!("S4_PROBE_SCALE_MAX_RUNUP_PCT cannot be below the scale trigger");
        }
        if config.scale_stage_one_usd <= 0.0
            || config.scale_stage_two_usd < config.scale_stage_one_usd
            || config.scale_stage_three_usd < config.scale_stage_two_usd
        {
            bail!("scale stages must be positive and ordered from stage one to stage three");
        }
        if config.scale_stage_two_min_return_pct < 0.0
            || config.full_scale_min_return_pct < config.scale_stage_two_min_return_pct
        {
            bail!("scale-stage return hurdles must be non-negative and ordered");
        }
        if !(0.0..=100.0).contains(&config.full_scale_rearm_pullback_pct) {
            bail!("S4_FULL_SCALE_REARM_PULLBACK_PCT must be between 0 and 100 inclusive");
        }
        if config.profit_guard_max_pullback_pct > 100.0 {
            bail!("S4_PROFIT_GUARD_MAX_PULLBACK_PCT cannot exceed 100");
        }
        if config.heikin_ashi_small_mcap_usd < 0.0
            || config.heikin_ashi_large_mcap_usd < config.heikin_ashi_small_mcap_usd
        {
            bail!("HA market-cap tiers must be non-negative and ordered");
        }
        if config.heikin_ashi_projected_guard_drift_pct > 100.0 {
            bail!("S4_HA_PROJECTED_GUARD_DRIFT_PCT cannot exceed 100");
        }
        if config.compound_scale_liquidity_fraction <= 0.0 {
            bail!("compound scale liquidity fraction must be greater than zero");
        }
        if config.discovery_turnover_buy_multiple < 1.0 {
            bail!("S4_DISCOVERY_TURNOVER_BUY_MULTIPLE must be at least 1");
        }
        if config.rebound_drawdown_trigger_pct < 0.0 {
            bail!("S4_REBOUND_DRAWDOWN_TRIGGER_PCT cannot be negative");
        }
        Ok(config)
    }
}

pub(crate) fn default_profile() -> EntryProfile {
    EntryProfile {
        id: 1,
        name: "balanced",
        discovery_pulses: 3,
        buy_floor_usd: 5_000.0,
        liquidity_fraction: 0.05,
        buy_cap_usd: 20_000.0,
        min_buy_share: 0.50,
        confirmation_seconds: 45,
        min_active_buckets: 3,
        max_single_batch_share: 0.40,
        min_price_return_pct: 2.0,
    }
}

fn parse_f64_list(name: &str, default: &str) -> Result<Vec<f64>> {
    let value = env::var(name).unwrap_or_else(|_| default.to_owned());
    let mut values = value
        .split(',')
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(|value| {
            value
                .parse::<f64>()
                .with_context(|| format!("invalid {name} value: {value}"))
        })
        .collect::<Result<Vec<_>>>()?;
    values.retain(|value| value.is_finite() && *value > 0.0);
    values.sort_by(f64::total_cmp);
    values.dedup();
    if values.is_empty() {
        bail!("{name} must contain at least one positive number");
    }
    Ok(values)
}

fn parse_u64(name: &str, default: u64) -> Result<u64> {
    let value = env::var(name)
        .ok()
        .map(|value| value.parse::<u64>())
        .transpose()
        .with_context(|| format!("{name} must be a positive integer"))?
        .unwrap_or(default);
    if value == 0 {
        bail!("{name} must be greater than zero");
    }
    Ok(value)
}

fn parse_nonnegative_u64(name: &str, default: u64) -> Result<u64> {
    env::var(name)
        .ok()
        .map(|value| value.parse::<u64>())
        .transpose()
        .with_context(|| format!("{name} must be a non-negative integer"))
        .map(|value| value.unwrap_or(default))
}

fn parse_f64(name: &str, default: f64) -> Result<f64> {
    let value = env::var(name)
        .ok()
        .map(|value| value.parse::<f64>())
        .transpose()
        .with_context(|| format!("{name} must be a number"))?
        .unwrap_or(default);
    if !value.is_finite() || value < 0.0 {
        bail!("{name} must be a finite non-negative number");
    }
    Ok(value)
}

fn parse_bool(name: &str, default: bool) -> Result<bool> {
    let Some(value) = env::var(name).ok() else {
        return Ok(default);
    };
    match value.trim().to_ascii_lowercase().as_str() {
        "1" | "true" | "yes" | "on" => Ok(true),
        "0" | "false" | "no" | "off" => Ok(false),
        _ => bail!("{name} must be true or false"),
    }
}

fn parse_usize_range(name: &str, default: usize, min: usize, max: usize) -> Result<usize> {
    let value = env::var(name)
        .ok()
        .map(|value| value.parse::<usize>())
        .transpose()
        .with_context(|| format!("{name} must be an integer"))?
        .unwrap_or(default);
    if !(min..=max).contains(&value) {
        bail!("{name} must be between {min} and {max}");
    }
    Ok(value)
}
