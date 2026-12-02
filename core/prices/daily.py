"""Documented SOL/USD rates known by the Toronto cohort-day boundary.

The historical one-rate-per-day policy is preserved. Loading these helpers does
not read price files; callers supply local inputs when requesting a rate.
"""

import hashlib
import json
from datetime import datetime
from zoneinfo import ZoneInfo
from core.util.paths import REPOSITORY_ROOT
from core.util.research_io import write_plain as write


def daily_rate(path, day):
    data = json.loads(path.read_text())
    start = int(
        datetime.fromisoformat(day)
        .replace(tzinfo=ZoneInfo("America/Toronto"))
        .timestamp()
    )
    if data["day"] != day or data["quote_asset"] != "SOL" or not data["source"]:
        raise ValueError("FX day/asset/source mismatch")
    if not start - 86400 <= data["available_at_epoch"] <= start:
        raise ValueError(
            "Use a documented rate available by graduation-day start, within preceding 24h"
        )
    rate = float(data["usd_per_quote"])
    if not 0 < rate < float("inf"):
        raise ValueError("Invalid daily rate")
    return rate, data


def reference(day, out, *, root=REPOSITORY_ROOT):
    folder = root / "data/ml_model/daily/reference"
    p = folder / f"sol_usd_{day}.json"
    if not p.exists():
        p = folder / f"sol_usd_{day}_context6h.json"
    data = json.loads(p.read_text())
    if (
        data["source"] != "coinbase_exchange_public_candles"
        or data["granularity_seconds"] != 60
    ):
        raise ValueError("Unexpected FX source")
    start = int(
        datetime.fromisoformat(day)
        .replace(tzinfo=ZoneInfo("America/Toronto"))
        .timestamp()
    )
    c = max(
        (
            c
            for c in data["candles"]
            if c["start_epoch"] + 60 <= start and not c.get("forward_filled", False)
        ),
        key=lambda c: c["start_epoch"],
    )
    info = dict(
        day=day,
        quote_asset="SOL",
        usd_per_quote=c["close_usd"],
        available_at_epoch=c["start_epoch"] + 60,
        source=str(p),
        source_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
        candle=c,
    )
    target = out / f"fx_{day}.json"
    write(target, info)
    rate, _ = daily_rate(target, day)
    return rate, info
