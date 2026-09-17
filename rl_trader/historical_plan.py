from __future__ import annotations

import argparse
import glob
import hashlib
import json
import math
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence


DEFAULT_POLICY = "rl_campaign_repair_round1_v1"
SOURCE_POLICY = "causal_enrichment_v4_information"


@dataclass(frozen=True)
class Interval:
    start: int
    end: int


@dataclass(frozen=True)
class Candidate:
    mint: str
    pool: str
    migrated_epoch: int
    trigger_epoch: int
    trigger_market_cap_usd: float
    trigger_buy_share: float
    source_file: str


@dataclass(frozen=True)
class RepairWindow:
    mint: str
    pool: str
    migrated_epoch: int
    campaign_trigger_epoch: int
    start_epoch: int
    end_epoch_exclusive: int
    estimated_transactions: int


def merge_intervals(values: Iterable[tuple[int, int]]) -> list[Interval]:
    merged: list[list[int]] = []
    for start, end in sorted(set(values)):
        if start >= end:
            raise ValueError("interval start must precede end")
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return [Interval(*value) for value in merged]


def fully_covered(start: int, end: int, coverage: Sequence[Interval]) -> bool:
    return any(item.start <= start and item.end >= end for item in coverage)


def group_missing_buckets(
    buckets: Sequence[tuple[int, int]],
    coverage: Sequence[Interval],
    *,
    merge_gap_seconds: int = 1_800,
) -> list[tuple[int, int, int]]:
    """Group uncovered non-empty five-minute buckets.

    A gap shorter than the campaign's thirty-minute inactivity boundary is
    included in the same request window. This costs one empty filtered page at
    most and avoids manufacturing a campaign break from missing activity.
    """
    missing = [
        (start, start + 300, count)
        for start, count in buckets
        if count > 0 and not fully_covered(start, start + 300, coverage)
    ]
    grouped: list[list[int]] = []
    for start, end, count in missing:
        if not grouped or start - grouped[-1][1] >= merge_gap_seconds:
            grouped.append([start, end, count])
        else:
            grouped[-1][1] = end
            grouped[-1][2] += count
    return [tuple(value) for value in grouped]


def load_candidates(
    episode_root: Path,
    connection: sqlite3.Connection,
    *,
    maximum_market_cap_usd: float,
) -> list[Candidate]:
    candidates: dict[str, Candidate] = {}
    pattern = str(episode_root / "2026-*" / "episodes.json")
    for path_text in sorted(glob.glob(pattern)):
        path = Path(path_text)
        for episode in json.loads(path.read_text()):
            market_cap = float(episode["trigger_market_cap_usd"])
            if market_cap > maximum_market_cap_usd:
                continue
            mint = str(episode["mint"])
            trigger = int(episode["trigger_epoch"])
            prior = candidates.get(mint)
            if prior is not None and prior.trigger_epoch <= trigger:
                continue
            row = connection.execute(
                "SELECT pool,migrated_epoch FROM graduated_mints WHERE mint=?",
                (mint,),
            ).fetchone()
            if row is None:
                raise RuntimeError(f"candidate mint is absent from universe: {mint}")
            candidates[mint] = Candidate(
                mint=mint,
                pool=str(row[0]),
                migrated_epoch=int(row[1]),
                trigger_epoch=trigger,
                trigger_market_cap_usd=market_cap,
                trigger_buy_share=float(episode["gate"]["buy_share_300s"]),
                source_file=str(path),
            )
    return sorted(candidates.values(), key=lambda item: (item.migrated_epoch, item.mint))


def load_candidate_manifest(
    path: Path,
    *,
    maximum_market_cap_usd: float,
) -> list[Candidate]:
    """Load first causally recomputed activations from historical_discover."""
    payload = json.loads(path.read_text())
    rows: dict[str, Candidate] = {}
    for value in payload["candidates_detail"]:
        market_cap = float(value["trigger_market_cap_usd"])
        if market_cap > maximum_market_cap_usd:
            continue
        mint = str(value["mint"])
        candidate = Candidate(
            mint=mint,
            pool=str(value["pool"]),
            migrated_epoch=int(value["migrated_epoch"]),
            trigger_epoch=int(value["trigger_epoch"]),
            trigger_market_cap_usd=market_cap,
            trigger_buy_share=float(value["trigger_buy_share"]),
            source_file=str(path),
        )
        previous = rows.get(mint)
        if previous is None or candidate.trigger_epoch < previous.trigger_epoch:
            rows[mint] = candidate
    return sorted(rows.values(), key=lambda item: (item.migrated_epoch, item.mint))


def plan_candidate(
    connection: sqlite3.Connection,
    candidate: Candidate,
    *,
    horizon_seconds: int,
    precontext_seconds: int = 0,
    coverage_policies: Sequence[str] = (SOURCE_POLICY,),
    fetch_uncovered_intervals: bool = False,
) -> list[RepairWindow]:
    if coverage_policies:
        placeholders = ",".join("?" for _ in coverage_policies)
        coverage = merge_intervals(connection.execute(
            f"SELECT start_epoch,end_epoch_exclusive FROM enrichment_windows "
            f"WHERE policy_version IN ({placeholders}) AND mint=? ORDER BY start_epoch",
            (*coverage_policies, candidate.mint),
        ).fetchall())
    else:
        coverage = []
    context_start = candidate.trigger_epoch - precontext_seconds
    lower = context_start - context_start % 300
    upper = candidate.trigger_epoch + horizon_seconds
    buckets = [
        (int(row[0]), int(row[1]))
        for row in connection.execute(
            "SELECT bucket_start_epoch,transaction_count FROM pool_activity_buckets "
            "INDEXED BY sqlite_autoindex_pool_activity_buckets_1 "
            "WHERE mint=? AND bucket_seconds=300 AND bucket_start_epoch>=? "
            "AND bucket_start_epoch<? ORDER BY bucket_start_epoch",
            (candidate.mint, lower, upper),
        )
        if int(row[0]) + 300 > context_start
    ]
    if fetch_uncovered_intervals:
        # Explicitly fetch quiet-looking gaps too. A missing coarse bucket is
        # not itself a retained exact-data coverage certificate.
        cursor = max(candidate.migrated_epoch, context_start)
        missing = []
        for interval in coverage:
            if interval.end <= cursor:
                continue
            if interval.start >= upper:
                break
            if interval.start > cursor:
                missing.append((cursor, min(interval.start, upper)))
            cursor = max(cursor, min(interval.end, upper))
        if cursor < upper:
            missing.append((cursor, upper))
        return [RepairWindow(candidate.mint, candidate.pool, candidate.migrated_epoch,
                             candidate.trigger_epoch, start, end,
                             sum(count for bucket, count in buckets if bucket < end and bucket + 300 > start))
                for start, end in missing]
    return [
        RepairWindow(
            mint=candidate.mint,
            pool=candidate.pool,
            migrated_epoch=candidate.migrated_epoch,
            campaign_trigger_epoch=candidate.trigger_epoch,
            start_epoch=start,
            end_epoch_exclusive=end,
            estimated_transactions=count,
        )
        for start, end, count in group_missing_buckets(buckets, coverage)
    ]


def store_plan(
    connection: sqlite3.Connection,
    policy: str,
    windows: Sequence[RepairWindow],
    *,
    replace: bool,
) -> None:
    existing_progress = connection.execute(
        "SELECT COUNT(*) FROM enrichment_window_scans s "
        "JOIN enrichment_windows w ON w.id=s.window_id "
        "WHERE w.policy_version=? AND s.status!='pending'",
        (policy,),
    ).fetchone()[0]
    if replace and existing_progress:
        raise RuntimeError("cannot replace a repair policy with fetch progress")
    with connection:
        if replace:
            connection.execute("DELETE FROM enrichment_windows WHERE policy_version=?", (policy,))
        connection.executemany(
            """
            INSERT INTO enrichment_windows(
                policy_version,mint,pool,campaign_ordinal,trigger_epoch,start_epoch,
                end_epoch_exclusive,decision_eligible_epoch,selection_reason,
                estimated_transactions,max_transactions,priority
            ) VALUES(?,?,?,1,?,?,?,?,?,?,?,?)
            ON CONFLICT(policy_version,mint,trigger_epoch) DO UPDATE SET
                start_epoch=excluded.start_epoch,
                end_epoch_exclusive=excluded.end_epoch_exclusive,
                estimated_transactions=excluded.estimated_transactions,
                max_transactions=excluded.max_transactions,
                updated_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            """,
            [
                (
                    policy,
                    item.mint,
                    item.pool,
                    item.start_epoch,
                    item.start_epoch,
                    item.end_epoch_exclusive,
                    item.start_epoch,
                    f"missing_exact_campaign_span_after_{item.campaign_trigger_epoch}",
                    item.estimated_transactions,
                    max(1, item.estimated_transactions),
                    100,
                )
                for item in windows
            ],
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Plan exact-data repairs after historical RL activations")
    parser.add_argument("--universe-db", type=Path, default=Path("data/ml_universe/universe.sqlite"))
    parser.add_argument(
        "--episode-root",
        type=Path,
        default=Path("data/ml_model/strategy4_entry_v1/hsp3_episode_audit"),
    )
    parser.add_argument(
        "--candidate-manifest",
        type=Path,
        help=(
            "Use a current-gate candidate manifest from historical_discover "
            "instead of legacy Strategy 4 episode files."
        ),
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--materialization-report", type=Path,
                        help="Restrict repairs to unresolved candidates in a completed audit")
    parser.add_argument("--retry-status", action="append", default=[],
                        help="Audited status to repair; repeat as needed")
    parser.add_argument("--policy-version", default=DEFAULT_POLICY)
    parser.add_argument("--horizon-seconds", type=int, default=3_600)
    parser.add_argument(
        "--precontext-seconds",
        type=int,
        default=0,
        help="active history to reacquire before each legacy seed",
    )
    parser.add_argument("--maximum-market-cap-usd", type=float, default=7_000_000.0)
    parser.add_argument(
        "--coverage-policy",
        action="append",
        dest="coverage_policies",
        help=(
            "policy whose already-readable exact windows should suppress refetches; "
            "repeat as needed (default: causal_enrichment_v4_information)"
        ),
    )
    parser.add_argument("--write-plan", action="store_true")
    parser.add_argument("--fetch-uncovered-intervals", action="store_true",
                        help="Fetch every uncovered second, including quiet-looking coarse gaps")
    parser.add_argument("--replace", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.horizon_seconds < 300:
        raise SystemExit("horizon must be at least five minutes")
    if args.precontext_seconds < 0:
        raise SystemExit("precontext cannot be negative")
    connection = sqlite3.connect(args.universe_db)
    connection.execute("PRAGMA busy_timeout=60000")
    candidates = (
        load_candidate_manifest(
            args.candidate_manifest,
            maximum_market_cap_usd=args.maximum_market_cap_usd,
        )
        if args.candidate_manifest is not None
        else load_candidates(
            args.episode_root,
            connection,
            maximum_market_cap_usd=args.maximum_market_cap_usd,
        )
    )
    if args.materialization_report:
        if not args.retry_status:
            raise ValueError("materialization report requires explicit retry statuses")
        report = json.loads(args.materialization_report.read_text())
        if report.get("version") != "historical-rl-materialization-v2-verified-coverage":
            raise ValueError("retry selection requires a verified materialization report")
        wanted = {row["mint"] for row in report["results"] if row["status"] in args.retry_status}
        if wanted - {candidate.mint for candidate in candidates}:
            raise ValueError("repair report contains candidates absent from source manifest")
        candidates = [candidate for candidate in candidates if candidate.mint in wanted]
    coverage_policies = tuple(args.coverage_policies or (SOURCE_POLICY,))
    windows = [
        window
        for candidate in candidates
        for window in plan_candidate(
            connection,
            candidate,
            horizon_seconds=args.horizon_seconds,
            precontext_seconds=args.precontext_seconds,
            coverage_policies=coverage_policies,
            fetch_uncovered_intervals=args.fetch_uncovered_intervals,
        )
    ]
    if args.write_plan:
        store_plan(connection, args.policy_version, windows, replace=args.replace)
    pages = sum(max(1, math.ceil(item.estimated_transactions / 100)) for item in windows)
    manifest = {
        "version": "rl-historical-repair-plan-v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "policy_version": args.policy_version,
        "source_policy_version": SOURCE_POLICY,
        "coverage_policy_versions": list(coverage_policies),
        "source_episode_root": (
            None if args.candidate_manifest is not None else str(args.episode_root.resolve())
        ),
        "source_candidate_manifest": (
            str(args.candidate_manifest.resolve())
            if args.candidate_manifest is not None else None
        ),
        "horizon_seconds": args.horizon_seconds,
        "retry_statuses": args.retry_status,
        "materialization_report": str(args.materialization_report) if args.materialization_report else None,
        "precontext_seconds": args.precontext_seconds,
        "fetch_uncovered_intervals": args.fetch_uncovered_intervals,
        "candidate_rule": {
            "maximum_trigger_market_cap_usd": args.maximum_market_cap_usd,
            "note": (
                "Legacy seeds retain their historical trigger only when --episode-root is used. "
                "A --candidate-manifest already contains the exact current 48% activation."
            ),
        },
        "candidates": len(candidates),
        "repair_windows": len(windows),
        "estimated_transactions": sum(item.estimated_transactions for item in windows),
        "estimated_minimum_pages": pages,
        "estimated_minimum_helius_credits": pages * 50,
        "stored_in_universe": bool(args.write_plan),
        "candidate_sha256": hashlib.sha256(
            json.dumps([asdict(item) for item in candidates], sort_keys=True).encode()
        ).hexdigest(),
        "candidates_detail": [asdict(item) for item in candidates],
        "windows_detail": [asdict(item) for item in windows],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_name(f".{args.output.name}.tmp")
    temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    temporary.replace(args.output)
    connection.close()
    print(json.dumps({key: value for key, value in manifest.items() if not key.endswith("_detail")}, sort_keys=True))


if __name__ == "__main__":
    main()
