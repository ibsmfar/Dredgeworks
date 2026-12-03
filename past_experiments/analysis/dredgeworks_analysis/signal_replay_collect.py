from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

import zstandard

from .wallet_history import atomic_cache, post_rpc, rpc_url


def ensure_schema(connection: sqlite3.Connection) -> None:
    connection.executescript("""
    CREATE TABLE IF NOT EXISTS signal_tapes (
        signature TEXT NOT NULL,
        wallet TEXT NOT NULL,
        mint TEXT NOT NULL,
        source_cursor TEXT NOT NULL,
        end_time INTEGER NOT NULL,
        transaction_count INTEGER NOT NULL,
        cache_path TEXT NOT NULL,
        fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (signature, wallet, mint)
    );
    CREATE TABLE IF NOT EXISTS signal_tape_transactions (
        source_signature TEXT NOT NULL,
        wallet TEXT NOT NULL,
        mint TEXT NOT NULL,
        tape_signature TEXT NOT NULL,
        ordinal INTEGER NOT NULL,
        slot INTEGER NOT NULL,
        transaction_index INTEGER,
        block_time INTEGER NOT NULL,
        raw_zstd BLOB NOT NULL,
        PRIMARY KEY (source_signature, wallet, mint, tape_signature)
    );
    CREATE INDEX IF NOT EXISTS signal_tape_order
      ON signal_tape_transactions(source_signature, wallet, mint, ordinal);
    """)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(signal_tapes)")}
    if "complete" not in columns:
        connection.execute(
            "ALTER TABLE signal_tapes ADD COLUMN complete INTEGER NOT NULL DEFAULT 0"
        )
        connection.execute(
            "UPDATE signal_tapes SET complete=1 WHERE transaction_count<1000"
        )
        connection.commit()


def collect(
    connection: sqlite3.Connection,
    url: str,
    row: sqlite3.Row,
    cache: Path,
    limit: int,
    seconds_after: int,
) -> tuple[int, int]:
    existing = connection.execute(
        "SELECT transaction_count,end_time FROM signal_tapes "
        "WHERE signature=? AND wallet=? AND mint=?",
        (row["signature"], row["wallet"], row["mint"]),
    ).fetchone()
    end_time = int(existing[1]) if existing else int(row["block_time"]) + seconds_after
    if existing:
        last = connection.execute(
            "SELECT slot,transaction_index,ordinal,block_time FROM signal_tape_transactions "
            "WHERE source_signature=? AND wallet=? AND mint=? ORDER BY ordinal DESC LIMIT 1",
            (row["signature"], row["wallet"], row["mint"]),
        ).fetchone()
        cursor = f"{last[0]}:{last[1]}"
        ordinal_base = int(last[2]) + 1
        if int(last[3]) >= end_time:
            stored_count = connection.execute(
                "SELECT COUNT(*) FROM signal_tape_transactions "
                "WHERE source_signature=? AND wallet=? AND mint=?",
                (row["signature"], row["wallet"], row["mint"]),
            ).fetchone()[0]
            with connection:
                connection.execute(
                    "UPDATE signal_tapes SET transaction_count=?,complete=1 "
                    "WHERE signature=? AND wallet=? AND mint=?",
                    (stored_count, row["signature"], row["wallet"], row["mint"]),
                )
            return 0, 0
    else:
        cursor = f"{row['slot']}:{row['transaction_index']}"
        ordinal_base = 0
    compressor = zstandard.ZstdCompressor(level=3)
    total = 0
    calls = 0
    first_cursor = cursor
    final_path = ""
    while True:
        result = post_rpc(url, {
            "jsonrpc": "2.0", "id": "strategy3-signal-tape",
            "method": "getTransactionsForAddress",
            "params": [row["token_vault"], {
                "transactionDetails": "full", "limit": limit, "sortOrder": "asc",
                "paginationToken": cursor, "encoding": "jsonParsed",
                "maxSupportedTransactionVersion": 0,
                "filters": {"status": "succeeded", "blockTime": {"lte": end_time}},
            }],
        })
        calls += 1
        data = result.get("data") or []
        next_cursor = result.get("paginationToken") or ""
        identity = hashlib.sha256(
            f"{row['signature']}:{row['wallet']}:{row['mint']}:{cursor}:{end_time}".encode()
        ).hexdigest()[:24]
        path = cache / f"{identity}.json.zst"
        atomic_cache(path, result)
        final_path = str(path)
        with connection:
            for offset, transaction in enumerate(data):
                tape_signature = str(transaction["transaction"]["signatures"][0])
                raw = compressor.compress(json.dumps(transaction, separators=(",", ":")).encode())
                connection.execute(
                    "INSERT OR IGNORE INTO signal_tape_transactions VALUES "
                    "(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        row["signature"], row["wallet"], row["mint"], tape_signature,
                        ordinal_base + total + offset, transaction["slot"],
                        transaction.get("transactionIndex"), transaction["blockTime"], raw,
                    ),
                )
            connection.execute(
                "UPDATE api_usage SET calls=calls+1 WHERE method='getTransactionsForAddress'"
            )
        total += len(data)
        if len(data) < limit or not next_cursor:
            break
        cursor = str(next_cursor)
    with connection:
        if existing:
            stored_count = connection.execute(
                "SELECT COUNT(*) FROM signal_tape_transactions "
                "WHERE source_signature=? AND wallet=? AND mint=?",
                (row["signature"], row["wallet"], row["mint"]),
            ).fetchone()[0]
            connection.execute(
                "UPDATE signal_tapes SET transaction_count=?,cache_path=?,complete=1 "
                "WHERE signature=? AND wallet=? AND mint=?",
                (stored_count, final_path, row["signature"], row["wallet"], row["mint"]),
            )
        else:
            connection.execute(
                "INSERT INTO signal_tapes "
                "(signature,wallet,mint,source_cursor,end_time,transaction_count,cache_path,complete) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
                (
                    row["signature"], row["wallet"], row["mint"], first_cursor,
                    end_time, total, final_path,
                ),
            )
    return calls, total


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch one bounded post-signal tape per trade.")
    parser.add_argument("--repository", type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument("--database", type=Path, default=Path("data/strategy3_wallet_history_7d.sqlite"))
    parser.add_argument("--cache", type=Path, default=Path("data/strategy3_signal_tape_cache"))
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--seconds-after", type=int, default=600)
    parser.add_argument(
        "--episode-cooldown-seconds",
        type=int,
        default=0,
        help="fetch only buys preceded by at least this many seconds without a buy of the same mint",
    )
    args = parser.parse_args()
    connection = sqlite3.connect(args.database)
    connection.row_factory = sqlite3.Row
    ensure_schema(connection)
    rows = connection.execute("""
        WITH ordered AS (
          SELECT c.*,
                 LAG(c.block_time) OVER (
                   PARTITION BY c.wallet,c.mint
                   ORDER BY c.block_time,c.slot,c.transaction_index
                 ) AS previous_buy_time
          FROM replay_candidates c
        )
        SELECT c.* FROM ordered c
        LEFT JOIN signal_tapes t
          ON t.signature=c.signature AND t.wallet=c.wallet AND t.mint=c.mint
        WHERE (t.signature IS NULL OR t.complete=0)
          AND (c.previous_buy_time IS NULL OR c.block_time-c.previous_buy_time>=?)
        ORDER BY c.block_time, c.slot, c.transaction_index
    """, (args.episode_cooldown_seconds,)).fetchall()
    print(json.dumps({
        "remaining_signals": len(rows),
        "minimum_first_page_calls": len(rows),
        "minimum_first_page_estimated_credits": len(rows) * 50,
        "transactions_per_tape_cap": args.limit,
        "episode_cooldown_seconds": args.episode_cooldown_seconds,
    }, indent=2), flush=True)
    url = rpc_url(args.repository.resolve())
    total_records = total_calls = 0
    for index, row in enumerate(rows, 1):
        calls, count = collect(connection, url, row, args.cache, args.limit, args.seconds_after)
        total_calls += calls
        total_records += count
        if index % 25 == 0 or index == len(rows):
            print(
                f"[{index}/{len(rows)}] tape_records={total_records} "
                f"api_calls={total_calls} estimated_credits={total_calls * 50}", flush=True,
            )
    print(json.dumps({
        "api_calls_this_invocation": total_calls,
        "estimated_credits_this_invocation": total_calls * 50,
        "tape_transaction_records": total_records,
    }, indent=2))
    connection.close()


if __name__ == "__main__":
    main()
