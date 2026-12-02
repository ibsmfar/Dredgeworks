#!/usr/bin/env python3
"""Cheap peak-market-cap screening for graduated Pump.fun mints.

Uses GeckoTerminal pool metadata/OHLCV as a coarse filter. This intentionally
does not reconstruct swaps or consume Helius credits.
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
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


def parse_dt(value: str) -> datetime:
    value = value.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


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


def pool_url(pool: str) -> str:
    return f"{BASE}/networks/solana/pools/{pool}"


def ohlcv_url(pool: str, before_ts: int, aggregate: int, limit: int) -> str:
    query = urllib.parse.urlencode(
        {
            "aggregate": aggregate,
            "before_timestamp": before_ts,
            "limit": limit,
            "currency": "usd",
            "token": "base",
        }
    )
    return f"{BASE}/networks/solana/pools/{pool}/ohlcv/minute?{query}"


def to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def rows_from_ml_db(
    conn: sqlite3.Connection, since_epoch: int, only_unscreened: bool
) -> list[dict[str, Any]]:
    if only_unscreened:
        query = """
            SELECT g.mint, g.pool, g.migrated_at_utc, g.migrated_epoch
            FROM graduated_mints g
            WHERE g.migrated_epoch >= ?
              AND NOT EXISTS (
                  SELECT 1 FROM peak_mcap_screens s
                  WHERE s.mint = g.mint AND s.source = 'geckoterminal_ohlcv'
              )
            ORDER BY g.migrated_epoch
        """
        return [dict(row) for row in conn.execute(query, (since_epoch,))]
    query = """
        SELECT mint, pool, migrated_at_utc, migrated_epoch
        FROM graduated_mints
        WHERE migrated_epoch >= ?
        ORDER BY migrated_epoch
    """
    return [dict(row) for row in conn.execute(query, (since_epoch,))]


def rows_from_csv(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise SystemExit(f"input CSV not found: {path}")
    return list(csv.DictReader(path.open(encoding="utf-8")))


def infer_supply(attrs: dict[str, Any], default_supply: float) -> tuple[float, str]:
    price = to_float(attrs.get("base_token_price_usd"))
    fdv = to_float(attrs.get("fdv_usd"))
    market_cap = to_float(attrs.get("market_cap_usd"))
    if price and price > 0:
        if fdv and fdv > 0:
            return fdv / price, "geckoterminal_fdv_over_price"
        if market_cap and market_cap > 0:
            return market_cap / price, "geckoterminal_mcap_over_price"
    return default_supply, "default"


def extract_ohlcv_list(payload: dict[str, Any]) -> list[list[Any]]:
    data = payload.get("data") or {}
    attrs = data.get("attributes") or {}
    rows = attrs.get("ohlcv_list") or []
    return rows if isinstance(rows, list) else []


def screen_pool(
    pool: str,
    since_epoch: int,
    until_epoch: int,
    aggregate: int,
    limit: int,
    sleep_seconds: float,
    default_supply: float,
) -> dict[str, Any]:
    meta = curl_json(pool_url(pool))
    attrs = (meta.get("data") or {}).get("attributes") or {}
    supply, supply_source = infer_supply(attrs, default_supply)

    peak_price = None
    peak_epoch = None
    seen_rows = 0
    before = until_epoch

    while before > since_epoch:
        payload = curl_json(ohlcv_url(pool, before, aggregate, limit))
        rows = extract_ohlcv_list(payload)
        if not rows:
            break
        oldest = None
        for row in rows:
            if not isinstance(row, list) or len(row) < 3:
                continue
            epoch = int(row[0])
            high = to_float(row[2])
            if epoch < since_epoch or epoch > until_epoch or high is None:
                continue
            seen_rows += 1
            if peak_price is None or high > peak_price:
                peak_price = high
                peak_epoch = epoch
            oldest = epoch if oldest is None else min(oldest, epoch)
        if oldest is None:
            break
        next_before = oldest - 1
        if next_before >= before:
            break
        before = next_before
        time.sleep(sleep_seconds)

    peak_mcap = peak_price * supply if peak_price is not None else None
    return {
        "pool": pool,
        "supply": supply,
        "supply_source": supply_source,
        "ohlcv_rows": seen_rows,
        "peak_price_usd": peak_price,
        "peak_epoch": peak_epoch,
        "peak_time_utc": datetime.fromtimestamp(peak_epoch, tz=timezone.utc).isoformat()
        if peak_epoch
        else "",
        "peak_mcap_usd": peak_mcap,
        "current_price_usd": attrs.get("base_token_price_usd"),
        "current_mcap_usd": attrs.get("market_cap_usd"),
        "current_fdv_usd": attrs.get("fdv_usd"),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ml-db", type=Path, default=Path("data/ml_universe/universe.sqlite"))
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--since-hours", type=float, default=24.0)
    parser.add_argument("--min-peak-mcap", type=float, default=150_000.0)
    parser.add_argument("--aggregate-minutes", type=int, default=1)
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--sleep", type=float, default=0.35)
    parser.add_argument("--default-supply", type=float, default=1_000_000_000.0)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--only-unscreened", action="store_true")
    args = parser.parse_args()

    now = datetime.now(timezone.utc)
    fallback_since = now - timedelta(hours=args.since_hours)
    ml_conn = connect(args.ml_db)
    rows = (
        rows_from_csv(args.input)
        if args.input
        else rows_from_ml_db(
            ml_conn, int(fallback_since.timestamp()), args.only_unscreened
        )
    )

    if not args.execute:
        print("dry-run; add --execute to fetch GeckoTerminal data")
        for row in rows[:10]:
            pool = row.get("pool", "")
            migrated = row.get("migrated_at_utc") or fallback_since.isoformat()
            since = max(parse_dt(migrated), fallback_since)
            print(
                json.dumps(
                    {
                        "mint": row.get("mint"),
                        "pool": pool,
                        "metadata_url": pool_url(pool),
                        "first_ohlcv_url": ohlcv_url(
                            pool,
                            int(now.timestamp()),
                            args.aggregate_minutes,
                            args.limit,
                        ),
                        "since_utc": since.isoformat(),
                    }
                )
            )
        print(f"planned_rows={len(rows)}")
        return

    fieldnames = [
        "mint",
        "pool",
        "migrated_at_utc",
        "peak_mcap_usd",
        "peak_time_utc",
        "peak_price_usd",
        "qualifies_150k",
        "ohlcv_rows",
        "supply",
        "supply_source",
        "current_mcap_usd",
        "current_fdv_usd",
        "current_price_usd",
    ]
    csv_handle = None
    writer = None
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        csv_handle = args.output.open("w", newline="", encoding="utf-8")
        writer = csv.DictWriter(csv_handle, fieldnames=fieldnames)
        writer.writeheader()

    try:
        for index, row in enumerate(rows, start=1):
            pool = (row.get("pool") or "").strip()
            mint = row.get("mint")
            if not pool or not mint:
                continue
            migrated = row.get("migrated_at_utc") or fallback_since.isoformat()
            since = max(parse_dt(str(migrated)), fallback_since)
            since_epoch = int(since.timestamp())
            until_epoch = int(now.timestamp())
            error = None
            result: dict[str, Any] | None = None
            try:
                result = screen_pool(
                    pool=pool,
                    since_epoch=since_epoch,
                    until_epoch=until_epoch,
                    aggregate=args.aggregate_minutes,
                    limit=args.limit,
                    sleep_seconds=args.sleep,
                    default_supply=args.default_supply,
                )
            except Exception as exc:  # keep batch moving
                error = str(exc)
                print(f"warning: failed {mint} {pool}: {exc}", file=sys.stderr)

            if result is None:
                with ml_conn:
                    ml_conn.execute(
                        """
                        INSERT INTO peak_mcap_screens (
                            mint, pool, screened_at_utc, since_epoch, until_epoch,
                            source, qualifies_150k, min_peak_mcap_usd,
                            supply, supply_source, error
                        )
                        VALUES (?, ?, ?, ?, ?, 'geckoterminal_ohlcv', 0, ?, ?, 'unknown', ?)
                        """,
                        (
                            mint,
                            pool,
                            now.isoformat(),
                            since_epoch,
                            until_epoch,
                            args.min_peak_mcap,
                            args.default_supply,
                            error,
                        ),
                    )
                continue

            peak_mcap = result["peak_mcap_usd"]
            out = {
                "mint": mint,
                "pool": pool,
                "migrated_at_utc": migrated,
                "peak_mcap_usd": f"{peak_mcap:.6f}" if peak_mcap is not None else "",
                "peak_time_utc": result["peak_time_utc"],
                "peak_price_usd": result["peak_price_usd"],
                "qualifies_150k": int(bool(peak_mcap and peak_mcap >= args.min_peak_mcap)),
                "ohlcv_rows": result["ohlcv_rows"],
                "supply": f"{result['supply']:.6f}",
                "supply_source": result["supply_source"],
                "current_mcap_usd": result["current_mcap_usd"],
                "current_fdv_usd": result["current_fdv_usd"],
                "current_price_usd": result["current_price_usd"],
            }
            with ml_conn:
                ml_conn.execute(
                    """
                    INSERT INTO peak_mcap_screens (
                        mint, pool, screened_at_utc, since_epoch, until_epoch,
                        source, peak_mcap_usd, peak_price_usd, peak_epoch,
                        peak_time_utc, qualifies_150k, min_peak_mcap_usd,
                        ohlcv_rows, supply, supply_source, current_mcap_usd,
                        current_fdv_usd, current_price_usd, raw_summary_json
                    )
                    VALUES (?, ?, ?, ?, ?, 'geckoterminal_ohlcv', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mint,
                        pool,
                        now.isoformat(),
                        since_epoch,
                        until_epoch,
                        peak_mcap,
                        result["peak_price_usd"],
                        result["peak_epoch"],
                        result["peak_time_utc"],
                        out["qualifies_150k"],
                        args.min_peak_mcap,
                        result["ohlcv_rows"],
                        result["supply"],
                        result["supply_source"],
                        to_float(result["current_mcap_usd"]),
                        to_float(result["current_fdv_usd"]),
                        to_float(result["current_price_usd"]),
                        json.dumps(result, sort_keys=True),
                    ),
                )
            if writer and csv_handle:
                writer.writerow(out)
                csv_handle.flush()
            print(
                json.dumps(
                    {
                        "index": index,
                        "mint": out["mint"],
                        "peak_mcap_usd": out["peak_mcap_usd"],
                        "qualifies_150k": out["qualifies_150k"],
                    }
                ),
                flush=True,
            )
            time.sleep(args.sleep)
    finally:
        if csv_handle:
            csv_handle.close()


if __name__ == "__main__":
    main()
