#!/usr/bin/env python3
"""Targeted OHLCV comparison for the initial Strategy 4 case studies."""

import json
import statistics
import subprocess
import time
import urllib.parse
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


TZ = ZoneInfo("America/Toronto")


def epoch(value):
    return int(datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp())


EVENTS = {
    "CHAM": {
        "start": "2026-08-12 21:24", "end": "2026-08-12 23:00", "supply": 974_500_000,
        "anchor": "DrrzhfxDQd6L6iPAyKwNUSkixTTtGn9w3EgBPxUUpYHz",
        "pools": ["DrrzhfxDQd6L6iPAyKwNUSkixTTtGn9w3EgBPxUUpYHz"],
    },
    "BOIUNA": {
        "start": "2026-08-12 22:00", "end": "2026-08-12 22:50", "supply": 997_500_000,
        "anchor": "63jzRKaFYryriZeEt1y7hzBmv2KFX48TWsXzEoiGK6ar",
        "pools": ["63jzRKaFYryriZeEt1y7hzBmv2KFX48TWsXzEoiGK6ar"],
    },
    "TOAD": {
        "start": "2026-08-08 09:45", "end": "2026-08-08 17:00", "supply": 960_600_000,
        "anchor": "Nx9dcwNs3iJxM5YAxshMHE4aYJHdDyyGMhVcmaSgfu8",
        "pools": ["Nx9dcwNs3iJxM5YAxshMHE4aYJHdDyyGMhVcmaSgfu8"],
    },
    "ANSEM": {
        "start": "2026-06-27 08:00", "end": "2026-06-28 00:00", "supply": 1_000_000_000,
        "anchor": "FnzKY6x7entQ1eR3D225dQyT7ybfka4PskBMQhb8L3CC",
        "pools": ["FnzKY6x7entQ1eR3D225dQyT7ybfka4PskBMQhb8L3CC"],
    },
}


def fetch(pool, lower, upper):
    cache_dir = Path(__file__).resolve().parents[2] / "data" / "strategy4_case_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f"{pool}-{lower}-{upper}.json"
    if cache_path.exists():
        return {int(ts): candle for ts, candle in json.loads(cache_path.read_text()).items()}
    rows, before = [], upper + 60
    while True:
        query = urllib.parse.urlencode({"aggregate": 1, "before_timestamp": before, "limit": 1000, "currency": "usd", "token": "base"})
        url = f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{pool}/ohlcv/minute?{query}"
        result = subprocess.run(
            ["curl", "--http1.1", "--max-time", "20", "-fsS", "--retry", "3", "--retry-all-errors", "--retry-delay", "2", url],
            capture_output=True, text=True, check=True,
        )
        batch = json.loads(result.stdout).get("data", {}).get("attributes", {}).get("ohlcv_list", [])
        if not batch:
            break
        rows.extend(batch)
        earliest = min(row[0] for row in batch)
        if earliest <= lower or len(batch) < 1000:
            break
        before = earliest - 1
        time.sleep(2.1)
    time.sleep(2.1)
    candles = {
        int(row[0]): {"o": float(row[1]), "h": float(row[2]), "l": float(row[3]), "c": float(row[4]), "v": float(row[5])}
        for row in rows if lower <= int(row[0]) <= upper
    }
    cache_path.write_text(json.dumps(candles, separators=(",", ":")))
    return candles


def stamp(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%m-%d %H:%M")


def rolling(volume, ts, minutes):
    return sum(volume.get(t, 0) for t in range(ts - (minutes - 1) * 60, ts + 1, 60))


def summarize(name, event):
    start, end = epoch(event["start"]), epoch(event["end"])
    pool_data = {pool: fetch(pool, start - 3600, end) for pool in event["pools"]}
    anchor = pool_data[event["anchor"]]
    volume = defaultdict(float)
    for candles in pool_data.values():
        for ts, candle in candles.items():
            volume[ts] += candle["v"]

    candles = sorted((ts, candle) for ts, candle in anchor.items() if start <= ts <= end)
    if not candles:
        return {"name": name, "error": "no anchor data"}
    first_ts, first = candles[0]
    peak_ts, peak = max(candles, key=lambda item: item[1]["h"])
    minute_range = range((start // 60) * 60, (end // 60) * 60 + 1, 60)
    vol1_ts = max(minute_range, key=lambda ts: volume.get(ts, 0))
    vol5_ts = max(minute_range, key=lambda ts: rolling(volume, ts, 5))
    vol15_ts = max(minute_range, key=lambda ts: rolling(volume, ts, 15))
    event_volume = sum(v for ts, v in volume.items() if start <= ts <= end)
    pre_nonzero = [volume.get(ts, 0) for ts in range((start // 60) * 60 - 3600, (start // 60) * 60, 60) if volume.get(ts, 0) > 0]
    after_peak = [candle for ts, candle in candles if ts > peak_ts]
    later_low = min((candle["l"] for candle in after_peak), default=peak["h"])
    delay_upside = {}
    for delay in (1, 2, 5, 10, 15, 30):
        candidates = [(ts, candle) for ts, candle in candles if ts >= first_ts + delay * 60]
        if candidates:
            entry_ts, entry = candidates[0]
            future_high = max(candle["h"] for ts, candle in candles if ts >= entry_ts)
            delay_upside[str(delay)] = round((future_high / entry["o"] - 1) * 100, 1)

    signal_snapshots = {}
    for threshold in (25_000, 50_000, 100_000, 250_000):
        signal_ts = next((ts for ts in minute_range if rolling(volume, ts, 5) >= threshold), None)
        signal_candle = anchor.get(signal_ts) if signal_ts is not None else None
        if signal_candle:
            future_high = max(candle["h"] for ts, candle in candles if ts >= signal_ts)
            prior_5m_low = min(
                (anchor[ts]["l"] for ts in range(signal_ts - 4 * 60, signal_ts + 1, 60) if ts in anchor),
                default=signal_candle["o"],
            )
            signal_snapshots[str(threshold)] = {
                "time": stamp(signal_ts),
                "close_mcap": round(signal_candle["c"] * event["supply"]),
                "rolling_5m_volume": round(rolling(volume, signal_ts, 5)),
                "five_minute_price_expansion_pct": round((signal_candle["c"] / prior_5m_low - 1) * 100, 1),
                "remaining_upside_from_close_pct": round((future_high / signal_candle["c"] - 1) * 100, 1),
                "minutes_until_peak": round((peak_ts - signal_ts) / 60),
            }

    top_minutes = sorted(((v, ts) for ts, v in volume.items() if start <= ts <= end), reverse=True)[:5]
    before_peak = sum(v for ts, v in volume.items() if start <= ts <= peak_ts)
    return {
        "name": name,
        "first_trade": stamp(first_ts), "start_price": first["o"], "start_mcap": round(first["o"] * event["supply"]),
        "price_peak": stamp(peak_ts), "peak_price": peak["h"], "peak_mcap": round(peak["h"] * event["supply"]),
        "upside_pct": round((peak["h"] / first["o"] - 1) * 100, 1), "minutes_to_peak": round((peak_ts - first_ts) / 60),
        "event_volume_usd": round(event_volume),
        "peak_1m_volume": [stamp(vol1_ts), round(volume[vol1_ts])],
        "peak_5m_volume": [stamp(vol5_ts), round(rolling(volume, vol5_ts, 5))],
        "peak_15m_volume": [stamp(vol15_ts), round(rolling(volume, vol15_ts, 15))],
        "pre_1m_median_nonzero": round(statistics.median(pre_nonzero)) if pre_nonzero else 0,
        "price_peak_trailing_5m_vol": round(rolling(volume, peak_ts, 5)),
        "price_peak_previous_5m_vol": round(sum(volume.get(ts, 0) for ts in range(peak_ts - 9 * 60, peak_ts - 4 * 60, 60))),
        "pct_event_volume_before_price_peak": round(before_peak / event_volume * 100, 1) if event_volume else None,
        "volume_peak_lead_price_peak_minutes": round((peak_ts - vol1_ts) / 60),
        "drawdown_from_peak_to_later_low_pct": round((later_low / peak["h"] - 1) * 100, 1),
        "end_vs_peak_pct": round((candles[-1][1]["c"] / peak["h"] - 1) * 100, 1),
        "max_remaining_upside_by_delay_pct": delay_upside,
        "first_5m_volume_thresholds": signal_snapshots,
        "top_1m_volumes": [[stamp(ts), round(v)] for v, ts in top_minutes],
    }


if __name__ == "__main__":
    for event_name, event_config in EVENTS.items():
        print(json.dumps(summarize(event_name, event_config), indent=2), flush=True)
