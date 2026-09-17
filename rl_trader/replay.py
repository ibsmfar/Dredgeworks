from __future__ import annotations

import json
import hashlib
import os
import random
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np


@dataclass
class ExperienceEpisode:
    episode_id: str
    campaign_id: str
    policy_version: str
    frame_blocks: np.ndarray
    position_states: np.ndarray
    actions: np.ndarray
    rewards: np.ndarray
    dones: np.ndarray
    complete: bool = True
    variant_kind: str = "legacy"

    def validate(self) -> None:
        count = len(self.actions)
        if not self.episode_id or not self.campaign_id or not self.policy_version:
            raise ValueError("experience identifiers are required")
        if not self.variant_kind:
            raise ValueError("experience variant_kind is required")
        if self.frame_blocks.ndim != 3:
            raise ValueError("frame_blocks must be [decision, second, feature]")
        if self.position_states.ndim != 2:
            raise ValueError("position states must be [decision, feature]")
        if any(len(array) != count for array in (
            self.frame_blocks, self.position_states, self.rewards, self.dones
        )):
            raise ValueError("experience arrays must have the same decision count")
        if count == 0:
            raise ValueError("a persisted experience episode cannot be empty")
        if self.complete and not bool(self.dones[-1]):
            raise ValueError("a complete experience episode must terminate")
        if not self.complete and bool(self.dones[-1]):
            raise ValueError("an incomplete experience episode cannot contain terminal state")
        if not np.all(np.isfinite(self.frame_blocks)) or not np.all(np.isfinite(self.position_states)):
            raise ValueError("experience contains non-finite state")
        if not np.all(np.isfinite(self.rewards)):
            raise ValueError("experience contains non-finite rewards")


class PersistentReplayBuffer:
    def __init__(self, root: Path, capacity_episodes: int = 20_000) -> None:
        self.root = Path(root)
        self.shards = self.root / "experience"
        self.markets = self.root / "market_blocks"
        self.shards.mkdir(parents=True, exist_ok=True)
        self.markets.mkdir(parents=True, exist_ok=True)
        self.capacity = capacity_episodes
        self.connection = sqlite3.connect(self.root / "replay.sqlite")
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS episodes(
                episode_id TEXT PRIMARY KEY,
                campaign_id TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                relative_path TEXT NOT NULL,
                decisions INTEGER NOT NULL,
                priority REAL NOT NULL,
                variant_kind TEXT NOT NULL DEFAULT 'legacy',
                admission_id TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                last_sampled_at TEXT
            )"""
        )
        columns = {
            row[1] for row in self.connection.execute("PRAGMA table_info(episodes)")
        }
        if "variant_kind" not in columns:
            self.connection.execute(
                "ALTER TABLE episodes ADD COLUMN variant_kind TEXT NOT NULL DEFAULT 'legacy'"
            )
        if "admission_id" not in columns:
            self.connection.execute("ALTER TABLE episodes ADD COLUMN admission_id TEXT")
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS market_blocks(
                campaign_id TEXT PRIMARY KEY,
                relative_path TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                decisions INTEGER NOT NULL,
                seconds_per_decision INTEGER NOT NULL,
                features INTEGER NOT NULL
            )"""
        )
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS admissions(
                admission_id TEXT PRIMARY KEY,
                campaign_id TEXT NOT NULL,
                recovery_checkpoint TEXT,
                trajectory_path TEXT,
                trajectory_sha256 TEXT,
                episode_count INTEGER NOT NULL,
                committed_at_unix REAL NOT NULL
            )"""
        )
        self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_episodes_campaign ON episodes(campaign_id)"
        )
        self.connection.commit()

    def add(self, episode: ExperienceEpisode, priority: float = 1.0) -> None:
        self.add_many([episode], priorities={episode.episode_id: priority})

    def add_many(
        self,
        episodes: Iterable[ExperienceEpisode],
        *,
        priorities: dict[str, float] | None = None,
        admission: dict[str, Any] | None = None,
    ) -> list[str]:
        """Atomically admit a complete set of policy paths.

        Shards are fully written before one SQLite transaction exposes any of
        them to training. A crash can leave harmless orphan files, but never a
        partially visible campaign package.
        """
        items = list(episodes)
        if not items:
            return []
        if len({item.episode_id for item in items}) != len(items):
            raise ValueError("episode package contains duplicate identifiers")
        for item in items:
            item.validate()
            if not item.complete:
                raise ValueError("training replay accepts only terminal, validated episodes")
        existing = {
            row[0] for row in self.connection.execute(
                f"SELECT episode_id FROM episodes WHERE episode_id IN ({','.join('?' for _ in items)})",
                [item.episode_id for item in items],
            )
        }
        pending = [item for item in items if item.episode_id not in existing]
        if not pending:
            return []
        if admission is not None:
            campaign_ids = {item.campaign_id for item in pending}
            if len(campaign_ids) != 1 or admission.get("campaign_id") not in campaign_ids:
                raise ValueError("one admission package must belong to exactly one campaign")
            if not admission.get("admission_id"):
                raise ValueError("admission_id is required")
            existing_admission = self.connection.execute(
                "SELECT campaign_id FROM admissions WHERE admission_id=?",
                (admission["admission_id"],),
            ).fetchone()
            if existing_admission and existing_admission[0] != admission["campaign_id"]:
                raise ValueError("admission_id already belongs to another campaign")

        campaign_frames: dict[str, np.ndarray] = {}
        for item in pending:
            previous = campaign_frames.get(item.campaign_id)
            if previous is None:
                campaign_frames[item.campaign_id] = item.frame_blocks
            elif not np.array_equal(previous, item.frame_blocks):
                raise ValueError("variants from one campaign have different market blocks")

        staged_markets: list[tuple[str, Path, Path, str, tuple[int, int, int]]] = []
        market_paths: dict[str, str] = {}
        for campaign_id, frames in campaign_frames.items():
            digest = hashlib.sha256(frames.astype(np.float32, copy=False).tobytes()).hexdigest()
            existing_market = self.connection.execute(
                "SELECT relative_path,sha256,decisions,seconds_per_decision,features "
                "FROM market_blocks WHERE campaign_id=?",
                (campaign_id,),
            ).fetchone()
            if existing_market is not None:
                if (
                    str(existing_market[1]) != digest
                    or tuple(map(int, existing_market[2:])) != tuple(frames.shape)
                ):
                    raise ValueError("new variant conflicts with persisted campaign market blocks")
                market_paths[campaign_id] = str(existing_market[0])
                continue
            name = hashlib.sha256(campaign_id.encode()).hexdigest() + ".npz"
            relative = Path("market_blocks") / name
            target = self.root / relative
            with tempfile.NamedTemporaryFile(
                dir=self.markets, suffix=".npz", delete=False
            ) as handle:
                temporary = Path(handle.name)
            np.savez_compressed(temporary, frame_blocks=frames.astype(np.float32))
            staged_markets.append(
                (campaign_id, temporary, target, digest, tuple(map(int, frames.shape)))
            )
            market_paths[campaign_id] = str(relative)

        staged: list[tuple[ExperienceEpisode, Path, Path]] = []
        moved: list[Path] = []
        try:
            for item in pending:
                relative = Path("experience") / f"{item.episode_id}.npz"
                target = self.root / relative
                with tempfile.NamedTemporaryFile(
                    dir=self.shards, suffix=".npz", delete=False
                ) as handle:
                    temporary = Path(handle.name)
                np.savez_compressed(
                    temporary,
                    metadata=np.asarray(json.dumps({
                        "episode_id": item.episode_id,
                        "campaign_id": item.campaign_id,
                        "policy_version": item.policy_version,
                        "complete": item.complete,
                        "variant_kind": item.variant_kind,
                        "market_relative_path": market_paths[item.campaign_id],
                    }, sort_keys=True)),
                    position_states=item.position_states.astype(np.float32),
                    actions=item.actions.astype(np.int64),
                    rewards=item.rewards.astype(np.float32),
                    dones=item.dones.astype(np.bool_),
                )
                staged.append((item, temporary, target))
            for _, temporary, target, _, _ in staged_markets:
                os.replace(temporary, target)
                moved.append(target)
            for _, temporary, target in staged:
                os.replace(temporary, target)
                moved.append(target)

            admission_id = admission.get("admission_id") if admission else None
            with self.connection:
                self.connection.executemany(
                    "INSERT INTO market_blocks(campaign_id,relative_path,sha256,decisions,"
                    "seconds_per_decision,features) VALUES(?,?,?,?,?,?)",
                    [
                        (campaign_id, market_paths[campaign_id], digest, *shape)
                        for campaign_id, _, _, digest, shape in staged_markets
                    ],
                )
                if admission:
                    self.connection.execute(
                        """INSERT OR IGNORE INTO admissions(
                            admission_id,campaign_id,recovery_checkpoint,trajectory_path,
                            trajectory_sha256,episode_count,committed_at_unix
                        ) VALUES(?,?,?,?,?,?,?)""",
                        (
                            admission_id,
                            admission["campaign_id"],
                            admission.get("recovery_checkpoint"),
                            admission.get("trajectory_path"),
                            admission.get("trajectory_sha256"),
                            len(pending),
                            time.time(),
                        ),
                    )
                self.connection.executemany(
                    """INSERT INTO episodes(
                        episode_id,campaign_id,policy_version,relative_path,decisions,
                        priority,variant_kind,admission_id
                    ) VALUES(?,?,?,?,?,?,?,?)""",
                    [
                        (
                            item.episode_id,
                            item.campaign_id,
                            item.policy_version,
                            str(Path("experience") / f"{item.episode_id}.npz"),
                            len(item.actions),
                            max(float((priorities or {}).get(item.episode_id, 1.0)), 1e-6),
                            item.variant_kind,
                            admission_id,
                        )
                        for item in pending
                    ],
                )
                if admission:
                    self.connection.execute(
                        """UPDATE admissions SET episode_count=(
                               SELECT COUNT(*) FROM episodes WHERE admission_id=?
                           ) WHERE admission_id=?""",
                        (admission_id, admission_id),
                    )
        except Exception:
            for _, temporary, _, _, _ in staged_markets:
                temporary.unlink(missing_ok=True)
            for _, temporary, _ in staged:
                temporary.unlink(missing_ok=True)
            for target in moved:
                target.unlink(missing_ok=True)
            raise
        finally:
            for _, temporary, _, _, _ in staged_markets:
                temporary.unlink(missing_ok=True)
            for _, temporary, _ in staged:
                temporary.unlink(missing_ok=True)
        self._evict_complete_campaigns_if_needed()
        return [item.episode_id for item in pending]

    def _evict_complete_campaigns_if_needed(self) -> None:
        overflow = len(self) - self.capacity
        if overflow <= 0:
            return
        rows = self.connection.execute(
            """SELECT campaign_id,MIN(created_at) AS first_seen,COUNT(*) AS episode_count
               FROM episodes GROUP BY campaign_id ORDER BY first_seen,campaign_id"""
        ).fetchall()
        stale_campaigns: list[str] = []
        removed = 0
        for campaign_id, _, count in rows:
            stale_campaigns.append(campaign_id)
            removed += int(count)
            if removed >= overflow:
                break
        stale_rows = self.connection.execute(
            f"SELECT relative_path FROM episodes WHERE campaign_id IN ({','.join('?' for _ in stale_campaigns)})",
            stale_campaigns,
        ).fetchall()
        stale_markets = self.connection.execute(
            f"SELECT relative_path FROM market_blocks WHERE campaign_id IN ({','.join('?' for _ in stale_campaigns)})",
            stale_campaigns,
        ).fetchall()
        with self.connection:
            self.connection.executemany(
                "DELETE FROM episodes WHERE campaign_id=?",
                [(campaign_id,) for campaign_id in stale_campaigns],
            )
            self.connection.executemany(
                "DELETE FROM market_blocks WHERE campaign_id=?",
                [(campaign_id,) for campaign_id in stale_campaigns],
            )
        for (path,) in stale_rows:
            (self.root / path).unlink(missing_ok=True)
        for (path,) in stale_markets:
            (self.root / path).unlink(missing_ok=True)

    def sample_ids(self, count: int, alpha: float = 0.6, rng: random.Random | None = None) -> list[str]:
        rows = self.connection.execute("SELECT episode_id,priority FROM episodes").fetchall()
        if not rows:
            raise ValueError("replay buffer is empty")
        rng = rng or random.Random()
        weights = [max(priority, 1e-6) ** alpha for _, priority in rows]
        return rng.choices([episode_id for episode_id, _ in rows], weights=weights, k=count)

    def sample(
        self,
        count: int,
        alpha: float = 0.6,
        beta: float = 0.4,
        rng: random.Random | None = None,
    ) -> list[tuple[ExperienceEpisode, float]]:
        rows = self.connection.execute(
            "SELECT episode_id,campaign_id,priority FROM episodes"
        ).fetchall()
        if not rows:
            raise ValueError("replay buffer is empty")
        rng = rng or random.Random()
        grouped: dict[str, list[tuple[str, float]]] = {}
        for episode_id, campaign_id, priority in rows:
            grouped.setdefault(campaign_id, []).append((episode_id, max(float(priority), 1e-6)))
        campaign_ids = sorted(grouped)
        campaign_scaled = np.asarray([
            max(priority for _, priority in grouped[campaign_id]) ** alpha
            for campaign_id in campaign_ids
        ], dtype=np.float64)
        campaign_probabilities = campaign_scaled / campaign_scaled.sum()
        chosen_campaign_indices = rng.choices(
            range(len(campaign_ids)), weights=campaign_probabilities, k=count
        )
        chosen: list[tuple[str, float]] = []
        for campaign_index in chosen_campaign_indices:
            variants = grouped[campaign_ids[campaign_index]]
            variant_scaled = np.asarray([
                priority ** alpha for _, priority in variants
            ], dtype=np.float64)
            variant_probabilities = variant_scaled / variant_scaled.sum()
            variant_index = rng.choices(
                range(len(variants)), weights=variant_probabilities, k=1
            )[0]
            sample_probability = (
                campaign_probabilities[campaign_index] * variant_probabilities[variant_index]
            )
            # The correction target is uniform campaigns, then uniform paths
            # within a campaign. More generated paths never make a coin more
            # important than another coin.
            target_probability = 1.0 / (len(campaign_ids) * len(variants))
            weight = (target_probability / sample_probability) ** beta
            chosen.append((variants[variant_index][0], weight))
        raw_weights = np.asarray([weight for _, weight in chosen], dtype=np.float64)
        raw_weights /= raw_weights.max()
        return [
            (self.get(episode_id), float(weight))
            for (episode_id, _), weight in zip(chosen, raw_weights)
        ]

    def get(self, episode_id: str) -> ExperienceEpisode:
        row = self.connection.execute(
            "SELECT relative_path FROM episodes WHERE episode_id=?", (episode_id,)
        ).fetchone()
        if row is None:
            raise KeyError(episode_id)
        with np.load(self.root / row[0], allow_pickle=False) as data:
            metadata = json.loads(str(data["metadata"]))
            if "frame_blocks" in data:
                frame_blocks = data["frame_blocks"].copy()
            else:
                market_path = metadata.get("market_relative_path")
                if not market_path:
                    raise RuntimeError("compact experience has no market block reference")
                with np.load(self.root / market_path, allow_pickle=False) as market:
                    frame_blocks = market["frame_blocks"].copy()
            episode = ExperienceEpisode(
                episode_id=metadata["episode_id"],
                campaign_id=metadata["campaign_id"],
                policy_version=metadata["policy_version"],
                frame_blocks=frame_blocks,
                position_states=data["position_states"].copy(),
                actions=data["actions"].copy(),
                rewards=data["rewards"].copy(),
                dones=data["dones"].copy(),
                complete=bool(metadata.get("complete", True)),
                variant_kind=metadata.get("variant_kind", "legacy"),
            )
        episode.validate()
        return episode

    def update_priorities(self, values: dict[str, float]) -> None:
        with self.connection:
            self.connection.executemany(
                "UPDATE episodes SET priority=? WHERE episode_id=?",
                [(max(float(priority), 1e-6), episode_id) for episode_id, priority in values.items()],
            )

    def delete(self, episode_id: str) -> None:
        row = self.connection.execute(
            "SELECT relative_path,campaign_id FROM episodes WHERE episode_id=?", (episode_id,)
        ).fetchone()
        if row:
            (self.root / row[0]).unlink(missing_ok=True)
            with self.connection:
                self.connection.execute("DELETE FROM episodes WHERE episode_id=?", (episode_id,))
                remaining = self.connection.execute(
                    "SELECT 1 FROM episodes WHERE campaign_id=? LIMIT 1", (row[1],)
                ).fetchone()
                if remaining is None:
                    market = self.connection.execute(
                        "SELECT relative_path FROM market_blocks WHERE campaign_id=?", (row[1],)
                    ).fetchone()
                    self.connection.execute(
                        "DELETE FROM market_blocks WHERE campaign_id=?", (row[1],)
                    )
                    if market:
                        (self.root / market[0]).unlink(missing_ok=True)

    def delete_campaign(self, campaign_id: str) -> None:
        rows = self.connection.execute(
            "SELECT relative_path FROM episodes WHERE campaign_id=?", (campaign_id,)
        ).fetchall()
        market = self.connection.execute(
            "SELECT relative_path FROM market_blocks WHERE campaign_id=?", (campaign_id,)
        ).fetchone()
        with self.connection:
            self.connection.execute("DELETE FROM episodes WHERE campaign_id=?", (campaign_id,))
            self.connection.execute("DELETE FROM market_blocks WHERE campaign_id=?", (campaign_id,))
        for (path,) in rows:
            (self.root / path).unlink(missing_ok=True)
        if market:
            (self.root / market[0]).unlink(missing_ok=True)

    def campaign_count(self) -> int:
        return int(self.connection.execute(
            "SELECT COUNT(DISTINCT campaign_id) FROM episodes"
        ).fetchone()[0])

    def variant_counts(self) -> dict[str, int]:
        return {
            str(kind): int(count)
            for kind, count in self.connection.execute(
                "SELECT variant_kind,COUNT(*) FROM episodes GROUP BY variant_kind"
            )
        }

    def max_decisions(self) -> int:
        return int(self.connection.execute("SELECT COALESCE(MAX(decisions),0) FROM episodes").fetchone()[0])

    def ids(self) -> list[str]:
        return [row[0] for row in self.connection.execute(
            "SELECT episode_id FROM episodes ORDER BY created_at,episode_id"
        )]

    def __len__(self) -> int:
        return int(self.connection.execute("SELECT COUNT(*) FROM episodes").fetchone()[0])

    def close(self) -> None:
        self.connection.close()
