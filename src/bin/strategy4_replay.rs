#![allow(dead_code)]

#[path = "strategy4_live_paper/config.rs"]
mod config;
#[path = "strategy4_live_paper/engine.rs"]
mod engine;
#[path = "strategy4_live_paper/graduations.rs"]
mod graduations;
#[path = "strategy4_live_paper/helius.rs"]
mod helius;
#[path = "strategy4_live_paper/model.rs"]
mod model;
#[path = "strategy4_live_paper/storage.rs"]
mod storage;

use std::{
    collections::{HashMap, HashSet, VecDeque},
    env, fs,
    io::Cursor,
    path::PathBuf,
    time::Duration,
};

use anyhow::{Context, Result, bail};
use chrono::{DateTime, FixedOffset, NaiveDateTime, TimeZone, Utc};
use config::Config;
use engine::Engine;
use helius::{ExactFlowEvent, FlowUpdate};
use model::TokenSnapshot;
use reqwest::Client;
use rusqlite::params;
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Value, json};
use storage::Storage;
use tokio::time::sleep;

const WSOL_MINT: &str = "So11111111111111111111111111111111111111112";
const USDC_MINT: &str = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v";
const SIMPLE_TIME_FORMAT: &str = "%Y-%m-%d %H:%M:%S";

#[derive(Debug)]
struct Args {
    mint: String,
    start: DateTime<Utc>,
    end: DateTime<Utc>,
    warmup_start: DateTime<Utc>,
    pool: Option<String>,
    sol_usd: Option<f64>,
    database: PathBuf,
    forced_entry: Option<ForcedEntry>,
}

#[derive(Clone, Debug)]
struct ForcedEntry {
    at: DateTime<Utc>,
    price: f64,
    notional_usd: f64,
}

#[derive(Clone, Copy, Debug)]
struct ReplayMethod {
    name: &'static str,
    entry_confirmation_seconds: u64,
    min_entry_mcap_usd: f64,
    probe_fraction: f64,
    virtual_rearm_delay_seconds: u64,
    exhaustion_confirmation_seconds: u64,
}

const REPLAY_METHOD: ReplayMethod = ReplayMethod {
    name: "current_live_strategy",
    entry_confirmation_seconds: 45,
    min_entry_mcap_usd: 150_000.0,
    probe_fraction: 0.0,
    virtual_rearm_delay_seconds: 120,
    exhaustion_confirmation_seconds: 90,
};

#[derive(Clone, Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct TokenMetadata {
    id: String,
    name: Option<String>,
    symbol: Option<String>,
    total_supply: Option<f64>,
    circ_supply: Option<f64>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DexPair {
    chain_id: String,
    dex_id: String,
    pair_address: String,
    base_token: DexToken,
    quote_token: DexToken,
    labels: Option<Vec<String>>,
    liquidity: Option<DexLiquidity>,
    volume: Option<DexVolume>,
}

#[derive(Clone, Debug, Deserialize)]
struct DexToken {
    address: String,
}

#[derive(Clone, Debug, Deserialize)]
struct DexLiquidity {
    usd: Option<f64>,
}

#[derive(Clone, Debug, Deserialize)]
struct DexVolume {
    m5: Option<f64>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
struct SolPricePoint {
    unix_seconds: i64,
    price_usd: f64,
}

#[derive(Debug, Serialize, Deserialize)]
struct ReplayCache {
    mint: String,
    pool: String,
    start: String,
    end: String,
    estimated_helius_credits: u64,
    sol_prices: Vec<SolPricePoint>,
    transactions: Vec<Value>,
}

#[derive(Clone, Debug)]
struct DecodedReplay {
    initial_price_usd: f64,
    initial_liquidity_usd: f64,
    events: Vec<ExactFlowEvent>,
}

#[derive(Debug)]
struct ReplayPool {
    address: String,
    dex: String,
    label: Option<String>,
}

#[tokio::main]
async fn main() -> Result<()> {
    rustls::crypto::ring::default_provider()
        .install_default()
        .map_err(|_| anyhow::anyhow!("failed to install the rustls crypto provider"))?;
    dotenvy::dotenv().ok();
    let mut args = parse_args()?;
    let mut base_config = Config::from_env().context("invalid Strategy 4 configuration")?;
    base_config.database_path = args.database.clone();
    args.warmup_start = args.start
        - chrono::Duration::from_std(base_config.heikin_ashi_warmup)
            .unwrap_or(chrono::Duration::zero());
    let http = Client::builder()
        .timeout(Duration::from_secs(45))
        .user_agent("kill-trenches-strategy4-replay/0.1")
        .build()?;

    let metadata = fetch_token_metadata(&http, &base_config.api_base, &args.mint).await?;
    let pool = resolve_supported_pool(
        &http,
        &base_config.dexscreener_api_base,
        &args.mint,
        args.pool.as_deref(),
    )
    .await?;
    let raydium = if pool.dex.eq_ignore_ascii_case("raydium") {
        let data =
            helius::fetch_account_bytes(&http, &base_config.helius_rpc_url, &pool.address).await?;
        Some(helius::decode_raydium_pool(
            &data,
            pool.label.as_deref(),
            &args.mint,
        )?)
    } else {
        None
    };
    let exact_cache_path = replay_cache_path(&args, &pool.address);
    let cache_path = reusable_replay_cache_path(&args, &pool.address)
        .unwrap_or_else(|| exact_cache_path.clone());
    let (cache, cache_hit) = if cache_path.exists() {
        (read_cache(&cache_path)?, true)
    } else {
        let sol_prices = match args.sol_usd {
            Some(price) => vec![SolPricePoint {
                unix_seconds: args.warmup_start.timestamp(),
                price_usd: price,
            }],
            None => fetch_sol_prices(&http, args.warmup_start, args.end).await?,
        };
        let (transactions, estimated_helius_credits) = fetch_transactions(
            &http,
            &base_config.helius_rpc_url,
            &pool.address,
            &args.mint,
            args.warmup_start,
            args.end,
        )
        .await?;
        let cache = ReplayCache {
            mint: args.mint.clone(),
            pool: pool.address.clone(),
            start: args.warmup_start.to_rfc3339(),
            end: args.end.to_rfc3339(),
            estimated_helius_credits,
            sol_prices,
            transactions,
        };
        write_cache(&exact_cache_path, &cache)?;
        (cache, false)
    };

    let decoded = decode_transactions(&cache, &args.mint, &pool, raydium.as_ref())?;
    let visible_decoded = visible_decoded_replay(&decoded, args.start, args.end)?;
    if visible_decoded.events.is_empty() {
        bail!("no supported pool swaps found in the requested window");
    }
    let supply = metadata
        .circ_supply
        .or(metadata.total_supply)
        .filter(|value| *value > 0.0)
        .context("Jupiter did not return a usable circulating or total supply")?;
    let initial_mcap = visible_decoded.initial_price_usd * supply;
    let token = TokenSnapshot {
        id: metadata.id.clone(),
        name: metadata.name.clone(),
        symbol: metadata.symbol.clone(),
        usd_price: Some(visible_decoded.initial_price_usd),
        mcap: Some(initial_mcap),
        fdv: Some(visible_decoded.initial_price_usd * metadata.total_supply.unwrap_or(supply)),
        liquidity: Some(visible_decoded.initial_liquidity_usd),
        organic_score: None,
        audit: None,
        stats5m: None,
        stats1h: None,
        stats24h: None,
        discovery_source: "jupiter".into(),
    };

    println!("Strategy 4 candidate replay");
    println!("mint: {}", args.mint);
    println!("pool: {}", pool.address);
    println!(
        "window: {} -> {}",
        format_edt(args.start),
        format_edt(args.end)
    );
    println!(
        "cache: {}",
        if cache_hit {
            "hit (0 new Helius credits)"
        } else {
            "created"
        }
    );
    println!("fetched_transactions: {}", cache.transactions.len());
    println!("decoded_pool_swaps: {}", visible_decoded.events.len());
    println!(
        "warmup_swaps: {}",
        decoded
            .events
            .len()
            .saturating_sub(visible_decoded.events.len())
    );
    println!(
        "estimated_helius_credits: {}",
        if cache_hit {
            0
        } else {
            cache.estimated_helius_credits
        }
    );

    run_replay_method(
        &args,
        &pool,
        &decoded,
        &visible_decoded,
        &token,
        supply,
        &base_config,
        REPLAY_METHOD,
    )?;
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn run_replay_method(
    args: &Args,
    pool: &ReplayPool,
    decoded: &DecodedReplay,
    visible_decoded: &DecodedReplay,
    token: &TokenSnapshot,
    supply: f64,
    base_config: &Config,
    method: ReplayMethod,
) -> Result<()> {
    let mut config = base_config.clone();
    for profile in &mut config.entry_profiles {
        profile.confirmation_seconds = method.entry_confirmation_seconds;
    }
    config.min_entry_mcap_usd = method.min_entry_mcap_usd;
    // Historical replays intentionally allow high-cap exceptions so we can
    // measure whether relative flow would have justified a trade. Live keeps
    // its protective market-cap ceiling.
    config.max_entry_mcap_usd = f64::MAX;
    config.max_candidate_mcap_usd = f64::MAX;
    config.probe_fraction = method.probe_fraction;
    config.compound_portfolio_after_probe = true;
    config.compound_scale_liquidity_fraction = 1.0;
    config.probe_scale_trigger_pct = 15.0;
    // Keep the live configuration value so internal corpus sweeps exercise
    // the same throttle timing that a live paper run would use.
    config.exit_exhaustion_confirmation =
        Duration::from_secs(method.exhaustion_confirmation_seconds);
    let config_description = format!(
        "strategy4_replay method={} mint={} pool={} start={} end={} entry_confirmation_seconds={} min_entry_mcap_usd={} max_entry_mcap_usd=unbounded probe_fraction={} compound_portfolio_after_probe=true compound_scale_liquidity_fraction={} probe_scale_trigger_pct={} probe_scale_confirmation_seconds={} virtual_rearm_delay_seconds={} reentry_watch_seconds={} reentry_green_5m_candles={} exhaustion_confirmation_seconds={} config={config:#?}",
        method.name,
        args.mint,
        pool.address,
        format_edt(args.start),
        format_edt(args.end),
        method.entry_confirmation_seconds,
        method.min_entry_mcap_usd,
        method.probe_fraction,
        config.compound_scale_liquidity_fraction,
        config.probe_scale_trigger_pct,
        config.probe_scale_confirmation.as_secs(),
        method.virtual_rearm_delay_seconds,
        config.heikin_ashi_reentry_watch.as_secs(),
        config.heikin_ashi_reentry_green_candles,
        method.exhaustion_confirmation_seconds,
    );
    let storage = Storage::open(
        &config.database_path,
        &config_description,
        config.starting_balance_usd,
    )?;
    let run_id = storage.run_id;
    let mut engine = Engine::new(config.clone());
    for event in decoded
        .events
        .iter()
        .filter(|event| event.observed_at < args.start)
        .cloned()
    {
        engine.ingest_flow_updates_at(event.observed_at, [FlowUpdate::Event(event)], &storage)?;
    }
    engine.ingest_flow_updates_at(
        args.start,
        [FlowUpdate::Ready {
            mint: args.mint.clone(),
            pools: vec![format!("{}:{}", pool.dex, pool.address)],
        }],
        &storage,
    )?;
    if args.forced_entry.is_none() {
        engine.inject_candidate(args.start, token.clone(), &storage)?;
    }

    let mut was_active = true;
    let mut virtual_dormant_since = None;
    let mut virtual_rearms = 0_usize;
    let mut activation_events = VecDeque::new();
    let visible_events = decoded
        .events
        .iter()
        .filter(|event| event.observed_at >= args.start && event.observed_at < args.end)
        .collect::<Vec<_>>();
    let mut event_index = 0_usize;
    let mut forced_entry_pending = args.forced_entry.clone();
    while event_index < visible_events.len() {
        let observed_at = visible_events[event_index].observed_at;
        if let Some(forced) = forced_entry_pending.as_ref()
            && forced.at <= observed_at
        {
            let mark_price = forced.price / (1.0 + config.entry_slippage_bps / 10_000.0);
            engine.inject_funded_position(
                forced.at,
                snapshot_at_price(token, mark_price),
                forced.price,
                forced.notional_usd,
                &storage,
            )?;
            forced_entry_pending = None;
            was_active = true;
        }
        let mut event_price = visible_events[event_index].price_usd;
        let mut updates = Vec::new();
        while event_index < visible_events.len()
            && visible_events[event_index].observed_at == observed_at
        {
            let event = visible_events[event_index].clone();
            event_price = event.price_usd;
            activation_events.push_back(event.clone());
            updates.push(FlowUpdate::Event(event));
            event_index += 1;
        }
        let activation_cutoff = observed_at - chrono::Duration::seconds(120);
        while activation_events
            .front()
            .is_some_and(|event| event.observed_at < activation_cutoff)
        {
            activation_events.pop_front();
        }
        // Historical block timestamps are second-granular. Processing every
        // swap individually repeats the same rolling-window scans many times
        // without adding temporal information, making dense replays nearly
        // quadratic. Ingest the complete second, then evaluate once.
        engine.ingest_flow_updates_at(observed_at, updates, &storage)?;
        let mut active = engine.has_active_workers();
        if was_active && !active {
            let funded_exit = storage
                .latest_closed_trade(&args.mint)?
                .is_some_and(|trade| trade.notional_usd > f64::EPSILON);
            virtual_dormant_since = if funded_exit { None } else { Some(observed_at) };
        }
        let virtual_rearm_ready = virtual_dormant_since.is_some_and(|started_at| {
            observed_at.signed_duration_since(started_at).num_seconds()
                >= method.virtual_rearm_delay_seconds as i64
        });
        if args.forced_entry.is_none()
            && !active
            && virtual_rearm_ready
            && replay_activation_qualifies(&activation_events, &config)
        {
            engine.inject_candidate(
                observed_at,
                snapshot_at_price(&token, event_price),
                &storage,
            )?;
            virtual_rearms += 1;
            virtual_dormant_since = None;
            active = true;
        }
        was_active = active;
    }
    engine.process_maintenance(args.end, &storage)?;
    let funded_reentries = engine.reentry_qualifications();
    storage.finish("replayed")?;

    print_report(
        &storage,
        run_id,
        visible_decoded,
        supply,
        virtual_rearms,
        funded_reentries,
        config.heikin_ashi_reentry_green_candles,
        method,
    )?;
    Ok(())
}

fn replay_activation_qualifies(events: &VecDeque<ExactFlowEvent>, config: &Config) -> bool {
    let Some(first) = events.front() else {
        return false;
    };
    let Some(last) = events.back() else {
        return false;
    };
    if last
        .observed_at
        .signed_duration_since(first.observed_at)
        .num_seconds()
        < 45
    {
        return false;
    }
    let buy_usd = events
        .iter()
        .filter(|event| event.buy)
        .map(|event| event.notional_usd)
        .sum::<f64>();
    let sell_usd = events
        .iter()
        .filter(|event| !event.buy)
        .map(|event| event.notional_usd)
        .sum::<f64>();
    let total = buy_usd + sell_usd;
    let buy_share = if total > 0.0 { buy_usd / total } else { 0.0 };
    let mut active_buy_buckets = HashSet::new();
    for event in events.iter().filter(|event| event.buy) {
        let age = last
            .observed_at
            .signed_duration_since(event.observed_at)
            .num_seconds()
            .max(0) as u64;
        active_buy_buckets.insert(age / config.flow_bucket.as_secs().max(1));
    }
    let price_return_pct = if first.price_usd > 0.0 {
        (last.price_usd / first.price_usd - 1.0) * 100.0
    } else {
        0.0
    };
    let profile = &config.entry_profiles[0];
    let normal_directional_flow = buy_share >= config.discovery_min_buy_share;
    let overwhelming_turnover = buy_share >= config.discovery_turnover_min_buy_share
        && buy_usd >= profile.buy_floor_usd * config.discovery_turnover_buy_multiple
        && price_return_pct >= config.discovery_turnover_min_price_change_pct;
    buy_usd >= profile.buy_floor_usd
        && (normal_directional_flow || overwhelming_turnover)
        && active_buy_buckets.len() >= profile.min_active_buckets
        && price_return_pct >= profile.min_price_return_pct
}

fn parse_args() -> Result<Args> {
    let values = env::args().skip(1).collect::<Vec<_>>();
    if values.len() < 3 || values[0] == "--help" || values[0] == "-h" {
        bail!(
            "usage: strategy4_replay MINT \"YYYY-MM-DD HH:MM:SS\" \"YYYY-MM-DD HH:MM:SS\" [--pool ADDRESS] [--sol-usd PRICE] [--database PATH] [--forced-entry-at \"YYYY-MM-DD HH:MM:SS\" --forced-entry-price PRICE --forced-entry-notional USD]"
        );
    }
    let mint = values[0].clone();
    let start = parse_time(&values[1])?;
    let end = parse_time(&values[2])?;
    if end <= start {
        bail!("end time must be after start time");
    }
    let mut pool = None;
    let mut sol_usd = None;
    let mut database = PathBuf::from("./data/strategy4_replay.sqlite");
    let mut forced_entry_at = None;
    let mut forced_entry_price = None;
    let mut forced_entry_notional = None;
    let mut index = 3;
    while index < values.len() {
        let option = &values[index];
        let value = values
            .get(index + 1)
            .with_context(|| format!("missing value for {option}"))?;
        match option.as_str() {
            "--pool" => pool = Some(value.clone()),
            "--sol-usd" => {
                let price = value.parse::<f64>().context("invalid --sol-usd")?;
                if !price.is_finite() || price <= 0.0 {
                    bail!("--sol-usd must be positive");
                }
                sol_usd = Some(price);
            }
            "--database" => database = PathBuf::from(value),
            "--forced-entry-at" => forced_entry_at = Some(parse_time(value)?),
            "--forced-entry-price" => {
                forced_entry_price = Some(
                    value
                        .parse::<f64>()
                        .context("invalid --forced-entry-price")?,
                )
            }
            "--forced-entry-notional" => {
                forced_entry_notional = Some(
                    value
                        .parse::<f64>()
                        .context("invalid --forced-entry-notional")?,
                )
            }
            _ => bail!("unknown option: {option}"),
        }
        index += 2;
    }
    let forced_entry = match (forced_entry_at, forced_entry_price, forced_entry_notional) {
        (None, None, None) => None,
        (Some(at), Some(price), Some(notional_usd))
            if at >= start && at < end && price > 0.0 && notional_usd > 0.0 =>
        {
            Some(ForcedEntry {
                at,
                price,
                notional_usd,
            })
        }
        (Some(_), Some(_), Some(_)) => {
            bail!("forced entry must be inside the replay window with positive price and notional")
        }
        _ => bail!(
            "--forced-entry-at, --forced-entry-price, and --forced-entry-notional must be supplied together"
        ),
    };
    Ok(Args {
        mint,
        start,
        end,
        warmup_start: start - chrono::Duration::seconds(1_800),
        pool,
        sol_usd,
        database,
        forced_entry,
    })
}

fn snapshot_at_price(initial: &TokenSnapshot, price_usd: f64) -> TokenSnapshot {
    let mut token = initial.clone();
    if let Some(initial_price) = initial.usd_price.filter(|price| *price > 0.0) {
        let ratio = price_usd / initial_price;
        token.mcap = initial.mcap.map(|value| value * ratio);
        token.fdv = initial.fdv.map(|value| value * ratio);
        token.liquidity = initial.liquidity.map(|value| value * ratio.sqrt());
    }
    token.usd_price = Some(price_usd);
    token
}

fn visible_decoded_replay(
    decoded: &DecodedReplay,
    start: DateTime<Utc>,
    end: DateTime<Utc>,
) -> Result<DecodedReplay> {
    let events = decoded
        .events
        .iter()
        .filter(|event| event.observed_at >= start && event.observed_at < end)
        .cloned()
        .collect::<Vec<_>>();
    let first = events
        .first()
        .context("no decoded swaps inside requested replay window")?;
    Ok(DecodedReplay {
        initial_price_usd: first.price_usd,
        initial_liquidity_usd: decoded.initial_liquidity_usd,
        events,
    })
}

fn parse_time(value: &str) -> Result<DateTime<Utc>> {
    if let Ok(naive) = NaiveDateTime::parse_from_str(value, SIMPLE_TIME_FORMAT) {
        return edt_offset()
            .from_local_datetime(&naive)
            .single()
            .map(|time| time.with_timezone(&Utc))
            .with_context(|| format!("invalid EDT timestamp: {value}"));
    }
    Ok(DateTime::parse_from_rfc3339(value)
        .with_context(|| {
            format!("invalid timestamp: {value}; expected YYYY-MM-DD HH:MM:SS in EDT")
        })?
        .with_timezone(&Utc))
}

fn edt_offset() -> FixedOffset {
    FixedOffset::west_opt(4 * 60 * 60).expect("EDT offset is valid")
}

fn format_edt(value: DateTime<Utc>) -> String {
    value
        .with_timezone(&edt_offset())
        .format(SIMPLE_TIME_FORMAT)
        .to_string()
}

async fn fetch_token_metadata(http: &Client, base: &str, mint: &str) -> Result<TokenMetadata> {
    let url = reqwest::Url::parse_with_params(
        &format!("{}/search", base.trim_end_matches('/')),
        &[("query", mint)],
    )?;
    let tokens = get_json_with_retry::<Vec<TokenMetadata>>(http, url.as_str()).await?;
    tokens
        .into_iter()
        .find(|token| token.id == mint)
        .context("mint not found in Jupiter token metadata")
}

async fn resolve_supported_pool(
    http: &Client,
    base: &str,
    mint: &str,
    requested_pool: Option<&str>,
) -> Result<ReplayPool> {
    let url = format!(
        "{}/token-pairs/v1/solana/{mint}",
        base.trim_end_matches('/')
    );
    let mut pairs = get_json_with_retry::<Vec<DexPair>>(http, &url)
        .await?
        .into_iter()
        .filter(|pair| {
            pair.chain_id == "solana"
                && (pair.dex_id.eq_ignore_ascii_case("pumpswap")
                    || pair.dex_id.eq_ignore_ascii_case("raydium"))
                && (pair.base_token.address == mint || pair.quote_token.address == mint)
                && requested_pool.is_none_or(|requested| pair.pair_address == requested)
        })
        .collect::<Vec<_>>();
    pairs.sort_by(|left, right| {
        right
            .volume
            .as_ref()
            .and_then(|value| value.m5)
            .unwrap_or(0.0)
            .total_cmp(
                &left
                    .volume
                    .as_ref()
                    .and_then(|value| value.m5)
                    .unwrap_or(0.0),
            )
            .then_with(|| {
                right
                    .liquidity
                    .as_ref()
                    .and_then(|value| value.usd)
                    .unwrap_or(0.0)
                    .total_cmp(
                        &left
                            .liquidity
                            .as_ref()
                            .and_then(|value| value.usd)
                            .unwrap_or(0.0),
                    )
            })
    });
    let pair = pairs
        .into_iter()
        .find(|pair| !pair.pair_address.is_empty())
        .context("no supported PumpSwap or Raydium pool found")?;
    Ok(ReplayPool {
        address: pair.pair_address,
        dex: pair.dex_id,
        label: pair.labels.and_then(|labels| labels.into_iter().next()),
    })
}

async fn fetch_sol_prices(
    http: &Client,
    start: DateTime<Utc>,
    end: DateTime<Utc>,
) -> Result<Vec<SolPricePoint>> {
    let url = reqwest::Url::parse_with_params(
        "https://api.coingecko.com/api/v3/coins/solana/market_chart/range",
        &[
            ("vs_currency", "usd".to_owned()),
            ("from", (start.timestamp() - 120).to_string()),
            ("to", (end.timestamp() + 120).to_string()),
        ],
    )?;
    let value = get_json_with_retry::<Value>(http, url.as_str()).await?;
    let prices = value
        .get("prices")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(|point| {
            let values = point.as_array()?;
            Some(SolPricePoint {
                unix_seconds: (values.first()?.as_f64()? / 1_000.0) as i64,
                price_usd: values.get(1)?.as_f64()?,
            })
        })
        .filter(|point| point.price_usd.is_finite() && point.price_usd > 0.0)
        .collect::<Vec<_>>();
    if prices.is_empty() {
        bail!("CoinGecko returned no historical SOL/USD prices; use --sol-usd PRICE");
    }
    Ok(prices)
}

async fn fetch_transactions(
    http: &Client,
    rpc_url: &str,
    pool: &str,
    mint: &str,
    start: DateTime<Utc>,
    end: DateTime<Utc>,
) -> Result<(Vec<Value>, u64)> {
    let mut transactions = Vec::new();
    let mut pagination_token: Option<String> = None;
    let mut estimated_credits = 0_u64;
    loop {
        let mut options = json!({
            "transactionDetails":"full",
            "sortOrder":"asc",
            "limit":1000,
            "commitment":"finalized",
            "encoding":"jsonParsed",
            "maxSupportedTransactionVersion":0,
            "filters":{
                "blockTime":{"gte":start.timestamp(),"lt":end.timestamp()},
                "status":"succeeded",
                "tokenTransfer":{"mint":mint}
            }
        });
        if let Some(token) = &pagination_token {
            options["paginationToken"] = Value::String(token.clone());
        }
        let response = post_json_with_retry::<Value>(
            http,
            rpc_url,
            &json!({
                "jsonrpc":"2.0",
                "id":1,
                "method":"getTransactionsForAddress",
                "params":[pool,options]
            }),
        )
        .await?;
        if let Some(error) = response.get("error") {
            bail!("Helius getTransactionsForAddress error: {error}");
        }
        let page = response
            .pointer("/result/data")
            .and_then(Value::as_array)
            .cloned()
            .context("Helius response missing result.data")?;
        estimated_credits += ((page.len().max(1) as u64).div_ceil(100)) * 10;
        transactions.extend(page);
        pagination_token = response
            .pointer("/result/paginationToken")
            .and_then(Value::as_str)
            .map(str::to_owned);
        if pagination_token.is_none() {
            break;
        }
    }
    Ok((transactions, estimated_credits))
}

fn decode_transactions(
    cache: &ReplayCache,
    mint: &str,
    pool: &ReplayPool,
    raydium: Option<&helius::RaydiumPoolDescriptor>,
) -> Result<DecodedReplay> {
    let mut events = Vec::new();
    let mut initial_price_usd = None;
    let mut initial_liquidity_usd = None;
    for transaction in &cache.transactions {
        let block_time = transaction
            .get("blockTime")
            .and_then(Value::as_i64)
            .context("historical transaction missing blockTime")?;
        let slot = transaction.get("slot").and_then(Value::as_u64).unwrap_or(0);
        let signature = transaction
            .pointer("/transaction/signatures/0")
            .and_then(Value::as_str)
            .unwrap_or("unknown")
            .to_owned();
        let (pre_token, post_token, pre_quote, post_quote, quote_usd) = if let Some(raydium) =
            raydium
        {
            let quote_usd = match raydium.quote_mint.as_str() {
                WSOL_MINT => nearest_sol_price(&cache.sol_prices, block_time)?,
                USDC_MINT => 1.0,
                quote => bail!(
                    "Raydium replay currently requires a WSOL or USDC quote vault; found {quote}"
                ),
            };
            let Some(pre_token) = vault_balance(
                transaction,
                "preTokenBalances",
                &raydium.candidate_vault,
                mint,
            ) else {
                continue;
            };
            let Some(post_token) = vault_balance(
                transaction,
                "postTokenBalances",
                &raydium.candidate_vault,
                mint,
            ) else {
                continue;
            };
            let Some(pre_quote) = vault_balance(
                transaction,
                "preTokenBalances",
                &raydium.quote_vault,
                &raydium.quote_mint,
            ) else {
                continue;
            };
            let Some(post_quote) = vault_balance(
                transaction,
                "postTokenBalances",
                &raydium.quote_vault,
                &raydium.quote_mint,
            ) else {
                continue;
            };
            (pre_token, post_token, pre_quote, post_quote, quote_usd)
        } else {
            let Some(pre_token) =
                pool_balance(transaction, "preTokenBalances", &pool.address, mint)
            else {
                continue;
            };
            let Some(post_token) =
                pool_balance(transaction, "postTokenBalances", &pool.address, mint)
            else {
                continue;
            };
            let Some(pre_quote) =
                pool_balance(transaction, "preTokenBalances", &pool.address, WSOL_MINT)
            else {
                continue;
            };
            let Some(post_quote) =
                pool_balance(transaction, "postTokenBalances", &pool.address, WSOL_MINT)
            else {
                continue;
            };
            (
                pre_token,
                post_token,
                pre_quote,
                post_quote,
                nearest_sol_price(&cache.sol_prices, block_time)?,
            )
        };
        let token_delta = post_token - pre_token;
        let quote_delta = post_quote - pre_quote;
        if token_delta.abs() <= f64::EPSILON || quote_delta.abs() <= f64::EPSILON {
            continue;
        }
        let buy = token_delta < 0.0 && quote_delta > 0.0;
        let sell = token_delta > 0.0 && quote_delta < 0.0;
        if !(buy || sell) || pre_token <= 0.0 || post_token <= 0.0 {
            continue;
        }
        let execution_price_usd = quote_delta.abs() / token_delta.abs() * quote_usd;
        let price_usd = if raydium.is_some() {
            execution_price_usd
        } else {
            post_quote / post_token * quote_usd
        };
        initial_price_usd.get_or_insert(if raydium.is_some() {
            execution_price_usd
        } else {
            pre_quote / pre_token * quote_usd
        });
        initial_liquidity_usd.get_or_insert(pre_quote * quote_usd * 2.0);
        let trader = transaction_trader_owner(transaction, mint, buy);
        events.push(ExactFlowEvent {
            mint: mint.to_owned(),
            signature,
            slot,
            observed_at: Utc
                .timestamp_opt(block_time, 0)
                .single()
                .context("invalid historical blockTime")?,
            buy,
            token_amount: token_delta.abs(),
            price_usd,
            notional_usd: quote_delta.abs() * quote_usd,
            trader,
        });
    }
    // Helius already returns ascending transaction order. This stable sort only
    // guards page boundaries while retaining transaction order inside a slot.
    events.sort_by(|left, right| {
        left.observed_at
            .cmp(&right.observed_at)
            .then_with(|| left.slot.cmp(&right.slot))
    });
    Ok(DecodedReplay {
        initial_price_usd: initial_price_usd.context("no initial pool price decoded")?,
        initial_liquidity_usd: initial_liquidity_usd.context("no initial liquidity decoded")?,
        events,
    })
}

fn vault_balance(transaction: &Value, field: &str, address: &str, mint: &str) -> Option<f64> {
    let account_keys = transaction_account_keys(transaction);
    transaction
        .get("meta")?
        .get(field)?
        .as_array()?
        .iter()
        .find(|balance| {
            let Some(index) = balance.get("accountIndex").and_then(Value::as_u64) else {
                return false;
            };
            account_keys.get(index as usize).map(String::as_str) == Some(address)
                && balance.get("mint").and_then(Value::as_str) == Some(mint)
        })
        .and_then(|balance| balance.pointer("/uiTokenAmount/uiAmountString"))
        .and_then(Value::as_str)
        .and_then(|amount| amount.parse::<f64>().ok())
}

fn transaction_account_keys(transaction: &Value) -> Vec<String> {
    let mut keys = transaction
        .pointer("/transaction/message/accountKeys")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(|key| {
            key.as_str()
                .or_else(|| key.get("pubkey").and_then(Value::as_str))
                .map(str::to_owned)
        })
        .collect::<Vec<_>>();
    for kind in ["writable", "readonly"] {
        keys.extend(
            transaction
                .pointer(&format!("/meta/loadedAddresses/{kind}"))
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .map(str::to_owned),
        );
    }
    keys
}

fn pool_balance(transaction: &Value, field: &str, owner: &str, mint: &str) -> Option<f64> {
    transaction
        .get("meta")?
        .get(field)?
        .as_array()?
        .iter()
        .find(|balance| {
            balance.get("owner").and_then(Value::as_str) == Some(owner)
                && balance.get("mint").and_then(Value::as_str) == Some(mint)
        })
        .and_then(|balance| balance.pointer("/uiTokenAmount/uiAmountString"))
        .and_then(Value::as_str)
        .and_then(|amount| amount.parse::<f64>().ok())
}

fn transaction_trader_owner(transaction: &Value, mint: &str, buy: bool) -> Option<String> {
    let mut balances: HashMap<(u64, String), (f64, f64)> = HashMap::new();
    for (field, side) in [
        ("preTokenBalances", 0_usize),
        ("postTokenBalances", 1_usize),
    ] {
        for balance in transaction
            .get("meta")?
            .get(field)?
            .as_array()?
            .iter()
            .filter(|balance| balance.get("mint").and_then(Value::as_str) == Some(mint))
        {
            let index = balance.get("accountIndex").and_then(Value::as_u64)?;
            let owner = balance.get("owner").and_then(Value::as_str)?.to_owned();
            let amount = balance
                .pointer("/uiTokenAmount/uiAmountString")
                .and_then(Value::as_str)
                .and_then(|value| value.parse::<f64>().ok())?;
            let entry = balances.entry((index, owner)).or_default();
            if side == 0 {
                entry.0 = amount;
            } else {
                entry.1 = amount;
            }
        }
    }
    balances
        .into_iter()
        .filter_map(|((_index, owner), (pre, post))| {
            let delta = post - pre;
            let trader_side = if buy { delta > 0.0 } else { delta < 0.0 };
            trader_side.then_some((owner, delta.abs()))
        })
        .max_by(|left, right| left.1.total_cmp(&right.1))
        .map(|(owner, _)| owner)
}

fn nearest_sol_price(prices: &[SolPricePoint], timestamp: i64) -> Result<f64> {
    prices
        .iter()
        .min_by_key(|point| (point.unix_seconds - timestamp).abs())
        .map(|point| point.price_usd)
        .context("SOL/USD price series is empty")
}

fn replay_cache_path(args: &Args, pool: &str) -> PathBuf {
    let start = args.warmup_start.format("%Y%m%dT%H%M%SZ");
    let end = args.end.format("%Y%m%dT%H%M%SZ");
    PathBuf::from(format!(
        "./data/strategy4_replay_cache/{}-{}-{}-{}.json.zst",
        args.mint, pool, start, end
    ))
}

fn reusable_replay_cache_path(args: &Args, pool: &str) -> Option<PathBuf> {
    let directory = PathBuf::from("./data/strategy4_replay_cache");
    let prefix = format!("{}-{}-", args.mint, pool);
    let desired_start = args.warmup_start;
    let desired_end = args.end;

    fs::read_dir(directory)
        .ok()?
        .filter_map(Result::ok)
        .filter_map(|entry| {
            let path = entry.path();
            let name = path.file_name()?.to_str()?;
            let interval = name.strip_prefix(&prefix)?.strip_suffix(".json.zst")?;
            let (start, end) = interval.split_once('-')?;
            let start = NaiveDateTime::parse_from_str(start, "%Y%m%dT%H%M%SZ")
                .ok()?
                .and_utc();
            let end = NaiveDateTime::parse_from_str(end, "%Y%m%dT%H%M%SZ")
                .ok()?
                .and_utc();
            (start <= desired_start && end >= desired_end)
                .then_some(((end - start).num_seconds(), path))
        })
        .min_by_key(|(duration, _)| *duration)
        .map(|(_, path)| path)
}

fn write_cache(path: &PathBuf, cache: &ReplayCache) -> Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let encoded = serde_json::to_vec(cache)?;
    let compressed = zstd::stream::encode_all(Cursor::new(encoded), 5)?;
    fs::write(path, compressed).with_context(|| format!("failed to write {}", path.display()))
}

fn read_cache(path: &PathBuf) -> Result<ReplayCache> {
    let compressed =
        fs::read(path).with_context(|| format!("failed to read {}", path.display()))?;
    let decoded = zstd::stream::decode_all(Cursor::new(compressed))?;
    serde_json::from_slice(&decoded).context("invalid replay cache")
}

async fn get_json_with_retry<T: DeserializeOwned>(http: &Client, url: &str) -> Result<T> {
    let mut delay = Duration::from_millis(500);
    let mut last_error = None;
    for attempt in 1..=4 {
        match http.get(url).send().await {
            Ok(response) => match response.error_for_status() {
                Ok(response) => match response.json::<T>().await {
                    Ok(value) => return Ok(value),
                    Err(error) => last_error = Some(anyhow::Error::from(error)),
                },
                Err(error) => last_error = Some(anyhow::Error::from(error)),
            },
            Err(error) => last_error = Some(anyhow::Error::from(error)),
        }
        if attempt < 4 {
            sleep(delay).await;
            delay *= 2;
        }
    }
    Err(last_error.unwrap_or_else(|| anyhow::anyhow!("GET failed")))
        .with_context(|| format!("GET {url} failed after four attempts"))
}

async fn post_json_with_retry<T: DeserializeOwned>(
    http: &Client,
    url: &str,
    payload: &Value,
) -> Result<T> {
    let mut delay = Duration::from_millis(500);
    let mut last_error = None;
    for attempt in 1..=4 {
        match http.post(url).json(payload).send().await {
            Ok(response) => match response.error_for_status() {
                Ok(response) => match response.json::<T>().await {
                    Ok(value) => return Ok(value),
                    Err(error) => last_error = Some(anyhow::Error::from(error)),
                },
                Err(error) => last_error = Some(anyhow::Error::from(error)),
            },
            Err(error) => last_error = Some(anyhow::Error::from(error)),
        }
        if attempt < 4 {
            sleep(delay).await;
            delay *= 2;
        }
    }
    Err(last_error.unwrap_or_else(|| anyhow::anyhow!("POST failed")))
        .with_context(|| format!("POST {url} failed after four attempts"))
}

#[allow(clippy::too_many_arguments)]
fn print_report(
    storage: &Storage,
    run_id: i64,
    decoded: &DecodedReplay,
    supply: f64,
    virtual_rearms: usize,
    funded_reentries: usize,
    reentry_green_candles: usize,
    method: ReplayMethod,
) -> Result<()> {
    let connection = storage.connection();
    let (candidate_status, evaluations, qualifying): (String, i64, i64) = connection.query_row(
        "SELECT COALESCE((SELECT status FROM candidate_episodes WHERE run_id=?1 ORDER BY id DESC LIMIT 1),'missing'),
                (SELECT COUNT(*) FROM entry_evaluations WHERE run_id=?1),
                (SELECT COALESCE(SUM(qualifies),0) FROM entry_evaluations WHERE run_id=?1)",
        params![run_id],
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
    )?;
    let (trade_count, total_notional, total_pnl): (i64, f64, f64) = connection.query_row(
        "SELECT COUNT(*),COALESCE(SUM(notional_usd),0),COALESCE(SUM(pnl_usd),0)
         FROM paper_trades WHERE run_id=?1",
        params![run_id],
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
    )?;
    println!();
    println!("=== {} ===", method.name);
    println!("run_id: {run_id}");
    println!("candidate_status: {candidate_status}");
    println!("entry_evaluations: {evaluations} ({qualifying} qualifying)");
    println!("trades: {trade_count}");
    let account = storage.paper_account()?;
    println!(
        "portfolio: gross_deployed=${total_notional:.2} pnl=${total_pnl:.3} realized_balance=${:.3} available_cash=${:.3} open_deployed=${:.3} return_on_gross_deployed={:.3}%",
        account.starting_balance_usd + account.realized_pnl_usd,
        account.available_cash_usd(),
        account.open_deployed_usd,
        if total_notional > 0.0 {
            total_pnl / total_notional * 100.0
        } else {
            0.0
        }
    );
    println!(
        "recurrent_rearms: virtual={virtual_rearms} funded={funded_reentries} (funded: 25m exact-flow watch; requires {reentry_green_candles} consecutive green 5m HA closes)"
    );
    let last_price = decoded.events.last().map(|event| event.price_usd);
    let peak_price = decoded
        .events
        .iter()
        .map(|event| event.price_usd)
        .fold(decoded.initial_price_usd, f64::max);
    println!(
        "full_window_path: start_mcap=${:.0} peak_mcap=${:.0} end_mcap=${:.0} peak_return={:.3}% end_return={:.3}%",
        decoded.initial_price_usd * supply,
        peak_price * supply,
        last_price.unwrap_or(decoded.initial_price_usd) * supply,
        (peak_price / decoded.initial_price_usd - 1.0) * 100.0,
        (last_price.unwrap_or(decoded.initial_price_usd) / decoded.initial_price_usd - 1.0) * 100.0,
    );

    let mut statement = connection.prepare(
        "SELECT symbol,opened_at,closed_at,status,entry_price,exit_price,entry_mcap_usd,
                gross_return_pct,net_return_pct,pnl_usd,exit_reason
         FROM paper_trades WHERE run_id=?1 ORDER BY id",
    )?;
    let trades = statement.query_map(params![run_id], |row| {
        Ok((
            row.get::<_, Option<String>>(0)?
                .unwrap_or_else(|| "?".into()),
            row.get::<_, String>(1)?,
            row.get::<_, Option<String>>(2)?,
            row.get::<_, String>(3)?,
            row.get::<_, f64>(4)?,
            row.get::<_, Option<f64>>(5)?,
            row.get::<_, Option<f64>>(6)?,
            row.get::<_, Option<f64>>(7)?,
            row.get::<_, Option<f64>>(8)?,
            row.get::<_, Option<f64>>(9)?,
            row.get::<_, Option<String>>(10)?,
        ))
    })?;
    for trade in trades {
        let (symbol, opened, closed, status, entry, exit, _stored_mcap, gross, net, pnl, reason) =
            trade?;
        let marked = last_price.map(|price| (price / entry - 1.0) * 100.0);
        let opened_at = parse_stored_time(&opened)?;
        let closed_at = closed.as_deref().map(parse_stored_time).transpose()?;
        let opened_display = format_edt(opened_at);
        let closed_display = closed_at.map(format_edt).unwrap_or_else(|| "open".into());
        let path = decoded.events.iter().filter(|event| {
            event.observed_at >= opened_at
                && closed_at.is_none_or(|closed_at| event.observed_at <= closed_at)
        });
        let mut running_peak = entry;
        let mut maximum_price = entry;
        let mut minimum_price = entry;
        let mut max_drawdown_pct = 0.0_f64;
        for event in path {
            maximum_price = maximum_price.max(event.price_usd);
            minimum_price = minimum_price.min(event.price_usd);
            running_peak = running_peak.max(event.price_usd);
            max_drawdown_pct = max_drawdown_pct.min((event.price_usd / running_peak - 1.0) * 100.0);
        }
        println!(
            "trade: symbol={symbol} status={status} opened={opened_display} closed={closed_display} entry={entry:.12} exit={} entry_mcap=${:.0} exit_mcap={} gross={} net={} pnl={} reason={} mfe={:.3}% mae={:.3}% max_drawdown={:.3}% end_mark_return={}",
            exit.map(|value| format!("{value:.12}"))
                .unwrap_or_else(|| "open".into()),
            entry * supply,
            exit.map(|value| format!("${:.0}", value * supply))
                .unwrap_or_else(|| "open".into()),
            gross
                .map(|value| format!("{value:.3}%"))
                .unwrap_or_else(|| "open".into()),
            net.map(|value| format!("{value:.3}%"))
                .unwrap_or_else(|| "open".into()),
            pnl.map(|value| format!("${value:.3}"))
                .unwrap_or_else(|| "open".into()),
            reason.unwrap_or_else(|| "open".into()),
            (maximum_price / entry - 1.0) * 100.0,
            (minimum_price / entry - 1.0) * 100.0,
            max_drawdown_pct,
            marked
                .map(|value| format!("{value:.3}%"))
                .unwrap_or_else(|| "n/a".into()),
        );
    }
    if trade_count == 0 {
        let mut statement = connection.prepare(
            "SELECT rejection_reasons,COUNT(*) AS count
             FROM entry_evaluations WHERE run_id=?1 AND qualifies=0
             GROUP BY rejection_reasons ORDER BY count DESC LIMIT 5",
        )?;
        let rows = statement.query_map(params![run_id], |row| {
            Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)?))
        })?;
        for row in rows {
            let (reasons, count) = row?;
            println!("rejection: {count}x {reasons}");
        }
    }
    Ok(())
}

fn parse_stored_time(value: &str) -> Result<DateTime<Utc>> {
    Ok(DateTime::parse_from_rfc3339(value)
        .with_context(|| format!("invalid stored timestamp: {value}"))?
        .with_timezone(&Utc))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pool_balance_selects_pool_owned_reserve() {
        let transaction = json!({
            "meta": {
                "preTokenBalances": [
                    {"owner":"trader","mint":"mint","uiTokenAmount":{"uiAmountString":"12"}},
                    {"owner":"pool","mint":"mint","uiTokenAmount":{"uiAmountString":"345.5"}}
                ]
            }
        });
        assert_eq!(
            pool_balance(&transaction, "preTokenBalances", "pool", "mint"),
            Some(345.5)
        );
    }

    #[test]
    fn nearest_sol_price_uses_closest_observation() {
        let prices = vec![
            SolPricePoint {
                unix_seconds: 100,
                price_usd: 150.0,
            },
            SolPricePoint {
                unix_seconds: 200,
                price_usd: 160.0,
            },
        ];
        assert_eq!(nearest_sol_price(&prices, 180).unwrap(), 160.0);
    }
}
