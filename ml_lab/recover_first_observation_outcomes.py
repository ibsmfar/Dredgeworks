#!/usr/bin/env python3
"""Recover missing first-candidate 30-minute price outcomes.

Only the earliest recorded Strategy 4 candidate per mint is considered.  Pool
addresses already present in the live/universe databases are reused; remaining
pools are resolved through Jupiter token search.  Helius supplies transactions
from the four-minute observation through the following 30 minutes.  Raw pages
are decoded in memory and discarded; compact minute prices are persisted.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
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
    get_api_key,
    load_dotenv,
    plan_episode_windows,
)
from compact_strategy4_historical_outcomes import load_episodes, write_jsonl
from fetch_compact_strategy4_outcomes import fetch_compact_window


DEFAULT_EPISODES = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/episodes/episodes.jsonl"
)
DEFAULT_READY = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/"
    "outcomes_1m/model_ready_outcomes.jsonl"
)
DEFAULT_OUTPUT = Path(
    "data/entry_evaluation_model_v1/historical/all_runs_2_33/"
    "first_outcome_recovery"
)
DEFAULT_DB = Path("data/strategy4_helius_live_paper.sqlite")
DEFAULT_UNIVERSE = Path("data/ml_universe/universe.sqlite")
SYSTEM_SENTINEL = "11111111111111111111111111111111"
ACCEPTED_QUOTES = {WSOL, USDC, USDT, SYSTEM_SENTINEL}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.open() if line.strip()]


def first_candidates(path: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for row in load_jsonl(path):
        candidate = row["candidate"]
        mint = str(candidate["mint"])
        key = (str(row["observation"]["start"]), int(candidate["id"]))
        if mint not in result or key < result[mint]["key"]:
            result[mint] = {"key": key, "candidate": candidate}
    return result


def jupiter_search(mints: list[str], api_key: str) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for offset in range(0, len(mints), 100):
        query = ",".join(mints[offset : offset + 100])
        command = [
            "curl", "-sS", "--fail", "--get",
            "-H", f"x-api-key: {api_key}",
            "--data-urlencode", f"query={query}",
            "https://api.jup.ag/tokens/v2/search",
        ]
        payload = subprocess.run(command, check=True, capture_output=True).stdout
        for row in json.loads(payload):
            if row.get("id"):
                found[str(row["id"])] = row
    return found


def resolved_pool(row: dict[str, Any]) -> str | None:
    if row.get("graduatedPool"):
        return str(row["graduatedPool"])
    first = row.get("firstPool") or {}
    return str(first["id"]) if first.get("id") else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episodes", type=Path, default=DEFAULT_EPISODES)
    parser.add_argument("--ready", type=Path, default=DEFAULT_READY)
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--universe", type=Path, default=DEFAULT_UNIVERSE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--workers", type=int, default=32)
    args = parser.parse_args()

    load_dotenv(Path(".env"))
    helius_key = get_api_key()
    jupiter_key = os.environ.get("JUPITER_API_KEY")
    if not helius_key or not jupiter_key:
        raise SystemExit("Helius and Jupiter API keys are required")

    first = first_candidates(args.episodes)
    ready_ids = {
        int(row["candidate_episode_id"]) for row in load_jsonl(args.ready)
    }
    targets = {
        mint: row["candidate"]
        for mint, row in first.items()
        if int(row["candidate"]["id"]) not in ready_ids
    }
    planned, _ = plan_episode_windows(args.database, args.universe, args.episodes)
    existing = {row.candidate_id: row for row in planned}
    unresolved_mints = [
        mint for mint, candidate in targets.items()
        if int(candidate["id"]) not in existing
    ]
    token_rows = jupiter_search(sorted(unresolved_mints), jupiter_key)
    episode_map = load_episodes(args.episodes)

    windows: list[FetchWindow] = []
    unresolved: list[dict[str, Any]] = []
    for mint, candidate in sorted(targets.items()):
        candidate_id = int(candidate["id"])
        known = existing.get(candidate_id)
        if known is not None:
            pool, protocol, quote = known.pool, known.protocol, known.quote_mint
        else:
            token = token_rows.get(mint, {})
            pool = resolved_pool(token)
            protocol, quote = "jupiter_discovered", None
        if not pool:
            unresolved.append({
                "candidate_episode_id": candidate_id,
                "mint": mint,
                "symbol": candidate.get("symbol"),
                "reason": "pool_not_resolved",
            })
            continue
        episode = episode_map[candidate_id]
        windows.append(FetchWindow(
            id=len(windows) + 1,
            mint=mint,
            pool=pool,
            protocol=protocol,
            quote_mint=quote,
            start_epoch=episode.start_epoch,
            end_epoch_exclusive=episode.end_epoch_exclusive,
            candidate_ids=(candidate_id,),
        ))

    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "plan.json").write_text(json.dumps({
        "targets": len(targets),
        "windows": [asdict(row) for row in windows],
        "unresolved": unresolved,
    }, sort_keys=True) + "\n")

    budget = CreditBudget(None)
    counts: Counter[str] = Counter()
    errors: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(
                fetch_compact_window,
                args.output,
                window,
                [episode_map[window.candidate_ids[0]]],
                helius_key,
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
                errors.append({"window_id": window.id, "mint": window.mint, "error": str(exc)})
            if index % 25 == 0 or index == len(windows):
                status = {
                    "finished": index,
                    "total": len(windows),
                    "counts": dict(counts),
                    "rpc_credits": budget.spent,
                    "errors": len(errors),
                    "pid": os.getpid(),
                }
                (args.output / "status.json").write_text(json.dumps(status, sort_keys=True) + "\n")
                print(json.dumps(status, sort_keys=True), flush=True)

    recovered: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for window in windows:
        path = args.output / "windows" / f"{window.id:06d}.json"
        if not path.exists():
            continue
        payload = json.loads(path.read_text())
        quote = payload.get("quote_mint")
        row = payload["episodes"][0]
        exact_baseline = row.get("baseline", {}).get("method") == "last_decoded_swap_during_four_minute_observation"
        metrics = row.get("metrics", {}).get("available") is True
        accepted_quote = quote in ACCEPTED_QUOTES
        if exact_baseline and metrics and accepted_quote:
            if quote == SYSTEM_SENTINEL:
                row["quote_mint"] = WSOL
            row["price_quality"] = {
                "status": "trusted",
                "method": "helius_token_balance_execution_price_per_minute",
                "reason": None,
            }
            row["model_ready"] = True
            recovered.append(row)
        else:
            rejected.append({
                "candidate_episode_id": row["candidate_episode_id"],
                "mint": row["mint"],
                "quote_mint": quote,
                "exact_baseline": exact_baseline,
                "metrics_available": metrics,
                "decode_reasons": row.get("decode_reasons"),
            })

    write_jsonl(args.output / "recovered_model_ready_outcomes.jsonl", recovered)
    write_jsonl(args.output / "rejected_outcomes.jsonl", rejected)
    summary = {
        "status": "complete" if not errors else "partial",
        "targets": len(targets),
        "planned_windows": len(windows),
        "unresolved_pools": len(unresolved),
        "recovered_model_ready": len(recovered),
        "rejected_after_fetch": len(rejected),
        "rpc_credits": budget.spent,
        "fetch_counts": dict(counts),
        "errors": errors,
    }
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
