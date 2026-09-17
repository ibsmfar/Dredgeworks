from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from dataclasses import asdict
from datetime import date, datetime, timezone
from pathlib import Path

from backfill_daily import day_window

from .historical_materialize import (
    CandidateSeed,
    HistoricalGateConfig,
    ReferenceBook,
    find_activation,
    load_coverage,
    load_day_swaps,
    load_day_market_data,
    load_mint_swaps_from_database,
)


def graduates_for_day(
    connection: sqlite3.Connection, process_date: date
) -> list[CandidateSeed]:
    bounds = day_window(process_date, "America/Toronto")
    return [
        CandidateSeed(str(mint), str(pool), int(migrated), int(migrated))
        for mint, pool, migrated in connection.execute(
            "SELECT mint,pool,migrated_epoch FROM graduated_mints "
            "WHERE migrated_epoch>=? AND migrated_epoch<? ORDER BY migrated_epoch,mint",
            (bounds.start_epoch, bounds.end_epoch_exclusive),
        )
    ]


def discover_day(
    connection: sqlite3.Connection,
    seeds: list[CandidateSeed],
    swaps_by_mint,
    policies: tuple[str, ...],
    verified_archive_windows: set[int] | None = None,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    candidates: list[dict[str, object]] = []
    results: list[dict[str, object]] = []
    gate = HistoricalGateConfig()
    for seed in seeds:
        fingerprint = connection.execute(
            "SELECT total_supply,bundle_sequence_complete FROM bundle_fingerprints WHERE mint=?",
            (seed.mint,),
        ).fetchone()
        if fingerprint is None:
            results.append({"mint": seed.mint, "status": "missing_bundle_estimate"})
            continue
        maximum_end = connection.execute(
            f"SELECT MAX(end_epoch_exclusive) FROM enrichment_windows WHERE mint=? "
            f"AND policy_version IN ({','.join('?' for _ in policies)})",
            (seed.mint, *policies),
        ).fetchone()[0]
        if maximum_end is None:
            results.append({"mint": seed.mint, "status": "no_exact_information_windows"})
            continue
        coverage = load_coverage(
            connection,
            seed.mint,
            policies,
            seed.migrated_epoch - gate.rolling_seconds,
            int(maximum_end),
            known_zero_before_epoch=seed.migrated_epoch,
            verified_archive_windows=verified_archive_windows,
            database_completed_policies=() if verified_archive_windows is not None else policies,
        )
        activation = find_activation(
            swaps_by_mint.get(seed.mint, ()),
            seed.migrated_epoch,
            float(fingerprint[0]),
            coverage,
            gate,
        )
        if activation is None:
            results.append({"mint": seed.mint, "status": "no_proven_current_gate_activation"})
            continue
        record = {
            "mint": seed.mint,
            "pool": seed.pool,
            "migrated_epoch": seed.migrated_epoch,
            "trigger_epoch": activation.epoch,
            "trigger_market_cap_usd": activation.market_cap_usd,
            "trigger_buy_share": activation.buy_share,
            "trigger_buy_volume_5m_usd": activation.rolling_buy_usd,
            "trigger_sell_volume_5m_usd": activation.rolling_sell_usd,
            "trigger_liquidity_usd": (
                activation.liquidity_usd if activation.liquidity_usd > 0 else None
            ),
            # Audit provenance only. The agent consumes the numerical bundle
            # estimate, not a human-authored confidence/completeness feature.
            "bundle_sequence_complete": bool(fingerprint[1]),
            "source_file": "causal_exact_information_archive",
        }
        candidates.append(record)
        results.append({"mint": seed.mint, "status": "candidate", **record})
    return candidates, results


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Discover first current-funnel activations in verified exact archives"
    )
    parser.add_argument("--universe-db", type=Path, default=Path("data/ml_universe/universe.sqlite"))
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--archive-policy", action="append", dest="archive_policies", required=True)
    parser.add_argument("--reference-root", type=Path, default=Path("data/ml_model/daily/reference"))
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--source",
        choices=("archive", "database"),
        default="archive",
        help=(
            "Read verified HSP3 pages, or stream one mint at a time from "
            "already-imported exact_swaps. Database mode discovers gates only."
        ),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    policies = tuple(args.archive_policies)
    connection = sqlite3.connect(f"file:{args.universe_db.resolve()}?mode=ro", uri=True)
    seeds = graduates_for_day(connection, args.date)
    reference = ReferenceBook.load(args.reference_root)
    if args.source == "archive":
        verified_archive_windows: set[int] = set()
        swaps, _ = load_day_market_data(
            connection,
            args.archive_root,
            args.date,
            seeds,
            reference,
            policies,
            Path("unused-for-nonlegacy-policy"),
            verified_archive_windows=verified_archive_windows,
        )
        candidates, results = discover_day(connection, seeds, swaps, policies, verified_archive_windows)
        decoded_mints = len(swaps)
    else:
        candidates = []
        results = []
        decoded_mints = 0
        for seed in seeds:
            rows = load_mint_swaps_from_database(
                connection, seed.mint, seed.pool, reference, policies
            )
            if rows:
                decoded_mints += 1
            seed_candidates, seed_results = discover_day(
                connection, [seed], {seed.mint: rows}, policies
            )
            candidates.extend(seed_candidates)
            results.extend(seed_results)
    payload = {
        "version": "rl-current-gate-candidate-manifest-v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "date": args.date.isoformat(),
        "archive_policies": list(policies),
        "gate": asdict(HistoricalGateConfig()),
        "graduates": len(seeds),
        "decoded_mints": decoded_mints,
        "source": args.source,
        "candidates": len(candidates),
        "candidates_detail": candidates,
        "results": results,
    }
    payload["candidate_sha256"] = hashlib.sha256(
        json.dumps(candidates, sort_keys=True).encode()
    ).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_name(f".{args.output.name}.tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    temporary.replace(args.output)
    connection.close()
    print(json.dumps({
        key: value for key, value in payload.items()
        if key not in {"candidates_detail", "results"}
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
