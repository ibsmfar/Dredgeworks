#!/usr/bin/env python3
"""Recover rejected 30-minute paths using historical pools listed by DexScreener.

DexScreener is used only to discover candidate pool addresses. Helius remains
the price source. Transaction pages are decoded in memory and discarded; only
compact one-minute bars are retained.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path
from typing import Any

from backfill_strategy4_candidate_outcomes import (
    CreditBudget,
    FetchWindow,
    USDC,
    USDT,
    WSOL,
    atomic_json,
    get_api_key,
    load_dotenv,
)
from compact_strategy4_historical_outcomes import load_episodes, write_jsonl
from fetch_compact_strategy4_outcomes import fetch_compact_window


ROOT = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/first_outcome_recovery"
)
DEFAULT_REJECTED = ROOT / "rejected_outcomes.jsonl"
DEFAULT_PLAN = ROOT / "plan.json"
DEFAULT_EPISODES = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/episodes/episodes.jsonl"
)
DEFAULT_OUTPUT = ROOT / "dex_pool_second_pass"
SYSTEM_SENTINEL = "11111111111111111111111111111111"
ACCEPTED_QUOTES = {WSOL, USDC, USDT, SYSTEM_SENTINEL}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.open() if line.strip()]


class RateLimiter:
    def __init__(self, interval: float = 0.22) -> None:
        self.interval = interval
        self.lock = threading.Lock()
        self.next_at = 0.0

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            delay = max(0.0, self.next_at - now)
            self.next_at = max(now, self.next_at) + self.interval
        if delay:
            time.sleep(delay)


def dex_pairs(mint: str, limiter: RateLimiter) -> list[dict[str, Any]]:
    url = f"https://api.dexscreener.com/token-pairs/v1/solana/{mint}"
    for attempt in range(6):
        limiter.wait()
        result = subprocess.run(
            ["curl", "-sS", "--fail", "--max-time", "30", url],
            capture_output=True,
        )
        if result.returncode == 0:
            payload = json.loads(result.stdout)
            return payload if isinstance(payload, list) else []
        if attempt == 5:
            raise RuntimeError(result.stderr.decode(errors="replace").strip())
        time.sleep(2 ** attempt)
    return []


def eligible_pairs(
    mint: str,
    observation_end_epoch: int,
    pairs: list[dict[str, Any]],
    excluded_pool: str | None,
) -> list[tuple[str, str]]:
    candidates: list[tuple[int, float, str, str]] = []
    for pair in pairs:
        pool = pair.get("pairAddress")
        base = (pair.get("baseToken") or {}).get("address")
        quote = (pair.get("quoteToken") or {}).get("address")
        created_ms = pair.get("pairCreatedAt")
        if not pool or base != mint or quote not in ACCEPTED_QUOTES:
            continue
        if pool == excluded_pool:
            continue
        if created_ms is not None and int(created_ms) > observation_end_epoch * 1000:
            continue
        liquidity = float((pair.get("liquidity") or {}).get("usd") or 0.0)
        created = int(created_ms or 0)
        candidates.append((created, -liquidity, str(pool), str(quote)))
    candidates.sort()
    return [(pool, quote) for _, _, pool, quote in candidates[:6]]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rejected", type=Path, default=DEFAULT_REJECTED)
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    parser.add_argument("--episodes", type=Path, default=DEFAULT_EPISODES)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--workers", type=int, default=24)
    args = parser.parse_args()

    load_dotenv(Path(".env"))
    api_key = get_api_key()
    if not api_key:
        raise SystemExit("Helius API key is required")

    rejected = load_jsonl(args.rejected)
    rejected_by_id = {int(row["candidate_episode_id"]): row for row in rejected}
    episode_map = load_episodes(args.episodes)
    original_plan = json.loads(args.plan.read_text())
    original_pool = {
        int(candidate_id): str(window["pool"])
        for window in original_plan["windows"]
        for candidate_id in window["candidate_ids"]
    }
    args.output.mkdir(parents=True, exist_ok=True)

    limiter = RateLimiter()
    discoveries: dict[int, list[tuple[str, str]]] = {}
    discovery_errors: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {
            executor.submit(dex_pairs, row["mint"], limiter): candidate_id
            for candidate_id, row in rejected_by_id.items()
        }
        for index, future in enumerate(as_completed(futures), 1):
            candidate_id = futures[future]
            episode = episode_map[candidate_id]
            try:
                pairs = future.result()
                discoveries[candidate_id] = eligible_pairs(
                    episode.mint,
                    episode.start_epoch,
                    pairs,
                    original_pool.get(candidate_id),
                )
            except Exception as exc:
                discoveries[candidate_id] = []
                discovery_errors.append({"candidate_episode_id": candidate_id, "error": str(exc)})
            if index % 50 == 0 or index == len(futures):
                status = {
                    "phase": "pool_discovery",
                    "finished": index,
                    "total": len(futures),
                    "with_alternate_pools": sum(bool(value) for value in discoveries.values()),
                    "errors": len(discovery_errors),
                    "pid": os.getpid(),
                }
                atomic_json(args.output / "status.json", status)
                print(json.dumps(status, sort_keys=True), flush=True)

    windows: list[FetchWindow] = []
    attempt_owner: dict[int, int] = {}
    window_id = 0
    for candidate_id in sorted(discoveries):
        episode = episode_map[candidate_id]
        for pool, quote in discoveries[candidate_id]:
            window_id += 1
            attempt_owner[window_id] = candidate_id
            windows.append(FetchWindow(
                id=window_id,
                mint=episode.mint,
                pool=pool,
                protocol="dexscreener_pool_helius_price",
                quote_mint=quote,
                start_epoch=episode.start_epoch,
                end_epoch_exclusive=episode.end_epoch_exclusive,
                candidate_ids=(candidate_id,),
            ))
    atomic_json(args.output / "plan.json", {
        "rejected_candidates": len(rejected),
        "candidates_with_alternate_pools": sum(bool(value) for value in discoveries.values()),
        "helius_windows": [asdict(window) for window in windows],
        "discovery_errors": discovery_errors,
    })

    budget = CreditBudget(None)
    fetch_counts: Counter[str] = Counter()
    fetch_errors: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(
                fetch_compact_window,
                args.output,
                window,
                [episode_map[window.candidate_ids[0]]],
                api_key,
                budget,
            ): window
            for window in windows
        }
        for index, future in enumerate(as_completed(futures), 1):
            window = futures[future]
            try:
                result = future.result()
                fetch_counts[result["status"]] += 1
            except Exception as exc:
                fetch_counts["error"] += 1
                fetch_errors.append({"window_id": window.id, "error": str(exc)})
            if index % 25 == 0 or index == len(futures):
                status = {
                    "phase": "helius_price_fetch",
                    "finished": index,
                    "total": len(futures),
                    "counts": dict(fetch_counts),
                    "rpc_credits": budget.spent,
                    "errors": len(fetch_errors),
                    "pid": os.getpid(),
                }
                atomic_json(args.output / "status.json", status)
                print(json.dumps(status, sort_keys=True), flush=True)

    best: dict[int, tuple[tuple[int, int, int], dict[str, Any]]] = {}
    for window in windows:
        path = args.output / "windows" / f"{window.id:06d}.json"
        if not path.exists():
            continue
        payload = json.loads(path.read_text())
        row = payload["episodes"][0]
        exact = row.get("baseline", {}).get("method") == "last_decoded_swap_during_four_minute_observation"
        available = row.get("metrics", {}).get("available") is True
        minutes = int(row.get("coverage", {}).get("minutes_with_price") or 0)
        score = (int(exact and available), int(available), minutes)
        candidate_id = attempt_owner[window.id]
        if candidate_id not in best or score > best[candidate_id][0]:
            if exact and available:
                row["price_quality"] = {
                    "status": "trusted",
                    "method": "helius_token_balance_execution_price_per_minute",
                    "reason": None,
                }
                row["model_ready"] = True
            best[candidate_id] = (score, row)

    paths = [value[1] for _, value in sorted(best.items()) if value[0][1] or value[0][2]]
    recovered = [row for row in paths if row.get("model_ready")]
    write_jsonl(args.output / "recovered_price_paths.jsonl", paths)
    write_jsonl(args.output / "recovered_model_ready_outcomes.jsonl", recovered)
    summary = {
        "status": "complete" if not discovery_errors and not fetch_errors else "partial",
        "rejected_candidates": len(rejected),
        "candidates_with_alternate_pools": sum(bool(value) for value in discoveries.values()),
        "helius_windows": len(windows),
        "candidates_with_price_paths": len(paths),
        "recovered_model_ready": len(recovered),
        "rpc_credits": budget.spent,
        "discovery_errors": discovery_errors,
        "fetch_errors": fetch_errors,
    }
    atomic_json(args.output / "summary.json", summary)
    print(json.dumps(summary, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
