#!/usr/bin/env python3
"""Causal five-second execution replay for the pre-walk-forward LightGBM heads.

This is intentionally a research harness.  It reconstructs the selected model
features from a Strategy 4 raw replay cache, scores all twelve saved heads, and
simulates small fixed-notional policies with one-grid-step execution latency.
"""

from __future__ import annotations

import argparse
import codecs
import json
import math
import warnings
from bisect import bisect_right
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import joblib
import numpy as np
import zstandard as zstd
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    brier_score_loss,
    log_loss,
    roc_auc_score,
)

from decode_enrichment_windows import WSOL_MINT, decode_swap_with_reason
from materialize_trajectory_v2 import IndexedInterval, build_indexed_features, build_targets
from train_review_benchmarks import RETURN_BIN_EDGES, predict
from trajectory_features_v2 import SwapEvent


DEFAULT_MODELS = Path("data/ml_model/review/pre_walk_forward_v1/benchmarks/lightgbm")
DEFAULT_REPORT = DEFAULT_MODELS / "report.json"
MARKER = '"transactions":['
RETURN_BIN_VALUES = np.asarray((-0.40, -0.25, -0.15, -0.05, 0.05, 0.15, 0.35, 0.75, 1.25))
MISSING_BUNDLE = {
    "initial_bundled_supply_pct": math.nan,
    "initial_largest_cluster_pct": math.nan,
    "initial_cluster_wallet_count": math.nan,
    "bundle_fingerprint_confidence": math.nan,
}
MISSING_BUNDLE_STATE = {
    "bundle_state_available": 0.0,
    "bundle_known_owner_remaining_supply_pct": math.nan,
    "bundle_known_owner_retention_pct": math.nan,
    "bundle_unattributed_outflow_supply_pct": math.nan,
    "bundle_tracked_owner_count": math.nan,
    "bundle_tracked_account_count": math.nan,
    "bundle_seconds_since_last_event": math.nan,
}


@dataclass(frozen=True)
class Policy:
    name: str
    min_up_300: float
    min_up_120: float
    max_down_60: float
    min_up_down_ratio: float
    min_up_change_30s: float
    exit_down_60: float
    exit_up_300: float
    exit_up_change_30s: float
    max_hold_seconds: int = 300
    hard_stop: float = -0.20
    cooldown_seconds: int = 30
    max_consecutive_hard_stops: int = 0


@dataclass(frozen=True)
class EventWindowPolicy:
    """High-conviction policy frozen before reviewing its replay outcomes."""

    name: str
    entry_window_min_seconds: int = 60
    entry_window_max_seconds: int = 180
    entry_average_seconds: int = 60
    entry_min_sample_support: float = 0.70
    min_up_300: float | None = 0.30
    min_up_120: float | None = 0.20
    min_survival_60: float | None = 0.75
    min_survival_300: float | None = 0.65
    min_expected_terminal_300: float | None = 0.10
    entry_support_mode: str = "all_conditions"
    positive_buy_acceleration_log: float = math.log(2.0)
    positive_buy_share_60: float = 0.60
    positive_return_60: float = 0.0
    enable_broad_attention_event: bool = False
    attention_log_buy_quote_60: float = 10.5
    attention_unique_buyers_60: float = 100.0
    attention_buy_share_60: float = 0.48
    attention_top_wallet_share_60: float = 0.25
    attention_entry_uses_model: bool = True
    sustained_buy_acceleration_log: float = 0.0
    sustained_buy_share_60: float = 0.55
    overheated_buy_acceleration_log: float | None = None
    overheated_buy_share_60: float | None = None
    exit_average_seconds: int = 30
    exit_min_observation_seconds: int = 20
    exit_min_sample_support: float = 0.60
    exit_down_60: float = 0.65
    exit_up_300: float = 0.10
    weakening_sell_acceleration_log: float = math.log(2.0)
    weakening_buy_acceleration_log: float = math.log(0.75)
    weakening_buy_share_60: float = 0.45
    contextual_pullback: float = -0.20
    allow_model_exit: bool = True
    model_exit_at_or_below_return: float | None = None
    allow_contextual_exit_without_model: bool = True
    allow_low_upside_exit_while_losing: bool = True
    low_upside_exit_below_return: float | None = None
    disable_reentry_after_loss: bool = False


POLICIES = (
    Policy("permissive", 0.16, 0.05, 0.58, 0.30, -1.0, 0.68, 0.07, -1.0),
    Policy("balanced", 0.24, 0.10, 0.45, 0.55, -1.0, 0.56, 0.11, -1.0),
    Policy("rising_edge", 0.18, 0.07, 0.50, 0.40, 0.03, 0.60, 0.09, -0.05),
    Policy("selective", 0.34, 0.16, 0.36, 0.75, 0.00, 0.48, 0.15, -0.04),
    # Post-hoc risk iteration: after observing that repeated entries dominated
    # the weak path, disable the coin after two consecutive hard stops.
    Policy(
        "posthoc_kill_switch", 0.16, 0.05, 0.58, 0.30, -1.0,
        0.68, 0.07, -1.0, max_consecutive_hard_stops=2,
    ),
)

EVENT_WINDOW_POLICIES = (
    EventWindowPolicy(
        name="event_window_relaxed_v3",
        min_up_300=0.25,
        min_up_120=None,
        min_survival_60=0.70,
        min_survival_300=None,
        min_expected_terminal_300=0.05,
        entry_min_sample_support=0.60,
        entry_support_mode="positive_expected_return",
    ),
    EventWindowPolicy(
        name="event_window_ev_first_v4",
        min_up_300=0.20,
        min_up_120=None,
        min_survival_60=0.65,
        min_survival_300=None,
        min_expected_terminal_300=0.03,
        entry_min_sample_support=0.55,
        entry_support_mode="positive_expected_return",
    ),
    EventWindowPolicy(
        name="event_window_runner_first_v5",
        min_up_300=0.30,
        min_up_120=None,
        min_survival_60=0.70,
        min_survival_300=None,
        min_expected_terminal_300=-0.02,
        entry_min_sample_support=0.60,
        entry_support_mode="runner_risk",
    ),
    EventWindowPolicy(
        name="event_window_model_confirmed_exit_v6",
        min_up_300=0.25,
        min_up_120=None,
        min_survival_60=0.70,
        min_survival_300=None,
        min_expected_terminal_300=0.05,
        entry_min_sample_support=0.60,
        entry_support_mode="positive_expected_return",
        allow_contextual_exit_without_model=False,
    ),
    EventWindowPolicy(
        name="event_window_asymmetric_hold_v7",
        min_up_300=0.25,
        min_up_120=None,
        min_survival_60=0.70,
        min_survival_300=None,
        min_expected_terminal_300=0.05,
        entry_min_sample_support=0.60,
        entry_support_mode="positive_expected_return",
        allow_contextual_exit_without_model=False,
        allow_low_upside_exit_while_losing=False,
    ),
    EventWindowPolicy(
        name="event_window_volume_entry_baseline",
        min_up_300=None,
        min_up_120=None,
        min_survival_60=None,
        min_survival_300=None,
        min_expected_terminal_300=None,
        entry_min_sample_support=0.0,
        entry_support_mode="none",
    ),
    EventWindowPolicy(
        name="event_window_volume_entry_asymmetric_hold_v8",
        min_up_300=None,
        min_up_120=None,
        min_survival_60=None,
        min_survival_300=None,
        min_expected_terminal_300=None,
        entry_min_sample_support=0.0,
        entry_support_mode="none",
        allow_contextual_exit_without_model=False,
        allow_low_upside_exit_while_losing=False,
    ),
    EventWindowPolicy(
        name="event_window_model_rescue_at_m50_v9",
        min_up_300=None,
        min_up_120=None,
        min_survival_60=None,
        min_survival_300=None,
        min_expected_terminal_300=None,
        entry_min_sample_support=0.0,
        entry_support_mode="none",
        allow_contextual_exit_without_model=False,
        allow_low_upside_exit_while_losing=False,
        low_upside_exit_below_return=-0.50,
        disable_reentry_after_loss=True,
    ),
    EventWindowPolicy(
        name="event_window_flow_catastrophe_m60_v10",
        min_up_300=None,
        min_up_120=None,
        min_survival_60=None,
        min_survival_300=None,
        min_expected_terminal_300=None,
        entry_min_sample_support=0.0,
        entry_support_mode="none",
        contextual_pullback=-0.60,
        allow_contextual_exit_without_model=True,
        allow_low_upside_exit_while_losing=False,
        disable_reentry_after_loss=True,
    ),
    # The broad replay showed that absolute multi-target entry rules were too
    # restrictive, while ignoring the model admitted TJR's collapsing event.
    # Ask the model only the question its runner target directly answers: did
    # at least half of the last minute support a credible +50%/5m path?
    EventWindowPolicy(
        name="event_window_runner_probability_gate_v11",
        min_up_300=0.25,
        min_up_120=None,
        min_survival_60=None,
        min_survival_300=None,
        min_expected_terminal_300=None,
        entry_min_sample_support=0.50,
        entry_support_mode="all_conditions",
        allow_contextual_exit_without_model=False,
        allow_low_upside_exit_while_losing=False,
        low_upside_exit_below_return=-0.50,
        disable_reentry_after_loss=True,
    ),
    # Explicitly post-hoc to TJR: reject a late chase when the whole trailing
    # minute is both extremely accelerated and nearly one-sided.  Validate
    # this separately; it is a hypothesis about blow-off flow, not a result.
    EventWindowPolicy(
        name="event_window_exhaustion_aware_runner_gate_v12",
        min_up_300=0.25,
        min_up_120=None,
        min_survival_60=None,
        min_survival_300=None,
        min_expected_terminal_300=None,
        entry_min_sample_support=0.50,
        entry_support_mode="all_conditions",
        overheated_buy_acceleration_log=math.log(4.0),
        overheated_buy_share_60=0.80,
        allow_contextual_exit_without_model=False,
        allow_low_upside_exit_while_losing=False,
        low_upside_exit_below_return=-0.50,
        disable_reentry_after_loss=True,
    ),
    # The first untouched runner checks exposed a second event family: CLUG
    # and 67coin ran on immense, diffuse, almost balanced two-sided activity,
    # so a one-sided buy-pressure trigger never consulted the model at all.
    EventWindowPolicy(
        name="event_window_attention_or_pressure_runner_gate_v13",
        min_up_300=0.25,
        min_up_120=None,
        min_survival_60=None,
        min_survival_300=None,
        min_expected_terminal_300=None,
        entry_min_sample_support=0.50,
        entry_support_mode="all_conditions",
        enable_broad_attention_event=True,
        allow_contextual_exit_without_model=False,
        allow_low_upside_exit_while_losing=False,
        low_upside_exit_below_return=-0.50,
        disable_reentry_after_loss=True,
    ),
    # 67coin was a genuine broad-attention runner while the model's +50%/5m
    # estimate never reached 20%.  Test the division of labor directly:
    # diffuse attention may enter; one-sided pressure still needs model assent.
    EventWindowPolicy(
        name="event_window_attention_entry_model_pressure_veto_v14",
        min_up_300=0.25,
        min_up_120=None,
        min_survival_60=None,
        min_survival_300=None,
        min_expected_terminal_300=None,
        entry_min_sample_support=0.50,
        entry_support_mode="all_conditions",
        enable_broad_attention_event=True,
        attention_entry_uses_model=False,
        allow_contextual_exit_without_model=False,
        allow_low_upside_exit_while_losing=False,
        low_upside_exit_below_return=-0.50,
        disable_reentry_after_loss=True,
    ),
    EventWindowPolicy(
        name="event_window_attention_entry_no_model_exit_control_v15",
        min_up_300=0.25,
        min_up_120=None,
        min_survival_60=None,
        min_survival_300=None,
        min_expected_terminal_300=None,
        entry_min_sample_support=0.50,
        entry_support_mode="all_conditions",
        enable_broad_attention_event=True,
        attention_entry_uses_model=False,
        allow_model_exit=False,
        allow_contextual_exit_without_model=False,
        allow_low_upside_exit_while_losing=False,
        disable_reentry_after_loss=True,
    ),
    EventWindowPolicy(
        name="event_window_attention_entry_model_rescue_only_v16",
        min_up_300=0.25,
        min_up_120=None,
        min_survival_60=None,
        min_survival_300=None,
        min_expected_terminal_300=None,
        entry_min_sample_support=0.50,
        entry_support_mode="all_conditions",
        enable_broad_attention_event=True,
        attention_entry_uses_model=False,
        model_exit_at_or_below_return=-0.50,
        allow_contextual_exit_without_model=False,
        allow_low_upside_exit_while_losing=False,
        low_upside_exit_below_return=-0.50,
        disable_reentry_after_loss=True,
    ),
)


def parse_epoch(value: str) -> int:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def transaction_stream(path: Path) -> tuple[dict[str, Any], Iterator[dict[str, Any]]]:
    source = path.open("rb")
    reader = zstd.ZstdDecompressor().stream_reader(source)
    decoder = codecs.getincrementaldecoder("utf-8")()
    buffer = ""
    while MARKER not in buffer:
        chunk = reader.read(1 << 20)
        if not chunk:
            raise RuntimeError(f"transaction marker missing in {path}")
        buffer += decoder.decode(chunk)
    prefix, buffer = buffer.split(MARKER, 1)
    header = json.loads(prefix + '"transactions":[]}')
    json_decoder = json.JSONDecoder()

    def rows() -> Iterator[dict[str, Any]]:
        nonlocal buffer
        try:
            while True:
                buffer = buffer.lstrip(" \t\r\n,")
                if buffer.startswith("]"):
                    return
                try:
                    value, end = json_decoder.raw_decode(buffer)
                except json.JSONDecodeError:
                    chunk = reader.read(1 << 20)
                    if not chunk:
                        buffer += decoder.decode(b"", final=True)
                        value, end = json_decoder.raw_decode(buffer)
                    else:
                        buffer += decoder.decode(chunk)
                        continue
                if not isinstance(value, dict):
                    raise RuntimeError("replay transaction is not an object")
                yield value
                buffer = buffer[end:]
        finally:
            reader.close()
            source.close()

    return header, rows()


def sol_reference(header: dict[str, Any]):
    rows = sorted(
        (int(item["unix_seconds"]), float(item["price_usd"]))
        for item in header.get("sol_prices", [])
    )
    if not rows:
        raise RuntimeError("replay cache has no causal SOL/USD reference")
    epochs = [item[0] for item in rows]

    def at_or_before(epoch: int) -> float:
        index = bisect_right(epochs, epoch) - 1
        return rows[max(0, index)][1]

    return at_or_before


def decode_cache(path: Path) -> tuple[dict[str, Any], list[SwapEvent], dict[str, int]]:
    header, transactions = transaction_stream(path)
    mint = str(header["mint"])
    pool = str(header["pool"])
    reference = sol_reference(header)
    events: list[SwapEvent] = []
    reasons: dict[str, int] = {}
    for transaction in transactions:
        swap, reason = decode_swap_with_reason(transaction, mint, pool, WSOL_MINT)
        reasons[reason] = reasons.get(reason, 0) + 1
        if swap is None:
            continue
        usd = reference(swap.block_time)
        price = float(swap.pool_price_quote or swap.execution_price_quote) * usd
        if not math.isfinite(price) or price <= 0:
            reasons["nonpositive_usd_price"] = reasons.get("nonpositive_usd_price", 0) + 1
            continue
        events.append(
            SwapEvent(
                epoch=swap.block_time,
                slot=swap.slot,
                transaction_index=int(transaction.get("transactionIndex", -1) or -1),
                signature=swap.signature,
                side=swap.side,
                quote_amount=max(0.0, swap.quote_amount) * usd,
                price_quote=price,
                trader=swap.trader,
            )
        )
    events.sort(key=lambda item: item.order_key)
    return header, events, reasons


def load_models(model_dir: Path) -> tuple[list[str], dict[str, dict[str, Any]]]:
    report = json.loads((model_dir / "report.json").read_text())
    features = [str(value) for value in report["features"]]
    bundles = {
        path.stem: joblib.load(path)
        for path in sorted(model_dir.glob("*.joblib"))
    }
    if len(bundles) != 12:
        raise RuntimeError(f"expected 12 model heads, found {len(bundles)}")
    return features, bundles


def model_scores(
    matrix: np.ndarray, bundles: dict[str, dict[str, Any]]
) -> dict[str, np.ndarray]:
    result: dict[str, np.ndarray] = {}
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="X does not have valid feature names")
        for name, bundle in bundles.items():
            terminal = name.startswith("terminal_return_")
            result[name] = np.asarray(
                predict(
                    bundle["model"],
                    matrix,
                    bundle["calibration"] if terminal else None,
                    bundle["calibration"] if not terminal else None,
                    terminal,
                )
            )
    return result


def build_states(
    events: list[SwapEvent],
    features: list[str],
    start: int,
    end: int,
    migration_epoch: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if not events:
        raise RuntimeError("cache contains no decoded swaps")
    interval = IndexedInterval(events, events[0].epoch, events[-1].epoch + 1)
    first_observation = max(start, events[0].epoch)
    first_observation += (-first_observation) % 5
    last_observation = min(end, events[-1].epoch)
    epochs = np.arange(first_observation, last_observation + 1, 5, dtype=np.int64)
    rows: list[list[float]] = []
    prices: list[float] = []
    high = 0.0
    event_cursor = 0
    for epoch in epochs:
        while event_cursor < len(events) and events[event_cursor].epoch <= int(epoch):
            high = max(high, events[event_cursor].price_quote)
            event_cursor += 1
        if event_cursor == 0:
            continue
        vector = build_indexed_features(
            interval,
            int(epoch),
            migration_epoch=min(migration_epoch, int(epoch)),
            campaign_ordinal=0,
            prior_campaign_end=None,
            graduation_price=events[0].price_quote if events[0].epoch <= migration_epoch + 120 else None,
            known_lifetime_high=high,
            initial_bundle=MISSING_BUNDLE,
            bundle_snapshot=MISSING_BUNDLE_STATE,
        )
        rows.append([float(vector[name]) for name in features])
        prices.append(float(interval.price_at(int(epoch))))
    if not rows:
        raise RuntimeError("no causal model states fall inside the requested replay interval")
    return epochs[-len(rows):], np.asarray(prices), np.asarray(rows, dtype=np.float32)


def simulate(
    policy: Policy,
    epochs: np.ndarray,
    prices: np.ndarray,
    scores: dict[str, np.ndarray],
    notional: float,
    friction: float,
) -> dict[str, Any]:
    trades: list[dict[str, Any]] = []
    position: dict[str, Any] | None = None
    cooldown_until = 0
    consecutive_hard_stops = 0
    for index in range(len(epochs) - 1):
        epoch = int(epochs[index])
        up300 = float(scores["mfe_p50_300s"][index])
        up120 = float(scores["mfe_p50_120s"][index])
        down60 = float(scores["mae_m20_60s"][index])
        down300 = float(scores["mae_m20_300s"][index])
        prior_index = max(0, index - 6)
        up_change = up300 - float(scores["mfe_p50_300s"][prior_index])
        next_epoch = int(epochs[index + 1])
        next_price = float(prices[index + 1])
        if position is None:
            ratio = up300 / max(down300, 1e-6)
            qualifies = (
                epoch >= cooldown_until
                and up300 >= policy.min_up_300
                and up120 >= policy.min_up_120
                and down60 <= policy.max_down_60
                and ratio >= policy.min_up_down_ratio
                and up_change >= policy.min_up_change_30s
            )
            if qualifies:
                position = {
                    "signal_epoch": epoch,
                    "entry_epoch": next_epoch,
                    "entry_price": next_price,
                    "entry_scores": {
                        "up_300": up300,
                        "up_120": up120,
                        "down_60": down60,
                        "down_300": down300,
                        "up_300_change_30s": up_change,
                    },
                    "high_price": next_price,
                    "low_price": next_price,
                }
            continue
        position["high_price"] = max(float(position["high_price"]), float(prices[index]))
        position["low_price"] = min(float(position["low_price"]), float(prices[index]))
        marked_return = float(prices[index]) / float(position["entry_price"]) - 1.0
        held = epoch - int(position["entry_epoch"])
        reason = None
        if marked_return <= policy.hard_stop:
            reason = "hard_stop"
        elif down60 >= policy.exit_down_60:
            reason = "downside_probability"
        elif up300 <= policy.exit_up_300:
            reason = "upside_probability"
        elif up_change <= policy.exit_up_change_30s:
            reason = "probability_deterioration"
        elif held >= policy.max_hold_seconds:
            reason = "max_hold"
        if reason is None:
            continue
        gross_return = next_price / float(position["entry_price"]) - 1.0
        net_return = gross_return - friction
        trades.append({
            **position,
            "exit_signal_epoch": epoch,
            "exit_epoch": next_epoch,
            "exit_price": next_price,
            "exit_reason": reason,
            "gross_return": gross_return,
            "net_return": net_return,
            "pnl_usd": notional * net_return,
            "mfe": float(position["high_price"]) / float(position["entry_price"]) - 1.0,
            "mae": float(position["low_price"]) / float(position["entry_price"]) - 1.0,
        })
        consecutive_hard_stops = (
            consecutive_hard_stops + 1 if reason == "hard_stop" else 0
        )
        position = None
        cooldown_until = next_epoch + policy.cooldown_seconds
        if (
            policy.max_consecutive_hard_stops
            and consecutive_hard_stops >= policy.max_consecutive_hard_stops
        ):
            break
    if position is not None:
        next_price = float(prices[-1])
        gross_return = next_price / float(position["entry_price"]) - 1.0
        trades.append({
            **position,
            "exit_signal_epoch": int(epochs[-1]),
            "exit_epoch": int(epochs[-1]),
            "exit_price": next_price,
            "exit_reason": "end_of_replay",
            "gross_return": gross_return,
            "net_return": gross_return - friction,
            "pnl_usd": notional * (gross_return - friction),
            "mfe": float(position["high_price"]) / float(position["entry_price"]) - 1.0,
            "mae": float(position["low_price"]) / float(position["entry_price"]) - 1.0,
        })
    pnl = sum(float(trade["pnl_usd"]) for trade in trades)
    return {
        "policy": policy.name,
        "configuration": asdict(policy),
        "trades": trades,
        "trade_count": len(trades),
        "wins": sum(float(trade["pnl_usd"]) > 0 for trade in trades),
        "pnl_usd": pnl,
        "gross_deployed_usd": notional * len(trades),
        "return_on_gross_deployed": pnl / (notional * len(trades)) if trades else 0.0,
    }


def expected_terminal_return(probabilities: np.ndarray) -> np.ndarray:
    return np.asarray(probabilities) @ RETURN_BIN_VALUES


def simulate_event_window(
    policy: EventWindowPolicy,
    epochs: np.ndarray,
    prices: np.ndarray,
    matrix: np.ndarray,
    features: list[str],
    scores: dict[str, np.ndarray],
    notional: float,
    friction: float,
) -> dict[str, Any]:
    """Simulate event-triggered prediction barrages with no time or price-only exit."""

    feature_index = {name: index for index, name in enumerate(features)}
    required = {
        "buy_volume_acceleration_60s",
        "sell_volume_acceleration_60s",
        "buy_share_60s",
        "return_60s",
        "log_buy_quote_60s",
        "unique_buyers_60s",
        "top_wallet_volume_share_60s",
    }
    missing = sorted(required - feature_index.keys())
    if missing:
        raise RuntimeError(f"event-window policy missing features: {missing}")

    def feature(name: str, index: int) -> float:
        return float(matrix[index, feature_index[name]])

    def feature_summary(name: str) -> dict[str, float | None]:
        values = np.asarray(matrix[:, feature_index[name]], dtype=float)
        values = values[np.isfinite(values)]
        if not len(values):
            return {"p50": None, "p90": None, "max": None}
        return {
            "p50": float(np.quantile(values, 0.50)),
            "p90": float(np.quantile(values, 0.90)),
            "max": float(values.max()),
        }

    up300_values = np.asarray(scores["mfe_p50_300s"], dtype=float)
    up120_values = np.asarray(scores["mfe_p50_120s"], dtype=float)
    down60_values = np.asarray(scores["mae_m20_60s"], dtype=float)
    down300_values = np.asarray(scores["mae_m20_300s"], dtype=float)
    terminal300_values = expected_terminal_return(scores["terminal_return_300s"])

    def pressure_event(index: int) -> bool:
        return (
            feature("buy_volume_acceleration_60s", index)
            >= policy.positive_buy_acceleration_log
            and feature("buy_share_60s", index) >= policy.positive_buy_share_60
            and feature("return_60s", index) > policy.positive_return_60
        )

    def attention_event(index: int) -> bool:
        return (
            policy.enable_broad_attention_event
            and feature("log_buy_quote_60s", index)
            >= policy.attention_log_buy_quote_60
            and feature("unique_buyers_60s", index)
            >= policy.attention_unique_buyers_60
            and feature("buy_share_60s", index) >= policy.attention_buy_share_60
            and feature("top_wallet_volume_share_60s", index)
            <= policy.attention_top_wallet_share_60
            and feature("return_60s", index) > policy.positive_return_60
        )

    def positive_event(index: int) -> bool:
        return pressure_event(index) or attention_event(index)

    def weakening_event(index: int) -> bool:
        buy_acceleration = feature("buy_volume_acceleration_60s", index)
        sell_acceleration = feature("sell_volume_acceleration_60s", index)
        buy_share = feature("buy_share_60s", index)
        negative_momentum = feature("return_60s", index) < 0.0
        distribution = (
            sell_acceleration >= policy.weakening_sell_acceleration_log
            and buy_share <= policy.weakening_buy_share_60
        )
        exhausted_buying = (
            buy_acceleration <= policy.weakening_buy_acceleration_log
            and buy_share <= 0.50
        )
        return negative_momentum and (distribution or exhausted_buying)

    def trailing_indices(index: int, seconds: int) -> np.ndarray:
        start_epoch = int(epochs[index]) - seconds + 5
        return np.flatnonzero((epochs >= start_epoch) & (epochs <= int(epochs[index])))

    def entry_sample_qualifies(index: int) -> bool:
        if policy.entry_support_mode == "none":
            return True
        if policy.entry_support_mode == "positive_expected_return":
            return terminal300_values[index] > 0.0
        if policy.entry_support_mode == "runner_risk":
            return (
                policy.min_up_300 is not None
                and up300_values[index] >= policy.min_up_300
                and policy.min_survival_60 is not None
                and 1.0 - down60_values[index] >= policy.min_survival_60
            )
        if policy.entry_support_mode != "all_conditions":
            raise RuntimeError(f"unknown entry support mode: {policy.entry_support_mode}")
        checks = []
        if policy.min_up_300 is not None:
            checks.append(up300_values[index] >= policy.min_up_300)
        if policy.min_up_120 is not None:
            checks.append(up120_values[index] >= policy.min_up_120)
        if policy.min_survival_60 is not None:
            checks.append(1.0 - down60_values[index] >= policy.min_survival_60)
        if policy.min_survival_300 is not None:
            checks.append(1.0 - down300_values[index] >= policy.min_survival_300)
        if policy.min_expected_terminal_300 is not None:
            checks.append(
                terminal300_values[index] >= policy.min_expected_terminal_300
            )
        return all(checks)

    trades: list[dict[str, Any]] = []
    position: dict[str, Any] | None = None
    entry_window_start: int | None = None
    entry_window_kind: str | None = None
    exit_window_start: int | None = None
    prior_positive = False
    prior_pressure = False
    prior_attention = False
    prior_weakening = False
    entry_disabled = False
    positive_event_count = 0
    pressure_event_count = 0
    attention_event_count = 0
    weakening_event_count = 0
    completed_entry_windows = 0
    entry_checks = 0
    entry_rejection_counts = {
        "up_300": 0,
        "up_120": 0,
        "survival_60": 0,
        "survival_300": 0,
        "expected_terminal_300": 0,
        "sample_support": 0,
        "sustained_volume": 0,
        "not_overheated_flow": 0,
    }
    entry_observed_max = {
        "up_300": -math.inf,
        "up_120": -math.inf,
        "survival_60": -math.inf,
        "survival_300": -math.inf,
        "expected_terminal_300": -math.inf,
        "sample_support": -math.inf,
    }

    for index, epoch_value in enumerate(epochs):
        epoch = int(epoch_value)
        positive = positive_event(index)
        pressure = pressure_event(index)
        attention = attention_event(index)
        weakening = weakening_event(index)
        if pressure and not prior_pressure:
            pressure_event_count += 1
        if attention and not prior_attention:
            attention_event_count += 1
        if positive and not prior_positive:
            positive_event_count += 1
            if position is None and entry_window_start is None and not entry_disabled:
                entry_window_start = epoch
                entry_window_kind = (
                    "both" if pressure and attention
                    else "attention" if attention
                    else "pressure"
                )
        if weakening and not prior_weakening:
            weakening_event_count += 1
            if position is not None and exit_window_start is None:
                exit_window_start = epoch
        prior_positive = positive
        prior_pressure = pressure
        prior_attention = attention
        prior_weakening = weakening

        if position is None and entry_window_start is not None:
            elapsed = epoch - entry_window_start
            if elapsed > policy.entry_window_max_seconds:
                completed_entry_windows += 1
                entry_window_start = None
                entry_window_kind = None
                continue
            if elapsed < policy.entry_window_min_seconds:
                continue
            sample = trailing_indices(index, policy.entry_average_seconds)
            if not len(sample):
                continue
            entry_checks += 1
            means = {
                "up_300": float(up300_values[sample].mean()),
                "up_120": float(up120_values[sample].mean()),
                "survival_60": float((1.0 - down60_values[sample]).mean()),
                "survival_300": float((1.0 - down300_values[sample]).mean()),
                "expected_terminal_300": float(terminal300_values[sample].mean()),
            }
            support = float(np.mean([entry_sample_qualifies(int(i)) for i in sample]))
            for name, value in means.items():
                entry_observed_max[name] = max(entry_observed_max[name], value)
            entry_observed_max["sample_support"] = max(
                entry_observed_max["sample_support"], support
            )
            mean_buy_acceleration = float(np.mean([
                feature("buy_volume_acceleration_60s", int(i)) for i in sample
            ]))
            mean_buy_share = float(np.mean([
                feature("buy_share_60s", int(i)) for i in sample
            ]))
            mean_log_buy_quote = float(np.mean([
                feature("log_buy_quote_60s", int(i)) for i in sample
            ]))
            mean_unique_buyers = float(np.mean([
                feature("unique_buyers_60s", int(i)) for i in sample
            ]))
            mean_top_wallet_share = float(np.mean([
                feature("top_wallet_volume_share_60s", int(i)) for i in sample
            ]))
            sustained_pressure = (
                mean_buy_acceleration >= policy.sustained_buy_acceleration_log
                and mean_buy_share >= policy.sustained_buy_share_60
            )
            sustained_attention = (
                policy.enable_broad_attention_event
                and mean_log_buy_quote >= policy.attention_log_buy_quote_60
                and mean_unique_buyers >= policy.attention_unique_buyers_60
                and mean_buy_share >= policy.attention_buy_share_60
                and mean_top_wallet_share <= policy.attention_top_wallet_share_60
            )
            sustained_volume = sustained_pressure or sustained_attention
            overheated_flow = (
                policy.overheated_buy_acceleration_log is not None
                and policy.overheated_buy_share_60 is not None
                and mean_buy_acceleration >= policy.overheated_buy_acceleration_log
                and mean_buy_share >= policy.overheated_buy_share_60
            )
            model_entry_required = not (
                entry_window_kind == "attention"
                and not policy.attention_entry_uses_model
            )
            conditions = {"sustained_volume": sustained_volume}
            if model_entry_required:
                conditions["sample_support"] = (
                    support >= policy.entry_min_sample_support
                )
            if policy.overheated_buy_acceleration_log is not None:
                conditions["not_overheated_flow"] = not overheated_flow
            if model_entry_required and policy.min_up_300 is not None:
                conditions["up_300"] = means["up_300"] >= policy.min_up_300
            if model_entry_required and policy.min_up_120 is not None:
                conditions["up_120"] = means["up_120"] >= policy.min_up_120
            if model_entry_required and policy.min_survival_60 is not None:
                conditions["survival_60"] = (
                    means["survival_60"] >= policy.min_survival_60
                )
            if model_entry_required and policy.min_survival_300 is not None:
                conditions["survival_300"] = (
                    means["survival_300"] >= policy.min_survival_300
                )
            if model_entry_required and policy.min_expected_terminal_300 is not None:
                conditions["expected_terminal_300"] = (
                    means["expected_terminal_300"]
                    >= policy.min_expected_terminal_300
                )
            for name, passed in conditions.items():
                if not passed:
                    entry_rejection_counts[name] += 1
            if all(conditions.values()):
                entry_price = float(prices[index])
                position = {
                    "signal_epoch": epoch,
                    "entry_epoch": epoch,
                    "entry_price": entry_price,
                    "entry_window_start": entry_window_start,
                    "entry_window_kind": entry_window_kind,
                    "entry_averages": means,
                    "entry_sample_support": support,
                    "entry_mean_buy_acceleration_log": mean_buy_acceleration,
                    "entry_mean_buy_share_60": mean_buy_share,
                    "entry_mean_log_buy_quote_60": mean_log_buy_quote,
                    "entry_mean_unique_buyers_60": mean_unique_buyers,
                    "entry_mean_top_wallet_volume_share_60": mean_top_wallet_share,
                    "high_price": entry_price,
                    "low_price": entry_price,
                }
                completed_entry_windows += 1
                entry_window_start = None
                entry_window_kind = None
                exit_window_start = None
            continue

        if position is None:
            continue

        position["high_price"] = max(float(position["high_price"]), float(prices[index]))
        position["low_price"] = min(float(position["low_price"]), float(prices[index]))
        if exit_window_start is None:
            continue
        exit_elapsed = epoch - exit_window_start
        if exit_elapsed < policy.exit_min_observation_seconds:
            continue
        sample = trailing_indices(index, policy.exit_average_seconds)
        if not len(sample):
            continue
        weakening_support = float(np.mean([weakening_event(int(i)) for i in sample]))
        danger_samples = (
            (down60_values[sample] >= policy.exit_down_60)
            | (
                (up300_values[sample] < policy.exit_up_300)
                & (terminal300_values[sample] <= 0.0)
            )
        )
        danger_support = float(danger_samples.mean())
        average_down60 = float(down60_values[sample].mean())
        average_up300 = float(up300_values[sample].mean())
        average_terminal300 = float(terminal300_values[sample].mean())
        marked_return = float(prices[index]) / float(position["entry_price"]) - 1.0
        downside_danger = average_down60 >= policy.exit_down_60
        low_upside_danger = (
            average_up300 < policy.exit_up_300
            and average_terminal300 <= 0.0
            and (
                policy.allow_low_upside_exit_while_losing
                or marked_return >= 0.0
                or (
                    policy.low_upside_exit_below_return is not None
                    and marked_return <= policy.low_upside_exit_below_return
                )
            )
        )
        model_danger = (
            danger_support >= policy.exit_min_sample_support
            and (downside_danger or low_upside_danger)
            and (
                policy.model_exit_at_or_below_return is None
                or marked_return <= policy.model_exit_at_or_below_return
            )
        )
        contextual_failure = (
            marked_return <= policy.contextual_pullback
            and weakening_support >= policy.exit_min_sample_support
        )
        should_exit = (model_danger and policy.allow_model_exit) or (
            contextual_failure and policy.allow_contextual_exit_without_model
        )
        if not should_exit:
            if exit_elapsed >= policy.exit_average_seconds and not weakening:
                exit_window_start = None
            continue

        exit_price = float(prices[index])
        gross_return = exit_price / float(position["entry_price"]) - 1.0
        reason = (
            "model_confirmed_contextual_failure"
            if contextual_failure and model_danger
            else "contextual_price_flow_failure"
            if contextual_failure
            else "model_flow_danger"
        )
        trades.append({
            **position,
            "exit_signal_epoch": epoch,
            "exit_epoch": epoch,
            "exit_price": exit_price,
            "exit_reason": reason,
            "exit_average_down_60": average_down60,
            "exit_average_up_300": average_up300,
            "exit_average_terminal_300": average_terminal300,
            "exit_danger_support": danger_support,
            "exit_weakening_support": weakening_support,
            "gross_return": gross_return,
            "net_return": gross_return - friction,
            "pnl_usd": notional * (gross_return - friction),
            "mfe": float(position["high_price"]) / float(position["entry_price"]) - 1.0,
            "mae": float(position["low_price"]) / float(position["entry_price"]) - 1.0,
        })
        position = None
        exit_window_start = None
        if policy.disable_reentry_after_loss and gross_return < 0.0:
            entry_disabled = True
            entry_window_start = None
            entry_window_kind = None

    open_position = None
    if position is not None:
        last_price = float(prices[-1])
        gross_return = last_price / float(position["entry_price"]) - 1.0
        open_position = {
            **position,
            "marked_epoch": int(epochs[-1]),
            "marked_price": last_price,
            "gross_return": gross_return,
            "marked_net_return": gross_return - friction,
            "marked_pnl_usd": notional * (gross_return - friction),
            "status": "open_position_at_replay_end",
        }
    realized_pnl = sum(float(trade["pnl_usd"]) for trade in trades)
    marked_open_pnl = float(open_position["marked_pnl_usd"]) if open_position else 0.0
    return {
        "policy": policy.name,
        "configuration": asdict(policy),
        "execution_assumption": "same causal five-second state marked pool price",
        "event_feature_summary": {
            name: feature_summary(name)
            for name in (
                "log_buy_quote_60s",
                "buy_volume_acceleration_60s",
                "buy_share_60s",
                "return_60s",
                "unique_buyers_60s",
                "top_wallet_volume_share_60s",
            )
        },
        "positive_event_count": positive_event_count,
        "pressure_event_count": pressure_event_count,
        "attention_event_count": attention_event_count,
        "weakening_event_count": weakening_event_count,
        "completed_entry_windows": completed_entry_windows,
        "entry_checks": entry_checks,
        "entry_rejection_counts": entry_rejection_counts,
        "entry_observed_max": {
            name: (value if math.isfinite(value) else None)
            for name, value in entry_observed_max.items()
        },
        "trades": trades,
        "trade_count": len(trades) + (1 if open_position else 0),
        "closed_trade_count": len(trades),
        "wins": sum(float(trade["pnl_usd"]) > 0 for trade in trades),
        "realized_pnl_usd": realized_pnl,
        "open_position": open_position,
        "marked_open_pnl_usd": marked_open_pnl,
        "marked_total_pnl_usd": realized_pnl + marked_open_pnl,
    }


def summarize_scores(scores: dict[str, np.ndarray]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, values in scores.items():
        if name.startswith("terminal_return_"):
            expected = np.asarray(values) @ RETURN_BIN_VALUES
            result[name + "_expected"] = {
                "min": float(expected.min()),
                "median": float(np.median(expected)),
                "max": float(expected.max()),
            }
        else:
            result[name] = {
                "min": float(values.min()),
                "median": float(np.median(values)),
                "max": float(values.max()),
            }
    return result


def replay_metrics(
    events: list[SwapEvent],
    epochs: np.ndarray,
    prices: np.ndarray,
    scores: dict[str, np.ndarray],
    replay_end: int,
) -> dict[str, Any]:
    """Score only rows with a complete future 300-second replay path."""

    eligible = np.flatnonzero(epochs + 300 <= replay_end)
    if not len(eligible):
        return {"eligible_rows": 0, "targets": {}}
    interval = IndexedInterval(events, events[0].epoch, events[-1].epoch + 1)
    truths: dict[str, list[float]] = {name: [] for name in scores}
    for index in eligible:
        target = build_targets(interval, int(epochs[index]), float(prices[index]))
        for name in truths:
            truths[name].append(float(target[name]))
    result: dict[str, Any] = {}
    for name, values in truths.items():
        truth = np.asarray(values)
        probability = np.asarray(scores[name])[eligible]
        if name.startswith("terminal_return_"):
            labels = np.digitize(truth, RETURN_BIN_EDGES[1:-1], right=False)
            counts = np.bincount(labels, minlength=9).astype(float)
            empirical = np.maximum(counts / counts.sum(), 1e-12)
            result[name] = {
                "rows": len(labels),
                "log_loss": float(log_loss(labels, probability, labels=np.arange(9))),
                "empirical_constant_log_loss": float(
                    log_loss(labels, np.tile(empirical, (len(labels), 1)), labels=np.arange(9))
                ),
                "accuracy": float(accuracy_score(labels, probability.argmax(axis=1))),
            }
        else:
            labels = truth.astype(np.int8)
            metrics: dict[str, Any] = {
                "rows": len(labels),
                "prevalence": float(labels.mean()),
                "mean_prediction": float(probability.mean()),
                "brier": float(brier_score_loss(labels, probability)),
                "empirical_constant_brier": float(labels.mean() * (1.0 - labels.mean())),
            }
            if len(np.unique(labels)) == 2:
                metrics["average_precision"] = float(
                    average_precision_score(labels, probability)
                )
                metrics["roc_auc"] = float(roc_auc_score(labels, probability))
            else:
                metrics["average_precision"] = None
                metrics["roc_auc"] = None
            result[name] = metrics
    return {"eligible_rows": len(eligible), "targets": result}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--start", required=True, help="UTC ISO execution-replay start")
    parser.add_argument("--end", required=True, help="UTC ISO execution-replay end")
    parser.add_argument("--migration-epoch", type=int, required=True)
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODELS)
    parser.add_argument("--notional", type=float, default=50.0)
    parser.add_argument("--round-trip-friction", type=float, default=0.01)
    parser.add_argument(
        "--policy-set", choices=("legacy", "event_window", "all"), default="all"
    )
    parser.add_argument(
        "--event-policy-name",
        choices=tuple(policy.name for policy in EVENT_WINDOW_POLICIES),
        help="Run only one named event-window policy.",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    header, events, reasons = decode_cache(args.cache)
    features, bundles = load_models(args.model_dir)
    epochs, prices, matrix = build_states(
        events, features, parse_epoch(args.start), parse_epoch(args.end), args.migration_epoch
    )
    scores = model_scores(matrix, bundles)
    replay_end = parse_epoch(args.end)
    policy_results: list[dict[str, Any]] = []
    if args.policy_set in {"legacy", "all"}:
        policy_results.extend(
            simulate(policy, epochs, prices, scores, args.notional, args.round_trip_friction)
            for policy in POLICIES
        )
    if args.policy_set in {"event_window", "all"}:
        selected_event_policies = (
            tuple(
                policy for policy in EVENT_WINDOW_POLICIES
                if policy.name == args.event_policy_name
            )
            if args.event_policy_name
            else EVENT_WINDOW_POLICIES
        )
        policy_results.extend(
            simulate_event_window(
                policy,
                epochs,
                prices,
                matrix,
                features,
                scores,
                args.notional,
                args.round_trip_friction,
            )
            for policy in selected_event_policies
        )
    payload = {
        "research_warning": (
            "Exploratory replay only. The current model split is not strictly chronological, "
            "and marked pool prices do not reproduce executable AMM fills."
        ),
        "cache": str(args.cache.resolve()),
        "mint": header["mint"],
        "pool": header["pool"],
        "decoded_swaps": len(events),
        "decode_reasons": reasons,
        "state_rows": len(epochs),
        "state_start_utc": datetime.fromtimestamp(int(epochs[0]), timezone.utc).isoformat(),
        "state_end_utc": datetime.fromtimestamp(int(epochs[-1]), timezone.utc).isoformat(),
        "notional_usd": args.notional,
        "round_trip_friction": args.round_trip_friction,
        "migration_epoch": args.migration_epoch,
        "policy_set": args.policy_set,
        "score_ranges": summarize_scores(scores),
        "predictive_metrics": replay_metrics(events, epochs, prices, scores, replay_end),
        "policies": policy_results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "mint": payload["mint"],
        "decoded_swaps": payload["decoded_swaps"],
        "state_rows": payload["state_rows"],
        "policies": [
            {key: value for key, value in item.items() if key in {
                "policy", "trade_count", "closed_trade_count", "wins", "pnl_usd",
                "realized_pnl_usd", "marked_open_pnl_usd", "marked_total_pnl_usd",
                "positive_event_count", "weakening_event_count", "entry_checks",
                "return_on_gross_deployed"
            }}
            for item in payload["policies"]
        ],
        "output": str(args.output),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
