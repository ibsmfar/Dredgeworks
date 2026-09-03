#!/usr/bin/env python3
"""Build a conservative Strategy 4 lifetime-$120K market-cap filter.

Phase ``cached`` proves which graduated mints touched the floor inside an
already-materialized trajectory window.  A mint that was only observed below
the floor remains unresolved; sampled windows are not lifetime histories.

Phase ``fetch`` resolves those remaining mints from one-hour GeckoTerminal
OHLCV highs.  Results are checkpointed after every pool so the network scan is
safe to stop and resume.  Nothing in this script modifies the universe DB.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import numpy as np


DEFAULT_UNIVERSE_DB = Path("data/ml_universe/universe.sqlite")
DEFAULT_DAILY_ROOT = Path("data/ml_model/daily")
DEFAULT_OUTPUT_DB = Path("data/ml_model/strategy4_entry_v1/peak_120k_filter.sqlite")
FLOOR_USD = 120_000.0
PUMPFUN_SUPPLY = 1_000_000_000.0
GECKO_BASE = "https://api.geckoterminal.com/api/v2"
USER_AGENT = "kill-trenches-strategy4-120k-filter/1.0"


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS coins (
    mint TEXT PRIMARY KEY,
    pool TEXT NOT NULL,
    migrated_epoch INTEGER NOT NULL,
    cached_rows INTEGER NOT NULL DEFAULT 0,
    cached_max_mcap_usd REAL,
    cached_first_at_or_above_epoch INTEGER,
    external_ohlcv_rows INTEGER,
    external_max_mcap_usd REAL,
    external_first_hour_at_or_above_epoch INTEGER,
    external_checked_at_utc TEXT,
    external_error TEXT,
    status TEXT NOT NULL DEFAULT 'unresolved',
    CHECK (status IN ('cached_survivor','external_survivor','confirmed_below_120k','unresolved'))
);

CREATE INDEX IF NOT EXISTS coins_status_idx ON coins(status);

CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class CachedResult:
    date: str
    rows: tuple[tuple[str, int, float | None, int | None], ...]


def connect_output(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def scan_daily_shard(manifest_path_str: str, floor: float) -> CachedResult:
    manifest_path = Path(manifest_path_str)
    manifest = read_json(manifest_path)
    artifact = manifest_path.with_name("trajectory_v3_usd.npz")
    feature_names = list(manifest["feature_names"])
    mcap_index = feature_names.index("log_market_cap_usd")
    local_mints = [str(value) for value in manifest["mints"]]

    with np.load(artifact) as arrays:
        codes = arrays["mint_code"].astype(np.int64, copy=False)
        epochs = arrays["observation_epoch"].astype(np.int64, copy=False)
        log_mcaps = arrays["features"][:, mcap_index].astype(np.float64, copy=False)
        mcaps = np.exp(log_mcaps)

        output: list[tuple[str, int, float | None, int | None]] = []
        for code in np.unique(codes):
            mask = codes == code
            values = mcaps[mask]
            times = epochs[mask]
            finite = np.isfinite(values)
            if not finite.any():
                output.append((local_mints[int(code)], int(mask.sum()), None, None))
                continue
            values = values[finite]
            times = times[finite]
            maximum = float(values.max())
            crossing = times[values >= floor]
            first = int(crossing.min()) if crossing.size else None
            output.append((local_mints[int(code)], int(mask.sum()), maximum, first))

    return CachedResult(date=str(manifest["date"]), rows=tuple(output))


def seed_universe(conn: sqlite3.Connection, universe_db: Path) -> int:
    source = sqlite3.connect(f"file:{universe_db.resolve()}?mode=ro", uri=True)
    rows = source.execute(
        "SELECT mint,pool,migrated_epoch FROM graduated_mints ORDER BY migrated_epoch,mint"
    ).fetchall()
    source.close()
    with conn:
        conn.executemany(
            """
            INSERT INTO coins(mint,pool,migrated_epoch)
            VALUES (?,?,?)
            ON CONFLICT(mint) DO UPDATE SET
                pool=excluded.pool,
                migrated_epoch=excluded.migrated_epoch
            """,
            rows,
        )
    return len(rows)


def run_cached(args: argparse.Namespace) -> None:
    conn = connect_output(args.output_db)
    universe_count = seed_universe(conn, args.universe_db)
    manifests = sorted(args.daily_root.glob("2026-*/trajectory_v3_usd.manifest.json"))
    if not manifests:
        raise SystemExit(f"no daily trajectory manifests below {args.daily_root}")

    merged: dict[str, tuple[int, float | None, int | None]] = {}
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(scan_daily_shard, str(path), args.floor): path
            for path in manifests
        }
        for future in as_completed(futures):
            result = future.result()
            print(json.dumps({"phase": "cached", "date": result.date, "mints": len(result.rows)}), flush=True)
            for mint, count, maximum, first in result.rows:
                old_count, old_max, old_first = merged.get(mint, (0, None, None))
                new_max = maximum if old_max is None else old_max if maximum is None else max(old_max, maximum)
                new_first = first if old_first is None else old_first if first is None else min(old_first, first)
                merged[mint] = (old_count + count, new_max, new_first)

    with conn:
        conn.executemany(
            """
            UPDATE coins
            SET cached_rows=?, cached_max_mcap_usd=?, cached_first_at_or_above_epoch=?,
                status=CASE WHEN ? IS NOT NULL THEN 'cached_survivor' ELSE 'unresolved' END
            WHERE mint=?
            """,
            ((count, maximum, first, first, mint) for mint, (count, maximum, first) in merged.items()),
        )
        conn.execute(
            "INSERT OR REPLACE INTO metadata(key,value_json) VALUES ('cached_run',?)",
            (json.dumps({
                "finished_at_utc": datetime.now(timezone.utc).isoformat(),
                "floor_usd": args.floor,
                "universe_coins": universe_count,
                "daily_shards": len(manifests),
                "cached_mints_with_rows": len(merged),
                "contract": "cached maxima are lower bounds, never proof a mint stayed below the floor",
            }, sort_keys=True),),
        )
    print_summary(conn)
    conn.close()


def gecko_url(pool: str, before_epoch: int) -> str:
    query = urlencode({
        "aggregate": 1,
        "before_timestamp": before_epoch,
        "limit": 1000,
        "currency": "usd",
        "token": "base",
    })
    return f"{GECKO_BASE}/networks/solana/pools/{pool}/ohlcv/hour?{query}"


def fetch_one(row: tuple[str, str, int], floor: float, timeout: int) -> dict[str, Any]:
    mint, pool, migrated_epoch = row
    # All current universe coins are younger than 1,000 hours.  Anchor just
    # beyond the audit outcome so one response covers the entire lifetime.
    before_epoch = int(time.time()) + 3600
    command = [
        "curl", "--fail-with-body", "--silent", "--show-error",
        "--max-time", str(timeout), "--header", "Accept: application/json",
        "--user-agent", USER_AGENT, gecko_url(pool, before_epoch),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError((result.stdout + result.stderr).strip() or f"curl exit {result.returncode}")
        payload = json.loads(result.stdout)
        values = ((payload.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
        valid = [item for item in values if isinstance(item, list) and len(item) >= 3 and int(item[0]) >= migrated_epoch]
        highs = [(int(item[0]), float(item[2]) * PUMPFUN_SUPPLY) for item in valid]
        maximum = max((value for _, value in highs), default=None)
        crossings = [epoch for epoch, value in highs if value >= floor]
        return {
            "mint": mint, "rows": len(highs), "maximum": maximum,
            "first": min(crossings) if crossings else None, "error": None,
        }
    except Exception as exc:
        return {"mint": mint, "rows": None, "maximum": None, "first": None, "error": str(exc)[:1000]}


def run_fetch(args: argparse.Namespace) -> None:
    conn = connect_output(args.output_db)
    rows = conn.execute(
        """
        SELECT mint,pool,migrated_epoch FROM coins
        WHERE status='unresolved' AND (external_checked_at_utc IS NULL OR external_error IS NOT NULL)
        ORDER BY migrated_epoch,mint
        """
    ).fetchall()
    if args.limit:
        rows = rows[: args.limit]
    if not rows:
        print_summary(conn)
        conn.close()
        return

    interval = 60.0 / args.requests_per_minute
    pending = set()
    submitted = 0
    completed = 0
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        while submitted < len(rows) or pending:
            while submitted < len(rows) and len(pending) < args.workers:
                pending.add(executor.submit(fetch_one, rows[submitted], args.floor, args.timeout))
                submitted += 1
                if submitted < len(rows):
                    time.sleep(interval)
            done = {future for future in pending if future.done()}
            if not done:
                time.sleep(0.1)
                continue
            for future in done:
                value = future.result()
                now = datetime.now(timezone.utc).isoformat()
                status = (
                    "unresolved" if value["error"] or not value["rows"] else
                    "external_survivor" if value["first"] is not None else
                    "confirmed_below_120k"
                )
                with conn:
                    conn.execute(
                        """
                        UPDATE coins SET external_ohlcv_rows=?,external_max_mcap_usd=?,
                            external_first_hour_at_or_above_epoch=?,external_checked_at_utc=?,
                            external_error=?,status=? WHERE mint=?
                        """,
                        (value["rows"], value["maximum"], value["first"], now,
                         value["error"], status, value["mint"]),
                    )
                completed += 1
                if completed % 25 == 0 or value["error"]:
                    print(json.dumps({"phase": "fetch", "completed": completed,
                                      "total": len(rows), "mint": value["mint"],
                                      "status": status, "error": value["error"]}), flush=True)
            pending -= done
    print_summary(conn)
    conn.close()


def print_summary(conn: sqlite3.Connection) -> None:
    summary = dict(conn.execute("SELECT status,count(*) FROM coins GROUP BY status"))
    summary["total"] = sum(summary.values())
    print(json.dumps(summary, sort_keys=True), flush=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("cached", "fetch", "summary"))
    parser.add_argument("--universe-db", type=Path, default=DEFAULT_UNIVERSE_DB)
    parser.add_argument("--daily-root", type=Path, default=DEFAULT_DAILY_ROOT)
    parser.add_argument("--output-db", type=Path, default=DEFAULT_OUTPUT_DB)
    parser.add_argument("--floor", type=float, default=FLOOR_USD)
    parser.add_argument("--workers", type=int, default=8)
    # GeckoTerminal documents an approximate public limit of ten calls/minute.
    # Stay below it because the limit can fluctuate with shared traffic.
    parser.add_argument("--requests-per-minute", type=float, default=8.0)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--limit", type=int)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.floor <= 0 or args.workers <= 0 or args.requests_per_minute <= 0:
        raise SystemExit("floor, workers, and requests-per-minute must be positive")
    if args.phase == "cached":
        run_cached(args)
    elif args.phase == "fetch":
        run_fetch(args)
    else:
        conn = connect_output(args.output_db)
        print_summary(conn)
        conn.close()


if __name__ == "__main__":
    main()
