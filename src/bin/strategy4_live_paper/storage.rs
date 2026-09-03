use std::path::Path;

use anyhow::{Context, Result};
use chrono::{DateTime, Utc};
use kill_trenches::bundle_fingerprint::BundleFingerprint;
use rusqlite::{Connection, OptionalExtension, params};

use crate::{
    engine::FlowMetrics, graduations::GraduateEvent, helius::ExactFlowEvent, model::TokenSnapshot,
};

pub struct Storage {
    connection: Connection,
    pub run_id: i64,
}

#[derive(Clone, Copy, Debug)]
pub struct PaperAccount {
    pub starting_balance_usd: f64,
    pub realized_pnl_usd: f64,
    pub open_deployed_usd: f64,
}

impl PaperAccount {
    pub fn available_cash_usd(self) -> f64 {
        self.starting_balance_usd + self.realized_pnl_usd - self.open_deployed_usd
    }
}

pub struct ClosedTrade<'a> {
    pub trade_id: i64,
    pub closed_at: DateTime<Utc>,
    pub exit_price: f64,
    pub high_price: f64,
    pub gross_return_pct: f64,
    pub net_return_pct: f64,
    pub pnl_usd: f64,
    pub reason: &'a str,
}

#[derive(Clone, Debug)]
pub struct LatestClosedTrade {
    pub exit_reason: Option<String>,
    pub entry_price: f64,
    pub high_price: Option<f64>,
    pub notional_usd: f64,
}

pub struct EntryEvaluationRecord<'a> {
    pub pulse: u64,
    pub observed_at: DateTime<Utc>,
    pub profile_id: u32,
    pub profile_name: &'a str,
    pub token: &'a TokenSnapshot,
    pub qualifies: bool,
    pub minimum_buy_usd: f64,
    pub metrics: &'a FlowMetrics,
    pub rejection_reasons: &'a [&'static str],
}

#[derive(Clone, Debug)]
pub struct OpenCollectionCampaign {
    pub id: i64,
    pub mint: String,
    pub last_seen_at: DateTime<Utc>,
    pub last_fresh_activity_at: DateTime<Utc>,
    pub below_gate_since: Option<DateTime<Utc>>,
}

#[derive(Clone, Debug)]
pub struct ActivePumpfunGraduate {
    pub mint: String,
    pub pool: String,
    pub quote_mint: String,
    pub token_supply: f64,
    pub expires_at: DateTime<Utc>,
}

impl Storage {
    pub(crate) fn connection(&self) -> &Connection {
        &self.connection
    }

    pub fn open(path: &Path, config_description: &str, starting_balance_usd: f64) -> Result<Self> {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)
                .with_context(|| format!("failed to create {}", parent.display()))?;
        }
        let connection =
            Connection::open(path).with_context(|| format!("failed to open {}", path.display()))?;
        connection.pragma_update(None, "journal_mode", "WAL")?;
        connection.pragma_update(None, "synchronous", "NORMAL")?;
        connection.pragma_update(None, "foreign_keys", "ON")?;
        connection.execute_batch(SCHEMA)?;
        ensure_fingerprint_columns(&connection)?;
        ensure_partial_trade_columns(&connection)?;
        ensure_candidate_campaign_columns(&connection)?;
        ensure_discovery_columns(&connection)?;
        ensure_quarantine_columns(&connection)?;
        connection.execute(
            "INSERT INTO runs(started_at, status, config) VALUES (?1, 'running', ?2)",
            params![Utc::now().to_rfc3339(), config_description],
        )?;
        let run_id = connection.last_insert_rowid();
        connection.execute(
            "INSERT INTO paper_accounts(run_id, starting_balance_usd) VALUES (?1, ?2)",
            params![run_id, starting_balance_usd],
        )?;
        Ok(Self { connection, run_id })
    }

    pub fn paper_account(&self) -> Result<PaperAccount> {
        self.connection
            .query_row(
                "SELECT pa.starting_balance_usd,
                        COALESCE(SUM(CASE WHEN pt.status='closed' THEN pt.pnl_usd ELSE pt.partial_realized_pnl_usd END),0),
                        COALESCE(SUM(CASE WHEN pt.status='open' THEN pt.open_notional_usd ELSE 0 END),0)
                 FROM paper_accounts pa
                 LEFT JOIN paper_trades pt ON pt.run_id=pa.run_id
                 WHERE pa.run_id=?1
                 GROUP BY pa.run_id,pa.starting_balance_usd",
                params![self.run_id],
                |row| {
                    Ok(PaperAccount {
                        starting_balance_usd: row.get(0)?,
                        realized_pnl_usd: row.get(1)?,
                        open_deployed_usd: row.get(2)?,
                    })
                },
            )
            .context("paper account is missing for current run")
    }

    pub fn record_radar_pulse(
        &mut self,
        pulse: u64,
        captured_at: DateTime<Utc>,
        tokens: &[TokenSnapshot],
    ) -> Result<()> {
        let transaction = self.connection.transaction()?;
        transaction.execute(
            "INSERT INTO radar_pulses(run_id, pulse, captured_at, token_count)
             VALUES (?1, ?2, ?3, ?4)",
            params![
                self.run_id,
                pulse as i64,
                captured_at.to_rfc3339(),
                tokens.len() as i64
            ],
        )?;
        let pulse_id = transaction.last_insert_rowid();
        {
            let mut statement = transaction.prepare_cached(
                "INSERT INTO radar_observations(
                    pulse_id, rank, discovery_source, mint, symbol, price_usd, mcap_usd, fdv_usd,
                    liquidity_usd, organic_score, is_sus, price_change_5m_pct,
                    volume_change_5m_pct, buy_volume_5m_usd, sell_volume_5m_usd,
                    buy_organic_volume_5m_usd, sell_organic_volume_5m_usd,
                    traders_5m, organic_buyers_5m, net_buyers_5m
                 ) VALUES (
                    ?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12,
                    ?13, ?14, ?15, ?16, ?17, ?18, ?19, ?20
                 )",
            )?;
            for (index, token) in tokens.iter().enumerate() {
                let stats = token.stats5m.as_ref();
                statement.execute(params![
                    pulse_id,
                    (index + 1) as i64,
                    token.discovery_source,
                    token.id,
                    token.symbol,
                    token.usd_price,
                    token.mcap,
                    token.fdv,
                    token.liquidity,
                    token.organic_score,
                    token.audit.as_ref().and_then(|audit| audit.is_sus),
                    stats.and_then(|stats| stats.price_change),
                    stats.and_then(|stats| stats.volume_change),
                    stats.and_then(|stats| stats.buy_volume),
                    stats.and_then(|stats| stats.sell_volume),
                    stats.and_then(|stats| stats.buy_organic_volume),
                    stats.and_then(|stats| stats.sell_organic_volume),
                    stats
                        .and_then(|stats| stats.num_traders)
                        .map(|value| value as i64),
                    stats
                        .and_then(|stats| stats.num_organic_buyers)
                        .map(|value| value as i64),
                    stats.and_then(|stats| stats.num_net_buyers),
                ])?;
            }
        }
        transaction.commit()?;
        Ok(())
    }

    pub fn record_coin_observations(
        &mut self,
        captured_at: DateTime<Utc>,
        source: &str,
        tokens: &[TokenSnapshot],
    ) -> Result<()> {
        if tokens.is_empty() {
            return Ok(());
        }
        let transaction = self.connection.transaction()?;
        {
            let mut statement = transaction.prepare_cached(
                "INSERT INTO coin_observations(
                    run_id, observed_at, source, mint, symbol, price_usd, mcap_usd,
                    liquidity_usd, buy_volume_5m_usd, sell_volume_5m_usd,
                    price_change_5m_pct
                 ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)",
            )?;
            for token in tokens {
                let stats = token.stats5m.as_ref();
                statement.execute(params![
                    self.run_id,
                    captured_at.to_rfc3339(),
                    source,
                    token.id,
                    token.symbol,
                    token.usd_price,
                    token.mcap.or(token.fdv),
                    token.liquidity,
                    stats.and_then(|stats| stats.buy_volume),
                    stats.and_then(|stats| stats.sell_volume),
                    stats.and_then(|stats| stats.price_change),
                ])?;
            }
        }
        transaction.commit()?;
        Ok(())
    }

    pub fn helius_observation(
        &self,
        captured_at: DateTime<Utc>,
        token: &TokenSnapshot,
    ) -> Result<()> {
        self.connection.execute(
            "INSERT INTO coin_observations(
                run_id, observed_at, source, mint, symbol, price_usd, mcap_usd,
                liquidity_usd, buy_volume_5m_usd, sell_volume_5m_usd,
                price_change_5m_pct
             ) VALUES (?1, ?2, 'helius', ?3, ?4, ?5, ?6, ?7, NULL, NULL, NULL)",
            params![
                self.run_id,
                captured_at.to_rfc3339(),
                token.id,
                token.symbol,
                token.usd_price,
                token.mcap.or(token.fdv),
                token.liquidity,
            ],
        )?;
        Ok(())
    }

    pub fn event(
        &self,
        pulse: u64,
        at: DateTime<Utc>,
        window: u32,
        token: &TokenSnapshot,
        event: &str,
        detail: &str,
    ) -> Result<()> {
        self.connection.execute(
            "INSERT INTO worker_events(
                run_id, pulse, observed_at, promotion_window, mint, symbol, event, detail
             ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
            params![
                self.run_id,
                pulse as i64,
                at.to_rfc3339(),
                window as i64,
                token.id,
                token.symbol,
                event,
                detail,
            ],
        )?;
        Ok(())
    }

    pub fn open_candidate_episode(
        &self,
        pulse: u64,
        promoted_at: DateTime<Utc>,
        window: u32,
        rank: usize,
        token: &TokenSnapshot,
    ) -> Result<i64> {
        let stats = token.stats5m.as_ref();
        let price = token.usd_price;
        self.connection.execute(
            "INSERT INTO candidate_episodes(
                run_id, promotion_window, discovery_source, mint, symbol, promoted_pulse, promoted_at,
                promotion_rank, promoted_price_usd, promoted_mcap_usd,
                promoted_liquidity_usd, promoted_volume_5m_usd,
                promoted_buy_sell_ratio, promoted_price_change_5m_pct,
                status, observations, qualifying_observations, min_price_usd,
                max_price_usd, max_mcap_usd, max_volume_5m_usd,
                fingerprint_status
             ) VALUES (
                ?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14,
                'active', 0, 0, ?9, ?9, ?10, ?12, 'not_collected'
             )",
            params![
                self.run_id,
                window as i64,
                token.discovery_source,
                token.id,
                token.symbol,
                pulse as i64,
                promoted_at.to_rfc3339(),
                rank as i64,
                price,
                token.mcap.or(token.fdv),
                token.liquidity,
                token.total_volume_5m(),
                finite_or_none(token.buy_sell_ratio()),
                stats.and_then(|stats| stats.price_change),
            ],
        )?;
        Ok(self.connection.last_insert_rowid())
    }

    pub fn open_collection_campaign(
        &self,
        mint: &str,
        opened_at: DateTime<Utc>,
        episode_id: i64,
    ) -> Result<i64> {
        let transaction = self.connection.unchecked_transaction()?;
        transaction.execute(
            "INSERT INTO collection_campaigns(
                opening_run_id,mint,opening_source,opened_at,observation_episode_id,last_seen_at,
                last_fresh_activity_at
             ) SELECT ?1,?2,discovery_source,?3,?4,?3,?3
               FROM candidate_episodes WHERE id=?4",
            params![self.run_id, mint, opened_at.to_rfc3339(), episode_id],
        )?;
        let campaign_id = transaction.last_insert_rowid();
        transaction.execute(
            "UPDATE candidate_episodes SET collection_campaign_id=?2
             WHERE id=?1",
            params![episode_id, campaign_id],
        )?;
        transaction.commit()?;
        Ok(campaign_id)
    }

    pub fn record_pumpfun_graduate(
        &self,
        event: &GraduateEvent,
        observed_at: DateTime<Utc>,
        watch_duration: std::time::Duration,
        token_supply: f64,
    ) -> Result<DateTime<Utc>> {
        let graduated_at =
            DateTime::from_timestamp(event.graduated_epoch, 0).unwrap_or(observed_at);
        let expires_at = graduated_at
            + chrono::Duration::from_std(watch_duration)
                .unwrap_or_else(|_| chrono::Duration::hours(24));
        self.connection.execute(
            "INSERT INTO pumpfun_graduates(
                mint,pool,bonding_curve,quote_mint,graduated_at,expires_at,
                signature,slot,token_supply,first_seen_at,last_seen_at
             ) VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?10)
             ON CONFLICT(mint) DO UPDATE SET
                pool=excluded.pool,bonding_curve=excluded.bonding_curve,
                quote_mint=excluded.quote_mint,graduated_at=excluded.graduated_at,
                expires_at=excluded.expires_at,signature=excluded.signature,
                slot=excluded.slot,token_supply=excluded.token_supply,
                last_seen_at=excluded.last_seen_at",
            params![
                event.mint,
                event.pool,
                event.bonding_curve,
                event.quote_mint,
                graduated_at.to_rfc3339(),
                expires_at.to_rfc3339(),
                event.signature,
                event.slot as i64,
                token_supply,
                observed_at.to_rfc3339(),
            ],
        )?;
        Ok(expires_at)
    }

    pub fn load_active_pumpfun_graduates(
        &self,
        now: DateTime<Utc>,
    ) -> Result<Vec<ActivePumpfunGraduate>> {
        let mut statement = self.connection.prepare(
            "SELECT mint,pool,quote_mint,token_supply,expires_at FROM pumpfun_graduates
             WHERE expires_at>?1 ORDER BY graduated_at,mint",
        )?;
        statement
            .query_map([now.to_rfc3339()], |row| {
                let value: String = row.get(4)?;
                let expires_at = DateTime::parse_from_rfc3339(&value)
                    .map(|timestamp| timestamp.with_timezone(&Utc))
                    .map_err(|error| {
                        rusqlite::Error::FromSqlConversionFailure(
                            value.len(),
                            rusqlite::types::Type::Text,
                            Box::new(error),
                        )
                    })?;
                Ok(ActivePumpfunGraduate {
                    mint: row.get(0)?,
                    pool: row.get(1)?,
                    quote_mint: row.get(2)?,
                    token_supply: row.get(3)?,
                    expires_at,
                })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()
            .context("failed to load active Pump.fun graduate watches")
    }

    pub fn record_graduate_gate_snapshot(
        &self,
        pulse: u64,
        captured_at: DateTime<Utc>,
        token: &TokenSnapshot,
    ) -> Result<()> {
        let stats = token.stats5m.as_ref();
        self.connection.execute(
            "INSERT INTO graduate_gate_snapshots(
                run_id,pulse,captured_at,mint,price_usd,mcap_usd,liquidity_usd,
                buy_volume_5m_usd,sell_volume_5m_usd,price_change_5m_pct,
                buy_count_5m
             ) VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11)",
            params![
                self.run_id,
                pulse as i64,
                captured_at.to_rfc3339(),
                token.id,
                token.usd_price,
                token.mcap,
                token.liquidity,
                stats.and_then(|value| value.buy_volume),
                stats.and_then(|value| value.sell_volume),
                stats.and_then(|value| value.price_change),
                stats
                    .and_then(|value| value.num_buys)
                    .map(|value| value as i64),
            ],
        )?;
        Ok(())
    }

    pub fn load_open_collection_campaigns(&self) -> Result<Vec<OpenCollectionCampaign>> {
        let mut statement = self.connection.prepare(
            "SELECT id,mint,last_seen_at,last_fresh_activity_at,below_gate_since
             FROM collection_campaigns WHERE ended_at IS NULL ORDER BY id",
        )?;
        statement
            .query_map([], |row| {
                let parse = |value: String| {
                    DateTime::parse_from_rfc3339(&value)
                        .map(|timestamp| timestamp.with_timezone(&Utc))
                        .map_err(|error| {
                            rusqlite::Error::FromSqlConversionFailure(
                                value.len(),
                                rusqlite::types::Type::Text,
                                Box::new(error),
                            )
                        })
                };
                let below: Option<String> = row.get(4)?;
                Ok(OpenCollectionCampaign {
                    id: row.get(0)?,
                    mint: row.get(1)?,
                    last_seen_at: parse(row.get(2)?)?,
                    last_fresh_activity_at: parse(row.get(3)?)?,
                    below_gate_since: below.map(parse).transpose()?,
                })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()
            .context("failed to load open collection campaigns")
    }

    pub fn load_pending_outcome_watches(
        &self,
        now: DateTime<Utc>,
    ) -> Result<Vec<(String, DateTime<Utc>)>> {
        let cutoff = now - chrono::Duration::minutes(30);
        let mut statement = self.connection.prepare(
            "SELECT mint, MAX(ended_at) FROM candidate_episodes
             WHERE status IN ('observation_complete','quarantined_obvious_churn')
               AND ended_at>?1
             GROUP BY mint",
        )?;
        statement
            .query_map([cutoff.to_rfc3339()], |row| {
                let mint: String = row.get(0)?;
                let value: String = row.get(1)?;
                let ended_at = DateTime::parse_from_rfc3339(&value)
                    .map(|timestamp| timestamp.with_timezone(&Utc))
                    .map_err(|error| {
                        rusqlite::Error::FromSqlConversionFailure(
                            value.len(),
                            rusqlite::types::Type::Text,
                            Box::new(error),
                        )
                    })?;
                Ok((mint, ended_at + chrono::Duration::minutes(30)))
            })?
            .filter_map(|row| match row {
                Ok((mint, until)) if until > now => Some(Ok((mint, until))),
                Ok(_) => None,
                Err(error) => Some(Err(error)),
            })
            .collect::<rusqlite::Result<Vec<_>>>()
            .context("failed to load pending outcome watches")
    }

    pub fn update_collection_campaign(
        &self,
        campaign_id: i64,
        last_seen_at: DateTime<Utc>,
        last_fresh_activity_at: DateTime<Utc>,
        below_gate_since: Option<DateTime<Utc>>,
    ) -> Result<()> {
        self.connection.execute(
            "UPDATE collection_campaigns SET
                last_seen_at=?2,last_fresh_activity_at=?3,below_gate_since=?4
             WHERE id=?1 AND ended_at IS NULL",
            params![
                campaign_id,
                last_seen_at.to_rfc3339(),
                last_fresh_activity_at.to_rfc3339(),
                below_gate_since.map(|value| value.to_rfc3339()),
            ],
        )?;
        Ok(())
    }

    pub fn close_collection_campaign(
        &self,
        campaign_id: i64,
        ended_at: DateTime<Utc>,
        reason: &str,
    ) -> Result<()> {
        self.connection.execute(
            "UPDATE collection_campaigns SET ended_at=?2,end_reason=?3
             WHERE id=?1 AND ended_at IS NULL",
            params![campaign_id, ended_at.to_rfc3339(), reason],
        )?;
        Ok(())
    }

    pub fn mark_candidate_fingerprint_pending(&self, episode_id: i64) -> Result<()> {
        self.connection.execute(
            "UPDATE candidate_episodes SET
                fingerprint_status='pending', fingerprint_error=NULL
             WHERE id=?1 AND run_id=?2",
            params![episode_id, self.run_id],
        )?;
        Ok(())
    }

    pub fn record_candidate_fingerprint(
        &self,
        episode_id: i64,
        fingerprint: &BundleFingerprint,
    ) -> Result<()> {
        let runtime_ms = i64::try_from(fingerprint.runtime_ms).unwrap_or(i64::MAX);
        let observed_seconds = fingerprint.early_window_observed_seconds;
        let complete = i64::from(fingerprint.early_window_complete);
        let truncated = i64::from(fingerprint.early_accounts_truncated);
        let fingerprinted_at = Utc::now().to_rfc3339();
        let transaction = self.connection.unchecked_transaction()?;
        transaction.execute(
            "UPDATE candidate_episodes SET
                fingerprint_status='complete', fingerprint_error=NULL,
                fingerprinted_at=?2, initial_bundled_supply_pct=?3,
                early_cohort_supply_pct=?4, remaining_bundled_supply_pct=?5,
                bundle_retention_pct=?6, fingerprint_runtime_ms=?7,
                fingerprint_observed_seconds=?8, fingerprint_window_complete=?9,
                fingerprint_accounts_truncated=?10
             WHERE id=?1 AND run_id=?11",
            params![
                episode_id,
                fingerprinted_at,
                fingerprint.bundled_supply_pct,
                fingerprint.early_cohort_supply_pct,
                fingerprint.early_cohort_remaining_supply_pct,
                fingerprint.early_cohort_retention_pct,
                runtime_ms,
                observed_seconds,
                complete,
                truncated,
                self.run_id,
            ],
        )?;
        transaction.execute(
            "UPDATE paper_trades SET
                initial_bundled_supply_pct=?2, early_cohort_supply_pct=?3,
                remaining_bundled_supply_pct=?4, bundle_retention_pct=?5,
                fingerprint_runtime_ms=?6, fingerprint_window_complete=?7,
                fingerprint_accounts_truncated=?8
             WHERE candidate_episode_id=?1 AND run_id=?9",
            params![
                episode_id,
                fingerprint.bundled_supply_pct,
                fingerprint.early_cohort_supply_pct,
                fingerprint.early_cohort_remaining_supply_pct,
                fingerprint.early_cohort_retention_pct,
                runtime_ms,
                complete,
                truncated,
                self.run_id,
            ],
        )?;
        transaction.commit()?;
        Ok(())
    }

    pub fn record_candidate_fingerprint_error(&self, episode_id: i64, detail: &str) -> Result<()> {
        self.connection.execute(
            "UPDATE candidate_episodes SET
                fingerprint_status='error', fingerprint_error=?2,
                fingerprinted_at=?3
             WHERE id=?1 AND run_id=?4",
            params![episode_id, detail, Utc::now().to_rfc3339(), self.run_id],
        )?;
        Ok(())
    }

    pub fn update_candidate_episode(
        &self,
        episode_id: i64,
        token: &TokenSnapshot,
        qualifying: bool,
    ) -> Result<()> {
        self.connection.execute(
            "UPDATE candidate_episodes SET
                observations = observations + 1,
                qualifying_observations = qualifying_observations + ?2,
                min_price_usd = CASE
                    WHEN ?3 IS NULL THEN min_price_usd
                    WHEN min_price_usd IS NULL OR ?3 < min_price_usd THEN ?3
                    ELSE min_price_usd END,
                max_price_usd = CASE
                    WHEN ?3 IS NULL THEN max_price_usd
                    WHEN max_price_usd IS NULL OR ?3 > max_price_usd THEN ?3
                    ELSE max_price_usd END,
                max_mcap_usd = MAX(COALESCE(max_mcap_usd, 0), COALESCE(?4, 0)),
                max_volume_5m_usd = MAX(COALESCE(max_volume_5m_usd, 0), ?5)
             WHERE id = ?1",
            params![
                episode_id,
                qualifying,
                token.usd_price,
                token.mcap.or(token.fdv),
                token.total_volume_5m(),
            ],
        )?;
        Ok(())
    }

    pub fn finish_candidate_episode(
        &self,
        episode_id: i64,
        status: &str,
        ended_at: DateTime<Utc>,
        trade_id: Option<i64>,
    ) -> Result<()> {
        self.connection.execute(
            "UPDATE candidate_episodes
             SET status = ?2, ended_at = ?3, trade_id = ?4
             WHERE id = ?1",
            params![episode_id, status, ended_at.to_rfc3339(), trade_id],
        )?;
        Ok(())
    }

    pub fn quarantine_candidate_episode(
        &self,
        episode_id: i64,
        ended_at: DateTime<Utc>,
        reason: &str,
    ) -> Result<()> {
        self.connection.execute(
            "UPDATE candidate_episodes
             SET status='quarantined_obvious_churn', ended_at=?2,
                 quarantine_reason=?3
             WHERE id=?1",
            params![episode_id, ended_at.to_rfc3339(), reason],
        )?;
        Ok(())
    }

    pub fn worker_observation(
        &self,
        pulse: u64,
        at: DateTime<Utc>,
        window: u32,
        state: &str,
        qualifying: bool,
        token: &TokenSnapshot,
    ) -> Result<()> {
        let stats = token.stats5m.as_ref();
        self.connection.execute(
            "INSERT INTO worker_observations(
                run_id, pulse, observed_at, promotion_window, state, qualifying,
                mint, symbol, price_usd, mcap_usd, fdv_usd, liquidity_usd,
                organic_score, is_sus, price_change_5m_pct, volume_change_5m_pct,
                buy_volume_5m_usd, sell_volume_5m_usd, buy_organic_volume_5m_usd,
                sell_organic_volume_5m_usd, traders_5m, organic_buyers_5m,
                net_buyers_5m
             ) VALUES (
                ?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13,
                ?14, ?15, ?16, ?17, ?18, ?19, ?20, ?21, ?22, ?23
             )",
            params![
                self.run_id,
                pulse as i64,
                at.to_rfc3339(),
                window as i64,
                state,
                qualifying,
                token.id,
                token.symbol,
                token.usd_price,
                token.mcap,
                token.fdv,
                token.liquidity,
                token.organic_score,
                token.audit.as_ref().and_then(|audit| audit.is_sus),
                stats.and_then(|stats| stats.price_change),
                stats.and_then(|stats| stats.volume_change),
                stats.and_then(|stats| stats.buy_volume),
                stats.and_then(|stats| stats.sell_volume),
                stats.and_then(|stats| stats.buy_organic_volume),
                stats.and_then(|stats| stats.sell_organic_volume),
                stats
                    .and_then(|stats| stats.num_traders)
                    .map(|value| value as i64),
                stats
                    .and_then(|stats| stats.num_organic_buyers)
                    .map(|value| value as i64),
                stats.and_then(|stats| stats.num_net_buyers),
            ],
        )?;
        Ok(())
    }

    pub fn entry_evaluation(&self, record: EntryEvaluationRecord<'_>) -> Result<()> {
        self.connection.execute(
            "INSERT INTO entry_evaluations(
                run_id, pulse, observed_at, profile_id, profile_name, mint, symbol,
                qualifies, minimum_buy_usd, exact_buy_usd, exact_sell_usd,
                buy_share, largest_buy_share, active_buckets, history_seconds,
                price_return_pct, runup_from_low_pct, rejection_reasons
             ) VALUES (
                ?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13,
                ?14, ?15, ?16, ?17, ?18
             )",
            params![
                self.run_id,
                record.pulse as i64,
                record.observed_at.to_rfc3339(),
                record.profile_id as i64,
                record.profile_name,
                record.token.id,
                record.token.symbol,
                record.qualifies,
                record.minimum_buy_usd,
                record.metrics.buy_usd,
                record.metrics.sell_usd,
                record.metrics.buy_share,
                record.metrics.largest_buy_share,
                record.metrics.active_buckets as i64,
                record.metrics.history_seconds,
                record.metrics.price_return_pct,
                record.metrics.runup_from_low_pct,
                record.rejection_reasons.join("|"),
            ],
        )?;
        Ok(())
    }

    pub fn flow_status(&self, mint: &str, ready: bool, detail: &str) -> Result<()> {
        self.connection.execute(
            "INSERT INTO exact_flow_status(run_id, observed_at, mint, ready, detail)
             VALUES (?1, ?2, ?3, ?4, ?5)",
            params![self.run_id, Utc::now().to_rfc3339(), mint, ready, detail],
        )?;
        Ok(())
    }

    pub fn exact_flow_event(&self, event: &ExactFlowEvent) -> Result<()> {
        self.connection.execute(
            "INSERT OR IGNORE INTO exact_flow_events(
                run_id, observed_at, mint, signature, slot, side, token_amount,
                price_usd, notional_usd
             ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            params![
                self.run_id,
                event.observed_at.to_rfc3339(),
                event.mint,
                event.signature,
                event.slot as i64,
                if event.buy { "buy" } else { "sell" },
                event.token_amount,
                event.price_usd,
                event.notional_usd,
            ],
        )?;
        Ok(())
    }

    pub fn open_trade(
        &self,
        pulse: u64,
        opened_at: DateTime<Utc>,
        window: u32,
        token: &TokenSnapshot,
        entry_price: f64,
        notional_usd: f64,
    ) -> Result<i64> {
        let fingerprint = self
            .connection
            .query_row(
                "SELECT id, initial_bundled_supply_pct, early_cohort_supply_pct,
                        remaining_bundled_supply_pct, bundle_retention_pct,
                        fingerprint_runtime_ms, fingerprint_window_complete,
                        fingerprint_accounts_truncated
                 FROM candidate_episodes
                 WHERE run_id=?1 AND mint=?2
                 ORDER BY id DESC LIMIT 1",
                params![self.run_id, token.id],
                |row| {
                    Ok((
                        row.get::<_, i64>(0)?,
                        row.get::<_, Option<f64>>(1)?,
                        row.get::<_, Option<f64>>(2)?,
                        row.get::<_, Option<f64>>(3)?,
                        row.get::<_, Option<f64>>(4)?,
                        row.get::<_, Option<i64>>(5)?,
                        row.get::<_, Option<i64>>(6)?,
                        row.get::<_, Option<i64>>(7)?,
                    ))
                },
            )
            .optional()?;
        let (episode_id, initial, cohort, remaining, retention, runtime, complete, truncated) =
            fingerprint.unwrap_or((0, None, None, None, None, None, None, None));
        self.connection.execute(
            "INSERT INTO paper_trades(
                run_id, promotion_window, mint, symbol, opened_pulse, opened_at,
                entry_price, notional_usd, open_notional_usd, entry_mcap_usd, entry_liquidity_usd,
                entry_volume_5m_usd, entry_organic_score, status,
                candidate_episode_id, initial_bundled_supply_pct,
                early_cohort_supply_pct, remaining_bundled_supply_pct,
                bundle_retention_pct, fingerprint_runtime_ms,
                fingerprint_window_complete, fingerprint_accounts_truncated
             ) VALUES (
                ?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?8, ?9, ?10, ?11, ?12, 'open',
                ?13, ?14, ?15, ?16, ?17, ?18, ?19, ?20
             )",
            params![
                self.run_id,
                window as i64,
                token.id,
                token.symbol,
                pulse as i64,
                opened_at.to_rfc3339(),
                entry_price,
                notional_usd,
                token.mcap.or(token.fdv),
                token.liquidity,
                token.total_volume_5m(),
                token.organic_score,
                (episode_id > 0).then_some(episode_id),
                initial,
                cohort,
                remaining,
                retention,
                runtime,
                complete,
                truncated,
            ],
        )?;
        Ok(self.connection.last_insert_rowid())
    }

    pub fn close_trade(&self, trade: ClosedTrade<'_>) -> Result<()> {
        self.connection.execute(
            "UPDATE paper_trades SET
                status = 'closed', closed_at = ?2, exit_price = ?3, high_price = ?4,
                gross_return_pct = ?5, net_return_pct = ?6, pnl_usd = ?7,
                exit_reason = ?8, open_notional_usd = 0
             WHERE id = ?1",
            params![
                trade.trade_id,
                trade.closed_at.to_rfc3339(),
                trade.exit_price,
                trade.high_price,
                trade.gross_return_pct,
                trade.net_return_pct,
                trade.pnl_usd,
                trade.reason,
            ],
        )?;
        Ok(())
    }

    pub fn scale_trade(&self, trade_id: i64, entry_price: f64, notional_usd: f64) -> Result<()> {
        self.connection.execute(
            "UPDATE paper_trades SET entry_price = ?2, notional_usd = ?3,
                    open_notional_usd = ?3
             WHERE id = ?1 AND status = 'open'",
            params![trade_id, entry_price, notional_usd],
        )?;
        Ok(())
    }

    pub fn record_partial_exit(
        &self,
        trade_id: i64,
        open_notional_usd: f64,
        partial_gross_pnl_usd: f64,
        partial_pnl_usd: f64,
        trimmed_at: DateTime<Utc>,
        trim_price: f64,
    ) -> Result<()> {
        self.connection.execute(
            "UPDATE paper_trades SET open_notional_usd=?2,
                    partial_realized_gross_pnl_usd=?3,
                    partial_realized_pnl_usd=?4,
                    profit_trimmed_at=?5, profit_trim_price=?6
             WHERE id=?1 AND status='open'",
            params![
                trade_id,
                open_notional_usd,
                partial_gross_pnl_usd,
                partial_pnl_usd,
                trimmed_at.to_rfc3339(),
                trim_price,
            ],
        )?;
        Ok(())
    }

    pub fn prune_radar_before(&self, cutoff: DateTime<Utc>) -> Result<usize> {
        Ok(self.connection.execute(
            "DELETE FROM radar_pulses WHERE captured_at < ?1",
            params![cutoff.to_rfc3339()],
        )?)
    }

    pub fn finish(&self, status: &str) -> Result<()> {
        self.connection.execute(
            "UPDATE runs SET stopped_at = ?2, status = ?3 WHERE id = ?1",
            params![self.run_id, Utc::now().to_rfc3339(), status],
        )?;
        Ok(())
    }

    pub fn finish_error(&self, detail: &str) -> Result<()> {
        let transaction = self.connection.unchecked_transaction()?;
        transaction.execute(
            "INSERT INTO run_errors(run_id, observed_at, detail) VALUES (?1, ?2, ?3)",
            params![self.run_id, Utc::now().to_rfc3339(), detail],
        )?;
        transaction.execute(
            "UPDATE runs SET stopped_at = ?2, status = 'error' WHERE id = ?1",
            params![self.run_id, Utc::now().to_rfc3339()],
        )?;
        transaction.commit()?;
        Ok(())
    }

    pub fn totals(&self, window: u32) -> Result<(u64, f64)> {
        self.connection
            .query_row(
                "SELECT COUNT(*), COALESCE(SUM(pnl_usd), 0)
                 FROM paper_trades
                 WHERE run_id = ?1 AND promotion_window = ?2 AND status = 'closed'",
                params![self.run_id, window as i64],
                |row| Ok((row.get::<_, i64>(0)? as u64, row.get(1)?)),
            )
            .optional()?
            .context("totals query returned no row")
    }

    pub fn latest_trade_exit_reason(&self, mint: &str) -> Result<Option<String>> {
        self.connection
            .query_row(
                "SELECT exit_reason FROM paper_trades
                 WHERE run_id=?1 AND mint=?2 AND status='closed'
                 ORDER BY closed_at DESC, id DESC LIMIT 1",
                params![self.run_id, mint],
                |row| row.get(0),
            )
            .optional()
            .context("failed to load latest trade exit reason")
    }

    pub fn latest_closed_trade(&self, mint: &str) -> Result<Option<LatestClosedTrade>> {
        self.connection
            .query_row(
                "SELECT exit_reason, entry_price, high_price, notional_usd FROM paper_trades
                 WHERE run_id=?1 AND mint=?2 AND status='closed'
                 ORDER BY closed_at DESC, id DESC LIMIT 1",
                params![self.run_id, mint],
                |row| {
                    Ok(LatestClosedTrade {
                        exit_reason: row.get(0)?,
                        entry_price: row.get(1)?,
                        high_price: row.get(2)?,
                        notional_usd: row.get(3)?,
                    })
                },
            )
            .optional()
            .context("failed to load latest closed trade")
    }
}

const SCHEMA: &str = r#"
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    stopped_at TEXT,
    status TEXT NOT NULL,
    config TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_accounts (
    run_id INTEGER PRIMARY KEY REFERENCES runs(id),
    starting_balance_usd REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS run_errors (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    observed_at TEXT NOT NULL,
    detail TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS radar_pulses (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    pulse INTEGER NOT NULL,
    captured_at TEXT NOT NULL,
    token_count INTEGER NOT NULL,
    UNIQUE(run_id, pulse)
);

CREATE TABLE IF NOT EXISTS radar_observations (
    pulse_id INTEGER NOT NULL REFERENCES radar_pulses(id) ON DELETE CASCADE,
    rank INTEGER NOT NULL,
    discovery_source TEXT NOT NULL DEFAULT 'jupiter',
    mint TEXT NOT NULL,
    symbol TEXT,
    price_usd REAL,
    mcap_usd REAL,
    fdv_usd REAL,
    liquidity_usd REAL,
    organic_score REAL,
    is_sus INTEGER,
    price_change_5m_pct REAL,
    volume_change_5m_pct REAL,
    buy_volume_5m_usd REAL,
    sell_volume_5m_usd REAL,
    buy_organic_volume_5m_usd REAL,
    sell_organic_volume_5m_usd REAL,
    traders_5m INTEGER,
    organic_buyers_5m INTEGER,
    net_buyers_5m INTEGER,
    PRIMARY KEY(pulse_id, rank)
);

CREATE INDEX IF NOT EXISTS radar_observations_mint_idx
    ON radar_observations(mint, pulse_id);

CREATE TABLE IF NOT EXISTS coin_observations (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    observed_at TEXT NOT NULL,
    source TEXT NOT NULL,
    mint TEXT NOT NULL,
    symbol TEXT,
    price_usd REAL,
    mcap_usd REAL,
    liquidity_usd REAL,
    buy_volume_5m_usd REAL,
    sell_volume_5m_usd REAL,
    price_change_5m_pct REAL
);

CREATE INDEX IF NOT EXISTS coin_observations_path_idx
    ON coin_observations(run_id, mint, observed_at);

CREATE TABLE IF NOT EXISTS worker_events (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    pulse INTEGER NOT NULL,
    observed_at TEXT NOT NULL,
    promotion_window INTEGER NOT NULL,
    mint TEXT NOT NULL,
    symbol TEXT,
    event TEXT NOT NULL,
    detail TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS worker_events_lookup_idx
    ON worker_events(run_id, promotion_window, mint, pulse);

CREATE TABLE IF NOT EXISTS worker_observations (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    pulse INTEGER NOT NULL,
    observed_at TEXT NOT NULL,
    promotion_window INTEGER NOT NULL,
    state TEXT NOT NULL,
    qualifying INTEGER NOT NULL,
    mint TEXT NOT NULL,
    symbol TEXT,
    price_usd REAL,
    mcap_usd REAL,
    fdv_usd REAL,
    liquidity_usd REAL,
    organic_score REAL,
    is_sus INTEGER,
    price_change_5m_pct REAL,
    volume_change_5m_pct REAL,
    buy_volume_5m_usd REAL,
    sell_volume_5m_usd REAL,
    buy_organic_volume_5m_usd REAL,
    sell_organic_volume_5m_usd REAL,
    traders_5m INTEGER,
    organic_buyers_5m INTEGER,
    net_buyers_5m INTEGER
);

CREATE INDEX IF NOT EXISTS worker_observations_lookup_idx
    ON worker_observations(run_id, promotion_window, mint, pulse);

CREATE TABLE IF NOT EXISTS entry_evaluations (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    pulse INTEGER NOT NULL,
    observed_at TEXT NOT NULL,
    profile_id INTEGER NOT NULL,
    profile_name TEXT NOT NULL,
    mint TEXT NOT NULL,
    symbol TEXT,
    qualifies INTEGER NOT NULL,
    minimum_buy_usd REAL NOT NULL,
    exact_buy_usd REAL NOT NULL,
    exact_sell_usd REAL NOT NULL,
    buy_share REAL NOT NULL,
    largest_buy_share REAL NOT NULL,
    active_buckets INTEGER NOT NULL,
    history_seconds REAL NOT NULL,
    price_return_pct REAL NOT NULL,
    runup_from_low_pct REAL NOT NULL,
    rejection_reasons TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS entry_evaluations_lookup_idx
    ON entry_evaluations(run_id, profile_id, mint, observed_at);

CREATE TABLE IF NOT EXISTS exact_flow_status (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    observed_at TEXT NOT NULL,
    mint TEXT NOT NULL,
    ready INTEGER NOT NULL,
    detail TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS exact_flow_events (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    observed_at TEXT NOT NULL,
    mint TEXT NOT NULL,
    signature TEXT NOT NULL,
    slot INTEGER NOT NULL,
    side TEXT NOT NULL,
    token_amount REAL NOT NULL,
    price_usd REAL NOT NULL,
    notional_usd REAL NOT NULL,
    UNIQUE(run_id, mint, signature)
);

CREATE INDEX IF NOT EXISTS exact_flow_events_window_idx
    ON exact_flow_events(run_id, mint, observed_at);

CREATE TABLE IF NOT EXISTS candidate_episodes (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    promotion_window INTEGER NOT NULL,
    discovery_source TEXT NOT NULL DEFAULT 'jupiter',
    mint TEXT NOT NULL,
    symbol TEXT,
    promoted_pulse INTEGER NOT NULL,
    promoted_at TEXT NOT NULL,
    ended_at TEXT,
    promotion_rank INTEGER NOT NULL,
    promoted_price_usd REAL,
    promoted_mcap_usd REAL,
    promoted_liquidity_usd REAL,
    promoted_volume_5m_usd REAL,
    promoted_buy_sell_ratio REAL,
    promoted_price_change_5m_pct REAL,
    status TEXT NOT NULL,
    observations INTEGER NOT NULL,
    qualifying_observations INTEGER NOT NULL,
    min_price_usd REAL,
    max_price_usd REAL,
    max_mcap_usd REAL,
    max_volume_5m_usd REAL,
    fingerprint_status TEXT NOT NULL DEFAULT 'not_collected',
    fingerprint_error TEXT,
    fingerprinted_at TEXT,
    initial_bundled_supply_pct REAL,
    early_cohort_supply_pct REAL,
    remaining_bundled_supply_pct REAL,
    bundle_retention_pct REAL,
    fingerprint_runtime_ms INTEGER,
    fingerprint_observed_seconds INTEGER,
    fingerprint_window_complete INTEGER,
    fingerprint_accounts_truncated INTEGER,
    collection_campaign_id INTEGER REFERENCES collection_campaigns(id),
    duplicate_of_episode_id INTEGER REFERENCES candidate_episodes(id),
    quarantine_reason TEXT,
    trade_id INTEGER REFERENCES paper_trades(id)
);

CREATE INDEX IF NOT EXISTS candidate_episodes_run_idx
    ON candidate_episodes(run_id, promotion_window, status);

CREATE TABLE IF NOT EXISTS collection_campaigns (
    id INTEGER PRIMARY KEY,
    opening_run_id INTEGER NOT NULL REFERENCES runs(id),
    mint TEXT NOT NULL,
    opening_source TEXT NOT NULL DEFAULT 'jupiter',
    opened_at TEXT NOT NULL,
    observation_episode_id INTEGER NOT NULL REFERENCES candidate_episodes(id),
    last_seen_at TEXT NOT NULL,
    last_fresh_activity_at TEXT NOT NULL,
    below_gate_since TEXT,
    ended_at TEXT,
    end_reason TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS collection_campaigns_one_open_idx
    ON collection_campaigns(mint) WHERE ended_at IS NULL;

CREATE TABLE IF NOT EXISTS pumpfun_graduates (
    mint TEXT PRIMARY KEY,
    pool TEXT NOT NULL,
    bonding_curve TEXT NOT NULL,
    quote_mint TEXT NOT NULL,
    graduated_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    signature TEXT NOT NULL,
    slot INTEGER NOT NULL,
    token_supply REAL NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS pumpfun_graduates_expiry_idx
    ON pumpfun_graduates(expires_at);

CREATE TABLE IF NOT EXISTS graduate_gate_snapshots (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    pulse INTEGER NOT NULL,
    captured_at TEXT NOT NULL,
    mint TEXT NOT NULL,
    price_usd REAL NOT NULL,
    mcap_usd REAL NOT NULL,
    liquidity_usd REAL NOT NULL,
    buy_volume_5m_usd REAL NOT NULL,
    sell_volume_5m_usd REAL NOT NULL,
    price_change_5m_pct REAL,
    buy_count_5m INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS graduate_gate_snapshots_mint_time_idx
    ON graduate_gate_snapshots(mint,captured_at);

CREATE TABLE IF NOT EXISTS paper_trades (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    promotion_window INTEGER NOT NULL,
    mint TEXT NOT NULL,
    symbol TEXT,
    opened_pulse INTEGER NOT NULL,
    opened_at TEXT NOT NULL,
    closed_at TEXT,
    entry_price REAL NOT NULL,
    exit_price REAL,
    high_price REAL,
    notional_usd REAL NOT NULL,
    open_notional_usd REAL NOT NULL DEFAULT 0,
    partial_realized_gross_pnl_usd REAL NOT NULL DEFAULT 0,
    partial_realized_pnl_usd REAL NOT NULL DEFAULT 0,
    profit_trimmed_at TEXT,
    profit_trim_price REAL,
    entry_mcap_usd REAL,
    entry_liquidity_usd REAL,
    entry_volume_5m_usd REAL,
    entry_organic_score REAL,
    gross_return_pct REAL,
    net_return_pct REAL,
    pnl_usd REAL,
    exit_reason TEXT,
    candidate_episode_id INTEGER REFERENCES candidate_episodes(id),
    initial_bundled_supply_pct REAL,
    early_cohort_supply_pct REAL,
    remaining_bundled_supply_pct REAL,
    bundle_retention_pct REAL,
    fingerprint_runtime_ms INTEGER,
    fingerprint_window_complete INTEGER,
    fingerprint_accounts_truncated INTEGER,
    status TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS paper_trades_run_idx
    ON paper_trades(run_id, promotion_window, status);
"#;

fn finite_or_none(value: f64) -> Option<f64> {
    value.is_finite().then_some(value)
}

fn ensure_fingerprint_columns(connection: &Connection) -> Result<()> {
    const COLUMNS: &[(&str, &str, &str)] = &[
        (
            "candidate_episodes",
            "fingerprint_status",
            "TEXT NOT NULL DEFAULT 'not_collected'",
        ),
        ("candidate_episodes", "fingerprint_error", "TEXT"),
        ("candidate_episodes", "fingerprinted_at", "TEXT"),
        ("candidate_episodes", "initial_bundled_supply_pct", "REAL"),
        ("candidate_episodes", "early_cohort_supply_pct", "REAL"),
        ("candidate_episodes", "remaining_bundled_supply_pct", "REAL"),
        ("candidate_episodes", "bundle_retention_pct", "REAL"),
        ("candidate_episodes", "fingerprint_runtime_ms", "INTEGER"),
        (
            "candidate_episodes",
            "fingerprint_observed_seconds",
            "INTEGER",
        ),
        (
            "candidate_episodes",
            "fingerprint_window_complete",
            "INTEGER",
        ),
        (
            "candidate_episodes",
            "fingerprint_accounts_truncated",
            "INTEGER",
        ),
        (
            "paper_trades",
            "candidate_episode_id",
            "INTEGER REFERENCES candidate_episodes(id)",
        ),
        ("paper_trades", "initial_bundled_supply_pct", "REAL"),
        ("paper_trades", "early_cohort_supply_pct", "REAL"),
        ("paper_trades", "remaining_bundled_supply_pct", "REAL"),
        ("paper_trades", "bundle_retention_pct", "REAL"),
        ("paper_trades", "fingerprint_runtime_ms", "INTEGER"),
        ("paper_trades", "fingerprint_window_complete", "INTEGER"),
        ("paper_trades", "fingerprint_accounts_truncated", "INTEGER"),
    ];
    for &(table, column, definition) in COLUMNS {
        let mut statement = connection.prepare(&format!("PRAGMA table_info({table})"))?;
        let exists = statement
            .query_map([], |row| row.get::<_, String>(1))?
            .collect::<rusqlite::Result<Vec<_>>>()?
            .iter()
            .any(|name| name == column);
        if !exists {
            connection.execute_batch(&format!(
                "ALTER TABLE {table} ADD COLUMN {column} {definition};"
            ))?;
        }
    }
    Ok(())
}

fn ensure_partial_trade_columns(connection: &Connection) -> Result<()> {
    const COLUMNS: &[(&str, &str)] = &[
        ("open_notional_usd", "REAL NOT NULL DEFAULT 0"),
        ("partial_realized_gross_pnl_usd", "REAL NOT NULL DEFAULT 0"),
        ("partial_realized_pnl_usd", "REAL NOT NULL DEFAULT 0"),
        ("profit_trimmed_at", "TEXT"),
        ("profit_trim_price", "REAL"),
    ];
    for &(column, definition) in COLUMNS {
        let mut statement = connection.prepare("PRAGMA table_info(paper_trades)")?;
        let exists = statement
            .query_map([], |row| row.get::<_, String>(1))?
            .collect::<rusqlite::Result<Vec<_>>>()?
            .iter()
            .any(|name| name == column);
        if !exists {
            connection.execute_batch(&format!(
                "ALTER TABLE paper_trades ADD COLUMN {column} {definition};"
            ))?;
        }
    }
    // Existing open rows predate open_notional_usd and must retain their cash
    // reservation after migration.
    connection.execute(
        "UPDATE paper_trades SET open_notional_usd=notional_usd
         WHERE status='open' AND open_notional_usd=0 AND notional_usd>0",
        [],
    )?;
    Ok(())
}

fn ensure_candidate_campaign_columns(connection: &Connection) -> Result<()> {
    const COLUMNS: &[(&str, &str)] = &[
        (
            "collection_campaign_id",
            "INTEGER REFERENCES collection_campaigns(id)",
        ),
        (
            "duplicate_of_episode_id",
            "INTEGER REFERENCES candidate_episodes(id)",
        ),
    ];
    for &(column, definition) in COLUMNS {
        let mut statement = connection.prepare("PRAGMA table_info(candidate_episodes)")?;
        let exists = statement
            .query_map([], |row| row.get::<_, String>(1))?
            .collect::<rusqlite::Result<Vec<_>>>()?
            .iter()
            .any(|name| name == column);
        if !exists {
            connection.execute_batch(&format!(
                "ALTER TABLE candidate_episodes ADD COLUMN {column} {definition};"
            ))?;
        }
    }
    connection.execute_batch(
        "CREATE INDEX IF NOT EXISTS candidate_episodes_campaign_idx
         ON candidate_episodes(collection_campaign_id, duplicate_of_episode_id);",
    )?;
    Ok(())
}

fn ensure_discovery_columns(connection: &Connection) -> Result<()> {
    const COLUMNS: &[(&str, &str, &str)] = &[
        (
            "radar_observations",
            "discovery_source",
            "TEXT NOT NULL DEFAULT 'jupiter'",
        ),
        (
            "candidate_episodes",
            "discovery_source",
            "TEXT NOT NULL DEFAULT 'jupiter'",
        ),
        (
            "collection_campaigns",
            "opening_source",
            "TEXT NOT NULL DEFAULT 'jupiter'",
        ),
    ];
    for &(table, column, definition) in COLUMNS {
        let mut statement = connection.prepare(&format!("PRAGMA table_info({table})"))?;
        let exists = statement
            .query_map([], |row| row.get::<_, String>(1))?
            .collect::<rusqlite::Result<Vec<_>>>()?
            .iter()
            .any(|name| name == column);
        if !exists {
            connection.execute_batch(&format!(
                "ALTER TABLE {table} ADD COLUMN {column} {definition};"
            ))?;
        }
    }
    let mut statement = connection.prepare("PRAGMA table_info(pumpfun_graduates)")?;
    let has_supply = statement
        .query_map([], |row| row.get::<_, String>(1))?
        .collect::<rusqlite::Result<Vec<_>>>()?
        .iter()
        .any(|name| name == "token_supply");
    if !has_supply {
        connection.execute_batch(
            "ALTER TABLE pumpfun_graduates ADD COLUMN token_supply REAL NOT NULL DEFAULT 1000000000;",
        )?;
    }
    Ok(())
}

fn ensure_quarantine_columns(connection: &Connection) -> Result<()> {
    let mut statement = connection.prepare("PRAGMA table_info(candidate_episodes)")?;
    let exists = statement
        .query_map([], |row| row.get::<_, String>(1))?
        .collect::<rusqlite::Result<Vec<_>>>()?
        .iter()
        .any(|name| name == "quarantine_reason");
    if !exists {
        connection
            .execute_batch("ALTER TABLE candidate_episodes ADD COLUMN quarantine_reason TEXT;")?;
    }
    Ok(())
}

#[cfg(test)]
mod fingerprint_tests {
    use chrono::Utc;
    use kill_trenches::bundle_fingerprint::BundleFingerprint;
    use tempfile::NamedTempFile;

    use super::Storage;
    use crate::model::TokenSnapshot;

    #[test]
    fn candidacy_fingerprint_backfills_a_trade_opened_before_the_rpc_result() {
        let database = NamedTempFile::new().expect("temporary database");
        let storage =
            Storage::open(database.path(), "fingerprint-test", 500.0).expect("open storage");
        let token = TokenSnapshot {
            id: "FingerprintMint".into(),
            name: None,
            symbol: Some("FP".into()),
            usd_price: Some(0.001),
            mcap: Some(1_000_000.0),
            fdv: Some(1_000_000.0),
            liquidity: Some(100_000.0),
            organic_score: None,
            audit: None,
            stats5m: None,
            stats1h: None,
            stats24h: None,
            discovery_source: "jupiter".into(),
        };
        let now = Utc::now();
        let episode_id = storage
            .open_candidate_episode(1, now, 1, 1, &token)
            .expect("open candidate");
        storage
            .mark_candidate_fingerprint_pending(episode_id)
            .expect("mark fingerprint pending");
        let trade_id = storage
            .open_trade(1, now, 1, &token, 0.001, 150.0)
            .expect("open trade");
        let fingerprint = BundleFingerprint {
            mint: token.id.clone(),
            creation_slot: 1,
            creation_signature: "signature".into(),
            creation_block_time: now.timestamp(),
            total_supply: 1_000_000_000.0,
            creation_buy_supply_pct: 20.0,
            bundled_supply_pct: 37.0,
            bundled_tokens: 370_000_000.0,
            bundled_transactions: 2,
            bundled_buyers: 3,
            bundle_sequence_complete: true,
            buys: Vec::new(),
            early_window_seconds: 120,
            early_window_observed_seconds: 120,
            early_window_complete: true,
            early_cohort_supply_pct: 42.0,
            early_cohort_tokens: 420_000_000.0,
            early_cohort_remaining_supply_pct: 13.0,
            early_cohort_remaining_tokens: 130_000_000.0,
            early_cohort_retention_pct: 30.952,
            early_cohort_transactions: 20,
            early_cohort_buyers: 10,
            early_accounts_checked: 10,
            early_accounts_truncated: false,
            early_buyers: Vec::new(),
            remaining_balances_refreshed: true,
            runtime_ms: 450,
        };
        storage
            .record_candidate_fingerprint(episode_id, &fingerprint)
            .expect("record fingerprint");

        let recorded = storage
            .connection()
            .query_row(
                "SELECT candidate_episode_id, initial_bundled_supply_pct,
                        early_cohort_supply_pct, remaining_bundled_supply_pct,
                        bundle_retention_pct
                 FROM paper_trades WHERE id=?1",
                [trade_id],
                |row| {
                    Ok((
                        row.get::<_, i64>(0)?,
                        row.get::<_, f64>(1)?,
                        row.get::<_, f64>(2)?,
                        row.get::<_, f64>(3)?,
                        row.get::<_, f64>(4)?,
                    ))
                },
            )
            .expect("load trade fingerprint");
        assert_eq!(recorded.0, episode_id);
        assert_eq!(recorded.1, 37.0);
        assert_eq!(recorded.2, 42.0);
        assert_eq!(recorded.3, 13.0);
        assert_eq!(recorded.4, 30.952);
    }
}
