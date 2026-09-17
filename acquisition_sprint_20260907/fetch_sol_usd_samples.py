#!/usr/bin/env python3
"""Store three sparse causal SOL/USD reference readings per local day."""
from __future__ import annotations

import csv
from datetime import date, datetime, time, timedelta, timezone
import json
import ssl
from pathlib import Path
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo


START = date(2026, 8, 24)
END = date(2026, 9, 7)
ZONE = ZoneInfo("America/Toronto")
OUT = Path(__file__).resolve().parent / "sol_usd_samples.csv"


def fetch(start: datetime, end: datetime) -> list[list[float]]:
    query = urllib.parse.urlencode({
        "granularity": 3600,
        "start": start.astimezone(timezone.utc).isoformat(),
        "end": end.astimezone(timezone.utc).isoformat(),
    })
    request = urllib.request.Request(
        "https://api.exchange.coinbase.com/products/SOL-USD/candles?" + query,
        headers={"User-Agent": "kill-trenches-sparse-reference/1.0"},
    )
    context = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    with urllib.request.urlopen(request, timeout=30, context=context) as response:
        return json.load(response)


def main() -> None:
    lower = datetime.combine(START, time.min, ZONE) - timedelta(hours=2)
    upper = datetime.combine(END + timedelta(days=1), time.min, ZONE)
    split = lower + timedelta(days=8)
    candles = fetch(lower, split) + fetch(split, upper)
    # Coinbase rows are [start, low, high, open, close, volume]. A reading uses
    # the close of the latest fully known one-hour candle at or before target.
    closes = sorted((int(row[0]) + 3600, float(row[4])) for row in candles)
    rows = []
    day = START
    while day <= END:
        for hour in (0, 8, 16):
            target = datetime.combine(day, time(hour), ZONE)
            known = [value for value in closes if value[0] <= int(target.timestamp())]
            if not known:
                raise RuntimeError(f"no preceding SOL/USD candle for {target.isoformat()}")
            sample_epoch, price = known[-1]
            rows.append({
                "local_date": day.isoformat(), "target_local_hour": hour,
                "target_at": target.isoformat(),
                "known_sample_at_utc": datetime.fromtimestamp(sample_epoch, timezone.utc).isoformat(),
                "sol_usd": f"{price:.8f}", "approximate": "true",
                "causal_rule": "latest completed hourly close at or before target",
                "source": "Coinbase Exchange SOL-USD hourly candle",
            })
        day += timedelta(days=1)
    temporary = OUT.with_suffix(".csv.tmp")
    with temporary.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader(); writer.writerows(rows)
    temporary.replace(OUT)
    print(json.dumps({"days": (END - START).days + 1, "samples": len(rows), "output": str(OUT)}))


if __name__ == "__main__":
    main()
