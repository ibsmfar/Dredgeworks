import sqlite3
import tempfile
import unittest
import zlib
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

from core.ingestion.capture import normalize_once
from core.ingestion.schema import connect


class CaptureTests(unittest.TestCase):
    def test_retry_after_decoder_failure_processes_each_pool_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "capture.sqlite"
            with closing(connect(path)) as conn, conn:
                conn.execute(
                    "CREATE TABLE live_transaction_pool_matches(signature,mint,pool)"
                )
                for mint in ("a", "b"):
                    conn.execute(
                        "INSERT INTO graduated_mints(mint,pool,quote_mint,migrated_at_utc,"
                        "migrated_epoch,source) VALUES(?,?, 'SOL','1970-01-01',0,'test')",
                        (mint, mint + "-pool"),
                    )
                    conn.execute(
                        "INSERT INTO live_transaction_pool_matches VALUES('sig',?,?)",
                        (mint, mint + "-pool"),
                    )
                blob = zlib.compress(b"{}")
                conn.execute(
                    "INSERT INTO exact_transactions(signature,mint,pool,block_time,slot,"
                    "succeeded,raw_codec,raw_bytes,compressed_bytes,raw_blob) "
                    "VALUES('sig','a','a-pool',1,1,1,'zlib-json-v1',2,?,?)",
                    (len(blob), blob),
                )
            decoder = Mock(side_effect=[(None, "skip"), ValueError("decode failed")])
            with self.assertRaisesRegex(ValueError, "decode failed"):
                normalize_once(path, 2, decoder_version="v1", decode_swap=decoder)
            decoder = Mock(return_value=(None, "skip"))
            for expected in (1, 1, 0):
                self.assertEqual(
                    normalize_once(path, 1, decoder_version="v1", decode_swap=decoder),
                    expected,
                )
            self.assertEqual(
                [call.args for call in decoder.call_args_list],
                [({}, "a", "a-pool", "SOL"), ({}, "b", "b-pool", "SOL")],
            )
            with closing(sqlite3.connect(path)) as conn:
                self.assertEqual(
                    conn.execute(
                        "SELECT COUNT(*) FROM exact_transaction_decode_audits"
                    ).fetchone()[0],
                    2,
                )
