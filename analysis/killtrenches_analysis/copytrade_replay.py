from __future__ import annotations

import argparse
import csv
import json
import math
import sqlite3
import ssl
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any

import zstandard

from .wallet_history import USDC, WSOL, account_key


PUMP_AMM = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
INFRASTRUCTURE = {
    "ComputeBudget111111111111111111111111111111",
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
    "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL",
    "11111111111111111111111111111111",
}


@dataclass(frozen=True)
class State:
    ordinal: int
    slot: int
    transaction_index: int
    block_time: int
    token_reserve: int
    quote_reserve: int


@dataclass(frozen=True)
class ExitRule:
    name: str
    take_profit: float | None
    stop_loss: float
    max_seconds: int
    trail_arm: float | None = None
    trail_width: float | None = None
    source_sell: bool = False


RULES = (
    ExitRule("tp10_sl8_30s", 0.10, -0.08, 30),
    ExitRule("tp15_sl8_60s", 0.15, -0.08, 60),
    ExitRule("trail10_arm10_sl8_120s", None, -0.08, 120, 0.10, 0.10),
    ExitRule("source_sell_sl8_300s", None, -0.08, 300, source_sell=True),
)


def programs(transaction: dict[str, Any]) -> set[str]:
    keys = [account_key(entry) for entry in transaction["transaction"]["message"]["accountKeys"]]
    found = set()
    groups = [transaction["transaction"]["message"].get("instructions") or []]
    groups += [group.get("instructions") or [] for group in transaction["meta"].get("innerInstructions") or []]
    for instructions in groups:
        for instruction in instructions:
            program = instruction.get("programId")
            if not program and "programIdIndex" in instruction:
                program = keys[int(instruction["programIdIndex"])]
            if program:
                found.add(program)
    return found


def balance(transaction: dict[str, Any], field: str, account: str) -> int | None:
    keys = [account_key(entry) for entry in transaction["transaction"]["message"]["accountKeys"]]
    try:
        index = keys.index(account)
    except ValueError:
        return None
    for item in transaction["meta"].get(field) or []:
        if int(item["accountIndex"]) == index:
            return int(item["uiTokenAmount"]["amount"])
    return None


def estimate_fee(source: dict[str, Any], candidate: sqlite3.Row) -> float:
    quote_pre = balance(source, "preTokenBalances", candidate["quote_vault"])
    quote_post = balance(source, "postTokenBalances", candidate["quote_vault"])
    if quote_pre is None or quote_post is None:
        return 0.01
    pool_net = quote_post - quote_pre
    spent = int(candidate["usdc_spent_raw"])
    if candidate["quote_mint"] == WSOL:
        spent = int(candidate["sol_spent_lamports"])
    if pool_net <= 0 or spent <= 0 or pool_net > spent:
        return 0.01
    return min(0.05, max(0.0, 1.0 - pool_net / spent))


def tape_states(connection: sqlite3.Connection, candidate: sqlite3.Row, decompressor) -> list[State]:
    states = []
    rows = connection.execute("""
        SELECT ordinal,slot,COALESCE(transaction_index,-1),block_time,raw_zstd
        FROM signal_tape_transactions
        WHERE source_signature=? AND wallet=? AND mint=? ORDER BY ordinal
    """, (candidate["signature"], candidate["wallet"], candidate["mint"]))
    for ordinal, slot, transaction_index, block_time, raw in rows:
        transaction = json.loads(decompressor.decompress(raw))
        token_pre = balance(transaction, "preTokenBalances", candidate["token_vault"])
        token_post = balance(transaction, "postTokenBalances", candidate["token_vault"])
        quote_pre = balance(transaction, "preTokenBalances", candidate["quote_vault"])
        quote_post = balance(transaction, "postTokenBalances", candidate["quote_vault"])
        if None in (token_pre, token_post, quote_pre, quote_post):
            continue
        token_delta = token_post - token_pre
        quote_delta = quote_post - quote_pre
        if token_delta == 0 or quote_delta == 0 or token_delta * quote_delta >= 0:
            continue
        if token_pre <= 0 or quote_pre <= 0:
            continue
        states.append(State(
            int(ordinal), int(slot), int(transaction_index), int(block_time),
            int(token_pre), int(quote_pre),
        ))
    return states


def coinbase_prices(start: int, end: int) -> list[tuple[int, float]]:
    query = urllib.parse.urlencode({
        "granularity": 3600,
        "start": __import__("datetime").datetime.fromtimestamp(start, __import__("datetime").timezone.utc).isoformat(),
        "end": __import__("datetime").datetime.fromtimestamp(end, __import__("datetime").timezone.utc).isoformat(),
    })
    request = urllib.request.Request(
        f"https://api.exchange.coinbase.com/products/SOL-USD/candles?{query}",
        headers={"User-Agent": "kill-trenches-research/1.0"},
    )
    with urllib.request.urlopen(
        request, timeout=30, context=ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    ) as response:
        candles = json.load(response)
    return sorted((int(item[0]), float(item[4])) for item in candles)


def nearest_price(prices: list[tuple[int, float]], timestamp: int) -> float:
    return min(prices, key=lambda item: abs(item[0] - timestamp))[1]


def quote_units(size_sol: float, quote_mint: str, sol_usd: float) -> int:
    return round(size_sol * 1e9) if quote_mint == WSOL else round(size_sol * sol_usd * 1e6)


def quote_to_sol(amount: float, quote_mint: str, sol_usd: float) -> float:
    return amount / 1e9 if quote_mint == WSOL else amount / 1e6 / sol_usd


def buy_fill(token_reserve: int, quote_reserve: int, quote_in: int, fee: float) -> float:
    effective = quote_in * (1.0 - fee)
    return token_reserve * effective / (quote_reserve + effective)


def sell_fill(token_reserve: int, quote_reserve: int, token_in: float, fee: float) -> float:
    effective = token_in * (1.0 - fee)
    return quote_reserve * effective / (token_reserve + effective)


def entry_state(states: list[State], candidate: sqlite3.Row, mode: str) -> State | None:
    if mode == "next_event":
        return states[0] if states else None
    if mode == "next_slot":
        return next((state for state in states if state.slot > candidate["slot"]), None)
    if mode == "one_second":
        return next((state for state in states if state.block_time >= candidate["block_time"] + 1), None)
    raise ValueError(mode)


def source_sell_time(connection: sqlite3.Connection, candidate: sqlite3.Row) -> int | None:
    row = connection.execute("""
        SELECT MIN(wt.block_time)
        FROM token_changes tc JOIN wallet_transactions wt
          ON wt.signature=tc.signature AND wt.wallet=tc.wallet
        WHERE tc.wallet=? AND tc.mint=? AND wt.block_time>? AND CAST(tc.delta_raw AS INTEGER)<0
    """, (candidate["wallet"], candidate["mint"], candidate["block_time"])).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def replay_one(
    candidate: sqlite3.Row,
    states: list[State],
    entry_mode: str,
    rule: ExitRule,
    size_sol: float,
    sol_usd: float,
    fee: float,
    source_sell: int | None,
    network_cost_sol: float,
) -> dict[str, Any] | None:
    entry = entry_state(states, candidate, entry_mode)
    if entry is None:
        return None
    quote_in = quote_units(size_sol, candidate["quote_mint"], sol_usd)
    tokens = buy_fill(entry.token_reserve, entry.quote_reserve, quote_in, fee)
    if tokens <= 0 or tokens >= entry.token_reserve:
        return None
    entry_impact = 1.0 - (tokens / quote_in) / (entry.token_reserve / entry.quote_reserve)
    path = [state for state in states if state.ordinal >= entry.ordinal]
    if not path:
        return None
    peak = -math.inf
    chosen = path[-1]
    reason = "tape_end"
    exit_sol = 0.0
    for state in path:
        quote_out = sell_fill(state.token_reserve, state.quote_reserve, tokens, fee)
        gross_sol = quote_to_sol(quote_out, candidate["quote_mint"], sol_usd)
        net_return = (gross_sol - network_cost_sol) / size_sol - 1.0
        peak = max(peak, net_return)
        chosen, exit_sol = state, gross_sol
        age = state.block_time - entry.block_time
        if net_return <= rule.stop_loss:
            reason = "stop_loss"
            break
        if rule.take_profit is not None and net_return >= rule.take_profit:
            reason = "take_profit"
            break
        if (
            rule.trail_arm is not None and peak >= rule.trail_arm
            and net_return <= peak - float(rule.trail_width)
        ):
            reason = "trailing_stop"
            break
        if rule.source_sell and source_sell is not None and state.block_time >= source_sell:
            reason = "source_sell"
            break
        if age >= rule.max_seconds:
            reason = "timeout"
            break
    pnl_sol = exit_sol - size_sol - network_cost_sol
    return {
        "source_signature": candidate["signature"],
        "wallet": candidate["wallet"],
        "label": candidate["label"],
        "cohort": candidate["cohort"],
        "mint": candidate["mint"],
        "entry_mode": entry_mode,
        "rule": rule.name,
        "size_sol": size_sol,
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


def summarize(outcomes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple, list[dict]] = defaultdict(list)
    for row in outcomes:
        grouped[(row["entry_mode"], row["rule"], row["size_sol"], row["cohort"])].append(row)
    summaries = []
    for key, rows in grouped.items():
        pnls = [row["pnl_sol"] for row in rows]
        returns = [row["return_pct"] for row in rows]
        concurrent = []
        points = sorted(
            [(row["entry_time"], 1) for row in rows] + [(row["exit_time"], -1) for row in rows],
            key=lambda item: (item[0], item[1]),
        )
        active = maximum = 0
        for _, delta in points:
            active += delta
            maximum = max(maximum, active)
        summaries.append({
            "entry_mode": key[0], "rule": key[1], "size_sol": key[2], "cohort": key[3],
            "trades": len(rows), "wins": sum(pnl > 0 for pnl in pnls),
            "win_rate_pct": 100 * sum(pnl > 0 for pnl in pnls) / len(rows),
            "total_pnl_sol": sum(pnls), "mean_return_pct": sum(returns) / len(rows),
            "median_return_pct": median(returns), "max_concurrent_trades": maximum,
            "max_concurrent_capital_sol": maximum * key[2],
            "median_entry_impact_pct": median(row["entry_impact_pct"] for row in rows),
        })
    return sorted(summaries, key=lambda row: row["total_pnl_sol"], reverse=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay Strategy 3 copy signals locally.")
    parser.add_argument("--database", type=Path, default=Path("data/strategy3_wallet_history_7d.sqlite"))
    parser.add_argument("--output", type=Path, default=Path("analysis/artifacts/strategy3_copytrade_7d"))
    parser.add_argument("--network-cost-sol", type=float, default=0.002)
    args = parser.parse_args()
    connection = sqlite3.connect(args.database)
    connection.row_factory = sqlite3.Row
    minimum, maximum = connection.execute("SELECT MIN(block_time),MAX(block_time) FROM replay_candidates").fetchone()
    prices = coinbase_prices(int(minimum) - 3600, int(maximum) + 3600)
    decompressor = zstandard.ZstdDecompressor()
    candidates = connection.execute("""
        SELECT c.*,w.label,b.sol_spent_lamports,b.usdc_spent_raw,t.raw_zstd
        FROM replay_candidates c JOIN wallets w ON w.address=c.wallet
        JOIN buy_signals b ON b.signature=c.signature AND b.wallet=c.wallet AND b.mint=c.mint
        JOIN transactions t USING(signature)
        ORDER BY c.block_time,c.slot,c.transaction_index
    """).fetchall()
    outcomes = []
    diagnostics = defaultdict(int)
    for index, candidate in enumerate(candidates, 1):
        source = json.loads(decompressor.decompress(candidate["raw_zstd"]))
        if PUMP_AMM not in programs(source):
            diagnostics["non_pump_amm_deferred"] += 1
            continue
        states = tape_states(connection, candidate, decompressor)
        if not states:
            diagnostics["no_swap_states"] += 1
            continue
        fee = estimate_fee(source, candidate)
        sol_usd = nearest_price(prices, candidate["block_time"])
        sell_time = source_sell_time(connection, candidate)
        for entry_mode in ("next_event", "next_slot", "one_second"):
            for rule in RULES:
                for size_sol in (0.5, 1.0, 1.5):
                    result = replay_one(
                        candidate, states, entry_mode, rule, size_sol, sol_usd, fee,
                        sell_time, args.network_cost_sol,
                    )
                    if result:
                        outcomes.append(result)
        diagnostics["pump_amm_replayed"] += 1
        if index % 200 == 0:
            print(f"[{index}/{len(candidates)}] outcomes={len(outcomes)}", flush=True)
    summaries = summarize(outcomes)
    args.output.mkdir(parents=True, exist_ok=True)
    for path, rows in ((args.output / "outcomes.csv", outcomes), (args.output / "summary.csv", summaries)):
        with path.open("w", newline="", encoding="utf-8") as handle:
            if rows:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader(); writer.writerows(rows)
    report = {
        "diagnostics": dict(diagnostics),
        "assumptions": {
            "position_sizes_sol": [0.5, 1.0, 1.5],
            "round_trip_network_cost_sol": args.network_cost_sol,
            "sol_usd_source": "Coinbase hourly SOL-USD candles",
            "pool_model": "PumpSwap constant-product vault reserves",
            "fee_model": "inferred per source trade from gross wallet spend versus pool quote inflow",
            "exact_200ms_vs_500ms": "not identifiable historically; entry modes are next event, next slot, and one second",
        },
        "best_summary_rows": summaries[:30],
    }
    (args.output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    connection.close()


if __name__ == "__main__":
    main()
