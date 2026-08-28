from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from decode_enrichment_windows import CreditBudget
from sharded_spool_v3 import BoundedShardPipeline, ShardWriter, build_page
from spool_enrichment_pages import Window
from spool_enrichment_sharded import (
    existing_shard_prefix,
    fetch_window,
    verify_completed_shard,
)


def transaction(signature: str, timestamp: int, slot: int, index: int) -> dict:
    return {
        "blockTime": timestamp,
        "slot": slot,
        "transactionIndex": index,
        "transaction": {"signatures": [signature]},
        "meta": {"err": None},
    }


class FakeRpc:
    def __init__(self, budget: CreditBudget, pages: list[dict]) -> None:
        self.budget = budget
        self.pages = list(pages)

    def call(self, _method, _params):
        self.budget.charge_attempt()
        if not self.pages:
            raise AssertionError("unexpected extra RPC page")
        return self.pages.pop(0)


class ShardedFetcherTests(unittest.TestCase):
    def test_fetch_restart_is_complete_and_uses_no_network(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            window = Window(12, "mint", "pool", 100, 200, 0, 0, None)
            budget = CreditBudget(None)
            rpc = FakeRpc(
                budget,
                [
                    {
                        "data": [transaction("a", 110, 1, 0)],
                        "paginationToken": "next",
                    },
                    {
                        "data": [transaction("b", 120, 2, 0)],
                        "paginationToken": None,
                    },
                ],
            )
            pipeline = BoundedShardPipeline(root, "day", compression_workers=2)
            result = fetch_window(window, pipeline, rpc, budget, threading.Event())
            pipeline.drain_and_close()
            self.assertEqual(result["status"], "spooled")
            self.assertEqual(result["transactions"], 2)
            self.assertEqual(budget.spent, 100)

            reopened = BoundedShardPipeline(root, "day", compression_workers=2)
            no_network = FakeRpc(CreditBudget(None), [])
            resumed = fetch_window(
                window, reopened, no_network, no_network.budget, threading.Event()
            )
            reopened.drain_and_close()
            self.assertEqual(resumed["status"], "spooled")
            self.assertTrue(resumed["resumed"])
            self.assertEqual(resumed["transactions"], 2)
            verified = verify_completed_shard(root, "day", [window])
            self.assertEqual(verified["verified_pages"], 2)
            self.assertEqual(verified["verified_transactions"], 2)

    def test_cursor_gap_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            writer = ShardWriter(Path(temporary), "day")
            writer.append(
                build_page(
                    window_id=13,
                    ordinal=1,
                    request_token=None,
                    response_token=None,
                    transactions=[transaction("a", 110, 1, 0)],
                )
            )
            window = Window(13, "mint", "pool", 100, 200, 0, 0, None)
            with self.assertRaisesRegex(RuntimeError, "ordinal gap"):
                existing_shard_prefix(writer, window)
            writer.close()


if __name__ == "__main__":
    unittest.main()
