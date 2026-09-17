"""One-coin recurrent reinforcement-learning trader.

The package deliberately depends on causal market trajectories, not the retired
supervised Entry Evaluation models.
"""

from .config import AgentConfig, EnvironmentConfig, FeatureConfig
from .contracts import BundleEstimate, MarketFrame, SwapEvent, Trajectory

__all__ = [
    "AgentConfig",
    "EnvironmentConfig",
    "FeatureConfig",
    "BundleEstimate",
    "MarketFrame",
    "SwapEvent",
    "Trajectory",
]

