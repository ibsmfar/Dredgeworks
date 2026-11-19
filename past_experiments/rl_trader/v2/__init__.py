"""Second-generation recurrent policy trainer for exogenous coin replays."""

from .config import PPOConfig
from .model import RecurrentActorCritic

__all__ = ["PPOConfig", "RecurrentActorCritic"]
