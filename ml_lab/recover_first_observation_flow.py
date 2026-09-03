#!/usr/bin/env python3
"""Refetch incomplete four-minute first-candidate observations from Helius.

The RPC response is decoded in memory and discarded. Only compact 15-second
flow/price features and explicit query coverage are persisted.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

from backfill_daily import RpcClient
from backfill_strategy4_candidate_outcomes import (
    PAGE_LIMIT,
    CreditBudget,
    USDC,
    USDT,
    WSOL,
    atomic_json,
    decode_swap_with_reason,
    get_api_key,
    infer_quote_mint,
    load_dotenv,
)
from build_entry_evaluation_training_dataset import quality_reasons
from build_strategy4_probe_observations import atomic_jsonl


EPISODES = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/episodes/episodes.jsonl"
)
OUTCOMES_PLAN = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/outcomes_1m/plan.json"
)
RECOVERY_PLAN = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/first_outcome_recovery/plan.json"
)
DEX_PLAN = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/first_outcome_recovery/"
    "dex_pool_second_pass/plan.json"
)
OUTPUT = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/"
    "first_observation_flow_recovery"
)
SYSTEM_SENTINEL = "11111111111111111111111111111111"
ACCEPTED_QUOTES = {WSOL, USDC, USDT, SYSTEM_SENTINEL}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.open() if line.strip()]


def epoch(value: str) -> int:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def first_incomplete(path: Path) -> dict[int, dict[str, Any]]:
    first: dict[str, tuple[tuple[str, int], dict[str, Any]]] = {}
    for row in load_jsonl(path):
        candidate = row["candidate"]
        key = (str(row["observation"]["start"]), int(candidate["id"]))
        prior = first.get(str(candidate["mint"]))
        if prior is None or key < prior[0]:
            first[str(candidate["mint"])] = (key, row)
    return {
        int(row["candidate"]["id"]): row
        for _, row in first.values()
        if quality_reasons(row)
    }


def pool_candidates(candidate_ids: set[int]) -> dict[int, list[tuple[str, str | None]]]:
    result = {candidate_id: [] for candidate_id in candidate_ids}
    for path, key in (
        (OUTCOMES_PLAN, "windows"),
        (RECOVERY_PLAN, "windows"),
        (DEX_PLAN, "helius_windows"),
    ):
        if not path.exists():
            continue
        payload = json.loads(path.read_text())
        for window in payload.get(key, []):
            pair = (str(window["pool"]), window.get("quote_mint"))
            for candidate_id in window["candidate_ids"]:
                candidate_id = int(candidate_id)
                if candidate_id in result and pair not in result[candidate_id]:
                    result[candidate_id].append(pair)
    return result


def empty_bin(index: int) -> dict[str, Any]:
    return {
        "start_offset_seconds": index * 15,
        "transactions": 0,
        "buy_count": 0,
        "sell_count": 0,
        "buy_usd": 0.0,
        "sell_usd": 0.0,
        "net_usd": 0.0,
        "buy_share": None,
        "open_price_usd": None,
        "high_price_usd": None,
        "low_price_usd": None,
        "close_price_usd": None,
    }


def compact_flow(
    episode: dict[str, Any],
    pool: str,
    quote: str,
    swaps: list[Any],
    pages: int,
    transactions: int,
    reasons: Counter[str],
) -> dict[str, Any]:
    start = epoch(episode["observation"]["start"])
    candidate_price = float(episode["candidate"].get("price_usd") or 0.0)
    quote = WSOL if quote == SYSTEM_SENTINEL else quote
    if quote in {USDC, USDT}:
        usd_per_quote = 1.0
    else:
        near_start = [
            float(swap.execution_price_quote)
            for swap in swaps[: min(20, len(swaps))]
            if swap.execution_price_quote and swap.execution_price_quote > 0
        ]
        usd_per_quote = candidate_price / median(near_start) if candidate_price > 0 and near_start else None

    bins = [empty_bin(index) for index in range(16)]
    notionals: list[float] = []
    event_prices: list[float] = []
    for swap in swaps:
        index = min(15, max(0, (int(swap.block_time) - start) // 15))
        bucket = bins[index]
        notional = float(swap.quote_amount) * usd_per_quote if usd_per_quote else 0.0
        price = float(swap.execution_price_quote) * usd_per_quote if usd_per_quote else None
        bucket["transactions"] += 1
        bucket[f"{swap.side}_count"] += 1
        bucket[f"{swap.side}_usd"] += notional
        notionals.append(notional)
        if price is not None and price > 0:
            bucket["open_price_usd"] = bucket["open_price_usd"] or price
            bucket["high_price_usd"] = price if bucket["high_price_usd"] is None else max(bucket["high_price_usd"], price)
            bucket["low_price_usd"] = price if bucket["low_price_usd"] is None else min(bucket["low_price_usd"], price)
            bucket["close_price_usd"] = price
            event_prices.append(price)
    for bucket in bins:
        gross = bucket["buy_usd"] + bucket["sell_usd"]
        bucket["net_usd"] = bucket["buy_usd"] - bucket["sell_usd"]
        bucket["buy_share"] = bucket["buy_usd"] / gross if gross > 0 else None

    buy_count = sum(bucket["buy_count"] for bucket in bins)
    sell_count = sum(bucket["sell_count"] for bucket in bins)
    buy_usd = sum(bucket["buy_usd"] for bucket in bins)
    sell_usd = sum(bucket["sell_usd"] for bucket in bins)
    gross = buy_usd + sell_usd
    exact = {
        "transactions": len(swaps),
        "buy_count": buy_count,
        "sell_count": sell_count,
        "buy_usd": buy_usd,
        "sell_usd": sell_usd,
        "net_usd": buy_usd - sell_usd,
        "buy_share": buy_usd / gross if gross > 0 else None,
        "largest_transaction_share": max(notionals) / gross if gross > 0 and notionals else None,
        "first_event_at": datetime.fromtimestamp(swaps[0].block_time, timezone.utc).isoformat() if swaps else None,
        "last_event_at": datetime.fromtimestamp(swaps[-1].block_time, timezone.utc).isoformat() if swaps else None,
        "open_price_usd": event_prices[0] if event_prices else None,
        "high_price_usd": max(event_prices) if event_prices else None,
        "low_price_usd": min(event_prices) if event_prices else None,
        "close_price_usd": event_prices[-1] if event_prices else None,
        "return": event_prices[-1] / event_prices[0] - 1.0 if event_prices else None,
        "bins_15s": bins,
    }
    return {
        "candidate_episode_id": int(episode["candidate"]["id"]),
        "run_id": int(episode["candidate"]["run_id"]),
        "mint": episode["candidate"]["mint"],
        "symbol": episode["candidate"].get("symbol"),
        "observation_start_epoch": start,
        "observation_end_epoch_exclusive": start + 240,
        "pool": pool,
        "quote_mint": quote,
        "helius_query_complete": True,
        "pages": pages,
        "transactions_examined": transactions,
        "decoded_swaps": len(swaps),
        "usd_per_quote": usd_per_quote,
        "decode_reasons": dict(reasons),
        "exact_flow": exact,
    }


def fetch_attempt(
    episode: dict[str, Any], pool: str, quote: str | None, api_key: str, budget: CreditBudget
) -> dict[str, Any]:
    start = epoch(episode["observation"]["start"])
    end = start + 240
    rpc = RpcClient(api_key, 45, 4)
    token: str | None = None
    pages = transactions = 0
    raw_pages: list[dict[str, Any]] = []
    while True:
        options: dict[str, Any] = {
            "transactionDetails": "full",
            "sortOrder": "asc",
            "limit": PAGE_LIMIT,
            "commitment": "finalized",
            "encoding": "jsonParsed",
            "maxSupportedTransactionVersion": 0,
            "filters": {
                "blockTime": {"gte": start, "lt": end},
                "status": "succeeded",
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
        if quote is None:
            quote = infer_quote_mint(page[:100], episode["candidate"]["mint"])
        raw_pages.extend(page)
        token = result.get("paginationToken")
        if token is None:
            break
    reasons: Counter[str] = Counter()
    swaps = []
    seen: set[str] = set()
    if quote in ACCEPTED_QUOTES:
        for transaction in raw_pages:
            swap, reason = decode_swap_with_reason(
                transaction, episode["candidate"]["mint"], pool, quote
            )
            if swap is None:
                reasons[reason] += 1
            elif swap.signature not in seen:
                seen.add(swap.signature)
                swaps.append(swap)
    raw_pages.clear()
    swaps.sort(key=lambda swap: (swap.block_time, swap.slot, swap.signature))
    return compact_flow(episode, pool, quote or "", swaps, pages, transactions, reasons)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episodes", type=Path, default=EPISODES)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--workers", type=int, default=32)
    args = parser.parse_args()
    load_dotenv(Path(".env"))
    api_key = get_api_key()
    if not api_key:
        raise SystemExit("Helius API key is required")
    targets = first_incomplete(args.episodes)
    pools = pool_candidates(set(targets))
    attempts = [
        (candidate_id, pool, quote)
        for candidate_id, candidates in pools.items()
        for pool, quote in candidates
    ]
    args.output.mkdir(parents=True, exist_ok=True)
    budget = CreditBudget(None)
    results: dict[int, list[dict[str, Any]]] = {candidate_id: [] for candidate_id in targets}
    errors: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(fetch_attempt, targets[candidate_id], pool, quote, api_key, budget):
            (candidate_id, pool)
            for candidate_id, pool, quote in attempts
        }
        for index, future in enumerate(as_completed(futures), 1):
            candidate_id, pool = futures[future]
            try:
                results[candidate_id].append(future.result())
            except Exception as exc:
                errors.append({"candidate_episode_id": candidate_id, "pool": pool, "error": str(exc)})
            if index % 50 == 0 or index == len(futures):
                status = {
                    "finished": index,
                    "total": len(futures),
                    "candidates_with_decoded_flow": sum(
                        any(row["decoded_swaps"] > 0 for row in rows) for rows in results.values()
                    ),
                    "rpc_credits": budget.spent,
                    "errors": len(errors),
                    "pid": os.getpid(),
                }
                atomic_json(args.output / "status.json", status)
                print(json.dumps(status, sort_keys=True), flush=True)
    selected = []
    for candidate_id, rows in results.items():
        if not rows:
            continue
        selected.append(max(rows, key=lambda row: (row["decoded_swaps"], row["transactions_examined"])))
    selected.sort(key=lambda row: row["candidate_episode_id"])
    atomic_jsonl(args.output / "recovered_observation_features.jsonl", selected)
    summary = {
        "status": "complete" if not errors else "partial",
        "target_incomplete_first_observations": len(targets),
        "candidates_with_pool": sum(bool(value) for value in pools.values()),
        "pool_attempts": len(attempts),
        "candidates_fetched": len(selected),
        "candidates_with_decoded_flow": sum(row["decoded_swaps"] > 0 for row in selected),
        "candidates_with_zero_swaps_after_complete_query": sum(row["decoded_swaps"] == 0 for row in selected),
        "rpc_credits": budget.spent,
        "errors": errors,
    }
    atomic_json(args.output / "summary.json", summary)
    print(json.dumps(summary, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
