#!/usr/bin/env python3
"""Compact historical Entry Evaluation outcomes into 30 one-minute OHLC bars."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from statistics import median
from typing import Any, Iterable

import zstandard as zstd

from backfill_strategy4_candidate_outcomes import (
    FetchWindow,
    WSOL,
    atomic_json,
    decode_swap_with_reason,
    infer_quote_mint,
    parse_time,
)


ROOT = Path("data/entry_evaluation_model_v1/historical/helius_outcome_backfill")
EPISODES = Path(
    "data/entry_evaluation_model_v1/historical/live_candidate_episodes/episodes.jsonl"
)
OUTPUT = Path("data/entry_evaluation_model_v1/historical/outcomes_1m")


@dataclass(frozen=True)
class Episode:
    candidate_id: int
    run_id: int
    mint: str
    symbol: str | None
    start_epoch: int
    end_epoch_exclusive: int
    promoted_mcap_usd: float | None
    promoted_price_usd: float | None
    outcome_base_price_usd: float | None
    volume_5m_usd: float | None
    buy_sell_ratio: float | None


TRUSTED_PROTOCOL = "pumpswap"


def update_bar(bar: dict[str, Any] | None, epoch: int, price: float) -> dict[str, Any]:
    if bar is None:
        return {
            "first_epoch": epoch,
            "last_epoch": epoch,
            "open": price,
            "high": price,
            "low": price,
            "close": price,
            "swaps": 1,
            "imputed": False,
        }
    bar["last_epoch"] = epoch
    bar["high"] = max(float(bar["high"]), price)
    bar["low"] = min(float(bar["low"]), price)
    bar["close"] = price
    bar["swaps"] = int(bar["swaps"]) + 1
    return bar


def summarize_minute(prices: list[float]) -> dict[str, Any] | None:
    """Match the live collector's one-price-per-minute outcome sampling.

    A median execution price is robust to a routed transaction contributing an
    unrelated quote leg. Pool reserve ratios are intentionally not used: they
    are not prices for concentrated-liquidity pools and were also unstable for
    a small number of sparse PumpSwap pools.
    """
    if not prices:
        return None
    price = float(median(prices))
    return {
        "first_epoch": None,
        "last_epoch": None,
        "open": price,
        "high": price,
        "low": price,
        "close": price,
        "swaps": len(prices),
        "imputed": False,
    }


def price_quality(protocol: str, quote_mint: str | None) -> dict[str, Any]:
    if protocol == TRUSTED_PROTOCOL and quote_mint == WSOL:
        return {
            "status": "trusted",
            "method": "median_swap_execution_price_per_minute",
            "reason": None,
        }
    return {
        "status": "quarantined",
        "method": "median_swap_execution_price_per_minute",
        "reason": "unsupported_historical_protocol_decoder",
    }


def finish_bars(
    bars: list[dict[str, Any] | None], initial_price: float | None = None
) -> tuple[list[dict[str, Any] | None], int]:
    populated = [index for index, bar in enumerate(bars) if bar is not None]
    if not populated:
        if initial_price is not None and initial_price > 0:
            return [
                {
                    "first_epoch": None,
                    "last_epoch": None,
                    "open": float(initial_price),
                    "high": float(initial_price),
                    "low": float(initial_price),
                    "close": float(initial_price),
                    "swaps": 0,
                    "imputed": True,
                }
                for _ in range(30)
            ], 30
        return bars, 30
    first = populated[0]
    first_price = (
        float(initial_price)
        if initial_price is not None and initial_price > 0
        else float(bars[first]["open"])  # type: ignore[index]
    )
    for index in range(first):
        bars[index] = {
            "first_epoch": None,
            "last_epoch": None,
            "open": first_price,
            "high": first_price,
            "low": first_price,
            "close": first_price,
            "swaps": 0,
            "imputed": True,
        }
    previous = first_price
    for index in range(first, 30):
        bar = bars[index]
        if bar is None:
            bars[index] = {
                "first_epoch": None,
                "last_epoch": None,
                "open": previous,
                "high": previous,
                "low": previous,
                "close": previous,
                "swaps": 0,
                "imputed": True,
            }
        else:
            previous = float(bar["close"])
    return bars, sum(bool(bar and bar["imputed"]) for bar in bars)


def current_gate(episode: Episode) -> dict[str, Any]:
    ratio = episode.buy_sell_ratio
    volume = episode.volume_5m_usd
    mcap = episode.promoted_mcap_usd
    buy_share = ratio / (1.0 + ratio) if ratio is not None and ratio >= 0 else None
    buy_volume = volume * buy_share if volume is not None and buy_share is not None else None
    minimum_buy = max(10_000.0, 0.005 * mcap) if mcap is not None else None
    qualifies = bool(
        mcap is not None
        and 120_000.0 <= mcap <= 7_000_000.0
        and buy_share is not None
        and buy_share >= 0.48
        and buy_volume is not None
        and minimum_buy is not None
        and buy_volume >= minimum_buy
    )
    return {
        "qualifies": qualifies,
        "buy_share": buy_share,
        "buy_volume_5m_usd": buy_volume,
        "minimum_buy_5m_usd": minimum_buy,
    }


def outcome(
    episode: Episode,
    bars: list[dict[str, Any] | None],
    reasons: Counter[str],
    protocol: str,
    quote_mint: str | None,
    baseline_price: float | None = None,
) -> dict[str, Any]:
    minutes_with_swaps = sum(bool(bar and int(bar["swaps"]) > 0) for bar in bars)
    bars, imputed = finish_bars(bars, baseline_price)
    gate = current_gate(episode)
    if baseline_price is not None and baseline_price > 0:
        baseline = float(baseline_price)
        price_unit = "normalized_return_from_final_observation_price"
    elif all(bar is not None for bar in bars):
        baseline = float(bars[0]["open"])  # type: ignore[index]
        price_unit = "normalized_return_from_first_post-observation_minute_median_execution_price"
    else:
        baseline = 0.0
        price_unit = "unavailable"
    if baseline <= 0:
        metrics = {
            "available": False,
            "mfe": None,
            "mae": None,
            "terminal_return": None,
            "peak_minute": None,
            "outcome_start_mcap_usd": None,
            "peak_mcap_usd": None,
            "serious_runner": None,
        }
    else:
        highs = [float(bar["high"]) for bar in bars if bar is not None]
        lows = [float(bar["low"]) for bar in bars if bar is not None]
        closes = [float(bar["close"]) for bar in bars if bar is not None]
        peak_index = max(range(30), key=lambda index: float(bars[index]["high"]))  # type: ignore[index]
        start_mcap = None
        if (
            episode.promoted_mcap_usd is not None
            and episode.promoted_price_usd is not None
            and episode.promoted_price_usd > 0
            and episode.outcome_base_price_usd is not None
            and episode.outcome_base_price_usd > 0
        ):
            start_mcap = (
                episode.promoted_mcap_usd
                * episode.outcome_base_price_usd
                / episode.promoted_price_usd
            )
        mfe = max(highs) / baseline - 1.0
        peak_mcap = start_mcap * (1.0 + mfe) if start_mcap is not None else None
        serious = (
            peak_mcap is not None
            and start_mcap is not None
            and peak_mcap >= 1_000_000.0
            and peak_mcap >= 2.0 * start_mcap
        )
        metrics = {
            "available": True,
            "mfe": mfe,
            "mae": min(lows) / baseline - 1.0,
            "terminal_return": closes[-1] / baseline - 1.0,
            "peak_minute": peak_index,
            "outcome_start_mcap_usd": start_mcap,
            "peak_mcap_usd": peak_mcap,
            "serious_runner": serious,
        }
    normalized = []
    for minute, bar in enumerate(bars):
        if bar is None or baseline <= 0:
            normalized.append(None)
            continue
        normalized.append({
            "minute": minute,
            "open_return": float(bar["open"]) / baseline - 1.0,
            "high_return": float(bar["high"]) / baseline - 1.0,
            "low_return": float(bar["low"]) / baseline - 1.0,
            "close_return": float(bar["close"]) / baseline - 1.0,
            "swaps": int(bar["swaps"]),
            "imputed": bool(bar["imputed"]),
        })
    quality = price_quality(protocol, quote_mint)
    return {
        "schema_version": "entry-evaluation-historical-outcome-1m-v2",
        "candidate_episode_id": episode.candidate_id,
        "run_id": episode.run_id,
        "mint": episode.mint,
        "symbol": episode.symbol,
        "start_epoch": episode.start_epoch,
        "end_epoch_exclusive": episode.end_epoch_exclusive,
        "source_protocol": protocol,
        "quote_mint": quote_mint,
        "price_unit": price_unit,
        "price_quality": quality,
        "model_ready": bool(
            metrics["available"] and quality["status"] == "trusted"
        ),
        "current_gate": gate,
        "coverage": {
            "minutes": 30,
            "minutes_with_price": sum(bar is not None for bar in bars),
            "minutes_with_swaps": minutes_with_swaps,
            "imputed_minutes": imputed,
        },
        "decode_reasons": dict(reasons),
        "metrics": metrics,
        "bars": normalized,
    }


def read_page(root: Path, window_id: int, ordinal: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    directory = root / "raw" / f"{window_id:06d}"
    data_path = directory / f"{ordinal:05d}.json.zst"
    meta_path = directory / f"{ordinal:05d}.meta.json"
    meta = json.loads(meta_path.read_text())
    compressed = data_path.read_bytes()
    if hashlib.sha256(compressed).hexdigest() != meta["sha256"]:
        raise RuntimeError(f"checksum mismatch: {data_path}")
    page = json.loads(zstd.ZstdDecompressor().decompress(compressed))
    return page, meta


def compact_window(payload: tuple[dict[str, Any], list[dict[str, Any]], str, str]) -> dict[str, Any]:
    raw_window, raw_episodes, root_value, output_value = payload
    window = FetchWindow(
        id=int(raw_window["id"]),
        mint=str(raw_window["mint"]),
        pool=str(raw_window["pool"]),
        protocol=str(raw_window["protocol"]),
        quote_mint=raw_window.get("quote_mint"),
        start_epoch=int(raw_window["start_epoch"]),
        end_epoch_exclusive=int(raw_window["end_epoch_exclusive"]),
        candidate_ids=tuple(int(value) for value in raw_window["candidate_ids"]),
    )
    episodes = [Episode(**row) for row in raw_episodes]
    root = Path(root_value)
    output_path = Path(output_value) / "windows" / f"{window.id:06d}.json"
    if output_path.exists():
        cached = json.loads(output_path.read_text())
        if cached.get("schema_version") == "entry-evaluation-compact-window-v2":
            return {"window_id": window.id, "status": "cached", "episodes": len(cached["episodes"])}

    samples = {
        episode.candidate_id: [[] for _ in range(30)]
        for episode in episodes
    }
    reasons: dict[int, Counter[str]] = {episode.candidate_id: Counter() for episode in episodes}
    seen: set[str] = set()
    quote = window.quote_mint
    ordinal = pages = transactions = decoded = 0
    request_token: str | None = None
    while True:
        page, meta = read_page(root, window.id, ordinal)
        if int(meta["window_id"]) != window.id or meta.get("request_token") != request_token:
            raise RuntimeError(f"broken page chain for window {window.id} page {ordinal}")
        if quote is None:
            quote = infer_quote_mint(page[:100], window.mint)
        transactions += len(page)
        if quote is not None:
            for transaction in page:
                swap, reason = decode_swap_with_reason(transaction, window.mint, window.pool, quote)
                if swap is None:
                    for episode in episodes:
                        reasons[episode.candidate_id][reason] += 1
                    continue
                if swap.signature in seen:
                    continue
                seen.add(swap.signature)
                price = swap.execution_price_quote
                if price is None or price <= 0:
                    continue
                decoded += 1
                for episode in episodes:
                    # The Helius fetch includes one boundary second to cover
                    # fractional candidate timestamps. The compact outcome is
                    # exactly thirty minutes and must exclude offset 1800.
                    if episode.start_epoch <= swap.block_time < episode.start_epoch + 1800:
                        minute = (swap.block_time - episode.start_epoch) // 60
                        samples[episode.candidate_id][minute].append(float(price))
        pages += 1
        request_token = meta.get("response_token")
        ordinal += 1
        del page
        if request_token is None:
            break
    rows = []
    for episode in episodes:
        bars = [summarize_minute(prices) for prices in samples[episode.candidate_id]]
        rows.append(outcome(episode, bars, reasons[episode.candidate_id], window.protocol, quote))
    atomic_json(output_path, {
        "schema_version": "entry-evaluation-compact-window-v2",
        "window_id": window.id,
        "mint": window.mint,
        "quote_mint": quote,
        "pages": pages,
        "transactions": transactions,
        "decoded_swaps": decoded,
        "episodes": rows,
    })
    return {"window_id": window.id, "status": "complete", "episodes": len(rows)}


def load_episodes(path: Path) -> dict[int, Episode]:
    result: dict[int, Episode] = {}
    for line in path.open():
        raw = json.loads(line)
        candidate = raw["candidate"]
        start = parse_time(candidate["seen_at"]) + timedelta(minutes=4)
        end = start + timedelta(minutes=30)
        result[int(candidate["id"])] = Episode(
            candidate_id=int(candidate["id"]),
            run_id=int(candidate["run_id"]),
            mint=str(candidate["mint"]),
            symbol=candidate.get("symbol"),
            start_epoch=int(start.timestamp()),
            end_epoch_exclusive=int(end.timestamp()) + 1,
            promoted_mcap_usd=candidate.get("mcap_usd"),
            promoted_price_usd=candidate.get("price_usd"),
            outcome_base_price_usd=raw["outcome"].get("base_price_usd"),
            volume_5m_usd=candidate.get("volume_5m_usd"),
            buy_sell_ratio=candidate.get("buy_sell_ratio"),
        )
    return result


def quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = (len(ordered) - 1) * q
    low, high = math.floor(index), math.ceil(index)
    if low == high:
        return ordered[low]
    return ordered[low] * (high - index) + ordered[high] * (index - low)


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with temporary.open("w") as handle:
        for row in rows:
            handle.write(json.dumps(row, separators=(",", ":"), sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def pearson(left: list[float], right: list[float]) -> float | None:
    if len(left) != len(right) or len(left) < 2:
        return None
    left_mean = sum(left) / len(left)
    right_mean = sum(right) / len(right)
    numerator = sum(
        (left_value - left_mean) * (right_value - right_mean)
        for left_value, right_value in zip(left, right)
    )
    denominator = math.sqrt(
        sum((value - left_mean) ** 2 for value in left)
        * sum((value - right_mean) ** 2 for value in right)
    )
    return numerator / denominator if denominator else None


def recorded_path_validation(
    rows: list[dict[str, Any]], episodes_path: Path
) -> dict[str, Any]:
    compacted = {int(row["candidate_episode_id"]): row for row in rows}
    comparisons: list[tuple[float, float, float, float]] = []
    for line in episodes_path.open():
        source = json.loads(line)
        candidate_id = int(source["candidate"]["id"])
        row = compacted.get(candidate_id)
        recorded = source["outcome"]
        if (
            row is None
            or row["price_quality"]["status"] != "trusted"
            or not recorded.get("endpoint_within_60s")
            or (recorded.get("maximum_price_gap_seconds") or math.inf) > 60
            or recorded.get("mfe") is None
            or recorded.get("terminal_return") is None
            or not row["metrics"]["available"]
        ):
            continue
        comparisons.append((
            float(recorded["mfe"]),
            float(row["metrics"]["mfe"]),
            float(recorded["terminal_return"]),
            float(row["metrics"]["terminal_return"]),
        ))
    return {
        "description": "comparison with independently recorded dense historical price paths",
        "episodes": len(comparisons),
        "mfe_correlation": pearson(
            [row[0] for row in comparisons], [row[1] for row in comparisons]
        ),
        "mfe_median_absolute_difference": median(
            abs(row[0] - row[1]) for row in comparisons
        ) if comparisons else None,
        "terminal_return_correlation": pearson(
            [row[2] for row in comparisons], [row[3] for row in comparisons]
        ),
        "terminal_return_median_absolute_difference": median(
            abs(row[2] - row[3]) for row in comparisons
        ) if comparisons else None,
    }


def materialize(output: Path, plan: dict[str, Any], episodes_path: Path) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for raw_window in plan["windows"]:
        path = output / "windows" / f"{int(raw_window['id']):06d}.json"
        compacted = json.loads(path.read_text())
        rows.extend(compacted["episodes"])
    rows.sort(key=lambda row: row["candidate_episode_id"])
    for row in rows:
        baseline = row.get("baseline")
        reliable_baseline = (
            baseline is None
            or baseline.get("method")
            == "last_decoded_swap_during_four_minute_observation"
        )
        row["model_ready"] = bool(
            row["metrics"]["available"]
            and row["price_quality"]["status"] == "trusted"
            and reliable_baseline
        )
    write_jsonl(output / "episodes.jsonl", rows)
    write_jsonl(output / "eligible_trusted_outcomes.jsonl", (row for row in rows if row["model_ready"]))
    write_jsonl(output / "model_ready_outcomes.jsonl", (row for row in rows if row["model_ready"]))
    write_jsonl(
        output / "quarantined_outcomes.jsonl",
        (row for row in rows if row["price_quality"]["status"] == "quarantined"),
    )
    available = [row for row in rows if row["metrics"]["available"]]
    eligible = [row for row in rows if row["current_gate"]["qualifies"]]
    eligible_available = [row for row in eligible if row["metrics"]["available"]]
    trusted = [row for row in rows if row["price_quality"]["status"] == "trusted"]
    model_ready = [row for row in rows if row["model_ready"]]
    model_ready_current_gate = [
        row for row in model_ready if row["current_gate"]["qualifies"]
    ]
    mfes = [float(row["metrics"]["mfe"]) for row in model_ready]
    terminal = [float(row["metrics"]["terminal_return"]) for row in model_ready]
    summary = {
        "schema_version": "entry-evaluation-historical-audit-v2",
        "planned_fetch_windows": len(plan["windows"]),
        "resolved_episode_windows": plan["episode_windows"],
        "unresolved_episodes": plan["unresolved_episodes"],
        "unresolved_mints": plan["unresolved_mints"],
        "compacted_episodes": len(rows),
        "episodes_with_price": len(available),
        "episodes_without_price": len(rows) - len(available),
        "current_gate_eligible": len(eligible),
        "current_gate_eligible_with_price": len(eligible_available),
        "current_gate_eligible_without_price": len(eligible) - len(eligible_available),
        "trusted_protocol_episodes": len(trusted),
        "model_ready_outcomes": len(model_ready),
        "model_ready_current_gate_outcomes": len(model_ready_current_gate),
        "model_ready_eligible_outcomes": len(model_ready),
        "quarantined_protocol_episodes": len(rows) - len(trusted),
        "quarantine_reason": "unsupported historical price decoder outside PumpSwap/WSOL",
        "exactly_30_bars": sum(len(row["bars"]) == 30 for row in rows),
        "serious_runners": sum(row["metrics"]["serious_runner"] is True for row in model_ready),
        "mfe": {
            "p10": quantile(mfes, 0.10),
            "p25": quantile(mfes, 0.25),
            "median": quantile(mfes, 0.50),
            "p75": quantile(mfes, 0.75),
            "p90": quantile(mfes, 0.90),
            "maximum": max(mfes) if mfes else None,
        },
        "terminal_return": {
            "p10": quantile(terminal, 0.10),
            "p25": quantile(terminal, 0.25),
            "median": quantile(terminal, 0.50),
            "p75": quantile(terminal, 0.75),
            "p90": quantile(terminal, 0.90),
            "maximum": max(terminal) if terminal else None,
        },
        "imputation": {
            "median_minutes": median([row["coverage"]["imputed_minutes"] for row in model_ready]) if model_ready else None,
            "episodes_with_all_minutes_traded": sum(row["coverage"]["minutes_with_swaps"] == 30 for row in model_ready),
        },
        "cross_source_validation": recorded_path_validation(rows, episodes_path),
    }
    atomic_json(output / "summary.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--episodes", type=Path, default=EPISODES)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    plan = json.loads((args.root / "plan.json").read_text())
    episodes = load_episodes(args.episodes)
    payloads = []
    for window in plan["windows"]:
        selected = [episodes[int(candidate_id)].__dict__ for candidate_id in window["candidate_ids"]]
        payloads.append((window, selected, str(args.root), str(args.output)))
    counts: Counter[str] = Counter()
    args.output.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(compact_window, payload) for payload in payloads]
        for index, future in enumerate(as_completed(futures), 1):
            result = future.result()
            counts[result["status"]] += 1
            if index % 100 == 0:
                print(json.dumps({"finished": index, "total": len(futures), "counts": dict(counts)}), flush=True)
    summary = materialize(args.output, plan, args.episodes)
    print(json.dumps(summary, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
