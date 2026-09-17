"""Read-only raw-event arithmetic audit; never scores trading performance."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path
import sqlite3

from backfill_daily import day_window

from .historical_materialize import RawTransactionReader, load_candidates
from .pumpswap_events import transaction_events


def quote_residual(event: dict, *, include_virtual: bool = True) -> int:
    """Observed minus integer curve quote, in raw quote units (not USD)."""
    base = event["pool_base_token_reserves"]
    quote = event["pool_quote_token_reserves"]
    if include_virtual:
        quote += event["virtual_quote_reserves"]
    if event["event"] == "BuyEvent":
        amount = event["base_amount_out"]
        denominator = base - amount
        if denominator <= 0:
            raise ValueError("buy exceeds curve base reserve")
        predicted = (quote * amount + denominator - 1) // denominator
        actual = event["quote_amount_in"]
    elif event["event"] == "SellEvent":
        amount = event["base_amount_in"]
        predicted = quote * amount // (base + amount)
        actual = event["quote_amount_out"]
    else:
        raise ValueError("not a swap event")
    return actual - predicted


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universe-db", type=Path, default=Path("data/ml_universe/universe.sqlite"))
    parser.add_argument("--candidate-manifest", type=Path, required=True)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--mint-limit", type=int, default=10)
    parser.add_argument("--transactions-per-mint", type=int, default=100)
    parser.add_argument("--spool-root", type=Path, action="append")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if min(args.mint_limit, args.transactions_per_mint) <= 0:
        parser.error("sample counts must be positive")
    bounds = day_window(args.date, "America/Toronto")
    seeds = load_candidates(args.candidate_manifest, bounds.start_epoch, bounds.end_epoch_exclusive)[:args.mint_limit]
    connection = sqlite3.connect(f"file:{args.universe_db.resolve()}?mode=ro", uri=True)
    reader = RawTransactionReader(tuple(args.spool_root)) if args.spool_root else RawTransactionReader()
    counts = Counter()
    mismatches = []
    for seed in seeds:
        for codec, blob, signature in connection.execute(
            "SELECT raw_codec,raw_blob,signature FROM exact_transactions "
            "WHERE mint=? AND pool=? AND block_time>=? AND success=1 "
            "ORDER BY block_time,slot,transaction_index,signature LIMIT ?",
            (seed.mint, seed.pool, seed.migrated_epoch, args.transactions_per_mint)):
            raw = reader.read(codec, bytes(blob), signature)
            counts["transactions"] += 1
            for event in transaction_events(raw):
                if event.get("pool") != seed.pool or event["event"] not in {"BuyEvent", "SellEvent"}:
                    continue
                if "virtual_quote_reserves" not in event:
                    counts["missing_virtual"] += 1
                    continue
                residual = quote_residual(event)
                physical_residual = quote_residual(event, include_virtual=False)
                counts["swaps"] += 1
                counts[event["event"]] += 1
                counts["virtual_within_two_raw_units"] += abs(residual) <= 2
                counts["physical_within_two_raw_units"] += abs(physical_residual) <= 2
                if abs(residual) > 2 and len(mismatches) < 20:
                    mismatches.append({"signature": signature, "mint": seed.mint,
                                       "residual_raw_quote": residual, "event": event})
    payload = {"purpose": "arithmetic audit, not population or model performance estimate",
               "selection": "first manifest mints, earliest retained successful transactions",
               "date": args.date.isoformat(), "counts": dict(counts), "mismatches": mismatches}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"counts": dict(counts), "recorded_mismatches": len(mismatches)}))
    connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
