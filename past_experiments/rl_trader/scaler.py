from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

from .contracts import Trajectory


@dataclass(frozen=True)
class FeatureScaler:
    feature_names: tuple[str, ...]
    median: np.ndarray
    scale: np.ndarray
    clip: float = 20.0

    @classmethod
    def fit(
        cls,
        trajectories: Iterable[Trajectory],
        *,
        max_frames_per_campaign: int = 20_000,
        seed: int = 17,
        clip: float = 20.0,
    ) -> "FeatureScaler":
        rng = np.random.default_rng(seed)
        samples: list[np.ndarray] = []
        names: tuple[str, ...] | None = None
        for trajectory in trajectories:
            trajectory.validate()
            if names is None:
                names = trajectory.feature_names
            elif trajectory.feature_names != names:
                raise ValueError("cannot fit a scaler across incompatible feature schemas")
            matrix = trajectory.features
            if len(matrix) > max_frames_per_campaign:
                indices = np.sort(rng.choice(len(matrix), max_frames_per_campaign, replace=False))
                matrix = matrix[indices]
            samples.append(matrix)
        if not samples or names is None:
            raise ValueError("at least one training trajectory is required")
        matrix = np.concatenate(samples, axis=0).astype(np.float64)
        median = np.median(matrix, axis=0)
        q25, q75 = np.percentile(matrix, [25, 75], axis=0)
        scale = q75 - q25
        scale[scale < 1e-6] = 1.0
        return cls(names, median.astype(np.float32), scale.astype(np.float32), clip)

    def transform(self, values: np.ndarray) -> np.ndarray:
        if values.shape[-1] != len(self.feature_names):
            raise ValueError("feature count does not match scaler")
        result = (values.astype(np.float32) - self.median) / self.scale
        return np.clip(result, -self.clip, self.clip).astype(np.float32)

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            path,
            metadata=np.asarray(json.dumps({
                "feature_names": self.feature_names,
                "clip": self.clip,
            }, sort_keys=True)),
            median=self.median,
            scale=self.scale,
        )

    @classmethod
    def load(cls, path: Path) -> "FeatureScaler":
        with np.load(path, allow_pickle=False) as data:
            metadata = json.loads(str(data["metadata"]))
            return cls(
                tuple(metadata["feature_names"]),
                data["median"].copy(),
                data["scale"].copy(),
                float(metadata["clip"]),
            )

