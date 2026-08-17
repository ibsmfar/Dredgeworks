#!/usr/bin/env python3
"""Find a small matched-control set for Strategy 4 from locally observed launches."""

import csv
import json
import sqlite3
import subprocess
import time
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data" / "kill_trenches.sqlite"
CACHE = ROOT / "data" / "strategy4_control_cache"
ARTIFACTS = ROOT / "analysis" / "artifacts" / "strategy4_matched_controls"
SOL = "So11111111111111111111111111111111111111112"


def curl_json(url, cache_path, delay=0.0):
    if cache_path.exists():
        return json.loads(cache_path.read_text())
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["curl", "--http1.1", "--max-time", "30", "-fsS", "--retry", "5", "--retry-all-errors", "--retry-delay", "3", url],
        capture_output=True, text=True, check=True,
    )
    payload = json.loads(result.stdout)
    cache_path.write_text(json.dumps(payload, separators=(",", ":")))
    if delay:
        time.sleep(delay)
    return payload


def candidates(connection):
    rows = [dict(row) for row in connection.execute("""
        SELECT c.mint, c.event_timestamp AS completion_time,
               c.event_timestamp-l.event_timestamp AS graduation_seconds,
               COUNT(t.signature) AS curve_trades,
               COUNT(DISTINCT CASE WHEN t.is_buy=1 THEN t.user END) AS curve_buyers,
               SUM(CASE WHEN t.is_buy=1 THEN CAST(t.sol_amount AS REAL) ELSE 0 END)/1e9 AS curve_buy_sol
        FROM completions c
        JOIN launches l USING(mint)
        LEFT JOIN trades t ON t.mint=c.mint AND t.event_timestamp<=c.event_timestamp
        GROUP BY c.mint
    """)]
    buckets = defaultdict(list)
    for row in rows:
        age = row["graduation_seconds"]
        bucket = "instant" if age == 0 else "1_10" if age <= 10 else "11_30" if age <= 30 else "31_60" if age <= 60 else "61_120" if age <= 120 else "over_120"
        buckets[bucket].append(row)
    # This remains cheap: pair discovery for all 152 completions, followed by one
    # candle request only for completions with a resolvable PumpSwap pool.
    limits = {bucket: len(rows) for bucket in buckets}
    selected = []
    for bucket, limit in limits.items():
        ranked = sorted(buckets[bucket], key=lambda row: (row["curve_buyers"], row["curve_buy_sol"]), reverse=True)
        for row in ranked[:limit]:
            row["graduation_bucket"] = bucket
            selected.append(row)
    return selected


def resolve_pool(row):
    mint = row["mint"]
    payload = curl_json(
        f"https://api.dexscreener.com/token-pairs/v1/solana/{mint}",
        CACHE / "pairs" / f"{mint}.json", delay=0.15,
    )
    pools = [
        pair for pair in payload
        if pair.get("dexId") == "pumpswap"
        and pair.get("baseToken", {}).get("address") == mint
        and pair.get("quoteToken", {}).get("address") == SOL
    ]
    if not pools:
        return None
    completion_ms = row["completion_time"] * 1000
    return min(pools, key=lambda pair: abs((pair.get("pairCreatedAt") or completion_ms) - completion_ms))["pairAddress"]


def candles(pool, start, end):
    url = (
        f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{pool}/ohlcv/minute"
        f"?aggregate=1&before_timestamp={end}&limit=1000&currency=usd&token=base"
    )
    payload = curl_json(url, CACHE / "candles" / f"{pool}-{start}-{end}.json", delay=2.2)
    return {
        int(item[0]): {"o": float(item[1]), "h": float(item[2]), "l": float(item[3]), "c": float(item[4]), "v": float(item[5])}
        for item in payload.get("data", {}).get("attributes", {}).get("ohlcv_list", [])
        if start <= int(item[0]) <= end
    }


def analyze(row, tape):
    timestamps = sorted(tape)
    volume = {ts: tape[ts]["v"] for ts in timestamps}
    trigger = None
    for ts in timestamps:
        rolling = sum(volume.get(t, 0) for t in range(ts - 240, ts + 1, 60))
        market_cap = tape[ts]["c"] * 1_000_000_000
        if rolling >= 100_000 and market_cap < 1_000_000 and rolling / market_cap >= 0.10:
            trigger = (ts, rolling, market_cap)
            break
    result = dict(row)
    result["qualifies"] = bool(trigger)
    if not trigger:
        result["peak_5m_volume"] = round(max((sum(volume.get(t, 0) for t in range(ts - 240, ts + 1, 60)) for ts in timestamps), default=0), 2)
        return result
    ts, rolling, market_cap = trigger
    # A five-minute rolling-volume signal is known at candle close. Entering on
    # the next candle avoids counting an already-observed intraminute high.
    entry_options = [(t, tape[t]) for t in timestamps if t > ts]
    if not entry_options:
        result["qualifies"] = False
        result["error"] = "no executable candle after signal"
        return result
    entry_ts, entry_candle = entry_options[0]
    entry = entry_candle["o"]
    future = [(t, tape[t]) for t in timestamps if t >= entry_ts]
    peak_ts, peak = max(future, key=lambda item: item[1]["h"])
    trough_ts, trough = min(future, key=lambda item: item[1]["l"])
    result.update({
        "signal_time": ts,
        "modeled_entry_time": entry_ts,
        "signal_mcap": round(market_cap, 2),
        "signal_5m_volume": round(rolling, 2),
        "signal_volume_mcap_ratio": round(rolling / market_cap, 4),
        "remaining_upside_pct": round((peak["h"] / entry - 1) * 100, 2),
        "maximum_adverse_excursion_pct": round((trough["l"] / entry - 1) * 100, 2),
        "minutes_to_peak": round((peak_ts - entry_ts) / 60),
        "peak_mcap": round(peak["h"] * 1_000_000_000, 2),
        "end_return_pct": round((future[-1][1]["c"] / entry - 1) * 100, 2),
    })
    return result


def main():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    selected = candidates(connection)
    connection.close()
    results = []
    for index, row in enumerate(selected, 1):
        try:
            pool = resolve_pool(row)
            if not pool:
                results.append({**row, "qualifies": False, "error": "PumpSwap pool unresolved"})
                continue
            row["pool"] = pool
            tape = candles(pool, row["completion_time"] - 60, row["completion_time"] + 3 * 3600)
            results.append(analyze(row, tape))
        except Exception as error:
            results.append({**row, "qualifies": False, "error": str(error)})
        print(f"[{index}/{len(selected)}] qualifies={results[-1].get('qualifies')} mint={row['mint']}", flush=True)

    fields = sorted({key for row in results for key in row})
    with (ARTIFACTS / "controls.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(results)
    (ARTIFACTS / "controls.json").write_text(json.dumps(results, indent=2))
    qualified = [row for row in results if row.get("qualifies")]
    print(json.dumps({
        "sampled": len(results),
        "qualified": len(qualified),
        "false_candidates_under_30pct_mfe": sum(row.get("remaining_upside_pct", 10**9) < 30 for row in qualified),
        "artifacts": str(ARTIFACTS),
    }, indent=2))


if __name__ == "__main__":
    main()
