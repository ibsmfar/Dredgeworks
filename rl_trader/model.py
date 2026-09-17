from __future__ import annotations

from typing import Any

try:
    import torch
    from torch import Tensor, nn
except ImportError as error:  # pragma: no cover - exercised by CLI dependency check
    raise ImportError(
        "PyTorch is required for rl_trader.model; install rl_trader/requirements.lock.txt"
    ) from error

from .config import AgentConfig


class RecurrentDistributionalQ(nn.Module):
    """Dueling recurrent quantile-Q network over 30 one-second frame blocks."""

    def __init__(self, feature_count: int, position_count: int, action_count: int, config: AgentConfig):
        super().__init__()
        config.validate()
        self.feature_count = feature_count
        self.position_count = position_count
        self.action_count = action_count
        self.quantile_count = config.quantiles
        self.feature_encoder = nn.Sequential(
            nn.Linear(feature_count, config.feature_hidden),
            nn.SiLU(),
            nn.Linear(config.feature_hidden, config.feature_hidden),
            nn.SiLU(),
        )
        self.recurrent = nn.LSTM(config.feature_hidden, config.recurrent_hidden, batch_first=True)
        self.position_encoder = nn.Sequential(
            nn.Linear(position_count, config.position_hidden),
            nn.SiLU(),
        )
        joined = config.recurrent_hidden + config.position_hidden
        self.value = nn.Sequential(
            nn.Linear(joined, config.feature_hidden),
            nn.SiLU(),
            nn.Linear(config.feature_hidden, config.quantiles),
        )
        self.advantage = nn.Sequential(
            nn.Linear(joined, config.feature_hidden),
            nn.SiLU(),
            nn.Linear(config.feature_hidden, action_count * config.quantiles),
        )

    def forward(
        self,
        frame_blocks: Tensor,
        position_states: Tensor,
        hidden: tuple[Tensor, Tensor] | None = None,
    ) -> tuple[Tensor, tuple[Tensor, Tensor]]:
        """Return quantiles shaped [batch, decision, action, quantile]."""
        if frame_blocks.ndim != 4:
            raise ValueError("frame_blocks must be [batch, decision, second, feature]")
        batch, decisions, seconds, features = frame_blocks.shape
        if features != self.feature_count:
            raise ValueError("input feature count does not match model")
        if position_states.shape != (batch, decisions, self.position_count):
            raise ValueError("position state shape does not match frame blocks")
        encoded = self.feature_encoder(frame_blocks.reshape(batch, decisions * seconds, features))
        recurrent, hidden = self.recurrent(encoded, hidden)
        decision_state = recurrent[:, seconds - 1 :: seconds, :]
        position = self.position_encoder(position_states)
        joined = torch.cat((decision_state, position), dim=-1)
        value = self.value(joined).unsqueeze(2)
        advantage = self.advantage(joined).reshape(
            batch, decisions, self.action_count, self.quantile_count
        )
        quantiles = value + advantage - advantage.mean(dim=2, keepdim=True)
        return quantiles, hidden

    @torch.no_grad()
    def greedy_action(
        self,
        frame_block: Tensor,
        position_state: Tensor,
        hidden: tuple[Tensor, Tensor] | None = None,
    ) -> tuple[int, tuple[Tensor, Tensor], Tensor]:
        if frame_block.ndim == 2:
            frame_block = frame_block[None, None, :, :]
        if position_state.ndim == 1:
            position_state = position_state[None, None, :]
        quantiles, hidden = self(frame_block, position_state, hidden)
        means = quantiles[0, -1].mean(dim=-1)
        return int(means.argmax().item()), hidden, quantiles[0, -1]

    def architecture(self) -> dict[str, Any]:
        return {
            "feature_count": self.feature_count,
            "position_count": self.position_count,
            "action_count": self.action_count,
            "quantile_count": self.quantile_count,
        }

