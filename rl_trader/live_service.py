from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import math
import signal
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import numpy as np

from .collector_db import CampaignRow, CollectorDatabase, _epoch_ms
from .config import AgentConfig, EnvironmentConfig, FeatureConfig
from .counterfactual import (
    build_forward_evaluation,
    generate_counterfactuals,
    write_forward_evaluation,
)
from .contracts import BundleEstimate, FunnelSnapshot, SwapEvent
from .execution import constant_product_buy_with_quote, constant_product_sell_tokens
from .features import CausalFeatureBuilder, feature_names
from .live import LivePaperSession, PreparedRetirement
from .replay import PersistentReplayBuffer
from .trainer import Trainer
from .trajectory import TrajectoryStore, trajectory_from_frames


class CampaignRuntime:
    def __init__(
        self,
        row: CampaignRow,
        database: CollectorDatabase,
        actor,
        replay: PersistentReplayBuffer,
        trajectory_store: TrajectoryStore,
        action_dir: Path,
        policy_version: str,
        epsilon: float,
        environment_config: EnvironmentConfig,
        feature_config: FeatureConfig,
    ) -> None:
        if row.market_state_version != "pool-state-v3-causal-stream":
            raise ValueError("live policy requires verified stream timing; legacy collector admission paused")
        self.row = row
        self.database = database
        self.trajectory_store = trajectory_store
        self.feature_config = feature_config
        # Activation may happen midway through a second. Begin with the next
        # whole second so every frame represents a complete causal bucket.
        self.start_ms = ((row.activated_at_ms + 999) // 1_000) * 1_000
        self.next_second_ms = self.start_ms
        self.activation = FunnelSnapshot(
            row.activated_at_ms, row.source, row.activation_mcap_usd,
            row.activation_liquidity_usd, row.activation_buy_usd,
            row.activation_sell_usd, row.activation_buy_share,
        )
        snapshots = database.bundle_snapshots(row.campaign_id)
        if not snapshots:
            raise ValueError("mandatory bundle snapshot is absent")
        if snapshots[0][0] > row.activated_at_ms:
            raise ValueError("initial bundle unavailable at activation; policy start must be explicit")
        self.bundle = snapshots[0][1]
        self.builder = CausalFeatureBuilder(self.activation, self.bundle, feature_config)
        self.frames = []
        self.price = row.activation_price_usd
        self.quote_reserve = max(row.activation_liquidity_usd / 2.0, 0.0)
        self.token_reserve = self.quote_reserve / max(self.price, 1e-12)
        partial = database.raw_pool_state_rows(row.campaign_id, row.activated_at_ms, self.start_ms)
        if partial:
            last = partial[-1]
            self.price = float(last["price_usd"])
            self.token_reserve = float(last["token_reserve"])
            self.quote_reserve = max(0.0, float(last["liquidity_usd"]) / 2.0)
        self.session = LivePaperSession(
            row.campaign_id, actor, replay, action_dir / f"{row.campaign_id}.jsonl",
            policy_version=policy_version, environment_config=environment_config,
            epsilon=epsilon, random_seed=abs(hash(row.campaign_id)) % (2**32),
        )

    def advance(self, cutoff_second_ms: int) -> int:
        if cutoff_second_ms < self.next_second_ms:
            return 0
        rows = self.database.raw_swap_rows(
            self.row.campaign_id, self.next_second_ms, cutoff_second_ms + 1_000
        )
        grouped: dict[int, list[SwapEvent]] = {}
        pool_states = {}
        for state in self.database.raw_pool_state_rows(
            self.row.campaign_id, self.next_second_ms, cutoff_second_ms + 1_000
        ):
            second = _epoch_ms(state["observed_at"]) // 1_000 * 1_000
            pool_states[second] = state
        for row in rows:
            timestamp = _epoch_ms(row["observed_at"])
            sol_usd = float(row["quote_usd"]) / max(float(row["quote_sol"]), 1e-12)
            event = SwapEvent(
                timestamp, row["signature"], int(row["slot"]), row["mint"], row["pool"],
                row["side"], float(row["token_amount"]), float(row["quote_usd"]),
                float(row["price_usd"]), row["trader"], float(row["token_reserve"]),
                float(row["quote_reserve_sol"]) * sol_usd,
            )
            grouped.setdefault(timestamp // 1_000 * 1_000, []).append(event)
        bundles = self.database.bundle_snapshots(self.row.campaign_id)
        bundle_index = 0
        while bundle_index + 1 < len(bundles) and bundles[bundle_index + 1][0] < self.next_second_ms:
            bundle_index += 1
        emitted = 0
        for second in range(self.next_second_ms, cutoff_second_ms + 1_000, 1_000):
            while bundle_index + 1 < len(bundles) and bundles[bundle_index + 1][0] <= second + 999:
                bundle_index += 1
            self.bundle = bundles[bundle_index][1]
            events = grouped.get(second, [])
            if second in pool_states:
                state = pool_states[second]
                self.price = float(state["price_usd"])
                self.token_reserve = float(state["token_reserve"])
                self.quote_reserve = max(0.0, float(state["liquidity_usd"]) / 2.0)
            elif events:
                last = events[-1]
                self.price = last.price_usd
                self.token_reserve = last.token_reserve or 0.0
                self.quote_reserve = last.quote_reserve_usd or 0.0
            buy = constant_product_buy_with_quote(
                self.feature_config.standardized_trade_usd,
                self.token_reserve, self.quote_reserve,
            )
            sell = constant_product_sell_tokens(
                self.feature_config.standardized_trade_usd / max(self.price, 1e-12),
                self.token_reserve, self.quote_reserve,
            )
            frame = self.builder.push_second(
                second, events, market_cap_usd=self.price * self.row.token_supply,
                liquidity_usd=self.quote_reserve * 2.0, mark_price_usd=self.price,
                buy_price_usd=buy.average_price_usd if buy else 0.0,
                sell_price_usd=sell.average_price_usd if sell else 0.0,
                token_reserve=self.token_reserve, quote_reserve_usd=self.quote_reserve,
                executable_buy=buy is not None, executable_sell=sell is not None,
                collector_healthy=True, bundle=self.bundle,
            )
            self.frames.append(frame)
            self.session.ingest(frame)
            emitted += 1
        self.next_second_ms = cutoff_second_ms + 1_000
        return emitted

    def retire(self, row: CampaignRow) -> tuple[PreparedRetirement | None, Path]:
        if row.retired_at_ms is None:
            raise ValueError("cannot retire runtime without collector retirement time")
        end = row.retired_at_ms // 1_000 * 1_000
        if end >= self.next_second_ms:
            self.advance(end)
        trajectory = trajectory_from_frames(
            row.campaign_id, row.mint, row.source, self.feature_config.schema_version,
            self.builder.names, self.frames, self.activation,
            self.database.bundle_snapshots(row.campaign_id)[0][1], row.retirement_reason,
        )
        trajectory_path = self.trajectory_store.put(trajectory)
        # Preparation validates the terminal reward episode but does not place
        # it in training replay. The service commits only after both artifacts
        # are durable and a pre-admission recovery checkpoint exists.
        return self.session.prepare_retirement(), trajectory_path


class LiveLearningService:
    def __init__(
        self,
        collector_db: Path,
        output_root: Path,
        *,
        epsilon_start: float = 1.0,
        epsilon_end: float = 0.05,
        epsilon_decay_steps: int = 100_000,
        train_every_seconds: int = 30,
        train_steps: int = 1,
        max_train_steps_per_campaign: int = 25,
        device: str = "auto",
    ) -> None:
        self.output_root = Path(output_root)
        self.output_root.mkdir(parents=True, exist_ok=True)
        self.database = CollectorDatabase(collector_db)
        self.trajectory_store = TrajectoryStore(self.output_root / "market")
        self.replay = PersistentReplayBuffer(self.output_root / "replay")
        self.feature_config = FeatureConfig()
        self.environment_config = EnvironmentConfig()
        self.agent_config = AgentConfig()
        self.trainer = Trainer(
            len(feature_names(self.feature_config)), self.environment_config,
            self.agent_config, self.replay, self.output_root / "models", device,
        )
        self._load_latest_compatible_checkpoint()
        if not 0 <= epsilon_end <= epsilon_start <= 1:
            raise ValueError("epsilon values must satisfy 0 <= end <= start <= 1")
        if epsilon_decay_steps <= 0:
            raise ValueError("epsilon decay steps must be positive")
        self.epsilon_start = epsilon_start
        self.epsilon_end = epsilon_end
        self.epsilon_decay_steps = epsilon_decay_steps
        self.train_every_seconds = train_every_seconds
        self.train_steps = train_steps
        if max_train_steps_per_campaign <= 0:
            raise ValueError("max_train_steps_per_campaign must be positive")
        self.max_train_steps_per_campaign = max_train_steps_per_campaign
        self.last_train = 0.0
        self.runtimes: dict[str, CampaignRuntime] = {}
        self.quarantined: dict[str, str] = {}
        self.stop = False
        self.status_path = self.output_root / "status.json"
        self._lock_handle = None

    def run(self, once: bool = False) -> None:
        lock_path = self.output_root / "service.lock"
        self._lock_handle = lock_path.open("a+")
        try:
            fcntl.flock(self._lock_handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError(f"another live learning service holds {lock_path}") from error
        signal.signal(signal.SIGINT, lambda *_: setattr(self, "stop", True))
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "stop", True))
        try:
            while not self.stop:
                self.tick()
                if once:
                    break
                time.sleep(0.5)
        finally:
            self.trainer.save_checkpoint(self.output_root / "models" / "latest.pt")
            fcntl.flock(self._lock_handle, fcntl.LOCK_UN)
            self._lock_handle.close()

    def tick(self) -> None:
        current_active = set(self.database.campaign_ids("active"))
        unseen = current_active - self.runtimes.keys() - self.quarantined.keys()
        for campaign_id in unseen:
            try:
                action_log = self.output_root / "actions" / f"{campaign_id}.jsonl"
                if action_log.exists() and action_log.stat().st_size:
                    self.replay.delete(f"live-{campaign_id}")
                    raise RuntimeError(
                        "pre-existing action log: interrupted policy episode cannot be resumed safely"
                    )
                row = self.database.campaign(campaign_id)
                latest = self.database.latest_heartbeat(row.run_id)
                first_decision_ms = (
                    ((row.activated_at_ms + 999) // 1_000)
                    + self.environment_config.decision_interval_seconds - 1
                ) * 1_000
                if latest is not None and latest * 1_000 > first_decision_ms:
                    self.replay.delete(f"live-{campaign_id}")
                    raise RuntimeError(
                        "agent joined after the first live decision deadline; "
                        "retroactive paper actions are forbidden"
                    )
                actor = copy.deepcopy(self.trainer.online).to(self.trainer.device).eval()
                self.runtimes[campaign_id] = CampaignRuntime(
                    row, self.database, actor, self.replay, self.trajectory_store,
                    self.output_root / "actions", f"optimizer-step-{self.trainer.step_count}",
                    self.current_epsilon(), self.environment_config, self.feature_config,
                )
            except Exception as error:
                self.quarantined[campaign_id] = str(error)
        invalid: dict[str, str] = {}
        emitted = 0
        for campaign_id, runtime in list(self.runtimes.items()):
            row = self.database.campaign(campaign_id)
            latest = self.database.latest_heartbeat(row.run_id)
            if latest is not None:
                cutoff = (latest - 1) * 1_000
                if row.retired_at_ms is not None:
                    cutoff = min(cutoff, row.retired_at_ms // 1_000 * 1_000)
                try:
                    emitted += runtime.advance(cutoff)
                except Exception as error:
                    invalid[campaign_id] = str(error)
                    self.quarantined[campaign_id] = str(error)
                    self.replay.delete(f"live-{campaign_id}")
                    del self.runtimes[campaign_id]
                    continue
            if row.status == "retired":
                admitted = False
                try:
                    prepared, trajectory_path = runtime.retire(row)
                    if prepared is not None:
                        trajectory = self.trajectory_store.get(campaign_id)
                        counterfactuals = generate_counterfactuals(
                            trajectory, self.environment_config
                        )
                        package = [prepared.episode, *counterfactuals]
                        recovery = self.trainer.save_pre_admission_checkpoint(campaign_id)
                        trajectory_sha256 = hashlib.sha256(
                            Path(trajectory_path).read_bytes()
                        ).hexdigest()
                        admission_id = f"{campaign_id}--counterfactual-v1"
                        # New paths begin equally. Outcome magnitude is not a
                        # sampling label; measured TD error may reprioritize a
                        # path only after the learner has actually used it.
                        priorities = {episode.episode_id: 1.0 for episode in package}
                        self.replay.add_many(
                            package,
                            priorities=priorities,
                            admission={
                                "admission_id": admission_id,
                                "campaign_id": campaign_id,
                                "recovery_checkpoint": str(recovery),
                                "trajectory_path": str(trajectory_path),
                                "trajectory_sha256": trajectory_sha256,
                            },
                        )
                        admitted = True
                        self.trainer.record_episode_admission(
                            package, trajectory_path, recovery, admission_id
                        )
                        if prepared.episode.variant_kind == "live-greedy":
                            evaluation = build_forward_evaluation(
                                trajectory,
                                prepared.episode,
                                counterfactuals,
                                self.environment_config,
                            )
                            write_forward_evaluation(
                                self.output_root / "evaluations", evaluation
                            )
                        runtime.session.publish_retirement(prepared)
                except Exception as error:
                    invalid[campaign_id] = str(error)
                    self.quarantined[campaign_id] = str(error)
                    if not admitted:
                        self.replay.delete_campaign(campaign_id)
                del self.runtimes[campaign_id]
            elif row.status != "active":
                self.replay.delete(f"live-{campaign_id}")
                invalid[campaign_id] = f"collector status {row.status}"
                del self.runtimes[campaign_id]

        metrics = None
        minimum = self.agent_config.burn_in_steps + self.agent_config.n_step + 1
        replay_campaigns = self.replay.campaign_count()
        training_target = replay_campaigns * self.max_train_steps_per_campaign
        if (time.monotonic() - self.last_train >= self.train_every_seconds
                and self.replay.max_decisions() >= minimum
                and self.trainer.step_count < training_target):
            available_steps = min(
                self.train_steps, training_target - self.trainer.step_count
            )
            for _ in range(available_steps):
                metrics = self.trainer.train_step()
            self.last_train = time.monotonic()
            if self.trainer.step_count == training_target:
                self.trainer.save_checkpoint(
                    self.output_root / "models" / "latest.pt",
                    {
                        "reason": "campaign_training_budget_reached",
                        "replay_campaigns": replay_campaigns,
                        "max_train_steps_per_campaign": self.max_train_steps_per_campaign,
                    },
                )
        active_snapshots = []
        for campaign_id, runtime in sorted(self.runtimes.items()):
            active_snapshots.append({
                "campaign_id": campaign_id,
                "mint": runtime.row.mint,
                "source": runtime.row.source,
                "activated_at_ms": runtime.row.activated_at_ms,
                **runtime.session.status_snapshot(),
            })
        self.status_path.write_text(json.dumps({
            "updated_at": datetime.now().astimezone().isoformat(),
            "collector_active_campaigns": len(current_active),
            "agent_active_campaigns": len(self.runtimes),
            "frames_emitted_this_tick": emitted,
            "replay_episodes": len(self.replay),
            "replay_campaigns": replay_campaigns,
            "replay_variant_counts": self.replay.variant_counts(),
            "max_replay_decisions": self.replay.max_decisions(),
            "optimizer_step": self.trainer.step_count,
            "training_target_steps": training_target,
            "training_steps_remaining": max(0, training_target - self.trainer.step_count),
            "max_train_steps_per_campaign": self.max_train_steps_per_campaign,
            "device": str(self.trainer.device),
            "epsilon_for_next_campaign": self.current_epsilon(),
            "active_campaigns": active_snapshots,
            "last_train_metrics": metrics,
            "invalid_campaigns_this_tick": invalid,
            "quarantined_active_campaigns": self.quarantined,
        }, indent=2, sort_keys=True) + "\n")

    def _load_latest_compatible_checkpoint(self) -> None:
        models = self.output_root / "models"
        candidates: list[Path] = []
        latest = models / "latest.pt"
        if latest.exists():
            candidates.append(latest)
        recovery = models / "recovery"
        if recovery.exists():
            candidates.extend(
                path for path in recovery.glob("*.pt") if path not in candidates
            )
        candidates.sort(key=lambda item: item.stat().st_mtime, reverse=True)
        for path in candidates:
            try:
                self.trainer.load_checkpoint(path)
                if path != latest:
                    self.trainer.save_checkpoint(latest, {
                        "reason": "restored_latest_compatible_checkpoint",
                        "source": str(path),
                    })
                return
            except ValueError as error:
                if "replay episodes that are now absent" not in str(error):
                    raise
        self.trainer.ensure_genesis_checkpoint()

    def current_epsilon(self) -> float:
        progress = min(1.0, self.trainer.step_count / self.epsilon_decay_steps)
        if self.epsilon_start == 0:
            return 0.0
        return self.epsilon_end + (self.epsilon_start - self.epsilon_end) * math.exp(-5.0 * progress)
