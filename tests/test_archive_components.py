"""Offline reader contracts using disposable synthetic shards and legacy pages."""

from dataclasses import asdict
from datetime import date
import hashlib
import importlib
import json
from pathlib import Path
import pickle
import subprocess
import sys
import tempfile
import unittest
import zlib

from core.readers import (
    day_reader,
    hsp3,
    manifests,
    retained,
    source,
    spool_pages,
    transactions,
)
from sharded_spool_v3 import build_page, record_bytes

ROOT = Path(__file__).resolve().parents[1]
DAY = date(2026, 8, 3)


def tx(signature, slot=1, index=0, epoch=101):
    return dict(
        blockTime=epoch,
        slot=slot,
        transactionIndex=index,
        transaction={"signatures": [signature]},
    )


def write_archive(root, pages, *, legacy=False):
    """Write a self-contained fixture; no repository data or archive is opened."""
    folder = manifests.archive_directory(root, "fixture", DAY)
    folder.mkdir(parents=True)
    shard = folder / "day.hsp3"
    records = [record_bytes(build_page(**page)) for page in pages]
    shard.write_bytes(b"".join(records))
    checkpoint = folder / "checkpoint.json"
    checkpoint.write_text("{}")

    def entry(path):
        raw = path.read_bytes()
        return dict(
            file=path.name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest()
        )

    manifest = dict(
        version=manifests.ARCHIVE_MANIFEST_VERSION,
        status="complete",
        policy_version="fixture",
        date=DAY.isoformat(),
        shard=entry(shard),
        checkpoint=entry(checkpoint),
        records=len(records),
        pages=len(records),
        windows=len({p["window_id"] for p in pages}),
        transactions=sum(len(p["transactions"]) for p in pages),
    )
    if legacy:
        # A legacy-only day can use the same reader entry point without a shard.
        raise AssertionError("use write_legacy for legacy fixtures")
    (folder / "archive.manifest.json").write_text(json.dumps(manifest))
    return shard, records


def write_legacy(root, *, codec="zstd-json-v1"):
    rows = [tx("legacy")]
    directory = spool_pages.window_dir(root / "spool", "fixture", 7)
    directory.mkdir(parents=True)
    raw = json.dumps(
        dict(version=spool_pages.SPOOL_VERSION, transactions=rows)
    ).encode()
    if codec == "zstd-json-v1":
        import zstandard

        compressed = zstandard.ZstdCompressor().compress(raw)
    else:
        compressed = zlib.compress(raw)
    data, meta_path = spool_pages.page_paths(directory, 0)
    data.write_bytes(compressed)
    meta = spool_pages.PageMeta(
        7,
        0,
        None,
        None,
        1,
        101,
        101,
        50,
        len(compressed),
        hashlib.sha256(compressed).hexdigest(),
        data.name,
        codec,
    )
    meta_path.write_text(json.dumps(asdict(meta)))
    snapshot = root / "completion.json"
    snapshot.write_text(
        json.dumps(
            dict(
                version=manifests.SNAPSHOT_VERSION,
                status="complete",
                policy_version="fixture",
                date=DAY.isoformat(),
                legacy_spool_root=str(root / "spool"),
                expected_windows=1,
                completed_windows=1,
                window_records=[dict(window_id=7, pages=1, transactions=1)],
            )
        )
    )
    return snapshot, data, meta


class ArchiveComponentTests(unittest.TestCase):
    def test_archive_imports_without_pipeline_or_strategy_packages(self):
        script = f"""import sys
sys.path.insert(0, {str(ROOT)!r})
from core.readers import source, retained, transactions
assert not any(n.startswith(('ml_pipeline', 'alpha', 'rl_trader', 'zeta', 'torch', 'numpy')) or n in ('backfill_daily','spool_enrichment_pages','sharded_spool_v3','decode_enrichment_windows','archive_day_shard','legacy_completion_snapshot') for n in sys.modules)
"""
        subprocess.run([sys.executable, "-I", "-c", script], check=True, cwd="/tmp")

    def test_compatibility_identity_and_legacy_pickle_names(self):
        old = importlib.import_module("archive_training_source")
        self.assertIs(old, source)
        self.assertIs(importlib.import_module("day_archive_reader"), day_reader)
        self.assertIs(
            importlib.import_module("spool_enrichment_pages").PageMeta,
            spool_pages.PageMeta,
        )
        self.assertIs(
            importlib.import_module(
                "rl_trader.historical_materialize"
            ).RawTransactionReader,
            retained.RawTransactionReader,
        )
        legacy = b"cspool_enrichment_pages\nPageMeta\n."
        self.assertIs(pickle.loads(legacy), spool_pages.PageMeta)

    def test_legacy_cli_help_works_without_root_pythonpath(self):
        for name in ("archive_training_source", "day_archive_reader"):
            output = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(ROOT / "tools/acquisition" / (name + ".py")),
                    "--help",
                ],
                cwd="/tmp",
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("--archive-root", output.stdout)

    def test_legacy_codecs_and_checksum_rejection(self):
        for codec in ("zlib-json-v1", "zstd-json-v1"):
            with self.subTest(codec=codec), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                snapshot, data, meta = write_legacy(root, codec=codec)
                pages = list(
                    source.iter_day_pages(
                        archive_root=root,
                        policy="fixture",
                        process_date=DAY,
                        legacy_snapshot=snapshot,
                    )
                )
                self.assertEqual(pages[0].transactions, [tx("legacy")])
                bad = bytearray(data.read_bytes())
                bad[-1] ^= 1
                data.write_bytes(bad)
                with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
                    list(
                        source.iter_day_pages(
                            archive_root=root,
                            policy="fixture",
                            process_date=DAY,
                            legacy_snapshot=snapshot,
                        )
                    )

    def test_shard_reader_window_bounds_and_ordering(self):
        a, b, c = tx("a", 1, 1), tx("b", 1, 0), tx("c", 2, 0, 102)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            pages = [
                dict(
                    window_id=7,
                    ordinal=0,
                    request_token=None,
                    response_token="next",
                    transactions=[a, b],
                ),
                dict(
                    window_id=7,
                    ordinal=1,
                    request_token="next",
                    response_token=None,
                    transactions=[c],
                ),
            ]
            shard, records = write_archive(root, pages)
            whole = list(
                source.iter_day_pages(
                    archive_root=root, policy="fixture", process_date=DAY
                )
            )
            windows = [dict(id=7, start_epoch=100, end_epoch_exclusive=200)]
            locations = {7: [(0, shard, 0), (1, shard, len(records[0]))]}
            got = list(transactions.iter_window_pages(windows, locations, 100))
            self.assertEqual(got, [p.transactions for p in whole])
            self.assertEqual(list(transactions.ordered_transactions(got)), [b, a, c])
            with self.assertRaisesRegex(ValueError, "Coverage gap"):
                list(transactions.iter_window_pages(windows, locations, 99))
            with self.assertRaisesRegex(ValueError, "outside request bounds"):
                list(
                    transactions.iter_window_pages(
                        [dict(id=7, start_epoch=101, end_epoch_exclusive=102)],
                        locations,
                        101,
                    )
                )

    def test_transaction_order_rejection_and_buffer_bound(self):
        a = tx("a")
        with self.assertRaisesRegex(ValueError, "Conflicting duplicate"):
            list(transactions.ordered_transactions([[a, dict(a, blockTime=102)]]))
        with self.assertRaisesRegex(ValueError, "Unresolved transaction order"):
            list(transactions.ordered_transactions([[a, tx("b")]]))
        with self.assertRaisesRegex(MemoryError, "buffer cap"):
            list(
                transactions.ordered_transactions(
                    [[a, tx("b", index=1)]], max_slot_transactions=1
                )
            )

    def test_retained_loader_codec_and_cache_identity(self):
        self.assertEqual(
            retained.RawTransactionReader().read(
                "zlib-json-v1", zlib.compress(json.dumps(tx("x")).encode()), "x"
            ),
            tx("x"),
        )
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _, data, meta = write_legacy(root)
            ref = dict(
                policy="fixture",
                window_id=7,
                page_ordinal=0,
                data_file=data.name,
                sha256=meta.sha256,
                transaction_offset=0,
            )
            reader = retained.RawTransactionReader((root / "spool",))
            self.assertEqual(
                reader.read("spool-page-ref-v1", json.dumps(ref).encode(), "legacy"),
                tx("legacy"),
            )
            with self.assertRaisesRegex(ValueError, "signature mismatch"):
                reader.read("spool-page-ref-v1", json.dumps(ref).encode(), "wrong")
            with self.assertRaisesRegex(ValueError, "offset outside"):
                reader.read(
                    "spool-page-ref-v1",
                    json.dumps(dict(ref, transaction_offset=1)).encode(),
                    "legacy",
                )
            with self.assertRaisesRegex(ValueError, "invalid spool reference filename"):
                reader.read(
                    "spool-page-ref-v1",
                    json.dumps(dict(ref, data_file="../outside")).encode(),
                    "legacy",
                )


if __name__ == "__main__":
    unittest.main()
