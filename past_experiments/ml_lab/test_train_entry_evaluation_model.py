from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from train_entry_evaluation_model import (
    load_dataset,
    inverse_signed_log1p,
    regression_metrics,
    spearman,
    signed_log1p,
    upside_quantiles,
)


class EntryEvaluationTrainerTest(unittest.TestCase):
    def make_dataset(self, root: Path, crossed: bool = False) -> Path:
        root.mkdir(parents=True, exist_ok=True)
        path = root / "dataset.npz"
        split = np.array([0, 0, 1, 1, 2, 2], dtype=np.int8)
        np.savez_compressed(
            path,
            X=np.arange(18, dtype=np.float32).reshape(6, 3),
            y=np.arange(30, dtype=np.float32).reshape(6, 5),
            observation_epoch=np.arange(100, 106, dtype=np.int64),
            candidate_episode_id=np.arange(6, dtype=np.int64),
            sample_weight=np.ones(6, dtype=np.float32),
            split_code=split,
        )
        (root / "feature_names.json").write_text(json.dumps(["a", "b", "c"]))
        (root / "target_names.json").write_text(json.dumps([
            "mfe_30m", "mae_30m", "terminal_return_30m", "peak_minute_30m", "seconds_to_peak_30m"
        ]))
        (root / "split_names.json").write_text(json.dumps(["train", "validation", "test"]))
        rows = []
        for index in range(6):
            campaign = "shared" if crossed and index in (1, 2) else f"c{index // 2}"
            rows.append({"campaign_id": campaign, "split": ["train", "validation", "test"][index // 2]})
        (root / "metadata.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        return path

    def test_loads_supplied_chronological_split(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            dataset = load_dataset(self.make_dataset(Path(temporary)))
        self.assertEqual(dataset.split.tolist(), ["train", "train", "validation", "validation", "test", "test"])

    def test_rejects_campaign_crossing_split(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(ValueError, "campaigns cross"):
                load_dataset(self.make_dataset(Path(temporary), crossed=True))

    def test_metrics_and_upside_ranking(self) -> None:
        actual = np.array([0.0, 1.0, 2.0, 3.0])
        predicted = np.array([0.1, 0.9, 2.2, 2.8])
        self.assertAlmostEqual(spearman(actual, predicted) or 0.0, 1.0)
        metrics = regression_metrics(actual, predicted)
        self.assertAlmostEqual(float(metrics["mae"]), 0.15)
        buckets = upside_quantiles(predicted, {"mfe_30m": actual}, bins=2)
        self.assertEqual(buckets[-1]["actual_mfe_30m_mean"], 2.5)
        heavy_tail = np.array([-10.0, -0.5, 0.0, 2.0, 384.43])
        np.testing.assert_allclose(inverse_signed_log1p(signed_log1p(heavy_tail)), heavy_tail)


if __name__ == "__main__":
    unittest.main()
