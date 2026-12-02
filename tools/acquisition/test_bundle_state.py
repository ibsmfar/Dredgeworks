#!/usr/bin/env python3

import math
import unittest

from bundle_state import (
    BundleBalanceEvent,
    BundleCoverage,
    BundleTransferEvent,
    CausalBundleTracker,
    InitialBundleAccount,
)


class BundleStateTests(unittest.TestCase):
    def tracker(self, *, complete_through: int = 300) -> CausalBundleTracker:
        return CausalBundleTracker(
            total_supply=1_000.0,
            initial_accounts=(
                InitialBundleAccount("owner-a", "account-a", 300.0),
                InitialBundleAccount("owner-b", "account-b", 100.0),
            ),
            balance_events=(
                BundleBalanceEvent(110, 10, 1, "sig-1", "owner-a", "account-a", 250.0),
                BundleBalanceEvent(120, 11, 0, "sig-2", "owner-a", "account-c", 25.0),
                BundleBalanceEvent(210, 12, 0, "sig-3", "owner-a", "account-a", 50.0),
            ),
            transfer_events=(
                BundleTransferEvent(115, 10, 2, "transfer-1", "owner-a", "outside", 25.0),
                BundleTransferEvent(205, 11, 3, "transfer-2", "owner-b", "owner-a", 10.0),
            ),
            coverage=BundleCoverage(complete_through_epoch=complete_through),
        )

    def test_snapshot_uses_only_events_at_or_before_t(self) -> None:
        early = self.tracker().snapshot(150)
        late = self.tracker().snapshot(250)
        self.assertAlmostEqual(early.known_owner_remaining_tokens or 0, 375.0)
        self.assertAlmostEqual(late.known_owner_remaining_tokens or 0, 175.0)
        self.assertAlmostEqual(early.unattributed_outflow_tokens or 0, 25.0)

    def test_future_mutation_cannot_change_earlier_snapshot(self) -> None:
        tracker = self.tracker()
        before = tracker.snapshot(150)
        after = tracker.snapshot(250)
        self.assertNotEqual(before.known_owner_remaining_tokens, after.known_owner_remaining_tokens)
        self.assertEqual(before, tracker.snapshot(150))

    def test_incomplete_coverage_is_missing_not_zero(self) -> None:
        snapshot = self.tracker(complete_through=140).snapshot(150)
        self.assertFalse(snapshot.available)
        self.assertIsNone(snapshot.known_owner_remaining_supply_pct)
        values = snapshot.feature_values()
        self.assertEqual(values["bundle_state_available"], 0.0)
        self.assertTrue(math.isnan(values["bundle_known_owner_remaining_supply_pct"]))

    def test_known_owner_account_discovery_is_included(self) -> None:
        snapshot = self.tracker().snapshot(150)
        self.assertEqual(snapshot.tracked_account_count, 3)

    def test_transfer_between_known_owners_is_not_unattributed(self) -> None:
        snapshot = self.tracker().snapshot(250)
        self.assertAlmostEqual(snapshot.unattributed_outflow_tokens or 0, 25.0)

    def test_future_event_does_not_create_negative_recency(self) -> None:
        snapshot = self.tracker().snapshot(105)
        self.assertIsNone(snapshot.seconds_since_last_bundle_event)


if __name__ == "__main__":
    unittest.main()
