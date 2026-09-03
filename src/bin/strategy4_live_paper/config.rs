use std::{env, path::PathBuf, time::Duration};

use anyhow::{Context, Result, bail};

#[derive(Clone, Debug)]
pub struct Config {
    pub collection_only: bool,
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
    pub monitor_pumpfun_graduates: bool,
    pub graduate_watch_duration: Duration,
    pub graduate_evaluation_interval: Duration,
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
    /// After the virtual probe confirms, fund two explicit position stages.
    pub compound_portfolio_after_probe: bool,
    /// Maximum fraction of reported pool liquidity that compound exposure may
    /// occupy. Ignored unless compound portfolio scaling is enabled.
    pub compound_scale_liquidity_fraction: f64,
    pub entry_slippage_bps: f64,
    pub exit_slippage_bps: f64,
    pub round_trip_fee_bps: f64,
    pub probe_fraction: f64,
    pub probe_scale_trigger_pct: f64,
    pub probe_scale_confirmation: Duration,
    pub probe_scale_min_age: Duration,
    pub probe_scale_max_runup_pct: f64,
    pub probe_scale_min_buy_share: f64,
    /// Bypass ordinary continuation confirmation when exact rolling flow is
    /// already overwhelming and price is responding to it.
    pub overwhelming_flow_window: Duration,
    pub overwhelming_flow_min_buy_usd: f64,
    pub overwhelming_flow_min_buy_share: f64,
    pub overwhelming_flow_min_price_return_pct: f64,
    /// Ordinary flow must keep producing and retaining displacement for this
    /// long before the virtual probe receives its first funded tranche.
    pub continuation_hold: Duration,
    pub continuation_min_buy_share: f64,
    pub continuation_min_price_return_pct: f64,
    pub continuation_min_high_retention_ratio: f64,
    /// A later tranche requires a fresh post-entry high that survives this
    /// long with renewed positive flow.
    pub scale_breakout_hold: Duration,
    pub scale_breakout_max_pullback_pct: f64,
    pub scale_stage_one_usd: f64,
    pub scale_stage_two_usd: f64,
    pub scale_stage_fresh_window: Duration,
    pub scale_stage_min_buy_share: f64,
    pub scale_stage_min_active_buckets: usize,
    pub scale_stage_min_price_return_pct: f64,
    pub scale_stage_two_min_return_pct: f64,
    /// Refuse another add once the funded position is already this far above
    /// weighted cost. Existing size keeps riding; we do not chase it upward.
    pub scale_stage_max_pre_scale_return_pct: f64,
    pub scale_stage_two_min_buy_transactions: u64,
    pub scale_stage_two_min_traders: u64,
    pub scale_stage_two_min_net_buyers: u64,
    pub probe_hard_stop_loss_pct: f64,
    pub probe_profit_guard_trigger_pct: f64,
    pub probe_profit_guard_max_pullback_pct: f64,
    pub failed_start_probation: Duration,
    pub failed_start_grace: Duration,
    pub failed_start_residence_window: Duration,
    pub failed_start_max_at_or_below_entry: Duration,
    pub failed_start_cushion_pct: f64,
    pub failed_start_max_resets: u8,
    pub cost_basis_require_both_flow_signals: bool,
    pub exit_fast_window: Duration,
    pub exit_fast_bucket: Duration,
    pub exit_min_sell_share: f64,
    pub exit_min_net_sell_usd: f64,
    pub exit_min_net_sell_liquidity_ratio: f64,
    /// A raw-price decline of this size from the trailing fast-window high is
    /// material deterioration. It is confirmation evidence inside the
    /// cost-basis/profit regimes, never an independent exit.
    pub exit_raw_deterioration_drawdown_pct: f64,
    pub exit_buy_exhaustion_ratio: f64,
    pub exit_exhaustion_max_buy_share: f64,
    pub exit_exhaustion_confirmation: Duration,
    pub heikin_ashi_warmup: Duration,
    /// Continue exact-flow monitoring for this long after a funded exit while
    /// looking for a genuinely renewed HA campaign.
    pub heikin_ashi_reentry_watch: Duration,
    pub heikin_ashi_reentry_green_candles: usize,
    /// The exact active-5m-HA red boundary must still leave at least this net
    /// return before the position has enough cushion to use ordinary HA trend
    /// management. Below it, confirmed lower-timeframe deterioration protects
    /// cost basis instead.
    pub heikin_ashi_safe_exit_return_pct: f64,
    /// A red 1m HA body is meaningful when it is at least this fraction of
    /// the median body return of the three latest green 1m HA candles.
    pub heikin_ashi_red_body_vs_green_ratio: f64,
    /// A red HA candle with an upper wick no larger than this multiple of its
    /// body is independently meaningful (classic strong bearish HA shape).
    pub heikin_ashi_red_max_upper_wick_body_ratio: f64,
    /// If waiting for the active 5m HA to turn red would retain less than this
    /// fraction of peak MFE, a confirmed unabsorbed structure break may reduce
    /// the position once by the configured fraction.
    pub profit_shock_min_retention_ratio: f64,
    pub profit_shock_exit_fraction: f64,
    pub metric_persist_interval: Duration,
    pub candidate_timeout: Duration,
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
    pub min_buy_share: f64,
    pub confirmation_seconds: u64,
    pub min_active_buckets: usize,
    pub min_price_return_pct: f64,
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
            collection_only: parse_bool("S4_COLLECTION_ONLY", false)?,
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
            monitor_pumpfun_graduates: parse_bool("S4_MONITOR_PUMPFUN_GRADUATES", true)?,
            graduate_watch_duration: Duration::from_secs(parse_u64(
                "S4_GRADUATE_WATCH_SECONDS",
                24 * 60 * 60,
            )?),
            graduate_evaluation_interval: Duration::from_secs(parse_u64(
                "S4_GRADUATE_EVALUATION_SECONDS",
                120,
            )?),
            entry_profiles: vec![EntryProfile {
                discovery_pulses: parse_u64("S4_DISCOVERY_PULSES", 3)?
                    .try_into()
                    .context("S4_DISCOVERY_PULSES is too large")?,
                ..default_profile()
            }],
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
            compound_scale_liquidity_fraction: parse_f64(
                "S4_COMPOUND_SCALE_LIQUIDITY_FRACTION",
                1.0,
            )?,
            entry_slippage_bps: parse_f64("S4_ENTRY_SLIPPAGE_BPS", 50.0)?,
            exit_slippage_bps: parse_f64("S4_EXIT_SLIPPAGE_BPS", 50.0)?,
            round_trip_fee_bps: parse_f64("S4_ROUND_TRIP_FEE_BPS", 30.0)?,
            // Zero keeps the initial qualified observation as a virtual probe.
            // Capital is first committed when that probe earns stage one.
            probe_fraction: parse_f64("S4_PROBE_FRACTION", 0.0)?,
            probe_scale_trigger_pct: parse_f64("S4_PROBE_SCALE_TRIGGER_PCT", 10.0)?,
            probe_scale_confirmation: Duration::from_secs(parse_nonnegative_u64(
                "S4_PROBE_SCALE_CONFIRMATION_SECONDS",
                0,
            )?),
            probe_scale_min_age: Duration::from_secs(parse_u64(
                "S4_PROBE_SCALE_MIN_AGE_SECONDS",
                30,
            )?),
            probe_scale_max_runup_pct: parse_f64("S4_PROBE_SCALE_MAX_RUNUP_PCT", 40.0)?,
            probe_scale_min_buy_share: parse_f64("S4_PROBE_SCALE_MIN_BUY_SHARE", 0.515)?,
            overwhelming_flow_window: Duration::from_secs(parse_u64(
                "S4_OVERWHELMING_FLOW_WINDOW_SECONDS",
                30,
            )?),
            overwhelming_flow_min_buy_usd: parse_f64("S4_OVERWHELMING_FLOW_MIN_BUY_USD", 10_000.0)?,
            overwhelming_flow_min_buy_share: parse_f64("S4_OVERWHELMING_FLOW_MIN_BUY_SHARE", 0.60)?,
            overwhelming_flow_min_price_return_pct: parse_f64(
                "S4_OVERWHELMING_FLOW_MIN_PRICE_RETURN_PCT",
                20.0,
            )?,
            continuation_hold: Duration::from_secs(parse_u64("S4_CONTINUATION_HOLD_SECONDS", 15)?),
            continuation_min_buy_share: parse_f64("S4_CONTINUATION_MIN_BUY_SHARE", 0.50)?,
            continuation_min_price_return_pct: parse_f64(
                "S4_CONTINUATION_MIN_PRICE_RETURN_PCT",
                3.0,
            )?,
            continuation_min_high_retention_ratio: parse_f64(
                "S4_CONTINUATION_MIN_HIGH_RETENTION_RATIO",
                0.60,
            )?,
            scale_breakout_hold: Duration::from_secs(parse_u64(
                "S4_SCALE_BREAKOUT_HOLD_SECONDS",
                15,
            )?),
            scale_breakout_max_pullback_pct: parse_f64("S4_SCALE_BREAKOUT_MAX_PULLBACK_PCT", 2.0)?,
            scale_stage_one_usd: parse_f64("S4_SCALE_STAGE_ONE_USD", 150.0)?,
            scale_stage_two_usd: parse_f64("S4_SCALE_STAGE_TWO_USD", 300.0)?,
            scale_stage_fresh_window: Duration::from_secs(parse_u64(
                "S4_SCALE_STAGE_FRESH_WINDOW_SECONDS",
                30,
            )?),
            scale_stage_min_buy_share: parse_f64("S4_SCALE_STAGE_MIN_BUY_SHARE", 0.55)?,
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
            scale_stage_max_pre_scale_return_pct: parse_f64(
                "S4_SCALE_STAGE_MAX_PRE_SCALE_RETURN_PCT",
                30.0,
            )?,
            scale_stage_two_min_buy_transactions: parse_nonnegative_u64(
                "S4_SCALE_STAGE_TWO_MIN_BUY_TRANSACTIONS",
                25,
            )?,
            scale_stage_two_min_traders: parse_nonnegative_u64(
                "S4_SCALE_STAGE_TWO_MIN_TRADERS",
                25,
            )?,
            scale_stage_two_min_net_buyers: parse_nonnegative_u64(
                "S4_SCALE_STAGE_TWO_MIN_NET_BUYERS",
                13,
            )?,
            probe_hard_stop_loss_pct: parse_f64("S4_PROBE_HARD_STOP_LOSS_PCT", 50.0)?,
            probe_profit_guard_trigger_pct: parse_f64("S4_PROBE_PROFIT_GUARD_TRIGGER_PCT", 20.0)?,
            probe_profit_guard_max_pullback_pct: parse_f64(
                "S4_PROBE_PROFIT_GUARD_MAX_PULLBACK_PCT",
                20.0,
            )?,
            failed_start_probation: Duration::from_secs(parse_u64(
                "S4_FAILED_START_PROBATION_SECONDS",
                90,
            )?),
            failed_start_grace: Duration::from_secs(parse_u64(
                "S4_FAILED_START_GRACE_SECONDS",
                30,
            )?),
            failed_start_residence_window: Duration::from_secs(parse_u64(
                "S4_FAILED_START_RESIDENCE_WINDOW_SECONDS",
                30,
            )?),
            failed_start_max_at_or_below_entry: Duration::from_secs(parse_u64(
                "S4_FAILED_START_MAX_AT_OR_BELOW_ENTRY_SECONDS",
                20,
            )?),
            failed_start_cushion_pct: parse_f64("S4_FAILED_START_CUSHION_PCT", 10.0)?,
            failed_start_max_resets: parse_u64("S4_FAILED_START_MAX_RESETS", 2)?
                .try_into()
                .map_err(|_| anyhow::anyhow!("S4_FAILED_START_MAX_RESETS cannot exceed 255"))?,
            cost_basis_require_both_flow_signals: parse_bool(
                "S4_COST_BASIS_REQUIRE_BOTH_FLOW_SIGNALS",
                false,
            )?,
            exit_fast_window: Duration::from_secs(parse_u64("S4_EXIT_FAST_WINDOW_SECONDS", 30)?),
            exit_fast_bucket: Duration::from_secs(parse_u64("S4_EXIT_FAST_BUCKET_SECONDS", 5)?),
            exit_min_sell_share: parse_f64("S4_EXIT_MIN_SELL_SHARE", 0.53)?,
            exit_min_net_sell_usd: parse_f64("S4_EXIT_MIN_NET_SELL_USD", 2_000.0)?,
            exit_min_net_sell_liquidity_ratio: parse_f64(
                "S4_EXIT_MIN_NET_SELL_LIQUIDITY_RATIO",
                0.05,
            )?,
            exit_raw_deterioration_drawdown_pct: parse_f64(
                "S4_EXIT_RAW_DETERIORATION_DRAWDOWN_PCT",
                25.0,
            )?,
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
            heikin_ashi_reentry_watch: Duration::from_secs(parse_u64(
                "S4_HEIKIN_ASHI_REENTRY_WATCH_SECONDS",
                1_500,
            )?),
            heikin_ashi_reentry_green_candles: parse_usize_range(
                "S4_HEIKIN_ASHI_REENTRY_GREEN_CANDLES",
                1,
                1,
                10,
            )?,
            heikin_ashi_safe_exit_return_pct: parse_f64("S4_HA_SAFE_EXIT_RETURN_PCT", 10.0)?,
            heikin_ashi_red_body_vs_green_ratio: parse_f64("S4_HA_RED_BODY_VS_GREEN_RATIO", 0.75)?,
            heikin_ashi_red_max_upper_wick_body_ratio: parse_f64(
                "S4_HA_RED_MAX_UPPER_WICK_BODY_RATIO",
                0.25,
            )?,
            profit_shock_min_retention_ratio: parse_f64(
                "S4_PROFIT_SHOCK_MIN_RETENTION_RATIO",
                0.50,
            )?,
            profit_shock_exit_fraction: parse_f64("S4_PROFIT_SHOCK_EXIT_FRACTION", 0.50)?,
            metric_persist_interval: Duration::from_secs(parse_u64(
                "S4_METRIC_PERSIST_SECONDS",
                5,
            )?),
            candidate_timeout: Duration::from_secs(parse_u64("S4_CANDIDATE_TIMEOUT_SECONDS", 300)?),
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
            || config.exit_min_sell_share > 1.0
            || config.exit_min_net_sell_liquidity_ratio > 1.0
            || config.exit_buy_exhaustion_ratio > 1.0
            || config.exit_exhaustion_max_buy_share > 1.0
            || config.compound_scale_liquidity_fraction > 1.0
            || config.probe_scale_min_buy_share > 1.0
            || config.overwhelming_flow_min_buy_share > 1.0
            || config.continuation_min_buy_share > 1.0
            || config.continuation_min_high_retention_ratio > 1.0
            || config.scale_stage_min_buy_share > 1.0
        {
            bail!("Strategy 4 exit ratios and shares cannot exceed 1.0");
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
        if config.overwhelming_flow_min_buy_usd <= 0.0
            || config.overwhelming_flow_min_price_return_pct <= 0.0
            || config.continuation_min_price_return_pct <= 0.0
        {
            bail!("overwhelming-flow thresholds must be greater than zero");
        }
        if config.continuation_min_high_retention_ratio <= 0.0 {
            bail!("S4_CONTINUATION_MIN_HIGH_RETENTION_RATIO must be greater than zero");
        }
        if !(0.0..=100.0).contains(&config.scale_breakout_max_pullback_pct) {
            bail!("S4_SCALE_BREAKOUT_MAX_PULLBACK_PCT must be between 0 and 100");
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
        if config.failed_start_probation < config.failed_start_grace
            || config.failed_start_residence_window > config.failed_start_probation
            || config.failed_start_max_at_or_below_entry > config.failed_start_residence_window
            || config.failed_start_cushion_pct <= 0.0
        {
            bail!("invalid Strategy 4 failed-start configuration");
        }
        if config.probe_scale_max_runup_pct < config.probe_scale_trigger_pct {
            bail!("S4_PROBE_SCALE_MAX_RUNUP_PCT cannot be below the scale trigger");
        }
        if config.scale_stage_one_usd <= 0.0
            || config.scale_stage_two_usd < config.scale_stage_one_usd
        {
            bail!("scale stages must be positive and ordered");
        }
        if config.scale_stage_two_min_return_pct < 0.0 {
            bail!("scale-stage return hurdle must be non-negative");
        }
        if config.scale_stage_max_pre_scale_return_pct < config.scale_stage_two_min_return_pct {
            bail!("scale-stage maximum return must not be below the stage-two minimum");
        }
        if !(0.0..=1.0).contains(&config.profit_shock_min_retention_ratio)
            || !(0.0..1.0).contains(&config.profit_shock_exit_fraction)
        {
            bail!("invalid Strategy 4 profit-shock configuration");
        }
        if !(0.0..=100.0).contains(&config.exit_raw_deterioration_drawdown_pct)
            || config.exit_raw_deterioration_drawdown_pct == 0.0
        {
            anyhow::bail!("S4_EXIT_RAW_DETERIORATION_DRAWDOWN_PCT must be in (0, 100]");
        }
        if config.heikin_ashi_reentry_watch.as_secs()
            < config.heikin_ashi_reentry_green_candles as u64 * 300
        {
            bail!(
                "S4_HEIKIN_ASHI_REENTRY_WATCH_SECONDS is too short for the required completed 5m HA candles"
            );
        }
        if config.compound_scale_liquidity_fraction <= 0.0 {
            bail!("compound scale liquidity fraction must be greater than zero");
        }
        if config.discovery_turnover_buy_multiple < 1.0 {
            bail!("S4_DISCOVERY_TURNOVER_BUY_MULTIPLE must be at least 1");
        }
        Ok(config)
    }
}

#[cfg(test)]
impl Config {
    /// Production-shaped defaults for deterministic engine tests.
    ///
    /// This deliberately avoids environment variables: test behavior must not
    /// change because a developer happens to have a different `.env` loaded.
    /// Keep this aligned with `from_env` defaults; adding a `Config` field makes
    /// this constructor fail to compile until the test fixture is updated.
    pub(crate) fn test_defaults() -> Self {
        Self {
            collection_only: false,
            api_base: "https://example.invalid/tokens/v2".into(),
            api_key: None,
            helius_wss_url: "wss://example.invalid".into(),
            helius_rpc_url: "https://example.invalid".into(),
            dexscreener_api_base: "https://example.invalid".into(),
            max_candidate_pools: 1,
            max_exact_candidates: 8,
            max_helius_credits: 100_000.0,
            database_path: PathBuf::from(":memory:"),
            report_dir: PathBuf::from("./target/strategy4-test-report"),
            poll_interval: Duration::from_secs(30),
            observer_interval: Duration::from_secs(60),
            request_spacing: Duration::from_millis(1_100),
            radar_limit: 100,
            observer_batch_size: 100,
            monitor_pumpfun_graduates: true,
            graduate_watch_duration: Duration::from_secs(24 * 60 * 60),
            graduate_evaluation_interval: Duration::from_secs(120),
            entry_profiles: vec![default_profile()],
            discovery_min_buy_share: 0.55,
            discovery_turnover_min_buy_share: 0.50,
            discovery_turnover_buy_multiple: 2.0,
            discovery_turnover_mcap_ratio: 0.015,
            discovery_turnover_min_price_change_pct: 10.0,
            discovery_turnover_max_rank: 10,
            discovery_min_buy_delta_usd: 250.0,
            discovery_min_buy_mcap_ratio: 0.005,
            max_candidate_mcap_usd: 10_000_000.0,
            flow_window: Duration::from_secs(300),
            flow_bucket: Duration::from_secs(15),
            min_entry_mcap_usd: 150_000.0,
            max_entry_mcap_usd: 10_000_000.0,
            min_liquidity_usd: 0.0,
            starting_balance_usd: 500.0,
            notional_usd: 100.0,
            // The current paper strategy uses explicit $150 -> $300 stages.
            compound_portfolio_after_probe: true,
            compound_scale_liquidity_fraction: 1.0,
            entry_slippage_bps: 50.0,
            exit_slippage_bps: 50.0,
            round_trip_fee_bps: 30.0,
            probe_fraction: 0.0,
            probe_scale_trigger_pct: 10.0,
            probe_scale_confirmation: Duration::ZERO,
            probe_scale_min_age: Duration::from_secs(30),
            probe_scale_max_runup_pct: 40.0,
            probe_scale_min_buy_share: 0.515,
            overwhelming_flow_window: Duration::from_secs(30),
            overwhelming_flow_min_buy_usd: 10_000.0,
            overwhelming_flow_min_buy_share: 0.60,
            overwhelming_flow_min_price_return_pct: 20.0,
            continuation_hold: Duration::from_secs(15),
            continuation_min_buy_share: 0.50,
            continuation_min_price_return_pct: 3.0,
            continuation_min_high_retention_ratio: 0.60,
            scale_breakout_hold: Duration::from_secs(15),
            scale_breakout_max_pullback_pct: 2.0,
            scale_stage_one_usd: 150.0,
            scale_stage_two_usd: 300.0,
            scale_stage_fresh_window: Duration::from_secs(30),
            scale_stage_min_buy_share: 0.55,
            scale_stage_min_active_buckets: 2,
            scale_stage_min_price_return_pct: 2.0,
            scale_stage_two_min_return_pct: 10.0,
            scale_stage_max_pre_scale_return_pct: 30.0,
            scale_stage_two_min_buy_transactions: 25,
            scale_stage_two_min_traders: 25,
            scale_stage_two_min_net_buyers: 13,
            probe_hard_stop_loss_pct: 50.0,
            probe_profit_guard_trigger_pct: 20.0,
            probe_profit_guard_max_pullback_pct: 20.0,
            failed_start_probation: Duration::from_secs(90),
            failed_start_grace: Duration::from_secs(30),
            failed_start_residence_window: Duration::from_secs(30),
            failed_start_max_at_or_below_entry: Duration::from_secs(20),
            failed_start_cushion_pct: 10.0,
            failed_start_max_resets: 2,
            cost_basis_require_both_flow_signals: false,
            exit_fast_window: Duration::from_secs(30),
            exit_fast_bucket: Duration::from_secs(5),
            exit_min_sell_share: 0.53,
            exit_min_net_sell_usd: 2_000.0,
            exit_min_net_sell_liquidity_ratio: 0.05,
            exit_raw_deterioration_drawdown_pct: 25.0,
            exit_buy_exhaustion_ratio: 0.70,
            exit_exhaustion_max_buy_share: 0.50,
            exit_exhaustion_confirmation: Duration::from_secs(90),
            heikin_ashi_warmup: Duration::from_secs(1_800),
            heikin_ashi_reentry_watch: Duration::from_secs(1_500),
            heikin_ashi_reentry_green_candles: 1,
            heikin_ashi_safe_exit_return_pct: 10.0,
            heikin_ashi_red_body_vs_green_ratio: 0.75,
            heikin_ashi_red_max_upper_wick_body_ratio: 0.25,
            profit_shock_min_retention_ratio: 0.50,
            profit_shock_exit_fraction: 0.50,
            metric_persist_interval: Duration::from_secs(5),
            candidate_timeout: Duration::from_secs(300),
            radar_retention: Duration::from_secs(3 * 86_400),
            observer_retention: Duration::from_secs(6 * 3_600),
            runner_thresholds_pct: vec![20.0, 30.0, 50.0, 100.0],
        }
    }
}

pub(crate) fn default_profile() -> EntryProfile {
    EntryProfile {
        id: 1,
        name: "balanced",
        discovery_pulses: 3,
        buy_floor_usd: 10_000.0,
        min_buy_share: 0.50,
        confirmation_seconds: 45,
        min_active_buckets: 3,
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
