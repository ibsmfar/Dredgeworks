from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..collector_db import CollectorDatabase, materialize_campaign
from ..config import EnvironmentConfig
from ..environment import ReplayEnvironment
from ..scaler import FeatureScaler
from ..trajectory import TrajectoryStore


def sync_retired_campaigns(collector_path: Path, trajectory_root: Path) -> dict:
    """Materialize only newly retired campaigns; collector remains read-only."""
    database = CollectorDatabase(collector_path)
    store = TrajectoryStore(trajectory_root)
    existing = set(store.ids())
    stored: list[str] = []
    rejected: dict[str, str] = {}
    for campaign_id in database.campaign_ids("retired"):
        if campaign_id in existing:
            continue
        try:
            store.put(materialize_campaign(database, campaign_id))
            stored.append(campaign_id)
        except Exception as error:
            rejected[campaign_id] = str(error)
    total = len(store.ids())
    database.close()
    store.close()
    return {"newly_stored": stored, "rejected": rejected, "total": total}


def _fixed_return(trajectory, exposure: float, environment_config: EnvironmentConfig) -> float:
    environment = ReplayEnvironment(trajectory, environment_config)
    observation = environment.reset()
    action = min(
        range(len(environment_config.exposure_levels)),
        key=lambda index: abs(environment_config.exposure_levels[index] - exposure),
    )
    reward = 0.0
    while observation is not None:
        result = environment.step(action)
        reward += result.reward
        observation = result.observation
    return float(np.expm1(reward))


def prepare_split(
    trajectory_root: Path,
    output_root: Path,
    *,
    train_fraction: float = 0.70,
    validation_fraction: float = 0.15,
    replace: bool = False,
) -> dict:
    """Freeze a chronological split without allowing a mint across partitions."""
    if not 0 < train_fraction < 1 or not 0 < validation_fraction < 1:
        raise ValueError("split fractions must be in (0,1)")
    if train_fraction + validation_fraction >= 1:
        raise ValueError("train and validation fractions must leave a test partition")
    output_root = Path(output_root)
    if (output_root / "split.json").exists() and not replace:
        raise ValueError(
            f"prepared split already exists: {output_root}; pass replace=True explicitly"
        )
    store = TrajectoryStore(trajectory_root)
    rows = list(store.connection.execute(
        "SELECT campaign_id,mint,activated_at_ms,ended_at_ms,sha256 "
        "FROM trajectories ORDER BY activated_at_ms,campaign_id"
    ))
    if len(rows) < 10:
        raise ValueError("at least ten trajectories are required")
    train_end = max(1, min(len(rows) - 2, int(len(rows) * train_fraction)))
    validation_end = max(
        train_end + 1,
        min(len(rows) - 1, int(len(rows) * (train_fraction + validation_fraction))),
    )

    raw_partition: dict[str, str] = {}
    for index, row in enumerate(rows):
        raw_partition[row[0]] = (
            "train" if index < train_end else
            "validation" if index < validation_end else "test"
        )
    partition_order = {"train": 0, "validation": 1, "test": 2}
    first_partition_by_mint: dict[str, str] = {}
    for campaign_id, mint, *_ in rows:
        partition = raw_partition[campaign_id]
        current = first_partition_by_mint.get(mint)
        if current is None or partition_order[partition] < partition_order[current]:
            first_partition_by_mint[mint] = partition

    partitions = {"train": [], "validation": [], "test": []}
    excluded_later_repeats: list[dict[str, str]] = []
    hashes: dict[str, str] = {}
    for campaign_id, mint, _activated, _ended, digest in rows:
        partition = raw_partition[campaign_id]
        hashes[campaign_id] = digest
        if first_partition_by_mint[mint] != partition:
            excluded_later_repeats.append({
                "campaign_id": campaign_id,
                "mint": mint,
                "raw_partition": partition,
                "retained_partition": first_partition_by_mint[mint],
            })
            continue
        partitions[partition].append(campaign_id)
    if any(not ids for ids in partitions.values()):
        raise ValueError("mint de-duplication left an empty partition")

    output_root.mkdir(parents=True, exist_ok=True)
    training = [store.get(campaign_id) for campaign_id in partitions["train"]]
    scaler = FeatureScaler.fit(training, clip=20.0)
    scaler.save(output_root / "scaler.npz")

    environment = EnvironmentConfig()
    audits: list[dict] = []
    for partition, ids in partitions.items():
        if partition == "test":
            continue
        for campaign_id in ids:
            trajectory = store.get(campaign_id, verify_hash=False)
            start = environment.decision_interval_seconds - 1
            base = float(trajectory.mark_prices_usd[start])
            future = trajectory.mark_prices_usd[start:]
            audits.append({
                "campaign_id": campaign_id,
                "mint": trajectory.mint,
                "partition": partition,
                "activated_at_ms": int(trajectory.timestamps_ms[0]),
                "seconds": len(trajectory.timestamps_ms),
                "maximum_mark_upside_pct": float((np.max(future) / base - 1.0) * 100.0),
                "maximum_mark_downside_pct": float((np.min(future) / base - 1.0) * 100.0),
                "fixed_100_return_pct": _fixed_return(trajectory, 1.0, environment) * 100.0,
            })

    manifest = {
        "version": "rl_v2_chronological_mint_disjoint_v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "trajectory_root": str(Path(trajectory_root).resolve()),
        "rule": (
            "chronological campaign cutoffs; if a mint reappears in a later raw "
            "partition, the later campaign is excluded rather than leaked"
        ),
        "fractions": {
            "train": train_fraction,
            "validation": validation_fraction,
            "test": 1.0 - train_fraction - validation_fraction,
        },
        "partitions": partitions,
        "excluded_later_repeats": excluded_later_repeats,
        "trajectory_sha256": hashes,
    }
    encoded = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    (output_root / "split.json").write_text(encoded)
    (output_root / "split.sha256").write_text(
        hashlib.sha256(encoded.encode()).hexdigest() + "\n"
    )
    (output_root / "campaign_audit.json").write_text(
        json.dumps(audits, indent=2, sort_keys=True) + "\n"
    )
    summary = {
        "source_campaigns": len(rows),
        "train_campaigns": len(partitions["train"]),
        "validation_campaigns": len(partitions["validation"]),
        "test_campaigns": len(partitions["test"]),
        "excluded_later_repeat_campaigns": len(excluded_later_repeats),
        "feature_count": len(scaler.feature_names),
        "scaler": str((output_root / "scaler.npz").resolve()),
        "split": str((output_root / "split.json").resolve()),
        "partition_audit": {
            partition: {
                "campaigns": len([row for row in audits if row["partition"] == partition]),
                "campaigns_with_50pct_mark_upside": len([
                    row for row in audits
                    if row["partition"] == partition
                    and row["maximum_mark_upside_pct"] >= 50.0
                ]),
                "campaigns_with_100pct_mark_upside": len([
                    row for row in audits
                    if row["partition"] == partition
                    and row["maximum_mark_upside_pct"] >= 100.0
                ]),
                "always_full_profitable_campaigns": len([
                    row for row in audits
                    if row["partition"] == partition
                    and row["fixed_100_return_pct"] > 0.0
                ]),
            }
            for partition in ("train", "validation")
        },
        "test_outcomes": "sealed; no future-derived test audit was written",
    }
    (output_root / "prepare_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n"
    )
    store.close()
    return summary
