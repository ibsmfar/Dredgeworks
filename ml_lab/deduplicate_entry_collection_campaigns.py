#!/usr/bin/env python3
"""Group repeated live entry observations into durable activity campaigns.

This is deliberately non-destructive. Every candidate episode stays in SQLite.
One usable observation is selected for each reconstructed campaign and later
observations in that same campaign receive ``duplicate_of_episode_id``.
"""

from __future__ import annotations

import argparse
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path


BELOW_GATE_RESET = timedelta(minutes=15)
NOT_SEEN_RESET = timedelta(minutes=30)
MIN_MCAP = 120_000.0
MAX_MCAP = 7_000_000.0
MIN_BUY_SHARE = 0.48
MIN_BUY_USD = 10_000.0
MIN_BUY_MCAP_RATIO = 0.005


@dataclass(frozen=True)
class Episode:
    id: int
    run_id: int
    mint: str
    symbol: str | None
    promoted_at: datetime
    status: str


@dataclass(frozen=True)
class RadarSample:
    at: datetime
    qualifies: bool


@dataclass
class Campaign:
    episodes: list[Episode]
    opened_at: datetime
    ended_at: datetime | None = None
    end_reason: str | None = None
    last_seen_at: datetime | None = None
    below_gate_since: datetime | None = None

    @property
    def canonical(self) -> Episode:
        usable = [episode for episode in self.episodes if episode.status == "observation_complete"]
        return usable[0] if usable else self.episodes[0]


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def gate_qualifies(mcap: float | None, buys: float | None, sells: float | None) -> bool:
    mcap = mcap or 0.0
    buys = buys or 0.0
    sells = sells or 0.0
    total = buys + sells
    buy_share = buys / total if total > 0.0 else 0.0
    minimum_buy = max(MIN_BUY_USD, MIN_BUY_MCAP_RATIO * mcap)
    return (
        MIN_MCAP <= mcap <= MAX_MCAP
        and buys >= minimum_buy
        and buy_share >= MIN_BUY_SHARE
    )


def first_reset(
    start: datetime,
    end: datetime,
    samples: list[RadarSample],
) -> tuple[datetime, str] | None:
    """Return the first campaign-reset boundary in ``(start, end]``."""
    cursor = start
    below_since: datetime | None = None
    for sample in samples:
        if sample.at <= start or sample.at > end:
            continue
        if sample.at - cursor >= NOT_SEEN_RESET:
            return cursor + NOT_SEEN_RESET, "not_seen_for_30m"
        if below_since is not None and sample.at - below_since >= BELOW_GATE_RESET:
            return below_since + BELOW_GATE_RESET, "below_observation_gate_for_15m"
        cursor = sample.at
        if sample.qualifies:
            below_since = None
        elif below_since is None:
            below_since = sample.at
    if end - cursor >= NOT_SEEN_RESET:
        return cursor + NOT_SEEN_RESET, "not_seen_for_30m"
    if below_since is not None and end - below_since >= BELOW_GATE_RESET:
        return below_since + BELOW_GATE_RESET, "below_observation_gate_for_15m"
    return None


def trailing_state(
    opened_at: datetime,
    end: datetime,
    samples: list[RadarSample],
) -> tuple[datetime, datetime | None]:
    relevant = [sample for sample in samples if opened_at <= sample.at <= end]
    last_seen = relevant[-1].at if relevant else opened_at
    below_since: datetime | None = None
    for sample in relevant:
        if sample.qualifies:
            below_since = None
        elif below_since is None:
            below_since = sample.at
    return last_seen, below_since


def reconstruct_campaigns(
    episodes: list[Episode],
    samples: list[RadarSample],
    now: datetime,
) -> list[Campaign]:
    campaigns: list[Campaign] = []
    current: Campaign | None = None
    previous_episode: Episode | None = None
    for episode in episodes:
        if current is None:
            current = Campaign([episode], episode.promoted_at)
            campaigns.append(current)
        else:
            assert previous_episode is not None
            reset = first_reset(previous_episode.promoted_at, episode.promoted_at, samples)
            if reset is None:
                current.episodes.append(episode)
            else:
                current.ended_at, current.end_reason = reset
                current = Campaign([episode], episode.promoted_at)
                campaigns.append(current)
        previous_episode = episode

    if current is not None:
        last_episode = current.episodes[-1]
        reset = first_reset(last_episode.promoted_at, now, samples)
        if reset is not None:
            current.ended_at, current.end_reason = reset
        elif current.canonical.status != "observation_complete" and current.canonical.status != "unsupported":
            current.ended_at = now
            current.end_reason = "observation_not_complete_at_repair"

    for campaign in campaigns:
        state_end = campaign.ended_at or now
        campaign.last_seen_at, campaign.below_gate_since = trailing_state(
            campaign.opened_at, state_end, samples
        )
    return campaigns


def ensure_schema(connection: sqlite3.Connection) -> None:
    columns = {row[1] for row in connection.execute("PRAGMA table_info(candidate_episodes)")}
    if "collection_campaign_id" not in columns:
        connection.execute("ALTER TABLE candidate_episodes ADD COLUMN collection_campaign_id INTEGER")
    if "duplicate_of_episode_id" not in columns:
        connection.execute("ALTER TABLE candidate_episodes ADD COLUMN duplicate_of_episode_id INTEGER")
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS collection_campaigns (
            id INTEGER PRIMARY KEY,
            opening_run_id INTEGER NOT NULL REFERENCES runs(id),
            mint TEXT NOT NULL,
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
        CREATE INDEX IF NOT EXISTS candidate_episodes_campaign_idx
            ON candidate_episodes(collection_campaign_id, duplicate_of_episode_id);
        """
    )


def load_data(connection: sqlite3.Connection) -> tuple[dict[str, list[Episode]], dict[str, list[RadarSample]]]:
    episodes: dict[str, list[Episode]] = defaultdict(list)
    for row in connection.execute(
        """SELECT id,run_id,mint,symbol,promoted_at,status
           FROM candidate_episodes ORDER BY mint,promoted_at,id"""
    ):
        episode = Episode(row[0], row[1], row[2], row[3], parse_time(row[4]), row[5])
        episodes[episode.mint].append(episode)

    samples: dict[str, list[RadarSample]] = defaultdict(list)
    wanted = set(episodes)
    for row in connection.execute(
        """SELECT o.mint,p.captured_at,o.mcap_usd,o.buy_volume_5m_usd,o.sell_volume_5m_usd
           FROM radar_observations o JOIN radar_pulses p ON p.id=o.pulse_id
           ORDER BY o.mint,p.captured_at,p.id"""
    ):
        if row[0] in wanted:
            samples[row[0]].append(
                RadarSample(parse_time(row[1]), gate_qualifies(row[2], row[3], row[4]))
            )
    return episodes, samples


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--db",
        type=Path,
        default=Path("data/entry_evaluation_model_v1/live/collector.sqlite"),
    )
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    connection = sqlite3.connect(args.db)
    connection.execute("PRAGMA foreign_keys=ON")
    episodes_by_mint, samples_by_mint = load_data(connection)
    now = datetime.now(timezone.utc)
    reconstructed: list[Campaign] = []
    for mint, episodes in episodes_by_mint.items():
        reconstructed.extend(reconstruct_campaigns(episodes, samples_by_mint[mint], now))

    duplicate_count = sum(len(campaign.episodes) - 1 for campaign in reconstructed)
    open_count = sum(campaign.ended_at is None for campaign in reconstructed)
    print(f"episodes={sum(map(len, episodes_by_mint.values()))}")
    print(f"unique_mints={len(episodes_by_mint)}")
    print(f"campaigns={len(reconstructed)}")
    print(f"duplicates_marked={duplicate_count}")
    print(f"open_campaign_locks={open_count}")
    for mint, episodes in sorted(episodes_by_mint.items(), key=lambda item: -len(item[1]))[:12]:
        mint_campaigns = [campaign for campaign in reconstructed if campaign.episodes[0].mint == mint]
        print(
            f"{episodes[0].symbol or '?':10s} episodes={len(episodes):3d} "
            f"campaigns={len(mint_campaigns):2d} duplicates={len(episodes)-len(mint_campaigns):3d} mint={mint}"
        )

    if not args.apply:
        print("dry_run=1 (pass --apply to write classifications)")
        return

    with connection:
        ensure_schema(connection)
        connection.execute("UPDATE candidate_episodes SET collection_campaign_id=NULL,duplicate_of_episode_id=NULL")
        connection.execute("DELETE FROM collection_campaigns")
        for campaign in sorted(reconstructed, key=lambda item: item.opened_at):
            canonical = campaign.canonical
            last_seen = campaign.last_seen_at or campaign.opened_at
            cursor = connection.execute(
                """INSERT INTO collection_campaigns(
                       opening_run_id,mint,opened_at,observation_episode_id,last_seen_at,
                       last_fresh_activity_at,below_gate_since,ended_at,end_reason
                   ) VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    campaign.episodes[0].run_id,
                    canonical.mint,
                    campaign.opened_at.isoformat(),
                    canonical.id,
                    last_seen.isoformat(),
                    last_seen.isoformat(),
                    campaign.below_gate_since.isoformat() if campaign.below_gate_since else None,
                    campaign.ended_at.isoformat() if campaign.ended_at else None,
                    campaign.end_reason,
                ),
            )
            campaign_id = cursor.lastrowid
            for episode in campaign.episodes:
                duplicate_of = None if episode.id == canonical.id else canonical.id
                connection.execute(
                    """UPDATE candidate_episodes
                       SET collection_campaign_id=?,duplicate_of_episode_id=?
                       WHERE id=?""",
                    (campaign_id, duplicate_of, episode.id),
                )
    print("applied=1")


if __name__ == "__main__":
    main()
