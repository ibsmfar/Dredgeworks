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
    source_sell_time,
    tape_states,
)
from .wallet_history import WSOL


SOL_USD_FALLBACK = 78.0
NETWORK_COST_SOL = 0.002


RULES = (
    ExitRule("tp30_sl8_120s", 0.30, -0.08, 120),
    ExitRule("trail8_sl8_300s", None, -0.08, 300, 0.0, 0.08),
)


def quote_units_for_sol(size_sol: float, quote_mint: str, sol_usd: float) -> int:
    if quote_mint == WSOL:
        return round(size_sol * 1e9)
    return round(size_sol * sol_usd * 1e6)


def impact_for_size(candidate: sqlite3.Row, entry, size_sol: float, sol_usd: float, fee: float) -> float | None:
    quote_in = quote_units_for_sol(size_sol, candidate["quote_mint"], sol_usd)
    tokens = buy_fill(entry.token_reserve, entry.quote_reserve, quote_in, fee)
    if tokens <= 0 or tokens >= entry.token_reserve:
        return None
    return 1.0 - (tokens / quote_in) / (entry.token_reserve / entry.quote_reserve)


def dynamic_size(
    candidate: sqlite3.Row,
    entry,
    max_size_sol: float,
    sol_usd: float,
    fee: float,
    max_impact: float,
) -> float | None:
    lo, hi = 0.05, max_size_sol
    if impact_for_size(candidate, entry, lo, sol_usd, fee) is None:
        return None
    hi_impact = impact_for_size(candidate, entry, hi, sol_usd, fee)
    if hi_impact is not None and hi_impact <= max_impact:
        return hi
    for _ in range(24):
        mid = (lo + hi) / 2
        impact = impact_for_size(candidate, entry, mid, sol_usd, fee)
        if impact is not None and impact <= max_impact:
            lo = mid
        else:
            hi = mid
    return lo if lo >= 0.05 else None


def summarize(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(row["entry_mode"], row["rule"], row["size_label"])].append(row)
    output = []
    for key, group in grouped.items():
        pnls = [float(row["pnl_sol"]) for row in group]
        returns = [float(row["return_pct"]) for row in group]
        sizes = [float(row["size_sol"]) for row in group]
        output.append({
            "entry_mode": key[0],
            "rule": key[1],
            "size_label": key[2],
            "trades": len(group),
            "wins": sum(pnl > 0 for pnl in pnls),
            "win_rate_pct": 100 * sum(pnl > 0 for pnl in pnls) / len(group),
            "total_pnl_sol": sum(pnls),
            "mean_return_pct": sum(returns) / len(group),
            "median_return_pct": median(returns),
            "mean_size_sol": sum(sizes) / len(sizes),
            "median_size_sol": median(sizes),
            "median_entry_impact_pct": median(float(row["entry_impact_pct"]) for row in group),
        })
    return sorted(output, key=lambda row: row["total_pnl_sol"], reverse=True)


def episode_signatures(rows: list[dict[str, Any]], cooldown: int = 600) -> set[str]:
    sources = sorted(
        {(row["wallet"], row["mint"], row["source_signature"], row["source_time"]) for row in rows},
        key=lambda item: item[3],
    )
    last: dict[tuple[str, str], float] = {}
    keep = set()
    for wallet, mint, signature, timestamp in sources:
        if timestamp - last.get((wallet, mint), float("-inf")) >= cooldown:
            keep.add(signature)
        last[(wallet, mint)] = timestamp
    return keep


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        if rows:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, default=Path("data/strategy3_wallet_history_7d.sqlite"))
    parser.add_argument("--output", type=Path, default=Path("analysis/artifacts/runitbackghost_exit_size_experiments"))
    parser.add_argument("--sol-usd", type=float, default=SOL_USD_FALLBACK)
    args = parser.parse_args()

    connection = sqlite3.connect(args.database)
    connection.row_factory = sqlite3.Row
    decompressor = zstandard.ZstdDecompressor()
    candidates = connection.execute("""
        SELECT c.*,w.label,b.sol_spent_lamports,b.usdc_spent_raw,t.raw_zstd
        FROM replay_candidates c JOIN wallets w ON w.address=c.wallet
        JOIN buy_signals b ON b.signature=c.signature AND b.wallet=c.wallet AND b.mint=c.mint
        JOIN transactions t USING(signature)
        WHERE w.label='runitbackghost'
        ORDER BY c.block_time,c.slot,c.transaction_index
    """).fetchall()

    fixed_sizes = [1.0, 2.0, 4.0, 6.0, 8.0]
    dynamic_caps = [
        ("dyn_$300_impact2", 300 / args.sol_usd, 0.02),
        ("dyn_$500_impact2", 500 / args.sol_usd, 0.02),
        ("dyn_$300_impact3", 300 / args.sol_usd, 0.03),
        ("dyn_$500_impact3", 500 / args.sol_usd, 0.03),
    ]
    rows: list[dict[str, Any]] = []
    diagnostics = defaultdict(int)

    for candidate in candidates:
        source = json.loads(decompressor.decompress(candidate["raw_zstd"]))
        if PUMP_AMM not in programs(source):
            diagnostics["non_pump_amm_deferred"] += 1
            continue
        states = tape_states(connection, candidate, decompressor)
        if not states:
            diagnostics["no_swap_states"] += 1
            continue
        fee = estimate_fee(source, candidate)
        sell_time = source_sell_time(connection, candidate)
        for entry_mode in ("next_slot", "one_second"):
            entry = entry_state(states, candidate, entry_mode)
            if entry is None:
                diagnostics[f"no_entry_{entry_mode}"] += 1
                continue
            size_specs: list[tuple[str, float]] = [(f"fixed_{size:g}sol", size) for size in fixed_sizes]
            for label, cap_sol, max_impact in dynamic_caps:
                size = dynamic_size(candidate, entry, cap_sol, args.sol_usd, fee, max_impact)
                if size is not None:
                    size_specs.append((label, size))
            for size_label, size_sol in size_specs:
                for rule in RULES:
                    result = replay_one(
                        candidate, states, entry_mode, rule, size_sol, args.sol_usd, fee,
                        sell_time, NETWORK_COST_SOL,
                    )
                    if result:
                        result["size_label"] = size_label
                        rows.append(result)
        diagnostics["pump_amm_replayed"] += 1

    keep = episode_signatures(rows)
    episode_rows = [row for row in rows if row["source_signature"] in keep]
    summary = summarize(episode_rows)
    args.output.mkdir(parents=True, exist_ok=True)
    write_csv(args.output / "outcomes.csv", episode_rows)
    write_csv(args.output / "summary.csv", summary)
    report = {
        "diagnostics": dict(diagnostics),
        "assumptions": {
            "wallet": "runitbackghost",
            "cooldown_seconds": 600,
            "sol_usd": args.sol_usd,
            "network_cost_sol": NETWORK_COST_SOL,
            "entry_modes": ["next_slot", "one_second"],
            "fixed_sizes_sol": fixed_sizes,
            "dynamic_caps": dynamic_caps,
            "rules": [rule.name for rule in RULES],
        },
        "best_rows": summary[:20],
    }
    (args.output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
