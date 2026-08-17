#!/usr/bin/env python3
"""Export observed Pump bonding-curve peak market caps from the collector DB."""

import argparse
import csv
import sqlite3
from collections import defaultdict
from pathlib import Path


USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default="data/kill_trenches.sqlite")
    parser.add_argument("--output", default="reports/peak_mcap.csv")
    parser.add_argument("--sol-usd", type=float, required=True)
    parser.add_argument("--scope", default="launches_and_followup")
    return parser.parse_args()


def implied_mcap(
    virtual_quote_reserves: str,
    virtual_token_reserves: str,
    total_supply: str,
    quote_mint: str,
    sol_usd: float,
) -> tuple[float, float, str]:
    quote_decimals = 6 if quote_mint == USDC_MINT else 9
    mcap_quote = (
        float(virtual_quote_reserves)
        / float(virtual_token_reserves)
        * float(total_supply)
        / (10**quote_decimals)
    )
    if quote_mint == USDC_MINT:
        return mcap_quote, mcap_quote, "USDC"
    return mcap_quote, mcap_quote * sol_usd, "SOL"


def main() -> None:
    args = parse_args()
    connection = sqlite3.connect(f"file:{args.database}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row

    transaction_end = connection.execute(
        "SELECT MAX(observed_at_ms) / 1000.0 FROM raw_transactions WHERE capture_scope = ?",
        (args.scope,),
    ).fetchone()[0]
    snapshot_end = connection.execute(
        "SELECT MAX(observed_at_ms) / 1000.0 FROM curve_snapshots"
    ).fetchone()[0]
    run_end = max(value for value in (transaction_end, snapshot_end) if value is not None)
    launches = connection.execute(
        """
        SELECT l.*
        FROM launches l
        JOIN raw_transactions r USING (signature)
        WHERE r.capture_scope = ?
        """,
        (args.scope,),
    ).fetchall()
    trades = connection.execute(
        """
        SELECT t.*
        FROM trades t
        JOIN raw_transactions r USING (signature)
        WHERE r.capture_scope = ?
        """,
        (args.scope,),
    ).fetchall()
    trades_by_mint: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for trade in trades:
        trades_by_mint[trade["mint"]].append(trade)
    launch_mints = {launch["mint"] for launch in launches}
    snapshots_by_mint: dict[str, list[sqlite3.Row]] = defaultdict(list)
    if launch_mints:
        placeholders = ",".join("?" for _ in launch_mints)
        snapshots = connection.execute(
            f"""
            SELECT * FROM curve_snapshots
            WHERE mint IN ({placeholders})
              AND virtual_token_reserves IS NOT NULL
              AND virtual_quote_reserves IS NOT NULL
            """,
            tuple(launch_mints),
        ).fetchall()
        for snapshot in snapshots:
            snapshots_by_mint[snapshot["mint"]].append(snapshot)
    completed_mints = {
        row[0]
        for row in connection.execute(
            """
            SELECT DISTINCT c.mint
            FROM completions c
            JOIN raw_transactions r USING (signature)
            WHERE r.capture_scope = ?
            """,
            (args.scope,),
        )
    }

    report = []
    for launch in launches:
        initial_quote, initial_usd, quote_currency = implied_mcap(
            launch["virtual_quote_reserves"],
            launch["virtual_token_reserves"],
            launch["token_total_supply"],
            launch["quote_mint"],
            args.sol_usd,
        )
        peak_quote = initial_quote
        peak_usd = initial_usd
        peak_timestamp = launch["event_timestamp"]
        mint_trades = trades_by_mint[launch["mint"]]
        for trade in mint_trades:
            mcap_quote, mcap_usd, _ = implied_mcap(
                trade["virtual_quote_reserves"],
                trade["virtual_token_reserves"],
                launch["token_total_supply"],
                launch["quote_mint"],
                args.sol_usd,
            )
            if mcap_usd > peak_usd:
                peak_quote = mcap_quote
                peak_usd = mcap_usd
                peak_timestamp = trade["event_timestamp"]
        mint_snapshots = snapshots_by_mint[launch["mint"]]
        for snapshot in mint_snapshots:
            if int(snapshot["virtual_token_reserves"]) == 0:
                continue
            mcap_quote, mcap_usd, _ = implied_mcap(
                snapshot["virtual_quote_reserves"],
                snapshot["virtual_token_reserves"],
                snapshot["token_total_supply"] or launch["token_total_supply"],
                snapshot["quote_mint"] or launch["quote_mint"],
                args.sol_usd,
            )
            if mcap_usd > peak_usd:
                peak_quote = mcap_quote
                peak_usd = mcap_usd
                peak_timestamp = snapshot["observed_at_ms"] / 1000.0

        report.append(
            {
                "mint": launch["mint"],
                "symbol": launch["symbol"],
                "name": launch["name"],
                "quote_currency": quote_currency,
                "quote_mint": launch["quote_mint"],
                "sol_usd_used": round(args.sol_usd, 4),
                "initial_mcap_quote": round(initial_quote, 6),
                "initial_mcap_usd": round(initial_usd, 2),
                "peak_mcap_quote": round(peak_quote, 6),
                "peak_mcap_usd": round(peak_usd, 2),
                "peak_multiple": round(peak_usd / initial_usd, 6),
                "seconds_to_peak": max(0, peak_timestamp - launch["event_timestamp"]),
                "observed_seconds": max(
                    0, min(600, int(run_end - launch["event_timestamp"]))
                ),
                "fully_observed_10m": int(launch["event_timestamp"] + 600 <= run_end),
                "trades": len(mint_trades),
                "curve_snapshots": len(mint_snapshots),
                "unique_wallets": len({trade["user"] for trade in mint_trades}),
                "mayhem_mode": launch["is_mayhem_mode"],
                "cashback_enabled": launch["is_cashback_enabled"],
                "completed_curve": int(
                    launch["mint"] in completed_mints
                    or any(snapshot["complete"] for snapshot in mint_snapshots)
                ),
                "dexscreener_url": f"https://dexscreener.com/solana/{launch['mint']}",
            }
        )

    report.sort(key=lambda row: row["peak_mcap_usd"], reverse=True)
    for rank, row in enumerate(report, 1):
        row["rank"] = rank

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if not report:
        raise SystemExit("no launches found for the selected capture scope")
    fieldnames = ["rank"] + [key for key in report[0] if key != "rank"]
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(report)

    print(f"wrote {len(report)} rows to {output}")


if __name__ == "__main__":
    main()
