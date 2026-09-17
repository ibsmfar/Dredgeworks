from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import sharded_spool_v3
import zstandard as zstd
from sharded_spool_v3 import BoundedShardPipeline, ShardWriter, build_page


def transactions(ordinal: int, count: int = 3) -> list[dict]:
    return [
        {"blockTime": ordinal * 10 + index, "signature": f"sig-{ordinal}-{index}"}
        for index in range(count)
    ]


class ShardedSpoolV3Tests(unittest.TestCase):
    def test_projected_page_has_an_explicit_non_raw_payload_version(self) -> None:
        rows = transactions(0)
        for row in rows:
            row["archiveProjection"] = "swap-decoder-input-v1"
        page = build_page(
            window_id=1,
            ordinal=0,
            request_token=None,
            response_token=None,
            transactions=rows,
        )
        payload = json.loads(zstd.ZstdDecompressor().decompress(page.payload))
        self.assertEqual(payload["version"], "helius-swap-decoder-page-v1")

    def test_small_group_commits_on_timer_without_deadlock(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            pipeline = BoundedShardPipeline(
                Path(temporary),
                "day",
                compression_workers=1,
                commit_pages=16,
                commit_interval_seconds=0.05,
            )
            future = pipeline.submit(
                window_id=1,
                ordinal=0,
                request_token=None,
                response_token=None,
                transactions=transactions(0),
            )
            self.assertEqual(future.result(timeout=2).key, "1:0")
            pipeline.drain_and_close()

    def test_group_futures_resolve_only_after_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            entered = threading.Event()
            release = threading.Event()
            original = sharded_spool_v3.durable_atomic_write

            def delayed_checkpoint(path, payload):
                entered.set()
                self.assertTrue(release.wait(timeout=2))
                return original(path, payload)

            pipeline = BoundedShardPipeline(
                Path(temporary),
                "day",
                compression_workers=1,
                commit_pages=2,
                commit_interval_seconds=1,
            )
            with patch.object(
                sharded_spool_v3, "durable_atomic_write", delayed_checkpoint
            ):
                first = pipeline.submit(
                    window_id=2,
                    ordinal=0,
                    request_token=None,
                    response_token="next",
                    transactions=transactions(0),
                )
                second = pipeline.submit(
                    window_id=2,
                    ordinal=1,
                    request_token="next",
                    response_token=None,
                    transactions=transactions(1),
                )
                self.assertTrue(entered.wait(timeout=2))
                self.assertFalse(first.done())
                self.assertFalse(second.done())
                release.set()
                first.result(timeout=2)
                second.result(timeout=2)
            pipeline.drain_and_close()

    def test_group_commit_uses_one_shard_fsync(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            pipeline = BoundedShardPipeline(
                Path(temporary),
                "day",
                compression_workers=1,
                commit_pages=8,
                commit_interval_seconds=1,
            )
            real_fsync = sharded_spool_v3.os.fsync
            with patch.object(
                sharded_spool_v3.os, "fsync", wraps=real_fsync
            ) as fsync:
                futures = [
                    pipeline.submit(
                        window_id=3 + ordinal,
                        ordinal=0,
                        request_token=None,
                        response_token=None,
                        transactions=transactions(ordinal),
                    )
                    for ordinal in range(8)
                ]
                for future in futures:
                    future.result(timeout=3)
                # One shard fsync plus checkpoint file/directory durability,
                # rather than that full sequence for every page.
                self.assertLessEqual(fsync.call_count, 3)
            pipeline.drain_and_close()

    def test_identical_duplicate_inside_group_is_written_once(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pipeline = BoundedShardPipeline(
                root,
                "day",
                compression_workers=2,
                commit_pages=2,
                commit_interval_seconds=1,
            )
            arguments = dict(
                window_id=4,
                ordinal=0,
                request_token=None,
                response_token=None,
                transactions=transactions(0),
            )
            first = pipeline.submit(**arguments)
            second = pipeline.submit(**arguments)
            self.assertEqual(first.result(timeout=3), second.result(timeout=3))
            pipeline.drain_and_close()
            with ShardWriter(root, "day") as writer:
                self.assertEqual(len(writer.catalog), 1)

    def test_group_checkpoint_failure_recovers_exact_complete_records(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pages = [
                build_page(
                    window_id=5,
                    ordinal=ordinal,
                    request_token=None if ordinal == 0 else f"t-{ordinal}",
                    response_token=f"t-{ordinal + 1}" if ordinal < 3 else None,
                    transactions=transactions(ordinal),
                )
                for ordinal in range(4)
            ]
            writer = ShardWriter(root, "day")
            with patch.object(
                sharded_spool_v3,
                "durable_atomic_write",
                side_effect=OSError("injected grouped checkpoint failure"),
            ):
                with self.assertRaisesRegex(OSError, "grouped checkpoint failure"):
                    writer.append_batch(pages)
            writer.close()

            with ShardWriter(root, "day") as recovered:
                self.assertEqual(len(recovered.catalog), 4)
                for ordinal in range(4):
                    self.assertEqual(
                        recovered.read_transactions(f"5:{ordinal}"),
                        transactions(ordinal),
                    )

    def test_bounded_pipeline_writes_concurrent_pages_once(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pipeline = BoundedShardPipeline(
                root, "day", compression_workers=8, queue_pages=4
            )
            futures = [
                pipeline.submit(
                    window_id=100 + ordinal % 3,
                    ordinal=ordinal,
                    request_token=None if ordinal == 0 else f"r-{ordinal}",
                    response_token=f"r-{ordinal + 1}",
                    transactions=transactions(ordinal),
                )
                for ordinal in range(100)
            ]
            locations = [future.result(timeout=10) for future in futures]
            pipeline.drain_and_close()
            self.assertEqual(len(locations), 100)
            self.assertEqual(len({row.key for row in locations}), 100)
            reopened = ShardWriter(root, "day")
            self.assertEqual(len(reopened.catalog), 100)
            reopened.close()

    def test_replayed_identical_page_is_logically_deduplicated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            writer = ShardWriter(Path(temporary), "day")
            page = build_page(
                window_id=7,
                ordinal=0,
                request_token=None,
                response_token=None,
                transactions=transactions(0),
            )
            first = writer.append(page)
            size = writer.path.stat().st_size
            second = writer.append(page)
            self.assertEqual(first, second)
            self.assertEqual(writer.path.stat().st_size, size)
            writer.close()

    def test_conflicting_duplicate_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            writer = ShardWriter(Path(temporary), "day")
            writer.append(
                build_page(
                    window_id=8,
                    ordinal=0,
                    request_token=None,
                    response_token=None,
                    transactions=transactions(0),
                )
            )
            conflict = build_page(
                window_id=8,
                ordinal=0,
                request_token=None,
                response_token=None,
                transactions=transactions(0, 4),
            )
            with self.assertRaisesRegex(RuntimeError, "conflicting duplicate"):
                writer.append(conflict)
            writer.close()

    def test_conflicting_cursor_metadata_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            writer = ShardWriter(Path(temporary), "day")
            original = build_page(
                window_id=8,
                ordinal=0,
                request_token=None,
                response_token="next-a",
                transactions=transactions(0),
            )
            writer.append(original)
            conflict = build_page(
                window_id=8,
                ordinal=0,
                request_token=None,
                response_token="next-b",
                transactions=transactions(0),
            )
            with self.assertRaisesRegex(RuntimeError, "conflicting duplicate"):
                writer.append(conflict)
            writer.close()

    def test_restart_reconstructs_window_chain_and_payload(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            writer = ShardWriter(root, "day")
            for ordinal in range(3):
                writer.append(
                    build_page(
                        window_id=77,
                        ordinal=ordinal,
                        request_token=None if ordinal == 0 else f"token-{ordinal}",
                        response_token=(
                            f"token-{ordinal + 1}" if ordinal < 2 else None
                        ),
                        transactions=transactions(ordinal),
                        rpc_credits=50,
                    )
                )
            writer.close()
            reopened = ShardWriter(root, "day")
            headers = reopened.window_headers(77)
            self.assertEqual([row["page_ordinal"] for row in headers], [0, 1, 2])
            self.assertEqual(headers[-1]["response_token"], None)
            self.assertEqual(headers[0]["rpc_credits"], 50)
            self.assertEqual(
                reopened.read_transactions("77:1"), transactions(1)
            )
            reopened.close()

    def test_torn_tail_is_removed_without_losing_committed_records(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            writer = ShardWriter(root, "day")
            for ordinal in range(5):
                writer.append(
                    build_page(
                        window_id=9,
                        ordinal=ordinal,
                        request_token=None,
                        response_token=None,
                        transactions=transactions(ordinal),
                    )
                )
            committed_size = writer.path.stat().st_size
            writer.close()
            with writer.path.open("ab") as handle:
                handle.write(b"HSP3-torn-tail")
            self.assertGreater(writer.path.stat().st_size, committed_size)
            recovered = ShardWriter(root, "day")
            self.assertEqual(recovered.path.stat().st_size, committed_size)
            self.assertEqual(len(recovered.catalog), 5)
            recovered.close()

    def test_corruption_inside_checkpoint_boundary_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            writer = ShardWriter(root, "day")
            writer.append(
                build_page(
                    window_id=10,
                    ordinal=0,
                    request_token=None,
                    response_token=None,
                    transactions=transactions(0),
                )
            )
            writer.close()
            with writer.path.open("r+b") as handle:
                handle.seek(20)
                original = handle.read(1)
                handle.seek(20)
                handle.write(bytes([original[0] ^ 0xFF]))
            with self.assertRaisesRegex(RuntimeError, "committed shard"):
                ShardWriter(root, "day")

    def test_second_writer_for_same_shard_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            first = ShardWriter(Path(temporary), "day")
            with self.assertRaisesRegex(RuntimeError, "active writer"):
                ShardWriter(Path(temporary), "day")
            first.close()
            second = ShardWriter(Path(temporary), "day")
            second.close()

    def test_checkpoint_failure_resume_matches_uninterrupted_control(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            expected = ShardWriter(root, "control")
            for ordinal in range(3):
                expected.append(
                    build_page(
                        window_id=40,
                        ordinal=ordinal,
                        request_token=None if ordinal == 0 else f"token-{ordinal}",
                        response_token=f"token-{ordinal + 1}" if ordinal < 2 else None,
                        transactions=transactions(ordinal),
                    )
                )
            expected_rows = [expected.read_transactions(f"40:{i}") for i in range(3)]
            expected.close()

            interrupted = ShardWriter(root, "interrupted")
            interrupted.append(
                build_page(
                    window_id=40,
                    ordinal=0,
                    request_token=None,
                    response_token="token-1",
                    transactions=transactions(0),
                )
            )
            original_atomic_write = sharded_spool_v3.durable_atomic_write
            with patch.object(
                sharded_spool_v3,
                "durable_atomic_write",
                side_effect=OSError("injected checkpoint failure"),
            ):
                with self.assertRaisesRegex(OSError, "checkpoint failure"):
                    interrupted.append(
                        build_page(
                            window_id=40,
                            ordinal=1,
                            request_token="token-1",
                            response_token="token-2",
                            transactions=transactions(1),
                        )
                    )
            interrupted.close()

            with patch.object(
                sharded_spool_v3, "durable_atomic_write", original_atomic_write
            ):
                resumed = ShardWriter(root, "interrupted")
                resumed.append(
                    build_page(
                        window_id=40,
                        ordinal=2,
                        request_token="token-2",
                        response_token=None,
                        transactions=transactions(2),
                    )
                )
                resumed_rows = [resumed.read_transactions(f"40:{i}") for i in range(3)]
                resumed.close()
            self.assertEqual(resumed_rows, expected_rows)

    def test_compression_failure_records_nothing_and_retry_matches_control(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pipeline = BoundedShardPipeline(root, "day", compression_workers=1)
            with patch.object(
                sharded_spool_v3,
                "build_page",
                side_effect=RuntimeError("injected compression failure"),
            ):
                failed = pipeline.submit(
                    window_id=50,
                    ordinal=0,
                    request_token=None,
                    response_token=None,
                    transactions=transactions(0),
                )
                with self.assertRaisesRegex(RuntimeError, "compression failure"):
                    failed.result(timeout=5)
            pipeline.drain_and_close()

            retry = BoundedShardPipeline(root, "day", compression_workers=1)
            retry.submit(
                window_id=50,
                ordinal=0,
                request_token=None,
                response_token=None,
                transactions=transactions(0),
            ).result(timeout=5)
            retry.drain_and_close()
            with ShardWriter(root, "day") as completed:
                self.assertEqual(completed.read_transactions("50:0"), transactions(0))

    def test_clean_resume_reads_only_tail_record(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pipeline = BoundedShardPipeline(
                root, "day", compression_workers=2, commit_pages=4
            )
            futures = [
                pipeline.submit(
                    window_id=60,
                    ordinal=ordinal,
                    request_token=None if ordinal == 0 else f"t-{ordinal}",
                    response_token=f"t-{ordinal + 1}" if ordinal < 19 else None,
                    transactions=transactions(ordinal),
                )
                for ordinal in range(20)
            ]
            for future in futures:
                future.result(timeout=5)
            pipeline.drain_and_close()
            self.assertTrue((root / "day.clean-resume.json").is_file())
            self.assertTrue((root / "day.resume-index.json.zst").is_file())

            original = sharded_spool_v3.decode_record
            with patch.object(
                sharded_spool_v3, "decode_record", wraps=original
            ) as decoder:
                with ShardWriter(root, "day") as resumed:
                    self.assertEqual(len(resumed.catalog), 20)
                    self.assertEqual(
                        resumed.read_transactions("60:7"), transactions(7)
                    )
                # One tail validation plus the explicit page read above.
                self.assertEqual(decoder.call_count, 2)

    def test_bad_resume_index_falls_back_to_full_scan(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pipeline = BoundedShardPipeline(root, "day", compression_workers=1)
            for ordinal in range(5):
                pipeline.submit(
                    window_id=61,
                    ordinal=ordinal,
                    request_token=None if ordinal == 0 else f"t-{ordinal}",
                    response_token=f"t-{ordinal + 1}" if ordinal < 4 else None,
                    transactions=transactions(ordinal),
                ).result(timeout=5)
            pipeline.drain_and_close()
            (root / "day.resume-index.json.zst").write_bytes(b"corrupt")
            with ShardWriter(root, "day") as resumed:
                self.assertEqual(len(resumed.catalog), 5)
                self.assertEqual(resumed.read_transactions("61:4"), transactions(4))

    def test_full_verify_ignores_clean_resume_shortcut(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pipeline = BoundedShardPipeline(root, "day", compression_workers=1)
            for ordinal in range(4):
                pipeline.submit(
                    window_id=62,
                    ordinal=ordinal,
                    request_token=None,
                    response_token=None,
                    transactions=transactions(ordinal),
                ).result(timeout=5)
            pipeline.drain_and_close()
            original = sharded_spool_v3.decode_record
            with patch.object(
                sharded_spool_v3, "decode_record", wraps=original
            ) as decoder:
                with ShardWriter(root, "day", full_verify=True) as verified:
                    self.assertEqual(len(verified.catalog), 4)
                # Four records plus the terminating EOF probe.
                self.assertEqual(decoder.call_count, 5)


if __name__ == "__main__":
    unittest.main()
