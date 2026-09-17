from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PPOConfig:
    """Explicit v2 assumptions; persisted verbatim in every checkpoint."""

    feature_hidden: int = 96
    recurrent_hidden: int = 192
    position_hidden: int = 32
    auxiliary_horizons_decisions: tuple[int, ...] = (1, 4, 10)
    policy_uses_auxiliary_forecasts: bool = True
    policy_detaches_market_state: bool = True
    learning_rate: float = 3e-4
    rollout_campaigns: int = 8
    update_epochs: int = 2
    minibatch_chunks: int = 8
    burn_in_decisions: int = 4
    chunk_decisions: int = 20
    gamma: float = 1.0
    gae_lambda: float = 0.95
    clip_ratio: float = 0.2
    value_coefficient: float = 0.5
    entropy_coefficient: float = 0.01
    auxiliary_coefficient: float = 0.05
    maximum_gradient_norm: float = 1.0
    curriculum_iterations: int = 100
    random_seed: int = 17

    def validate(self) -> None:
        positive_ints = (
            "feature_hidden", "recurrent_hidden", "position_hidden",
            "rollout_campaigns", "update_epochs", "minibatch_chunks",
            "chunk_decisions", "curriculum_iterations",
        )
        for name in positive_ints:
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if self.burn_in_decisions < 0:
            raise ValueError("burn_in_decisions must be non-negative")
        if not self.auxiliary_horizons_decisions:
            raise ValueError("at least one auxiliary horizon is required")
        if tuple(sorted(set(self.auxiliary_horizons_decisions))) != self.auxiliary_horizons_decisions:
            raise ValueError("auxiliary horizons must be unique and increasing")
        if not 0.0 < self.learning_rate:
            raise ValueError("learning_rate must be positive")
        if not 0.0 < self.gae_lambda <= 1.0:
            raise ValueError("gae_lambda must be in (0,1]")
        if not 0.0 < self.gamma <= 1.0:
            raise ValueError("gamma must be in (0,1]")
        if not 0.0 < self.clip_ratio < 1.0:
            raise ValueError("clip_ratio must be in (0,1)")
        for name in ("value_coefficient", "entropy_coefficient", "auxiliary_coefficient"):
            if getattr(self, name) < 0.0:
                raise ValueError(f"{name} must be non-negative")
