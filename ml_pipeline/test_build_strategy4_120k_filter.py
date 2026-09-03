import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from build_strategy4_120k_filter import scan_daily_shard


class CachedPeakFilterTests(unittest.TestCase):
    def test_cached_scan_proves_crossing_without_rejecting_other_mint(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "trajectory_v3_usd.manifest.json"
            manifest.write_text(json.dumps({
                "date": "2026-08-01",
                "feature_names": ["noise", "log_market_cap_usd"],
                "mints": ["below", "crossed"],
            }))
            np.savez_compressed(
                root / "trajectory_v3_usd.npz",
                features=np.asarray([
                    [0.0, np.log(80_000.0)],
                    [0.0, np.log(130_000.0)],
                    [0.0, np.log(110_000.0)],
                ], dtype=np.float32),
                mint_code=np.asarray([0, 1, 1], dtype=np.int32),
                observation_epoch=np.asarray([10, 20, 15], dtype=np.int64),
            )

            result = scan_daily_shard(str(manifest), 120_000.0)
            rows = {mint: (count, maximum, first) for mint, count, maximum, first in result.rows}
            self.assertIsNone(rows["below"][2])
            self.assertEqual(rows["crossed"][2], 20)
            self.assertGreater(rows["crossed"][1], 120_000.0)


if __name__ == "__main__":
    unittest.main()
