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
    EnrichedCandidate,
    enrich_candidates,
    load_prior_outcomes,
    parse_dataset,
    selectors,
)
from .paper import PaperConfig, PricePoint, build_candidates, latest_point_at_or_before


@dataclass(frozen=True)
class Variant:
    name: str
    trailing_drawdown: float
    full_take_profit: float | None
    partial_take_profit: float | None = None
    partial_fraction: float = 0.0
    exit_on_creator_sell: bool = False


@dataclass(frozen=True)
class VariantResult:
    gross_return: float
    exit_reason: str
    partial_taken: bool


VARIANTS = (
    Variant("trail_30_exit_2x", 0.30, 1.00),
    Variant("trail_30_exit_3x", 0.30, 2.00),
    Variant("principal_at_2x_remainder_3x", 0.30, 2.00, 1.00, 0.50),
    Variant("trail_30_exit_3x_creator_sell", 0.30, 2.00, exit_on_creator_sell=True),
    Variant(
        "principal_at_2x_remainder_3x_creator_sell",
        0.30,
        2.00,
        1.00,
        0.50,
        True,
    ),
)


def evaluate_variant(
    row: EnrichedCandidate,
    points: list[PricePoint],
    config: PaperConfig,
    variant: Variant,
) -> VariantResult | None:
    candidate = row.base
    signal_ms = max(
        candidate.wallet_buy_ms,
        candidate.launch_ms + round(config.decision_seconds * 1000),
    )
    entry_due_ms = signal_ms + round(config.entry_latency_seconds * 1000)
    entry = latest_point_at_or_before(points, entry_due_ms)
    if entry is None or entry.price <= 0 or entry.complete:
        return None

    creator_sell_times = [
        observed_ms
        for observed_ms, _quote_sol in row.visible_creator_sells
        if observed_ms > entry_due_ms
    ]
    creator_index = 0
    remaining = 1.0
    realized_return = 0.0
    partial_taken = False
    peak_price = entry.price
    ignore_until_ms = entry_due_ms
    exit_signal_ms = entry_due_ms + round(config.horizon_seconds * 1000)
    exit_reason = "timeout"

    for point in points:
        if point.observed_at_ms <= ignore_until_ms:
            continue
        if point.observed_at_ms > exit_signal_ms:
            break

        while (
            creator_index < len(creator_sell_times)
            and creator_sell_times[creator_index] < point.observed_at_ms
        ):
            creator_index += 1
        creator_sell_now = (
            creator_index < len(creator_sell_times)
            and creator_sell_times[creator_index] == point.observed_at_ms
        )
        change = point.price / entry.price - 1.0
        peak_price = max(peak_price, point.price)

        if change <= -config.stop_loss:
            exit_signal_ms = point.observed_at_ms
            exit_reason = "hard_stop"
            break
        if variant.exit_on_creator_sell and creator_sell_now:
            exit_signal_ms = point.observed_at_ms
            exit_reason = "creator_sell"
            break
        if (
            not partial_taken
            and variant.partial_take_profit is not None
            and change >= variant.partial_take_profit
        ):
            fill_ms = point.observed_at_ms + round(config.exit_latency_seconds * 1000)
            fill = latest_point_at_or_before(points, fill_ms)
            if fill is None or fill.price <= 0:
                return None
            realized_return += variant.partial_fraction * (fill.price / entry.price - 1.0)
            remaining -= variant.partial_fraction
            partial_taken = True
            ignore_until_ms = fill_ms
            continue
        if variant.full_take_profit is not None and change >= variant.full_take_profit:
            exit_signal_ms = point.observed_at_ms
            exit_reason = "take_profit"
            break
        if (
            peak_price / entry.price - 1.0 >= 0.15
            and point.price / peak_price - 1.0 <= -variant.trailing_drawdown
        ):
            exit_signal_ms = point.observed_at_ms
            exit_reason = "trailing_stop"
            break

    exit_due_ms = exit_signal_ms + round(config.exit_latency_seconds * 1000)
    exit_point = latest_point_at_or_before(points, exit_due_ms)
    if exit_point is None or exit_point.price <= 0:
        return None
    realized_return += remaining * (exit_point.price / entry.price - 1.0)
    return VariantResult(realized_return, exit_reason, partial_taken)


def summarize(results: list[VariantResult], cost_rate: float) -> dict[str, object]:
    net = [result.gross_return - cost_rate for result in results]
    gains = sum(value for value in net if value > 0)
    losses = -sum(value for value in net if value < 0)
    return {
        "trades": len(net),
        "total_return_units": sum(net),
        "mean_net_return": statistics.fmean(net) if net else 0.0,
        "median_net_return": statistics.median(net) if net else 0.0,
        "win_rate": sum(value > 0 for value in net) / len(net) if net else 0.0,
        "profit_factor": gains / losses if losses else (999.0 if gains else 0.0),
        "worst_net_return": min(net) if net else 0.0,
        "best_net_return": max(net) if net else 0.0,
        "partial_trades": sum(result.partial_taken for result in results),
        "exit_reasons": json.dumps(
            {
                reason: sum(result.exit_reason == reason for result in results)
                for reason in sorted({result.exit_reason for result in results})
            },
            sort_keys=True,
        ),
    }


def run(args: argparse.Namespace) -> list[dict[str, object]]:
    prior = load_prior_outcomes(args.deployer_outcomes_json)
    output: list[dict[str, object]] = []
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

    for spec in args.dataset:
        main = connect_read_only(spec.main_db)
        watcher = connect_read_only(spec.watcher_db)
        candidates, points = build_candidates(
            main, watcher, config, spec.start_ms, spec.end_ms
        )
        main.close()
        watcher.close()
        enriched = enrich_candidates(spec, candidates, config, prior)
        selected = [row for row in enriched if not row.base.mayhem and selector(row)]

        for variant in VARIANTS:
            results: list[VariantResult] = []
            for row in selected:
                signal_ms = max(
                    row.base.wallet_buy_ms,
                    row.base.launch_ms + round(config.decision_seconds * 1000),
                )
                if signal_ms + 62_000 > spec.end_ms:
                    continue
                result = evaluate_variant(row, points.get(row.base.mint, []), config, variant)
                if result is not None:
                    results.append(result)
            for cost_rate in (0.02, 0.04, 0.06):
                summary: dict[str, object] = {
                    "dataset": spec.name,
                    "variant": variant.name,
                    "cost_rate": cost_rate,
                }
                summary.update(summarize(results, cost_rate))
                output.append(summary)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(output[0]))
        writer.writeheader()
        writer.writerows(output)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="Strategy 1 runner-exit variants")
    parser.add_argument("--dataset", type=parse_dataset, action="append", required=True)
    parser.add_argument("--deployer-outcomes-json", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args), indent=2))


if __name__ == "__main__":
    main()
