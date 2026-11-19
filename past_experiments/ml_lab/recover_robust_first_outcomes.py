#!/usr/bin/env python3
"""Refetch robust four-minute flow and 30-minute outcomes for recovered coins.

Sub-dollar dust swaps remain counted as activity but cannot define the decision
price or future price path. This prevents tiny manipulated prints from creating
impossible return labels.
"""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backfill_daily import RpcClient
from backfill_strategy4_candidate_outcomes import (
    PAGE_LIMIT, CreditBudget, USDC, USDT, WSOL, atomic_json,
    decode_swap_with_reason, get_api_key, load_dotenv,
)
from build_strategy4_probe_observations import atomic_jsonl
from recover_first_observation_flow import EPISODES, epoch, load_jsonl


FLOW = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/"
    "first_observation_flow_recovery/dex_pool_second_pass/"
    "merged_recovered_observation_features.jsonl"
)
OUTPUT = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/"
    "robust_first_outcome_recovery"
)
MIN_MEANINGFUL_USD = 1.0


def weighted_median(values: list[tuple[float, float]]) -> float | None:
    selected = sorted((value, weight) for value, weight in values if value > 0 and weight > 0)
    if not selected:
        return None
    half = sum(weight for _, weight in selected) / 2.0
    running = 0.0
    for value, weight in selected:
        running += weight
        if running >= half:
            return value
    return selected[-1][0]


def fetch(
    episode: dict[str, Any], pool: str, quote: str, api_key: str, budget: CreditBudget
) -> dict[str, Any]:
    start = epoch(episode["observation"]["start"])
    decision = start + 240
    end = decision + 1800
    rpc = RpcClient(api_key, 45, 4)
    token: str | None = None
    pages = transactions = 0
    swaps = []
    reasons: Counter[str] = Counter()
    seen: set[str] = set()
    while True:
        options: dict[str, Any] = {
            "transactionDetails": "full", "sortOrder": "asc", "limit": PAGE_LIMIT,
            "commitment": "finalized", "encoding": "jsonParsed",
            "maxSupportedTransactionVersion": 0,
            "filters": {
                "blockTime": {"gte": start, "lt": end}, "status": "succeeded",
                "tokenTransfer": {"mint": episode["candidate"]["mint"]},
            },
        }
        if token:
            options["paginationToken"] = token
        budget.charge()
        result = rpc.call("getTransactionsForAddress", [pool, options]) or {}
        page = result.get("data") or []
        if not isinstance(page, list):
            raise RuntimeError("invalid Helius transaction page")
        pages += 1
        transactions += len(page)
        for transaction in page:
            swap, reason = decode_swap_with_reason(
                transaction, episode["candidate"]["mint"], pool, quote
            )
            if swap is None:
                reasons[reason] += 1
            elif swap.signature not in seen:
                seen.add(swap.signature)
                swaps.append(swap)
        token = result.get("paginationToken")
        del page, result
        if token is None:
            break
    swaps.sort(key=lambda swap: (swap.block_time, swap.slot, swap.signature))

    candidate_price = float(episode["candidate"].get("price_usd") or 0.0)
    observation_swaps = [swap for swap in swaps if start <= swap.block_time < decision]
    if quote in {USDC, USDT}:
        usd_per_quote = 1.0
    else:
        calibration = [
            (float(swap.execution_price_quote), float(swap.quote_amount))
            for swap in observation_swaps if swap.execution_price_quote > 0 and swap.quote_amount > 0
        ]
        representative_quote_price = weighted_median(calibration)
        usd_per_quote = (
            candidate_price / representative_quote_price
            if candidate_price > 0 and representative_quote_price
            else None
        )

    enriched = []
    for swap in swaps:
        notional = float(swap.quote_amount) * usd_per_quote if usd_per_quote else None
        price = float(swap.execution_price_quote) * usd_per_quote if usd_per_quote else None
        enriched.append((swap, notional, price))
    meaningful_observation = [
        row for row in enriched
        if start <= row[0].block_time < decision
        and row[1] is not None and row[1] >= MIN_MEANINGFUL_USD
        and row[2] is not None and row[2] > 0
    ]
    baseline_row = meaningful_observation[-1] if meaningful_observation else None
    baseline = float(baseline_row[2]) if baseline_row else None

    bins: list[list[tuple[Any, float, float]]] = [[] for _ in range(16)]
    for row in meaningful_observation:
        index = min(15, max(0, (row[0].block_time - start) // 15))
        bins[index].append(row)
    flow_bins = []
    for index, rows in enumerate(bins):
        buy = [row for row in rows if row[0].side == "buy"]
        sell = [row for row in rows if row[0].side == "sell"]
        buy_usd = sum(row[1] for row in buy)
        sell_usd = sum(row[1] for row in sell)
        prices = [row[2] for row in rows]
        gross = buy_usd + sell_usd
        flow_bins.append({
            "start_offset_seconds": index * 15,
            "transactions": len(rows), "buy_count": len(buy), "sell_count": len(sell),
            "buy_usd": buy_usd, "sell_usd": sell_usd,
            "net_usd": buy_usd - sell_usd,
            "buy_share": buy_usd / gross if gross > 0 else None,
            "open_price_usd": prices[0] if prices else None,
            "high_price_usd": max(prices) if prices else None,
            "low_price_usd": min(prices) if prices else None,
            "close_price_usd": prices[-1] if prices else None,
        })
    meaningful_notionals = [row[1] for row in meaningful_observation]
    meaningful_prices = [row[2] for row in meaningful_observation]
    buy_rows = [row for row in meaningful_observation if row[0].side == "buy"]
    sell_rows = [row for row in meaningful_observation if row[0].side == "sell"]
    buy_usd = sum(row[1] for row in buy_rows)
    sell_usd = sum(row[1] for row in sell_rows)
    gross = buy_usd + sell_usd
    exact_flow = {
        "transactions": len(meaningful_observation),
        "all_decoded_transactions": len(observation_swaps),
        "dust_transactions": len(observation_swaps) - len(meaningful_observation),
        "buy_count": len(buy_rows), "sell_count": len(sell_rows),
        "buy_usd": buy_usd, "sell_usd": sell_usd, "net_usd": buy_usd - sell_usd,
        "buy_share": buy_usd / gross if gross > 0 else None,
        "largest_transaction_share": max(meaningful_notionals) / gross if gross > 0 else None,
        "first_event_at": datetime.fromtimestamp(meaningful_observation[0][0].block_time, timezone.utc).isoformat() if meaningful_observation else None,
        "last_event_at": datetime.fromtimestamp(meaningful_observation[-1][0].block_time, timezone.utc).isoformat() if meaningful_observation else None,
        "open_price_usd": meaningful_prices[0] if meaningful_prices else None,
        "high_price_usd": max(meaningful_prices) if meaningful_prices else None,
        "low_price_usd": min(meaningful_prices) if meaningful_prices else None,
        "close_price_usd": meaningful_prices[-1] if meaningful_prices else None,
        "return": meaningful_prices[-1] / meaningful_prices[0] - 1.0 if meaningful_prices else None,
        "bins_15s": flow_bins,
    }

    minute_rows: list[list[tuple[Any, float, float]]] = [[] for _ in range(30)]
    for row in enriched:
        if (
            decision <= row[0].block_time < end
            and row[1] is not None and row[1] >= MIN_MEANINGFUL_USD
            and row[2] is not None and row[2] > 0
        ):
            minute_rows[(row[0].block_time - decision) // 60].append(row)
    bars = []
    last = baseline
    minutes_with_swaps = 0
    for minute, rows in enumerate(minute_rows):
        if rows:
            minutes_with_swaps += 1
            selected = weighted_median([(row[2], row[1]) for row in rows])
            last = selected if selected is not None else last
            prices = [row[2] for row in rows]
            bar = {
                "minute": minute,
                "open": prices[0], "high": max(prices), "low": min(prices),
                "close": prices[-1], "representative": selected,
                "swaps": len(rows), "imputed": False,
            }
        elif last is not None:
            bar = {
                "minute": minute, "open": last, "high": last, "low": last,
                "close": last, "representative": last, "swaps": 0, "imputed": True,
            }
        else:
            bar = None
        bars.append(bar)
    # Carry the representative close, not a lone extreme print, between minutes.
    last = baseline
    for bar in bars:
        if bar is None:
            continue
        if bar["swaps"] > 0:
            last = bar["representative"]
        elif last is not None:
            for field in ("open", "high", "low", "close", "representative"):
                bar[field] = last
    available = baseline is not None and all(bar is not None for bar in bars)
    if available:
        highs = [float(bar["high"]) for bar in bars]
        lows = [float(bar["low"]) for bar in bars]
        representatives = [float(bar["representative"]) for bar in bars]
        peak_minute = int(max(range(30), key=lambda index: highs[index]))
        metrics = {
            "available": True,
            "mfe": max(highs) / baseline - 1.0,
            "mae": min(lows) / baseline - 1.0,
            "terminal_return": representatives[-1] / baseline - 1.0,
            "peak_minute": peak_minute,
        }
        normalized = [{
            "minute": bar["minute"],
            "open_return": bar["open"] / baseline - 1.0,
            "high_return": bar["high"] / baseline - 1.0,
            "low_return": bar["low"] / baseline - 1.0,
            "close_return": bar["representative"] / baseline - 1.0,
            "swaps": bar["swaps"], "imputed": bar["imputed"],
        } for bar in bars]
    else:
        metrics = {"available": False, "mfe": None, "mae": None, "terminal_return": None, "peak_minute": None}
        normalized = [None] * 30
    return {
        "candidate_episode_id": int(episode["candidate"]["id"]),
        "run_id": int(episode["candidate"]["run_id"]),
        "mint": episode["candidate"]["mint"], "symbol": episode["candidate"].get("symbol"),
        "start_epoch": decision, "end_epoch_exclusive": end,
        "pool": pool, "quote_mint": quote, "usd_per_quote": usd_per_quote,
        "baseline": {
            "method": "last_at_least_one_dollar_swap_during_four_minute_observation" if baseline_row else None,
            "epoch": int(baseline_row[0].block_time) if baseline_row else None,
            "seconds_before_decision": decision - int(baseline_row[0].block_time) if baseline_row else None,
            "price_usd": baseline,
        },
        "minimum_meaningful_trade_usd": MIN_MEANINGFUL_USD,
        "helius_query_complete": True,
        "pages": pages, "transactions_examined": transactions,
        "decoded_swaps": len(swaps), "decode_reasons": dict(reasons),
        "exact_flow": exact_flow,
        "coverage": {
            "minutes": 30,
            "minutes_with_swaps": minutes_with_swaps,
            "meaningful_future_swaps": sum(len(rows) for rows in minute_rows),
        },
        "metrics": metrics, "bars": normalized,
        "model_ready": available,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episodes", type=Path, default=EPISODES)
    parser.add_argument("--flow", type=Path, default=FLOW)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--workers", type=int, default=32)
    args = parser.parse_args()
    load_dotenv(Path(".env"))
    api_key = get_api_key()
    if not api_key:
        raise SystemExit("Helius API key is required")
    episodes = {int(row["candidate"]["id"]): row for row in load_jsonl(args.episodes)}
    flow_rows = load_jsonl(args.flow)
    args.output.mkdir(parents=True, exist_ok=True)
    budget = CreditBudget(None)
    rows = []
    errors = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(
                fetch, episodes[int(row["candidate_episode_id"])], row["pool"],
                row["quote_mint"], api_key, budget,
            ): row
            for row in flow_rows
        }
        for index, future in enumerate(as_completed(futures), 1):
            source = futures[future]
            try:
                rows.append(future.result())
            except Exception as exc:
                errors.append({"candidate_episode_id": source["candidate_episode_id"], "error": str(exc)})
            if index % 25 == 0 or index == len(futures):
                status = {
                    "finished": index, "total": len(futures),
                    "model_ready": sum(row["model_ready"] for row in rows),
                    "rpc_credits": budget.spent, "errors": len(errors), "pid": os.getpid(),
                }
                atomic_json(args.output / "status.json", status)
                print(json.dumps(status, sort_keys=True), flush=True)
    rows.sort(key=lambda row: row["candidate_episode_id"])
    atomic_jsonl(args.output / "outcomes.jsonl", rows)
    atomic_jsonl(args.output / "model_ready_outcomes.jsonl", [row for row in rows if row["model_ready"]])
    atomic_jsonl(args.output / "recovered_observation_features.jsonl", [{
        "candidate_episode_id": row["candidate_episode_id"],
        "helius_query_complete": True, "pool": row["pool"], "quote_mint": row["quote_mint"],
        "decoded_swaps": row["decoded_swaps"], "exact_flow": row["exact_flow"],
    } for row in rows])
    summary = {
        "status": "complete" if not errors else "partial", "targets": len(flow_rows),
        "completed": len(rows), "model_ready": sum(row["model_ready"] for row in rows),
        "zero_meaningful_observation_swaps": sum(row["exact_flow"]["transactions"] == 0 for row in rows),
        "zero_meaningful_future_swaps": sum(row["coverage"]["meaningful_future_swaps"] == 0 for row in rows),
        "rpc_credits": budget.spent, "errors": errors,
    }
    atomic_json(args.output / "summary.json", summary)
    print(json.dumps(summary, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
