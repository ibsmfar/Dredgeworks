from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import ssl
import sqlite3
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import zstandard


WSOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
QUOTE_MINTS = {WSOL, USDC}
SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    since_epoch INTEGER NOT NULL,
    until_epoch INTEGER NOT NULL,
    helius_credit_baseline INTEGER,
    page_limit INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS wallets (
    address TEXT PRIMARY KEY,
    chain TEXT NOT NULL,
    label TEXT NOT NULL,
    cohort TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_pages (
    run_id TEXT NOT NULL,
    wallet TEXT NOT NULL,
    request_token TEXT NOT NULL,
    response_token TEXT,
    transaction_count INTEGER NOT NULL,
    cache_path TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (run_id, wallet, request_token)
);
CREATE TABLE IF NOT EXISTS transactions (
    signature TEXT PRIMARY KEY,
    slot INTEGER NOT NULL,
    transaction_index INTEGER,
    block_time INTEGER NOT NULL,
    raw_zstd BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS wallet_transactions (
    signature TEXT NOT NULL,
    wallet TEXT NOT NULL,
    slot INTEGER NOT NULL,
    transaction_index INTEGER,
    block_time INTEGER NOT NULL,
    sol_delta_lamports TEXT NOT NULL,
    wsol_delta_raw TEXT NOT NULL,
    usdc_delta_raw TEXT NOT NULL,
    non_quote_change_count INTEGER NOT NULL,
    classification TEXT NOT NULL,
    PRIMARY KEY (signature, wallet)
);
CREATE TABLE IF NOT EXISTS token_changes (
    signature TEXT NOT NULL,
    wallet TEXT NOT NULL,
    mint TEXT NOT NULL,
    decimals INTEGER NOT NULL,
    pre_raw TEXT NOT NULL,
    post_raw TEXT NOT NULL,
    delta_raw TEXT NOT NULL,
    PRIMARY KEY (signature, wallet, mint)
);
CREATE TABLE IF NOT EXISTS buy_signals (
    signature TEXT NOT NULL,
    wallet TEXT NOT NULL,
    mint TEXT NOT NULL,
    slot INTEGER NOT NULL,
    transaction_index INTEGER,
    block_time INTEGER NOT NULL,
    token_delta_raw TEXT NOT NULL,
    token_decimals INTEGER NOT NULL,
    sol_spent_lamports TEXT NOT NULL,
    usdc_spent_raw TEXT NOT NULL,
    inference_quality TEXT NOT NULL,
    PRIMARY KEY (signature, wallet, mint)
);
CREATE TABLE IF NOT EXISTS api_usage (
    method TEXT PRIMARY KEY,
    calls INTEGER NOT NULL,
    assumed_credits_per_call INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS history_wallet_time ON wallet_transactions(wallet, block_time);
CREATE INDEX IF NOT EXISTS history_signal_time ON buy_signals(block_time, wallet);
"""


@dataclass(frozen=True)
class Wallet:
    chain: str
    address: str
    label: str
    cohort: str


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def rpc_url(repository: Path) -> str:
    load_dotenv(repository / ".env")
    explicit = os.environ.get("SOLANA_RPC_URL")
    if explicit:
        return explicit
    websocket = os.environ.get("SOLANA_WSS_URL")
    if not websocket:
        raise ValueError("SOLANA_RPC_URL or SOLANA_WSS_URL is required")
    if websocket.startswith("wss://"):
        return "https://" + websocket.removeprefix("wss://")
    if websocket.startswith("ws://"):
        return "http://" + websocket.removeprefix("ws://")
    raise ValueError("SOLANA_WSS_URL must begin with ws:// or wss://")


def read_wallets(path: Path) -> list[Wallet]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = [Wallet(**row) for row in csv.DictReader(handle)]
    addresses = [wallet.address for wallet in rows]
    if len(addresses) != len(set(addresses)):
        raise ValueError("wallet manifest contains duplicate addresses")
    return rows


def post_rpc(url: str, payload: dict[str, Any], attempts: int = 5) -> dict[str, Any]:
    body = json.dumps(payload, separators=(",", ":")).encode()
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    for attempt in range(attempts):
        try:
            context = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
            with urllib.request.urlopen(request, timeout=90, context=context) as response:
                result = json.load(response)
            if result.get("error"):
                raise RuntimeError(f"Helius RPC error: {result['error']}")
            return result["result"]
        except (urllib.error.URLError, TimeoutError, RuntimeError):
            if attempt + 1 == attempts:
                raise
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def cache_name(run_id: str, wallet: str, request_token: str) -> str:
    suffix = hashlib.sha256(request_token.encode()).hexdigest()[:16]
    return f"{run_id}-{wallet}-{suffix}.json.zst"


def atomic_cache(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    compressor = zstandard.ZstdCompressor(level=6)
    temporary.write_bytes(compressor.compress(json.dumps(value, separators=(",", ":")).encode()))
    temporary.replace(path)


def signature(transaction: dict[str, Any]) -> str:
    return str(transaction["transaction"]["signatures"][0])


def account_key(entry: Any) -> str:
    return str(entry.get("pubkey", "")) if isinstance(entry, dict) else str(entry)


def token_amounts(transaction: dict[str, Any], wallet: str) -> dict[str, tuple[int, int, int]]:
    amounts: dict[str, list[int]] = {}
    meta = transaction["meta"]
    for side, field in enumerate(("preTokenBalances", "postTokenBalances")):
        for balance in meta.get(field) or []:
            if balance.get("owner") != wallet:
                continue
            mint = str(balance["mint"])
            raw = int(balance["uiTokenAmount"]["amount"])
            decimals = int(balance["uiTokenAmount"]["decimals"])
            current = amounts.setdefault(mint, [0, 0, decimals])
            current[side] += raw
            current[2] = decimals
    return {mint: (values[0], values[1], values[2]) for mint, values in amounts.items()}


def native_delta(transaction: dict[str, Any], wallet: str) -> int:
    keys = [account_key(entry) for entry in transaction["transaction"]["message"]["accountKeys"]]
    pre = transaction["meta"].get("preBalances") or []
    post = transaction["meta"].get("postBalances") or []
    return sum(int(post[index]) - int(pre[index]) for index, key in enumerate(keys) if key == wallet)


def store_transaction(
    connection: sqlite3.Connection,
    wallet: Wallet,
    transaction: dict[str, Any],
) -> None:
    tx_signature = signature(transaction)
    slot = int(transaction["slot"])
    transaction_index = transaction.get("transactionIndex")
    block_time = int(transaction["blockTime"])
    raw = zstandard.ZstdCompressor(level=3).compress(
        json.dumps(transaction, separators=(",", ":")).encode()
    )
    connection.execute(
        "INSERT OR IGNORE INTO transactions VALUES (?, ?, ?, ?, ?)",
        (tx_signature, slot, transaction_index, block_time, raw),
    )
    changes = token_amounts(transaction, wallet.address)
    sol_delta = native_delta(transaction, wallet.address)
    wsol_delta = changes.get(WSOL, (0, 0, 9))[1] - changes.get(WSOL, (0, 0, 9))[0]
    usdc_delta = changes.get(USDC, (0, 0, 6))[1] - changes.get(USDC, (0, 0, 6))[0]
    non_quote = {
        mint: values for mint, values in changes.items()
        if mint not in QUOTE_MINTS and values[1] != values[0]
    }
    positives = [mint for mint, values in non_quote.items() if values[1] > values[0]]
    quote_sol = sol_delta + wsol_delta
    has_token_spend = any(values[1] < values[0] for values in non_quote.values())
    is_buy = bool(positives) and (quote_sol < 0 or usdc_delta < 0 or has_token_spend)
    classification = "buy" if is_buy else "other"
    connection.execute(
        "INSERT OR REPLACE INTO wallet_transactions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tx_signature, wallet.address, slot, transaction_index, block_time,
            str(sol_delta), str(wsol_delta), str(usdc_delta), len(non_quote), classification,
        ),
    )
    for mint, (pre, post, decimals) in changes.items():
        if pre == post:
            continue
        connection.execute(
            "INSERT OR REPLACE INTO token_changes VALUES (?, ?, ?, ?, ?, ?, ?)",
            (tx_signature, wallet.address, mint, decimals, str(pre), str(post), str(post - pre)),
        )
    if is_buy:
        quality = "simple" if len(non_quote) == 1 and len(positives) == 1 else "complex"
        for mint in positives:
            pre, post, decimals = non_quote[mint]
            connection.execute(
                "INSERT OR REPLACE INTO buy_signals VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    tx_signature, wallet.address, mint, slot, transaction_index, block_time,
                    str(post - pre), decimals, str(max(0, -quote_sol)),
                    str(max(0, -usdc_delta)), quality,
                ),
            )


def request_page(
    url: str,
    wallet: Wallet,
    since_epoch: int,
    until_epoch: int,
    page_limit: int,
    pagination_token: str,
) -> dict[str, Any]:
    options: dict[str, Any] = {
        "transactionDetails": "full",
        "limit": page_limit,
        "sortOrder": "desc",
        "encoding": "jsonParsed",
        "maxSupportedTransactionVersion": 0,
        "filters": {
            "status": "succeeded",
            "blockTime": {"gte": since_epoch, "lte": until_epoch},
            "tokenAccounts": "balanceChanged",
        },
    }
    if pagination_token:
        options["paginationToken"] = pagination_token
    return post_rpc(
        url,
        {
            "jsonrpc": "2.0",
            "id": f"strategy3-{wallet.label}",
            "method": "getTransactionsForAddress",
            "params": [wallet.address, options],
        },
    )


def ingest_wallet(
    connection: sqlite3.Connection,
    url: str,
    run_id: str,
    wallet: Wallet,
    since_epoch: int,
    until_epoch: int,
    page_limit: int,
    cache_directory: Path,
) -> tuple[int, int]:
    token = ""
    calls = 0
    records = 0
    while True:
        cached = connection.execute(
            "SELECT response_token, transaction_count FROM api_pages "
            "WHERE run_id=? AND wallet=? AND request_token=?",
            (run_id, wallet.address, token),
        ).fetchone()
        if cached is not None:
            next_token, count = cached
            records += int(count)
            if not next_token or int(count) == 0:
                break
            token = str(next_token)
            continue
        result = request_page(url, wallet, since_epoch, until_epoch, page_limit, token)
        calls += 1
        data = result.get("data") or []
        next_token = result.get("paginationToken") or ""
        path = cache_directory / cache_name(run_id, wallet.address, token)
        atomic_cache(path, result)
        with connection:
            for transaction in data:
                store_transaction(connection, wallet, transaction)
            connection.execute(
                "INSERT INTO api_pages VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, wallet.address, token, next_token, len(data), str(path),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            connection.execute(
                "INSERT INTO api_usage VALUES ('getTransactionsForAddress', ?, 50) "
                "ON CONFLICT(method) DO UPDATE SET calls=calls+1",
                (1,),
            )
        records += len(data)
        print(
            f"{wallet.label}: page_call={calls} records={records} "
            f"next={'yes' if next_token and len(data) == page_limit else 'no'}",
            flush=True,
        )
        if not next_token or len(data) < page_limit:
            break
        token = str(next_token)
    return calls, records


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Cache and index Strategy 3 wallet history.")
    parser.add_argument("--repository", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--wallets", type=Path)
    parser.add_argument("--database", type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--until", help="UTC ISO-8601 end time; defaults to now")
    parser.add_argument("--page-limit", type=int, default=1000)
    parser.add_argument("--credit-baseline", type=int)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    repository = args.repository.resolve()
    wallets_path = args.wallets or repository / "watcher/wallets_strategy3_history.csv"
    database = args.database or repository / "data/strategy3_wallet_history_7d.sqlite"
    cache = args.cache or repository / "data/strategy3_wallet_history_cache"
    until = (
        datetime.fromisoformat(args.until.replace("Z", "+00:00"))
        if args.until else datetime.now(timezone.utc)
    )
    since = until - timedelta(days=args.days)
    wallets = read_wallets(wallets_path)
    solana = [wallet for wallet in wallets if wallet.chain == "solana"]
    database.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database)
    connection.execute("PRAGMA busy_timeout=5000")
    connection.executescript(SCHEMA)
    run_id = hashlib.sha256(
        f"{int(since.timestamp())}:{int(until.timestamp())}:{args.page_limit}".encode()
    ).hexdigest()[:16]
    with connection:
        connection.execute("DELETE FROM wallets WHERE chain != 'solana'")
        connection.execute(
            "INSERT OR IGNORE INTO runs VALUES (?, ?, ?, ?, ?, ?)",
            (
                run_id, datetime.now(timezone.utc).isoformat(), int(since.timestamp()),
                int(until.timestamp()), args.credit_baseline, args.page_limit,
            ),
        )
        connection.executemany(
            "INSERT OR REPLACE INTO wallets VALUES (?, ?, ?, ?)",
            [(wallet.address, wallet.chain, wallet.label, wallet.cohort) for wallet in wallets],
        )
    url = rpc_url(repository)
    total_calls = 0
    total_records = 0
    for index, wallet in enumerate(solana, 1):
        print(f"[{index}/{len(solana)}] {wallet.label} {wallet.address}", flush=True)
        calls, records = ingest_wallet(
            connection, url, run_id, wallet, int(since.timestamp()), int(until.timestamp()),
            args.page_limit, cache,
        )
        total_calls += calls
        total_records += records
    signal_count = connection.execute("SELECT COUNT(*) FROM buy_signals").fetchone()[0]
    unique_transactions = connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    print(json.dumps({
        "database": str(database),
        "cache": str(cache),
        "window_utc": [since.isoformat(), until.isoformat()],
        "manifest_wallets": len(wallets),
        "solana_wallets_ingested": len(solana),
        "non_solana_wallets_deferred": len(wallets) - len(solana),
        "api_calls_this_invocation": total_calls,
        "estimated_credits_this_invocation": total_calls * 50,
        "wallet_transaction_records": total_records,
        "unique_transactions": unique_transactions,
        "candidate_buy_signals": signal_count,
    }, indent=2))
    connection.close()


if __name__ == "__main__":
    main()
