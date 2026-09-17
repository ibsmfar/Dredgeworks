from __future__ import annotations

import hashlib
import fcntl
import json
import os
import sqlite3
import tempfile
from dataclasses import asdict, fields
from pathlib import Path
from typing import Iterable

import numpy as np

from .contracts import BundleEstimate, FunnelSnapshot, MarketFrame, Trajectory


def trajectory_from_frames(
    campaign_id: str,
    mint: str,
    source: str,
    schema_version: str,
    names: tuple[str, ...],
    frames: Iterable[MarketFrame],
    activation: FunnelSnapshot,
    bundle: BundleEstimate,
    retirement_reason: str,
) -> Trajectory:
    frames = tuple(frames)
    if not frames:
        raise ValueError("cannot construct an empty trajectory")
    trajectory = Trajectory(
        campaign_id=campaign_id,
        mint=mint,
        source=source,
        feature_schema_version=schema_version,
        feature_names=names,
        timestamps_ms=np.asarray([frame.timestamp_ms for frame in frames], dtype=np.int64),
        features=np.stack([frame.features for frame in frames]).astype(np.float32),
        mark_prices_usd=np.asarray([frame.mark_price_usd for frame in frames], dtype=np.float64),
        buy_prices_usd=np.asarray([frame.buy_price_usd for frame in frames], dtype=np.float64),
        sell_prices_usd=np.asarray([frame.sell_price_usd for frame in frames], dtype=np.float64),
        token_reserves=np.asarray([frame.token_reserve for frame in frames], dtype=np.float64),
        quote_reserves_usd=np.asarray([frame.quote_reserve_usd for frame in frames], dtype=np.float64),
        executable_buy=np.asarray([frame.executable_buy for frame in frames], dtype=np.bool_),
        executable_sell=np.asarray([frame.executable_sell for frame in frames], dtype=np.bool_),
        collector_healthy=np.asarray([frame.collector_healthy for frame in frames], dtype=np.bool_),
        activation=asdict(activation),
        bundle=asdict(bundle),
        retirement_reason=retirement_reason,
        virtual_quote_reserves_usd=np.asarray([frame.virtual_quote_reserve_usd for frame in frames], dtype=np.float64),
    )
    trajectory.validate()
    return trajectory


class TrajectoryStore:
    """Immutable compressed trajectory shards plus a transactional index."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.shards = self.root / "trajectories"
        self.shards.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.root / "index.sqlite")
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=FULL")
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS trajectories(
                campaign_id TEXT PRIMARY KEY,
                mint TEXT NOT NULL,
                source TEXT NOT NULL,
                activated_at_ms INTEGER NOT NULL,
                ended_at_ms INTEGER NOT NULL,
                seconds INTEGER NOT NULL,
                feature_schema_version TEXT NOT NULL,
                relative_path TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                retirement_reason TEXT NOT NULL,
                admitted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        self.connection.commit()

    def put(self, trajectory: Trajectory) -> Path:
        trajectory.validate()
        if Path(trajectory.campaign_id).name != trajectory.campaign_id or trajectory.campaign_id in {"", ".", ".."}:
            raise ValueError("invalid campaign shard identifier")
        # Serialize the file/index decision across writers. Re-running the same
        # materialization is idempotent; a repair must use a new corpus/version,
        # never replace bytes behind an already admitted campaign ID.
        with (self.root / "writer.lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            row = self.connection.execute(
                "SELECT relative_path FROM trajectories WHERE campaign_id=?",
                (trajectory.campaign_id,),
            ).fetchone()
            if row is not None:
                previous = self.get(trajectory.campaign_id, verify_hash=True)
                for field in fields(Trajectory):
                    left, right = getattr(previous, field.name), getattr(trajectory, field.name)
                    equal = np.array_equal(left, right) if isinstance(left, np.ndarray) else left == right
                    if not equal:
                        raise ValueError(f"immutable trajectory differs: {trajectory.campaign_id} ({field.name})")
                return self.root / row[0]
            target = self.shards / f"{trajectory.campaign_id}.npz"
            if target.exists():
                raise ValueError(f"unindexed trajectory shard requires recovery: {target}")
            return self._put_new(trajectory)

    def _put_new(self, trajectory: Trajectory) -> Path:
        relative = Path("trajectories") / f"{trajectory.campaign_id}.npz"
        target = self.root / relative
        metadata = json.dumps(
            {
                "campaign_id": trajectory.campaign_id,
                "mint": trajectory.mint,
                "source": trajectory.source,
                "feature_schema_version": trajectory.feature_schema_version,
                "feature_names": trajectory.feature_names,
                "activation": trajectory.activation,
                "bundle": trajectory.bundle,
                "retirement_reason": trajectory.retirement_reason,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        with tempfile.NamedTemporaryFile(dir=self.shards, suffix=".npz", delete=False) as handle:
            temporary = Path(handle.name)
        try:
            np.savez_compressed(
                temporary,
                metadata=np.asarray(metadata),
                timestamps_ms=trajectory.timestamps_ms,
                features=trajectory.features,
                mark_prices_usd=trajectory.mark_prices_usd,
                buy_prices_usd=trajectory.buy_prices_usd,
                sell_prices_usd=trajectory.sell_prices_usd,
                token_reserves=trajectory.token_reserves,
                quote_reserves_usd=trajectory.quote_reserves_usd,
                executable_buy=trajectory.executable_buy,
                executable_sell=trajectory.executable_sell,
                collector_healthy=trajectory.collector_healthy,
                **({"virtual_quote_reserves_usd": trajectory.virtual_quote_reserves_usd}
                   if trajectory.virtual_quote_reserves_usd is not None else {}),
            )
            digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        with self.connection:
            self.connection.execute(
                """INSERT INTO trajectories(
                       campaign_id,mint,source,activated_at_ms,ended_at_ms,seconds,
                       feature_schema_version,relative_path,sha256,retirement_reason
                   ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    trajectory.campaign_id,
                    trajectory.mint,
                    trajectory.source,
                    int(trajectory.timestamps_ms[0]),
                    int(trajectory.timestamps_ms[-1]),
                    len(trajectory.timestamps_ms),
                    trajectory.feature_schema_version,
                    str(relative),
                    digest,
                    trajectory.retirement_reason,
                ),
            )
        return target

    def get(self, campaign_id: str, verify_hash: bool = True) -> Trajectory:
        row = self.connection.execute(
            "SELECT relative_path,sha256 FROM trajectories WHERE campaign_id=?", (campaign_id,)
        ).fetchone()
        if row is None:
            raise KeyError(campaign_id)
        path = self.root / row[0]
        if verify_hash and hashlib.sha256(path.read_bytes()).hexdigest() != row[1]:
            raise ValueError(f"trajectory shard hash mismatch: {campaign_id}")
        with np.load(path, allow_pickle=False) as data:
            metadata = json.loads(str(data["metadata"]))
            trajectory = Trajectory(
                campaign_id=metadata["campaign_id"],
                mint=metadata["mint"],
                source=metadata["source"],
                feature_schema_version=metadata["feature_schema_version"],
                feature_names=tuple(metadata["feature_names"]),
                timestamps_ms=data["timestamps_ms"].copy(),
                features=data["features"].copy(),
                mark_prices_usd=data["mark_prices_usd"].copy(),
                buy_prices_usd=data["buy_prices_usd"].copy(),
                sell_prices_usd=data["sell_prices_usd"].copy(),
                token_reserves=data["token_reserves"].copy(),
                quote_reserves_usd=data["quote_reserves_usd"].copy(),
                executable_buy=data["executable_buy"].copy(),
                executable_sell=data["executable_sell"].copy(),
                collector_healthy=data["collector_healthy"].copy(),
                activation=metadata["activation"],
                bundle=metadata["bundle"],
                retirement_reason=metadata["retirement_reason"],
                virtual_quote_reserves_usd=(data["virtual_quote_reserves_usd"].copy()
                                            if "virtual_quote_reserves_usd" in data else None),
            )
        trajectory.validate()
        return trajectory

    def ids(self) -> list[str]:
        return [row[0] for row in self.connection.execute(
            "SELECT campaign_id FROM trajectories ORDER BY activated_at_ms,campaign_id"
        )]

    def close(self) -> None:
        self.connection.close()
