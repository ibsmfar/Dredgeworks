from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from .db import connect_read_only
from .paper import (
    DEFAULT_WALLET,
    Candidate,
    PaperConfig,
    PricePoint,
    build_candidates,
    evaluate_candidate,
    latest_point_at_or_before,
)


@dataclass(frozen=True)
class EnrichedCandidate:
    base: Candidate
    recent_buy_count: int
    recent_sell_count: int
    visible_creator_sell_sol: float
    visible_creator_sells: tuple[tuple[int, float], ...]
    creator_prior_10k_hits: int
    creator_prior_15k_hits: int


@dataclass(frozen=True)
class DatasetSpec:
    name: str
    main_db: Path
    watcher_db: Path
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class RunnerResult:
    gross_return: float
    exit_reason: str
    entry_ms: int
    exit_ms: int
    entry_price: float
    exit_price: float


Selector = Callable[[EnrichedCandidate], bool]


def load_prior_outcomes(path: Path) -> dict[str, list[tuple[int, float]]]:
    raw = json.loads(path.read_text())
    history: dict[str, list[tuple[int, float]]] = defaultdict(list)
    for rows in raw.values():
        for row in rows:
            history[str(row["creator"])].append(
                (int(row["launch_ms"]), float(row["peak"]))
            )
    for creator in history:
        history[creator].sort()
    return history


def enrich_candidates(
    spec: DatasetSpec,
    candidates: list[Candidate],
    config: PaperConfig,
    prior_outcomes: dict[str, list[tuple[int, float]]],
) -> list[EnrichedCandidate]:
    by_mint: dict[str, list[tuple[int, str, bool, float]]] = defaultdict(list)
    selected = {candidate.mint for candidate in candidates}
    main = connect_read_only(spec.main_db)
    for mint in selected:
        for row in main.execute(
            """
            SELECT t.user, t.is_buy, t.quote_amount, r.observed_at_ms
            FROM trades t CROSS JOIN raw_transactions r ON r.signature = t.signature
            WHERE t.mint = ? AND r.observed_at_ms BETWEEN ? AND ?
            ORDER BY r.observed_at_ms, t.slot,
                     COALESCE(t.transaction_index, 999999), t.log_index
            """,
            (mint, spec.start_ms, spec.end_ms),
        ):
            by_mint[mint].append(
                (
                    int(row["observed_at_ms"]),
                    str(row["user"]),
                    bool(row["is_buy"]),
                    int(str(row["quote_amount"])) / 1_000_000_000,
                )
            )
    main.close()

    enriched: list[EnrichedCandidate] = []
    lookback_ms = round(config.activity_lookback_seconds * 1000)
    for candidate in candidates:
        signal_ms = max(
            candidate.wallet_buy_ms,
            candidate.launch_ms + round(config.decision_seconds * 1000),
        )
        recent_start = signal_ms - lookback_ms
        recent_buys = 0
        recent_sells = 0
        creator_sells = 0.0
        all_creator_sells: list[tuple[int, float]] = []
        for observed_ms, user, is_buy, quote_sol in by_mint[candidate.mint]:
            if user == candidate.creator and not is_buy:
                all_creator_sells.append((observed_ms, quote_sol))
            if observed_ms > signal_ms:
                continue
            if user == candidate.creator and not is_buy:
                creator_sells += quote_sol
            if user == config.target_wallet or observed_ms <= recent_start:
                continue
            if is_buy:
                recent_buys += 1
            else:
                recent_sells += 1

        prior_rows = [
            peak
            for launch_ms, peak in prior_outcomes.get(candidate.creator, [])
            if launch_ms < candidate.launch_ms
        ]
        enriched.append(
            EnrichedCandidate(
                base=candidate,
                recent_buy_count=recent_buys,
                recent_sell_count=recent_sells,
                visible_creator_sell_sol=creator_sells,
                visible_creator_sells=tuple(all_creator_sells),
                creator_prior_10k_hits=sum(peak >= 10_000 for peak in prior_rows),
                creator_prior_15k_hits=sum(peak >= 15_000 for peak in prior_rows),
            )
        )
    return enriched


def selectors() -> dict[str, Selector]:
    live = lambda row: row.recent_buy_count > 0
    dense = lambda row: (
        live(row)
        and row.base.first_second_volume_sol >= 3.0
        and row.base.first_second_wallets >= 3
    )
    proven_10k = lambda row: live(row) and row.creator_prior_10k_hits > 0
    low_visible_extraction = lambda row: (
        live(row)
        and row.base.target_remaining_fraction >= 0.75
        and row.visible_creator_sell_sol <= 0.10
    )
    return {
        "A_wallet_only": lambda _row: True,
        "B_live_buy": live,
        "C_dense_flow": dense,
        "D10_prior_10k_deployer": proven_10k,
        "D15_history_only": lambda row: row.creator_prior_15k_hits > 0,
        "D15_prior_15k_deployer": lambda row: (
            live(row) and row.creator_prior_15k_hits > 0
        ),
        "E_low_visible_extraction": low_visible_extraction,
        "F_confluence": lambda row: (
            dense(row)
            and proven_10k(row)
            and low_visible_extraction(row)
        ),
    }


def summarize_returns(returns: list[float], cost_rate: float) -> dict[str, float | int]:
    net = [value - cost_rate for value in returns]
    gains = sum(value for value in net if value > 0)
    losses = -sum(value for value in net if value < 0)
    return {
        "trades": len(net),
        "win_rate": sum(value > 0 for value in net) / len(net) if net else 0.0,
        "mean_net_return": statistics.fmean(net) if net else 0.0,
        "median_net_return": statistics.median(net) if net else 0.0,
        "profit_factor": gains / losses if losses > 0 else (999.0 if gains > 0 else 0.0),
        "worst_net_return": min(net) if net else 0.0,
    }


def run_cell(
    enriched: list[EnrichedCandidate],
    points: dict[str, list[PricePoint]],
    selector: Selector,
    config: PaperConfig,
    end_ms: int,
) -> list[tuple[int, float]]:
    returns: list[tuple[int, float]] = []
    for row in enriched:
        if row.base.mayhem or not selector(row):
            continue
        signal_ms = max(
            row.base.wallet_buy_ms,
            row.base.launch_ms + round(config.decision_seconds * 1000),
        )
        required_until = signal_ms + round(
            (
                config.entry_latency_seconds
                + config.horizon_seconds
                + config.exit_latency_seconds
            )
            * 1000
        )
        if required_until > end_ms:
            continue
        trade = evaluate_candidate(row.base, points.get(row.base.mint, []), config, 1.0)
        if trade is not None:
            returns.append((row.base.launch_ms, trade.gross_return))
    return returns


def evaluate_runner(
    candidate: Candidate,
    points: list[PricePoint],
    config: PaperConfig,
    activation_return: float | None,
    trailing_drawdown: float | None,
) -> RunnerResult | None:
    """Replay an uncapped winner with a causal trailing exit.

    The trail is based only on points already observed. The eventual fill uses the
    state visible after exit latency, so a bundle unload can gap through both the
    hard stop and the trailing threshold.
    """
    signal_ms = max(
        candidate.wallet_buy_ms,
        candidate.launch_ms + round(config.decision_seconds * 1000),
    )
    entry_due_ms = signal_ms + round(config.entry_latency_seconds * 1000)
    entry = latest_point_at_or_before(points, entry_due_ms)
    if entry is None or entry.price <= 0 or entry.complete:
        return None

    peak_price = entry.price
    exit_signal_ms = entry_due_ms + round(config.horizon_seconds * 1000)
    exit_reason = "timeout"
    for point in points:
        if point.observed_at_ms <= entry_due_ms:
            continue
        if point.observed_at_ms > exit_signal_ms:
            break
        change = point.price / entry.price - 1.0
        if change <= -config.stop_loss:
            exit_signal_ms = point.observed_at_ms
            exit_reason = "hard_stop"
            break
        peak_price = max(peak_price, point.price)
        peak_return = peak_price / entry.price - 1.0
        if (
            activation_return is not None
            and trailing_drawdown is not None
            and peak_return >= activation_return
            and point.price / peak_price - 1.0 <= -trailing_drawdown
        ):
            exit_signal_ms = point.observed_at_ms
            exit_reason = "trailing_stop"
            break

    exit_due_ms = exit_signal_ms + round(config.exit_latency_seconds * 1000)
    exit_point = latest_point_at_or_before(points, exit_due_ms)
    if exit_point is None or exit_point.price <= 0:
        return None
    return RunnerResult(
        exit_point.price / entry.price - 1.0,
        exit_reason,
        entry_due_ms,
        exit_due_ms,
        entry.price,
        exit_point.price,
    )


def run_runner_cell(
    enriched: list[EnrichedCandidate],
    points: dict[str, list[PricePoint]],
    selector: Selector,
    config: PaperConfig,
    end_ms: int,
    activation_return: float | None,
    trailing_drawdown: float | None,
) -> list[tuple[int, float, str]]:
    returns: list[tuple[int, float, str]] = []
    for row in enriched:
        if row.base.mayhem or not selector(row):
            continue
        signal_ms = max(
            row.base.wallet_buy_ms,
            row.base.launch_ms + round(config.decision_seconds * 1000),
        )
        required_until = signal_ms + round(
            (
                config.entry_latency_seconds
                + config.horizon_seconds
                + config.exit_latency_seconds
            )
            * 1000
        )
        if required_until > end_ms:
            continue
        result = evaluate_runner(
            row.base,
            points.get(row.base.mint, []),
            config,
            activation_return,
            trailing_drawdown,
        )
        if result is not None:
            returns.append((row.base.launch_ms, result.gross_return, result.exit_reason))
    return returns


def parse_dataset(value: str) -> DatasetSpec:
    parts = value.split("|")
    if len(parts) != 5:
        raise argparse.ArgumentTypeError(
            "dataset must be NAME|MAIN_DB|WATCHER_DB|START_MS|END_MS"
        )
    return DatasetSpec(parts[0], Path(parts[1]), Path(parts[2]), int(parts[3]), int(parts[4]))


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        return
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def run(args: argparse.Namespace) -> dict[str, object]:
    args.output.mkdir(parents=True, exist_ok=True)
    prior = load_prior_outcomes(args.deployer_outcomes_json)
    all_rows: list[dict[str, object]] = []
    runner_rows: list[dict[str, object]] = []
    selector_counts: list[dict[str, object]] = []
    cached: dict[tuple[str, float], tuple[list[EnrichedCandidate], dict[str, list[PricePoint]]]] = {}

    for spec in args.dataset:
        for decision_seconds in (3.0, 5.0, 7.0):
            base_config = PaperConfig(
                decision_seconds=decision_seconds,
                activity_lookback_seconds=1.0,
                round_trip_cost_bps=0.0,
            )
            main = connect_read_only(spec.main_db)
            watcher = connect_read_only(spec.watcher_db)
            candidates, points = build_candidates(
                main, watcher, base_config, spec.start_ms, spec.end_ms
            )
            main.close()
            watcher.close()
            enriched = enrich_candidates(spec, candidates, base_config, prior)
            cached[(spec.name, decision_seconds)] = (enriched, points)
            for selector_name, selector in selectors().items():
                selector_counts.append(
                    {
                        "dataset": spec.name,
                        "decision_seconds": decision_seconds,
                        "selector": selector_name,
                        "candidates": len(candidates),
                        "selected": sum(
                            not row.base.mayhem and selector(row) for row in enriched
                        ),
                    }
                )

    exits = (
        ("tiny", 0.10, 0.10, 5.0),
        ("moderate", 0.15, 0.12, 10.0),
        ("patient", 0.20, 0.20, 30.0),
    )
    for spec in args.dataset:
        for decision_seconds in (3.0, 5.0, 7.0):
            enriched, points = cached[(spec.name, decision_seconds)]
            for selector_name, selector in selectors().items():
                for exit_name, take_profit, stop_loss, horizon in exits:
                    for latency in (0.25, 0.50, 1.0):
                        config = PaperConfig(
                            decision_seconds=decision_seconds,
                            activity_lookback_seconds=1.0,
                            entry_latency_seconds=latency,
                            exit_latency_seconds=latency,
                            horizon_seconds=horizon,
                            take_profit=take_profit,
                            stop_loss=stop_loss,
                            round_trip_cost_bps=0.0,
                        )
                        timestamped = run_cell(
                            enriched, points, selector, config, spec.end_ms
                        )
                        gross_returns = [value for _timestamp, value in timestamped]
                        midpoint = len(timestamped) // 2
                        splits = {
                            "all": gross_returns,
                            "early_half": [value for _timestamp, value in timestamped[:midpoint]],
                            "late_half": [value for _timestamp, value in timestamped[midpoint:]],
                        }
                        for split_name, split_returns in splits.items():
                            for cost_rate in (0.02, 0.04, 0.06):
                                row: dict[str, object] = {
                                    "dataset": spec.name,
                                    "decision_seconds": decision_seconds,
                                    "selector": selector_name,
                                    "exit": exit_name,
                                    "take_profit": take_profit,
                                    "stop_loss": stop_loss,
                                    "horizon_seconds": horizon,
                                    "latency_seconds": latency,
                                    "split": split_name,
                                    "cost_rate": cost_rate,
                                }
                                row.update(summarize_returns(split_returns, cost_rate))
                                all_rows.append(row)

    write_csv(args.output / "matrix.csv", all_rows)
    write_csv(args.output / "selector_counts.csv", selector_counts)

    runner_policies = (
        # name, activation, trail, hard stop, horizon
        ("time_runner_30s", None, None, 0.15, 30.0),
        ("trail_5pct", 0.10, 0.05, 0.12, 30.0),
        ("trail_10pct", 0.10, 0.10, 0.15, 30.0),
        ("trail_15pct_stop_8", 0.15, 0.15, 0.08, 60.0),
        ("trail_15pct_stop_2", 0.15, 0.15, 0.02, 60.0),
    )
    for spec in args.dataset:
        for decision_seconds in (3.0, 5.0, 7.0):
            enriched, points = cached[(spec.name, decision_seconds)]
            for selector_name, selector in selectors().items():
                for policy_name, activation, trail, stop_loss, horizon in runner_policies:
                    for latency in (0.25, 0.50, 1.0):
                        config = PaperConfig(
                            decision_seconds=decision_seconds,
                            activity_lookback_seconds=1.0,
                            entry_latency_seconds=latency,
                            exit_latency_seconds=latency,
                            horizon_seconds=horizon,
                            stop_loss=stop_loss,
                            round_trip_cost_bps=0.0,
                        )
                        timestamped = run_runner_cell(
                            enriched,
                            points,
                            selector,
                            config,
                            spec.end_ms,
                            activation,
                            trail,
                        )
                        gross_returns = [value for _timestamp, value, _reason in timestamped]
                        reasons: dict[str, int] = defaultdict(int)
                        for _timestamp, _value, reason in timestamped:
                            reasons[reason] += 1
                        midpoint = len(timestamped) // 2
                        splits = {
                            "all": gross_returns,
                            "early_half": [value for _timestamp, value, _reason in timestamped[:midpoint]],
                            "late_half": [value for _timestamp, value, _reason in timestamped[midpoint:]],
                        }
                        for split_name, split_returns in splits.items():
                            for cost_rate in (0.02, 0.04, 0.06):
                                row: dict[str, object] = {
                                    "dataset": spec.name,
                                    "decision_seconds": decision_seconds,
                                    "selector": selector_name,
                                    "runner_policy": policy_name,
                                    "activation_return": activation,
                                    "trailing_drawdown": trail,
                                    "stop_loss": stop_loss,
                                    "horizon_seconds": horizon,
                                    "latency_seconds": latency,
                                    "split": split_name,
                                    "cost_rate": cost_rate,
                                    "exit_reasons": json.dumps(reasons, sort_keys=True),
                                }
                                row.update(summarize_returns(split_returns, cost_rate))
                                runner_rows.append(row)
    write_csv(args.output / "runner_matrix.csv", runner_rows)

    # Rank only predeclared 5-second/250-ms cells. This avoids presenting every
    # searched cell as an independent discovery.
    headline = [
        row
        for row in all_rows
        if row["decision_seconds"] == 7.0
        and row["latency_seconds"] == 0.25
        and row["split"] == "all"
        and row["cost_rate"] == 0.04
    ]
    headline.sort(key=lambda row: (str(row["dataset"]), -float(row["mean_net_return"])))
    runner_headline = [
        row
        for row in runner_rows
        if row["decision_seconds"] == 5.0
        and row["selector"] == "D15_prior_15k_deployer"
        and row["runner_policy"] == "trail_15pct_stop_8"
        and row["latency_seconds"] == 1.0
        and row["split"] == "all"
        and row["cost_rate"] == 0.04
    ]
    report = {
        "method": {
            "signal": "2CQ buy observed, never inferred before its observed timestamp",
            "mayhem": "excluded in every arm",
            "entry_ages_seconds": [3, 5, 7],
            "round_trip_cost_sensitivity": [0.02, 0.04, 0.06],
            "latency_each_way_seconds": [0.25, 0.5, 1.0],
            "warning": "Discovery replay only; a winning cell requires forward paper validation.",
        },
        "headline_5s_250ms_4pct": headline,
        "runner_candidate_7s_1s_4pct": runner_headline,
    }
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Strategy 1 harvest-window replay matrix")
    parser.add_argument(
        "--dataset",
        type=parse_dataset,
        action="append",
        required=True,
        help="NAME|MAIN_DB|WATCHER_DB|START_MS|END_MS (repeatable)",
    )
    parser.add_argument("--deployer-outcomes-json", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args), indent=2))


if __name__ == "__main__":
    main()
