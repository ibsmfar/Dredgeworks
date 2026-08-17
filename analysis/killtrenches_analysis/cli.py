from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import hdbscan
import numpy
import sklearn

from .cluster import cluster_launches, summarize_clusters, write_csv
from .db import connect_read_only
from .features import FEATURE_COLUMNS, extract_dataset
from .report import write_report
from .transactions import extract_signer_edges


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build leakage-safe behavioural clusters from a collector database."
    )
    parser.add_argument("--database", default="data/kill_trenches.sqlite")
    parser.add_argument("--artifacts", default="analysis/artifacts")
    parser.add_argument("--decision-window", type=int, default=15)
    parser.add_argument("--outcome-window", type=int, default=600)
    parser.add_argument("--train-fraction", type=float, default=0.7)
    parser.add_argument("--min-cluster-size", type=int, default=30)
    parser.add_argument("--min-samples", type=int, default=10)
    parser.add_argument(
        "--skip-transaction-accounts",
        action="store_true",
        help="Skip local decoding of full transaction signers.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    database = Path(args.database).resolve()
    config = {
        "decision_window_seconds": args.decision_window,
        "outcome_window_seconds": args.outcome_window,
        "train_fraction": args.train_fraction,
        "min_cluster_size": args.min_cluster_size,
        "min_samples": args.min_samples,
    }
    digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:8]
    generated_at = datetime.now(timezone.utc)
    run_id = f"{generated_at.strftime('%Y%m%dT%H%M%SZ')}-{digest}"
    output = Path(args.artifacts).resolve() / run_id
    output.mkdir(parents=True, exist_ok=False)

    connection = connect_read_only(database)
    dataset = extract_dataset(
        connection,
        decision_window_seconds=args.decision_window,
        outcome_window_seconds=args.outcome_window,
    )
    assignments, diagnostics = cluster_launches(
        dataset.features,
        train_fraction=args.train_fraction,
        min_cluster_size=args.min_cluster_size,
        min_samples=args.min_samples,
    )
    split_by_mint = {str(row["mint"]): str(row["split"]) for row in assignments}
    diagnostics["fully_observed_train"] = sum(
        int(row["fully_observed"])
        for row in dataset.outcomes
        if split_by_mint.get(str(row["mint"])) == "train"
    )
    diagnostics["fully_observed_test"] = sum(
        int(row["fully_observed"])
        for row in dataset.outcomes
        if split_by_mint.get(str(row["mint"])) == "test"
    )
    summaries = summarize_clusters(assignments, dataset.outcomes)
    signer_edges: list[dict[str, object]] = []
    signer_stats = {"full_transactions": 0, "decoded_transactions": 0, "decode_failures": 0}
    if not args.skip_transaction_accounts:
        signer_edges, signer_stats = extract_signer_edges(connection)

    write_csv(output / "features.csv", dataset.features)
    write_csv(output / "outcomes.csv", dataset.outcomes)
    write_csv(output / "wallet_edges.csv", dataset.wallet_edges)
    write_csv(output / "signer_edges.csv", signer_edges)
    write_csv(output / "clusters.csv", assignments)
    write_csv(output / "cluster_summary.csv", summaries)
    write_report(output / "cluster_report.html", assignments, summaries, diagnostics)

    database_stats = connection.execute(
        "SELECT COUNT(*), COALESCE(MAX(slot), 0), "
        "COALESCE(MAX(observed_at_ms), 0) FROM raw_transactions"
    ).fetchone()
    connection.close()
    manifest = {
        "run_id": run_id,
        "generated_at": generated_at.isoformat(),
        "database": str(database),
        "database_size_bytes": database.stat().st_size,
        "database_transactions": int(database_stats[0]),
        "database_max_slot": int(database_stats[1]),
        "database_max_observed_at_ms": int(database_stats[2]),
        "configuration": config,
        "feature_columns": FEATURE_COLUMNS,
        "diagnostics": diagnostics,
        "rows": {
            "features": len(dataset.features),
            "outcomes": len(dataset.outcomes),
            "wallet_edges": len(dataset.wallet_edges),
            "signer_edges": len(signer_edges),
        },
        "signer_extraction": signer_stats,
        "versions": {
            "python": platform.python_version(),
            "numpy": numpy.__version__,
            "scikit_learn": sklearn.__version__,
            "hdbscan": getattr(hdbscan, "__version__", "unknown"),
        },
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(json.dumps({"artifact_directory": str(output), **diagnostics}, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, sqlite3.Error) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(2) from error
