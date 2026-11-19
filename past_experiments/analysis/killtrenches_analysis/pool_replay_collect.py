from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import zstandard

from .wallet_history import USDC, WSOL, account_key, atomic_cache, post_rpc, rpc_url


def token_balance_map(transaction: dict[str, Any], field: str) -> dict[int, dict[str, Any]]:
    return {
        int(item["accountIndex"]): item
        for item in transaction["meta"].get(field) or []
    }


def raw_amount(item: dict[str, Any] | None) -> int:
    if not item:
        return 0
    return int(item["uiTokenAmount"]["amount"])


def derive_candidates(connection: sqlite3.Connection) -> int:
    connection.executescript("""
    CREATE TABLE IF NOT EXISTS replay_candidates (
        signature TEXT NOT NULL,
        wallet TEXT NOT NULL,
        mint TEXT NOT NULL,
        cohort TEXT NOT NULL,
        block_time INTEGER NOT NULL,
        slot INTEGER NOT NULL,
        transaction_index INTEGER,
        token_vault TEXT NOT NULL,
        pool_owner TEXT NOT NULL,
        quote_vault TEXT NOT NULL,
        quote_mint TEXT NOT NULL,
        token_reserve_pre_raw TEXT NOT NULL,
        quote_reserve_pre_raw TEXT NOT NULL,
        PRIMARY KEY (signature, wallet, mint)
    );
    CREATE TABLE IF NOT EXISTS replay_rejections (
        signature TEXT NOT NULL,
        wallet TEXT NOT NULL,
        mint TEXT NOT NULL,
        reason TEXT NOT NULL,
        PRIMARY KEY (signature, wallet, mint)
    );
    """)
    decompressor = zstandard.ZstdDecompressor()
    rows = connection.execute("""
        SELECT b.signature,b.wallet,b.mint,b.block_time,b.slot,b.transaction_index,
               t.raw_zstd,s.pool_token_account,s.pool_owner,w.cohort
        FROM buy_signals b
        JOIN transactions t USING(signature)
        JOIN signal_sources s
          ON s.signature=b.signature AND s.wallet=b.wallet AND s.mint=b.mint
        JOIN wallets w ON w.address=b.wallet
        LEFT JOIN replay_candidates c
          ON c.signature=b.signature AND c.wallet=b.wallet AND c.mint=b.mint
        LEFT JOIN replay_rejections r
          ON r.signature=b.signature AND r.wallet=b.wallet AND r.mint=b.mint
        WHERE c.signature IS NULL AND r.signature IS NULL
    """)
    inserted = 0
    with connection:
        for row in rows:
            transaction = json.loads(decompressor.decompress(row[6]))
            pre = token_balance_map(transaction, "preTokenBalances")
            post = token_balance_map(transaction, "postTokenBalances")
            keys = [account_key(entry) for entry in transaction["transaction"]["message"]["accountKeys"]]
            pool_owner = row[8] or ""
            token_vault = row[7] or ""
            token_index = next((index for index, key in enumerate(keys) if key == token_vault), None)
            quote_options = []
            for index in set(pre) | set(post):
                item = post.get(index) or pre.get(index)
                if item.get("owner") != pool_owner or item.get("mint") not in (WSOL, USDC):
                    continue
                before, after = raw_amount(pre.get(index)), raw_amount(post.get(index))
                quote_options.append((abs(after - before), index, item["mint"], before))
            if token_index is None or not pool_owner or not quote_options:
                connection.execute(
                    "INSERT OR REPLACE INTO replay_rejections VALUES (?, ?, ?, ?)",
                    (row[0], row[1], row[2], "pool token or quote vault not identifiable"),
                )
                continue
            _, quote_index, quote_mint, quote_pre = max(quote_options)
            token_pre = raw_amount(pre.get(token_index))
            if token_pre <= 0 or quote_pre <= 0:
                connection.execute(
                    "INSERT OR REPLACE INTO replay_rejections VALUES (?, ?, ?, ?)",
                    (row[0], row[1], row[2], "pool reserves unavailable before source buy"),
                )
                continue
            connection.execute(
                "INSERT INTO replay_candidates VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row[0], row[1], row[2], row[9], row[3], row[4], row[5], token_vault,
                    pool_owner, keys[quote_index], quote_mint, str(token_pre), str(quote_pre),
                ),
            )
            inserted += 1
    return inserted


def merged_intervals(connection: sqlite3.Connection, before: int, after: int) -> list[dict[str, Any]]:
    grouped: dict[str, list[tuple[int, str, str, str, str]]] = defaultdict(list)
    for row in connection.execute("""
        SELECT token_vault, block_time, pool_owner, quote_vault, quote_mint, mint
        FROM replay_candidates ORDER BY token_vault, block_time
    """):
        grouped[row[0]].append((int(row[1]), row[2], row[3], row[4], row[5]))
    intervals = []
    for vault, signals in grouped.items():
        start = signals[0][0] - before
        end = signals[0][0] + after
        owner, quote_vault, quote_mint, mint = signals[0][1:]
        count = 1
        for block_time, _, _, _, _ in signals[1:]:
            next_start, next_end = block_time - before, block_time + after
            if next_start <= end:
                end = max(end, next_end)
                count += 1
            else:
                intervals.append({
                    "token_vault": vault, "start": start, "end": end,
                    "pool_owner": owner, "quote_vault": quote_vault,
                    "quote_mint": quote_mint, "mint": mint, "signals": count,
                })
                start, end, count = next_start, next_end, 1
        intervals.append({
            "token_vault": vault, "start": start, "end": end,
            "pool_owner": owner, "quote_vault": quote_vault,
            "quote_mint": quote_mint, "mint": mint, "signals": count,
        })
    return intervals


def ensure_replay_schema(connection: sqlite3.Connection) -> None:
    connection.executescript("""
    CREATE TABLE IF NOT EXISTS pool_intervals (
        interval_id TEXT PRIMARY KEY,
        token_vault TEXT NOT NULL,
        start_time INTEGER NOT NULL,
        end_time INTEGER NOT NULL,
        signal_count INTEGER NOT NULL,
        complete INTEGER NOT NULL DEFAULT 0,
        api_calls INTEGER NOT NULL DEFAULT 0,
        transaction_count INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS pool_pages (
        interval_id TEXT NOT NULL,
        request_token TEXT NOT NULL,
        response_token TEXT,
        transaction_count INTEGER NOT NULL,
        cache_path TEXT NOT NULL,
        PRIMARY KEY (interval_id, request_token)
    );
    CREATE TABLE IF NOT EXISTS pool_transactions (
        signature TEXT NOT NULL,
        token_vault TEXT NOT NULL,
        slot INTEGER NOT NULL,
        transaction_index INTEGER,
        block_time INTEGER NOT NULL,
        raw_zstd BLOB NOT NULL,
        PRIMARY KEY (signature, token_vault)
    );
    CREATE INDEX IF NOT EXISTS pool_tape_order
      ON pool_transactions(token_vault, slot, transaction_index);
    """)


def interval_id(interval: dict[str, Any]) -> str:
    value = f"{interval['token_vault']}:{interval['start']}:{interval['end']}"
    return hashlib.sha256(value.encode()).hexdigest()[:24]


def request_interval_page(
    url: str, interval: dict[str, Any], pagination_token: str, limit: int
) -> dict[str, Any]:
    options: dict[str, Any] = {
        "transactionDetails": "full", "limit": limit, "sortOrder": "asc",
        "encoding": "jsonParsed", "maxSupportedTransactionVersion": 0,
        "filters": {
            "status": "succeeded",
            "blockTime": {"gte": interval["start"], "lte": interval["end"]},
        },
    }
    if pagination_token:
        options["paginationToken"] = pagination_token
    return post_rpc(url, {
        "jsonrpc": "2.0", "id": "strategy3-pool-replay",
        "method": "getTransactionsForAddress",
        "params": [interval["token_vault"], options],
    })


def collect_interval(
    connection: sqlite3.Connection,
    url: str,
    interval: dict[str, Any],
    cache: Path,
    limit: int,
) -> tuple[int, int]:
    identity = interval_id(interval)
    existing = connection.execute(
        "SELECT complete,api_calls,transaction_count FROM pool_intervals WHERE interval_id=?",
        (identity,),
    ).fetchone()
    if existing and existing[0]:
        return 0, int(existing[2])
    with connection:
        connection.execute(
            "INSERT OR IGNORE INTO pool_intervals VALUES (?, ?, ?, ?, ?, 0, 0, 0)",
            (identity, interval["token_vault"], interval["start"], interval["end"], interval["signals"]),
        )
    token = ""
    calls, records = 0, 0
    while True:
        cached = connection.execute(
            "SELECT response_token,transaction_count FROM pool_pages "
            "WHERE interval_id=? AND request_token=?", (identity, token)
        ).fetchone()
        if cached:
            next_token, count = cached
            records += int(count)
            if not next_token or int(count) < limit:
                break
            token = str(next_token)
            continue
        result = request_interval_page(url, interval, token, limit)
        calls += 1
        data = result.get("data") or []
        next_token = result.get("paginationToken") or ""
        cache_path = cache / f"{identity}-{hashlib.sha256(token.encode()).hexdigest()[:12]}.json.zst"
        atomic_cache(cache_path, result)
        with connection:
            for transaction in data:
                signature = str(transaction["transaction"]["signatures"][0])
                raw = zstandard.ZstdCompressor(level=3).compress(
                    json.dumps(transaction, separators=(",", ":")).encode()
                )
                connection.execute(
                    "INSERT OR IGNORE INTO pool_transactions VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        signature, interval["token_vault"], transaction["slot"],
                        transaction.get("transactionIndex"), transaction["blockTime"], raw,
                    ),
                )
            connection.execute(
                "INSERT INTO pool_pages VALUES (?, ?, ?, ?, ?)",
                (identity, token, next_token, len(data), str(cache_path)),
            )
            connection.execute(
                "UPDATE api_usage SET calls=calls+1 WHERE method='getTransactionsForAddress'"
            )
        records += len(data)
        if not next_token or len(data) < limit:
            break
        token = str(next_token)
    with connection:
        connection.execute(
            "UPDATE pool_intervals SET complete=1,api_calls=api_calls+?,transaction_count=? "
            "WHERE interval_id=?", (calls, records, identity),
        )
    return calls, records


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect narrow pool tapes around copy signals.")
    parser.add_argument("--repository", type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument("--database", type=Path, default=Path("data/strategy3_wallet_history_7d.sqlite"))
    parser.add_argument("--cache", type=Path, default=Path("data/strategy3_pool_replay_cache"))
    parser.add_argument("--seconds-before", type=int, default=60)
    parser.add_argument("--seconds-after", type=int, default=600)
    parser.add_argument("--page-limit", type=int, default=1000)
    parser.add_argument(
        "--derive-only",
        action="store_true",
        help="derive replay candidates without fetching pool-wide transaction intervals",
    )
    args = parser.parse_args()
    connection = sqlite3.connect(args.database)
    ensure_replay_schema(connection)
    inserted = derive_candidates(connection)
    intervals = merged_intervals(connection, args.seconds_before, args.seconds_after)
    url = rpc_url(args.repository.resolve())
    total_calls = total_records = 0
    print(json.dumps({
        "new_candidates": inserted,
        "replay_candidates": connection.execute("SELECT COUNT(*) FROM replay_candidates").fetchone()[0],
        "rejected_for_missing_reserves": connection.execute("SELECT COUNT(*) FROM replay_rejections").fetchone()[0],
        "merged_intervals": len(intervals),
        "maximum_first_page_credits": len(intervals) * 50,
    }, indent=2), flush=True)
    if args.derive_only:
        connection.close()
        return
    for index, interval in enumerate(intervals, 1):
        calls, records = collect_interval(connection, url, interval, args.cache, args.page_limit)
        total_calls += calls
        total_records += records
        if calls or index % 100 == 0:
            print(
                f"[{index}/{len(intervals)}] signals={interval['signals']} calls={calls} "
                f"records={records} total_calls={total_calls}", flush=True,
            )
    print(json.dumps({
        "api_calls_this_invocation": total_calls,
        "estimated_credits_this_invocation": total_calls * 50,
        "pool_transaction_records": total_records,
        "unique_pool_transactions": connection.execute("SELECT COUNT(*) FROM pool_transactions").fetchone()[0],
    }, indent=2))
    connection.close()


if __name__ == "__main__":
    main()
