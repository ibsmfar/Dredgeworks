use std::{
    collections::{BTreeMap, HashMap, HashSet},
    fs,
    path::{Path, PathBuf},
};

use anyhow::{Context, Result};
use chrono::{DateTime, Utc};
use rusqlite::params;
use serde::Serialize;

use crate::{
    config::{Config, EntryProfile},
    helius::FlowTelemetrySnapshot,
    storage::Storage,
};

#[derive(Serialize)]
struct LiveReport {
    updated_at: String,
    run_id: i64,
    pulse: u64,
    runtime_seconds: i64,
    radar_pulses: u64,
    unique_radar_coins: u64,
    observed_paths: usize,
    runner_counts: BTreeMap<String, usize>,
    exact_flow_connections: u64,
    exact_flow_messages: u64,
    exact_flow_bytes: u64,
    exact_flow_decoded_swaps: u64,
    estimated_helius_credits: f64,
    variants: Vec<VariantSummary>,
}

#[derive(Serialize)]
struct RuntimeStatus {
    updated_at: String,
    run_id: i64,
    pulse: u64,
    radar_pulses: u64,
    unique_radar_coins: u64,
    candidates_promoted: u64,
    candidates_active: u64,
    candidates_entered: u64,
    trades_open: u64,
    trades_closed: u64,
    realized_pnl_usd: f64,
    exact_flow_messages: u64,
    exact_flow_bytes: u64,
    exact_flow_updates: u64,
    estimated_helius_credits: f64,
}

#[derive(Serialize)]
struct VariantSummary {
    profile_id: u32,
    profile: String,
    discovery_pulses: u32,
    promoted: u64,
    candidates_active: u64,
    candidates_expired: u64,
    candidates_entered: u64,
    promotion_to_entry_pct: f64,
    trades_open: u64,
    trades_closed: u64,
    wins: u64,
    losses: u64,
    breakeven: u64,
    win_rate_pct: f64,
    realized_pnl_usd: f64,
    open_mark_pnl_usd: f64,
    total_marked_pnl_usd: f64,
    average_net_return_pct: f64,
    average_win_pct: f64,
    average_loss_pct: f64,
    best_trade_pct: f64,
    worst_trade_pct: f64,
    profit_factor: Option<f64>,
    average_hold_seconds: f64,
    exit_reasons: BTreeMap<String, u64>,
}

#[derive(Clone, Debug)]
struct ObservedPath {
    mint: String,
    symbol: String,
    first_seen: String,
    last_seen: String,
    samples: usize,
    first_price: f64,
    min_price: f64,
    max_price: f64,
    max_return_from_first_pct: f64,
    max_forward_return_pct: f64,
    min_mcap: f64,
    max_mcap: f64,
    traded_profiles: Vec<u32>,
}

#[derive(Default)]
struct PathBuilder {
    symbol: String,
    first_seen: String,
    last_seen: String,
    samples: usize,
    first_price: f64,
    min_price: f64,
    max_price: f64,
    running_low: f64,
    max_forward_return_pct: f64,
    min_mcap: f64,
    max_mcap: f64,
}

pub fn write_reports(
    storage: &Storage,
    config: &Config,
    pulse: u64,
    now: DateTime<Utc>,
    flow_telemetry: FlowTelemetrySnapshot,
) -> Result<()> {
    fs::create_dir_all(&config.report_dir)
        .with_context(|| format!("failed to create {}", config.report_dir.display()))?;
    let connection = storage.connection();
    let started_at: String = connection.query_row(
        "SELECT started_at FROM runs WHERE id = ?1",
        params![storage.run_id],
        |row| row.get(0),
    )?;
    let started_at = DateTime::parse_from_rfc3339(&started_at)?.with_timezone(&Utc);
    let radar_pulses = scalar_u64(
        connection,
        "SELECT COUNT(*) FROM radar_pulses WHERE run_id = ?1",
        storage.run_id,
    )?;
    let unique_radar_coins: u64 = connection.query_row(
        "SELECT COUNT(DISTINCT ro.mint)
         FROM radar_observations ro
         JOIN radar_pulses rp ON rp.id = ro.pulse_id
         WHERE rp.run_id = ?1",
        params![storage.run_id],
        |row| Ok(row.get::<_, i64>(0)? as u64),
    )?;

    let paths = observed_paths(storage)?;
    let runner_counts = config
        .runner_thresholds_pct
        .iter()
        .map(|threshold| {
            (
                format!("{threshold:.0}%"),
                paths
                    .iter()
                    .filter(|path| path.max_forward_return_pct >= *threshold)
                    .count(),
            )
        })
        .collect();
    let variants = config
        .entry_profiles
        .iter()
        .map(|profile| variant_summary(storage, config, profile))
        .collect::<Result<Vec<_>>>()?;
    let report = LiveReport {
        updated_at: now.to_rfc3339(),
        run_id: storage.run_id,
        pulse,
        runtime_seconds: now.signed_duration_since(started_at).num_seconds(),
        radar_pulses,
        unique_radar_coins,
        observed_paths: paths.len(),
        runner_counts,
        exact_flow_connections: flow_telemetry.connections,
        exact_flow_messages: flow_telemetry.messages,
        exact_flow_bytes: flow_telemetry.bytes,
        exact_flow_decoded_swaps: flow_telemetry.decoded_swaps,
        estimated_helius_credits: flow_telemetry.estimated_credits(),
        variants,
    };

    atomic_write(
        &config.report_dir.join("live_status.json"),
        &serde_json::to_string_pretty(&report)?,
    )?;
    atomic_write(
        &config.report_dir.join("live_report.md"),
        &render_markdown(&report),
    )?;
    write_trades_csv(storage, config)?;
    write_candidates_csv(storage, config)?;
    write_entry_evaluations_csv(storage, config)?;
    write_exact_flow_csv(storage, config)?;
    write_observed_universe_csv(config, &paths)?;
    write_missed_runner_rejections(storage, config, &paths)?;
    Ok(())
}

pub fn write_live_status(
    storage: &Storage,
    config: &Config,
    pulse: u64,
    now: DateTime<Utc>,
    flow: FlowTelemetrySnapshot,
) -> Result<()> {
    fs::create_dir_all(&config.report_dir)
        .with_context(|| format!("failed to create {}", config.report_dir.display()))?;
    let connection = storage.connection();
    let radar_pulses = scalar_u64(
        connection,
        "SELECT COUNT(*) FROM radar_pulses WHERE run_id = ?1",
        storage.run_id,
    )?;
    let unique_radar_coins = scalar_u64(
        connection,
        "SELECT COUNT(DISTINCT ro.mint) FROM radar_observations ro
         JOIN radar_pulses rp ON rp.id=ro.pulse_id WHERE rp.run_id=?1",
        storage.run_id,
    )?;
    let candidates_promoted = scalar_u64(
        connection,
        "SELECT COUNT(*) FROM candidate_episodes WHERE run_id=?1",
        storage.run_id,
    )?;
    let candidates_active = scalar_u64(
        connection,
        "SELECT COUNT(*) FROM candidate_episodes WHERE run_id=?1 AND status='active'",
        storage.run_id,
    )?;
    let candidates_entered = scalar_u64(
        connection,
        "SELECT COUNT(*) FROM candidate_episodes WHERE run_id=?1 AND status='entered'",
        storage.run_id,
    )?;
    let (trades_open, trades_closed, realized_pnl_usd): (i64, i64, f64) = connection.query_row(
        "SELECT COALESCE(SUM(status='open'),0),COALESCE(SUM(status='closed'),0),
                COALESCE(SUM(pnl_usd),0)
         FROM paper_trades WHERE run_id=?1",
        params![storage.run_id],
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
    )?;
    let status = RuntimeStatus {
        updated_at: now.to_rfc3339(),
        run_id: storage.run_id,
        pulse,
        radar_pulses,
        unique_radar_coins,
        candidates_promoted,
        candidates_active,
        candidates_entered,
        trades_open: trades_open as u64,
        trades_closed: trades_closed as u64,
        realized_pnl_usd,
        exact_flow_messages: flow.messages,
        exact_flow_bytes: flow.bytes,
        exact_flow_updates: flow.decoded_swaps,
        estimated_helius_credits: flow.estimated_credits(),
    };
    atomic_write(
        &config.report_dir.join("live_status.json"),
        &serde_json::to_string_pretty(&status)?,
    )
}

#[allow(clippy::type_complexity)]
fn variant_summary(
    storage: &Storage,
    config: &Config,
    profile: &EntryProfile,
) -> Result<VariantSummary> {
    let connection = storage.connection();
    let run_id = storage.run_id;
    let profile_id = profile.id;
    let promoted = count_candidates(connection, run_id, profile_id, None)?;
    let candidates_active = count_candidates(connection, run_id, profile_id, Some("active"))?;
    let candidates_expired = count_candidates(connection, run_id, profile_id, Some("expired"))?;
    let candidates_entered = count_candidates(connection, run_id, profile_id, Some("entered"))?;

    let (trades_open, trades_closed, wins, losses, breakeven, realized_pnl_usd,
        average_net_return_pct, average_win_pct, average_loss_pct, best_trade_pct,
        worst_trade_pct, gross_wins, gross_losses, average_hold_seconds):
        (i64, i64, i64, i64, i64, f64, f64, f64, f64, f64, f64, f64, f64, f64) =
        connection.query_row(
            "SELECT
                COALESCE(SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN status = 'closed' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN status = 'closed' AND pnl_usd > 0.000001 THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN status = 'closed' AND pnl_usd < -0.000001 THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN status = 'closed' AND ABS(pnl_usd) <= 0.000001 THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN status = 'closed' THEN pnl_usd ELSE 0 END), 0),
                COALESCE(AVG(CASE WHEN status = 'closed' THEN net_return_pct END), 0),
                COALESCE(AVG(CASE WHEN status = 'closed' AND pnl_usd > 0 THEN net_return_pct END), 0),
                COALESCE(AVG(CASE WHEN status = 'closed' AND pnl_usd < 0 THEN net_return_pct END), 0),
                COALESCE(MAX(CASE WHEN status = 'closed' THEN net_return_pct END), 0),
                COALESCE(MIN(CASE WHEN status = 'closed' THEN net_return_pct END), 0),
                COALESCE(SUM(CASE WHEN status = 'closed' AND pnl_usd > 0 THEN pnl_usd ELSE 0 END), 0),
                COALESCE(-SUM(CASE WHEN status = 'closed' AND pnl_usd < 0 THEN pnl_usd ELSE 0 END), 0),
                COALESCE(AVG(CASE WHEN status = 'closed'
                    THEN (julianday(closed_at) - julianday(opened_at)) * 86400 END), 0)
             FROM paper_trades WHERE run_id = ?1 AND promotion_window = ?2",
            params![run_id, profile_id as i64],
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get(4)?,
                row.get(5)?, row.get(6)?, row.get(7)?, row.get(8)?, row.get(9)?,
                row.get(10)?, row.get(11)?, row.get(12)?, row.get(13)?)),
        )?;

    let open_mark_pnl_usd: f64 = connection.query_row(
        "SELECT COALESCE(SUM(
            pt.open_notional_usd * (((
                SELECT wo.price_usd FROM worker_observations wo
                WHERE wo.run_id = pt.run_id
                  AND wo.promotion_window = pt.promotion_window
                  AND wo.mint = pt.mint AND wo.state = 'position'
                ORDER BY wo.id DESC LIMIT 1
            ) * ?3 / pt.entry_price) - 1.0 - ?4)
         ), 0)
         FROM paper_trades pt
         WHERE pt.run_id = ?1 AND pt.promotion_window = ?2 AND pt.status = 'open'",
        params![
            run_id,
            profile_id as i64,
            1.0 - config.exit_slippage_bps / 10_000.0,
            config.round_trip_fee_bps / 10_000.0,
        ],
        |row| row.get(0),
    )?;

    let mut exit_reasons = BTreeMap::new();
    let mut statement = connection.prepare(
        "SELECT exit_reason, COUNT(*) FROM paper_trades
         WHERE run_id = ?1 AND promotion_window = ?2 AND status = 'closed'
         GROUP BY exit_reason ORDER BY exit_reason",
    )?;
    let rows = statement.query_map(params![run_id, profile_id as i64], |row| {
        Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)? as u64))
    })?;
    for row in rows {
        let (reason, count) = row?;
        exit_reasons.insert(reason, count);
    }

    let decisive = wins + losses;
    Ok(VariantSummary {
        profile_id,
        profile: profile.name.to_owned(),
        discovery_pulses: profile.discovery_pulses,
        promoted,
        candidates_active,
        candidates_expired,
        candidates_entered,
        promotion_to_entry_pct: pct(candidates_entered, promoted),
        trades_open: trades_open as u64,
        trades_closed: trades_closed as u64,
        wins: wins as u64,
        losses: losses as u64,
        breakeven: breakeven as u64,
        win_rate_pct: if decisive > 0 {
            wins as f64 / decisive as f64 * 100.0
        } else {
            0.0
        },
        realized_pnl_usd,
        open_mark_pnl_usd,
        total_marked_pnl_usd: realized_pnl_usd + open_mark_pnl_usd,
        average_net_return_pct,
        average_win_pct,
        average_loss_pct,
        best_trade_pct,
        worst_trade_pct,
        profit_factor: (gross_losses > 0.0).then_some(gross_wins / gross_losses),
        average_hold_seconds,
        exit_reasons,
    })
}

fn render_markdown(report: &LiveReport) -> String {
    let runner_counts = report
        .runner_counts
        .iter()
        .map(|(threshold, count)| format!("{threshold}={count}"))
        .collect::<Vec<_>>()
        .join(", ");
    let mut output = format!(
        "# Strategy 4 exact-flow live paper report\n\nUpdated: `{}`  \nRun: `{}` | Pulse: `{}` | Runtime: `{}`  \nRadar pulses: `{}` | Unique coins: `{}` | Observed paths: `{}`  \nForward runners: `{}`  \nHelius candidate stream: `{:.3} MB`, `{}` messages, `{}` vault-flow updates, `~{:.1}` credits\n\n",
        report.updated_at,
        report.run_id,
        report.pulse,
        duration(report.runtime_seconds),
        report.radar_pulses,
        report.unique_radar_coins,
        report.observed_paths,
        runner_counts,
        report.exact_flow_bytes as f64 / 1_000_000.0,
        report.exact_flow_messages,
        report.exact_flow_decoded_swaps,
        report.estimated_helius_credits,
    );
    output.push_str("## Active configuration\n\n");
    output.push_str("| Profile | Discover | Promoted | Entered | Entry % | Closed | W-L-BE | Win % | Realized | Total mark | Avg return | PF |\n");
    output.push_str("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|\n");
    for row in &report.variants {
        output.push_str(&format!(
            "| {} | {} | {} | {} | {:.1}% | {} | {}-{}-{} | {:.1}% | ${:.2} | ${:.2} | {:.2}% | {} |\n",
            row.profile, row.discovery_pulses, row.promoted, row.candidates_entered,
            row.promotion_to_entry_pct, row.trades_closed, row.wins, row.losses,
            row.breakeven, row.win_rate_pct, row.realized_pnl_usd,
            row.total_marked_pnl_usd, row.average_net_return_pct,
            row.profit_factor.map(|value| format!("{value:.2}")).unwrap_or_else(|| "—".into()),
        ));
    }
    output.push_str("\n## Closed-trade quality\n\n");
    for row in &report.variants {
        output.push_str(&format!(
            "- **{}:** avg win `{:.2}%`, avg loss `{:.2}%`, best `{:.2}%`, worst `{:.2}%`, avg hold `{}`",
            row.profile, row.average_win_pct, row.average_loss_pct, row.best_trade_pct,
            row.worst_trade_pct, duration(row.average_hold_seconds.round() as i64),
        ));
        if !row.exit_reasons.is_empty() {
            let reasons = row
                .exit_reasons
                .iter()
                .map(|(reason, count)| format!("{reason}={count}"))
                .collect::<Vec<_>>()
                .join(", ");
            output.push_str(&format!("; exits: {reasons}"));
        }
        output.push('\n');
    }
    output.push_str("\nLedgers: `trades.csv`, `candidates.csv`, `entry_evaluations.csv`, `exact_flow.csv`, `observed_universe.csv`, and `missed_runner_rejections.csv`.\n");
    output
}

fn write_trades_csv(storage: &Storage, config: &Config) -> Result<()> {
    let mut output = String::from(
        "profile_id,profile,mint,symbol,status,opened_at,closed_at,entry_price,exit_price,notional_usd,entry_mcap_usd,entry_liquidity_usd,entry_volume_5m_usd,high_price,gross_return_pct,net_return_pct,pnl_usd,exit_reason,hold_seconds\n",
    );
    let mut statement = storage.connection().prepare(
        "SELECT promotion_window,mint,COALESCE(symbol,''),status,opened_at,COALESCE(closed_at,''),
            entry_price,exit_price,notional_usd,entry_mcap_usd,entry_liquidity_usd,
            entry_volume_5m_usd,high_price,gross_return_pct,net_return_pct,pnl_usd,
            COALESCE(exit_reason,''),
            CASE WHEN closed_at IS NULL THEN NULL ELSE (julianday(closed_at)-julianday(opened_at))*86400 END
         FROM paper_trades WHERE run_id=?1 ORDER BY id",
    )?;
    let rows = statement.query_map(params![storage.run_id], |row| {
        let profile_id = row.get::<_, i64>(0)? as u32;
        let mut fields = vec![
            profile_id.to_string(),
            profile_name(config, profile_id).to_owned(),
        ];
        for index in 1..18 {
            fields.push(sql_csv_field(row, index)?);
        }
        Ok(fields.join(","))
    })?;
    for row in rows {
        output.push_str(&row?);
        output.push('\n');
    }
    atomic_write(&config.report_dir.join("trades.csv"), &output)
}

fn write_candidates_csv(storage: &Storage, config: &Config) -> Result<()> {
    let mut output = String::from(
        "profile_id,profile,mint,symbol,status,promoted_at,ended_at,promotion_rank,promoted_price_usd,promoted_mcap_usd,promoted_liquidity_usd,promoted_volume_5m_usd,promoted_buy_sell_ratio,promoted_price_change_5m_pct,observations,qualifying_observations,min_price_usd,max_price_usd,max_return_from_promotion_pct,max_mcap_usd,max_volume_5m_usd,trade_id\n",
    );
    let mut statement = storage.connection().prepare(
        "SELECT promotion_window,mint,COALESCE(symbol,''),status,promoted_at,COALESCE(ended_at,''),
            promotion_rank,promoted_price_usd,promoted_mcap_usd,promoted_liquidity_usd,
            promoted_volume_5m_usd,promoted_buy_sell_ratio,promoted_price_change_5m_pct,
            observations,qualifying_observations,min_price_usd,max_price_usd,
            CASE WHEN promoted_price_usd > 0 THEN (max_price_usd/promoted_price_usd-1)*100 END,
            max_mcap_usd,max_volume_5m_usd,trade_id
         FROM candidate_episodes WHERE run_id=?1 ORDER BY id",
    )?;
    let rows = statement.query_map(params![storage.run_id], |row| {
        let profile_id = row.get::<_, i64>(0)? as u32;
        let mut fields = vec![
            profile_id.to_string(),
            profile_name(config, profile_id).to_owned(),
        ];
        for index in 1..21 {
            fields.push(sql_csv_field(row, index)?);
        }
        Ok(fields.join(","))
    })?;
    for row in rows {
        output.push_str(&row?);
        output.push('\n');
    }
    atomic_write(&config.report_dir.join("candidates.csv"), &output)
}

fn write_entry_evaluations_csv(storage: &Storage, config: &Config) -> Result<()> {
    let mut output = String::from(
        "profile_id,profile,mint,symbol,observed_at,qualifies,minimum_buy_usd,exact_buy_usd,exact_sell_usd,buy_share,largest_buy_share,active_buckets,history_seconds,price_return_pct,runup_from_low_pct,rejection_reasons\n",
    );
    let mut statement = storage.connection().prepare(
        "SELECT profile_id,profile_name,mint,COALESCE(symbol,''),observed_at,qualifies,
            minimum_buy_usd,exact_buy_usd,exact_sell_usd,buy_share,
            largest_buy_share,active_buckets,history_seconds,price_return_pct,
            runup_from_low_pct,rejection_reasons
         FROM entry_evaluations WHERE run_id=?1 ORDER BY id",
    )?;
    let rows = statement.query_map(params![storage.run_id], |row| {
        let mut fields = Vec::with_capacity(16);
        for index in 0..16 {
            fields.push(sql_csv_field(row, index)?);
        }
        Ok(fields.join(","))
    })?;
    for row in rows {
        output.push_str(&row?);
        output.push('\n');
    }
    atomic_write(&config.report_dir.join("entry_evaluations.csv"), &output)
}

fn write_exact_flow_csv(storage: &Storage, config: &Config) -> Result<()> {
    let mut output =
        String::from("observed_at,mint,signature,slot,side,token_amount,price_usd,notional_usd\n");
    let mut statement = storage.connection().prepare(
        "SELECT observed_at,mint,signature,slot,side,token_amount,price_usd,notional_usd
         FROM exact_flow_events WHERE run_id=?1 ORDER BY id",
    )?;
    let rows = statement.query_map(params![storage.run_id], |row| {
        let mut fields = Vec::with_capacity(8);
        for index in 0..8 {
            fields.push(sql_csv_field(row, index)?);
        }
        Ok(fields.join(","))
    })?;
    for row in rows {
        output.push_str(&row?);
        output.push('\n');
    }
    atomic_write(&config.report_dir.join("exact_flow.csv"), &output)
}

fn observed_paths(storage: &Storage) -> Result<Vec<ObservedPath>> {
    let mut builders: HashMap<String, PathBuilder> = HashMap::new();
    let mut statement = storage.connection().prepare(
        "SELECT mint,COALESCE(symbol,''),observed_at,price_usd,mcap_usd
         FROM coin_observations
         WHERE run_id=?1 AND price_usd > 0
         ORDER BY mint, observed_at, id",
    )?;
    let rows = statement.query_map(params![storage.run_id], |row| {
        Ok((
            row.get::<_, String>(0)?,
            row.get::<_, String>(1)?,
            row.get::<_, String>(2)?,
            row.get::<_, f64>(3)?,
            row.get::<_, Option<f64>>(4)?.unwrap_or(0.0),
        ))
    })?;
    for row in rows {
        let (mint, symbol, observed_at, price, mcap) = row?;
        let builder = builders.entry(mint).or_default();
        if builder.samples == 0 {
            builder.symbol = symbol;
            builder.first_seen = observed_at.clone();
            builder.first_price = price;
            builder.min_price = price;
            builder.max_price = price;
            builder.running_low = price;
            builder.min_mcap = mcap;
            builder.max_mcap = mcap;
        }
        builder.last_seen = observed_at;
        builder.samples += 1;
        builder.min_price = builder.min_price.min(price);
        builder.max_price = builder.max_price.max(price);
        builder.running_low = builder.running_low.min(price);
        if builder.running_low > 0.0 {
            builder.max_forward_return_pct = builder
                .max_forward_return_pct
                .max((price / builder.running_low - 1.0) * 100.0);
        }
        if mcap > 0.0 {
            builder.min_mcap = if builder.min_mcap > 0.0 {
                builder.min_mcap.min(mcap)
            } else {
                mcap
            };
            builder.max_mcap = builder.max_mcap.max(mcap);
        }
    }

    let mut traded: HashMap<String, HashSet<u32>> = HashMap::new();
    let mut statement = storage
        .connection()
        .prepare("SELECT DISTINCT mint,promotion_window FROM paper_trades WHERE run_id=?1")?;
    let rows = statement.query_map(params![storage.run_id], |row| {
        Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)? as u32))
    })?;
    for row in rows {
        let (mint, profile) = row?;
        traded.entry(mint).or_default().insert(profile);
    }

    let mut paths = builders
        .into_iter()
        .map(|(mint, builder)| {
            let mut traded_profiles = traded
                .remove(&mint)
                .unwrap_or_default()
                .into_iter()
                .collect::<Vec<_>>();
            traded_profiles.sort_unstable();
            ObservedPath {
                mint,
                symbol: builder.symbol,
                first_seen: builder.first_seen,
                last_seen: builder.last_seen,
                samples: builder.samples,
                first_price: builder.first_price,
                min_price: builder.min_price,
                max_price: builder.max_price,
                max_return_from_first_pct: if builder.first_price > 0.0 {
                    (builder.max_price / builder.first_price - 1.0) * 100.0
                } else {
                    0.0
                },
                max_forward_return_pct: builder.max_forward_return_pct,
                min_mcap: builder.min_mcap,
                max_mcap: builder.max_mcap,
                traded_profiles,
            }
        })
        .collect::<Vec<_>>();
    paths.sort_by(|left, right| {
        right
            .max_forward_return_pct
            .total_cmp(&left.max_forward_return_pct)
    });
    Ok(paths)
}

fn write_observed_universe_csv(config: &Config, paths: &[ObservedPath]) -> Result<()> {
    let mut output = String::from(
        "mint,symbol,first_seen,last_seen,samples,first_price,min_price,max_price,max_return_from_first_pct,max_forward_return_pct,min_mcap_usd,max_mcap_usd,traded_profiles\n",
    );
    for path in paths {
        let profiles = path
            .traded_profiles
            .iter()
            .map(|id| profile_name(config, *id))
            .collect::<Vec<_>>()
            .join("|");
        output.push_str(&format!(
            "{},{},{},{},{},{:.12},{:.12},{:.12},{:.6},{:.6},{:.2},{:.2},{}\n",
            csv_escape(&path.mint),
            csv_escape(&path.symbol),
            path.first_seen,
            path.last_seen,
            path.samples,
            path.first_price,
            path.min_price,
            path.max_price,
            path.max_return_from_first_pct,
            path.max_forward_return_pct,
            path.min_mcap,
            path.max_mcap,
            csv_escape(&profiles),
        ));
    }
    atomic_write(&config.report_dir.join("observed_universe.csv"), &output)
}

fn write_missed_runner_rejections(
    storage: &Storage,
    config: &Config,
    paths: &[ObservedPath],
) -> Result<()> {
    let minimum_runner = config
        .runner_thresholds_pct
        .first()
        .copied()
        .unwrap_or(20.0);
    let runners = paths
        .iter()
        .filter(|path| path.max_forward_return_pct >= minimum_runner)
        .map(|path| (path.mint.clone(), path))
        .collect::<HashMap<_, _>>();
    let mut rejection_counts: HashMap<(String, u32), (u64, BTreeMap<String, u64>)> = HashMap::new();
    let mut statement = storage.connection().prepare(
        "SELECT mint,profile_id,rejection_reasons
         FROM entry_evaluations WHERE run_id=?1 AND qualifies=0",
    )?;
    let rows = statement.query_map(params![storage.run_id], |row| {
        Ok((
            row.get::<_, String>(0)?,
            row.get::<_, i64>(1)? as u32,
            row.get::<_, String>(2)?,
        ))
    })?;
    for row in rows {
        let (mint, profile, reasons) = row?;
        if !runners.contains_key(&mint) {
            continue;
        }
        let (evaluations, counts) = rejection_counts.entry((mint, profile)).or_default();
        *evaluations += 1;
        for reason in reasons.split('|').filter(|reason| !reason.is_empty()) {
            *counts.entry(reason.to_owned()).or_default() += 1;
        }
    }

    let mut output = String::from(
        "mint,symbol,max_forward_return_pct,profile_id,profile,evaluations,top_rejection_reasons\n",
    );
    for path in runners.values() {
        for profile in &config.entry_profiles {
            if path.traded_profiles.contains(&profile.id) {
                continue;
            }
            let (evaluations, counts) = rejection_counts
                .get(&(path.mint.clone(), profile.id))
                .cloned()
                .unwrap_or_default();
            let mut ranked = counts.into_iter().collect::<Vec<_>>();
            ranked.sort_by(|left, right| right.1.cmp(&left.1));
            let reasons = ranked
                .into_iter()
                .map(|(reason, count)| format!("{reason}:{count}"))
                .collect::<Vec<_>>()
                .join("|");
            output.push_str(&format!(
                "{},{},{:.6},{},{},{},{}\n",
                csv_escape(&path.mint),
                csv_escape(&path.symbol),
                path.max_forward_return_pct,
                profile.id,
                profile.name,
                evaluations,
                csv_escape(&reasons),
            ));
        }
    }
    atomic_write(
        &config.report_dir.join("missed_runner_rejections.csv"),
        &output,
    )
}

fn profile_name(config: &Config, id: u32) -> &str {
    config
        .entry_profiles
        .iter()
        .find(|profile| profile.id == id)
        .map(|profile| profile.name)
        .unwrap_or("unknown")
}

fn sql_csv_field(row: &rusqlite::Row<'_>, index: usize) -> rusqlite::Result<String> {
    use rusqlite::types::ValueRef;
    Ok(match row.get_ref(index)? {
        ValueRef::Null => String::new(),
        ValueRef::Integer(value) => value.to_string(),
        ValueRef::Real(value) => format!("{value:.12}"),
        ValueRef::Text(value) => csv_escape(&String::from_utf8_lossy(value)),
        ValueRef::Blob(_) => String::new(),
    })
}

fn csv_escape(value: &str) -> String {
    if value.contains(',') || value.contains('"') || value.contains('\n') || value.contains('\r') {
        format!("\"{}\"", value.replace('"', "\"\""))
    } else {
        value.to_owned()
    }
}

fn atomic_write(path: &Path, contents: &str) -> Result<()> {
    let temporary = temporary_path(path);
    fs::write(&temporary, contents)
        .with_context(|| format!("failed to write {}", temporary.display()))?;
    fs::rename(&temporary, path)
        .with_context(|| format!("failed to replace {}", path.display()))?;
    Ok(())
}

fn temporary_path(path: &Path) -> PathBuf {
    let mut name = path.as_os_str().to_owned();
    name.push(".tmp");
    PathBuf::from(name)
}

fn scalar_u64(connection: &rusqlite::Connection, sql: &str, run_id: i64) -> Result<u64> {
    Ok(connection.query_row(sql, params![run_id], |row| row.get::<_, i64>(0))? as u64)
}

fn count_candidates(
    connection: &rusqlite::Connection,
    run_id: i64,
    profile_id: u32,
    status: Option<&str>,
) -> Result<u64> {
    let count = if let Some(status) = status {
        connection.query_row(
            "SELECT COUNT(*) FROM candidate_episodes
             WHERE run_id=?1 AND promotion_window=?2 AND status=?3",
            params![run_id, profile_id as i64, status],
            |row| row.get::<_, i64>(0),
        )?
    } else {
        connection.query_row(
            "SELECT COUNT(*) FROM candidate_episodes
             WHERE run_id=?1 AND promotion_window=?2",
            params![run_id, profile_id as i64],
            |row| row.get::<_, i64>(0),
        )?
    };
    Ok(count as u64)
}

fn pct(numerator: u64, denominator: u64) -> f64 {
    if denominator == 0 {
        0.0
    } else {
        numerator as f64 / denominator as f64 * 100.0
    }
}

fn duration(seconds: i64) -> String {
    let seconds = seconds.max(0);
    format!(
        "{}h {:02}m {:02}s",
        seconds / 3600,
        (seconds % 3600) / 60,
        seconds % 60
    )
}
