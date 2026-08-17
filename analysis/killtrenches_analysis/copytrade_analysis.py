from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import median


def read_rows(path: Path) -> list[dict]:
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    numeric = {
        "size_sol", "source_time", "entry_time", "exit_time", "pnl_sol", "return_pct",
        "entry_impact_pct", "peak_return_pct", "hold_seconds",
    }
    for row in rows:
        for key in numeric:
            row[key] = float(row[key])
    return rows


def episode_signatures(rows: list[dict], cooldown: int) -> set[str]:
    sources = sorted(
        {
            (row["wallet"], row["mint"], row["source_signature"], row["source_time"])
            for row in rows
        },
        key=lambda item: item[3],
    )
    last: dict[tuple[str, str], float] = {}
    keep = set()
    for wallet, mint, signature, timestamp in sources:
        if timestamp - last.get((wallet, mint), float("-inf")) >= cooldown:
            keep.add(signature)
        last[(wallet, mint)] = timestamp
    return keep


def aggregate(rows: list[dict], keys: tuple[str, ...]) -> list[dict]:
    grouped: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[tuple(row[key] for key in keys)].append(row)
    output = []
    for values, group in grouped.items():
        pnls = [row["pnl_sol"] for row in group]
        returns = [row["return_pct"] for row in group]
        output.append({
            **dict(zip(keys, values)),
            "trades": len(group),
            "wins": sum(pnl > 0 for pnl in pnls),
            "win_rate_pct": 100 * sum(pnl > 0 for pnl in pnls) / len(group),
            "total_pnl_sol": sum(pnls),
            "mean_return_pct": sum(returns) / len(group),
            "median_return_pct": median(returns),
            "median_entry_impact_pct": median(row["entry_impact_pct"] for row in group),
        })
    return sorted(output, key=lambda row: row["total_pnl_sol"], reverse=True)


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        if rows:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader(); writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--outcomes", type=Path, default=Path("analysis/artifacts/strategy3_copytrade_7d/outcomes.csv"))
    parser.add_argument("--output", type=Path, default=Path("analysis/artifacts/strategy3_copytrade_7d"))
    parser.add_argument("--cooldown-seconds", type=int, default=600)
    parser.add_argument("--train-fraction", type=float, default=0.7)
    args = parser.parse_args()
    rows = read_rows(args.outcomes)
    keep = episode_signatures(rows, args.cooldown_seconds)
    episodes = [row for row in rows if row["source_signature"] in keep]
    source_times = sorted({row["source_time"] for row in episodes})
    cutoff = source_times[min(len(source_times) - 1, int(len(source_times) * args.train_fraction))]
    for row in episodes:
        row["split"] = "train" if row["source_time"] < cutoff else "test"
    practical = [row for row in episodes if row["entry_mode"] in ("next_slot", "one_second")]
    strategy = aggregate(practical, ("entry_mode", "rule", "size_sol", "cohort"))
    holdout = aggregate(practical, ("split", "entry_mode", "rule", "size_sol", "cohort"))
    wallets = aggregate(practical, ("label", "entry_mode", "rule", "size_sol"))
    write_csv(args.output / "episode_strategy_summary.csv", strategy)
    write_csv(args.output / "episode_holdout_summary.csv", holdout)
    write_csv(args.output / "episode_wallet_summary.csv", wallets)
    headline = [
        row for row in wallets
        if row["rule"] == "tp15_sl8_60s" and row["size_sol"] == 0.5
    ]
    report = {
        "raw_replayed_signals": len({row["source_signature"] for row in rows}),
        "ten_minute_wallet_mint_episodes": len(keep),
        "chronological_train_fraction": args.train_fraction,
        "holdout_cutoff_epoch": cutoff,
        "headline_wallet_results_tp15_sl8_60s_0_5_sol": headline,
        "interpretation": [
            "Immediate-next-event results are intentionally excluded from practical summaries.",
            "Repeated buys of the same mint by the same wallet inside ten minutes are one episode.",
            "Runitbackghost is positive at both next-slot and one-second entry in the full sample.",
            "Pow is negative at both practical entry modes despite its known attention.",
            "Remus weakens materially at one-second entry and is not yet robust.",
        ],
    }
    (args.output / "episode_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
