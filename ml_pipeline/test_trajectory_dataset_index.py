from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from trajectory_dataset_index import iter_selected_arrays, load_index


class TrajectoryDatasetIndexTests(unittest.TestCase):
    def test_daily_mint_codes_are_remapped_globally_and_columns_are_selected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            day_rows = []
            for value, mints in (("2026-08-01", ["A", "B"]), ("2026-08-02", ["B", "C"])):
                directory = root / value
                directory.mkdir()
                artifact = directory / "trajectory.npz"
                np.savez_compressed(
                    artifact,
                    features=np.asarray([[1, 2], [3, 4]], np.float32),
                    targets=np.asarray([[5, 6], [7, 8]], np.float32),
                    observation_epoch=np.asarray([1, 2], np.int64),
                    campaign_start_epoch=np.asarray([1, 1], np.int64),
                    campaign_ordinal=np.asarray([0, 0], np.int16),
                    mint_code=np.asarray([0, 1], np.int32),
                )
                digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
                manifest = artifact.with_suffix(".manifest.json")
                manifest.write_text(json.dumps({
                    "contract_fingerprint": "contract",
                    "feature_names": ["f1", "f2"],
                    "target_names": ["t1", "t2"],
                    "rows": 2,
                    "mints": mints,
                }))
                day_rows.append({
                    "date": value,
                    "path": str(artifact),
                    "manifest": str(manifest),
                    "sha256": digest,
                    "rows": 2,
                    "mints": 2,
                })
            index_path = root / "index.json"
            index_path.write_text(json.dumps({
                "schema_version": "trajectory-daily-index-v1",
                "contract_fingerprint": "contract",
                "feature_names": ["f1", "f2"],
                "target_names": ["t1", "t2"],
                "days": day_rows,
            }))
            index = load_index(index_path, verify_hashes=True)
            arrays = list(iter_selected_arrays(
                index, feature_names=["f2"], target_names=["t1"]
            ))
            self.assertEqual(arrays[0]["features"].shape, (2, 1))
            self.assertEqual(arrays[0]["targets"].shape, (2, 1))
            self.assertEqual(arrays[0]["mint_code"].tolist(), [0, 1])
            self.assertEqual(arrays[1]["mint_code"].tolist(), [1, 2])


if __name__ == "__main__":
    unittest.main()
