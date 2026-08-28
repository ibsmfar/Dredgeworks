import unittest

import numpy as np

from train_review_benchmarks import (
    LINEAR_LEARNING_RATE,
    STANDARDIZED_FEATURE_CLIP,
    make_linear_model,
    transform,
    validate_probability,
)


class LinearTransformTests(unittest.TestCase):
    def test_imputes_missing_and_clips_extreme_standardized_values(self) -> None:
        values = np.asarray([[np.nan, 1_000_000.0, -1_000_000.0]], dtype=np.float32)
        mean = np.asarray([3.0, 0.0, 0.0], dtype=np.float32)
        scale = np.asarray([2.0, 1.0, 1.0], dtype=np.float32)

        result = transform(values, mean, scale)

        np.testing.assert_array_equal(
            result,
            np.asarray([[0.0, STANDARDIZED_FEATURE_CLIP, -STANDARDIZED_FEATURE_CLIP]], dtype=np.float32),
        )
        self.assertTrue(np.isfinite(result).all())

    def test_extreme_weighted_multiclass_fit_stays_finite(self) -> None:
        raw = np.asarray([
            [1_000_000.0, -1_000_000.0],
            [-1_000_000.0, 1_000_000.0],
            [0.0, 0.0],
        ] * 9, dtype=np.float32)
        x = transform(raw, np.zeros(2, dtype=np.float32), np.ones(2, dtype=np.float32))
        truth = np.repeat(np.arange(9), 3)
        weights = np.full(len(truth), 57.0, dtype=np.float64)
        model = make_linear_model()

        for _ in range(3):
            model.partial_fit(x, truth, classes=np.arange(9), sample_weight=weights)

        probability = model.predict_proba(x)
        self.assertEqual(model.eta0, LINEAR_LEARNING_RATE)
        self.assertTrue(np.isfinite(model.coef_).all())
        self.assertTrue(np.isfinite(model.decision_function(x)).all())
        validate_probability(probability, terminal=True, context="test")


if __name__ == "__main__":
    unittest.main()
