use std::{collections::HashSet, path::Path};

use anyhow::{Context, Result};
use chrono::{DateTime, Utc};
use rusqlite::{Connection, params};

use crate::{
    BundlePoint, GatePoint,
    graduations::{GraduateEvent, GraduatePoolState, GraduateTrade},
};

pub struct StoredGraduate {
    pub mint: String,
    pub pool: String,
    pub quote_mint: String,
    pub token_supply: f64,
    pub expires_at: DateTime<Utc>,
}

pub struct Storage {
    connection: Connection,
    pub run_id: i64,
}

impl Storage {
    pub fn open(path: &Path, config: &str) -> Result<Self> {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        let connection =
            Connection::open(path).with_context(|| format!("failed to open {}", path.display()))?;
        connection.pragma_update(None, "journal_mode", "WAL")?;
        connection.pragma_update(None, "synchronous", "NORMAL")?;
        connection.execute_batch(SCHEMA)?;
        let has_market_state_version = connection
            .prepare("PRAGMA table_info(rl_runs)")?
            .query_map([], |row| row.get::<_, String>(1))?
            .collect::<rusqlite::Result<Vec<_>>>()?
            .iter()
            .any(|name| name == "market_state_version");
        if !has_market_state_version {
            connection.execute(
                "ALTER TABLE rl_runs ADD COLUMN market_state_version TEXT NOT NULL DEFAULT 'swap-only-v1'",
                [],
            )?;
        }
        let has_bundle_availability = connection
            .prepare("PRAGMA table_info(rl_campaigns)")?
            .query_map([], |row| row.get::<_, String>(1))?
            .collect::<rusqlite::Result<Vec<_>>>()?
            .iter().any(|name| name == "bundle_available_at");
        if !has_bundle_availability {
            connection.execute("ALTER TABLE rl_campaigns ADD COLUMN bundle_available_at TEXT", [])?;
        }
        connection.execute(
            "UPDATE rl_runs SET ended_at=?1,status='interrupted' WHERE status='running'",
            params![Utc::now().to_rfc3339()],
        )?;
        connection.execute(
            "INSERT INTO rl_runs(started_at,status,config,market_state_version)
             VALUES(?1,'running',?2,'pool-state-v3-capture-unverified')",
            params![Utc::now().to_rfc3339(), config],
        )?;
        Ok(Self {
            run_id: connection.last_insert_rowid(),
            connection,
        })
    }

    pub fn record_graduate(
        &self,
        event: &GraduateEvent,
        seen: DateTime<Utc>,
        expires: DateTime<Utc>,
        supply: f64,
    ) -> Result<()> {
        self.connection.execute(
            "INSERT INTO rl_graduates(mint,pool,bonding_curve,quote_mint,graduated_at,
                   expires_at,signature,slot,token_supply,last_seen_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(mint) DO UPDATE SET pool=excluded.pool,expires_at=excluded.expires_at,
                   token_supply=excluded.token_supply,last_seen_at=excluded.last_seen_at",
            params![
                event.mint,
                event.pool,
                event.bonding_curve,
                event.quote_mint,
                event.graduated_epoch,
                expires.to_rfc3339(),
                event.signature,
                event.slot as i64,
                supply,
                seen.to_rfc3339()
            ],
        )?;
        Ok(())
    }

    pub fn update_graduate_supply(&self, mint: &str, pool: &str, supply: f64) -> Result<()> {
        self.connection.execute(
            "UPDATE rl_graduates SET token_supply=?3 WHERE mint=?1 AND pool=?2",
            params![mint, pool, supply],
        )?;
        Ok(())
    }

    pub fn open_campaign(
        &self,
        id: &str,
        mint: &str,
        pool: &str,
        source: &str,
        supply: f64,
        gate: &GatePoint,
        bundle: &BundlePoint,
    ) -> Result<()> {
        self.connection.execute(
            "INSERT INTO rl_campaigns(campaign_id,opening_run_id,mint,pool,source,
                   activated_at,token_supply,activation_price_usd,activation_mcap_usd,
                   activation_liquidity_usd,activation_buy_volume_5m_usd,
                   activation_sell_volume_5m_usd,activation_buy_share_5m,
                   bundle_launch_supply_pct,bundle_remaining_supply_pct,
                   bundle_recently_sold_or_transferred_pct,bundle_wallet_count,
                   bundle_estimator_version,status,last_market_event_at,last_meaningful_volume_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'active',?,?)",
            params![
                id,
                self.run_id,
                mint,
                pool,
                source,
                gate.at.to_rfc3339(),
                supply,
                gate.price_usd,
                gate.mcap_usd,
                gate.liquidity_usd,
                gate.buy_usd,
                gate.sell_usd,
                gate.buy_share,
                bundle.launch_supply_pct,
                bundle.remaining_supply_pct,
                bundle.sold_or_transferred_pct,
                bundle.wallet_count as i64,
                bundle.estimator_version,
                gate.at.to_rfc3339(),
                gate.at.to_rfc3339()
            ],
        )?;
        if bundle.estimator_version == "pending_not_model_input" {
            Ok(())
        } else {
            self.record_bundle(id, Utc::now(), bundle)
        }
    }

    pub fn record_gate(
        &self,
        mint: &str,
        source: &str,
        gate: &GatePoint,
        qualifies: bool,
    ) -> Result<()> {
        self.connection.execute(
            "INSERT INTO rl_gate_snapshots(run_id,observed_at,mint,source,price_usd,
                   mcap_usd,liquidity_usd,buy_volume_5m_usd,sell_volume_5m_usd,
                   buy_share_5m,qualifies) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            params![
                self.run_id,
                gate.at.to_rfc3339(),
                mint,
                source,
                gate.price_usd,
                gate.mcap_usd,
                gate.liquidity_usd,
                gate.buy_usd,
                gate.sell_usd,
                gate.buy_share,
                qualifies
            ],
        )?;
        Ok(())
    }

    pub fn record_swap(
        &self,
        campaign_id: &str,
        event: &GraduateTrade,
        sol_usd: f64,
    ) -> Result<()> {
        self.connection.execute(
            "INSERT OR IGNORE INTO rl_swaps(campaign_id,observed_at,signature,slot,mint,pool,
                   side,token_amount,quote_sol,quote_usd,price_usd,liquidity_usd,
                   token_reserve,quote_reserve_sol,trader)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            params![
                campaign_id,
                event.observed_at.to_rfc3339(),
                event.signature,
                event.slot as i64,
                event.mint,
                event.pool,
                if event.buy { "buy" } else { "sell" },
                event.token_amount,
                event.quote_amount,
                event.quote_amount * sol_usd,
                event.price_quote * sol_usd,
                event.liquidity_quote * sol_usd,
                event.token_reserve,
                event.quote_reserve,
                event.trader
            ],
        )?;
        self.connection.execute(
            "UPDATE rl_campaigns SET last_market_event_at=?2 WHERE campaign_id=?1",
            params![campaign_id, event.observed_at.to_rfc3339()],
        )?;
        Ok(())
    }

    pub fn record_pool_state(
        &self,
        campaign_id: &str,
        event: &GraduatePoolState,
        sol_usd: f64,
    ) -> Result<()> {
        let price_usd = if event.token_reserve > 0.0 && event.quote_reserve > 0.0 {
            event.quote_reserve / event.token_reserve * sol_usd
        } else {
            0.0
        };
        self.connection.execute(
            "INSERT OR IGNORE INTO rl_pool_states(campaign_id,observed_at,signature,slot,mint,pool,
                   price_usd,liquidity_usd,token_reserve,quote_reserve_sol)
               VALUES(?,?,?,?,?,?,?,?,?,?)",
            params![
                campaign_id,
                event.observed_at.to_rfc3339(),
                event.signature,
                event.slot as i64,
                event.mint,
                event.pool,
                price_usd,
                2.0 * event.quote_reserve * sol_usd,
                event.token_reserve,
                event.quote_reserve,
            ],
        )?;
        self.connection.execute(
            "INSERT OR IGNORE INTO rl_event_timing(campaign_id,signature,slot,transaction_index,
                source_created_at,received_at,persisted_at) VALUES(?,?,?,?,?,?,?)",
            params![campaign_id,event.signature,event.slot as i64,event.transaction_index as i64,
                event.source_created_at.to_rfc3339(),event.observed_at.to_rfc3339(),Utc::now().to_rfc3339()],
        )?;
        self.connection.execute(
            "UPDATE rl_campaigns SET last_market_event_at=?2 WHERE campaign_id=?1",
            params![campaign_id, event.observed_at.to_rfc3339()],
        )?;
        Ok(())
    }

    pub fn record_bundle(
        &self,
        campaign_id: &str,
        at: DateTime<Utc>,
        bundle: &BundlePoint,
    ) -> Result<()> {
        let transaction = self.connection.unchecked_transaction()?;
        self.connection.execute(
            "INSERT INTO rl_bundle_snapshots(campaign_id,observed_at,launch_supply_pct,
                   remaining_supply_pct,sold_or_transferred_pct,wallet_count,estimator_version)
               VALUES(?,?,?,?,?,?,?)",
            params![
                campaign_id,
                at.to_rfc3339(),
                bundle.launch_supply_pct,
                bundle.remaining_supply_pct,
                bundle.sold_or_transferred_pct,
                bundle.wallet_count as i64,
                bundle.estimator_version
            ],
        )?;
        self.connection.execute(
            "UPDATE rl_campaigns SET bundle_launch_supply_pct=?2,bundle_remaining_supply_pct=?3,
                   bundle_recently_sold_or_transferred_pct=?4,bundle_wallet_count=?5,
                   bundle_estimator_version=?6,bundle_available_at=?7
             WHERE campaign_id=?1 AND bundle_available_at IS NULL",
            params![
                campaign_id,
                bundle.launch_supply_pct,
                bundle.remaining_supply_pct,
                bundle.sold_or_transferred_pct,
                bundle.wallet_count as i64,
                bundle.estimator_version,
                at.to_rfc3339()
            ],
        )?;
        transaction.commit()?;
        Ok(())
    }

    pub fn update_retirement_state(
        &self,
        campaign_id: &str,
        below_since: Option<DateTime<Utc>>,
        last_meaningful: DateTime<Utc>,
    ) -> Result<()> {
        self.connection.execute(
            "UPDATE rl_campaigns SET below_floor_since=?2,last_meaningful_volume_at=?3
               WHERE campaign_id=?1",
            params![
                campaign_id,
                below_since.map(|value| value.to_rfc3339()),
                last_meaningful.to_rfc3339()
            ],
        )?;
        Ok(())
    }

    pub fn retire(&self, campaign_id: &str, at: DateTime<Utc>, reason: &str) -> Result<()> {
        self.connection.execute(
            "UPDATE rl_campaigns SET status='retired',retired_at=?2,retirement_reason=?3
               WHERE campaign_id=?1 AND status='active'",
            params![campaign_id, at.to_rfc3339(), reason],
        )?;
        Ok(())
    }

    pub fn invalidate_campaign(
        &self,
        campaign_id: &str,
        at: DateTime<Utc>,
        reason: &str,
    ) -> Result<()> {
        self.connection.execute(
            "UPDATE rl_campaigns SET status='invalid',retired_at=?2,retirement_reason=?3
               WHERE campaign_id=?1 AND status='active'",
            params![campaign_id, at.to_rfc3339(), reason],
        )?;
        Ok(())
    }

    pub fn finish_run(&self, status: &str) -> Result<()> {
        self.connection.execute(
            "UPDATE rl_runs SET ended_at=?2,status=?3 WHERE id=?1",
            params![self.run_id, Utc::now().to_rfc3339(), status],
        )?;
        Ok(())
    }

    pub fn heartbeat(&self, at: DateTime<Utc>, source_at: DateTime<Utc>, slot: u64,
                     active_campaigns: usize) -> Result<()> {
        self.connection.execute(
            "INSERT OR IGNORE INTO rl_stream_progress(run_id,slot,source_created_at,received_at,persisted_at)
             VALUES(?,?,?,?,?)",
            params![self.run_id,slot as i64,source_at.to_rfc3339(),at.to_rfc3339(),Utc::now().to_rfc3339()],
        )?;
        self.connection.execute(
            "INSERT OR REPLACE INTO rl_heartbeats(run_id,observed_second,active_campaigns) VALUES(?,?,?)",
            params![self.run_id,at.timestamp(),active_campaigns as i64],
        )?;
        Ok(())
    }

    pub fn interrupted_campaign_mints(&self) -> Result<HashSet<String>> {
        let mut statement = self
            .connection
            .prepare("SELECT DISTINCT mint FROM rl_campaigns WHERE status='invalid'")?;
        Ok(statement
            .query_map([], |row| row.get(0))?
            .collect::<rusqlite::Result<_>>()?)
    }

    pub fn unexpired_graduates(&self, now: DateTime<Utc>) -> Result<Vec<StoredGraduate>> {
        let mut statement = self.connection.prepare(
            "SELECT mint,pool,quote_mint,token_supply,expires_at
             FROM rl_graduates WHERE expires_at>? ORDER BY graduated_at,mint",
        )?;
        let rows = statement.query_map(params![now.to_rfc3339()], |row| {
            let expires: String = row.get(4)?;
            let expires_at = DateTime::parse_from_rfc3339(&expires)
                .map(|value| value.with_timezone(&Utc))
                .map_err(|error| {
                    rusqlite::Error::FromSqlConversionFailure(
                        4,
                        rusqlite::types::Type::Text,
                        Box::new(error),
                    )
                })?;
            Ok(StoredGraduate {
                mint: row.get(0)?,
                pool: row.get(1)?,
                quote_mint: row.get(2)?,
                token_supply: row.get(3)?,
                expires_at,
            })
        })?;
        Ok(rows.collect::<rusqlite::Result<_>>()?)
    }

    pub fn interrupt_open_campaigns(&self) -> Result<usize> {
        Ok(self.connection.execute(
            "UPDATE rl_campaigns SET status='invalid',retired_at=?1,
                   retirement_reason='collector_restart_interrupted_campaign'
               WHERE status='active'",
            params![Utc::now().to_rfc3339()],
        )?)
    }
}

const SCHEMA: &str = r#"
CREATE TABLE IF NOT EXISTS rl_runs(
 id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT, status TEXT NOT NULL,
 config TEXT NOT NULL,market_state_version TEXT NOT NULL DEFAULT 'swap-only-v1'
);
CREATE TABLE IF NOT EXISTS rl_graduates(
 mint TEXT PRIMARY KEY,pool TEXT NOT NULL,bonding_curve TEXT NOT NULL,quote_mint TEXT NOT NULL,
 graduated_at INTEGER NOT NULL,expires_at TEXT NOT NULL,signature TEXT NOT NULL,slot INTEGER NOT NULL,
 token_supply REAL NOT NULL,last_seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rl_campaigns(
 campaign_id TEXT PRIMARY KEY,opening_run_id INTEGER NOT NULL REFERENCES rl_runs(id),mint TEXT NOT NULL,
 pool TEXT NOT NULL,source TEXT NOT NULL,activated_at TEXT NOT NULL,token_supply REAL NOT NULL,
 activation_price_usd REAL NOT NULL,activation_mcap_usd REAL NOT NULL,activation_liquidity_usd REAL NOT NULL,
 activation_buy_volume_5m_usd REAL NOT NULL,activation_sell_volume_5m_usd REAL NOT NULL,
 activation_buy_share_5m REAL NOT NULL,bundle_launch_supply_pct REAL NOT NULL,
 bundle_remaining_supply_pct REAL NOT NULL,bundle_recently_sold_or_transferred_pct REAL NOT NULL,
 bundle_wallet_count INTEGER NOT NULL,bundle_estimator_version TEXT NOT NULL,status TEXT NOT NULL,
 last_market_event_at TEXT NOT NULL,last_meaningful_volume_at TEXT NOT NULL,below_floor_since TEXT,
 retired_at TEXT,retirement_reason TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS rl_one_active_campaign_per_mint
 ON rl_campaigns(mint) WHERE status='active';
CREATE TABLE IF NOT EXISTS rl_gate_snapshots(
 id INTEGER PRIMARY KEY,run_id INTEGER NOT NULL,observed_at TEXT NOT NULL,mint TEXT NOT NULL,source TEXT NOT NULL,
 price_usd REAL NOT NULL,mcap_usd REAL NOT NULL,liquidity_usd REAL NOT NULL,buy_volume_5m_usd REAL NOT NULL,
 sell_volume_5m_usd REAL NOT NULL,buy_share_5m REAL NOT NULL,qualifies INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS rl_swaps(
 id INTEGER PRIMARY KEY,campaign_id TEXT NOT NULL REFERENCES rl_campaigns(campaign_id),observed_at TEXT NOT NULL,
 signature TEXT NOT NULL,slot INTEGER NOT NULL,mint TEXT NOT NULL,pool TEXT NOT NULL,side TEXT NOT NULL,
 token_amount REAL NOT NULL,quote_sol REAL NOT NULL,quote_usd REAL NOT NULL,price_usd REAL NOT NULL,
 liquidity_usd REAL NOT NULL,token_reserve REAL NOT NULL,quote_reserve_sol REAL NOT NULL,trader TEXT,
 UNIQUE(campaign_id,signature)
);
CREATE INDEX IF NOT EXISTS rl_swaps_campaign_time ON rl_swaps(campaign_id,observed_at);
CREATE TABLE IF NOT EXISTS rl_pool_states(
 id INTEGER PRIMARY KEY,campaign_id TEXT NOT NULL REFERENCES rl_campaigns(campaign_id),observed_at TEXT NOT NULL,
 signature TEXT NOT NULL,slot INTEGER NOT NULL,mint TEXT NOT NULL,pool TEXT NOT NULL,
 price_usd REAL NOT NULL,liquidity_usd REAL NOT NULL,token_reserve REAL NOT NULL,
 quote_reserve_sol REAL NOT NULL,UNIQUE(campaign_id,signature)
);
CREATE INDEX IF NOT EXISTS rl_pool_states_campaign_time
 ON rl_pool_states(campaign_id,observed_at);
CREATE TABLE IF NOT EXISTS rl_bundle_snapshots(
 id INTEGER PRIMARY KEY,campaign_id TEXT NOT NULL REFERENCES rl_campaigns(campaign_id),observed_at TEXT NOT NULL,
 launch_supply_pct REAL NOT NULL,remaining_supply_pct REAL NOT NULL,sold_or_transferred_pct REAL NOT NULL,
 wallet_count INTEGER NOT NULL,estimator_version TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rl_heartbeats(
 run_id INTEGER NOT NULL REFERENCES rl_runs(id),observed_second INTEGER NOT NULL,
 active_campaigns INTEGER NOT NULL,PRIMARY KEY(run_id,observed_second)
);
CREATE TABLE IF NOT EXISTS rl_stream_progress(
 run_id INTEGER NOT NULL REFERENCES rl_runs(id),slot INTEGER NOT NULL,
 source_created_at TEXT NOT NULL,received_at TEXT NOT NULL,persisted_at TEXT NOT NULL,
 PRIMARY KEY(run_id,slot)
);
CREATE TABLE IF NOT EXISTS rl_event_timing(
 campaign_id TEXT NOT NULL REFERENCES rl_campaigns(campaign_id),signature TEXT NOT NULL,
 slot INTEGER NOT NULL,transaction_index INTEGER NOT NULL,source_created_at TEXT NOT NULL,
 received_at TEXT NOT NULL,persisted_at TEXT NOT NULL,PRIMARY KEY(campaign_id,signature)
);
"#;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn progress_preserves_source_receipt_and_persistence_times() {
        let directory = tempfile::tempdir().unwrap();
        let storage = Storage::open(&directory.path().join("collector.sqlite"), "test").unwrap();
        let received = Utc::now() - chrono::Duration::seconds(1);
        let source = received - chrono::Duration::seconds(2);
        storage.heartbeat(received, source, 42, 0).unwrap();
        storage.heartbeat(received, source, 42, 0).unwrap();
        let (count, actual_source, actual_received, persisted): (i64, String, String, String) = storage.connection.query_row(
            "SELECT COUNT(*),source_created_at,received_at,persisted_at FROM rl_stream_progress", [],
            |r| Ok((r.get(0)?,r.get(1)?,r.get(2)?,r.get(3)?)),
        ).unwrap();
        assert_eq!(count, 1);
        assert_eq!(actual_source, source.to_rfc3339());
        assert_eq!(actual_received, received.to_rfc3339());
        assert!(DateTime::parse_from_rfc3339(&persisted).unwrap() >= received);
    }

    #[test]
    fn pending_bundle_is_not_a_snapshot_and_first_estimate_is_not_backdated() {
        let directory = tempfile::tempdir().unwrap();
        let storage = Storage::open(&directory.path().join("collector.sqlite"), "test").unwrap();
        let gate = GatePoint {
            at: Utc::now(), price_usd: 0.001, mcap_usd: 1_000_000.0,
            liquidity_usd: 50_000.0, buy_usd: 20_000.0, sell_usd: 10_000.0,
            buy_share: 2.0 / 3.0,
        };
        let mut bundle = BundlePoint {
            launch_supply_pct: 0.0, remaining_supply_pct: 0.0,
            sold_or_transferred_pct: 0.0, wallet_count: 0,
            estimator_version: "pending_not_model_input",
        };
        storage.open_campaign("campaign", "mint", "pool", "test", 1e9, &gate, &bundle).unwrap();
        let count: i64 = storage.connection.query_row("SELECT COUNT(*) FROM rl_bundle_snapshots", [], |r| r.get(0)).unwrap();
        assert_eq!(count, 0);
        bundle.launch_supply_pct = 10.0;
        bundle.remaining_supply_pct = 4.0;
        bundle.estimator_version = "test-available";
        let available = gate.at + chrono::Duration::seconds(10);
        storage.record_bundle("campaign", available, &bundle).unwrap();
        bundle.remaining_supply_pct = 1.0;
        storage.record_bundle("campaign", available + chrono::Duration::seconds(10), &bundle).unwrap();
        let (first_at, first_remaining): (String, f64) = storage.connection.query_row(
            "SELECT bundle_available_at,bundle_remaining_supply_pct FROM rl_campaigns", [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        ).unwrap();
        assert_eq!(first_at, available.to_rfc3339());
        assert_eq!(first_remaining, 4.0);
        let earliest: String = storage.connection.query_row(
            "SELECT MIN(observed_at) FROM rl_bundle_snapshots", [], |r| r.get(0),
        ).unwrap();
        assert_eq!(earliest, available.to_rfc3339());
    }
}
