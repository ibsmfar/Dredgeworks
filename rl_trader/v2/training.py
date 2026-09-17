from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

import numpy as np

from ..config import EnvironmentConfig
from ..environment import ReplayEnvironment
from ..execution import constant_product_buy_with_quote, constant_product_sell_tokens
from ..scaler import FeatureScaler
from ..trainer import choose_device
from ..trajectory import TrajectoryStore
from .config import PPOConfig
from .ppo import PPOTrainer, load_model, rollout


def _fixed_return(trajectory, environment_config: EnvironmentConfig, action: int) -> float:
    environment = ReplayEnvironment(trajectory, environment_config)
    observation = environment.reset()
    reward = 0.0
    while observation is not None:
        result = environment.step(action)
        reward += result.reward
        observation = result.observation
    return float(np.expm1(reward))


def _best_single_trade_return(
    trajectory,
    environment: EnvironmentConfig,
) -> tuple[float, int | None, int | None]:
    """Exact hindsight ceiling for one full-exposure round trip, not a policy target."""
    interval = environment.decision_interval_seconds
    indices = list(range(interval - 1, len(trajectory.timestamps_ms), interval))
    if not indices or indices[-1] != len(trajectory.timestamps_ms) - 1:
        indices.append(len(trajectory.timestamps_ms) - 1)
    best = 0.0
    best_buy: int | None = None
    best_sell: int | None = None
    starting_cash = environment.starting_equity_usd
    buy_cash = max(0.0, starting_cash - environment.network_fee_usd_per_swap)
    for buy_index in indices[:-1]:
        if not bool(trajectory.executable_buy[buy_index]):
            continue
        bought = constant_product_buy_with_quote(
            buy_cash,
            float(trajectory.token_reserves[buy_index]),
            float(trajectory.quote_reserves_usd[buy_index]),
            fee_fraction=environment.pool_fee_fraction,
        )
        if bought is None or bought.output_amount <= 0:
            continue
        for sell_index in indices:
            if sell_index <= buy_index or not bool(trajectory.executable_sell[sell_index]):
                continue
            sold = constant_product_sell_tokens(
                bought.output_amount,
                float(trajectory.token_reserves[sell_index]),
                float(trajectory.quote_reserves_usd[sell_index]),
                fee_fraction=environment.pool_fee_fraction,
            )
            if sold is None:
                continue
            ending_cash = max(
                0.0, sold.output_amount - environment.network_fee_usd_per_swap
            )
            candidate = ending_cash / starting_cash - 1.0
            if candidate > best:
                best = candidate
                best_buy = buy_index
                best_sell = sell_index
    return best, best_buy, best_sell


def _profile(trajectory, environment: EnvironmentConfig) -> dict:
    start = environment.decision_interval_seconds - 1
    base = max(float(trajectory.mark_prices_usd[start]), 1e-18)
    future = trajectory.mark_prices_usd[start:]
    return {
        "maximum_upside": float(np.max(future) / base - 1.0),
        "full_return": _fixed_return(
            trajectory, environment, len(environment.exposure_levels) - 1
        ),
    }


def _auxiliary_diagnostics(
    predictions: np.ndarray,
    targets: np.ndarray,
    mask: np.ndarray,
    horizons: tuple[int, ...],
    decision_interval_seconds: int,
) -> dict:
    absolute = np.abs(predictions - targets)
    valid = mask > 0
    per_target: dict[str, dict] = {}
    metrics = ("terminal_return", "maximum_upside", "maximum_downside")
    for horizon_index, horizon in enumerate(horizons):
        seconds = horizon * decision_interval_seconds
        for metric_index, metric in enumerate(metrics):
            column = horizon_index * 3 + metric_index
            selected = valid[:, column]
            actual = targets[selected, column]
            predicted = predictions[selected, column]
            correlation = None
            if len(actual) >= 3 and np.std(actual) > 0 and np.std(predicted) > 0:
                correlation = float(np.corrcoef(actual, predicted)[0, 1])
            detail = {
                "samples": int(selected.sum()),
                "mean_absolute_log_error": (
                    float(np.mean(np.abs(predicted - actual))) if selected.any() else None
                ),
                "zero_prediction_mean_absolute_log_error": (
                    float(np.mean(np.abs(actual))) if selected.any() else None
                ),
                "pearson_correlation": correlation,
            }
            if metric == "maximum_upside" and len(actual) >= 10:
                count = max(1, int(np.ceil(len(actual) * 0.10)))
                predicted_top = np.argpartition(predicted, -count)[-count:]
                actual_top = set(np.argpartition(actual, -count)[-count:].tolist())
                detail.update({
                    "top_prediction_decile_actual_mean_log_upside": float(
                        actual[predicted_top].mean()
                    ),
                    "overall_actual_mean_log_upside": float(actual.mean()),
                    "top_prediction_decile_lift_log_upside": float(
                        actual[predicted_top].mean() - actual.mean()
                    ),
                    "top_actual_decile_recall": float(
                        len(actual_top & set(predicted_top.tolist())) / count
                    ),
                })
            per_target[f"{seconds}s_{metric}"] = detail
    return {
        "valid_targets": int(valid.sum()),
        "mean_absolute_log_error": float(absolute[valid].mean()),
        "zero_prediction_mean_absolute_log_error": float(np.abs(targets[valid]).mean()),
        "per_target": per_target,
    }


class CurriculumSampler:
    """Outcome-aware replay frequency without changing rewards or evaluation priors."""

    def __init__(
        self,
        trajectories: list,
        environment: EnvironmentConfig,
        config: PPOConfig,
    ) -> None:
        if not trajectories:
            raise ValueError("training trajectories cannot be empty")
        self.trajectories = trajectories
        self.config = config
        self.rng = random.Random(config.random_seed)
        profiles = [_profile(trajectory, environment) for trajectory in trajectories]
        upsides = np.asarray([item["maximum_upside"] for item in profiles])
        full_returns = np.asarray([item["full_return"] for item in profiles])
        upside_cutoff = float(np.quantile(upsides, 0.90))
        crash_cutoff = float(np.quantile(full_returns, 0.20))
        self.high_upside = [
            trajectory for trajectory, item in zip(trajectories, profiles)
            if item["maximum_upside"] >= upside_cutoff
        ]
        self.crashes = [
            trajectory for trajectory, item in zip(trajectories, profiles)
            if item["full_return"] <= crash_cutoff
        ]
        self.description = {
            "method": "annealed natural/high-upside/crash campaign sampling",
            "high_upside_definition": "top training-decile maximum mark upside",
            "crash_definition": "bottom training-quintile fixed-100% return",
            "high_upside_campaigns": len(self.high_upside),
            "crash_campaigns": len(self.crashes),
            "natural_campaigns": len(self.trajectories),
            "final_training_distribution": "natural uniform campaign frequency",
        }

    def sample(self, iteration: int) -> list:
        progress = min(1.0, iteration / self.config.curriculum_iterations)
        natural_probability = 1.0 / 3.0 + (2.0 / 3.0) * progress
        result = []
        for _ in range(self.config.rollout_campaigns):
            draw = self.rng.random()
            if draw < natural_probability:
                pool = self.trajectories
            elif self.rng.random() < 0.5:
                pool = self.high_upside
            else:
                pool = self.crashes
            result.append(self.rng.choice(pool))
        return result


def evaluate(
    trajectories: list,
    model,
    scaler: FeatureScaler,
    environment: EnvironmentConfig,
    ppo_config: PPOConfig,
    device,
) -> dict:
    if not trajectories:
        raise ValueError("evaluation partition cannot be empty")
    returns: list[float] = []
    log_returns: list[float] = []
    full_returns: list[float] = []
    drawdowns: list[float] = []
    exposures: list[float] = []
    changes: list[int] = []
    action_counts = np.zeros(len(environment.exposure_levels), dtype=np.int64)
    maximum_upsides: list[float] = []
    best_single_trade_returns: list[float] = []
    campaign_results: list[dict] = []
    auxiliary_predictions: list[np.ndarray] = []
    auxiliary_actuals: list[np.ndarray] = []
    auxiliary_masks: list[np.ndarray] = []
    policy_probabilities: list[np.ndarray] = []
    for trajectory in trajectories:
        episode = rollout(
            trajectory, model, scaler, environment, ppo_config, device,
            deterministic=True,
        )
        log_return = float(episode.rewards.sum())
        path = np.exp(np.cumsum(episode.rewards.astype(np.float64)))
        full_path = np.concatenate(([1.0], path))
        high = np.maximum.accumulate(full_path)
        levels = np.asarray(environment.exposure_levels)
        fixed = [
            _fixed_return(trajectory, environment, action)
            for action in range(len(levels))
        ]
        start = environment.decision_interval_seconds - 1
        base = max(float(trajectory.mark_prices_usd[start]), 1e-18)
        maximum_upsides.append(
            float(np.max(trajectory.mark_prices_usd[start:]) / base - 1.0)
        )
        best_single, best_buy, best_sell = _best_single_trade_return(
            trajectory, environment
        )
        best_single_trade_returns.append(best_single)
        log_returns.append(log_return)
        returns.append(float(np.expm1(log_return)))
        full_returns.append(fixed[-1])
        drawdowns.append(float(np.min(full_path / high - 1.0)))
        exposures.append(float(levels[episode.actions].mean()))
        changes.append(int(np.count_nonzero(np.diff(episode.actions))))
        action_counts += np.bincount(
            episode.actions, minlength=len(environment.exposure_levels)
        )
        auxiliary_predictions.append(episode.auxiliary_predictions)
        auxiliary_actuals.append(episode.auxiliary_targets)
        auxiliary_masks.append(episode.auxiliary_mask)
        policy_probabilities.append(episode.action_probabilities)
        campaign_results.append({
            "campaign_id": trajectory.campaign_id,
            "mint": trajectory.mint,
            "policy_return_pct": float(returns[-1] * 100.0),
            "always_full_return_pct": float(full_returns[-1] * 100.0),
            "maximum_mark_upside_pct": float(maximum_upsides[-1] * 100.0),
            "best_executable_single_trade_return_pct": float(best_single * 100.0),
            "best_executable_buy_timestamp_ms": (
                int(trajectory.timestamps_ms[best_buy]) if best_buy is not None else None
            ),
            "best_executable_sell_timestamp_ms": (
                int(trajectory.timestamps_ms[best_sell]) if best_sell is not None else None
            ),
            "maximum_drawdown_pct": float(drawdowns[-1] * 100.0),
            "mean_exposure_pct": float(exposures[-1] * 100.0),
            "action_changes": changes[-1],
        })
    result = np.asarray(returns)
    logs = np.asarray(log_returns)
    full = np.asarray(full_returns)
    upside = np.asarray(maximum_upsides)
    best_single = np.asarray(best_single_trade_returns)
    opportunity = upside > 0
    capture = np.divide(
        np.maximum(result, 0), upside,
        out=np.zeros_like(result), where=opportunity,
    )
    top_contribution = float(np.max(logs))
    auxiliary = _auxiliary_diagnostics(
        np.concatenate(auxiliary_predictions),
        np.concatenate(auxiliary_actuals),
        np.concatenate(auxiliary_masks),
        ppo_config.auxiliary_horizons_decisions,
        environment.decision_interval_seconds,
    )
    probabilities = np.concatenate(policy_probabilities)
    sorted_probabilities = np.sort(probabilities, axis=1)
    expected_exposure = probabilities @ np.asarray(environment.exposure_levels)
    all_auxiliary_predictions = np.concatenate(auxiliary_predictions)
    all_auxiliary_actuals = np.concatenate(auxiliary_actuals)
    all_auxiliary_masks = np.concatenate(auxiliary_masks)
    longest_upside_column = (
        (len(ppo_config.auxiliary_horizons_decisions) - 1) * 3 + 1
    )
    longest_valid = all_auxiliary_masks[:, longest_upside_column] > 0

    def exposure_correlation(values: np.ndarray) -> float | None:
        selected_exposure = expected_exposure[longest_valid]
        selected_values = values[longest_valid]
        if (
            len(selected_values) < 3
            or np.std(selected_values) == 0
            or np.std(selected_exposure) == 0
        ):
            return None
        return float(np.corrcoef(selected_exposure, selected_values)[0, 1])

    return {
        "campaigns": len(trajectories),
        "mean_return_pct": float(result.mean() * 100.0),
        "median_return_pct": float(np.median(result) * 100.0),
        "mean_log_return": float(logs.mean()),
        "sequential_log_growth": float(logs.sum()),
        "sequential_bankroll_multiple": float(np.exp(np.clip(logs.sum(), -50, 50))),
        "positive_campaigns": int((result > 0).sum()),
        "p05_return_pct": float(np.quantile(result, 0.05) * 100.0),
        "worst_return_pct": float(result.min() * 100.0),
        "mean_maximum_drawdown_pct": float(np.mean(drawdowns) * 100.0),
        "worst_maximum_drawdown_pct": float(np.min(drawdowns) * 100.0),
        "always_flat_mean_return_pct": 0.0,
        "always_full_mean_return_pct": float(full.mean() * 100.0),
        "paired_edge_over_always_full_pct": float((result - full).mean() * 100.0),
        "mean_exposure_pct": float(np.mean(exposures) * 100.0),
        "mean_action_changes": float(np.mean(changes)),
        "action_counts": action_counts.tolist(),
        "mean_action_probabilities": probabilities.mean(axis=0).tolist(),
        "mean_greedy_action_confidence": float(np.max(probabilities, axis=1).mean()),
        "mean_top_action_probability_margin": float(
            (sorted_probabilities[:, -1] - sorted_probabilities[:, -2]).mean()
        ),
        "mean_probability_weighted_exposure_pct": float(
            expected_exposure.mean() * 100.0
        ),
        "expected_exposure_correlation_with_predicted_longest_upside": (
            exposure_correlation(all_auxiliary_predictions[:, longest_upside_column])
        ),
        "expected_exposure_correlation_with_realized_longest_upside": (
            exposure_correlation(all_auxiliary_actuals[:, longest_upside_column])
        ),
        "always_full_profitable_campaigns": int((full > 0).sum()),
        "campaigns_with_positive_mark_upside": int(opportunity.sum()),
        "mean_positive_mark_upside_capture_fraction": (
            float(capture[opportunity].mean()) if opportunity.any() else None
        ),
        "mean_best_executable_single_trade_return_pct": float(
            best_single.mean() * 100.0
        ),
        "campaigns_with_50pct_executable_single_trade": int(
            (best_single >= 0.50).sum()
        ),
        "profitable_policy_on_50pct_executable_single_trade_campaigns": int(
            ((result > 0) & (best_single >= 0.50)).sum()
        ),
        "mean_executable_single_trade_capture_fraction": (
            float(
                np.divide(
                    np.maximum(result[best_single > 0], 0.0),
                    best_single[best_single > 0],
                ).mean()
            ) if (best_single > 0).any() else None
        ),
        "campaigns_with_50pct_mark_upside": int((upside >= 0.50).sum()),
        "profitable_policy_on_50pct_upside_campaigns": int(
            ((result > 0) & (upside >= 0.50)).sum()
        ),
        "mean_policy_return_on_50pct_upside_campaigns": (
            float(result[upside >= 0.50].mean() * 100.0)
            if (upside >= 0.50).any() else None
        ),
        "campaigns_with_100pct_mark_upside": int((upside >= 1.0).sum()),
        "largest_single_campaign_log_contribution": top_contribution,
        "sequential_log_growth_without_best_campaign": float(logs.sum() - top_contribution),
        "campaign_results": campaign_results,
        "auxiliary_path_diagnostics": auxiliary,
    }


def _load_partition(
    store: TrajectoryStore,
    manifest: dict,
    partition: str,
) -> list:
    """Load exactly the immutable shards named by the frozen split."""
    if (store.root / "TRAINING_BLOCKED.json").exists():
        raise ValueError(f"corpus admission blocked; inspect {store.root / 'TRAINING_BLOCKED.json'}")
    trajectories = []
    expected_hashes = manifest.get("trajectory_sha256", {})
    for identifier in manifest["partitions"][partition]:
        row = store.connection.execute(
            "SELECT relative_path,sha256 FROM trajectories WHERE campaign_id=?",
            (identifier,),
        ).fetchone()
        if row is None:
            raise ValueError(f"split trajectory is missing: {identifier}")
        expected = expected_hashes.get(identifier)
        if expected is None or row[1] != expected:
            raise ValueError(f"split trajectory changed after preparation: {identifier}")
        shard = store.root / row[0]
        if hashlib.sha256(shard.read_bytes()).hexdigest() != expected:
            raise ValueError(f"split trajectory shard hash mismatch: {identifier}")
        trajectories.append(store.get(identifier, verify_hash=False))
    return trajectories


def train(
    trajectory_root: Path,
    split_path: Path,
    scaler_path: Path,
    output_root: Path,
    *,
    iterations: int,
    evaluate_every: int,
    device_name: str,
    config: PPOConfig | None = None,
    representation_checkpoint: Path | None = None,
) -> dict:
    if iterations <= 0 or evaluate_every <= 0:
        raise ValueError("iterations and evaluate_every must be positive")
    output_root = Path(output_root)
    if output_root.exists() and any(output_root.iterdir()):
        raise ValueError(
            f"training output is not empty: {output_root}; use a fresh run directory"
        )
    manifest = json.loads(Path(split_path).read_text())
    store = TrajectoryStore(trajectory_root)
    training = _load_partition(store, manifest, "train")
    validation = _load_partition(store, manifest, "validation")
    scaler = FeatureScaler.load(scaler_path)
    if training[0].feature_names != scaler.feature_names:
        raise ValueError("scaler feature schema does not match trajectories")
    trainer = PPOTrainer(
        len(scaler.feature_names), scaler, output_root,
        ppo_config=config, device=device_name,
    )
    representation = None
    if representation_checkpoint is not None:
        representation = trainer.load_market_representation(representation_checkpoint)
        (output_root / "representation_source.json").write_text(
            json.dumps(representation, indent=2, sort_keys=True) + "\n"
        )
    sampler = CurriculumSampler(training, trainer.environment, trainer.config)
    (output_root / "curriculum.json").write_text(
        json.dumps(sampler.description, indent=2, sort_keys=True) + "\n"
    )
    metrics_path = output_root / "training_metrics.jsonl"
    initial = evaluate(
        validation, trainer.model, scaler, trainer.environment,
        trainer.config, trainer.device,
    )
    trainer.save(output_root / "checkpoints" / "initial.pt", {"validation": initial})
    best_score = initial["mean_log_return"]
    trainer.save(output_root / "checkpoints" / "best.pt", {"validation": initial})
    with metrics_path.open("a") as handle:
        handle.write(json.dumps({"event": "initial_validation", "validation": initial}) + "\n")

    latest_validation = initial
    for iteration in range(1, iterations + 1):
        selected = sampler.sample(iteration - 1)
        episodes = trainer.collect(selected)
        update = trainer.update(episodes)
        record = {
            "event": "training_iteration",
            "iteration": iteration,
            "sampled_campaigns": [item.campaign_id for item in selected],
            "update": update,
        }
        if iteration % evaluate_every == 0 or iteration == iterations:
            latest_validation = evaluate(
                validation, trainer.model, scaler, trainer.environment,
                trainer.config, trainer.device,
            )
            record["validation"] = latest_validation
            checkpoint = output_root / "checkpoints" / f"iteration-{iteration:06d}.pt"
            trainer.save(checkpoint, record)
            if latest_validation["mean_log_return"] > best_score:
                best_score = latest_validation["mean_log_return"]
                trainer.save(output_root / "checkpoints" / "best.pt", record)
        trainer.save(output_root / "checkpoints" / "latest.pt", record)
        with metrics_path.open("a") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    store.close()
    summary = {
        "status": "complete",
        "device": str(trainer.device),
        "iterations": iterations,
        "training_campaigns": len(training),
        "validation_campaigns": len(validation),
        "best_validation_mean_log_return": best_score,
        "latest_validation": latest_validation,
        "best_checkpoint": str((output_root / "checkpoints" / "best.pt").resolve()),
        "representation_source": representation,
    }
    (output_root / "training_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n"
    )
    return summary


def evaluate_checkpoint(
    trajectory_root: Path,
    split_path: Path,
    scaler_path: Path,
    checkpoint_path: Path,
    partition: str,
    device_name: str,
) -> dict:
    if partition not in {"train", "validation", "test"}:
        raise ValueError("partition must be train, validation, or test")
    manifest = json.loads(Path(split_path).read_text())
    store = TrajectoryStore(trajectory_root)
    trajectories = _load_partition(store, manifest, partition)
    scaler = FeatureScaler.load(scaler_path)
    device = choose_device(device_name)
    model, config, environment, checkpoint = load_model(checkpoint_path, device)
    if model.feature_count != len(scaler.feature_names):
        raise ValueError("checkpoint feature count does not match scaler")
    result = evaluate(trajectories, model, scaler, environment, config, device)
    result.update({
        "partition": partition,
        "checkpoint": str(Path(checkpoint_path).resolve()),
        "checkpoint_iteration": int(checkpoint["iteration"]),
        "device": str(device),
    })
    store.close()
    return result
