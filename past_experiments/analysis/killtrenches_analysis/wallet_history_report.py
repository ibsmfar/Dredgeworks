from __future__ import annotations

import argparse
import csv
import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from statistics import median

import zstandard

from .wallet_history import USDC, WSOL, account_key, token_amounts


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = round((len(ordered) - 1) * fraction)
    return ordered[index]


def changed_token_accounts(transaction: dict, mint: str, excluded_owner: str) -> list[dict]:
    message = transaction["transaction"]["message"]
    keys = [account_key(entry) for entry in message["accountKeys"]]
    sides: list[dict[int, dict]] = []
    for field in ("preTokenBalances", "postTokenBalances"):
        side = {}
        for item in transaction["meta"].get(field) or []:
            if item.get("mint") != mint:
                continue
            side[int(item["accountIndex"])] = item
        sides.append(side)
    candidates = []
    for index in set(sides[0]) | set(sides[1]):
        pre_item = sides[0].get(index, {})
        post_item = sides[1].get(index, {})
        owner = post_item.get("owner") or pre_item.get("owner") or ""
        if owner == excluded_owner:
            continue
        pre = int((pre_item.get("uiTokenAmount") or {}).get("amount", 0))
        post = int((post_item.get("uiTokenAmount") or {}).get("amount", 0))
        delta = post - pre
        if delta < 0:
            candidates.append({
                "token_account": keys[index], "owner": owner, "delta_raw": delta,
            })
    return sorted(candidates, key=lambda row: row["delta_raw"])


def instruction_names(transaction: dict) -> list[str]:
    names = set()
    for line in transaction["meta"].get("logMessages") or []:
        if "Instruction:" in line:
            names.add(line.split("Instruction:", 1)[1].strip())
    return sorted(names)


def enrich(connection: sqlite3.Connection) -> None:
    connection.executescript("""
    CREATE TABLE IF NOT EXISTS signal_sources (
        signature TEXT NOT NULL,
        wallet TEXT NOT NULL,
        mint TEXT NOT NULL,
        pool_token_account TEXT,
        pool_owner TEXT,
        source_candidates INTEGER NOT NULL,
        instruction_names TEXT NOT NULL,
        PRIMARY KEY (signature, wallet, mint)
    );
    """)
    decompressor = zstandard.ZstdDecompressor()
    rows = connection.execute("""
        SELECT b.signature, b.wallet, b.mint, t.raw_zstd
        FROM buy_signals b JOIN transactions t USING(signature)
        LEFT JOIN signal_sources s
          ON s.signature=b.signature AND s.wallet=b.wallet AND s.mint=b.mint
        WHERE s.signature IS NULL
    """)
    with connection:
        for signature, wallet, mint, raw in rows:
            transaction = json.loads(decompressor.decompress(raw))
            sources = changed_token_accounts(transaction, mint, wallet)
            source = sources[0] if sources else {}
            connection.execute(
                "INSERT INTO signal_sources VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    signature, wallet, mint, source.get("token_account"),
                    source.get("owner"), len(sources),
                    json.dumps(instruction_names(transaction), separators=(",", ":")),
                ),
            )


def hold_times(connection: sqlite3.Connection) -> dict[str, list[float]]:
    by_position: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)
    rows = connection.execute("""
        SELECT t.wallet, t.mint, wt.block_time, CAST(t.delta_raw AS INTEGER)
        FROM token_changes t
        JOIN wallet_transactions wt
          ON wt.signature=t.signature AND wt.wallet=t.wallet
        WHERE t.mint NOT IN (?, ?)
        ORDER BY t.wallet, t.mint, wt.block_time, t.signature
    """, (WSOL, USDC))
    for wallet, mint, block_time, delta in rows:
        by_position[(wallet, mint)].append((int(block_time), int(delta)))
    result: dict[str, list[float]] = defaultdict(list)
    for (wallet, _), events in by_position.items():
        open_buys: list[int] = []
        for block_time, delta in events:
            if delta > 0:
                open_buys.append(block_time)
            elif delta < 0 and open_buys:
                result[wallet].append(max(0, block_time - open_buys[0]))
                open_buys.clear()
    return result


def build_rows(connection: sqlite3.Connection) -> list[dict]:
    holds = hold_times(connection)
    output = []
    wallets = connection.execute(
        "SELECT address, label, cohort FROM wallets ORDER BY label"
    ).fetchall()
    for address, label, cohort in wallets:
        txs = connection.execute(
            "SELECT COUNT(*) FROM wallet_transactions WHERE wallet=?", (address,)
        ).fetchone()[0]
        signals = connection.execute("""
            SELECT COUNT(*), COUNT(DISTINCT mint),
                   SUM(CASE WHEN CAST(sol_spent_lamports AS INTEGER)>0 THEN 1 ELSE 0 END),
                   SUM(CASE WHEN CAST(usdc_spent_raw AS INTEGER)>0 THEN 1 ELSE 0 END)
            FROM buy_signals WHERE wallet=?
        """, (address,)).fetchone()
        sourced = connection.execute("""
            SELECT COUNT(*) FROM signal_sources WHERE wallet=? AND pool_token_account IS NOT NULL
        """, (address,)).fetchone()[0]
        sol_sizes = [float(row[0]) / 1e9 for row in connection.execute("""
            SELECT sol_spent_lamports FROM buy_signals
            WHERE wallet=? AND CAST(sol_spent_lamports AS INTEGER)>0
        """, (address,))]
        wallet_holds = holds.get(address, [])
        output.append({
            "label": label,
            "address": address,
            "cohort": cohort,
            "transactions": txs,
            "buy_signals": signals[0],
            "distinct_mints": signals[1],
            "sol_funded_buys": signals[2] or 0,
            "usdc_funded_buys": signals[3] or 0,
            "pool_source_found_pct": round(100 * sourced / signals[0], 1) if signals[0] else 0,
            "median_sol_size": round(median(sol_sizes), 4) if sol_sizes else None,
            "p90_sol_size": round(percentile(sol_sizes, 0.9), 4) if sol_sizes else None,
            "closed_position_samples": len(wallet_holds),
            "median_hold_seconds": round(median(wallet_holds), 1) if wallet_holds else None,
            "p90_hold_seconds": round(percentile(wallet_holds, 0.9), 1) if wallet_holds else None,
        })
    return sorted(output, key=lambda row: row["buy_signals"], reverse=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, default=Path("data/strategy3_wallet_history_7d.sqlite"))
    parser.add_argument("--output", type=Path, default=Path("analysis/artifacts/strategy3_wallet_history_7d"))
    args = parser.parse_args()
    connection = sqlite3.connect(args.database)
    enrich(connection)
    rows = build_rows(connection)
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "wallet_summary.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    total_signals = sum(row["buy_signals"] for row in rows)
    source_count, unique_sources = connection.execute("""
        SELECT COUNT(*), COUNT(DISTINCT pool_token_account) FROM signal_sources
        WHERE pool_token_account IS NOT NULL
    """).fetchone()
    known_signals = sum(
        row["buy_signals"] for row in rows if row["cohort"] == "known_attention"
    )
    report = {
        "wallets": len(rows),
        "buy_signals": total_signals,
        "known_attention_buy_signals": known_signals,
        "signals_with_pool_source": source_count,
        "unique_pool_token_accounts": unique_sources,
        "minimum_full_replay_calls_all_unique_pools": unique_sources,
        "minimum_estimated_replay_credits_all_unique_pools": unique_sources * 50,
        "wallets_ranked": rows,
    }
    (args.output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    connection.close()


if __name__ == "__main__":
    main()
