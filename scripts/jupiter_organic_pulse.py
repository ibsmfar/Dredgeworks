#!/usr/bin/env python3
"""Capture Jupiter's 5m traded, trending, and organic token rankings."""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path


BASE_URL = "https://api.jup.ag/tokens/v2"
CATEGORIES = ("toptrending", "toptraded", "toporganicscore")


def fetch(category: str, limit: int) -> list[dict]:
    url = f"{BASE_URL}/{category}/5m?limit={limit}"
    for attempt in range(4):
        try:
            result = subprocess.run(
                [
                    "curl", "--fail-with-body", "--silent", "--show-error",
                    "--max-time", "20", "--header", "Accept: application/json",
                    "--user-agent", "kill-trenches-jupiter-pulse/1.0", url,
                ],
                check=True, capture_output=True, text=True,
            )
            payload = json.loads(result.stdout)
            if not isinstance(payload, list):
                raise ValueError(f"unexpected {category} response")
            return payload
        except (subprocess.CalledProcessError, json.JSONDecodeError, ValueError):
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError("unreachable")


def flatten(pulse: int, captured_at: str, category: str, tokens: list[dict]) -> list[dict]:
    rows = []
    for rank, token in enumerate(tokens, start=1):
        stats = token.get("stats5m") or {}
        audit = token.get("audit") or {}
        rows.append(
            {
                "pulse": pulse,
                "captured_at_utc": captured_at,
                "category": category,
                "rank": rank,
                "token_address": token.get("id"),
                "symbol": token.get("symbol"),
                "name": token.get("name"),
                "organic_score": token.get("organicScore"),
                "organic_label": token.get("organicScoreLabel"),
                "is_sus": audit.get("isSus"),
                "mcap_usd": token.get("mcap"),
                "fdv_usd": token.get("fdv"),
                "liquidity_usd": token.get("liquidity"),
                "holder_count": token.get("holderCount"),
                "price_change_m5_pct": stats.get("priceChange"),
                "volume_change_m5_pct": stats.get("volumeChange"),
                "buy_volume_m5_usd": stats.get("buyVolume"),
                "sell_volume_m5_usd": stats.get("sellVolume"),
                "buy_organic_volume_m5_usd": stats.get("buyOrganicVolume"),
                "sell_organic_volume_m5_usd": stats.get("sellOrganicVolume"),
                "buys_m5": stats.get("numBuys"),
                "sells_m5": stats.get("numSells"),
                "traders_m5": stats.get("numTraders"),
                "organic_buyers_m5": stats.get("numOrganicBuyers"),
                "net_buyers_m5": stats.get("numNetBuyers"),
                "updated_at": token.get("updatedAt"),
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pulses", type=int, default=10)
    parser.add_argument("--interval", type=float, default=60.0)
    parser.add_argument("--request-spacing", type=float, default=2.1)
    parser.add_argument("--limit", type=int, default=100)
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
        payloads = {}
        for index, category in enumerate(CATEGORIES):
            if index:
                time.sleep(args.request_spacing)
            payloads[category] = fetch(category, args.limit)

        (args.output / f"pulse_{pulse:02d}.json").write_text(
            json.dumps({"pulse": pulse, "captured_at_utc": captured_at, "feeds": payloads}),
            encoding="utf-8",
        )

        rows = [
            row
            for category, tokens in payloads.items()
            for row in flatten(pulse, captured_at, category, tokens)
        ]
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
                    "counts": {key: len(value) for key, value in payloads.items()},
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
