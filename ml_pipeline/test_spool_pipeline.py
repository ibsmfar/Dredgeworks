from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from decode_enrichment_windows import CreditBudget
from import_enrichment_spool import ImportWindow, import_window
from ml_db import connect
from spool_enrichment_pages import (
    Window,
    decode_page_bytes,
    encode_page,
    existing_spool_prefix,
    fetch_window,
)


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
            "message": {
                "accountKeys": [
                    {"pubkey": TRADER, "signer": True},
                    {"pubkey": POOL, "signer": False},
                ]
            },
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


class FakeRpc:
    def __init__(self, budget: CreditBudget, responses: list[dict]) -> None:
        self.budget = budget
        self.responses = responses
        self.calls = 0

    def call(self, method: str, params: list) -> dict:
        self.budget.charge_attempt()
        self.calls += 1
        return self.responses.pop(0)


class SpoolPipelineTests(unittest.TestCase):
    def test_zstd_codec_is_safe_across_fetch_workers(self) -> None:
        payload = [transaction("sig-threaded", 1_100)]
        with ThreadPoolExecutor(max_workers=96) as executor:
            pages = list(executor.map(lambda _: encode_page(payload), range(1_000)))
        self.assertTrue(all(decode_page_bytes(page, "zstd-json-v1")["transactions"] == payload for page in pages))

    def seed(self, path: Path) -> int:
        conn = connect(path)
        conn.execute(
            """
            INSERT INTO graduated_mints(
                mint,pool,quote_mint,migrated_at_utc,migrated_epoch,source
            ) VALUES(?,?,?,?,?,?)
            """,
            (MINT, POOL, WSOL, "1970-01-01T00:16:40Z", 1_000, "test"),
        )
        cursor = conn.execute(
            """
            INSERT INTO enrichment_windows(
                policy_version,mint,pool,trigger_epoch,start_epoch,
                end_epoch_exclusive,decision_eligible_epoch,selection_reason,
                estimated_transactions,max_transactions,priority
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """,
            ("spool-test", MINT, POOL, 1_000, 1_000, 2_000, 1_000, "test", 2, 1, 1),
        )
        conn.commit()
        window_id = int(cursor.lastrowid)
        conn.close()
        return window_id

    def test_raw_pages_are_resumable_and_import_exactly_once(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            db = root / "ml.sqlite"
            directory = root / "spool" / "spool-test" / "1"
            window_id = self.seed(db)
            directory = root / "spool" / "spool-test" / str(window_id)
            window = Window(window_id, MINT, POOL, 1_000, 2_000, 0, 0, None)
            budget = CreditBudget(1_000)
            rpc = FakeRpc(
                budget,
                [
                    {"data": [transaction("sig-1", 1_100)], "paginationToken": "next"},
                    {"data": [transaction("sig-2", 1_101)], "paginationToken": None},
                ],
            )
            result = fetch_window(window, directory, rpc, budget)  # type: ignore[arg-type]
            self.assertEqual(result["status"], "spooled")
            self.assertEqual(rpc.calls, 2)
            self.assertEqual(existing_spool_prefix(directory, window), (2, 2, None, True))

            no_call_rpc = FakeRpc(budget, [])
            resumed = fetch_window(window, directory, no_call_rpc, budget)  # type: ignore[arg-type]
            self.assertEqual(resumed["status"], "spooled")
            self.assertEqual(no_call_rpc.calls, 0)

            imported = import_window(
                db,
                root / "spool",
                "spool-test",
                ImportWindow(window_id, MINT, POOL, WSOL, 1_000, 2_000, 0, 0, None),
            )
            self.assertEqual(imported["status"], "complete")
            conn = connect(db)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM exact_transactions").fetchone()[0], 2)
            self.assertEqual(
                tuple(
                    conn.execute(
                        "SELECT status,pages,transactions_fetched FROM enrichment_window_scans"
                    ).fetchone()
                ),
                ("complete", 2, 2),
            )
            conn.close()

    def test_checksum_corruption_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            db = root / "ml.sqlite"
            window_id = self.seed(db)
            directory = root / "spool" / "spool-test" / str(window_id)
            window = Window(window_id, MINT, POOL, 1_000, 2_000, 0, 0, None)
            budget = CreditBudget(100)
            rpc = FakeRpc(
                budget,
                [{"data": [transaction("sig-1", 1_100)], "paginationToken": None}],
            )
            fetch_window(window, directory, rpc, budget)  # type: ignore[arg-type]
            page = directory / "00000000.json.zst"
            page.write_bytes(page.read_bytes() + b"corrupt")
            with self.assertRaises(RuntimeError):
                existing_spool_prefix(directory, window)


if __name__ == "__main__":
    unittest.main()
