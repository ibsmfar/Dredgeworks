from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import shutil
import time
from dataclasses import fields
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import torch

from .config import AgentConfig, EnvironmentConfig, FeatureConfig, OBSERVED_SCHEMAS, OBSERVED_EXECUTION
from .collector_db import materialize_all_retired
from .counterfactual import generate_counterfactuals
from .environment import POSITION_FEATURE_NAMES, ReplayEnvironment
from .model import RecurrentDistributionalQ
from .live_service import LiveLearningService
from .replay import PersistentReplayBuffer
from .scaler import FeatureScaler
from .synthetic import synthetic_trajectory
from .trainer import Trainer, choose_device, rollout_episode
from .trajectory import TrajectoryStore
from .corpus_queue import atomic_json


def _config_from_dict(cls, values):
    allowed = {field.name for field in fields(cls)}
    return cls(**{key: value for key, value in values.items() if key in allowed})


def command_smoke(args: argparse.Namespace) -> None:
    root = Path(args.output)
    if root.exists() and args.replace:
        shutil.rmtree(root)
    trajectory_store = TrajectoryStore(root / "market")
    trajectories = [
        synthetic_trajectory("runner", pattern="runner"),
        synthetic_trajectory("rug", pattern="rug", start_ms=1_800_001_000_000),
        synthetic_trajectory("chop", pattern="chop", start_ms=1_800_002_000_000),
    ]
    for trajectory in trajectories:
        trajectory_store.put(trajectory)
    scaler = FeatureScaler.fit(trajectories)
    scaler.save(root / "scaler.npz")
    replay = PersistentReplayBuffer(root / "replay")
    agent = AgentConfig(batch_size=2, burn_in_steps=1, unroll_steps=4, n_step=2,
                        target_update_steps=2, checkpoint_steps=10)
    trainer = Trainer(
        len(trajectories[0].feature_names), EnvironmentConfig(), agent, replay,
        root / "models", args.device, scaler,
    )
    generated = trainer.collect_rollouts(trajectories, epsilon=1.0, policy_version="smoke-random")
    metrics = [trainer.train_step() for _ in range(args.steps)]
    checkpoint = trainer.save_checkpoint(root / "models" / "smoke-final.pt", metrics[-1])
    print(json.dumps({
        "status": "ok",
        "device": str(trainer.device),
        "trajectories": len(trajectories),
        "rollouts": generated,
        "optimizer_steps": args.steps,
        "last_metrics": metrics[-1],
        "checkpoint": str(checkpoint),
    }, indent=2, sort_keys=True))


def command_materialize(args: argparse.Namespace) -> None:
    result = materialize_all_retired(Path(args.collector_db), Path(args.trajectory_store))
    counts = {"stored": 0, "rejected": 0}
    for status in result.values():
        counts["stored" if status == "stored" else "rejected"] += 1
    print(json.dumps({"counts": counts, "campaigns": result}, indent=2, sort_keys=True))


def command_live(args: argparse.Namespace) -> None:
    service = LiveLearningService(
        Path(args.collector_db), Path(args.output), epsilon_start=args.epsilon_start,
        epsilon_end=args.epsilon_end, epsilon_decay_steps=args.epsilon_decay_steps,
        train_every_seconds=args.train_every_seconds, train_steps=args.train_steps,
        max_train_steps_per_campaign=args.max_train_steps_per_campaign,
        device=args.device,
    )
    service.run(once=args.once)


def command_backfill_counterfactuals(args: argparse.Namespace) -> None:
    root = Path(args.agent_root)
    store = TrajectoryStore(root / "market")
    replay = PersistentReplayBuffer(root / "replay")
    latest = root / "models" / "latest.pt"
    recovery_dir = root / "models" / "recovery"
    recovery_dir.mkdir(parents=True, exist_ok=True)
    recovery: Path | None = recovery_dir / f"pre-counterfactual-backfill-{time.time_ns()}.pt"
    if latest.exists():
        shutil.copy2(latest, recovery)
        latest_manifest = latest.with_suffix(latest.suffix + ".json")
        if latest_manifest.exists():
            shutil.copy2(latest_manifest, recovery.with_suffix(recovery.suffix + ".json"))
    else:
        recovery = None
    added = 0
    campaigns = 0
    rejected: dict[str, str] = {}
    environment = EnvironmentConfig()
    for campaign_id in store.ids():
        try:
            trajectory = store.get(campaign_id)
            episodes = generate_counterfactuals(trajectory, environment)
            row = store.connection.execute(
                "SELECT relative_path,sha256 FROM trajectories WHERE campaign_id=?",
                (campaign_id,),
            ).fetchone()
            trajectory_path = store.root / row[0]
            priorities = {episode.episode_id: 1.0 for episode in episodes}
            inserted = replay.add_many(
                episodes,
                priorities=priorities,
                admission={
                    "admission_id": f"{campaign_id}--counterfactual-backfill-v1",
                    "campaign_id": campaign_id,
                    "recovery_checkpoint": str(recovery) if recovery else "",
                    "trajectory_path": str(trajectory_path),
                    "trajectory_sha256": row[1] or hashlib.sha256(
                        trajectory_path.read_bytes()
                    ).hexdigest(),
                },
            )
            if inserted:
                campaigns += 1
                added += len(inserted)
        except Exception as error:
            rejected[campaign_id] = str(error)
    print(json.dumps({
        "status": "ok" if not rejected else "completed_with_rejections",
        "campaigns_backfilled": campaigns,
        "episodes_added": added,
        "replay_campaigns": replay.campaign_count(),
        "replay_episodes": len(replay),
        "variant_counts": replay.variant_counts(),
        "recovery_checkpoint": str(recovery) if recovery else None,
        "rejected": rejected,
    }, indent=2, sort_keys=True))
    replay.close()
    store.close()


def chronological_mint_disjoint_split(
    trajectories,
    train_fraction: float,
    development_fraction: float,
) -> dict:
    if len(trajectories) < 3:
        raise ValueError("at least three chronological campaigns are required")
    trajectories.sort(key=lambda item: (int(item.timestamps_ms[0]), item.campaign_id))
    train_end = min(
        max(1, int(len(trajectories) * train_fraction)), len(trajectories) - 2
    )
    development_end = max(train_end + 1, int(len(trajectories) *
                                               (train_fraction + development_fraction)))
    development_end = min(development_end, len(trajectories) - 1)
    proposed = {
        "train": trajectories[:train_end],
        "development": trajectories[train_end:development_end],
        "test": trajectories[development_end:],
    }
    mint_partitions: dict[str, set[str]] = {}
    for partition, rows in proposed.items():
        for row in rows:
            mint_partitions.setdefault(row.mint, set()).add(partition)
    purged_mints = sorted(
        mint for mint, partitions in mint_partitions.items() if len(partitions) > 1
    )
    purged = set(purged_mints)
    retained = {
        partition: [row for row in rows if row.mint not in purged]
        for partition, rows in proposed.items()
    }
    time_purged = []
    for earlier, later in (("train", "development"), ("development", "test")):
        boundary = int(proposed[later][0].timestamps_ms[0])
        time_purged.extend(row.campaign_id for row in retained[earlier]
                           if int(row.timestamps_ms[-1]) >= boundary)
        retained[earlier] = [row for row in retained[earlier]
                             if int(row.timestamps_ms[-1]) < boundary]
    if any(not retained[partition] for partition in ("train", "development", "test")):
        raise ValueError("mint-disjoint purge left an empty chronological partition")
    manifest = {
        "version": "rl_chronological_mint_time_disjoint_split_v3",
        "rule": (
            "campaign activation timestamp; no random row split; any mint crossing a "
            "time boundary is purged from every partition; prior campaigns ending "
            "on or after the next partition starts are also purged"
        ),
        "train": [item.campaign_id for item in retained["train"]],
        "development": [item.campaign_id for item in retained["development"]],
        "test": [item.campaign_id for item in retained["test"]],
        "purged_cross_boundary_mints": purged_mints,
        "purged_cross_boundary_time_campaigns": time_purged,
        "purged_campaigns": sum(
            row.mint in purged for rows in proposed.values() for row in rows
        ),
        "boundaries_ms": {
            "train_last": int(trajectories[train_end - 1].timestamps_ms[0]),
            "development_first": int(trajectories[train_end].timestamps_ms[0]),
            "development_last": int(trajectories[development_end - 1].timestamps_ms[0]),
            "test_first": int(trajectories[development_end].timestamps_ms[0]),
        },
    }
    return manifest


def command_split(args: argparse.Namespace) -> None:
    store = TrajectoryStore(Path(args.trajectory_store))
    rows = store.connection.execute("SELECT campaign_id,mint,activated_at_ms,ended_at_ms,sha256,feature_schema_version FROM trajectories ORDER BY activated_at_ms,campaign_id").fetchall()
    schemas = {row[5] for row in rows}
    if len(schemas) != 1 or not schemas <= {FeatureConfig().schema_version, *OBSERVED_SCHEMAS}:
        raise ValueError("cannot split mixed or obsolete feature schemas")
    # Boundary selection reads identifiers/timestamps only, not test prices.
    trajectories = [SimpleNamespace(campaign_id=row[0], mint=row[1],
                                    timestamps_ms=np.asarray([row[2], row[3]])) for row in rows]
    manifest = chronological_mint_disjoint_split(
        trajectories, args.train_fraction, args.development_fraction
    )
    path = Path(args.output)
    if path.exists():
        raise ValueError("split is immutable; choose a new output path")
    manifest["trajectory_sha256"] = {row[0]: row[4] for row in rows}
    manifest["feature_schema_version"] = rows[0][5]
    manifest["test_authorization"] = None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps({key: len(manifest[key]) for key in ("train", "development", "test")}, indent=2))
    store.close()


def verified_partition(store, manifest, partition):
    if (store.root / "TRAINING_BLOCKED.json").exists():
        raise ValueError(f"corpus admission blocked; inspect {store.root / 'TRAINING_BLOCKED.json'}")
    if manifest.get("version") != "rl_chronological_mint_time_disjoint_split_v3":
        raise ValueError("training/evaluation requires a frozen hash-pinned v3 split")
    if manifest.get("feature_schema_version") not in {FeatureConfig().schema_version, *OBSERVED_SCHEMAS}:
        raise ValueError("split feature schema is obsolete")
    rows = []
    for identifier in manifest[partition]:
        current = store.connection.execute("SELECT sha256 FROM trajectories WHERE campaign_id=?", (identifier,)).fetchone()
        if current is None or current[0] != manifest["trajectory_sha256"].get(identifier):
            raise ValueError(f"frozen trajectory changed or disappeared: {identifier}")
        trajectory = store.get(identifier)
        if trajectory.feature_schema_version != manifest["feature_schema_version"]:
            raise ValueError("trajectory schema differs from frozen split")
        rows.append(trajectory)
    return rows


def command_train(args: argparse.Namespace) -> None:
    if args.cycles <= 0 or args.steps_per_cycle <= 0 or args.scaler_frames_per_campaign <= 0:
        raise ValueError("cycles, steps, and scaler sample count must be positive")
    store = TrajectoryStore(Path(args.trajectory_store))
    manifest = json.loads(Path(args.split_manifest).read_text())
    train = verified_partition(store, manifest, "train")
    if not train:
        raise ValueError("split manifest contains no training campaigns")
    scaler = FeatureScaler.fit(train, max_frames_per_campaign=args.scaler_frames_per_campaign)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    shutil.copy2(args.split_manifest, output / "split.json")
    scaler.save(output / "scaler.npz")
    config = AgentConfig(batch_size=args.batch_size, random_seed=args.seed, n_step=args.n_step)
    environment = EnvironmentConfig(pool_fee_fraction=args.pool_fee_fraction,
                                    network_fee_usd_per_swap=args.network_fee_usd,
                                    execution_model=(OBSERVED_EXECUTION if manifest["feature_schema_version"] in OBSERVED_SCHEMAS
                                                     else EnvironmentConfig().execution_model),
                                    slippage_fraction=getattr(args, "slippage_fraction", 0.),
                                    max_trade_to_quote_reserve=getattr(args, "max_trade_to_quote_reserve", .05))
    (output / "run_config.json").write_text(json.dumps({"agent": vars(config), "environment": vars(environment),
        "split_sha256": hashlib.sha256(Path(args.split_manifest).read_bytes()).hexdigest(),
        "scaler_sha256": hashlib.sha256((output / "scaler.npz").read_bytes()).hexdigest()}, indent=2))
    variants_per_campaign = (8 if args.bootstrap_counterfactuals else 0) + args.cycles
    replay = PersistentReplayBuffer(
        output / "replay",
        capacity_episodes=max(
            config.replay_capacity_episodes,
            len(train) * max(1, variants_per_campaign) + 100,
        ),
    )
    trainer = Trainer(len(train[0].feature_names), environment, config,
                      replay, output / "models", args.device, scaler)
    trainer.save_checkpoint(output / "models" / "initial.pt", {"phase": "untrained_initialization"})
    bootstrap_episodes = 0
    if args.bootstrap_counterfactuals:
        for index, trajectory in enumerate(train, 1):
            counterfactuals = generate_counterfactuals(
                trajectory, trainer.environment_config
            )
            base_index = trainer.environment_config.decision_interval_seconds - 1
            base = float(trajectory.mark_prices_usd[base_index])
            future = trajectory.mark_prices_usd[base_index:]
            maximum_upside = max(0.0, float(np.max(future) / base - 1.0)) if base > 0 else 0.0
            maximum_downside = max(0.0, float(1.0 - np.min(future) / base)) if base > 0 else 0.0
            # Outcome-aware sampling is legal only inside the training partition.
            # Importance weights correct the optimized distribution back toward
            # uniform natural campaigns; this merely ensures rare extremes are
            # encountered early enough to learn from them.
            priority = 1.0 + min(
                15.0, 3.0 * math.log1p(max(maximum_upside, maximum_downside))
            )
            replay.add_many(
                counterfactuals,
                priorities={episode.episode_id: priority for episode in counterfactuals},
            )
            bootstrap_episodes += len(counterfactuals)
            if index % 100 == 0 or index == len(train):
                print(json.dumps({
                    "phase": "counterfactual_bootstrap",
                    "campaigns_complete": index,
                    "campaigns_total": len(train),
                    "replay_episodes": len(replay),
                }), flush=True)
    history = []
    total_steps = args.cycles * args.steps_per_cycle
    for cycle in range(args.cycles):
        fraction = cycle / max(args.cycles - 1, 1)
        epsilon = args.epsilon_start + fraction * (args.epsilon_end - args.epsilon_start)
        trainer.collect_rollouts(train, epsilon=epsilon, policy_version=f"cycle-{cycle:04d}")
        for _ in range(args.steps_per_cycle):
            progress = len(history) / max(total_steps - 1, 1)
            beta = args.importance_beta_start + progress * (
                args.importance_beta_end - args.importance_beta_start
            )
            history.append(trainer.train_step(importance_beta=beta))
            if len(history) % 25 == 0:
                print(json.dumps({"phase": "training", "cycle": cycle,
                                  "optimizer_step": trainer.step_count, "metrics": history[-1]}), flush=True)
        trainer.save_checkpoint(output / "models" / f"cycle-{cycle:04d}.pt", history[-1])
    checkpoint = trainer.save_checkpoint(output / "models" / "final.pt", history[-1])
    (output / "training_metrics.jsonl").write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in history)
    )
    print(json.dumps({
        "status": "ok", "checkpoint": str(checkpoint), "device": str(trainer.device),
        "campaigns": len(train), "replay_episodes": len(replay),
        "counterfactual_bootstrap_episodes": bootstrap_episodes,
        "optimizer_steps": trainer.step_count,
    }, indent=2, sort_keys=True))


def _load_policy(checkpoint_path: Path, feature_count: int, device: torch.device):
    checkpoint = torch.load(checkpoint_path, map_location=device, weights_only=False)
    if checkpoint.get("environment_config", {}).get("execution_model") not in {EnvironmentConfig().execution_model, OBSERVED_EXECUTION}:
        raise ValueError("checkpoint predates corrected virtual-reserve execution semantics")
    agent = _config_from_dict(AgentConfig, checkpoint["agent_config"])
    environment = _config_from_dict(EnvironmentConfig, checkpoint["environment_config"])
    model = RecurrentDistributionalQ(feature_count, len(POSITION_FEATURE_NAMES),
                                     len(environment.exposure_levels), agent).to(device)
    model.load_state_dict(checkpoint["online"])
    model.eval()
    return model, environment


def _fixed_exposure_return(
    trajectory,
    environment_config: EnvironmentConfig,
    exposure: float,
) -> float:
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
    return math.exp(reward) - 1.0


def command_evaluate(args: argparse.Namespace) -> None:
    store = TrajectoryStore(Path(args.trajectory_store))
    manifest = json.loads(Path(args.split_manifest).read_text())
    if args.partition == "test":
        if not args.test_authorization:
            raise ValueError("test evaluation requires a separately frozen policy authorization")
        authorization = json.loads(Path(args.test_authorization).read_text())
        for key, filename in (("checkpoint_sha256", args.checkpoint), ("scaler_sha256", args.scaler),
                              ("split_sha256", args.split_manifest)):
            if authorization.get(key) != hashlib.sha256(Path(filename).read_bytes()).hexdigest():
                raise ValueError(f"test authorization mismatch: {key}")
    trajectories = verified_partition(store, manifest, args.partition)
    if not trajectories:
        raise ValueError("requested evaluation partition is empty")
    device = choose_device(args.device)
    scaler = FeatureScaler.load(Path(args.scaler))
    model, environment = _load_policy(Path(args.checkpoint), len(scaler.feature_names), device)
    stress_slippage = getattr(args, "stress_slippage_fraction", None)
    if stress_slippage is not None:
        if args.partition != "development" or environment.execution_model != OBSERVED_EXECUTION:
            raise ValueError("ad hoc cost sensitivity is development-only and requires observed-price execution")
        from dataclasses import replace
        environment = replace(environment, slippage_fraction=stress_slippage)
        environment.validate()
    returns = []
    buy_hold_returns = []
    maximum_drawdowns = []
    available_upside = []
    exposure_fraction = []
    action_changes = []
    campaign_results = []
    for trajectory in trajectories:
        diagnostics = {}
        episode = rollout_episode(trajectory, model, environment, epsilon=0.0,
                                  policy_version="frozen-evaluation", device=device,
                                  rng=random.Random(0), scaler=scaler, diagnostics=diagnostics)
        returns.append(math.exp(float(episode.rewards.sum())) - 1.0)
        maximum_drawdowns.append(diagnostics["maximum_drawdown"])
        exposure_fraction.append(float(np.mean(episode.actions > 0)))
        action_changes.append(int(np.count_nonzero(np.diff(episode.actions))))
        campaign_results.append({"campaign_id": trajectory.campaign_id, "mint": trajectory.mint,
            "return": returns[-1], "traded_usd": diagnostics["traded_usd"],
            "terminal_inventory_mark_only": diagnostics["terminal_inventory_mark_only"],
            "terminal_inventory_value_usd": diagnostics["terminal_inventory_value_usd"]})
        buy_hold_returns.append(_fixed_exposure_return(trajectory, environment, 1.0))
        decision_start = environment.decision_interval_seconds - 1
        base = float(trajectory.mark_prices_usd[decision_start])
        available_upside.append(float(np.max(trajectory.mark_prices_usd[decision_start:]) / base - 1.0)
                                if base > 0 else float("nan"))
        target_levels = np.asarray(environment.exposure_levels)[episode.actions]
        peak_index = decision_start + int(np.argmax(trajectory.mark_prices_usd[decision_start:]))
        campaign_results[-1].update({
            "peak_upside_from_first_decision": available_upside[-1],
            "first_decision_price_usd": base,
            "first_decision_ms": int(trajectory.timestamps_ms[decision_start]),
            "peak_price_usd": float(trajectory.mark_prices_usd[peak_index]),
            "peak_timestamp_ms": int(trajectory.timestamps_ms[peak_index]),
            "ended_at_ms": int(trajectory.timestamps_ms[-1]),
            "mean_target_exposure": float(target_levels.mean()),
            "max_target_exposure": float(target_levels.max()),
            "decision_count": len(episode.actions),
            "target_decision_counts": {
                str(level): int(np.count_nonzero(target_levels == level))
                for level in environment.exposure_levels},
            **{key: diagnostics[key] for key in (
                "terminal_cash_usd", "final_equity_usd", "paper_trade_count",
                "paper_buy_count", "paper_sell_count", "maximum_trade_notional_usd",
                "mean_trade_notional_usd", "maximum_drawdown")},
        })
    return_array = np.asarray(returns)
    buy_hold_array = np.asarray(buy_hold_returns)
    extreme = np.asarray(available_upside) >= 1.0
    bootstrap = np.random.default_rng(args.bootstrap_seed)
    boot_means = np.asarray([
        return_array[bootstrap.integers(0, len(return_array), len(return_array))].mean()
        for _ in range(args.bootstrap_samples)
    ])
    result = {
        "execution_assumptions": vars(environment),
        "pnl_basis": "marked paper equity; terminal inventory is not a guaranteed executed sale",
        "campaigns_ending_with_marked_inventory": sum(row["terminal_inventory_mark_only"] for row in campaign_results),
        "per_campaign": campaign_results,
        "checkpoint_sha256": hashlib.sha256(Path(args.checkpoint).read_bytes()).hexdigest(),
        "scaler_sha256": hashlib.sha256(Path(args.scaler).read_bytes()).hexdigest(),
        "split_sha256": hashlib.sha256(Path(args.split_manifest).read_bytes()).hexdigest(),
        "partition": args.partition,
        "campaigns": len(returns),
        "paper_trade_count": sum(row["paper_trade_count"] for row in campaign_results),
        "paper_buy_count": sum(row["paper_buy_count"] for row in campaign_results),
        "paper_sell_count": sum(row["paper_sell_count"] for row in campaign_results),
        "sizing_basis": "Requested fraction of each independent coin account; mean includes flat decisions. Trade counts include partial fills and rebalances, not round trips.",
        "campaigns_without_positive_initial_mark": int(np.count_nonzero(~np.isfinite(available_upside))),
        "mean_return": float(np.mean(returns)),
        "mean_log_return": float(np.log1p(np.maximum(return_array, -1 + 1e-12)).mean()),
        "drawdown_resolution_seconds": 1,
        "mean_return_95pct_campaign_bootstrap": [
            float(np.percentile(boot_means, 2.5)), float(np.percentile(boot_means, 97.5))
        ],
        "median_return": float(np.median(returns)),
        "p01_return": float(np.percentile(returns, 1)),
        "p05_return": float(np.percentile(returns, 5)),
        "p95_return": float(np.percentile(returns, 95)),
        "p99_return": float(np.percentile(returns, 99)),
        "positive_fraction": float(np.mean(np.asarray(returns) > 0)),
        "bankruptcy_fraction": float(np.mean(return_array <= -0.999)),
        "mean_maximum_drawdown": float(np.mean(maximum_drawdowns)),
        "worst_maximum_drawdown": float(np.min(maximum_drawdowns)),
        "mean_exposure_fraction": float(np.mean(exposure_fraction)),
        "mean_action_changes": float(np.mean(action_changes)),
        "always_flat_mean_return": 0.0,
        "always_full_exposure_mean_return": float(buy_hold_array.mean()),
        "paired_edge_over_always_full_exposure": float((return_array - buy_hold_array).mean()),
        "campaigns_with_at_least_100pct_available_upside": int(extreme.sum()),
        "policy_mean_return_on_100pct_upside_campaigns": (
            float(return_array[extreme].mean()) if extreme.any() else None
        ),
    }
    if args.output:
        if Path(args.output).exists():
            raise ValueError("evaluation report already exists; choose a new path")
        atomic_json(Path(args.output), result)
    print(json.dumps(result, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="One-coin recurrent RL paper trader")
    commands = parser.add_subparsers(dest="command", required=True)
    smoke = commands.add_parser("smoke", help="run a synthetic end-to-end training check")
    smoke.add_argument("--output", default="data/rl_trader/smoke")
    smoke.add_argument("--steps", type=int, default=2)
    smoke.add_argument("--device", default="auto")
    smoke.add_argument("--replace", action="store_true")
    smoke.set_defaults(function=command_smoke)

    materialize = commands.add_parser("materialize", help="convert retired collector campaigns")
    materialize.add_argument("--collector-db", required=True)
    materialize.add_argument("--trajectory-store", required=True)
    materialize.set_defaults(function=command_materialize)

    live = commands.add_parser("live", help="run the paper agent against the RL collector DB")
    live.add_argument("--collector-db", default="data/rl_trader/live.sqlite")
    live.add_argument("--output", default="data/rl_trader/live_agent")
    live.add_argument("--epsilon-start", type=float, default=1.0)
    live.add_argument("--epsilon-end", type=float, default=0.05)
    live.add_argument("--epsilon-decay-steps", type=int, default=100_000)
    live.add_argument("--train-every-seconds", type=int, default=30)
    live.add_argument("--train-steps", type=int, default=1)
    live.add_argument("--max-train-steps-per-campaign", type=int, default=25)
    live.add_argument("--device", default="auto")
    live.add_argument("--once", action="store_true")
    live.set_defaults(function=command_live)

    backfill = commands.add_parser(
        "backfill-counterfactuals",
        help="add deterministic alternative action paths to stored live campaigns",
    )
    backfill.add_argument("--agent-root", required=True)
    backfill.set_defaults(function=command_backfill_counterfactuals)

    split = commands.add_parser("make-split", help="freeze a chronological campaign split")
    split.add_argument("--trajectory-store", required=True)
    split.add_argument("--output", required=True)
    split.add_argument("--train-fraction", type=float, default=0.70)
    split.add_argument("--development-fraction", type=float, default=0.15)
    split.set_defaults(function=command_split)

    train = commands.add_parser("train", help="train from a frozen split manifest")
    train.add_argument("--trajectory-store", required=True)
    train.add_argument("--split-manifest", required=True)
    train.add_argument("--output", required=True)
    train.add_argument("--cycles", type=int, default=10)
    train.add_argument("--steps-per-cycle", type=int, default=1_000)
    train.add_argument("--batch-size", type=int, default=32)
    train.add_argument("--n-step", type=int, default=10)
    train.add_argument("--scaler-frames-per-campaign", type=int, default=512)
    train.add_argument("--pool-fee-fraction", type=float, required=True,
                       help="Explicit experimental execution assumption; 0 is an optimistic diagnostic only")
    train.add_argument("--network-fee-usd", type=float, required=True)
    train.add_argument("--slippage-fraction", type=float, default=0.)
    train.add_argument("--max-trade-to-quote-reserve", type=float, default=.05)
    train.add_argument("--epsilon-start", type=float, default=1.0)
    train.add_argument("--epsilon-end", type=float, default=0.05)
    train.add_argument(
        "--bootstrap-counterfactuals",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="seed replay with fixed and sticky exposure paths before optimization",
    )
    train.add_argument("--importance-beta-start", type=float, default=0.4)
    train.add_argument("--importance-beta-end", type=float, default=1.0)
    train.add_argument("--seed", type=int, default=7)
    train.add_argument("--device", default="auto")
    train.set_defaults(function=command_train)

    evaluate = commands.add_parser("evaluate", help="evaluate one frozen checkpoint")
    evaluate.add_argument("--trajectory-store", required=True)
    evaluate.add_argument("--split-manifest", required=True)
    evaluate.add_argument("--partition", choices=("development", "test"), default="development")
    evaluate.add_argument("--checkpoint", required=True)
    evaluate.add_argument("--scaler", required=True)
    evaluate.add_argument("--device", default="auto")
    evaluate.add_argument("--bootstrap-samples", type=int, default=2_000)
    evaluate.add_argument("--bootstrap-seed", type=int, default=29)
    evaluate.add_argument("--stress-slippage-fraction", type=float, help="Development-only fixed-policy cost sensitivity")
    evaluate.add_argument("--test-authorization", help="Frozen checkpoint/scaler/split hash authorization JSON")
    evaluate.add_argument("--output", help="Persist an immutable evaluation report")
    evaluate.set_defaults(function=command_evaluate)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    args.function(args)


if __name__ == "__main__":
    main()
