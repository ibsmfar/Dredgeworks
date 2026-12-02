"""Pinned inference only: no research imports, discovery or fitting."""

import hashlib, json
import numpy as np
from .config import HOME


class Model:
    def __init__(self):
        import lightgbm as lgb

        pin = json.loads((HOME / "research/FROZEN_CURRENT.json").read_text())
        bundle = HOME / "frozen/zeta_20261004_v1"
        file = bundle / "workspace/alpha/generated/zeta_tune_20261004_v1/model.txt"
        if hashlib.sha256(file.read_bytes()).hexdigest() != pin["model_sha256"]:
            raise ValueError("Frozen model checksum mismatch")
        self.booster = lgb.Booster(model_file=str(file))
        self.features = json.loads((bundle / "feature_order.json").read_text())
        self.cutoff = pin["cutoff"]
        if len(self.features) != 24 or self.booster.current_iteration() != 550:
            raise ValueError("Unexpected model contract")

    def predict(self, row):
        x = np.asarray(row, dtype=np.float32)
        if x.shape != (24,) or np.isinf(x).any():
            raise ValueError("Invalid feature vector")
        return float(self.booster.predict(x[None], num_threads=1)[0])
