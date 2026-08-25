#!/usr/bin/env python3
"""Seed ML universe from GeckoTerminal Solana new pools.

This is a cheap fallback when the local Pump migration collector DB is not
available. It is coarse: it treats new PumpSwap/Raydium pools whose base mint
looks Pump.fun-origin as graduated/migrated candidates.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ml_db import connect


BASE = "https://api.geckoterminal.com/api/v2"
USER_AGENT = "kill-trenches-ml-universe/0.1"
SUPPORTED_DEXES = {"pumpswap", "raydium", "raydium-cpmm"}


def curl_json(url: str, timeout: int = 30) -> dict[str, Any]:
    for attempt in range(5):
        result = subprocess.run(
            [
                "curl",
                "--fail-with-body",
                "--silent",
                "--show-error",
                "--max-time",
                str(timeout),
                "--header",
                "Accept: application/json",
                "--user-agent",
                USER_AGENT,
                url,
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return json.loads(result.stdout)
        body = result.stdout + result.stderr
        if "429" not in body or attempt == 4:
            raise RuntimeError(body.strip() or f"curl failed with {result.returncode}")
        sleep_seconds = 10 * (attempt + 1)
        print(f"rate limited; sleeping {sleep_seconds}s", file=sys.stderr, flush=True)
        time.sleep(sleep_seconds)
    raise RuntimeError("unreachable")


def scalar(mapping: dict[str, Any], *path: str) -> Any:
    current: Any = mapping
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def parse_dt(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def new_pools_url(page: int) -> str:
    query = urllib.parse.urlencode({"include": "base_token,quote_token,dex", "page": page})
    return f"{BASE}/networks/solana/new_pools?{query}"


def is_pump_origin_mint(mint: str) -> bool:
    return mint.endswith("pump")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ml-db", type=Path, default=Path("data/ml_universe/universe.sqlite"))
    parser.add_argument("--since-hours", type=float, default=24.0)
    parser.add_argument("--pages", type=int, default=10)
    parser.add_argument("--sleep", type=float, default=0.35)
    parser.add_argument(
        "--dex",
        action="append",
        default=[],
        help="DEX id to include; defaults to pumpswap/raydium/raydium-cpmm",
    )
    args = parser.parse_args()

    cutoff = datetime.now(timezone.utc) - timedelta(hours=args.since_hours)
    allowed_dexes = set(args.dex) if args.dex else SUPPORTED_DEXES
    conn = connect(args.ml_db)

    inserted = 0
    scanned = 0
    kept = 0
    stopped_old = False

    for page in range(1, args.pages + 1):
        payload = curl_json(new_pools_url(page))
        rows = payload.get("data") or []
        if not rows:
            break
        for item in rows:
            scanned += 1
            attrs = item.get("attributes") or {}
            relationships = item.get("relationships") or {}
            pool_created_at = attrs.get("pool_created_at")
            if not pool_created_at:
                continue
            created_at = parse_dt(pool_created_at)
            if created_at < cutoff:
                stopped_old = True
                continue
            dex_id = scalar(relationships, "dex", "data", "id") or ""
            if dex_id not in allowed_dexes:
                continue
            mint = (scalar(relationships, "base_token", "data", "id") or "").removeprefix(
                "solana_"
            )
            if not mint or not is_pump_origin_mint(mint):
                continue
            pool = attrs.get("address")
            if not pool:
                continue
            kept += 1
            with conn:
                cursor = conn.execute(
                    """
                    INSERT INTO graduated_mints (
                        mint, pool, bonding_curve, quote_mint, migrated_at_utc,
                        migrated_epoch, migrated_slot, migration_events, source, source_db
                    )
                    VALUES (?, ?, NULL, NULL, ?, ?, NULL, 1, 'geckoterminal_new_pools', NULL)
                    ON CONFLICT(mint) DO UPDATE SET
                        pool=excluded.pool,
                        migrated_at_utc=excluded.migrated_at_utc,
                        migrated_epoch=excluded.migrated_epoch,
                        source=excluded.source,
                        updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                    """,
                    (
                        mint,
                        pool,
                        created_at.isoformat(),
                        int(created_at.timestamp()),
                    ),
                )
                inserted += cursor.rowcount
        print(
            json.dumps(
                {
                    "page": page,
                    "scanned_total": scanned,
                    "kept_total": kept,
                    "cutoff_utc": cutoff.isoformat(),
                }
            ),
            flush=True,
        )
        if stopped_old:
            # Endpoint is newest-first. Once one page contains old rows, later
            # pages are unlikely to add last-day pools.
            break
        time.sleep(args.sleep)

    print(
        f"scanned={scanned} kept={kept} inserted_or_updated={inserted} db={args.ml_db}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
