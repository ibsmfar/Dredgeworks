#!/usr/bin/env python3
"""Capture repeated GeckoTerminal Solana trending-pool snapshots."""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path


API_URL = "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools"


def fetch_page(page: int, duration: str) -> dict:
    query = urllib.parse.urlencode(
        {"duration": duration, "include": "base_token,dex", "page": page}
    )
    url = f"{API_URL}?{query}"
    for attempt in range(4):
        try:
            result = subprocess.run(
                [
                    "curl",
                    "--fail-with-body",
                    "--silent",
                    "--show-error",
                    "--max-time",
                    "20",
                    "--header",
                    "Accept: application/json",
                    "--user-agent",
                    "kill-trenches-pulse/1.0",
                    url,
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            return json.loads(result.stdout)
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            if attempt == 3:
                raise
            time.sleep(2**attempt)
    raise RuntimeError("unreachable")


def scalar(mapping: dict, *path: str):
    current = mapping
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def flatten(pulse: int, captured_at: str, pages: list[dict]) -> list[dict]:
    rows = []
    for page_number, payload in enumerate(pages, start=1):
        for offset, item in enumerate(payload.get("data", []), start=1):
            attrs = item.get("attributes", {})
            relationships = item.get("relationships", {})
            base_id = scalar(relationships, "base_token", "data", "id") or ""
            dex_id = scalar(relationships, "dex", "data", "id") or ""
            transactions = attrs.get("transactions", {})
            volume = attrs.get("volume_usd", {})
            price_change = attrs.get("price_change_percentage", {})
            rows.append(
                {
                    "pulse": pulse,
                    "captured_at_utc": captured_at,
                    "rank": (page_number - 1) * 20 + offset,
                    "page": page_number,
                    "pool_address": attrs.get("address"),
                    "token_address": base_id.removeprefix("solana_"),
                    "name": attrs.get("name"),
                    "dex": dex_id.removeprefix("solana_"),
                    "pool_created_at": attrs.get("pool_created_at"),
                    "price_usd": attrs.get("base_token_price_usd"),
                    "market_cap_usd": attrs.get("market_cap_usd"),
                    "fdv_usd": attrs.get("fdv_usd"),
                    "liquidity_usd": attrs.get("reserve_in_usd"),
                    "volume_m5_usd": volume.get("m5"),
                    "volume_h1_usd": volume.get("h1"),
                    "volume_h24_usd": volume.get("h24"),
                    "price_change_m5_pct": price_change.get("m5"),
                    "price_change_h1_pct": price_change.get("h1"),
                    "buys_m5": scalar(transactions, "m5", "buys"),
                    "sells_m5": scalar(transactions, "m5", "sells"),
                    "buyers_m5": scalar(transactions, "m5", "buyers"),
                    "sellers_m5": scalar(transactions, "m5", "sellers"),
                }
            )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pulses", type=int, default=10)
    parser.add_argument("--pages", type=int, default=3)
    parser.add_argument("--interval", type=float, default=60.0)
    parser.add_argument("--duration", default="5m", choices=("5m", "1h", "6h", "24h"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    args.output.mkdir(parents=True, exist_ok=True)
    csv_path = args.output / "observations.csv"
    started = time.monotonic()
    fieldnames = None

    for pulse in range(1, args.pulses + 1):
        due = started + (pulse - 1) * args.interval
        if due > time.monotonic():
            time.sleep(due - time.monotonic())

        captured_at = datetime.now(timezone.utc).isoformat()
        pages = [fetch_page(page, args.duration) for page in range(1, args.pages + 1)]
        raw_path = args.output / f"pulse_{pulse:02d}.json"
        raw_path.write_text(
            json.dumps({"pulse": pulse, "captured_at_utc": captured_at, "pages": pages}),
            encoding="utf-8",
        )

        rows = flatten(pulse, captured_at, pages)
        if rows:
            fieldnames = fieldnames or list(rows[0])
            with csv_path.open("a", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                if handle.tell() == 0:
                    writer.writeheader()
                writer.writerows(rows)

        print(
            json.dumps(
                {
                    "pulse": pulse,
                    "captured_at_utc": captured_at,
                    "pools": len(rows),
                    "raw": str(raw_path),
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
