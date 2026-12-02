from __future__ import annotations

import argparse
import json
import tempfile
import unittest
from pathlib import Path

from build_legacy_ingestion_cache import CACHE_VERSION, finalize_existing
from legacy_completion_snapshot import SNAPSHOT_VERSION
from sharded_spool_v3 import ShardWriter, build_page


class LegacyRefetchTests(unittest.TestCase):
    def test_refetched_shard_finalizes_only_after_exact_reconciliation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            snapshot = root / "snapshot.json"
            snapshot.write_text(
                json.dumps(
                    {
                        "version": SNAPSHOT_VERSION,
                        "status": "complete",
                        "date": "2026-08-05",
                        "policy_version": "policy",
                        "completed_windows": 1,
                        "expected_windows": 1,
                        "window_records": [
                            {"window_id": 7, "pages": 2, "transactions": 3}
                        ],
                    }
                )
            )
            with ShardWriter(root, "day") as writer:
                writer.append_batch(
                    [
                        build_page(
                            window_id=7,
                            ordinal=0,
                            request_token=None,
                            response_token="next",
                            transactions=[{"signature": "a", "blockTime": 1}],
                        ),
                        build_page(
                            window_id=7,
                            ordinal=1,
                            request_token="next",
                            response_token=None,
                            transactions=[
                                {"signature": "b", "blockTime": 2},
                                {"signature": "c", "blockTime": 3},
                            ],
                        ),
                    ]
                )
            result = finalize_existing(
                argparse.Namespace(snapshot=snapshot, output_dir=root, name="day")
            )
            self.assertEqual(result["version"], CACHE_VERSION)
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["pages"], 2)
            self.assertEqual(result["transactions"], 3)
            self.assertEqual(result["provenance"], "helius-legacy-window-refetch-v1")

    def test_refetched_shard_rejects_missing_transactions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            snapshot = root / "snapshot.json"
            snapshot.write_text(
                json.dumps(
                    {
                        "version": SNAPSHOT_VERSION,
                        "status": "complete",
                        "completed_windows": 1,
                        "window_records": [
                            {"window_id": 7, "pages": 2, "transactions": 2}
                        ],
                    }
                )
            )
            with ShardWriter(root, "day") as writer:
                writer.append(
                    build_page(
                        window_id=7,
                        ordinal=0,
                        request_token=None,
                        response_token=None,
                        transactions=[{"signature": "a", "blockTime": 1}],
                    )
                )
            with self.assertRaisesRegex(RuntimeError, "transaction mismatch"):
                finalize_existing(
                    argparse.Namespace(snapshot=snapshot, output_dir=root, name="day")
                )

    def test_refetched_shard_accepts_equivalent_repagination(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            snapshot = root / "snapshot.json"
            snapshot.write_text(
                json.dumps(
                    {
                        "version": SNAPSHOT_VERSION,
                        "status": "complete",
                        "completed_windows": 1,
                        "expected_windows": 1,
                        "window_records": [
                            {"window_id": 7, "pages": 2, "transactions": 3}
                        ],
                    }
                )
            )
            with ShardWriter(root, "day") as writer:
                writer.append(
                    build_page(
                        window_id=7,
                        ordinal=0,
                        request_token=None,
                        response_token=None,
                        transactions=[
                            {"signature": "a", "blockTime": 1},
                            {"signature": "b", "blockTime": 2},
                            {"signature": "c", "blockTime": 3},
                        ],
                    )
                )
            result = finalize_existing(
                argparse.Namespace(snapshot=snapshot, output_dir=root, name="day")
            )
            self.assertEqual(result["pages"], 1)
            self.assertEqual(result["transactions"], 3)


if __name__ == "__main__":
    unittest.main()
