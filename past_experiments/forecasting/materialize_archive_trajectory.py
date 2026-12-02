#!/usr/bin/env python3
"""Stream a committed raw archive directly into a compact model shard.

This is the production historical materialization path.  It deliberately does
not create ``exact_transactions``, ``exact_swaps``, transaction memberships, or
an intermediate SQLite database.  The immutable external archive remains the
raw source of truth; this process validates and decodes it once, then writes
only the feature/target arrays and an auditable manifest.
"""

from __future__ import annotations

from pathlib import Path as _Path
import sys as _sys
_repo = _Path(__file__).resolve().parents[2]
_sys.path.append(str(_repo / "tools/acquisition"))

import argparse
import hashlib
import json
import math
import sqlite3
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from archive_training_source import iter_day_pages
from backfill_daily import day_window
from decode_enrichment_windows import (
    DECODER_VERSION,
    decode_swap_with_reason,
    transaction_signature,
)
from materialize_trajectory_v2 import (
    PUMPFUN_TOKEN_SUPPLY,
    USD_STABLECOIN_MINTS,
    WRAPPED_SOL_MINT,
    MintSchedule,
    ScheduledRow,
    _atomic_savez,
    process_mint_events,
    target_names,
)
from model_contract import (
    HORIZONS_SECONDS,
    OBSERVATION_GRID_SECONDS,
    contract_fingerprint,
    expanded_feature_names,
)
from reference_market import load_reference_series
from trajectory_features_v2 import FEATURE_ENGINE_VERSION, SwapEvent


TARGET_ENGINE_VERSION = "trajectory_targets_v3_usd_indexed_v1"


@dataclass(frozen=True)
class WindowContext:
    id: int
    mint: str
    pool: str
    quote_mint: str
    start_epoch: int
    end_epoch_exclusive: int
    decision_eligible_epoch: int
    migrated_epoch: int


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universe-db", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--legacy-snapshot", type=Path)
    parser.add_argument("--legacy-cache-manifest", type=Path)
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--sol-usd", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dataset-version", required=True)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--replace", action="store_true")
    return parser.parse_args()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def load_windows(
    db_path: Path,
    policy: str,
    process_date: date,
    timezone_name: str,
) -> dict[int, WindowContext]:
    bounds = day_window(process_date, timezone_name)
    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT w.id,w.mint,w.pool,COALESCE(g.quote_mint,?) AS quote_mint,
               w.start_epoch,w.end_epoch_exclusive,w.decision_eligible_epoch,
               g.migrated_epoch
        FROM enrichment_windows w
        JOIN graduated_mints g ON g.mint=w.mint
        WHERE w.policy_version=?
          AND g.migrated_epoch>=? AND g.migrated_epoch<?
        ORDER BY w.id
        """,
        (
            WRAPPED_SOL_MINT,
            policy,
            bounds.start_epoch,
            bounds.end_epoch_exclusive,
        ),
    ).fetchall()
    conn.close()
    result = {int(row["id"]): WindowContext(**dict(row)) for row in rows}
    if not result:
        raise RuntimeError(f"no enrichment windows found for {process_date}")
    return result


def _merged_intervals(
    rows: list[WindowContext],
) -> list[tuple[int, int, int]]:
    merged: list[list[int]] = []
    for row in sorted(rows, key=lambda item: (item.start_epoch, item.end_epoch_exclusive)):
        if not merged or row.start_epoch > merged[-1][1]:
            merged.append([
                row.start_epoch,
                row.end_epoch_exclusive,
                row.decision_eligible_epoch,
            ])
        else:
            merged[-1][1] = max(merged[-1][1], row.end_epoch_exclusive)
            merged[-1][2] = min(merged[-1][2], row.decision_eligible_epoch)
    return [(start, end, eligible) for start, end, eligible in merged]


def build_schedules(windows: dict[int, WindowContext]) -> list[MintSchedule]:
    grouped: dict[str, list[WindowContext]] = defaultdict(list)
    for row in windows.values():
        grouped[row.mint].append(row)
    schedules: list[MintSchedule] = []
    maximum_horizon = max(HORIZONS_SECONDS)
    for mint in sorted(grouped):
        values = grouped[mint]
        scheduled: list[ScheduledRow] = []
        for start, end, eligible in _merged_intervals(values):
            bucket_start = start - start % OBSERVATION_GRID_SECONDS
            bucket_count = math.ceil(
                (end - bucket_start) / OBSERVATION_GRID_SECONDS
            )
            for index in range(bucket_count):
                epoch = (
                    bucket_start
                    + index * OBSERVATION_GRID_SECONDS
                    + OBSERVATION_GRID_SECONDS
                    - 1
                )
                if epoch < eligible or epoch + maximum_horizon >= end:
                    continue
                scheduled.append(ScheduledRow(epoch, start, end))
        identity = values[0]
        schedules.append(MintSchedule(
            mint=mint,
            pool=identity.pool,
            migrated_epoch=identity.migrated_epoch,
            rows=tuple(scheduled),
        ))
    return schedules


def decode_archive(
    *,
    args: argparse.Namespace,
    windows: dict[int, WindowContext],
) -> tuple[dict[str, list[SwapEvent]], dict[str, Any]]:
    reference = load_reference_series(str(args.sol_usd.resolve()))
    events: dict[str, list[SwapEvent]] = defaultdict(list)
    seen_event_signatures: dict[str, set[str]] = defaultdict(set)
    scan_state: dict[int, tuple[int, str | None, str]] = {
        window_id: (0, None, "pending") for window_id in windows
    }
    seen_windows: set[int] = set()
    reasons: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    memberships = unique_swaps = duplicate_swap_memberships = pages = 0

    for source_page in iter_day_pages(
        archive_root=args.archive_root,
        policy=args.policy_version,
        process_date=args.date,
        legacy_snapshot=args.legacy_snapshot,
        legacy_cache_manifest=getattr(args, "legacy_cache_manifest", None),
    ):
        window = windows.get(source_page.window_id)
        if window is None:
            raise RuntimeError(
                f"archive contains unplanned window {source_page.window_id}"
            )
        expected_ordinal, expected_token, status = scan_state[window.id]
        if status == "complete":
            raise RuntimeError(f"page appeared after exhausted window {window.id}")
        if source_page.page_ordinal != expected_ordinal:
            raise RuntimeError(
                f"page ordinal mismatch window={window.id} "
                f"expected={expected_ordinal} got={source_page.page_ordinal}"
            )
        if source_page.request_token != expected_token:
            raise RuntimeError(f"page token mismatch window={window.id}")

        order: list[tuple[int, int, int]] = []
        page_signatures: set[str] = set()
        for transaction in source_page.transactions:
            signature = transaction_signature(transaction)
            block_time = transaction.get("blockTime")
            if not signature or block_time is None:
                raise RuntimeError("archived transaction missing signature/blockTime")
            signature = str(signature)
            if signature in page_signatures:
                raise RuntimeError(
                    f"duplicate signature in archive page: {signature}"
                )
            page_signatures.add(signature)
            timestamp = int(block_time)
            if not window.start_epoch <= timestamp < window.end_epoch_exclusive:
                raise RuntimeError(f"transaction {signature} outside window")
            slot = int(transaction.get("slot") or 0)
            transaction_index = (
                int(transaction["transactionIndex"])
                if transaction.get("transactionIndex") is not None
                else -1
            )
            order.append((timestamp, slot, transaction_index))
            swap, reason = decode_swap_with_reason(
                transaction,
                window.mint,
                window.pool,
                window.quote_mint,
            )
            status_name = (
                "decoded_swap"
                if reason == "decoded_swap"
                else ("not_swap" if reason == "non_swap_flow" else "unsupported")
            )
            memberships += 1
            reasons[str(reason)] += 1
            statuses[status_name] += 1
            if swap is None:
                continue
            if signature in seen_event_signatures[window.mint]:
                duplicate_swap_memberships += 1
                continue
            seen_event_signatures[window.mint].add(signature)
            if swap.quote_mint == WRAPPED_SOL_MINT:
                quote_usd = reference.at_or_before(swap.block_time)
            elif swap.quote_mint in USD_STABLECOIN_MINTS:
                quote_usd = 1.0
            else:
                raise RuntimeError(
                    f"unsupported quote mint: {window.mint} {swap.quote_mint}"
                )
            price = float(swap.pool_price_quote or swap.execution_price_quote) * quote_usd
            if price <= 0:
                reasons["nonpositive_usd_price"] += 1
                statuses["unsupported"] += 1
                continue
            events[window.mint].append(SwapEvent(
                epoch=swap.block_time,
                slot=swap.slot,
                transaction_index=transaction_index,
                signature=swap.signature,
                side=swap.side,
                quote_amount=max(0.0, swap.quote_amount) * quote_usd,
                price_quote=price,
                trader=swap.trader,
            ))
            unique_swaps += 1
        if order != sorted(order):
            raise RuntimeError(
                f"noncausal transaction order in window={window.id} "
                f"page={source_page.page_ordinal}"
            )
        next_status = "complete" if source_page.response_token is None else "running"
        scan_state[window.id] = (
            source_page.page_ordinal + 1,
            source_page.response_token,
            next_status,
        )
        seen_windows.add(window.id)
        pages += 1
        if pages % 1_000 == 0:
            print(json.dumps({
                "phase": "decode",
                "date": args.date.isoformat(),
                "pages": pages,
                "memberships": memberships,
                "unique_swaps": unique_swaps,
            }), flush=True)

    missing = sorted(set(windows) - seen_windows)
    incomplete = sorted(
        window_id for window_id, state in scan_state.items() if state[2] != "complete"
    )
    if missing or incomplete:
        raise RuntimeError(
            f"archive reconciliation failed missing={missing[:10]} "
            f"incomplete={incomplete[:10]}"
        )
    for rows in events.values():
        rows.sort(key=lambda item: item.order_key)
    return events, {
        "pages": pages,
        "transaction_memberships": memberships,
        "unique_decoded_swaps": unique_swaps,
        "duplicate_swap_memberships": duplicate_swap_memberships,
        "decoder_status_counts": dict(statuses),
        "decoder_reason_counts": dict(reasons),
        "unsupported_rate": (
            statuses.get("unsupported", 0) / memberships if memberships else None
        ),
    }


def main() -> int:
    args = parse_args()
    if not 1 <= args.workers <= 12:
        raise SystemExit("--workers must be between 1 and 12")
    if args.output.exists() and not args.replace:
        raise RuntimeError(f"output exists: {args.output}; use --replace")
    windows = load_windows(
        args.universe_db,
        args.policy_version,
        args.date,
        args.timezone,
    )
    schedules = build_schedules(windows)
    events, source_quality = decode_archive(args=args, windows=windows)
    feature_names = expanded_feature_names()
    targets = target_names()
    matrices: list[np.ndarray] = []
    label_matrices: list[np.ndarray] = []
    observation_epochs: list[np.ndarray] = []
    campaign_starts: list[np.ndarray] = []
    campaign_ordinals: list[np.ndarray] = []
    mint_codes: list[np.ndarray] = []

    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(
                process_mint_events,
                str(args.universe_db),
                schedule,
                str(args.sol_usd.resolve()),
                events.get(schedule.mint, []),
            ): index
            for index, schedule in enumerate(schedules)
        }
        completed = 0
        for future in as_completed(futures):
            index = futures[future]
            matrix, labels, epochs, starts, ordinals = future.result()
            if len(epochs):
                matrices.append(matrix)
                label_matrices.append(labels)
                observation_epochs.append(epochs)
                campaign_starts.append(starts)
                campaign_ordinals.append(ordinals)
                mint_codes.append(np.full(len(epochs), index, dtype=np.int32))
            completed += 1
            if completed % 50 == 0 or completed == len(schedules):
                print(json.dumps({
                    "phase": "features",
                    "mints_complete": completed,
                    "mints_total": len(schedules),
                    "rows": int(sum(len(item) for item in observation_epochs)),
                }), flush=True)

    x = np.concatenate(matrices) if matrices else np.empty((0, len(feature_names)), np.float32)
    y = np.concatenate(label_matrices) if label_matrices else np.empty((0, len(targets)), np.float32)
    epochs = np.concatenate(observation_epochs) if observation_epochs else np.empty(0, np.int64)
    starts = np.concatenate(campaign_starts) if campaign_starts else np.empty(0, np.int64)
    ordinals = np.concatenate(campaign_ordinals) if campaign_ordinals else np.empty(0, np.int16)
    codes = np.concatenate(mint_codes) if mint_codes else np.empty(0, np.int32)
    if not len(epochs):
        raise RuntimeError("direct archive materializer produced zero rows")
    order = np.lexsort((codes, epochs))
    x, y, epochs, starts, ordinals, codes = (
        item[order] for item in (x, y, epochs, starts, ordinals, codes)
    )
    _atomic_savez(
        args.output,
        features=x,
        targets=y,
        observation_epoch=epochs,
        campaign_start_epoch=starts,
        campaign_ordinal=ordinals,
        mint_code=codes,
    )
    digest = _sha256(args.output)
    manifest = {
        "schema_version": "direct-archive-trajectory-v1",
        "dataset_version": args.dataset_version,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "date": args.date.isoformat(),
        "policy_version": args.policy_version,
        "archive_root": str(args.archive_root),
        "legacy_snapshot": str(args.legacy_snapshot) if args.legacy_snapshot else None,
        "artifact_sha256": digest,
        "source_quality": source_quality,
        "decoder_version": DECODER_VERSION,
        "feature_engine_version": FEATURE_ENGINE_VERSION,
        "target_engine_version": TARGET_ENGINE_VERSION,
        "feature_names": list(feature_names),
        "target_names": list(targets),
        "contract_fingerprint": contract_fingerprint(),
        "rows": int(len(epochs)),
        "mints": [schedule.mint for schedule in schedules],
        "feature_count": len(feature_names),
        "target_count": len(targets),
        "currency": "USD",
        "market_cap": {
            "formula": "causal token USD price multiplied by 1,000,000,000 tokens",
            "supply_assumption": PUMPFUN_TOKEN_SUPPLY,
        },
        "storage_contract": (
            "raw archive streamed once; no transaction-level SQLite materialization"
        ),
        "causal_contract": (
            "features use only swaps at or before observation_epoch; targets use "
            "only later five-second buckets within the same verified interval"
        ),
        "research_status": "causal_research_dataset_not_evidence_of_edge",
    }
    manifest_path = args.output.with_suffix(".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "status": "complete",
        "output": str(args.output),
        "manifest": str(manifest_path),
        "sha256": digest,
        "rows": len(epochs),
        "mints": len(schedules),
        "source_quality": source_quality,
    }, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
