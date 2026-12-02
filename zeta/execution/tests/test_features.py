import json
from pathlib import Path
import sys
import unittest

import numpy as np

from zeta.execution.config import HOME
from zeta.execution.features import Features, Swap
from zeta.execution.model import Model

FROZEN_ROOT = HOME / "frozen/zeta_20261004_v1"
FROZEN_MODEL = FROZEN_ROOT / "workspace/alpha/generated/zeta_tune_20261004_v1/model.txt"
FROZEN_FIXTURE = FROZEN_ROOT / "prediction_fixture.npz"


class FeatureTests(unittest.TestCase):
    def test_reference_parity(self):
        fixture_dir = Path(__file__).parent / "fixtures"
        data = json.loads((fixture_dir / "features.json").read_text())
        features = Features(data["graduation"], data["fx"])
        actual = np.array(
            [
                features.update(t, (i, 0), [Swap(**swap) for swap in tx])[0]
                for i, (t, tx) in enumerate(zip(data["times"], data["transactions"]))
            ]
        )
        expected = np.load(fixture_dir / "expected.npy")
        np.testing.assert_allclose(
            actual, expected, rtol=2e-6, atol=2e-6, equal_nan=True
        )
        self.assertNotIn("torch", sys.modules)
        if FROZEN_MODEL.exists():
            model = Model()
            a = model.booster.predict(actual, num_threads=1)
            b = model.booster.predict(expected, num_threads=1)
            np.testing.assert_allclose(a, b, rtol=0, atol=1e-12)

    @unittest.skipUnless(
        FROZEN_MODEL.exists() and FROZEN_FIXTURE.exists(),
        "local frozen model artifact not checked into git",
    )
    def test_frozen_prediction_fixture(self):
        model = Model()
        fixture = np.load(FROZEN_FIXTURE)
        prob = model.booster.predict(fixture["x"], num_threads=1)
        np.testing.assert_allclose(prob, fixture["probability"], rtol=0, atol=1e-12)
        np.testing.assert_array_equal(prob >= model.cutoff, fixture["call"])
