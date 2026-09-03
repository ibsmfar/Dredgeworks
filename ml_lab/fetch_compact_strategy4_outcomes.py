#!/usr/bin/env python3
"""Stream compact 30-minute Strategy 4 outcomes from Helius.

The four-minute observation starts at the recorded candidate promotion time.
Historical transaction pages are decoded in memory and discarded; only one
compact price bar per minute is persisted. Returns are measured from the last
reliable swap price during the four-minute observation.
"""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path
from typing import Any

from backfill_daily import RpcClient
from backfill_strategy4_candidate_outcomes import (
    PAGE_LIMIT,
    CreditBudget,
    FetchWindow,
    atomic_json,
    decode_swap_with_reason,
    get_api_key,
    infer_quote_mint,
    load_dotenv,
    merge_windows,
    plan_episode_windows,
)
from compact_strategy4_historical_outcomes import (
    Episode,
    load_episodes,
    materialize,
    outcome,
    summarize_minute,
)


DEFAULT_DB = Path("data/strategy4_helius_live_paper.sqlite")
DEFAULT_UNIVERSE = Path("data/ml_universe/universe.sqlite")
DEFAULT_EPISODES = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/episodes/episodes.jsonl"
)
DEFAULT_OUTPUT = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/outcomes_1m"
)


def compact_path(output: Path, window_id: int) -> Path:
    return output / "windows" / f"{window_id:06d}.json"


def fetch_compact_window(
    output: Path,
    window: FetchWindow,
    episodes: list[Episode],
    api_key: str,
    budget: CreditBudget,
) -> dict[str, Any]:
    path = compact_path(output, window.id)
    if path.exists():
        cached = json.loads(path.read_text())
        if (
            cached.get("schema_version") == "entry-evaluation-stream-window-v1"
            and sorted(cached.get("candidate_ids", [])) == sorted(window.candidate_ids)
        ):
            return {
                "window_id": window.id,
                "status": "cached",
                "episodes": len(cached["episodes"]),
                "pages": int(cached.get("pages", 0)),
            }

    samples = {episode.candidate_id: [[] for _ in range(30)] for episode in episodes}
    observation_last: dict[int, tuple[int, float] | None] = {
        episode.candidate_id: None for episode in episodes
    }
    reasons = {episode.candidate_id: Counter() for episode in episodes}
    seen: set[str] = set()
    quote = window.quote_mint
    token: str | None = None
    pages = transactions = decoded = 0
    rpc = RpcClient(api_key, 45, 4)
    fetch_start = min(episode.start_epoch - 240 for episode in episodes)
    fetch_end = max(episode.start_epoch + 1800 for episode in episodes)

    while True:
        options: dict[str, Any] = {
            "transactionDetails": "full",
            "sortOrder": "asc",
            "limit": PAGE_LIMIT,
            "commitment": "finalized",
            "encoding": "jsonParsed",
            "maxSupportedTransactionVersion": 0,
            "filters": {
                "blockTime": {"gte": fetch_start, "lt": fetch_end},
                "status": "succeeded",
                "tokenTransfer": {"mint": window.mint},
            },
        }
        if token:
            options["paginationToken"] = token
        budget.charge()
        result = rpc.call("getTransactionsForAddress", [window.pool, options]) or {}
        page = result.get("data") or []
        if not isinstance(page, list):
            raise RuntimeError("invalid Helius transaction page")
        transactions += len(page)
        pages += 1
        if quote is None:
            quote = infer_quote_mint(page[:100], window.mint)
        if quote is not None:
            for transaction in page:
                swap, reason = decode_swap_with_reason(
                    transaction, window.mint, window.pool, quote
                )
                if swap is None:
                    for episode in episodes:
                        reasons[episode.candidate_id][reason] += 1
                    continue
                if swap.signature in seen:
                    continue
                seen.add(swap.signature)
                price = swap.execution_price_quote
                if price is None or price <= 0:
                    continue
                decoded += 1
                for episode in episodes:
                    observation_start = episode.start_epoch - 240
                    if observation_start <= swap.block_time < episode.start_epoch:
                        previous = observation_last[episode.candidate_id]
                        if previous is None or swap.block_time >= previous[0]:
                            observation_last[episode.candidate_id] = (
                                swap.block_time,
                                float(price),
                            )
                    elif episode.start_epoch <= swap.block_time < episode.start_epoch + 1800:
                        minute = (swap.block_time - episode.start_epoch) // 60
                        samples[episode.candidate_id][minute].append(float(price))
        token = result.get("paginationToken")
        del page
        if token is None:
            break

    rows = []
    for episode in episodes:
        bars = [summarize_minute(prices) for prices in samples[episode.candidate_id]]
        baseline = observation_last[episode.candidate_id]
        row = outcome(
            episode,
            bars,
            reasons[episode.candidate_id],
            window.protocol,
            quote,
            baseline_price=baseline[1] if baseline else None,
        )
        row["baseline"] = {
            "method": "last_decoded_swap_during_four_minute_observation"
            if baseline
            else "first_post_observation_minute_fallback",
            "epoch": baseline[0] if baseline else None,
            "seconds_before_decision": episode.start_epoch - baseline[0] if baseline else None,
        }
        row["model_ready"] = bool(row["model_ready"] and baseline is not None)
        rows.append(row)

    atomic_json(
        path,
        {
            "schema_version": "entry-evaluation-stream-window-v1",
            "window_id": window.id,
            "mint": window.mint,
            "quote_mint": quote,
            "candidate_ids": list(window.candidate_ids),
            "pages": pages,
            "transactions": transactions,
            "decoded_swaps": decoded,
            "episodes": rows,
        },
    )
    return {
        "window_id": window.id,
        "status": "complete",
        "episodes": len(rows),
        "pages": pages,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--universe", type=Path, default=DEFAULT_UNIVERSE)
    parser.add_argument("--episodes", type=Path, default=DEFAULT_EPISODES)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--workers", type=int, default=32)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--limit-windows", type=int)
    args = parser.parse_args()

    episode_windows, unresolved = plan_episode_windows(
        args.database, args.universe, args.episodes
    )
    windows = merge_windows(episode_windows)
    args.output.mkdir(parents=True, exist_ok=True)
    plan = {
        "schema_version": "entry-evaluation-stream-plan-v1",
        "episode_windows": len(episode_windows),
        "fetch_windows": len(windows),
        "unresolved_episodes": len(unresolved),
        "unresolved_mints": len({row["mint"] for row in unresolved}),
        "windows": [asdict(window) for window in windows],
    }
    atomic_json(args.output / "plan.json", plan)
    atomic_json(args.output / "unresolved.json", unresolved)
    if args.plan_only:
        print(json.dumps(plan, sort_keys=True), flush=True)
        return
    if args.limit_windows is not None:
        windows = windows[: args.limit_windows]

    episode_map = load_episodes(args.episodes)
    load_dotenv(Path(".env"))
    api_key = get_api_key()
    if not api_key:
        raise SystemExit("Helius API key is required")
    budget = CreditBudget(None)
    counts: Counter[str] = Counter()
    errors: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(
                fetch_compact_window,
                args.output,
                window,
                [episode_map[candidate_id] for candidate_id in window.candidate_ids],
                api_key,
                budget,
            ): window
            for window in windows
        }
        for index, future in enumerate(as_completed(futures), 1):
            window = futures[future]
            try:
                result = future.result()
                counts[result["status"]] += 1
            except Exception as exc:
                counts["error"] += 1
                errors.append({
                    "window_id": window.id,
                    "mint": window.mint,
                    "error": str(exc),
                })
            if index % 50 == 0 or index == len(windows):
                status = {
                    "finished": index,
                    "total": len(windows),
                    "counts": dict(counts),
                    "rpc_credits": budget.spent,
                    "errors": len(errors),
                    "pid": os.getpid(),
                }
                atomic_json(args.output / "status.json", status)
                print(json.dumps(status, sort_keys=True), flush=True)

    if errors:
        atomic_json(args.output / "errors.json", errors)
        raise SystemExit(f"{len(errors)} windows failed; rerun resumes completed windows")
    summary = materialize(args.output, plan, args.episodes)
    summary["rpc_credits"] = budget.spent
    summary["fetch_counts"] = dict(counts)
    atomic_json(args.output / "summary.json", summary)
    print(json.dumps(summary, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
