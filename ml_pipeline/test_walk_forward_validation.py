from __future__ import annotations

import unittest

import numpy as np

from run_walk_forward_validation import MAX_HORIZON_SECONDS, day_epoch, fold_slices


class WalkForwardSliceTests(unittest.TestCase):
    def test_actual_observation_time_controls_boundaries_and_purge(self) -> None:
        validation = day_epoch("2026-08-11")
        test = day_epoch("2026-08-12")
        epochs = np.asarray([
            validation - MAX_HORIZON_SECONDS - 1,
            validation - MAX_HORIZON_SECONDS,
            validation - 1,
            validation,
            test - MAX_HORIZON_SECONDS - 1,
            test - MAX_HORIZON_SECONDS,
            test - 1,
            test,
            test + 86_400 - MAX_HORIZON_SECONDS - 1,
            test + 86_400 - MAX_HORIZON_SECONDS,
        ], dtype=np.int64)

        self.assertEqual(
            fold_slices(epochs, "2026-08-11", "2026-08-12"),
            {
                "train": (0, 1),
                "validation": (3, 5),
                "test": (7, 9),
            },
        )


if __name__ == "__main__":
    unittest.main()
