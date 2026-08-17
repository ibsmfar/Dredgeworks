from __future__ import annotations

import argparse
import csv
import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Any

import zstandard

from .copytrade_replay import ExitRule, PUMP_AMM, estimate_fee, programs, replay_one, tape_states
from .runitbackghost_first_buy_experiments import source_buy_sol


SOL_USD = 78.0
NETWORK_COST_SOL = 0.002
RULES = {
    "tp30": ExitRule("tp30_sl8_120s", 0.30, -0.08, 120),
    "trail8": ExitRule("trail8_sl8_300s", None, -0.08, 300, 0.0, 0.08),
}
CONFIGS = {
    "runitbackghost": [("trail8", 0.5)],
    "frankdegod": [("tp30", 5.0)],
    "solstice": [
        (rule, threshold)
        for rule in ("tp30", "trail8")
        for threshold in (0.0, 0.5, 1.0, 2.0, 3.0, 5.0, 10.0)
    ],
}


def drawdown(rows: list[dict[str, Any]]) -> float:
    equity = peak = worst = 0.0
    for row in sorted(rows, key=lambda item: (item["source_time"], item["source_signature"])):
        equity += float(row["pnl_sol"])
        peak = max(peak, equity)
        worst = min(worst, equity - peak)
    return worst


def summarize(rows: list[dict[str, Any]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[tuple(row[key] for key in keys)].append(row)
    output = []
    for values, group in groups.items():
        pnls = [float(row["pnl_sol"]) for row in group]
        returns = [float(row["return_pct"]) for row in group]
        gains = sum(value for value in pnls if value > 0)
        losses = -sum(value for value in pnls if value < 0)
        points = sorted(
            [(int(row["entry_time"]), 1) for row in group]
            + [(int(row["exit_time"]), -1) for row in group],
            key=lambda item: (item[0], item[1]),
        )
        active = maximum = 0
        for _, delta in points:
            active += delta
            maximum = max(maximum, active)
        output.append({
            **dict(zip(keys, values)),
            "trades": len(group),
            "wins": sum(value > 0 for value in pnls),
            "win_rate_pct": 100 * sum(value > 0 for value in pnls) / len(group),
            "total_pnl_sol": sum(pnls),
            "mean_return_pct": sum(returns) / len(group),
            "median_return_pct": median(returns),
            "profit_factor": gains / losses if losses else None,
            "max_drawdown_sol": drawdown(group),
            "max_concurrent_trades": maximum,
            "median_source_buy_sol": median(float(row["source_buy_sol"]) for row in group),
            "median_entry_impact_pct": median(float(row["entry_impact_pct"]) for row in group),
        })
    return sorted(output, key=lambda row: row["total_pnl_sol"], reverse=True)


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        if rows:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Focused 50-day Strategy 3 validation.")
    parser.add_argument("--database", type=Path, default=Path("data/strategy3_wallet_history_50d.sqlite"))
    parser.add_argument("--output", type=Path, default=Path("analysis/artifacts/strategy3_50d_backtest"))
    args = parser.parse_args()

    connection = sqlite3.connect(args.database)
    connection.row_factory = sqlite3.Row
    decompressor = zstandard.ZstdDecompressor()
    since, until = connection.execute("SELECT MIN(since_epoch),MAX(until_epoch) FROM runs").fetchone()
    midpoint = (int(since) + int(until)) // 2
    recent_cutoff = int(until) - 7 * 86_400
    candidates = connection.execute("""
        SELECT c.*,w.label,b.sol_spent_lamports,b.usdc_spent_raw,t.raw_zstd
        FROM replay_candidates c
        JOIN signal_tapes s
          ON s.signature=c.signature AND s.wallet=c.wallet AND s.mint=c.mint
        JOIN wallets w ON w.address=c.wallet
        JOIN buy_signals b
          ON b.signature=c.signature AND b.wallet=c.wallet AND b.mint=c.mint
        JOIN transactions t USING(signature)
        ORDER BY c.block_time,c.slot,c.transaction_index
    """).fetchall()
    outcomes: list[dict[str, Any]] = []
    diagnostics: dict[str, int] = defaultdict(int)
    for index, candidate in enumerate(candidates, 1):
        source = json.loads(decompressor.decompress(candidate["raw_zstd"]))
        if PUMP_AMM not in programs(source):
            diagnostics[f"{candidate['label']}_non_pump_deferred"] += 1
            continue
        states = tape_states(connection, candidate, decompressor)
        if not states:
            diagnostics[f"{candidate['label']}_no_states"] += 1
            continue
        buy_size = source_buy_sol(candidate, SOL_USD)
        fee = estimate_fee(source, candidate)
        for rule_name, threshold in CONFIGS[candidate["label"]]:
            if buy_size < threshold:
                continue
            result = replay_one(
                candidate, states, "next_slot", RULES[rule_name], 1.0,
                SOL_USD, fee, None, NETWORK_COST_SOL,
            )
            if result:
                result["source_buy_sol"] = buy_size
                result["source_size_threshold_sol"] = threshold
                result["period"] = "first_25d" if int(candidate["block_time"]) < midpoint else "last_25d"
                result["validation_period"] = (
                    "prior_43d" if int(candidate["block_time"]) < recent_cutoff else "recent_7d"
                )
                outcomes.append(result)
        diagnostics[f"{candidate['label']}_replayed"] += 1
        if index % 50 == 0:
            print(f"[{index}/{len(candidates)}] outcomes={len(outcomes)}", flush=True)

    summary = summarize(outcomes, ("label", "rule", "source_size_threshold_sol"))
    periods = summarize(outcomes, ("period", "label", "rule", "source_size_threshold_sol"))
    validation_periods = summarize(
        outcomes, ("validation_period", "label", "rule", "source_size_threshold_sol")
    )
    chosen = [
        row for row in outcomes
        if (row["label"], row["rule"], row["source_size_threshold_sol"])
        in {
            ("runitbackghost", "trail8_sl8_300s", 0.5),
            ("frankdegod", "tp30_sl8_120s", 5.0),
        }
    ]
    combined = summarize(chosen, ("period",)) + summarize(chosen, tuple())
    combined_validation = summarize(chosen, ("validation_period",))
    args.output.mkdir(parents=True, exist_ok=True)
    write_csv(args.output / "outcomes.csv", outcomes)
    write_csv(args.output / "summary.csv", summary)
    write_csv(args.output / "period_summary.csv", periods)
    write_csv(args.output / "validation_period_summary.csv", validation_periods)
    write_csv(args.output / "chosen_combined.csv", combined)
    write_csv(args.output / "chosen_combined_validation.csv", combined_validation)
    report = {
        "window_epoch": [since, until],
        "midpoint_epoch": midpoint,
        "recent_7d_cutoff_epoch": recent_cutoff,
        "assumptions": {
            "one_entry_per_wallet_mint_per_day": True,
            "entry": "next observed pool state in a later Solana slot",
            "copy_size_sol": 1.0,
            "round_trip_network_cost_sol": NETWORK_COST_SOL,
            "sol_usd": SOL_USD,
            "runitbackghost": "source buy >=0.5 SOL-equivalent; -8% hard stop; 8% trailing pullback; 300s timeout",
            "frankdegod": "source buy >=5 SOL-equivalent; +30% target; -8% hard stop; 120s timeout",
            "solstice": "unfiltered comparison of both established exits and source-size thresholds",
        },
        "diagnostics": dict(diagnostics),
        "summary": summary,
        "period_summary": periods,
        "validation_period_summary": validation_periods,
        "chosen_wallets_combined": combined,
        "chosen_wallets_combined_validation": combined_validation,
    }
    (args.output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
