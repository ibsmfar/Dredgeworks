from __future__ import annotations

from typing import Any

import torch
from torch import Tensor, nn

from .config import PPOConfig


class RecurrentActorCritic(nn.Module):
    """One causal recurrent state feeding policy, value, and auxiliary heads."""

    def __init__(
        self,
        feature_count: int,
        position_count: int,
        action_count: int,
        config: PPOConfig,
    ) -> None:
        super().__init__()
        config.validate()
        self.feature_count = feature_count
        self.position_count = position_count
        self.action_count = action_count
        self.auxiliary_count = len(config.auxiliary_horizons_decisions) * 3
        self.feature_encoder = nn.Sequential(
            nn.Linear(feature_count, config.feature_hidden),
            nn.SiLU(),
            nn.Linear(config.feature_hidden, config.feature_hidden),
            nn.SiLU(),
        )
        self.recurrent = nn.LSTM(
            config.feature_hidden, config.recurrent_hidden, batch_first=True
        )
        self.position_encoder = nn.Sequential(
            nn.Linear(position_count, config.position_hidden),
            nn.SiLU(),
        )
        self.policy_uses_auxiliary_forecasts = config.policy_uses_auxiliary_forecasts
        self.policy_detaches_market_state = config.policy_detaches_market_state
        joined = config.recurrent_hidden + config.position_hidden
        if self.policy_uses_auxiliary_forecasts:
            joined += self.auxiliary_count
        self.policy = nn.Sequential(
            nn.Linear(joined, config.feature_hidden), nn.SiLU(),
            nn.Linear(config.feature_hidden, action_count),
        )
        # An untrained policy must be neutral. Stochastic rollouts still sample
        # all actions uniformly, while deterministic evaluation resolves the
        # equal-logit tie to action zero (flat) instead of an arbitrary risk.
        nn.init.zeros_(self.policy[-1].weight)
        nn.init.zeros_(self.policy[-1].bias)
        self.value = nn.Sequential(
            nn.Linear(joined, config.feature_hidden), nn.SiLU(),
            nn.Linear(config.feature_hidden, 1),
        )
        self.auxiliary = nn.Sequential(
            nn.Linear(config.recurrent_hidden, config.feature_hidden), nn.SiLU(),
            nn.Linear(config.feature_hidden, self.auxiliary_count),
        )

    def forward(
        self,
        frame_blocks: Tensor,
        position_states: Tensor,
        hidden: tuple[Tensor, Tensor] | None = None,
    ) -> tuple[Tensor, Tensor, Tensor, tuple[Tensor, Tensor]]:
        if frame_blocks.ndim != 4:
            raise ValueError("frame_blocks must be [batch,decision,second,feature]")
        batch, decisions, seconds, features = frame_blocks.shape
        if features != self.feature_count:
            raise ValueError("input feature count does not match model")
        if position_states.shape != (batch, decisions, self.position_count):
            raise ValueError("position-state shape does not match frame blocks")
        encoded = self.feature_encoder(
            frame_blocks.reshape(batch, decisions * seconds, features)
        )
        recurrent, hidden = self.recurrent(encoded, hidden)
        decision_state = recurrent[:, seconds - 1 :: seconds, :]
        position = self.position_encoder(position_states)
        auxiliary = self.auxiliary(decision_state)
        market_for_policy = (
            decision_state.detach()
            if self.policy_detaches_market_state
            else decision_state
        )
        policy_inputs = [market_for_policy, position]
        if self.policy_uses_auxiliary_forecasts:
            # The forecast values are causal inputs to the policy, but policy
            # gradients cannot rewrite the forecaster merely to justify actions.
            policy_inputs.append(auxiliary.detach())
        joined = torch.cat(policy_inputs, dim=-1)
        return (
            self.policy(joined),
            self.value(joined).squeeze(-1),
            auxiliary,
            hidden,
        )

    @torch.no_grad()
    def act(
        self,
        frame_block: Tensor,
        position_state: Tensor,
        hidden: tuple[Tensor, Tensor] | None,
        *,
        deterministic: bool,
        generator: torch.Generator | None = None,
    ) -> tuple[int, float, float, Tensor, Tensor, tuple[Tensor, Tensor]]:
        if frame_block.ndim == 2:
            frame_block = frame_block[None, None]
        if position_state.ndim == 1:
            position_state = position_state[None, None]
        logits, value, auxiliary, hidden = self(frame_block, position_state, hidden)
        logits = logits[0, -1]
        probabilities = torch.softmax(logits, dim=-1)
        if deterministic:
            action = int(logits.argmax().item())
        else:
            action = int(torch.multinomial(probabilities, 1, generator=generator).item())
        log_probability = float(torch.log_softmax(logits, dim=-1)[action].item())
        return (
            action,
            log_probability,
            float(value[0, -1].item()),
            probabilities.detach().cpu(),
            auxiliary[0, -1].detach().cpu(),
            hidden,
        )

    def architecture(self) -> dict[str, Any]:
        return {
            "feature_count": self.feature_count,
            "position_count": self.position_count,
            "action_count": self.action_count,
            "auxiliary_count": self.auxiliary_count,
            "policy_uses_auxiliary_forecasts": self.policy_uses_auxiliary_forecasts,
            "policy_detaches_market_state": self.policy_detaches_market_state,
        }
