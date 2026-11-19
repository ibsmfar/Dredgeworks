#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable


DEFAULT_DBS = [
    "data/strategy4_helius_live_paper.sqlite",
    "data/strategy5_helius_live_paper.sqlite",
]

FORWARD_WINDOWS_SECONDS = [15, 30, 60, 120, 300]
HIT_THRESHOLDS_PCT = [4.0, 8.0, 10.0, 20.0, 50.0, 100.0]


@dataclass(frozen=True)
class PricePoint:
    observed_at: datetime
    price_usd: float
    side: str | None = None
    notional_usd: float = 0.0


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def clean_float(value: object) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def pct_return(current: float | None, base: float | None) -> float | None:
    if current is None or base is None or base <= 0:
        return None
    return (current / base - 1.0) * 100.0


def fmt(value: object) -> object:
    if isinstance(value, float):
        if not math.isfinite(value):
            return ""
        return f"{value:.10g}"
    if value is None:
        return ""
    return value


def table_exists(connection: sqlite3.Connection, table: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    return row is not None


def column_exists(connection: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row[1] == column for row in connection.execute(f"PRAGMA table_info({table})"))


def load_candidates(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    duplicate_filter = (
        "WHERE ce.duplicate_of_episode_id IS NULL "
        "AND ce.status != 'quarantined_obvious_churn'"
        if column_exists(connection, "candidate_episodes", "duplicate_of_episode_id")
        else "WHERE ce.status != 'quarantined_obvious_churn'"
    )
    query = f"""
        SELECT
            ce.*,
            ro.traders_5m,
            ro.organic_buyers_5m,
            ro.net_buyers_5m,
            ro.is_sus,
            ro.buy_organic_volume_5m_usd,
            ro.sell_organic_volume_5m_usd,
            ro.volume_change_5m_pct
        FROM candidate_episodes ce
        LEFT JOIN radar_pulses rp
            ON rp.run_id = ce.run_id AND rp.pulse = ce.promoted_pulse
        LEFT JOIN radar_observations ro
            ON ro.pulse_id = rp.id AND ro.mint = ce.mint
        {duplicate_filter}
        ORDER BY ce.run_id, ce.id
    """
    return list(connection.execute(query))


def exact_points(
    connection: sqlite3.Connection,
    run_id: int,
    mint: str,
    start: datetime,
    end: datetime,
) -> list[PricePoint]:
    if not table_exists(connection, "exact_flow_events"):
        return []
    rows = connection.execute(
        """
        SELECT observed_at, price_usd, side, notional_usd
        FROM exact_flow_events
        WHERE run_id = ?
          AND mint = ?
          AND observed_at >= ?
          AND observed_at <= ?
          AND price_usd > 0
        ORDER BY observed_at, id
        """,
        (run_id, mint, start.isoformat(), end.isoformat()),
    )
    return [
        PricePoint(
            observed_at=parse_time(str(row["observed_at"])),
            price_usd=float(row["price_usd"]),
            side=str(row["side"]),
            notional_usd=float(row["notional_usd"]),
        )
        for row in rows
    ]


def observation_points(
    connection: sqlite3.Connection,
    run_id: int,
    mint: str,
    start: datetime,
    end: datetime,
) -> list[PricePoint]:
    if not table_exists(connection, "coin_observations"):
        return []
    rows = connection.execute(
        """
        SELECT observed_at, price_usd
        FROM coin_observations
        WHERE run_id = ?
          AND mint = ?
          AND observed_at >= ?
          AND observed_at <= ?
          AND price_usd > 0
        ORDER BY observed_at, id
        """,
        (run_id, mint, start.isoformat(), end.isoformat()),
    )
    return [
        PricePoint(parse_time(str(row["observed_at"])), float(row["price_usd"]))
        for row in rows
    ]


def first_entry_eval(
    connection: sqlite3.Connection,
    run_id: int,
    mint: str,
    start: datetime,
) -> sqlite3.Row | None:
    if not table_exists(connection, "entry_evaluations"):
        return None
    return connection.execute(
        """
        SELECT *
        FROM entry_evaluations
        WHERE run_id = ?
          AND mint = ?
          AND observed_at >= ?
        ORDER BY observed_at, id
        LIMIT 1
        """,
        (run_id, mint, start.isoformat()),
    ).fetchone()


def price_at_or_before(points: list[PricePoint], cutoff: datetime) -> float | None:
    value: float | None = None
    for point in points:
        if point.observed_at <= cutoff:
            value = point.price_usd
        else:
            break
    return value


def max_return(points: Iterable[PricePoint], base_price: float | None) -> float | None:
    if base_price is None or base_price <= 0:
        return None
    best = None
    for point in points:
        value = pct_return(point.price_usd, base_price)
        if value is not None:
            best = value if best is None else max(best, value)
    return best


def max_drawdown(points: Iterable[PricePoint], base_price: float | None) -> float | None:
    if base_price is None or base_price <= 0:
        return None
    peak = base_price
    worst = 0.0
    for point in points:
        peak = max(peak, point.price_usd)
        if peak > 0:
            worst = min(worst, (point.price_usd / peak - 1.0) * 100.0)
    return worst


def seconds_to_hit(
    points: Iterable[PricePoint],
    base_price: float | None,
    threshold_pct: float,
    start: datetime,
) -> float | None:
    if base_price is None or base_price <= 0:
        return None
    for point in points:
        value = pct_return(point.price_usd, base_price)
        if value is not None and value >= threshold_pct:
            return (point.observed_at - start).total_seconds()
    return None


def flow_summary(points: list[PricePoint], start: datetime, seconds: int) -> dict[str, float]:
    end = start + timedelta(seconds=seconds)
    window = [point for point in points if point.observed_at <= end]
    buy_usd = sum(point.notional_usd for point in window if point.side == "buy")
    sell_usd = sum(point.notional_usd for point in window if point.side == "sell")
    tx_count = float(len(window))
    buy_count = float(sum(1 for point in window if point.side == "buy"))
    sell_count = float(sum(1 for point in window if point.side == "sell"))
    total = buy_usd + sell_usd
    return {
        f"fwd_{seconds}s_buy_usd": buy_usd,
        f"fwd_{seconds}s_sell_usd": sell_usd,
        f"fwd_{seconds}s_net_flow_usd": buy_usd - sell_usd,
        f"fwd_{seconds}s_buy_share": buy_usd / total if total > 0 else None,
        f"fwd_{seconds}s_tx_count": tx_count,
        f"fwd_{seconds}s_buy_count": buy_count,
        f"fwd_{seconds}s_sell_count": sell_count,
    }


def label_candidate(
    connection: sqlite3.Connection,
    db_label: str,
    candidate: sqlite3.Row,
    max_horizon_seconds: int,
) -> dict[str, object]:
    run_id = int(candidate["run_id"])
    mint = str(candidate["mint"])
    promoted_at = parse_time(str(candidate["promoted_at"]))
    eval_row = first_entry_eval(connection, run_id, mint, promoted_at)
    decision_at = promoted_at
    if eval_row is not None:
        decision_at = parse_time(str(eval_row["observed_at"]))
    end = decision_at + timedelta(seconds=max_horizon_seconds)

    points = exact_points(connection, run_id, mint, decision_at, end)
    label_source = "exact_flow"
    if not points:
        points = observation_points(connection, run_id, mint, decision_at, end)
        label_source = "coin_observations" if points else "none"

    base_price = clean_float(candidate["promoted_price_usd"])
    if base_price is None and points:
        base_price = points[0].price_usd

    row: dict[str, object] = {
        "source_db": db_label,
        "run_id": run_id,
        "candidate_id": int(candidate["id"]),
        "promotion_window": int(candidate["promotion_window"]),
        "mint": mint,
        "symbol": candidate["symbol"],
        "promoted_at": candidate["promoted_at"],
        "decision_at": decision_at.isoformat(),
        "decision_delay_s": (decision_at - promoted_at).total_seconds(),
        "status": candidate["status"],
        "label_source": label_source,
        "label_points": len(points),
        "promotion_rank": candidate["promotion_rank"],
        "promoted_price_usd": base_price,
        "promoted_mcap_usd": clean_float(candidate["promoted_mcap_usd"]),
        "promoted_liquidity_usd": clean_float(candidate["promoted_liquidity_usd"]),
        "promoted_volume_5m_usd": clean_float(candidate["promoted_volume_5m_usd"]),
        "promoted_buy_sell_ratio": clean_float(candidate["promoted_buy_sell_ratio"]),
        "promoted_price_change_5m_pct": clean_float(candidate["promoted_price_change_5m_pct"]),
        "traders_5m": clean_float(candidate["traders_5m"]),
        "organic_buyers_5m": clean_float(candidate["organic_buyers_5m"]),
        "net_buyers_5m": clean_float(candidate["net_buyers_5m"]),
        "is_sus": clean_float(candidate["is_sus"]),
        "buy_organic_volume_5m_usd": clean_float(candidate["buy_organic_volume_5m_usd"]),
        "sell_organic_volume_5m_usd": clean_float(candidate["sell_organic_volume_5m_usd"]),
        "volume_change_5m_pct": clean_float(candidate["volume_change_5m_pct"]),
        "observations": candidate["observations"],
        "qualifying_observations": candidate["qualifying_observations"],
    }

    if eval_row is not None:
        eval_at = parse_time(str(eval_row["observed_at"]))
        row.update(
            {
                "first_eval_delay_s": (eval_at - promoted_at).total_seconds(),
                "first_eval_qualifies": int(eval_row["qualifies"]),
                "first_eval_buy_usd": clean_float(eval_row["exact_buy_usd"]),
                "first_eval_sell_usd": clean_float(eval_row["exact_sell_usd"]),
                "first_eval_buy_share": clean_float(eval_row["buy_share"]),
                "first_eval_largest_buy_share": clean_float(eval_row["largest_buy_share"]),
                "first_eval_active_buckets": clean_float(eval_row["active_buckets"]),
                "first_eval_history_seconds": clean_float(eval_row["history_seconds"]),
                "first_eval_price_return_pct": clean_float(eval_row["price_return_pct"]),
                "first_eval_runup_from_low_pct": clean_float(eval_row["runup_from_low_pct"]),
                "first_eval_rejection_reasons": eval_row["rejection_reasons"],
            }
        )

    for seconds in FORWARD_WINDOWS_SECONDS:
        window_points = [
            point
            for point in points
            if point.observed_at <= decision_at + timedelta(seconds=seconds)
        ]
        row[f"return_{seconds}s_pct"] = pct_return(
            price_at_or_before(points, decision_at + timedelta(seconds=seconds)),
            base_price,
        )
        row[f"max_return_{seconds}s_pct"] = max_return(window_points, base_price)
        row[f"max_drawdown_{seconds}s_pct"] = max_drawdown(window_points, base_price)
        if label_source == "exact_flow":
            row.update(flow_summary(window_points, decision_at, seconds))

    for threshold in HIT_THRESHOLDS_PCT:
        column = str(threshold).rstrip("0").rstrip(".")
        hit_seconds = seconds_to_hit(points, base_price, threshold, decision_at)
        row[f"hit_{column}pct"] = int(hit_seconds is not None)
        row[f"time_to_{column}pct_s"] = hit_seconds

    dd_60 = row.get("max_drawdown_60s_pct")
    dd_300 = row.get("max_drawdown_300s_pct")
    row["rugged_60s"] = int(dd_60 is not None and float(dd_60) <= -50.0)
    row["rugged_300s"] = int(dd_300 is not None and float(dd_300) <= -50.0)
    return row


def write_csv(rows: list[dict[str, object]], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    columns: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                columns.append(key)
    with out_path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: fmt(row.get(key)) for key in columns})


def build_dataset(db_paths: list[Path], out_path: Path, max_horizon_seconds: int) -> None:
    rows: list[dict[str, object]] = []
    for db_path in db_paths:
        connection = sqlite3.connect(db_path)
        connection.row_factory = sqlite3.Row
        try:
            for candidate in load_candidates(connection):
                rows.append(
                    label_candidate(
                        connection,
                        db_path.stem,
                        candidate,
                        max_horizon_seconds,
                    )
                )
        finally:
            connection.close()
    write_csv(rows, out_path)
    distinct_mints = len({str(row["mint"]) for row in rows})
    exact_rows = sum(1 for row in rows if row["label_source"] == "exact_flow")
    print(f"wrote {len(rows)} candidate rows ({distinct_mints} distinct mints)")
    print(f"exact-flow labels: {exact_rows}; fallback/none: {len(rows) - exact_rows}")
    print(out_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build labeled S4/S5 candidate dataset.")
    parser.add_argument(
        "--db",
        action="append",
        dest="dbs",
        help="SQLite DB to include. Can be repeated. Defaults to current S4/S5 live DBs.",
    )
    parser.add_argument(
        "--out",
        default="ml_lab/out/candidate_labels.csv",
        help="Output CSV path.",
    )
    parser.add_argument(
        "--max-horizon-seconds",
        type=int,
        default=max(FORWARD_WINDOWS_SECONDS),
        help="Forward window to load from stored local data.",
    )
    args = parser.parse_args()

    dbs = [Path(value) for value in (args.dbs or DEFAULT_DBS)]
    missing = [str(path) for path in dbs if not path.exists()]
    if missing:
        raise SystemExit(f"missing DB(s): {', '.join(missing)}")
    build_dataset(dbs, Path(args.out), args.max_horizon_seconds)


if __name__ == "__main__":
    main()
