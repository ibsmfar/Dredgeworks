#!/usr/bin/env python3
"""Invariants for the versioned trajectory-model contract."""

from __future__ import annotations

import unittest

from model_contract import (
    FEATURE_TEMPLATES,
    assert_features_trainable,
    contract_dict,
    contract_fingerprint,
    expanded_feature_names,
    recency_weight,
    validate_contract,
)


class ModelContractTests(unittest.TestCase):
    def test_contract_is_valid_and_deterministic(self) -> None:
        value = contract_dict()
        validate_contract(value)
        self.assertEqual(contract_fingerprint(value), contract_fingerprint(contract_dict()))

    def test_expanded_feature_names_are_unique_and_causal_by_contract(self) -> None:
        names = expanded_feature_names()
        self.assertEqual(len(names), len(set(names)))
        self.assertFalse(any("future" in name.lower() for name in names))

    def test_remaining_bundle_supply_is_not_approved(self) -> None:
        feature = next(
            item for item in FEATURE_TEMPLATES
            if item.name == "bundle_known_owner_remaining_supply_pct"
        )
        self.assertEqual(feature.availability, "deferred_unproven")
        self.assertEqual(feature.historical_source, "wallet_centric_bundle_history")

    def test_initial_bundle_requires_explicit_backfill(self) -> None:
        feature = next(
            item for item in FEATURE_TEMPLATES
            if item.name == "initial_bundled_supply_pct"
        )
        self.assertEqual(feature.availability, "requires_backfill")
        self.assertEqual(feature.historical_source, "bundle_fingerprint_job")

    def test_regime_features_are_experimental(self) -> None:
        regime = [item for item in FEATURE_TEMPLATES if item.family.startswith("regime")]
        self.assertTrue(regime)
        self.assertTrue(all(item.experimental for item in regime))

    def test_recency_weight_is_explicit_and_bounded(self) -> None:
        self.assertEqual(recency_weight(45, None), 1.0)
        self.assertAlmostEqual(recency_weight(60, 60), 0.5)
        self.assertAlmostEqual(recency_weight(30, 60), 0.5 ** 0.5)
        with self.assertRaises(ValueError):
            recency_weight(-1, 60)
        with self.assertRaises(ValueError):
            recency_weight(1, 0)

    def test_unavailable_or_undeclared_features_cannot_enter_training(self) -> None:
        assert_features_trainable(["log_market_cap_usd", "return_15s"])
        with self.assertRaises(ValueError):
            assert_features_trainable(["bundle_known_owner_remaining_supply_pct"])
        with self.assertRaises(ValueError):
            assert_features_trainable(["final_lifetime_high"])


if __name__ == "__main__":
    unittest.main()
