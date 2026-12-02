from __future__ import annotations

import unittest

import numpy as np

from repair_native_sol_materializations import merge_arrays, validate_arrays


class SelectiveRepairMergeTests(unittest.TestCase):
    def old_arrays(self) -> dict[str, np.ndarray]:
        return {
            "features": np.array([[1.0], [2.0], [3.0]], np.float32),
            "targets": np.array([[0.1], [0.2], [0.3]], np.float32),
            "observation_epoch": np.array([10, 10, 20], np.int64),
            "campaign_start_epoch": np.array([1, 1, 1], np.int64),
            "campaign_ordinal": np.array([0, 0, 0], np.int16),
            "mint_code": np.array([0, 1, 0], np.int32),
        }

    def test_replaces_entire_affected_mint_and_preserves_other_bytes(self) -> None:
        repaired = {
            1: (
                np.array([[8.0], [9.0]], np.float32),
                np.array([[0.8], [0.9]], np.float32),
                np.array([15, 25], np.int64),
                np.array([1, 1], np.int64),
                np.array([0, 0], np.int16),
            )
        }
        merged = merge_arrays(self.old_arrays(), repaired)
        self.assertEqual(merged["features"].ravel().tolist(), [1.0, 8.0, 3.0, 9.0])
        self.assertEqual(merged["mint_code"].tolist(), [0, 1, 0, 1])
        validate_arrays(merged, 2)

    def test_duplicate_row_identity_fails_closed(self) -> None:
        values = self.old_arrays()
        values["mint_code"] = np.array([0, 0, 1], np.int32)
        values["observation_epoch"] = np.array([10, 10, 20], np.int64)
        with self.assertRaisesRegex(RuntimeError, "duplicate row identities"):
            validate_arrays(values, 2)

    def test_empty_repaired_mint_removes_only_its_old_rows(self) -> None:
        repaired = {
            1: (
                np.empty((0, 1), np.float32),
                np.empty((0, 1), np.float32),
                np.empty(0, np.int64),
                np.empty(0, np.int64),
                np.empty(0, np.int16),
            )
        }
        merged = merge_arrays(self.old_arrays(), repaired)
        self.assertEqual(merged["features"].ravel().tolist(), [1.0, 3.0])
        self.assertEqual(merged["mint_code"].tolist(), [0, 0])


if __name__ == "__main__":
    unittest.main()
