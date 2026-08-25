from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backfill_daily import (
    DayWindow,
    aggregate_signature_page,
    day_window,
    descending_dates,
    graduates_for_day,
    scan_pool_activity,
)
from ml_db import connect


class DailyBackfillTests(unittest.TestCase):
    @staticmethod
    def _seed_graduate(db_path: Path, mint: str = "mint", pool: str = "pool") -> None:
        conn = connect(db_path)
        with conn:
            conn.execute(
                """
                INSERT INTO graduated_mints (
                    mint, pool, migrated_at_utc, migrated_epoch, source
                ) VALUES (?, ?, '1970-01-01T00:13:20+00:00', 800, 'test')
                """,
                (mint, pool),
            )
        conn.close()

    def test_descends_across_month_boundary(self) -> None:
        self.assertEqual(
            descending_dates(date(2026, 8, 1), 3),
            [date(2026, 8, 1), date(2026, 7, 31), date(2026, 7, 30)],
        )

    def test_toronto_day_is_half_open_and_dst_aware(self) -> None:
        summer = day_window(date(2026, 8, 24), "America/Toronto")
        self.assertEqual(summer.start_utc, "2026-08-24T04:00:00+00:00")
        self.assertEqual(summer.end_utc_exclusive, "2026-08-25T04:00:00+00:00")
        self.assertEqual(summer.end_epoch_exclusive - summer.start_epoch, 86400)

        fall_back = day_window(date(2026, 11, 1), "America/Toronto")
        self.assertEqual(fall_back.end_epoch_exclusive - fall_back.start_epoch, 90000)

    def test_signature_rows_fold_into_five_minute_buckets(self) -> None:
        rows = [
            {"signature": "a", "slot": 10, "blockTime": 1_000, "err": None},
            {"signature": "b", "slot": 11, "blockTime": 1_099, "err": {"x": 1}},
            {"signature": "c", "slot": 12, "blockTime": 1_301, "err": None},
            {"signature": "future", "slot": 13, "blockTime": 1_600, "err": None},
            {"signature": "old", "slot": 9, "blockTime": 899, "err": None},
        ]
        buckets, included, oldest, newest = aggregate_signature_page(rows, 900, 300, 1_500)
        self.assertEqual(included, 3)
        self.assertEqual((oldest, newest), (1_000, 1_301))
        self.assertEqual(buckets[900]["total"], 2)
        self.assertEqual(buckets[900]["success"], 1)
        self.assertEqual(buckets[900]["failed"], 1)
        self.assertEqual(buckets[1_200]["total"], 1)

    def test_schema_is_created_in_separate_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "universe.sqlite")
            names = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            self.assertIn("daily_backfills", names)
            self.assertIn("pool_activity_scans", names)
            self.assertIn("pool_activity_buckets", names)

    def test_resume_selects_only_incomplete_pools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "universe.sqlite"
            self._seed_graduate(db_path, "complete-mint", "complete-pool")
            self._seed_graduate(db_path, "pending-mint", "pending-pool")
            conn = connect(db_path)
            with conn:
                conn.execute(
                    """
                    INSERT INTO pool_activity_scans (
                        mint, pool, migrated_epoch, scan_upper_epoch, status
                    ) VALUES ('complete-mint', 'complete-pool', 800, 1400, 'complete')
                    """
                )
            window = DayWindow(date(1970, 1, 1), "UTC", 0, 1_000)
            rows = graduates_for_day(conn, window, None, incomplete_only=True)
            self.assertEqual([row["mint"] for row in rows], ["pending-mint"])
            conn.close()

    def test_deferred_scan_resumes_to_same_result_as_uninterrupted_scan(self) -> None:
        class FakeRpc:
            pages = {
                None: [
                    {"signature": "a", "slot": 13, "blockTime": 1_300, "err": None},
                    {"signature": "b", "slot": 12, "blockTime": 1_200, "err": None},
                ],
                "b": [
                    {"signature": "c", "slot": 11, "blockTime": 1_100, "err": None},
                    {"signature": "d", "slot": 10, "blockTime": 1_000, "err": None},
                ],
                "d": [
                    {"signature": "e", "slot": 9, "blockTime": 900, "err": None},
                    {"signature": "old", "slot": 8, "blockTime": 799, "err": None},
                ],
            }

            def __init__(self) -> None:
                self.calls = 0

            def call(self, method: str, params: list[object]) -> list[dict[str, object]]:
                self.calls += 1
                options = params[1]
                assert isinstance(options, dict)
                return self.pages[options.get("before")]

        with tempfile.TemporaryDirectory() as tmp:
            interrupted_db = Path(tmp) / "interrupted.sqlite"
            uninterrupted_db = Path(tmp) / "uninterrupted.sqlite"
            self._seed_graduate(interrupted_db)
            self._seed_graduate(uninterrupted_db)

            first_rpc = FakeRpc()
            first = scan_pool_activity(
                interrupted_db, first_rpc, "mint", "pool", 800, 1_400, 300, 2, 1
            )
            self.assertEqual(first["status"], "deferred_active")
            self.assertEqual(first_rpc.calls, 1)

            skipped_rpc = FakeRpc()
            skipped = scan_pool_activity(
                interrupted_db, skipped_rpc, "mint", "pool", 800, 1_999, 300, 2, 1
            )
            self.assertEqual(skipped["status"], "deferred_active")
            self.assertEqual(skipped_rpc.calls, 0)

            resumed = scan_pool_activity(
                interrupted_db, FakeRpc(), "mint", "pool", 800, 1_999, 300, 2, None, True
            )
            uninterrupted = scan_pool_activity(
                uninterrupted_db, FakeRpc(), "mint", "pool", 800, 1_400, 300, 2, None
            )
            self.assertEqual(resumed["status"], "complete")
            self.assertEqual(uninterrupted["status"], "complete")

            def snapshot(path: Path) -> tuple[list[tuple[object, ...]], tuple[object, ...]]:
                conn = connect(path)
                buckets = [
                    tuple(row)
                    for row in conn.execute(
                        """
                        SELECT bucket_start_epoch, transaction_count, successful_count,
                               failed_count, min_slot, max_slot
                        FROM pool_activity_buckets ORDER BY bucket_start_epoch
                        """
                    )
                ]
                state = tuple(
                    conn.execute(
                        """
                        SELECT before_signature, oldest_block_time, newest_block_time,
                               pages, signatures_seen, status, scan_upper_epoch
                        FROM pool_activity_scans WHERE mint='mint'
                        """
                    ).fetchone()
                )
                conn.close()
                return buckets, state

            self.assertEqual(snapshot(interrupted_db), snapshot(uninterrupted_db))


if __name__ == "__main__":
    unittest.main()
