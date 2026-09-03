from __future__ import annotations

import sqlite3
import unittest

from build_strategy4_probe_observations import build


def database() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE candidate_episodes (
            id INTEGER PRIMARY KEY, run_id INTEGER, promotion_window INTEGER, mint TEXT,
            symbol TEXT, promoted_at TEXT, promotion_rank INTEGER, promoted_price_usd REAL,
            promoted_mcap_usd REAL, promoted_liquidity_usd REAL,
            promoted_volume_5m_usd REAL, promoted_buy_sell_ratio REAL,
            promoted_price_change_5m_pct REAL, status TEXT
        );
        CREATE TABLE exact_flow_events (
            id INTEGER PRIMARY KEY, run_id INTEGER, observed_at TEXT, mint TEXT,
            side TEXT, price_usd REAL, notional_usd REAL
        );
        CREATE TABLE worker_observations (
            id INTEGER PRIMARY KEY, run_id INTEGER, observed_at TEXT, mint TEXT,
            state TEXT, qualifying INTEGER, price_usd REAL, mcap_usd REAL,
            liquidity_usd REAL, organic_score REAL, is_sus INTEGER,
            price_change_5m_pct REAL, volume_change_5m_pct REAL,
            buy_volume_5m_usd REAL, sell_volume_5m_usd REAL,
            buy_organic_volume_5m_usd REAL, sell_organic_volume_5m_usd REAL,
            traders_5m INTEGER, organic_buyers_5m INTEGER, net_buyers_5m INTEGER
        );
        CREATE TABLE coin_observations (
            id INTEGER PRIMARY KEY, run_id INTEGER, observed_at TEXT, mint TEXT,
            source TEXT, price_usd REAL, mcap_usd REAL, liquidity_usd REAL,
            buy_volume_5m_usd REAL, sell_volume_5m_usd REAL,
            price_change_5m_pct REAL
        );
        INSERT INTO candidate_episodes VALUES
            (1, 26, 1, 'mint', 'TEST', '2026-08-20T12:00:00+00:00', 2,
             1.0, 100000, 20000, 15000, 2.0, 5.0, 'expired');
        INSERT INTO exact_flow_events VALUES
            (1, 26, '2026-08-20T12:00:10+00:00', 'mint', 'buy', 1.1, 100),
            (2, 26, '2026-08-20T12:00:20+00:00', 'mint', 'sell', 1.0, 50),
            (3, 26, '2026-08-20T12:04:30+00:00', 'mint', 'buy', 1.2, 10);
        INSERT INTO worker_observations VALUES
            (1, 26, '2026-08-20T12:01:00+00:00', 'mint', 'candidate', 0,
             1.05, 105000, 20000, NULL, 0, 1, 2, 12000, 8000, NULL, NULL, 20, NULL, 5);
        INSERT INTO coin_observations VALUES
            (1, 26, '2026-08-20T12:03:59+00:00', 'mint', 'observer', 1.05,
             105000, 20000, 12000, 8000, 1),
            (2, 26, '2026-08-20T12:10:00+00:00', 'mint', 'observer', 1.5,
             150000, 22000, 0, 0, 0),
            (3, 26, '2026-08-20T12:33:40+00:00', 'mint', 'observer', 1.2,
             120000, 21000, 0, 0, 0);
        """
    )
    return connection


class RecordedCandidateObservationTests(unittest.TestCase):
    def test_contract_uses_seen_time_and_separates_observation_from_outcome(self) -> None:
        episodes, summary = build(database(), (26,))
        self.assertEqual(summary["candidates"], 1)
        episode = episodes[0]
        self.assertEqual(episode["candidate"]["seen_at"], "2026-08-20T12:00:00+00:00")
        self.assertEqual(episode["observation"]["duration_seconds"], 240)
        self.assertEqual(episode["observation"]["exact_flow"]["transactions"], 2)
        self.assertEqual(episode["observation"]["exact_flow"]["buy_usd"], 100)
        self.assertEqual(episode["outcome"]["duration_seconds"], 1800)
        self.assertTrue(episode["outcome"]["price_only"])
        self.assertEqual(episode["outcome"]["peak_price_usd"], 1.5)
        self.assertEqual(episode["outcome"]["terminal_price_usd"], 1.2)
        self.assertTrue(episode["outcome"]["endpoint_within_60s"])
        self.assertFalse(episode["outcome"]["maximum_price_gap_within_5m"])

    def test_duplicate_campaign_observations_are_not_materialized(self) -> None:
        connection = database()
        connection.execute(
            "ALTER TABLE candidate_episodes ADD COLUMN duplicate_of_episode_id INTEGER"
        )
        connection.execute(
            """INSERT INTO candidate_episodes(
                   id,run_id,promotion_window,mint,symbol,promoted_at,promotion_rank,
                   promoted_price_usd,promoted_mcap_usd,promoted_liquidity_usd,
                   promoted_volume_5m_usd,promoted_buy_sell_ratio,
                   promoted_price_change_5m_pct,status,duplicate_of_episode_id
               ) VALUES (2,26,1,'mint','TEST','2026-08-20T12:05:00+00:00',2,
                         1.1,110000,20000,16000,2.0,4.0,'expired',1)"""
        )
        episodes, summary = build(connection, (26,))
        self.assertEqual(summary["candidates"], 1)
        self.assertEqual([episode["candidate"]["id"] for episode in episodes], [1])


if __name__ == "__main__":
    unittest.main()
