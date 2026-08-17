from __future__ import annotations

import argparse
import csv
import json
import statistics
from dataclasses import dataclass
from pathlib import Path

from .db import connect_read_only
from .harvest_matrix import (
    DatasetSpec,
    evaluate_runner,
    enrich_candidates,
    load_prior_outcomes,
    parse_dataset,
    selectors,
)
from .paper import PaperConfig, build_candidates


@dataclass(frozen=True)
class ReservePoint:
    observed_at_ms: int
    quote_reserve_sol: float
    token_reserve_raw: float
    price: float


def reserve_points_for_mint(
    main,
    mint: str,
    launch_ms: int,
    end_ms: int,
) -> list[ReservePoint]:
    points: list[ReservePoint] = []
    launch = main.execute(
        """
        SELECT l.virtual_quote_reserves, l.virtual_token_reserves
        FROM launches l WHERE l.mint = ?
        """,
        (mint,),
    ).fetchone()
    if launch is not None:
        quote = int(str(launch["virtual_quote_reserves"])) / 1_000_000_000
        token = float(str(launch["virtual_token_reserves"]))
        if quote > 0 and token > 0:
            points.append(ReservePoint(launch_ms, quote, token, quote / token))

    for row in main.execute(
        """
        SELECT r.observed_at_ms, t.virtual_quote_reserves, t.virtual_token_reserves
        FROM trades t CROSS JOIN raw_transactions r ON r.signature = t.signature
        WHERE t.mint = ? AND r.observed_at_ms <= ?
        ORDER BY r.observed_at_ms, t.slot,
                 COALESCE(t.transaction_index, 999999), t.log_index
        """,
        (mint, end_ms),
    ):
        quote = int(str(row["virtual_quote_reserves"])) / 1_000_000_000
        token = float(str(row["virtual_token_reserves"]))
        if quote > 0 and token > 0:
            points.append(
                ReservePoint(int(row["observed_at_ms"]), quote, token, quote / token)
            )

    for row in main.execute(
        """
        SELECT observed_at_ms, virtual_quote_reserves, virtual_token_reserves
        FROM curve_snapshots
        WHERE mint = ? AND observed_at_ms <= ?
          AND virtual_quote_reserves IS NOT NULL
        ORDER BY observed_at_ms, slot
        """,
        (mint, end_ms),
    ):
        quote = int(str(row["virtual_quote_reserves"])) / 1_000_000_000
        token = float(str(row["virtual_token_reserves"]))
        if quote > 0 and token > 0:
            points.append(
                ReservePoint(int(row["observed_at_ms"]), quote, token, quote / token)
            )
    points.sort(key=lambda point: (point.observed_at_ms, point.price))
    return points


def matching_reserve_point(
    points: list[ReservePoint],
    at_ms: int,
    target_price: float,
) -> ReservePoint | None:
    eligible = [point for point in points if point.observed_at_ms <= at_ms]
    if not eligible:
        return None
    latest_ms = max(point.observed_at_ms for point in eligible)
    latest = [point for point in eligible if point.observed_at_ms == latest_ms]
    return min(latest, key=lambda point: abs(point.price - target_price))


def constant_product_round_trip(
    stake_sol: float,
    entry: ReservePoint,
    exit_point: ReservePoint,
    cost_rate: float,
) -> tuple[float, float, float]:
    entry_k = entry.quote_reserve_sol * entry.token_reserve_raw
    token_out = entry.token_reserve_raw - entry_k / (
        entry.quote_reserve_sol + stake_sol
    )
    exit_k = exit_point.quote_reserve_sol * exit_point.token_reserve_raw
    sol_out = exit_point.quote_reserve_sol - exit_k / (
        exit_point.token_reserve_raw + token_out
    )
    net_pnl_sol = sol_out - stake_sol - stake_sol * cost_rate
    net_return = net_pnl_sol / stake_sol
    entry_impact = stake_sol / entry.quote_reserve_sol
    exit_impact = token_out / exit_point.token_reserve_raw
    return net_return, entry_impact, exit_impact


def run(args: argparse.Namespace) -> list[dict[str, object]]:
    prior = load_prior_outcomes(args.deployer_outcomes_json)
    config = PaperConfig(
        decision_seconds=7.0,
        activity_lookback_seconds=1.0,
        entry_latency_seconds=1.0,
        exit_latency_seconds=1.0,
        horizon_seconds=60.0,
        stop_loss=0.08,
        round_trip_cost_bps=0.0,
    )
    selector = selectors()["D15_prior_15k_deployer"]
    observations: list[tuple[str, ReservePoint, ReservePoint]] = []

    for spec in args.dataset:
        main = connect_read_only(spec.main_db)
        watcher = connect_read_only(spec.watcher_db)
        candidates, price_points = build_candidates(
            main, watcher, config, spec.start_ms, spec.end_ms
        )
        watcher.close()
        enriched = enrich_candidates(spec, candidates, config, prior)
        for row in enriched:
            if row.base.mayhem or not selector(row):
                continue
            signal_ms = max(
                row.base.wallet_buy_ms,
                row.base.launch_ms + round(config.decision_seconds * 1000),
            )
            if signal_ms + 62_000 > spec.end_ms:
                continue
            result = evaluate_runner(
                row.base,
                price_points.get(row.base.mint, []),
                config,
                0.15,
                0.15,
            )
            if result is None:
                continue
            reserves = reserve_points_for_mint(
                main, row.base.mint, row.base.launch_ms, result.exit_ms
            )
            entry = matching_reserve_point(reserves, result.entry_ms, result.entry_price)
            exit_point = matching_reserve_point(
                reserves, result.exit_ms, result.exit_price
            )
            if entry is not None and exit_point is not None:
                observations.append((spec.name, entry, exit_point))
        main.close()

    rows: list[dict[str, object]] = []
    groups = ["all", *sorted({dataset for dataset, _entry, _exit in observations})]
    for group in groups:
        grouped = [
            (entry, exit_point)
            for dataset, entry, exit_point in observations
            if group == "all" or dataset == group
        ]
        for stake_sol in args.stake_sol:
            returns: list[float] = []
            entry_impacts: list[float] = []
            exit_impacts: list[float] = []
            for entry, exit_point in grouped:
                net_return, entry_impact, exit_impact = constant_product_round_trip(
                    stake_sol, entry, exit_point, args.cost_rate
                )
                returns.append(net_return)
                entry_impacts.append(entry_impact)
                exit_impacts.append(exit_impact)
            sorted_round_trip_impact = sorted(
                entry + exit for entry, exit in zip(entry_impacts, exit_impacts)
            )
            p90_index = min(
                len(sorted_round_trip_impact) - 1,
                int(0.90 * len(sorted_round_trip_impact)),
            )
            rows.append(
                {
                    "dataset": group,
                    "stake_sol": stake_sol,
                    "stake_usd": stake_sol * args.sol_usd,
                    "trades": len(returns),
                    "total_pnl_sol": stake_sol * sum(returns),
                    "total_pnl_usd": stake_sol * sum(returns) * args.sol_usd,
                    "mean_net_return": statistics.fmean(returns),
                    "median_net_return": statistics.median(returns),
                    "mean_round_trip_impact": statistics.fmean(
                        entry + exit for entry, exit in zip(entry_impacts, exit_impacts)
                    ),
                    "p90_round_trip_impact": sorted_round_trip_impact[p90_index],
                    "max_entry_reserve_fraction": max(entry_impacts),
                    "max_exit_reserve_fraction": max(exit_impacts),
                }
            )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Size and curve-impact sweep")
    parser.add_argument("--dataset", type=parse_dataset, action="append", required=True)
    parser.add_argument("--deployer-outcomes-json", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cost-rate", type=float, default=0.04)
    parser.add_argument("--sol-usd", type=float, default=77.97)
    parser.add_argument(
        "--stake-sol",
        type=float,
        nargs="+",
        default=(0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 1.0),
    )
    args = parser.parse_args()
    print(json.dumps(run(args), indent=2))


if __name__ == "__main__":
    main()
