#!/usr/bin/env python3
"""Recover compact 1-minute price outcomes for interrupted live candidates.

Helius full transaction pages are decoded in memory and immediately discarded.
Only thirty relative one-minute OHLC bars are persisted per candidate episode.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backfill_strategy4_candidate_outcomes import (
    PAGE_LIMIT,
    WSOL,
    RpcClient,
    atomic_json,
    decode_swap_with_reason,
    get_api_key,
    load_dotenv,
    parse_pool_detail,
    parse_time,
)


DEFAULT_DB = Path("data/entry_evaluation_model_v1/live/collector.sqlite")
DEFAULT_OUTPUT = Path("data/entry_evaluation_model_v1/live/recovered_outcomes")


def candidate(connection: sqlite3.Connection, episode_id: int) -> sqlite3.Row:
    row = connection.execute(
        """
        SELECT id,run_id,mint,symbol,promoted_at,ended_at,promoted_price_usd
        FROM candidate_episodes WHERE id=?
        """,
        (episode_id,),
    ).fetchone()
    if row is None:
        raise RuntimeError(f"candidate episode {episode_id} does not exist")
    return row


def candidate_pool(connection: sqlite3.Connection, row: sqlite3.Row) -> tuple[str, str]:
    status = connection.execute(
        """
        SELECT detail FROM exact_flow_status
        WHERE run_id=? AND mint=? AND ready=1
        ORDER BY ABS(julianday(observed_at)-julianday(?)) LIMIT 1
        """,
        (row["run_id"], row["mint"], row["promoted_at"]),
    ).fetchone()
    if status is None:
        raise RuntimeError(f"no supported pool recorded for episode {row['id']}")
    parsed = parse_pool_detail(str(status["detail"]))
    if parsed is None:
        raise RuntimeError(f"invalid pool status for episode {row['id']}")
    protocol, pool = parsed
    if protocol != "pumpswap":
        raise RuntimeError(
            f"episode {row['id']} uses {protocol}; compact recovery currently supports PumpSwap"
        )
    return pool, WSOL


def empty_bars() -> list[dict[str, Any] | None]:
    return [None for _ in range(30)]


def update_bar(bars: list[dict[str, Any] | None], minute: int, epoch: int, price: float) -> None:
    bar = bars[minute]
    if bar is None:
        bars[minute] = {
            "minute": minute,
            "first_epoch": epoch,
            "last_epoch": epoch,
            "open": price,
            "high": price,
            "low": price,
            "close": price,
            "swaps": 1,
        }
        return
    bar["last_epoch"] = epoch
    bar["high"] = max(bar["high"], price)
    bar["low"] = min(bar["low"], price)
    bar["close"] = price
    bar["swaps"] += 1


def recover(rpc: RpcClient, row: sqlite3.Row, pool: str, quote_mint: str) -> dict[str, Any]:
    start = parse_time(str(row["ended_at"]))
    end = start + timedelta(minutes=30)
    if datetime.now(timezone.utc) < end:
        raise RuntimeError(
            f"episode {row['id']} outcome does not end until {end.isoformat()}"
        )
    start_epoch = int(start.timestamp())
    end_epoch = int(end.timestamp()) + 1
    token: str | None = None
    pages = transactions = decoded = 0
    bars = empty_bars()
    seen: set[str] = set()
    while True:
        options: dict[str, Any] = {
            "transactionDetails": "full",
            "sortOrder": "asc",
            "limit": PAGE_LIMIT,
            "commitment": "finalized",
            "encoding": "jsonParsed",
            "maxSupportedTransactionVersion": 0,
            "filters": {
                "blockTime": {"gte": start_epoch, "lt": end_epoch},
                "status": "succeeded",
                "tokenTransfer": {"mint": row["mint"]},
            },
        }
        if token:
            options["paginationToken"] = token
        result = rpc.call("getTransactionsForAddress", [pool, options]) or {}
        page = result.get("data") or []
        if not isinstance(page, list):
            raise RuntimeError("invalid Helius transaction page")
        pages += 1
        transactions += len(page)
        for transaction in page:
            swap, _ = decode_swap_with_reason(
                transaction, str(row["mint"]), pool, quote_mint
            )
            if swap is None or swap.signature in seen:
                continue
            seen.add(swap.signature)
            price = swap.pool_price_quote or swap.execution_price_quote
            if price is None or price <= 0:
                continue
            minute = (swap.block_time - start_epoch) // 60
            if 0 <= minute < 30:
                update_bar(bars, minute, swap.block_time, float(price))
                decoded += 1
        token = result.get("paginationToken")
        del page, result
        if token is None:
            break

    # With no swaps, the pool price remains unchanged. Carry the most recent
    # observed close forward after the first traded minute while preserving a
    # zero swap count so missing activity is explicit.
    last_close: float | None = None
    for minute, bar in enumerate(bars):
        if bar is not None:
            last_close = float(bar["close"])
        elif last_close is not None:
            bars[minute] = {
                "minute": minute,
                "first_epoch": None,
                "last_epoch": None,
                "open": last_close,
                "high": last_close,
                "low": last_close,
                "close": last_close,
                "swaps": 0,
            }
    return {
        "schema_version": "entry-evaluation-live-outcome-1m-v1",
        "candidate_episode_id": row["id"],
        "run_id": row["run_id"],
        "mint": row["mint"],
        "symbol": row["symbol"],
        "start": start.isoformat(),
        "end": end.isoformat(),
        "price_unit": "quote_per_token",
        "quote_mint": quote_mint,
        "source": "helius_in_memory_compaction",
        "pages_fetched": pages,
        "transactions_examined": transactions,
        "decoded_swaps": decoded,
        "minutes_with_price": sum(bar is not None for bar in bars),
        "minutes_with_swaps": sum(bar is not None and bar["swaps"] > 0 for bar in bars),
        "bars": bars,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--candidate-id", type=int, action="append", required=True)
    args = parser.parse_args()
    load_dotenv(Path(".env"))
    api_key = get_api_key()
    if not api_key:
        raise SystemExit("Helius API key is required")
    connection = sqlite3.connect(args.database)
    connection.row_factory = sqlite3.Row
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS candidate_outcome_recoveries (
            candidate_episode_id INTEGER PRIMARY KEY REFERENCES candidate_episodes(id),
            recovered_at TEXT NOT NULL,
            source TEXT NOT NULL,
            minutes_with_price INTEGER NOT NULL,
            minutes_with_swaps INTEGER NOT NULL,
            artifact_path TEXT NOT NULL
        )
        """
    )
    rpc = RpcClient(api_key, 45, 4)
    for episode_id in args.candidate_id:
        row = candidate(connection, episode_id)
        pool, quote = candidate_pool(connection, row)
        output = recover(rpc, row, pool, quote)
        path = args.output / f"episode_{episode_id:06d}.json"
        atomic_json(path, output)
        connection.execute(
            """
            INSERT INTO candidate_outcome_recoveries(
                candidate_episode_id,recovered_at,source,minutes_with_price,
                minutes_with_swaps,artifact_path
            ) VALUES(?,?,?,?,?,?)
            ON CONFLICT(candidate_episode_id) DO UPDATE SET
                recovered_at=excluded.recovered_at,
                source=excluded.source,
                minutes_with_price=excluded.minutes_with_price,
                minutes_with_swaps=excluded.minutes_with_swaps,
                artifact_path=excluded.artifact_path
            """,
            (
                episode_id,
                datetime.now(timezone.utc).isoformat(),
                output["source"],
                output["minutes_with_price"],
                output["minutes_with_swaps"],
                str(path),
            ),
        )
        connection.commit()
        print(json.dumps({key: output[key] for key in (
            "candidate_episode_id", "mint", "pages_fetched", "transactions_examined",
            "decoded_swaps", "minutes_with_price", "minutes_with_swaps"
        )}, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
