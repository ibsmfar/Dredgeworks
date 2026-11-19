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

from .copytrade_replay import (
    ExitRule,
    PUMP_AMM,
    buy_fill,
    entry_state,
    estimate_fee,
    programs,
    quote_to_sol,
    replay_one,
    sell_fill,
    tape_states,
)


SOL_USD_FALLBACK = 78.0
NETWORK_COST_SOL = 0.002


RULES = (
    ExitRule("tp30_sl8_120s", 0.30, -0.08, 120),
    ExitRule("trail8_sl8_300s", None, -0.08, 300, 0.0, 0.08),
    ExitRule("second_buy_or_tp30_sl8_120s", 0.30, -0.08, 120),
    ExitRule("second_buy_or_trail8_sl8_300s", None, -0.08, 300, 0.0, 0.08),
)


def source_buy_sol(candidate: sqlite3.Row, sol_usd: float) -> float:
    return float(candidate["sol_spent_lamports"]) / 1e9 + float(candidate["usdc_spent_raw"]) / 1e6 / sol_usd


def second_buy_time(connection: sqlite3.Connection, candidate: sqlite3.Row) -> int | None:
    row = connection.execute("""
        SELECT MIN(wt.block_time)
        FROM buy_signals b JOIN wallet_transactions wt
          ON wt.signature=b.signature AND wt.wallet=b.wallet
        WHERE b.wallet=? AND b.mint=? AND wt.block_time>=? AND b.signature<>?
    """, (candidate["wallet"], candidate["mint"], candidate["block_time"], candidate["signature"])).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def replay_with_optional_second_buy(
    candidate: sqlite3.Row,
    states,
    entry_mode: str,
    rule: ExitRule,
    size_sol: float,
    sol_usd: float,
    fee: float,
    second_buy: int | None,
) -> dict[str, Any] | None:
    if not rule.name.startswith("second_buy_or_"):
        return replay_one(candidate, states, entry_mode, rule, size_sol, sol_usd, fee, None, NETWORK_COST_SOL)

    entry = entry_state(states, candidate, entry_mode)
    if entry is None:
        return None
    quote_in = round(size_sol * 1e9) if candidate["quote_mint"].startswith("So111") else round(size_sol * sol_usd * 1e6)
    tokens = buy_fill(entry.token_reserve, entry.quote_reserve, quote_in, fee)
    if tokens <= 0 or tokens >= entry.token_reserve:
        return None
    entry_impact = 1.0 - (tokens / quote_in) / (entry.token_reserve / entry.quote_reserve)
    path = [state for state in states if state.ordinal >= entry.ordinal]
    if not path:
        return None

    peak = float("-inf")
    chosen = path[-1]
    exit_sol = 0.0
    reason = "tape_end"
    for state in path:
        quote_out = sell_fill(state.token_reserve, state.quote_reserve, tokens, fee)
        gross_sol = quote_to_sol(quote_out, candidate["quote_mint"], sol_usd)
        net_return = (gross_sol - NETWORK_COST_SOL) / size_sol - 1.0
        peak = max(peak, net_return)
        chosen, exit_sol = state, gross_sol
        age = state.block_time - entry.block_time
        if net_return <= rule.stop_loss:
            reason = "stop_loss"
            break
        if second_buy is not None and state.block_time >= second_buy:
            reason = "second_buy"
            break
        if rule.take_profit is not None and net_return >= rule.take_profit:
            reason = "take_profit"
            break
        if rule.trail_arm is not None and peak >= rule.trail_arm and net_return <= peak - float(rule.trail_width):
            reason = "trailing_stop"
            break
        if age >= rule.max_seconds:
            reason = "timeout"
            break
    pnl_sol = exit_sol - size_sol - NETWORK_COST_SOL
    return {
        "source_signature": candidate["signature"],
        "wallet": candidate["wallet"],
        "label": candidate["label"],
        "cohort": candidate["cohort"],
        "mint": candidate["mint"],
        "entry_mode": entry_mode,
        "rule": rule.name,
        "size_sol": size_sol,
        "source_buy_sol": source_buy_sol(candidate, sol_usd),
        "source_time": candidate["block_time"],
        "entry_time": entry.block_time,
        "exit_time": chosen.block_time,
        "entry_slot_delay": entry.slot - candidate["slot"],
        "entry_seconds_delay": entry.block_time - candidate["block_time"],
        "hold_seconds": max(0, chosen.block_time - entry.block_time),
        "fee_rate_estimate": fee,
        "entry_impact_pct": entry_impact * 100,
        "exit_reason": reason,
        "pnl_sol": pnl_sol,
        "return_pct": pnl_sol / size_sol * 100,
        "peak_return_pct": peak * 100,
    }


def summarize(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(row["entry_mode"], row["rule"], row["source_size_threshold_sol"])].append(row)
    output = []
    for key, group in grouped.items():
        pnls = [float(row["pnl_sol"]) for row in group]
        returns = [float(row["return_pct"]) for row in group]
        output.append({
            "entry_mode": key[0],
            "rule": key[1],
            "source_size_threshold_sol": key[2],
            "trades": len(group),
            "wins": sum(pnl > 0 for pnl in pnls),
            "win_rate_pct": 100 * sum(pnl > 0 for pnl in pnls) / len(group),
            "total_pnl_sol": sum(pnls),
            "mean_return_pct": sum(returns) / len(group),
            "median_return_pct": median(returns),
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
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, default=Path("data/strategy3_wallet_history_7d.sqlite"))
    parser.add_argument("--output", type=Path, default=Path("analysis/artifacts/runitbackghost_first_buy_experiments"))
    parser.add_argument("--sol-usd", type=float, default=SOL_USD_FALLBACK)
    parser.add_argument("--label", default="runitbackghost")
    parser.add_argument("--cooldown-seconds", type=int, default=86400)
    args = parser.parse_args()

    connection = sqlite3.connect(args.database)
    connection.row_factory = sqlite3.Row
    decompressor = zstandard.ZstdDecompressor()
    candidates = connection.execute("""
        SELECT c.*,w.label,b.sol_spent_lamports,b.usdc_spent_raw,t.raw_zstd
        FROM replay_candidates c JOIN wallets w ON w.address=c.wallet
        JOIN buy_signals b ON b.signature=c.signature AND b.wallet=c.wallet AND b.mint=c.mint
        JOIN transactions t USING(signature)
        WHERE w.label=?
        ORDER BY c.block_time,c.slot,c.transaction_index
    """, (args.label,)).fetchall()

    first_by_mint: dict[str, list[sqlite3.Row]] = defaultdict(list)
    last_by_mint: dict[str, int] = {}
    for candidate in candidates:
        last = last_by_mint.get(candidate["mint"], -10**18)
        if int(candidate["block_time"]) - last >= args.cooldown_seconds:
            first_by_mint[candidate["mint"]].append(candidate)
        last_by_mint[candidate["mint"]] = int(candidate["block_time"])

    thresholds = [0.0, 0.5, 1.0, 2.0, 3.0, 5.0, 10.0]
    rows: list[dict[str, Any]] = []
    diagnostics = defaultdict(int)
    for mint_candidates in first_by_mint.values():
        for candidate in mint_candidates:
            source = json.loads(decompressor.decompress(candidate["raw_zstd"]))
            if PUMP_AMM not in programs(source):
                diagnostics["non_pump_amm_deferred"] += 1
                continue
            states = tape_states(connection, candidate, decompressor)
            if not states:
                diagnostics["no_swap_states"] += 1
                continue
            fee = estimate_fee(source, candidate)
            second_buy = second_buy_time(connection, candidate)
            buy_size = source_buy_sol(candidate, args.sol_usd)
            for threshold in thresholds:
                if buy_size < threshold:
                    continue
                for entry_mode in ("next_slot", "one_second"):
                    for rule in RULES:
                        result = replay_with_optional_second_buy(
                            candidate, states, entry_mode, rule, 1.0, args.sol_usd, fee, second_buy
                        )
                        if result:
                            result["source_buy_sol"] = buy_size
                            result["source_size_threshold_sol"] = threshold
                            rows.append(result)
            diagnostics["pump_amm_replayed"] += 1

    summary = summarize(rows)
    args.output.mkdir(parents=True, exist_ok=True)
    write_csv(args.output / "outcomes.csv", rows)
    write_csv(args.output / "summary.csv", summary)
    report = {
        "diagnostics": dict(diagnostics),
        "assumptions": {
            "wallet": args.label,
            "first_buy_only": f"one entry max per mint per {args.cooldown_seconds} seconds",
            "copy_size_sol": 1.0,
            "source_size_thresholds_sol": thresholds,
            "network_cost_sol": NETWORK_COST_SOL,
            "sol_usd": args.sol_usd,
            "rules": [rule.name for rule in RULES],
        },
        "best_rows": summary[:24],
    }
    (args.output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
