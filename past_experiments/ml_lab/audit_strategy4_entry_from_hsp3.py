#!/usr/bin/env python3
"""Extract Strategy 4 entry-observation episodes directly from committed HSP3 shards.

For each mint, walk decoded swaps causally until market cap and the historical
volume funnel are simultaneously satisfied.  Preserve the following four
minutes as the model observation and the subsequent thirty-minute price path
as a physically separate outcome.  Missing archive coverage is explicit and
is never treated as a negative outcome.
"""

from __future__ import annotations

from pathlib import Path as _Path
import sys as _sys
_repo = _Path(__file__).resolve().parents[2]
_sys.path.append(str(_repo / "past_experiments/forecasting"))

import argparse
import bisect
import json
import math
import os
import tempfile
from collections import defaultdict, deque
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable

from materialize_archive_trajectory import decode_archive, load_windows
from materialize_trajectory_v2 import PUMPFUN_TOKEN_SUPPLY
from trajectory_features_v2 import SwapEvent


POLICY = "causal_enrichment_v4_information"
DEFAULT_UNIVERSE = Path("data/ml_universe/universe.sqlite")
DEFAULT_ARCHIVE = Path("/Volumes/Seagate Backup Plus Drive/ML")
DEFAULT_CACHE_ROOT = DEFAULT_ARCHIVE / "legacy_refetch_cache" / POLICY
DEFAULT_AUG4_CACHE = Path("data/ml_model/ingestion_cache/2026-08-04/legacy-prefix.manifest.json")
DEFAULT_REFERENCE_ROOT = Path("data/ml_model/daily/reference")
DEFAULT_OUTPUT = Path("data/ml_model/strategy4_entry_v1/hsp3_episode_audit")

MCAP_FLOOR = 120_000.0
BUY_QUOTE_ABSOLUTE = 10_000.0
BUY_QUOTE_MCAP_FRACTION = 0.005
BUY_SHARE_FLOOR = 0.43
PREHISTORY_SECONDS = 300
OBSERVATION_SECONDS = 240
OUTCOME_SECONDS = 1800
SHAPE_BIN_SECONDS = 15


@dataclass(frozen=True)
class CoverageInterval:
    start: int
    end_exclusive: int


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def merge_intervals(values: Iterable[tuple[int, int]]) -> list[CoverageInterval]:
    merged: list[list[int]] = []
    for start, end in sorted(set(values)):
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return [CoverageInterval(start, end) for start, end in merged]


def source_paths(value: date, cache_root: Path, aug4_cache: Path) -> tuple[Path, Path]:
    if value == date(2026, 8, 4):
        snapshot = (
            DEFAULT_ARCHIVE / "raw_day_shards" / POLICY / value.isoformat()
            / "legacy-completion.json"
        )
        cache = aug4_cache
    else:
        directory = cache_root / value.isoformat()
        snapshot = directory / "legacy-completion.json"
        cache = directory / "cache.manifest.json"
    if not snapshot.is_file() or not cache.is_file():
        raise RuntimeError(f"missing large-shard source for {value}: {snapshot} {cache}")
    return snapshot, cache


def _wallet_stats(events: list[SwapEvent], prior_buyers: set[str]) -> dict[str, Any]:
    volume: dict[str, float] = defaultdict(float)
    buy_volume: dict[str, float] = defaultdict(float)
    buyers: set[str] = set()
    sellers: set[str] = set()
    buy_sizes: list[float] = []
    sell_sizes: list[float] = []
    for event in events:
        wallet = event.trader or "unknown"
        volume[wallet] += event.quote_amount
        if event.side.lower() == "buy":
            buyers.add(wallet)
            buy_volume[wallet] += event.quote_amount
            buy_sizes.append(event.quote_amount)
        else:
            sellers.add(wallet)
            sell_sizes.append(event.quote_amount)
    gross = sum(volume.values())
    ranked = sorted(volume.values(), reverse=True)
    new_buy = sum(value for wallet, value in buy_volume.items() if wallet not in prior_buyers)
    total_buy = sum(buy_volume.values())
    return {
        "unique_buyers": len(buyers),
        "unique_sellers": len(sellers),
        "top_wallet_volume_share": ranked[0] / gross if gross else None,
        "top5_wallet_volume_share": sum(ranked[:5]) / gross if gross else None,
        "new_buyer_volume_share": new_buy / total_buy if total_buy else None,
        "median_buy_quote": _percentile(buy_sizes, 0.5),
        "p90_buy_quote": _percentile(buy_sizes, 0.9),
        "median_sell_quote": _percentile(sell_sizes, 0.5),
        "p90_sell_quote": _percentile(sell_sizes, 0.9),
    }


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))
    return float(ordered[index])


def _shape(events: list[SwapEvent], trigger: int, trigger_price: float) -> list[dict[str, Any]]:
    bins: list[dict[str, Any]] = []
    cursor = 0
    carried = trigger_price
    for start in range(trigger, trigger + OBSERVATION_SECONDS, SHAPE_BIN_SECONDS):
        end = start + SHAPE_BIN_SECONDS
        rows: list[SwapEvent] = []
        while cursor < len(events) and events[cursor].epoch <= end:
            if events[cursor].epoch > start:
                rows.append(events[cursor])
            cursor += 1
        if rows:
            carried = rows[-1].price_quote
        buy = sum(item.quote_amount for item in rows if item.side.lower() == "buy")
        sell = sum(item.quote_amount for item in rows if item.side.lower() == "sell")
        bins.append({
            "start_offset_seconds": start - trigger,
            "buy_quote_usd": buy,
            "sell_quote_usd": sell,
            "net_quote_usd": buy - sell,
            "transactions": len(rows),
            "close_mcap_usd": carried * PUMPFUN_TOKEN_SUPPLY,
            "high_mcap_usd": max((item.price_quote for item in rows), default=carried)
            * PUMPFUN_TOKEN_SUPPLY,
            "low_mcap_usd": min((item.price_quote for item in rows), default=carried)
            * PUMPFUN_TOKEN_SUPPLY,
        })
    return bins


def _raw_event(event: SwapEvent) -> dict[str, Any]:
    return {
        "epoch": event.epoch,
        "slot": event.slot,
        "transaction_index": event.transaction_index,
        "signature": event.signature,
        "side": event.side,
        "quote_usd": event.quote_amount,
        "price_usd": event.price_quote,
        "market_cap_usd": event.price_quote * PUMPFUN_TOKEN_SUPPLY,
        "trader": event.trader,
    }


def build_episode(
    mint: str,
    events: list[SwapEvent],
    intervals: list[CoverageInterval],
) -> dict[str, Any] | None:
    epochs = [item.epoch for item in events]
    for interval in intervals:
        lo = bisect.bisect_left(epochs, interval.start)
        hi = bisect.bisect_left(epochs, interval.end_exclusive)
        rows = events[lo:hi]
        if not rows:
            continue
        trailing: deque[SwapEvent] = deque()
        buy = sell = 0.0
        for event in rows:
            trailing.append(event)
            if event.side.lower() == "buy":
                buy += event.quote_amount
            else:
                sell += event.quote_amount
            lower = event.epoch - PREHISTORY_SECONDS
            while trailing and trailing[0].epoch < lower:
                old = trailing.popleft()
                if old.side.lower() == "buy":
                    buy -= old.quote_amount
                else:
                    sell -= old.quote_amount
            if interval.start > lower:
                continue
            market_cap = event.price_quote * PUMPFUN_TOKEN_SUPPLY
            gross = buy + sell
            buy_share = buy / gross if gross > 0 else 0.0
            volume_pass = buy >= BUY_QUOTE_ABSOLUTE or buy >= BUY_QUOTE_MCAP_FRACTION * market_cap
            if market_cap < MCAP_FLOOR or not volume_pass or buy_share < BUY_SHARE_FLOOR:
                continue

            trigger = event.epoch
            decision = trigger + OBSERVATION_SECONDS
            outcome_end = decision + OUTCOME_SECONDS
            observation_complete = interval.end_exclusive > decision
            future_complete = interval.end_exclusive > outcome_end
            trigger_index = bisect.bisect_right(epochs, trigger)
            decision_index = bisect.bisect_right(epochs, decision)
            future_index = bisect.bisect_right(epochs, outcome_end)
            observation = events[trigger_index:decision_index] if observation_complete else []
            prior_buyers = {
                item.trader or "unknown" for item in trailing
                if item.side.lower() == "buy"
            }
            decision_price = observation[-1].price_quote if observation else event.price_quote
            all_observation_prices = [event.price_quote] + [item.price_quote for item in observation]
            obs_buy = sum(item.quote_amount for item in observation if item.side.lower() == "buy")
            obs_sell = sum(item.quote_amount for item in observation if item.side.lower() == "sell")
            obs_gross = obs_buy + obs_sell
            obs_net = obs_buy - obs_sell
            decision_mcap = decision_price * PUMPFUN_TOKEN_SUPPLY

            outcome: dict[str, Any]
            if future_complete:
                future = events[decision_index:future_index]
                prices = [decision_price] + [item.price_quote for item in future]
                peak = max(prices)
                low_price = min(prices)
                terminal = future[-1].price_quote if future else decision_price
                peak_position = prices.index(peak)
                peak_epoch = decision if peak_position == 0 else future[peak_position - 1].epoch
                peak_mcap = peak * PUMPFUN_TOKEN_SUPPLY
                terminal_return = terminal / decision_price - 1.0
                mfe = peak / decision_price - 1.0
                mae = low_price / decision_price - 1.0
                serious = peak_mcap >= 1_000_000.0 and peak_mcap >= 2.0 * decision_mcap
                if serious:
                    category = "serious_runner"
                elif mfe >= 0.20 and terminal_return <= 0:
                    category = "failed_spike"
                elif mfe >= 0.20:
                    category = "moderate_continuation"
                else:
                    category = "no_traction"
                outcome = {
                    "coverage": "complete",
                    "category": category,
                    "serious_runner": serious,
                    "peak_mcap_usd": peak_mcap,
                    "low_mcap_usd": low_price * PUMPFUN_TOKEN_SUPPLY,
                    "terminal_mcap_usd": terminal * PUMPFUN_TOKEN_SUPPLY,
                    "mfe": mfe,
                    "mae": mae,
                    "terminal_return": terminal_return,
                    "seconds_to_peak": peak_epoch - decision,
                }
            else:
                outcome = {"coverage": "missing_future_coverage", "category": None}

            return {
                "schema_version": "strategy4-entry-observation-episode-v1",
                "mint": mint,
                "trigger_epoch": trigger,
                "decision_epoch": decision,
                "trigger_market_cap_usd": market_cap,
                "decision_market_cap_usd": decision_mcap if observation_complete else None,
                "caught_too_late": bool(observation_complete and decision_mcap > 3_000_000.0),
                "gate": {
                    "buy_quote_300s_usd": buy,
                    "sell_quote_300s_usd": sell,
                    "buy_share_300s": buy_share,
                    "absolute_buy_pass": buy >= BUY_QUOTE_ABSOLUTE,
                    "relative_buy_pass": buy >= BUY_QUOTE_MCAP_FRACTION * market_cap,
                },
                "coverage": {
                    "interval_start_epoch": interval.start,
                    "interval_end_exclusive": interval.end_exclusive,
                    "observation_complete": observation_complete,
                    "future_complete": future_complete,
                },
                "observation": None if not observation_complete else {
                    "return": decision_price / event.price_quote - 1.0,
                    "peak_return": max(all_observation_prices) / event.price_quote - 1.0,
                    "max_drawdown_from_trigger": min(all_observation_prices) / event.price_quote - 1.0,
                    "buy_quote_usd": obs_buy,
                    "sell_quote_usd": obs_sell,
                    "net_quote_usd": obs_net,
                    "buy_share": obs_buy / obs_gross if obs_gross else None,
                    "price_response_per_gross_flow": (
                        (decision_price / event.price_quote - 1.0) / obs_gross if obs_gross else None
                    ),
                    "price_response_per_net_flow": (
                        (decision_price / event.price_quote - 1.0) / obs_net if obs_net else None
                    ),
                    **_wallet_stats(observation, prior_buyers),
                    "shape_15s": _shape(observation, trigger, event.price_quote),
                    "transactions": [_raw_event(item) for item in observation],
                },
                "outcome": outcome,
            }
    return None


def process_day(config: dict[str, Any], value_text: str) -> dict[str, Any]:
    value = date.fromisoformat(value_text)
    output_root = Path(config["output_root"])
    summary_path = output_root / value_text / "summary.json"
    episodes_path = output_root / value_text / "episodes.json"
    if summary_path.is_file() and episodes_path.is_file():
        prior = json.loads(summary_path.read_text())
        if prior.get("status") == "complete":
            return prior

    snapshot, cache = source_paths(
        value, Path(config["cache_root"]), Path(config["aug4_cache"])
    )
    reference = Path(config["reference_root"]) / f"sol_usd_{value_text}_context6h.json"
    if not reference.is_file():
        reference = Path(config["reference_root"]) / f"sol_usd_{value_text}.json"
    if not reference.is_file():
        raise RuntimeError(f"missing SOL/USD reference for {value_text}")
    args = SimpleNamespace(
        universe_db=Path(config["universe_db"]),
        archive_root=Path(config["archive_root"]),
        policy_version=POLICY,
        date=value,
        timezone="America/Toronto",
        sol_usd=reference,
        legacy_snapshot=snapshot,
        legacy_cache_manifest=cache,
    )
    windows = load_windows(args.universe_db, POLICY, value, args.timezone)
    events_by_mint, source_quality = decode_archive(args=args, windows=windows)
    intervals_by_mint: dict[str, list[CoverageInterval]] = {}
    grouped: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for window in windows.values():
        grouped[window.mint].append((window.start_epoch, window.end_epoch_exclusive))
    for mint, values in grouped.items():
        intervals_by_mint[mint] = merge_intervals(values)

    episodes = []
    for mint in sorted(grouped):
        episode = build_episode(mint, events_by_mint.get(mint, []), intervals_by_mint[mint])
        if episode is not None:
            episodes.append(episode)
    counts: dict[str, int] = defaultdict(int)
    for episode in episodes:
        if not episode["coverage"]["observation_complete"]:
            counts["missing_observation_coverage"] += 1
        elif not episode["coverage"]["future_complete"]:
            counts["missing_future_coverage"] += 1
        else:
            counts[str(episode["outcome"]["category"])] += 1
    summary = {
        "status": "complete",
        "date": value_text,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        "mints_in_archive_schedule": len(grouped),
        "mints_with_decoded_swaps": len(events_by_mint),
        "qualifying_episodes": len(episodes),
        "outcome_counts": dict(counts),
        "source_quality": source_quality,
        "source_contract": "large HSP3 shards only",
    }
    atomic_json(episodes_path, episodes)
    atomic_json(summary_path, summary)
    return summary


def dates_between(start: date, end: date) -> list[str]:
    return [
        (start + timedelta(days=offset)).isoformat()
        for offset in range((end - start).days + 1)
    ]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universe-db", type=Path, default=DEFAULT_UNIVERSE)
    parser.add_argument("--archive-root", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--cache-root", type=Path, default=DEFAULT_CACHE_ROOT)
    parser.add_argument("--aug4-cache", type=Path, default=DEFAULT_AUG4_CACHE)
    parser.add_argument("--reference-root", type=Path, default=DEFAULT_REFERENCE_ROOT)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--start-date", type=date.fromisoformat, default=date(2026, 8, 4))
    parser.add_argument("--end-date", type=date.fromisoformat, default=date(2026, 8, 23))
    parser.add_argument("--day-workers", type=int, default=2)
    parser.add_argument("--date", type=date.fromisoformat)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.day_workers < 1 or args.day_workers > 4:
        raise SystemExit("--day-workers must be between 1 and 4")
    config = {
        "universe_db": str(args.universe_db),
        "archive_root": str(args.archive_root),
        "cache_root": str(args.cache_root),
        "aug4_cache": str(args.aug4_cache),
        "reference_root": str(args.reference_root),
        "output_root": str(args.output_root),
    }
    values = [args.date.isoformat()] if args.date else dates_between(args.start_date, args.end_date)
    results = []
    with ProcessPoolExecutor(max_workers=args.day_workers) as executor:
        futures = {executor.submit(process_day, config, value): value for value in values}
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            print(json.dumps({
                "phase": "day_complete", "date": result["date"],
                "qualifying_episodes": result["qualifying_episodes"],
                "outcome_counts": result["outcome_counts"],
            }), flush=True)
    all_results = []
    for summary_path in sorted(args.output_root.glob("2026-*/summary.json")):
        value = json.loads(summary_path.read_text())
        if value.get("status") == "complete":
            all_results.append(value)
    aggregate: dict[str, int] = defaultdict(int)
    for result in all_results:
        for key, count in result["outcome_counts"].items():
            aggregate[key] += int(count)
    atomic_json(args.output_root / "aggregate.json", {
        "status": "complete", "days": len(all_results),
        "qualifying_episodes": sum(int(row["qualifying_episodes"]) for row in all_results),
        "outcome_counts": dict(aggregate), "day_summaries": sorted(all_results, key=lambda row: row["date"]),
    })
    print(json.dumps({"status": "complete", "days": len(all_results), "outcome_counts": dict(aggregate)}))


if __name__ == "__main__":
    main()
