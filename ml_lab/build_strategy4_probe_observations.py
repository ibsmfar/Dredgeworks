#!/usr/bin/env python3
"""Build Strategy 4 candidate episodes from the timestamps recorded live.

The contract is intentionally narrow:

* candidate_episodes.promoted_at is the observation start;
* the next four minutes contain detailed flow and market observations;
* the following thirty minutes contain price data only.

No later horizon is inspected and no outcome category is assigned here.
Coverage is measured explicitly so a truncated path cannot silently become a
negative example.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable


DEFAULT_DB = Path("data/strategy4_helius_live_paper.sqlite")
DEFAULT_OUTPUT = Path("data/entry_evaluation_model_v1/historical/live_candidate_episodes")
DEFAULT_RUNS = tuple(range(2, 34))
OBSERVATION_SECONDS = 4 * 60
OUTCOME_SECONDS = 30 * 60
OBSERVATION_BIN_SECONDS = 15
OUTCOME_BIN_SECONDS = 30


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def finite(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as handle:
            json.dump(value, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def atomic_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as handle:
            for row in rows:
                handle.write(json.dumps(row, sort_keys=True))
                handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def price_return(price: float | None, base: float | None) -> float | None:
    if price is None or base is None or base <= 0:
        return None
    return price / base - 1.0


def maximum_gap_seconds(start: datetime, end: datetime, points: list[datetime]) -> float | None:
    if not points:
        return None
    ordered = sorted(points)
    gaps = [(ordered[0] - start).total_seconds(), (end - ordered[-1]).total_seconds()]
    gaps.extend((right - left).total_seconds() for left, right in zip(ordered, ordered[1:]))
    return max(0.0, max(gaps))


def load_candidates(connection: sqlite3.Connection, runs: tuple[int, ...]) -> list[sqlite3.Row]:
    placeholders = ",".join("?" for _ in runs)
    candidate_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(candidate_episodes)")
    }
    duplicate_filter = (
        "AND duplicate_of_episode_id IS NULL"
        if "duplicate_of_episode_id" in candidate_columns
        else ""
    )
    return list(
        connection.execute(
            f"""
            SELECT *
            FROM candidate_episodes
            WHERE run_id IN ({placeholders})
              AND status != 'quarantined_obvious_churn'
              {duplicate_filter}
            ORDER BY promoted_at, id
            """,
            runs,
        )
    )


def query_rows(
    connection: sqlite3.Connection,
    table: str,
    columns: str,
    run_id: int,
    mint: str,
    start: datetime,
    end: datetime,
) -> list[sqlite3.Row]:
    return list(
        connection.execute(
            f"""
            SELECT {columns}
            FROM {table}
            WHERE run_id = ? AND mint = ?
              AND observed_at >= ? AND observed_at < ?
            ORDER BY observed_at, id
            """,
            (run_id, mint, iso(start), iso(end)),
        )
    )


def bin_exact_flow(rows: list[sqlite3.Row], start: datetime) -> list[dict[str, Any]]:
    bins: dict[int, dict[str, Any]] = {}
    for row in rows:
        observed_at = parse_time(str(row["observed_at"]))
        offset = max(0, int((observed_at - start).total_seconds()))
        index = min(OBSERVATION_SECONDS // OBSERVATION_BIN_SECONDS - 1, offset // OBSERVATION_BIN_SECONDS)
        bucket = bins.setdefault(
            index,
            {
                "start_offset_seconds": index * OBSERVATION_BIN_SECONDS,
                "transactions": 0,
                "buy_count": 0,
                "sell_count": 0,
                "buy_usd": 0.0,
                "sell_usd": 0.0,
                "open_price_usd": None,
                "high_price_usd": None,
                "low_price_usd": None,
                "close_price_usd": None,
            },
        )
        side = str(row["side"]).lower()
        notional = finite(row["notional_usd"]) or 0.0
        price = finite(row["price_usd"])
        bucket["transactions"] += 1
        if side == "buy":
            bucket["buy_count"] += 1
            bucket["buy_usd"] += notional
        else:
            bucket["sell_count"] += 1
            bucket["sell_usd"] += notional
        if price is not None and price > 0:
            bucket["open_price_usd"] = bucket["open_price_usd"] or price
            bucket["high_price_usd"] = price if bucket["high_price_usd"] is None else max(bucket["high_price_usd"], price)
            bucket["low_price_usd"] = price if bucket["low_price_usd"] is None else min(bucket["low_price_usd"], price)
            bucket["close_price_usd"] = price
    output = []
    for index in range(OBSERVATION_SECONDS // OBSERVATION_BIN_SECONDS):
        bucket = bins.get(
            index,
            {
                "start_offset_seconds": index * OBSERVATION_BIN_SECONDS,
                "transactions": 0,
                "buy_count": 0,
                "sell_count": 0,
                "buy_usd": 0.0,
                "sell_usd": 0.0,
                "open_price_usd": None,
                "high_price_usd": None,
                "low_price_usd": None,
                "close_price_usd": None,
            },
        )
        gross = bucket["buy_usd"] + bucket["sell_usd"]
        bucket["net_usd"] = bucket["buy_usd"] - bucket["sell_usd"]
        bucket["buy_share"] = bucket["buy_usd"] / gross if gross > 0 else None
        output.append(bucket)
    return output


def summarize_exact_flow(rows: list[sqlite3.Row], start: datetime) -> dict[str, Any]:
    buys = [row for row in rows if str(row["side"]).lower() == "buy"]
    sells = [row for row in rows if str(row["side"]).lower() != "buy"]
    buy_usd = sum(finite(row["notional_usd"]) or 0.0 for row in buys)
    sell_usd = sum(finite(row["notional_usd"]) or 0.0 for row in sells)
    notionals = [finite(row["notional_usd"]) or 0.0 for row in rows]
    prices = [value for row in rows if (value := finite(row["price_usd"])) is not None and value > 0]
    gross = buy_usd + sell_usd
    return {
        "transactions": len(rows),
        "buy_count": len(buys),
        "sell_count": len(sells),
        "buy_usd": buy_usd,
        "sell_usd": sell_usd,
        "net_usd": buy_usd - sell_usd,
        "buy_share": buy_usd / gross if gross > 0 else None,
        "largest_transaction_share": max(notionals) / gross if gross > 0 and notionals else None,
        "first_event_at": rows[0]["observed_at"] if rows else None,
        "last_event_at": rows[-1]["observed_at"] if rows else None,
        "open_price_usd": prices[0] if prices else None,
        "high_price_usd": max(prices) if prices else None,
        "low_price_usd": min(prices) if prices else None,
        "close_price_usd": prices[-1] if prices else None,
        "return": price_return(prices[-1], prices[0]) if prices else None,
        "bins_15s": bin_exact_flow(rows, start),
    }


def market_snapshots(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    columns = (
        "observed_at", "state", "qualifying", "price_usd", "mcap_usd", "liquidity_usd",
        "organic_score", "is_sus", "price_change_5m_pct", "volume_change_5m_pct",
        "buy_volume_5m_usd", "sell_volume_5m_usd", "buy_organic_volume_5m_usd",
        "sell_organic_volume_5m_usd", "traders_5m", "organic_buyers_5m", "net_buyers_5m",
    )
    return [{column: row[column] for column in columns} for row in rows]


def bin_price_points(points: list[tuple[datetime, float, str]], start: datetime) -> list[dict[str, Any]]:
    bins: dict[int, dict[str, Any]] = {}
    for observed_at, price, source in points:
        offset = max(0, int((observed_at - start).total_seconds()))
        index = min(OUTCOME_SECONDS // OUTCOME_BIN_SECONDS - 1, offset // OUTCOME_BIN_SECONDS)
        bucket = bins.setdefault(
            index,
            {
                "start_offset_seconds": index * OUTCOME_BIN_SECONDS,
                "open_price_usd": price,
                "high_price_usd": price,
                "low_price_usd": price,
                "close_price_usd": price,
                "points": 0,
                "sources": defaultdict(int),
            },
        )
        bucket["high_price_usd"] = max(bucket["high_price_usd"], price)
        bucket["low_price_usd"] = min(bucket["low_price_usd"], price)
        bucket["close_price_usd"] = price
        bucket["points"] += 1
        bucket["sources"][source] += 1
    output = []
    for index in sorted(bins):
        bucket = bins[index]
        bucket["sources"] = dict(bucket["sources"])
        output.append(bucket)
    return output


def build_episode(connection: sqlite3.Connection, candidate: sqlite3.Row) -> dict[str, Any]:
    run_id = int(candidate["run_id"])
    mint = str(candidate["mint"])
    start = parse_time(str(candidate["promoted_at"]))
    observation_end = start + timedelta(seconds=OBSERVATION_SECONDS)
    outcome_end = observation_end + timedelta(seconds=OUTCOME_SECONDS)

    exact = query_rows(
        connection, "exact_flow_events",
        "id, observed_at, side, price_usd, notional_usd",
        run_id, mint, start, observation_end,
    )
    workers = query_rows(
        connection, "worker_observations",
        "id, observed_at, state, qualifying, price_usd, mcap_usd, liquidity_usd, "
        "organic_score, is_sus, price_change_5m_pct, volume_change_5m_pct, "
        "buy_volume_5m_usd, sell_volume_5m_usd, buy_organic_volume_5m_usd, "
        "sell_organic_volume_5m_usd, traders_5m, organic_buyers_5m, net_buyers_5m",
        run_id, mint, start, observation_end,
    )
    observation_market = query_rows(
        connection, "coin_observations",
        "id, observed_at, source, price_usd, mcap_usd, liquidity_usd, "
        "buy_volume_5m_usd, sell_volume_5m_usd, price_change_5m_pct",
        run_id, mint, start, observation_end,
    )
    outcome_market = query_rows(
        connection, "coin_observations",
        "id, observed_at, source, price_usd",
        run_id, mint, observation_end, outcome_end,
    )
    outcome_exact = query_rows(
        connection, "exact_flow_events",
        "id, observed_at, side, price_usd, notional_usd",
        run_id, mint, observation_end, outcome_end,
    )

    base_candidates: list[tuple[datetime, float]] = []
    for row in observation_market:
        price = finite(row["price_usd"])
        if price is not None and price > 0:
            base_candidates.append((parse_time(str(row["observed_at"])), price))
    for row in exact:
        price = finite(row["price_usd"])
        if price is not None and price > 0:
            base_candidates.append((parse_time(str(row["observed_at"])), price))
    base_candidates.sort(key=lambda item: item[0])
    base_price = base_candidates[-1][1] if base_candidates else finite(candidate["promoted_price_usd"])

    price_points: list[tuple[datetime, float, str]] = []
    for row in outcome_market:
        price = finite(row["price_usd"])
        if price is not None and price > 0:
            price_points.append((parse_time(str(row["observed_at"])), price, str(row["source"])))
    for row in outcome_exact:
        price = finite(row["price_usd"])
        if price is not None and price > 0:
            price_points.append((parse_time(str(row["observed_at"])), price, "exact_flow"))
    price_points.sort(key=lambda item: item[0])
    prices = [point[1] for point in price_points]
    peak_index = max(range(len(prices)), key=prices.__getitem__) if prices else None
    last_at = price_points[-1][0] if price_points else None
    endpoint_shortfall = max(0.0, (outcome_end - last_at).total_seconds()) if last_at else None

    observation_last_candidates = [item[0] for item in base_candidates]
    observation_shortfall = (
        max(0.0, (observation_end - observation_last_candidates[-1]).total_seconds())
        if observation_last_candidates else None
    )
    observation_max_gap = maximum_gap_seconds(start, observation_end, observation_last_candidates)
    outcome_max_gap = maximum_gap_seconds(
        observation_end, outcome_end, [point[0] for point in price_points]
    )

    return {
        "schema_version": "strategy4-recorded-candidate-observation-v1",
        "candidate": {
            "id": int(candidate["id"]),
            "run_id": run_id,
            "promotion_window": int(candidate["promotion_window"]),
            "mint": mint,
            "symbol": candidate["symbol"],
            "status": candidate["status"],
            "seen_at": iso(start),
            "promotion_rank": int(candidate["promotion_rank"]),
            "price_usd": finite(candidate["promoted_price_usd"]),
            "mcap_usd": finite(candidate["promoted_mcap_usd"]),
            "liquidity_usd": finite(candidate["promoted_liquidity_usd"]),
            "volume_5m_usd": finite(candidate["promoted_volume_5m_usd"]),
            "buy_sell_ratio": finite(candidate["promoted_buy_sell_ratio"]),
            "price_change_5m_pct": finite(candidate["promoted_price_change_5m_pct"]),
        },
        "observation": {
            "start": iso(start),
            "end": iso(observation_end),
            "duration_seconds": OBSERVATION_SECONDS,
            "endpoint_shortfall_seconds": observation_shortfall,
            "endpoint_within_60s": observation_shortfall is not None and observation_shortfall <= 60.0,
            "maximum_price_gap_seconds": observation_max_gap,
            "exact_flow": summarize_exact_flow(exact, start),
            "market_snapshots": market_snapshots(workers),
            "coin_observation_points": len(observation_market),
        },
        "outcome": {
            "start": iso(observation_end),
            "end": iso(outcome_end),
            "duration_seconds": OUTCOME_SECONDS,
            "price_only": True,
            "base_price_usd": base_price,
            "points": len(price_points),
            "first_point_at": iso(price_points[0][0]) if price_points else None,
            "last_point_at": iso(last_at) if last_at else None,
            "endpoint_shortfall_seconds": endpoint_shortfall,
            "endpoint_within_60s": endpoint_shortfall is not None and endpoint_shortfall <= 60.0,
            "endpoint_within_5m": endpoint_shortfall is not None and endpoint_shortfall <= 300.0,
            "maximum_price_gap_seconds": outcome_max_gap,
            "maximum_price_gap_within_5m": outcome_max_gap is not None and outcome_max_gap <= 300.0,
            "peak_price_usd": max(prices) if prices else None,
            "low_price_usd": min(prices) if prices else None,
            "terminal_price_usd": prices[-1] if prices else None,
            "mfe": price_return(max(prices), base_price) if prices else None,
            "mae": price_return(min(prices), base_price) if prices else None,
            "terminal_return": price_return(prices[-1], base_price) if prices else None,
            "seconds_to_peak": (
                (price_points[peak_index][0] - observation_end).total_seconds()
                if peak_index is not None else None
            ),
            "bins_30s": bin_price_points(price_points, observation_end),
        },
    }


def build(connection: sqlite3.Connection, runs: tuple[int, ...]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    candidates = load_candidates(connection, runs)
    episodes = [build_episode(connection, candidate) for candidate in candidates]
    summary = {
        "schema_version": "strategy4-recorded-candidate-observation-summary-v1",
        "source": str(DEFAULT_DB),
        "runs": list(runs),
        "candidates": len(episodes),
        "distinct_mints": len({episode["candidate"]["mint"] for episode in episodes}),
        "observation_endpoint_within_60s": sum(bool(episode["observation"]["endpoint_within_60s"]) for episode in episodes),
        "with_exact_flow": sum(episode["observation"]["exact_flow"]["transactions"] > 0 for episode in episodes),
        "outcome_with_price": sum(episode["outcome"]["points"] > 0 for episode in episodes),
        "outcome_endpoint_within_60s": sum(bool(episode["outcome"]["endpoint_within_60s"]) for episode in episodes),
        "outcome_endpoint_within_5m": sum(bool(episode["outcome"]["endpoint_within_5m"]) for episode in episodes),
        "outcome_maximum_gap_within_5m": sum(bool(episode["outcome"]["maximum_price_gap_within_5m"]) for episode in episodes),
    }
    return episodes, summary


def parse_runs(value: str) -> tuple[int, ...]:
    runs = sorted({int(item.strip()) for item in value.split(",") if item.strip()})
    if not runs:
        raise argparse.ArgumentTypeError("at least one run id is required")
    return tuple(runs)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--runs", type=parse_runs, default=DEFAULT_RUNS)
    args = parser.parse_args()

    uri = f"file:{args.database.resolve()}?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    try:
        episodes, summary = build(connection, args.runs)
    finally:
        connection.close()
    atomic_jsonl(args.output / "episodes.jsonl", episodes)
    atomic_json(args.output / "summary.json", summary)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
