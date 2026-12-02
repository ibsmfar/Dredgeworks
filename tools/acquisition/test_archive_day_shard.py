from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import archive_day_shard
from archive_day_shard import copy_verified, sha256_file, validate_existing
from day_archive_reader import iter_archived_pages
from sharded_spool_v3 import BoundedShardPipeline


class ArchiveDayShardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.scratch = self.root / "scratch"
        self.archive = self.root / "archive"
        self.scratch.mkdir()
        self.archive.mkdir()
        (self.archive / ".ml_archive_root.json").write_text("{}\n")
        self.policy = "policy"
        self.value = date(2026, 8, 3)
        self.source_dir = self.scratch / self.policy
        self.source_dir.mkdir()
        self.shard = self.source_dir / "2026-08-03.hsp3"
        self.checkpoint = self.source_dir / "2026-08-03.checkpoint.json"
        self.shard.write_bytes(b"verified-shard-records" * 1000)
        self.checkpoint.write_text('{"committed":true}\n')

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def arguments(self, *, delete: bool = False) -> argparse.Namespace:
        return argparse.Namespace(
            ml_db=self.root / "unused.sqlite",
            scratch_dir=self.scratch,
            archive_root=self.archive,
            policy_version=self.policy,
            date=self.value,
            timezone="America/Toronto",
            delete_source=delete,
            verify_existing=False,
            legacy_completion=None,
        )

    def test_verified_archive_commits_manifest_before_source_deletion(self) -> None:
        summary = {"windows": 2, "pages": 3, "transactions": 4, "records": 3}
        with (
            patch.object(
                archive_day_shard,
                "parse_args",
                return_value=self.arguments(delete=True),
            ),
            patch.object(
                archive_day_shard,
                "verify_local",
                return_value=(summary, self.shard, self.checkpoint),
            ),
        ):
            self.assertEqual(archive_day_shard.main(), 0)
        manifest = validate_existing(self.archive, self.policy, self.value, deep=True)
        self.assertEqual(manifest["pages"], 3)
        self.assertFalse(self.shard.exists())
        self.assertFalse(self.checkpoint.exists())

    def test_interrupted_copy_never_commits_destination_or_manifest(self) -> None:
        destination = self.root / "destination.hsp3"

        def interrupted(incoming, outgoing, *, length):
            outgoing.write(incoming.read(11))
            raise OSError("injected copy interruption")

        with patch.object(shutil, "copyfileobj", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "copy interruption"):
                copy_verified(self.shard, destination, sha256_file(self.shard))
        self.assertFalse(destination.exists())
        self.assertTrue(self.shard.exists())
        copy_verified(self.shard, destination, sha256_file(self.shard))
        self.assertEqual(sha256_file(destination), sha256_file(self.shard))

    def test_conflicting_existing_archive_fails_closed(self) -> None:
        destination = self.root / "destination.hsp3"
        destination.write_bytes(b"different")
        with self.assertRaisesRegex(RuntimeError, "conflicting external file"):
            copy_verified(self.shard, destination, sha256_file(self.shard))
        self.assertEqual(destination.read_bytes(), b"different")

    def test_manifest_checksum_detects_silent_archive_corruption(self) -> None:
        summary = {"windows": 1, "pages": 1, "transactions": 1, "records": 1}
        with (
            patch.object(
                archive_day_shard, "parse_args", return_value=self.arguments()
            ),
            patch.object(
                archive_day_shard,
                "verify_local",
                return_value=(summary, self.shard, self.checkpoint),
            ),
        ):
            archive_day_shard.main()
        manifest = validate_existing(self.archive, self.policy, self.value, deep=True)
        archived = (
            self.archive
            / "raw_day_shards"
            / self.policy
            / self.value.isoformat()
            / manifest["shard"]["file"]
        )
        with archived.open("r+b") as handle:
            handle.seek(3)
            original = handle.read(1)
            handle.seek(3)
            handle.write(bytes([original[0] ^ 0xFF]))
        with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
            validate_existing(self.archive, self.policy, self.value, deep=True)

    def test_archived_day_streams_back_with_exact_page_and_transaction_totals(
        self,
    ) -> None:
        self.shard.unlink()
        self.checkpoint.unlink()
        pipeline = BoundedShardPipeline(
            self.source_dir, self.value.isoformat(), compression_workers=1
        )
        for ordinal in range(2):
            pipeline.submit(
                window_id=77,
                ordinal=ordinal,
                request_token=None if ordinal == 0 else "next",
                response_token="next" if ordinal == 0 else None,
                transactions=[
                    {
                        "blockTime": 100 + ordinal * 10 + index,
                        "slot": ordinal + 1,
                        "transactionIndex": index,
                        "transaction": {"signatures": [f"sig-{ordinal}-{index}"]},
                    }
                    for index in range(3)
                ],
            ).result(timeout=5)
        pipeline.drain_and_close()
        summary = {"windows": 1, "pages": 2, "transactions": 6, "records": 2}
        with (
            patch.object(
                archive_day_shard, "parse_args", return_value=self.arguments()
            ),
            patch.object(
                archive_day_shard,
                "verify_local",
                return_value=(summary, self.shard, self.checkpoint),
            ),
        ):
            archive_day_shard.main()
        pages = list(iter_archived_pages(self.archive, self.policy, self.value))
        self.assertEqual(len(pages), 2)
        self.assertEqual(sum(len(page.transactions) for page in pages), 6)
        self.assertEqual(pages[1].header["response_token"], None)

    def test_restart_after_manifest_commit_removes_only_matching_local_copy(
        self,
    ) -> None:
        summary = {"windows": 1, "pages": 1, "transactions": 1, "records": 1}
        with (
            patch.object(
                archive_day_shard, "parse_args", return_value=self.arguments()
            ),
            patch.object(
                archive_day_shard,
                "verify_local",
                return_value=(summary, self.shard, self.checkpoint),
            ),
        ):
            archive_day_shard.main()
        self.assertTrue(self.shard.exists())
        verify_args = self.arguments(delete=True)
        verify_args.verify_existing = True
        with patch.object(archive_day_shard, "parse_args", return_value=verify_args):
            archive_day_shard.main()
        self.assertFalse(self.shard.exists())
        self.assertFalse(self.checkpoint.exists())

    def test_hybrid_archive_commits_legacy_completion_provenance(self) -> None:
        legacy_path = self.root / "legacy.json"
        legacy = {
            "version": "legacy-page-spool-completion-v1",
            "status": "complete",
            "policy_version": self.policy,
            "date": self.value.isoformat(),
            "legacy_spool_root": "/external/raw_spool",
            "completed_windows": 1,
            "window_records": [{"window_id": 9, "pages": 2, "transactions": 7}],
        }
        legacy_path.write_text(json.dumps(legacy))
        args = self.arguments()
        args.legacy_completion = legacy_path
        summary = {
            "windows": 2,
            "sharded_windows": 1,
            "legacy_completed_windows": 1,
            "pages": 1,
            "transactions": 2,
            "records": 1,
        }
        with (
            patch.object(archive_day_shard, "parse_args", return_value=args),
            patch.object(
                archive_day_shard,
                "verify_local",
                return_value=(summary, self.shard, self.checkpoint, legacy),
            ),
        ):
            self.assertEqual(archive_day_shard.main(), 0)
        manifest = validate_existing(self.archive, self.policy, self.value, deep=True)
        self.assertEqual(manifest["legacy_completed_windows"], 1)
        self.assertEqual(
            manifest["legacy_completion"]["legacy_spool_root"],
            "/external/raw_spool",
        )
        archived_legacy = (
            self.archive
            / "raw_day_shards"
            / self.policy
            / self.value.isoformat()
            / "legacy-completion.json"
        )
        self.assertEqual(json.loads(archived_legacy.read_text()), legacy)


if __name__ == "__main__":
    unittest.main()
