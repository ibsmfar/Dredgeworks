from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from spool_checkpoint_v2 import (
    audit_checkpoint_chain,
    clean_shutdown_is_valid,
    commit_clean_shutdown,
    commit_page_checkpoint,
    fast_resume,
)


def install_page(
    directory: Path,
    *,
    window_id: int,
    ordinal: int,
    request_token: str | None,
    response_token: str | None,
    payload: bytes,
    transactions: int = 100,
) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    data_file = f"{ordinal:08d}.json.zst"
    meta = {
        "window_id": window_id,
        "page_ordinal": ordinal,
        "request_token": request_token,
        "response_token": response_token,
        "transactions_received": transactions,
        "first_block_time": 1,
        "last_block_time": 2,
        "rpc_credits": 50,
        "compressed_bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "data_file": data_file,
        "compression_codec": "zstd-json-v1",
    }
    (directory / data_file).write_bytes(payload)
    (directory / f"{ordinal:08d}.meta.json").write_text(
        json.dumps(meta, sort_keys=True)
    )
    return meta


class SpoolCheckpointV2Tests(unittest.TestCase):
    def test_clean_restart_reads_only_checkpoint_and_tail(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "window"
            first = install_page(
                directory,
                window_id=7,
                ordinal=0,
                request_token=None,
                response_token="next",
                payload=b"first",
            )
            commit_page_checkpoint(
                directory,
                window_id=7,
                base_ordinal=0,
                base_token=None,
                page_meta=first,
            )
            second = install_page(
                directory,
                window_id=7,
                ordinal=1,
                request_token="next",
                response_token=None,
                payload=b"second",
                transactions=12,
            )
            expected = commit_page_checkpoint(
                directory,
                window_id=7,
                base_ordinal=0,
                base_token=None,
                page_meta=second,
            )
            actual = fast_resume(
                directory,
                window_id=7,
                base_ordinal=0,
                base_token=None,
                clean_shutdown=True,
            )
            self.assertEqual(actual, expected)
            self.assertTrue(actual.complete)
            self.assertEqual(actual.transactions, 112)

    def test_repeating_same_page_checkpoint_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            meta = install_page(
                directory,
                window_id=1,
                ordinal=0,
                request_token=None,
                response_token="next",
                payload=b"payload",
            )
            first = commit_page_checkpoint(
                directory,
                window_id=1,
                base_ordinal=0,
                base_token=None,
                page_meta=meta,
            )
            second = commit_page_checkpoint(
                directory,
                window_id=1,
                base_ordinal=0,
                base_token=None,
                page_meta=meta,
            )
            self.assertEqual(first, second)
            self.assertEqual(second.transactions, 100)

    def test_conflicting_retry_and_broken_token_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            first = install_page(
                directory,
                window_id=3,
                ordinal=0,
                request_token=None,
                response_token="token-1",
                payload=b"one",
            )
            commit_page_checkpoint(
                directory,
                window_id=3,
                base_ordinal=0,
                base_token=None,
                page_meta=first,
            )
            conflicting = dict(first, sha256="0" * 64)
            with self.assertRaisesRegex(RuntimeError, "conflicts"):
                commit_page_checkpoint(
                    directory,
                    window_id=3,
                    base_ordinal=0,
                    base_token=None,
                    page_meta=conflicting,
                )
            second = install_page(
                directory,
                window_id=3,
                ordinal=1,
                request_token="wrong",
                response_token=None,
                payload=b"two",
            )
            with self.assertRaisesRegex(RuntimeError, "token chain"):
                commit_page_checkpoint(
                    directory,
                    window_id=3,
                    base_ordinal=0,
                    base_token=None,
                    page_meta=second,
                )

    def test_tail_corruption_blocks_fast_restart(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            meta = install_page(
                directory,
                window_id=4,
                ordinal=0,
                request_token=None,
                response_token=None,
                payload=b"good",
            )
            commit_page_checkpoint(
                directory,
                window_id=4,
                base_ordinal=0,
                base_token=None,
                page_meta=meta,
            )
            (directory / "00000000.json.zst").write_bytes(b"bad")
            with self.assertRaisesRegex(RuntimeError, "tail payload"):
                fast_resume(
                    directory,
                    window_id=4,
                    base_ordinal=0,
                    base_token=None,
                    clean_shutdown=True,
                )

    def test_unclean_or_missing_checkpoint_requires_full_audit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with self.assertRaisesRegex(RuntimeError, "unclean shutdown"):
                fast_resume(
                    directory,
                    window_id=5,
                    base_ordinal=0,
                    base_token=None,
                    clean_shutdown=False,
                )
            with self.assertRaisesRegex(RuntimeError, "missing v2 checkpoint"):
                fast_resume(
                    directory,
                    window_id=5,
                    base_ordinal=0,
                    base_token=None,
                    clean_shutdown=True,
                )

    def test_full_audit_detects_old_page_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            first = install_page(
                directory,
                window_id=6,
                ordinal=0,
                request_token=None,
                response_token="next",
                payload=b"first",
            )
            commit_page_checkpoint(
                directory,
                window_id=6,
                base_ordinal=0,
                base_token=None,
                page_meta=first,
            )
            second = install_page(
                directory,
                window_id=6,
                ordinal=1,
                request_token="next",
                response_token=None,
                payload=b"second",
            )
            checkpoint = commit_page_checkpoint(
                directory,
                window_id=6,
                base_ordinal=0,
                base_token=None,
                page_meta=second,
            )
            (directory / "00000000.json.zst").write_bytes(b"older-corruption")
            # Resume remains fast; exhaustive validation occurs before import.
            fast_resume(
                directory,
                window_id=6,
                base_ordinal=0,
                base_token=None,
                clean_shutdown=True,
            )
            with self.assertRaisesRegex(RuntimeError, "payload"):
                audit_checkpoint_chain(directory, checkpoint)

    def test_clean_marker_requires_every_worker_to_drain(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            job = Path(temporary)
            with self.assertRaisesRegex(RuntimeError, "every worker"):
                commit_clean_shutdown(
                    job, job_id="batch-1", worker_states=["drained", "running"]
                )
            commit_clean_shutdown(
                job, job_id="batch-1", worker_states=["drained", "drained"]
            )
            self.assertTrue(clean_shutdown_is_valid(job, job_id="batch-1"))
            self.assertFalse(clean_shutdown_is_valid(job, job_id="other"))


if __name__ == "__main__":
    unittest.main()
