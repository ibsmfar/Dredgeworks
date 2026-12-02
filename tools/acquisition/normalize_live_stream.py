#!/usr/bin/env python3
"""Materialize live canonical transactions into the historical exact_swaps shape."""

from __future__ import annotations
import argparse
import sqlite3
import sys
import time
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.decoding.balances import DECODER_VERSION, decode_swap_with_reason

from core.ingestion.capture import normalize_once as normalize_batch

DECODER = DECODER_VERSION


def normalize_once(path: Path, batch: int) -> int:
    return normalize_batch(
        path, batch, decoder_version=DECODER, decode_swap=decode_swap_with_reason
    )


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--batch", type=int, default=500)
    p.add_argument("--watch", action="store_true")
    p.add_argument("--interval", type=float, default=1.0)
    a = p.parse_args()
    while True:
        try:
            count = normalize_once(a.db, a.batch)
        except sqlite3.OperationalError as exc:
            if a.watch and (
                "no such table" in str(exc) or "unable to open" in str(exc)
            ):
                time.sleep(a.interval)
                continue
            raise
        if not a.watch:
            print(f"normalized={count}")
            return
        if count == 0:
            time.sleep(a.interval)


if __name__ == "__main__":
    main()
