#!/usr/bin/env python3
"""Frozen feature and date policy for the pre-walk-forward review benchmark."""

from __future__ import annotations

from collections.abc import Sequence


POLICY_VERSION = "pre_walk_forward_review_v1"
ALL_DATES = tuple(f"2026-08-{day:02d}" for day in range(4, 24))
TRAIN_DATES = tuple(f"2026-08-{day:02d}" for day in range(4, 14))
VALIDATION_DATES = ("2026-08-14", "2026-08-15", "2026-08-16")
TEST_DATES = ("2026-08-17", "2026-08-18")
UNTOUCHED_HOLDOUT_DATES = tuple(f"2026-08-{day:02d}" for day in range(19, 24))

# These exclusions implement the user-reviewed v1 contract. The source shards
# remain immutable; only the review training view removes these columns.
EXCLUDED_EXACT = frozenset({
    "log_liquidity",
    "initial_largest_cluster_pct",
    # This field is 1.0 for every historically populated row and therefore
    # carries no information in the current dataset.
    "bundle_fingerprint_confidence",
    "bundle_state_available",
    "bundle_known_owner_remaining_supply_pct",
    "bundle_known_owner_retention_pct",
    "bundle_unattributed_outflow_supply_pct",
    "bundle_tracked_owner_count",
    "bundle_tracked_account_count",
    "bundle_seconds_since_last_event",
})
EXCLUDED_PREFIXES = (
    "net_flow_over_liquidity_",
    "turnover_over_liquidity_",
    "graduate_aggregate_buy_quote_",
    "active_graduate_count_",
    "top5_activity_concentration_",
    "cross_section_positive_share_",
    "cross_section_return_p50_",
    "cross_section_return_p90_",
    "sol_return_",
    "sol_realized_volatility_",
    "btc_return_",
    "btc_realized_volatility_",
    "graduation_count_",
)

# Keep time-of-day as an explicitly experimental candidate. It must later earn
# inclusion through a chronological with/without ablation.
EXPERIMENTAL_INCLUDED = frozenset({"hour_sin", "hour_cos"})

SELECTED_TARGETS = tuple(
    name
    for horizon in (30, 60, 120, 300)
    for name in (
        f"terminal_return_{horizon}s",
        f"mfe_p50_{horizon}s",
        f"mae_m20_{horizon}s",
    )
)


def approved_features(declared: Sequence[str]) -> tuple[str, ...]:
    selected = tuple(
        name for name in declared
        if name not in EXCLUDED_EXACT
        and not any(name.startswith(prefix) for prefix in EXCLUDED_PREFIXES)
    )
    if not selected:
        raise ValueError("feature policy selected no columns")
    missing_time = EXPERIMENTAL_INCLUDED - set(selected)
    if missing_time:
        raise ValueError(f"expected time candidates are absent: {sorted(missing_time)}")
    return selected


def excluded_features(declared: Sequence[str]) -> tuple[str, ...]:
    selected = set(approved_features(declared))
    return tuple(name for name in declared if name not in selected)


def validate_date_partition() -> None:
    partitions = (TRAIN_DATES, VALIDATION_DATES, TEST_DATES, UNTOUCHED_HOLDOUT_DATES)
    flattened = tuple(day for values in partitions for day in values)
    if flattened != ALL_DATES:
        raise ValueError("review date partitions are not complete and chronological")
    if len(flattened) != len(set(flattened)):
        raise ValueError("review date partitions overlap")


validate_date_partition()
