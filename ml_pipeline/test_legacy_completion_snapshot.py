from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from legacy_completion_snapshot import SNAPSHOT_VERSION, load_snapshot


class LegacyCompletionSnapshotTests(unittest.TestCase):
    def test_committed_sorted_snapshot_loads(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "snapshot.json"
            path.write_text(
                json.dumps(
                    {
                        "version": SNAPSHOT_VERSION,
                        "status": "complete",
                        "policy_version": "policy",
                        "date": "2026-08-13",
                        "completed_windows": 2,
                        "window_records": [
                            {"window_id": 2, "pages": 1, "transactions": 1},
                            {"window_id": 3, "pages": 2, "transactions": 5},
                        ],
                    }
                )
            )
            loaded = load_snapshot(
                path, policy="policy", process_date=date(2026, 8, 13)
            )
            self.assertEqual(loaded["completed_windows"], 2)

    def test_duplicate_or_unsorted_ids_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "snapshot.json"
            path.write_text(
                json.dumps(
                    {
                        "version": SNAPSHOT_VERSION,
                        "status": "complete",
                        "policy_version": "policy",
                        "date": "2026-08-13",
                        "completed_windows": 2,
                        "window_records": [
                            {"window_id": 3},
                            {"window_id": 2},
                        ],
                    }
                )
            )
            with self.assertRaisesRegex(RuntimeError, "duplicated/unsorted"):
                load_snapshot(path)


if __name__ == "__main__":
    unittest.main()
