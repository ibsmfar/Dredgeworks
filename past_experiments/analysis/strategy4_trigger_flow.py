#!/usr/bin/env python3
"""Collect narrow Helius tapes and summarize flow after Strategy 4 triggers."""

import csv
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WSOL = "So11111111111111111111111111111111111111112"


CONTROLS = ROOT / "analysis" / "artifacts" / "strategy4_matched_controls" / "controls.csv"
CACHE = ROOT / "data" / "strategy4_helius_flow"
OUTPUT = ROOT / "analysis" / "artifacts" / "strategy4_matched_controls" / "trigger_flow.json"


def account_key(entry):
    return entry["pubkey"] if isinstance(entry, dict) else entry


def rpc_url():
    for raw in (ROOT / ".env").read_text().splitlines():
        if raw.startswith("SOLANA_WSS_URL="):
            return "https://" + raw.split("=", 1)[1].removeprefix("wss://")
        if raw.startswith("SOLANA_RPC_URL="):
            return raw.split("=", 1)[1]
    raise RuntimeError("RPC URL missing")


def post_rpc(payload):
    request = urllib.request.Request(
        rpc_url(), data=json.dumps(payload, separators=(",", ":")).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    for attempt in range(5):
        try:
            context = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
            with urllib.request.urlopen(request, timeout=90, context=context) as response:
                result = json.load(response)
            if result.get("error"):
                raise RuntimeError(result["error"])
            return result["result"]
        except (urllib.error.URLError, TimeoutError, RuntimeError):
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)


def token_amounts(transaction, field):
    result = {}
    for item in transaction["meta"].get(field) or []:
        result[int(item["accountIndex"])] = (
            item.get("owner", ""), item["mint"], int(item["uiTokenAmount"]["amount"]),
            int(item["uiTokenAmount"]["decimals"]),
        )
    return result


def collect(row):
    CACHE.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE / f"{row['mint']}-{row['signal_time']}.json"
    if cache_path.exists():
        return json.loads(cache_path.read_text())
    start, end = int(row["signal_time"]), int(row["signal_time"]) + 300
    token, records = "", []
    while True:
        options = {
            "transactionDetails": "full", "limit": 1000, "sortOrder": "asc",
            "encoding": "jsonParsed", "maxSupportedTransactionVersion": 0,
            "filters": {"status": "succeeded", "blockTime": {"gte": start, "lte": end}},
        }
        if token:
            options["paginationToken"] = token
        result = post_rpc({
            "jsonrpc": "2.0", "id": "strategy4-trigger-flow",
            "method": "getTransactionsForAddress", "params": [row["pool"], options],
        })
        data = result.get("data") or []
        records.extend(data)
        token = result.get("paginationToken") or ""
        if not token or len(data) < 1000:
            break
    if len(records) < 20_000:
        cache_path.write_text(json.dumps(records, separators=(",", ":")))
    return records


def summarize(row, transactions):
    mint, pool = row["mint"], row["pool"]
    events = []
    for transaction in transactions:
        pre, post = token_amounts(transaction, "preTokenBalances"), token_amounts(transaction, "postTokenBalances")
        indices = set(pre) | set(post)
        token_delta = quote_delta = 0
        for index in indices:
            owner, balance_mint, _, decimals = post.get(index) or pre.get(index)
            if owner != pool:
                continue
            before = pre.get(index, (owner, balance_mint, 0, decimals))[2]
            after = post.get(index, (owner, balance_mint, 0, decimals))[2]
            if balance_mint == mint:
                token_delta += after - before
            elif balance_mint == WSOL:
                quote_delta += after - before
        if not token_delta or not quote_delta or token_delta * quote_delta >= 0:
            continue
        keys = transaction["transaction"]["message"]["accountKeys"]
        signer = next((account_key(key) for key in keys if isinstance(key, dict) and key.get("signer")), "")
        events.append({
            "time": int(transaction["blockTime"]), "buy": quote_delta > 0,
            "sol": abs(quote_delta) / 1e9, "signer": signer,
        })

    start = int(row["signal_time"])
    windows = {}
    for minutes in (1, 2, 5):
        subset = [event for event in events if start <= event["time"] < start + minutes * 60]
        buys, sells = [e for e in subset if e["buy"]], [e for e in subset if not e["buy"]]
        buy_sol, sell_sol = sum(e["sol"] for e in buys), sum(e["sol"] for e in sells)
        buy_by_signer = defaultdict(float)
        for event in buys:
            buy_by_signer[event["signer"]] += event["sol"]
        largest = max(buy_by_signer.values(), default=0)
        windows[str(minutes)] = {
            "buy_sol": round(buy_sol, 4), "sell_sol": round(sell_sol, 4),
            "net_buy_sol": round(buy_sol - sell_sol, 4),
            "buy_sell_ratio": round(buy_sol / sell_sol, 3) if sell_sol else None,
            "buys": len(buys), "sells": len(sells),
            "unique_buyers": len({e["signer"] for e in buys if e["signer"]}),
            "largest_buyer_share": round(largest / buy_sol, 3) if buy_sol else None,
        }
    return {
        "mint": mint, "pool": pool, "signal_time": start,
        "remaining_upside_pct": float(row["remaining_upside_pct"]),
        "maximum_adverse_excursion_pct": float(row["maximum_adverse_excursion_pct"]) if row.get("maximum_adverse_excursion_pct") else None,
        "decoded_swaps": len(events), "windows": windows,
    }


def main():
    rows = [row for row in csv.DictReader(CONTROLS.open()) if row.get("qualifies") == "True"]
    rows.extend([
        {"mint": "GRehQKv9E3fVuNJGQTwAAjYpcixRCYKkzAXAb5kGpump", "pool": "63jzRKaFYryriZeEt1y7hzBmv2KFX48TWsXzEoiGK6ar", "signal_time": "1786587480", "remaining_upside_pct": "951.1", "maximum_adverse_excursion_pct": ""},
        {"mint": "A13oRB9FFaiUjfi6LdCg6p9ka1u8SfGkUFs4SKvPpump", "pool": "Nx9dcwNs3iJxM5YAxshMHE4aYJHdDyyGMhVcmaSgfu8", "signal_time": "1786199460", "remaining_upside_pct": "7794.6", "maximum_adverse_excursion_pct": ""},
        {"mint": "9cRCn9rGT8V2imeM2BaKs13yhMEais3ruM3rPvTGpump", "pool": "FnzKY6x7entQ1eR3D225dQyT7ybfka4PskBMQhb8L3CC", "signal_time": "1782569400", "remaining_upside_pct": "1942.2", "maximum_adverse_excursion_pct": ""},
    ])
    output = []
    for index, row in enumerate(rows, 1):
        transactions = collect(row)
        summary = summarize(row, transactions)
        output.append(summary)
        print(f"[{index}/{len(rows)}] tx={len(transactions)} swaps={summary['decoded_swaps']} mint={row['mint']}", flush=True)
    OUTPUT.write_text(json.dumps(output, indent=2))
    print(OUTPUT)


if __name__ == "__main__":
    main()
