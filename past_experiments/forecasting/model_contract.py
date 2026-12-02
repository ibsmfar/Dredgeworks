#!/usr/bin/env python3
"""Versioned, machine-readable contract for trajectory model research.

This module contains declarations, not learned parameters.  A feature or target
cannot silently enter training: it must first appear here with its causal source,
availability state, and intended role.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable


CONTRACT_VERSION = "trajectory_model_contract_v3_usd"
OBSERVATION_GRID_SECONDS = 5
HORIZONS_SECONDS = (30, 60, 120, 300)
TERMINAL_RETURN_THRESHOLDS = (-0.30, -0.20, -0.10, 0.0, 0.10, 0.20, 0.50, 1.00)
MFE_THRESHOLDS = (0.20, 0.50, 1.00)
MAE_THRESHOLDS = (-0.10, -0.20, -0.30)
DISTRIBUTION_QUANTILES = (0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95)


@dataclass(frozen=True)
class BarrierPair:
    name: str
    upside: float
    downside: float


BARRIER_PAIRS = (
    BarrierPair("up20_down10", 0.20, -0.10),
    BarrierPair("up50_down15", 0.50, -0.15),
    BarrierPair("up100_down20", 1.00, -0.20),
)


@dataclass(frozen=True)
class FeatureTemplate:
    """A feature or a window-expanded family of features.

    ``availability`` values are deliberately restrictive:

    - ``ready``: already reproducible from normalized historical inputs.
    - ``requires_derivation``: source data likely exists, but the exact causal
      formula and historical/live parity still need implementation and tests.
    - ``requires_backfill``: a separate historical input job is required.
    - ``deferred_unproven``: completeness is not established; it must not enter
      a training matrix.
    """

    name: str
    family: str
    description: str
    windows_seconds: tuple[int, ...] = ()
    availability: str = "requires_derivation"
    historical_source: str = ""
    live_source: str = ""
    experimental: bool = False

    def expanded_names(self) -> tuple[str, ...]:
        if not self.windows_seconds:
            return (self.name,)
        return tuple(f"{self.name}_{seconds}s" for seconds in self.windows_seconds)


FEATURE_TEMPLATES = (
    # Coin/campaign state already supported by the preliminary trajectory builder.
    FeatureTemplate(
        "log_market_cap_usd", "coin_state",
        "Log USD market cap from causal USD token price and mint supply at t.",
        availability="ready",
        historical_source="exact_swaps_and_completed_sol_usd_candles",
        live_source="normalized_live_swaps_and_live_sol_usd",
    ),
    FeatureTemplate(
        "log_seconds_since_last_swap", "coin_state", "Log seconds since latest swap known at t.",
        availability="ready", historical_source="exact_swaps", live_source="normalized_live_swaps",
    ),
    FeatureTemplate(
        "log_campaign_age", "coin_state", "Log seconds since the current causal campaign interval began.",
        availability="ready", historical_source="enrichment_windows", live_source="live_campaign_state",
    ),
    FeatureTemplate(
        "log_liquidity", "coin_state", "Log executable USD pool liquidity reconstructed at t.",
        availability="requires_derivation", historical_source="raw_pool_reserves", live_source="live_pool_reserves",
    ),
    FeatureTemplate(
        "seconds_since_graduation", "coin_state", "Seconds since the migration event.",
        availability="requires_derivation", historical_source="graduated_mints", live_source="migration_stream",
    ),
    FeatureTemplate(
        "seconds_since_prior_campaign", "coin_state", "Seconds since the prior campaign ended, when one exists.",
        availability="requires_derivation", historical_source="causal_campaign_history", live_source="live_campaign_state",
    ),
    FeatureTemplate(
        "prior_campaign_count", "coin_state", "Number of prior campaigns known by t.",
        availability="requires_derivation", historical_source="causal_campaign_history", live_source="live_campaign_state",
    ),
    FeatureTemplate(
        "return_since_graduation", "coin_state", "Return from graduation price through t.",
        availability="requires_derivation", historical_source="graduated_mints_and_exact_swaps", live_source="migration_and_live_swaps",
    ),
    FeatureTemplate(
        "return_since_campaign_start", "coin_state", "Return from current campaign start through t.",
        availability="requires_derivation", historical_source="exact_swaps", live_source="live_campaign_state",
    ),
    FeatureTemplate(
        "drawdown_from_campaign_high", "coin_state", "Distance below the highest price observed in this campaign by t.",
        availability="requires_derivation", historical_source="exact_swaps", live_source="live_campaign_state",
    ),
    FeatureTemplate(
        "drawdown_from_known_lifetime_high", "coin_state", "Distance below the lifetime high known at t, never the final lifetime high.",
        availability="requires_derivation", historical_source="causal_price_history", live_source="live_price_state",
    ),

    # Price path.
    FeatureTemplate(
        "return", "price", "Trailing raw USD-price return.", (5, 15, 30, 60, 120, 300),
        "ready", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "realized_volatility", "price", "Trailing realized volatility from causal five-second returns.", (30, 60, 300),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "high_low_range", "price", "Trailing high-to-low price range.", (30, 60, 300),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "drawdown_from_rolling_high", "price", "Distance below the high observed inside the trailing window.", (60, 300),
        "ready", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "price_acceleration", "price", "Recent return minus the preceding equal-window return.", (15, 60),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "directional_efficiency", "price", "Absolute net displacement divided by summed absolute five-second movement.", (30, 60, 300),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "seconds_since_new_high", "price", "Seconds since the most recent campaign high known at t.",
        availability="requires_derivation", historical_source="exact_swaps", live_source="live_price_state",
    ),

    # Flow. Both absolute scale and liquidity-normalized scale are retained.
    FeatureTemplate(
        "log_buy_quote", "flow", "Log trailing USD buy volume.", (5, 15, 30, 60, 300),
        "ready", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "log_sell_quote", "flow", "Log trailing USD sell volume.", (5, 15, 30, 60, 300),
        "ready", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "buy_share", "flow", "Buy quote volume divided by gross quote volume.", (5, 15, 30, 60, 300),
        "ready", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "signed_log_net_quote", "flow", "Signed log of buy quote minus sell quote volume.", (15, 30, 60, 300),
        "ready", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "net_flow_over_liquidity", "flow", "Signed net flow divided by liquidity at t.", (15, 60, 300),
        "requires_derivation", "exact_swaps_and_pool_reserves", "normalized_live_swaps_and_pool_reserves",
    ),
    FeatureTemplate(
        "turnover_over_liquidity", "flow", "Gross quote turnover divided by liquidity at t.", (15, 60, 300),
        "requires_derivation", "exact_swaps_and_pool_reserves", "normalized_live_swaps_and_pool_reserves",
    ),
    FeatureTemplate(
        "buy_volume_acceleration", "flow", "Buy volume ratio versus the preceding equal window.", (15, 60),
        "ready", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "sell_volume_acceleration", "flow", "Sell volume ratio versus the preceding equal window.", (15, 60),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "price_response_per_net_flow", "flow", "Retained price displacement per unit of signed net flow.", (15, 60),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "price_response_per_gross_flow", "flow", "Retained price displacement per unit of gross volume; low values can indicate churn or absorption.", (15, 60),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),

    # Participation and concentration.
    FeatureTemplate(
        "buy_tx_count", "participation", "Trailing buy transaction count.", (15, 60, 300),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "sell_tx_count", "participation", "Trailing sell transaction count.", (15, 60, 300),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "unique_buyers", "participation", "Trailing distinct buying wallets.", (60, 300),
        "ready", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "unique_sellers", "participation", "Trailing distinct selling wallets.", (60, 300),
        "ready", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "net_buyer_count", "participation", "Unique buyers minus unique sellers in the trailing window.", (60, 300),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "new_buyer_share", "participation", "Share of buyers not previously observed in the campaign by t.", (60, 300),
        "requires_derivation", "causal_wallet_history", "live_wallet_history",
    ),
    FeatureTemplate(
        "repeat_buyer_share", "participation", "Share of buyers previously observed in the campaign by t.", (60, 300),
        "requires_derivation", "causal_wallet_history", "live_wallet_history",
    ),
    FeatureTemplate(
        "median_trade_quote", "participation", "Median quote trade size.", (60, 300),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "p90_trade_quote", "participation", "90th percentile quote trade size.", (60, 300),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "top_wallet_volume_share", "participation", "Largest wallet share of gross volume.", (60, 300),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),
    FeatureTemplate(
        "top5_wallet_volume_share", "participation", "Five largest wallets' share of gross volume.", (60, 300),
        "requires_derivation", "exact_swaps", "normalized_live_swaps",
    ),

    # Candle features are scalar and distinguish completed bars from partial bars.
    FeatureTemplate(
        "raw_1m_return", "candle", "Return of the last completed raw 1m candle.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "raw_1m_range", "candle", "High-low range divided by open for the last completed raw 1m candle.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "raw_1m_upper_wick_ratio", "candle", "Upper wick divided by range for the last completed raw 1m candle.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "raw_1m_lower_wick_ratio", "candle", "Lower wick divided by range for the last completed raw 1m candle.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "ha_1m_direction", "candle", "Direction of the last completed 1m HA candle: -1, 0, or +1.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "ha_1m_body_ratio", "candle", "Absolute 1m HA body divided by HA range.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "ha_1m_upper_wick_ratio", "candle", "Upper 1m HA wick divided by HA range.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "ha_1m_lower_wick_ratio", "candle", "Lower 1m HA wick divided by HA range.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "ha_1m_streak", "candle", "Signed completed 1m HA color streak through t.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "ha_5m_direction", "candle", "Direction of the last completed 5m HA candle: -1, 0, or +1.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "ha_5m_body_ratio", "candle", "Absolute 5m HA body divided by HA range.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "ha_5m_upper_wick_ratio", "candle", "Upper 5m HA wick divided by HA range.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "ha_5m_lower_wick_ratio", "candle", "Lower 5m HA wick divided by HA range.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "ha_5m_streak", "candle", "Signed completed 5m HA color streak through t.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "partial_1m_return", "candle", "Return inside the unfinished 1m candle at t.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "partial_1m_range", "candle", "Observed range inside the unfinished 1m candle at t.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "partial_5m_return", "candle", "Return inside the unfinished 5m candle at t.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "partial_5m_range", "candle", "Observed range inside the unfinished 5m candle at t.",
        availability="requires_derivation", historical_source="causal_price_bars", live_source="live_price_bars",
    ),
    FeatureTemplate(
        "partial_1m_elapsed", "candle", "Seconds elapsed in the unfinished 1m candle.",
        availability="requires_derivation", historical_source="observation_epoch", live_source="clock",
    ),
    FeatureTemplate(
        "partial_5m_elapsed", "candle", "Seconds elapsed in the unfinished 5m candle.",
        availability="requires_derivation", historical_source="observation_epoch", live_source="clock",
    ),

    # Bundle features: initial state is backfillable; remaining state is not assumed reconstructible.
    FeatureTemplate(
        "initial_bundled_supply_pct", "bundle", "Supply captured by the initial launch bundle/fingerprint.",
        availability="requires_backfill", historical_source="bundle_fingerprint_job", live_source="bundle_fingerprint_job",
    ),
    FeatureTemplate(
        "initial_largest_cluster_pct", "bundle", "Largest initial fingerprint cluster share.",
        availability="requires_backfill", historical_source="bundle_fingerprint_job", live_source="bundle_fingerprint_job",
    ),
    FeatureTemplate(
        "initial_cluster_wallet_count", "bundle", "Number of wallets in the initial fingerprint cluster set.",
        availability="requires_backfill", historical_source="bundle_fingerprint_job", live_source="bundle_fingerprint_job",
    ),
    FeatureTemplate(
        "bundle_fingerprint_confidence", "bundle", "Completeness/confidence of the initial fingerprint result.",
        availability="requires_backfill", historical_source="bundle_fingerprint_job", live_source="bundle_fingerprint_job",
    ),
    FeatureTemplate(
        "bundle_state_available", "bundle", "One only when wallet-centric reconstruction is complete through t.",
        availability="requires_backfill", historical_source="bundle_state_coverage", live_source="bundle_state_coverage",
    ),
    FeatureTemplate(
        "bundle_known_owner_remaining_supply_pct", "bundle", "Causal lower bound held by the initially identified owners at t.",
        availability="deferred_unproven", historical_source="wallet_centric_bundle_history", live_source="bundle_owner_balance_stream",
    ),
    FeatureTemplate(
        "bundle_known_owner_retention_pct", "bundle", "Known-owner remaining tokens divided by their initial bundle tokens.",
        availability="deferred_unproven", historical_source="wallet_centric_bundle_history", live_source="bundle_owner_balance_stream",
    ),
    FeatureTemplate(
        "bundle_unattributed_outflow_supply_pct", "bundle", "Initial-owner tokens transferred to owners outside the known cohort by t.",
        availability="deferred_unproven", historical_source="wallet_centric_bundle_history", live_source="bundle_owner_transfer_stream",
    ),
    FeatureTemplate(
        "bundle_tracked_owner_count", "bundle", "Number of initial bundle owners represented by the reconstruction.",
        availability="requires_backfill", historical_source="bundle_fingerprint_job", live_source="bundle_fingerprint_job",
    ),
    FeatureTemplate(
        "bundle_tracked_account_count", "bundle", "Known token accounts belonging to initial owners by t.",
        availability="deferred_unproven", historical_source="wallet_centric_bundle_history", live_source="bundle_owner_balance_stream",
    ),
    FeatureTemplate(
        "bundle_seconds_since_last_event", "bundle", "Seconds since a tracked bundle owner balance/transfer event.",
        availability="deferred_unproven", historical_source="wallet_centric_bundle_history", live_source="bundle_owner_balance_stream",
    ),

    # Minimal regime context. All are experimental until chronological ablation.
    FeatureTemplate(
        "graduate_aggregate_buy_quote", "regime", "Aggregate graduated-coin buy quote volume known at t.", (300, 3600),
        "requires_derivation", "cross_coin_exact_swaps", "cross_coin_live_state", True,
    ),
    FeatureTemplate(
        "active_graduate_count", "regime", "Number of actively traded graduated coins known at t.", (300, 3600),
        "requires_derivation", "cross_coin_exact_swaps", "cross_coin_live_state", True,
    ),
    FeatureTemplate(
        "top5_activity_concentration", "regime", "Share of graduated-coin activity captured by the five most active coins.", (300, 3600),
        "requires_derivation", "cross_coin_exact_swaps", "cross_coin_live_state", True,
    ),
    FeatureTemplate(
        "cross_section_positive_share", "regime", "Fraction of active graduated coins with positive trailing return.", (300,),
        "requires_derivation", "cross_coin_exact_swaps", "cross_coin_live_state", True,
    ),
    FeatureTemplate(
        "cross_section_return_p50", "regime", "Median trailing return across active graduated coins.", (300,),
        "requires_derivation", "cross_coin_exact_swaps", "cross_coin_live_state", True,
    ),
    FeatureTemplate(
        "cross_section_return_p90", "regime", "90th percentile trailing return across active graduated coins.", (300,),
        "requires_derivation", "cross_coin_exact_swaps", "cross_coin_live_state", True,
    ),
    FeatureTemplate(
        "sol_return", "regime", "SOL return known at t.", (300, 3600),
        "requires_backfill", "external_market_history", "live_market_feed", True,
    ),
    FeatureTemplate(
        "sol_realized_volatility", "regime", "SOL realized volatility known at t.", (300, 3600),
        "requires_backfill", "external_market_history", "live_market_feed", True,
    ),
    FeatureTemplate(
        "btc_return", "regime", "BTC return known at t.", (3600,),
        "requires_backfill", "external_market_history", "live_market_feed", True,
    ),
    FeatureTemplate(
        "btc_realized_volatility", "regime", "BTC realized volatility known at t.", (3600,),
        "requires_backfill", "external_market_history", "live_market_feed", True,
    ),
    FeatureTemplate(
        "hour_sin", "regime", "Sine encoding of hour of day at t.",
        availability="requires_derivation", historical_source="observation_epoch", live_source="clock", experimental=True,
    ),
    FeatureTemplate(
        "hour_cos", "regime", "Cosine encoding of hour of day at t.",
        availability="requires_derivation", historical_source="observation_epoch", live_source="clock", experimental=True,
    ),
    FeatureTemplate(
        "graduation_count", "regime_experimental", "Trailing graduation count; sign is not assumed.", (300, 3600),
        "requires_derivation", "graduated_mints", "migration_stream", True,
    ),
)


RECENCY_POLICIES = (
    {"name": "equal_weight", "half_life_days": None},
    {"name": "decay_60d", "half_life_days": 60.0},
    {"name": "decay_30d", "half_life_days": 30.0},
)


def recency_weight(age_days: float, half_life_days: float | None) -> float:
    """Return an auditable exponential recency weight.

    A ``None`` half-life means equal weighting.  This is a candidate training
    component, not a default claim that recency improves predictions.
    """

    if age_days < 0:
        raise ValueError("age_days cannot be negative")
    if half_life_days is None:
        return 1.0
    if half_life_days <= 0:
        raise ValueError("half_life_days must be positive")
    return math.pow(0.5, age_days / half_life_days)


def expanded_feature_names(
    templates: Iterable[FeatureTemplate] = FEATURE_TEMPLATES,
) -> tuple[str, ...]:
    return tuple(name for template in templates for name in template.expanded_names())


def feature_availability_by_name(
    templates: Iterable[FeatureTemplate] = FEATURE_TEMPLATES,
) -> dict[str, str]:
    return {
        name: template.availability
        for template in templates
        for name in template.expanded_names()
    }


def assert_features_trainable(feature_names: Iterable[str]) -> None:
    """Reject undeclared or historically unavailable features before training."""

    availability = feature_availability_by_name()
    requested = tuple(feature_names)
    unknown = sorted(set(requested) - set(availability))
    if unknown:
        raise ValueError(f"undeclared model features: {unknown}")
    unavailable = {
        name: availability[name] for name in requested if availability[name] != "ready"
    }
    if unavailable:
        raise ValueError(f"model features are not trainable yet: {unavailable}")


def contract_dict() -> dict[str, Any]:
    return {
        "contract_version": CONTRACT_VERSION,
        "status": "draft_research_contract",
        "production_eligible": False,
        "observation_grid_seconds": OBSERVATION_GRID_SECONDS,
        "horizons_seconds": list(HORIZONS_SECONDS),
        "targets": {
            "terminal_return_thresholds": list(TERMINAL_RETURN_THRESHOLDS),
            "mfe_thresholds": list(MFE_THRESHOLDS),
            "mae_thresholds": list(MAE_THRESHOLDS),
            "distribution_quantiles": list(DISTRIBUTION_QUANTILES),
            "barrier_pairs": [asdict(item) for item in BARRIER_PAIRS],
            "rug_definition": None,
            "rug_definition_status": "unresolved_do_not_train",
        },
        "feature_templates": [asdict(item) for item in FEATURE_TEMPLATES],
        "expanded_feature_names": list(expanded_feature_names()),
        "recency_policies": list(RECENCY_POLICIES),
        "split_contract": {
            "chronological": True,
            "group_keys": ["mint", "campaign"],
            "random_row_split_forbidden": True,
            "untouched_final_test_required": True,
        },
        "calibration_contract": {
            "fit_on_validation_only": True,
            "evaluate_on_natural_prevalence": True,
        },
    }


def validate_contract(contract: dict[str, Any] | None = None) -> None:
    value = contract or contract_dict()
    horizons = value["horizons_seconds"]
    if horizons != sorted(set(horizons)) or any(item <= 0 for item in horizons):
        raise ValueError("horizons must be unique, positive, and increasing")
    quantiles = value["targets"]["distribution_quantiles"]
    if quantiles != sorted(set(quantiles)) or any(not 0 < item < 1 for item in quantiles):
        raise ValueError("quantiles must be unique, increasing, and inside (0,1)")
    barriers = value["targets"]["barrier_pairs"]
    if any(item["upside"] <= 0 or item["downside"] >= 0 for item in barriers):
        raise ValueError("barrier directions are invalid")
    names = value["expanded_feature_names"]
    if len(names) != len(set(names)):
        raise ValueError("expanded feature names are not unique")
    if any("future" in name.lower() for name in names):
        raise ValueError("a feature name appears to contain future information")
    allowed = {"ready", "requires_derivation", "requires_backfill", "deferred_unproven"}
    unknown = {
        item["availability"] for item in value["feature_templates"]
        if item["availability"] not in allowed
    }
    if unknown:
        raise ValueError(f"unknown availability states: {sorted(unknown)}")
    for item in value["feature_templates"]:
        if not item["historical_source"] or not item["live_source"]:
            raise ValueError(f"feature lacks historical/live source: {item['name']}")


def contract_fingerprint(contract: dict[str, Any] | None = None) -> str:
    value = contract or contract_dict()
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    value = contract_dict()
    validate_contract(value)
    value["contract_fingerprint"] = contract_fingerprint(value)
    output = json.dumps(value, indent=2, sort_keys=True) + "\n"
    if args.output is None:
        print(output, end="")
    else:
        args.output.write_text(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
