from __future__ import annotations

from pathlib import Path as _Path
import sys as _sys
_repo = _Path(__file__).resolve().parents[2]
_sys.path.append(str(_repo / "past_experiments/forecasting"))

import argparse
import hashlib
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

import archive_day_shard
from ml_db import connect
from materialize_archive_trajectory import decode_archive, load_windows
from sharded_spool_v3 import BoundedShardPipeline
from spool_enrichment_pages import PageMeta, atomic_write, encode_page, page_paths, window_dir
from stage_archived_training_day import materialize


MINT = "Mint111111111111111111111111111111111111111"
POOL = "Pool111111111111111111111111111111111111111"
TRADER = "Trader1111111111111111111111111111111111111"
WSOL = "So11111111111111111111111111111111111111112"


def balance(index: int, mint: str, owner: str, value: str) -> dict:
    return {
        "accountIndex": index,
        "mint": mint,
        "owner": owner,
        "uiTokenAmount": {"uiAmountString": value},
    }


def transaction(signature: str, timestamp: int) -> dict:
    return {
        "blockTime": timestamp,
        "slot": timestamp,
        "transactionIndex": 0,
        "transaction": {
            "signatures": [signature],
            "message": {"accountKeys": [
                {"pubkey": TRADER, "signer": True},
                {"pubkey": POOL, "signer": False},
            ]},
        },
        "meta": {
            "err": None,
            "preTokenBalances": [
                balance(1, MINT, POOL, "1000"),
                balance(2, MINT, TRADER, "0"),
                balance(1, WSOL, POOL, "10"),
                balance(3, WSOL, TRADER, "5"),
            ],
            "postTokenBalances": [
                balance(1, MINT, POOL, "900"),
                balance(2, MINT, TRADER, "100"),
                balance(1, WSOL, POOL, "11"),
                balance(3, WSOL, TRADER, "4"),
            ],
        },
    }


class ArchiveTrainingSourceTests(unittest.TestCase):
    def test_complete_legacy_day_stages_once_with_audits(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            universe = root / "universe.sqlite"
            spool = root / "spool"
            output = root / "day.sqlite"
            value = date(2026, 8, 3)
            epoch = int(datetime(2026, 8, 3, 12, tzinfo=timezone.utc).timestamp())
            conn = connect(universe)
            conn.execute(
                """
                INSERT INTO graduated_mints(
                    mint,pool,quote_mint,migrated_at_utc,migrated_epoch,source
                ) VALUES(?,?,?,?,?,?)
                """,
                (MINT, POOL, WSOL, "2026-08-03T12:00:00Z", epoch, "test"),
            )
            cursor = conn.execute(
                """
                INSERT INTO enrichment_windows(
                    policy_version,mint,pool,trigger_epoch,start_epoch,
                    end_epoch_exclusive,decision_eligible_epoch,selection_reason,
                    estimated_transactions,max_transactions,priority
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    "policy", MINT, POOL, epoch, epoch, epoch + 600, epoch,
                    "test", 1, 1, 1,
                ),
            )
            window_id = int(cursor.lastrowid)
            conn.commit()
            conn.close()
            rows = [transaction("signature-1", epoch + 10)]
            encoded = encode_page(rows)
            directory = window_dir(spool, "policy", window_id)
            data_path, meta_path = page_paths(directory, 0)
            directory.mkdir(parents=True)
            atomic_write(data_path, encoded)
            meta = PageMeta(
                window_id=window_id,
                page_ordinal=0,
                request_token=None,
                response_token=None,
                transactions_received=1,
                first_block_time=epoch + 10,
                last_block_time=epoch + 10,
                rpc_credits=50,
                compressed_bytes=len(encoded),
                sha256=hashlib.sha256(encoded).hexdigest(),
                data_file=data_path.name,
                compression_codec="zstd-json-v1",
            )
            atomic_write(
                meta_path,
                (json.dumps(meta.__dict__, sort_keys=True) + "\n").encode(),
            )
            snapshot = root / "legacy.json"
            snapshot.write_text(json.dumps({
                "version": "legacy-page-spool-completion-v1",
                "status": "complete",
                "date": value.isoformat(),
                "policy_version": "policy",
                "legacy_spool_root": str(spool),
                "expected_windows": 1,
                "completed_windows": 1,
                "window_records": [
                    {"window_id": window_id, "pages": 1, "transactions": 1}
                ],
            }))
            args = argparse.Namespace(
                universe_db=universe,
                archive_root=root / "no-archive",
                policy_version="policy",
                date=value,
                legacy_snapshot=snapshot,
                output_db=output,
                timezone="America/Toronto",
                replace=False,
            )
            summary = materialize(args, output)
            self.assertEqual(summary["windows"], 1)
            self.assertEqual(summary["transaction_memberships"], 1)
            self.assertEqual(summary["decoded_swaps_with_overlap"], 1)
            conn = connect(output)
            self.assertEqual(
                conn.execute("SELECT status FROM enrichment_window_scans").fetchone()[0],
                "complete",
            )
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM exact_swaps").fetchone()[0], 1)
            legacy_swap = tuple(conn.execute(
                "SELECT signature,mint,pool,block_time,slot,side,token_amount,"
                "quote_mint,quote_amount,execution_price_quote,pool_price_quote,trader "
                "FROM exact_swaps"
            ).fetchone())
            conn.close()

            reference = root / "sol-usd.json"
            reference.write_text(json.dumps({
                "granularity_seconds": 60,
                "candles": [
                    {"start_epoch": value, "close_usd": 100.0}
                    for value in range(epoch - 600, epoch + 1200, 60)
                ],
            }))
            direct_args = argparse.Namespace(
                universe_db=universe,
                archive_root=root / "no-archive",
                policy_version="policy",
                date=value,
                legacy_snapshot=snapshot,
                timezone="America/Toronto",
                sol_usd=reference,
            )
            direct_windows = load_windows(
                universe, "policy", value, "America/Toronto"
            )
            direct_events, direct_quality = decode_archive(
                args=direct_args, windows=direct_windows
            )
            self.assertEqual(direct_quality["transaction_memberships"], 1)
            self.assertEqual(direct_quality["unique_decoded_swaps"], 1)
            self.assertEqual(len(direct_events[MINT]), 1)
            self.assertAlmostEqual(
                direct_events[MINT][0].price_quote,
                float(legacy_swap[10] or legacy_swap[9]) * 100.0,
            )
            self.assertAlmostEqual(
                direct_events[MINT][0].quote_amount,
                float(legacy_swap[8]) * 100.0,
            )

            scratch = root / "scratch"
            source_dir = scratch / "policy"
            source_dir.mkdir(parents=True)
            pipeline = BoundedShardPipeline(
                source_dir, value.isoformat(), compression_workers=1
            )
            pipeline.submit(
                window_id=window_id,
                ordinal=0,
                request_token=None,
                response_token=None,
                transactions=rows,
            ).result(timeout=5)
            pipeline.drain_and_close()
            archive = root / "archive"
            archive.mkdir()
            (archive / ".ml_archive_root.json").write_text("{}\n")
            archive_args = argparse.Namespace(
                ml_db=universe,
                scratch_dir=scratch,
                archive_root=archive,
                policy_version="policy",
                date=value,
                timezone="America/Toronto",
                delete_source=False,
                verify_existing=False,
                legacy_completion=None,
            )
            summary = {
                "windows": 1,
                "pages": 1,
                "transactions": 1,
                "records": 1,
            }
            shard = source_dir / f"{value.isoformat()}.hsp3"
            checkpoint = source_dir / f"{value.isoformat()}.checkpoint.json"
            with (
                patch.object(archive_day_shard, "parse_args", return_value=archive_args),
                patch.object(
                    archive_day_shard,
                    "verify_local",
                    return_value=(summary, shard, checkpoint, None),
                ),
            ):
                self.assertEqual(archive_day_shard.main(), 0)
            sharded_output = root / "sharded.sqlite"
            sharded_args = argparse.Namespace(**{
                **vars(args),
                "archive_root": archive,
                "legacy_snapshot": None,
                "output_db": sharded_output,
            })
            sharded_summary = materialize(sharded_args, sharded_output)
            self.assertEqual(sharded_summary["decoded_swaps_with_overlap"], 1)
            conn = connect(sharded_output)
            sharded_swap = tuple(conn.execute(
                "SELECT signature,mint,pool,block_time,slot,side,token_amount,"
                "quote_mint,quote_amount,execution_price_quote,pool_price_quote,trader "
                "FROM exact_swaps"
            ).fetchone())
            conn.close()
            self.assertEqual(sharded_swap, legacy_swap)


if __name__ == "__main__":
    unittest.main()
