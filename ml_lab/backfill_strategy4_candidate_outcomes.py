#!/usr/bin/env python3
"""Backfill the 30-minute Strategy 4 candidate outcomes from Helius.

Candidate timestamps come from the recorded live database.  Only the interval
after the four-minute observation is fetched.  Overlapping intervals for the
same mint and pool are merged.  Raw Helius pages are checksummed and resumable;
compact decoded pool-price points are written separately.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import zstandard as zstd

from backfill_daily import RpcClient
from decode_enrichment_windows import decode_swap_with_reason
from probe_pump_migrations_helius import get_api_key


DEFAULT_DB = Path("data/strategy4_helius_live_paper.sqlite")
DEFAULT_UNIVERSE = Path("data/ml_universe/universe.sqlite")
DEFAULT_EPISODES = Path(
    "data/entry_evaluation_model_v1/historical/live_candidate_episodes/episodes.jsonl"
)
DEFAULT_OUTPUT = Path(
    "data/entry_evaluation_model_v1/historical/helius_outcome_backfill"
)
WSOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT = "Es9vMFrzaCERmJfrF4H2FYD8gVdQ2Y6iAqoKXGQzjKq"
STABLES = {USDC, USDT}
PAGE_LIMIT = 1000
REQUEST_CREDITS = 50


@dataclass(frozen=True)
class EpisodeWindow:
    candidate_id: int
    run_id: int
    mint: str
    pool: str
    protocol: str
    quote_mint: str | None
    start_epoch: int
    end_epoch_exclusive: int


@dataclass(frozen=True)
class FetchWindow:
    id: int
    mint: str
    pool: str
    protocol: str
    quote_mint: str | None
    start_epoch: int
    end_epoch_exclusive: int
    candidate_ids: tuple[int, ...]


class CreditBudget:
    def __init__(self, maximum: int | None) -> None:
        self.maximum = maximum
        self.spent = 0
        self.lock = threading.Lock()

    def charge(self) -> None:
        with self.lock:
            if self.maximum is not None and self.spent + REQUEST_CREDITS > self.maximum:
                raise RuntimeError("helius_credit_budget_exhausted")
            self.spent += REQUEST_CREDITS


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def atomic_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with temporary.open("wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def atomic_json(path: Path, value: Any) -> None:
    atomic_bytes(path, (json.dumps(value, sort_keys=True) + "\n").encode())


def parse_pool_detail(detail: str) -> tuple[str, str] | None:
    if detail in {"no_supported_pool", "helius_disconnected"} or ":" not in detail:
        return None
    protocol, rest = detail.split(":", 1)
    pool = rest.split(":", 1)[0]
    if not pool:
        return None
    return protocol, pool


def load_pool_statuses(connection: sqlite3.Connection) -> dict[tuple[int, str], list[tuple[datetime, str, str]]]:
    grouped: dict[tuple[int, str], list[tuple[datetime, str, str]]] = defaultdict(list)
    for row in connection.execute(
        """
        SELECT run_id,mint,observed_at,detail
        FROM exact_flow_status
        WHERE ready=1
        ORDER BY observed_at
        """
    ):
        parsed = parse_pool_detail(str(row["detail"]))
        if parsed is None:
            continue
        protocol, pool = parsed
        grouped[(int(row["run_id"]), str(row["mint"]))].append(
            (parse_time(str(row["observed_at"])), protocol, pool)
        )
    return grouped


def load_universe_pools(path: Path) -> dict[str, tuple[str, str | None]]:
    uri = f"file:{path.resolve()}?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    try:
        return {
            str(mint): (str(pool), str(quote) if quote else None)
            for mint, pool, quote in connection.execute(
                "SELECT mint,pool,quote_mint FROM graduated_mints"
            )
        }
    finally:
        connection.close()


def choose_status(
    statuses: list[tuple[datetime, str, str]], seen_at: datetime
) -> tuple[str, str] | None:
    if not statuses:
        return None
    _, protocol, pool = min(statuses, key=lambda row: abs((row[0] - seen_at).total_seconds()))
    return protocol, pool


def plan_episode_windows(
    database: Path, universe: Path, episodes_path: Path
) -> tuple[list[EpisodeWindow], list[dict[str, Any]]]:
    uri = f"file:{database.resolve()}?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    try:
        statuses = load_pool_statuses(connection)
    finally:
        connection.close()
    universe_pools = load_universe_pools(universe)
    planned: list[EpisodeWindow] = []
    unresolved: list[dict[str, Any]] = []
    for line in episodes_path.open():
        episode = json.loads(line)
        candidate = episode["candidate"]
        run_id = int(candidate["run_id"])
        mint = str(candidate["mint"])
        seen_at = parse_time(str(candidate["seen_at"]))
        selected = choose_status(statuses.get((run_id, mint), []), seen_at)
        quote_mint: str | None = None
        if selected is not None:
            protocol, pool = selected
            if protocol == "pumpswap":
                quote_mint = WSOL
            elif mint in universe_pools and universe_pools[mint][0] == pool:
                quote_mint = universe_pools[mint][1]
        elif mint in universe_pools:
            pool, quote_mint = universe_pools[mint]
            protocol = "universe_pool"
        else:
            unresolved.append({
                "candidate_id": int(candidate["id"]),
                "run_id": run_id,
                "mint": mint,
                "seen_at": candidate["seen_at"],
                "reason": "no_recorded_or_universe_pool",
            })
            continue
        start = seen_at + timedelta(minutes=4)
        end = start + timedelta(minutes=30)
        planned.append(EpisodeWindow(
            candidate_id=int(candidate["id"]),
            run_id=run_id,
            mint=mint,
            pool=pool,
            protocol=protocol,
            quote_mint=quote_mint,
            start_epoch=int(start.timestamp()),
            end_epoch_exclusive=int(end.timestamp()) + 1,
        ))
    return planned, unresolved


def merge_windows(episodes: list[EpisodeWindow]) -> list[FetchWindow]:
    grouped: dict[tuple[str, str, str, str | None], list[EpisodeWindow]] = defaultdict(list)
    for row in episodes:
        grouped[(row.mint, row.pool, row.protocol, row.quote_mint)].append(row)
    merged: list[tuple[str, str, str, str | None, int, int, list[int]]] = []
    for (mint, pool, protocol, quote), rows in sorted(grouped.items()):
        current: list[Any] | None = None
        for row in sorted(rows, key=lambda value: (value.start_epoch, value.end_epoch_exclusive)):
            if current is None or row.start_epoch > current[5]:
                if current is not None:
                    merged.append(tuple(current))
                current = [mint, pool, protocol, quote, row.start_epoch, row.end_epoch_exclusive, [row.candidate_id]]
            else:
                current[5] = max(current[5], row.end_epoch_exclusive)
                current[6].append(row.candidate_id)
        if current is not None:
            merged.append(tuple(current))
    return [
        FetchWindow(index, mint, pool, protocol, quote, start, end, tuple(sorted(set(ids))))
        for index, (mint, pool, protocol, quote, start, end, ids) in enumerate(merged, 1)
    ]


def page_paths(root: Path, window_id: int, ordinal: int) -> tuple[Path, Path]:
    directory = root / "raw" / f"{window_id:06d}"
    return directory / f"{ordinal:05d}.json.zst", directory / f"{ordinal:05d}.meta.json"


def resume_state(root: Path, window: FetchWindow) -> tuple[int, str | None, bool]:
    ordinal = 0
    token: str | None = None
    while True:
        data_path, meta_path = page_paths(root, window.id, ordinal)
        if not meta_path.exists():
            if data_path.exists():
                data_path.unlink()
            return ordinal, token, False
        meta = json.loads(meta_path.read_text())
        if meta["window_id"] != window.id or meta["request_token"] != token:
            raise RuntimeError(f"broken raw page chain for window {window.id}")
        compressed = data_path.read_bytes()
        if hashlib.sha256(compressed).hexdigest() != meta["sha256"]:
            raise RuntimeError(f"raw page checksum mismatch: {data_path}")
        token = meta["response_token"]
        ordinal += 1
        if token is None:
            return ordinal, None, True


def commit_page(
    root: Path,
    window: FetchWindow,
    ordinal: int,
    request_token: str | None,
    response_token: str | None,
    transactions: list[dict[str, Any]],
) -> None:
    raw = json.dumps(transactions, separators=(",", ":"), sort_keys=True).encode()
    compressed = zstd.ZstdCompressor(level=4).compress(raw)
    data_path, meta_path = page_paths(root, window.id, ordinal)
    atomic_bytes(data_path, compressed)
    atomic_json(meta_path, {
        "window_id": window.id,
        "page_ordinal": ordinal,
        "request_token": request_token,
        "response_token": response_token,
        "transactions": len(transactions),
        "first_block_time": transactions[0].get("blockTime") if transactions else None,
        "last_block_time": transactions[-1].get("blockTime") if transactions else None,
        "compressed_bytes": len(compressed),
        "sha256": hashlib.sha256(compressed).hexdigest(),
    })


def fetch_window(
    root: Path, window: FetchWindow, rpc: RpcClient, budget: CreditBudget
) -> dict[str, Any]:
    ordinal, token, complete = resume_state(root, window)
    if complete:
        return {"window_id": window.id, "status": "cached", "pages": ordinal}
    start_ordinal = ordinal
    try:
        while True:
            options: dict[str, Any] = {
                "transactionDetails": "full",
                "sortOrder": "asc",
                "limit": PAGE_LIMIT,
                "commitment": "finalized",
                "encoding": "jsonParsed",
                "maxSupportedTransactionVersion": 0,
                "filters": {
                    "blockTime": {"gte": window.start_epoch, "lt": window.end_epoch_exclusive},
                    "status": "succeeded",
                    "tokenTransfer": {"mint": window.mint},
                },
            }
            if token:
                options["paginationToken"] = token
            budget.charge()
            result = rpc.call("getTransactionsForAddress", [window.pool, options]) or {}
            transactions = result.get("data") or []
            next_token = result.get("paginationToken")
            if not isinstance(transactions, list):
                raise RuntimeError("invalid Helius transaction page")
            commit_page(root, window, ordinal, token, next_token, transactions)
            ordinal += 1
            token = next_token
            if token is None:
                return {"window_id": window.id, "status": "complete", "pages": ordinal - start_ordinal}
    except Exception as exc:
        return {"window_id": window.id, "status": "error", "error": str(exc)}


def transaction_mints(transaction: dict[str, Any]) -> set[str]:
    result: set[str] = set()
    meta = transaction.get("meta") or {}
    for key in ("preTokenBalances", "postTokenBalances"):
        for row in meta.get(key) or []:
            if row.get("mint"):
                result.add(str(row["mint"]))
    return result


def infer_quote_mint(transactions: list[dict[str, Any]], mint: str) -> str | None:
    counts: Counter[str] = Counter()
    for transaction in transactions[:100]:
        for value in transaction_mints(transaction) - {mint}:
            if value == WSOL or value in STABLES:
                counts[value] += 1
    return counts.most_common(1)[0][0] if counts else None


def load_raw_transactions(root: Path, window: FetchWindow) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    ordinal = 0
    decompressor = zstd.ZstdDecompressor()
    while True:
        data_path, meta_path = page_paths(root, window.id, ordinal)
        if not meta_path.exists():
            break
        rows.extend(json.loads(decompressor.decompress(data_path.read_bytes())))
        meta = json.loads(meta_path.read_text())
        ordinal += 1
        if meta["response_token"] is None:
            break
    return rows


def decode_window(root: Path, window: FetchWindow) -> dict[str, Any]:
    transactions = load_raw_transactions(root, window)
    quote_mint = window.quote_mint or infer_quote_mint(transactions, window.mint)
    points: list[dict[str, Any]] = []
    reasons: Counter[str] = Counter()
    seen: set[str] = set()
    if quote_mint is not None:
        for transaction in transactions:
            swap, reason = decode_swap_with_reason(transaction, window.mint, window.pool, quote_mint)
            reasons[reason] += 1
            if swap is None or swap.signature in seen:
                continue
            seen.add(swap.signature)
            price = swap.pool_price_quote or swap.execution_price_quote
            if price is None or price <= 0:
                continue
            points.append({
                "epoch": swap.block_time,
                "slot": swap.slot,
                "signature": swap.signature,
                "price_quote": price,
            })
    points.sort(key=lambda row: (row["epoch"], row["slot"], row["signature"]))
    output = {
        "schema_version": "strategy4-helius-price-window-v1",
        "window": asdict(window),
        "quote_mint": quote_mint,
        "transactions": len(transactions),
        "decoded_prices": len(points),
        "decode_reasons": dict(reasons),
        "prices": points,
    }
    atomic_json(root / "decoded" / f"{window.id:06d}.json", output)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--universe", type=Path, default=DEFAULT_UNIVERSE)
    parser.add_argument("--episodes", type=Path, default=DEFAULT_EPISODES)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--workers", type=int, default=24)
    parser.add_argument(
        "--max-rpc-credits",
        type=int,
        default=0,
        help="optional credit ceiling; 0 means unlimited",
    )
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()

    episodes, unresolved = plan_episode_windows(args.database, args.universe, args.episodes)
    windows = merge_windows(episodes)
    args.output.mkdir(parents=True, exist_ok=True)
    atomic_json(args.output / "plan.json", {
        "episode_windows": len(episodes),
        "fetch_windows": len(windows),
        "unresolved_episodes": len(unresolved),
        "unresolved_mints": len({row["mint"] for row in unresolved}),
        "windows": [asdict(window) for window in windows],
    })
    atomic_json(args.output / "unresolved.json", unresolved)
    if args.plan_only:
        print(json.dumps({
            "episode_windows": len(episodes), "fetch_windows": len(windows),
            "unresolved_episodes": len(unresolved),
        }, sort_keys=True))
        return

    load_dotenv(Path(".env"))
    api_key = get_api_key()
    if not api_key:
        raise SystemExit("Helius API key is required")
    budget = CreditBudget(args.max_rpc_credits or None)
    counts: Counter[str] = Counter()
    errors: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(fetch_window, args.output, window, RpcClient(api_key, 45, 4), budget): window
            for window in windows
        }
        for index, future in enumerate(as_completed(futures), 1):
            result = future.result()
            counts[result["status"]] += 1
            if result["status"] == "error":
                errors.append(result)
            if index % 100 == 0:
                print(json.dumps({"finished": index, "total": len(windows), "counts": dict(counts), "credits": budget.spent}), flush=True)

    decoded = []
    for window in windows:
        _, _, complete = resume_state(args.output, window)
        if complete:
            decoded.append(decode_window(args.output, window))
    summary = {
        "status": "complete" if not errors else "partial",
        "episode_windows": len(episodes),
        "fetch_windows": len(windows),
        "unresolved_episodes": len(unresolved),
        "unresolved_mints": len({row["mint"] for row in unresolved}),
        "fetch_counts": dict(counts),
        "rpc_credits": budget.spent,
        "decoded_windows": len(decoded),
        "decoded_price_points": sum(row["decoded_prices"] for row in decoded),
        "errors": errors,
    }
    atomic_json(args.output / "summary.json", summary)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
