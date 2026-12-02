#!/usr/bin/env python3
"""Selectively repair model days whose native-SOL quote was not normalized.

The immutable raw archives remain unchanged.  Only windows whose discovery
metadata uses the System Program native-SOL sentinel are decoded.  Every row
for the affected mints is regenerated; rows for all other mints are copied
verbatim and checked after the canonical sort.  A staged artifact is verified
before the canonical NPZ is replaced, and the old pair is retained as backup.
"""

from __future__ import annotations

from pathlib import Path as _Path
import sys as _sys
_repo = _Path(__file__).resolve().parents[2]
_sys.path.append(str(_repo / "tools/acquisition"))

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import numpy as np
import zstandard as zstd

from archive_day_shard import manifest_path as standard_manifest_path
from decode_enrichment_windows import (
    DECODER_VERSION,
    NATIVE_SOL_SENTINEL,
    WSOL_MINT,
    choose_pool_leg,
    decode_swap_with_reason,
    signer_keys,
    token_deltas,
    transaction_signature,
)
from legacy_completion_snapshot import load_snapshot
from materialize_archive_trajectory import (
    FEATURE_ENGINE_VERSION,
    TARGET_ENGINE_VERSION,
    WindowContext,
    build_schedules,
    load_windows,
)
from materialize_trajectory_v2 import (
    PUMPFUN_TOKEN_SUPPLY,
    USD_STABLECOIN_MINTS,
    WRAPPED_SOL_MINT,
    _atomic_savez,
    process_mint_events,
    target_names,
)
from model_contract import contract_fingerprint, expanded_feature_names
from reference_market import load_reference_series
from sharded_spool_v3 import decode_record
from spool_enrichment_pages import (
    load_meta,
    page_paths,
    read_verified_spooled_page,
    window_dir,
)
from trajectory_features_v2 import SwapEvent


POLICY = "causal_enrichment_v4_information"
ARRAY_NAMES = (
    "features",
    "targets",
    "observation_epoch",
    "campaign_start_epoch",
    "campaign_ordinal",
    "mint_code",
)


@dataclass(frozen=True)
class RepairSource:
    kind: str
    shard: Path | None
    snapshot: Path | None
    shard_manifest: dict[str, Any] | None
    legacy_window_ids: frozenset[int]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def reason_status(reason: str) -> str:
    if reason == "decoded_swap":
        return "decoded_swap"
    if reason == "non_swap_flow":
        return "not_swap"
    return "unsupported"


def old_native_reason(transaction: dict[str, Any], mint: str, pool: str) -> str:
    """Reproduce the pre-fix result without reintroducing the old decoder."""
    if not transaction_signature(transaction):
        return "missing_signature"
    if transaction.get("blockTime") is None:
        return "missing_block_time"
    if transaction.get("meta", {}).get("err") is not None:
        return "failed_transaction"
    leg = choose_pool_leg(token_deltas(transaction, mint), pool, signer_keys(transaction))
    if leg is None:
        return "missing_token_pool_leg"
    # The System Program sentinel can never occur in SPL token balances.
    return "missing_quote_pool_leg"


def source_for_day(archive_root: Path, policy: str, value: date) -> RepairSource:
    standard_manifest = standard_manifest_path(archive_root, policy, value)
    if standard_manifest.is_file():
        manifest = json.loads(standard_manifest.read_text())
        if manifest.get("status") != "complete":
            raise RuntimeError(f"standard archive is not complete: {value}")
        directory = standard_manifest.parent
        shard = directory / str(manifest["shard"]["file"])
        if not shard.is_file() or shard.stat().st_size != int(manifest["shard"]["bytes"]):
            raise RuntimeError(f"standard shard missing or wrong size: {value}")
        legacy = manifest.get("legacy_completion")
        snapshot = directory / str(legacy["file"]) if legacy else None
        legacy_ids: set[int] = set()
        if snapshot is not None:
            if sha256_file(snapshot) != str(legacy["sha256"]):
                raise RuntimeError(f"standard legacy snapshot hash mismatch: {value}")
            snap = load_snapshot(snapshot, policy=policy, process_date=value)
            legacy_ids = {int(row["window_id"]) for row in snap["window_records"]}
        return RepairSource(
            "standard_hybrid",
            shard,
            snapshot,
            manifest,
            frozenset(legacy_ids),
        )

    directory = archive_root / "legacy_refetch_cache" / policy / value.isoformat()
    archive_manifest = directory / "archive.manifest.json"
    if not archive_manifest.is_file():
        raise RuntimeError(f"no committed repair source for {value}")
    manifest = json.loads(archive_manifest.read_text())
    if manifest.get("status") != "complete" or manifest.get("date") != value.isoformat():
        raise RuntimeError(f"legacy refetch archive is not complete: {value}")
    shard = directory / str(manifest["shard"]["file"])
    snapshot = directory / str(manifest["snapshot"]["file"])
    if not shard.is_file() or shard.stat().st_size != int(manifest["shard"]["bytes"]):
        raise RuntimeError(f"legacy refetch shard missing or wrong size: {value}")
    if not snapshot.is_file() or sha256_file(snapshot) != manifest["snapshot"]["sha256"]:
        raise RuntimeError(f"legacy refetch snapshot mismatch: {value}")
    snap = load_snapshot(snapshot, policy=policy, process_date=value)
    ids = {int(row["window_id"]) for row in snap["window_records"]}
    return RepairSource("legacy_refetch", shard, snapshot, manifest, frozenset(ids))


def iter_target_legacy_transactions(
    snapshot_path: Path,
    target_ids: set[int],
) -> Iterator[tuple[int, dict[str, Any]]]:
    snapshot = load_snapshot(snapshot_path)
    records = {
        int(row["window_id"]): row
        for row in snapshot["window_records"]
        if int(row["window_id"]) in target_ids
    }
    if set(records) != target_ids:
        raise RuntimeError("affected legacy windows are absent from snapshot")
    root = Path(str(snapshot["legacy_spool_root"]))
    policy = str(snapshot["policy_version"])
    for window_id, record in records.items():
        directory = window_dir(root, policy, window_id)
        token = None
        transactions = 0
        for ordinal in range(int(record["pages"])):
            _, meta_path = page_paths(directory, ordinal)
            meta = load_meta(meta_path)
            if meta.window_id != window_id or meta.page_ordinal != ordinal:
                raise RuntimeError(f"legacy page identity mismatch: {window_id}:{ordinal}")
            if meta.request_token != token:
                raise RuntimeError(f"legacy pagination mismatch: {window_id}:{ordinal}")
            _compressed, payload = read_verified_spooled_page(directory, meta)
            rows = payload.get("transactions")
            if not isinstance(rows, list) or len(rows) != meta.transactions_received:
                raise RuntimeError(f"legacy transaction count mismatch: {window_id}:{ordinal}")
            transactions += len(rows)
            token = meta.response_token
            for transaction in rows:
                yield window_id, transaction
        if token is not None or transactions != int(record["transactions"]):
            raise RuntimeError(f"legacy window reconciliation failed: {window_id}")


def iter_target_shard_transactions(
    source: RepairSource,
    target_ids: set[int],
) -> Iterator[tuple[int, dict[str, Any]]]:
    if source.shard is None or source.shard_manifest is None:
        if target_ids:
            raise RuntimeError("target HSP3 windows requested without a shard")
        return
    decompressor = zstd.ZstdDecompressor()
    seen_pages: Counter[int] = Counter()
    seen_transactions: Counter[int] = Counter()
    tokens: dict[int, str | None] = {window_id: None for window_id in target_ids}
    offset = pages = transactions = 0
    with source.shard.open("rb") as handle:
        size = source.shard.stat().st_size
        while offset < size:
            header, compressed, record_size = decode_record(handle, offset)
            offset += record_size
            pages += 1
            transactions += int(header["transactions"])
            window_id = int(header["window_id"])
            if window_id not in target_ids:
                continue
            ordinal = int(header["page_ordinal"])
            if ordinal != seen_pages[window_id]:
                raise RuntimeError(f"HSP3 page ordinal mismatch: {window_id}:{ordinal}")
            if header.get("request_token") != tokens[window_id]:
                raise RuntimeError(f"HSP3 pagination mismatch: {window_id}:{ordinal}")
            payload = json.loads(decompressor.decompress(compressed))
            rows = payload.get("transactions")
            if payload.get("version") != "helius-full-page-v1":
                raise RuntimeError("unsupported HSP3 payload version")
            if not isinstance(rows, list) or len(rows) != int(header["transactions"]):
                raise RuntimeError(f"HSP3 transaction count mismatch: {window_id}:{ordinal}")
            seen_pages[window_id] += 1
            seen_transactions[window_id] += len(rows)
            tokens[window_id] = header.get("response_token")
            for transaction in rows:
                yield window_id, transaction
    if offset != source.shard.stat().st_size:
        raise RuntimeError("HSP3 shard ended between records")
    manifest = source.shard_manifest
    if pages != int(manifest["pages"]) or transactions != int(manifest["transactions"]):
        raise RuntimeError("HSP3 header totals disagree with archive manifest")
    if set(seen_pages) != target_ids:
        raise RuntimeError(f"affected HSP3 coverage mismatch: {sorted(target_ids-set(seen_pages))[:10]}")
    if any(value is not None for value in tokens.values()):
        raise RuntimeError("affected HSP3 window is not terminal")


def update_counter(counter: Counter[str], old: str, new: str) -> None:
    counter[old] -= 1
    if counter[old] < 0:
        raise RuntimeError(f"source-quality counter underflow: {old}")
    counter[new] += 1


def collect_repaired_events(
    *,
    source: RepairSource,
    windows: dict[int, WindowContext],
    reference_path: Path,
    old_quality: dict[str, Any],
) -> tuple[dict[str, list[SwapEvent]], dict[str, Any], dict[str, Any]]:
    affected = {
        window_id: row
        for window_id, row in windows.items()
        if row.quote_mint == NATIVE_SOL_SENTINEL
    }
    target_ids = set(affected)
    if not target_ids:
        return {}, old_quality, {"affected_windows": 0, "affected_mints": 0}
    legacy_ids = target_ids & set(source.legacy_window_ids)
    shard_ids = target_ids - legacy_ids
    if source.kind == "legacy_refetch":
        # The refetch shard itself contains every snapshot window.
        shard_ids = target_ids
        legacy_ids = set()

    reasons = Counter(old_quality["decoder_reason_counts"])
    statuses = Counter(old_quality["decoder_status_counts"])
    reference = load_reference_series(str(reference_path.resolve()))
    events: dict[str, list[SwapEvent]] = defaultdict(list)
    signatures: dict[str, set[str]] = defaultdict(set)
    affected_memberships = newly_decoded = duplicate_memberships = 0
    old_missing_quote = 0

    streams: list[Iterator[tuple[int, dict[str, Any]]]] = []
    if legacy_ids:
        if source.snapshot is None:
            raise RuntimeError("legacy affected windows lack a snapshot")
        streams.append(iter_target_legacy_transactions(source.snapshot, legacy_ids))
    if shard_ids:
        streams.append(iter_target_shard_transactions(source, shard_ids))

    for stream in streams:
        for window_id, transaction in stream:
            window = affected[window_id]
            old_reason = old_native_reason(transaction, window.mint, window.pool)
            swap, new_reason = decode_swap_with_reason(
                transaction, window.mint, window.pool, window.quote_mint
            )
            update_counter(reasons, old_reason, new_reason)
            update_counter(statuses, reason_status(old_reason), reason_status(new_reason))
            affected_memberships += 1
            old_missing_quote += int(old_reason == "missing_quote_pool_leg")
            if swap is None:
                continue
            newly_decoded += 1
            signature = swap.signature
            if signature in signatures[window.mint]:
                duplicate_memberships += 1
                continue
            signatures[window.mint].add(signature)
            if swap.quote_mint == WRAPPED_SOL_MINT:
                quote_usd = reference.at_or_before(swap.block_time)
            elif swap.quote_mint in USD_STABLECOIN_MINTS:
                quote_usd = 1.0
            else:
                raise RuntimeError(f"unsupported repaired quote mint: {swap.quote_mint}")
            price = float(swap.pool_price_quote or swap.execution_price_quote) * quote_usd
            if price <= 0:
                reasons["nonpositive_usd_price"] += 1
                statuses["unsupported"] += 1
                continue
            events[window.mint].append(SwapEvent(
                epoch=swap.block_time,
                slot=swap.slot,
                transaction_index=int(transaction.get("transactionIndex") or -1),
                signature=signature,
                side=swap.side,
                quote_amount=swap.quote_amount * quote_usd,
                price_quote=price,
                trader=swap.trader,
            ))
    for rows in events.values():
        rows.sort(key=lambda item: item.order_key)

    quality = dict(old_quality)
    quality["decoder_reason_counts"] = {k: v for k, v in reasons.items() if v}
    quality["decoder_status_counts"] = {k: v for k, v in statuses.items() if v}
    quality["unique_decoded_swaps"] = int(old_quality["unique_decoded_swaps"]) + sum(
        len(value) for value in signatures.values()
    )
    quality["duplicate_swap_memberships"] = int(
        old_quality.get("duplicate_swap_memberships", 0)
    ) + duplicate_memberships
    memberships = int(old_quality["transaction_memberships"])
    quality["unsupported_rate"] = statuses.get("unsupported", 0) / memberships
    audit = {
        "affected_windows": len(affected),
        "affected_mints": len({row.mint for row in affected.values()}),
        "affected_memberships": affected_memberships,
        "old_missing_quote_memberships": old_missing_quote,
        "newly_decoded_memberships": newly_decoded,
        "new_unique_swaps": sum(len(value) for value in signatures.values()),
        "new_duplicate_swap_memberships": duplicate_memberships,
        "residual_missing_quote_pool_leg": reasons.get("missing_quote_pool_leg", 0),
    }
    return events, quality, audit


def merge_arrays(
    old_arrays: dict[str, np.ndarray],
    repaired_by_code: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]],
) -> dict[str, np.ndarray]:
    affected_codes = np.array(sorted(repaired_by_code), dtype=np.int32)
    keep = ~np.isin(old_arrays["mint_code"], affected_codes)
    pieces: dict[str, list[np.ndarray]] = {
        name: [old_arrays[name][keep]] for name in ARRAY_NAMES
    }
    for code, (features, targets, epochs, starts, ordinals) in repaired_by_code.items():
        if not (len(features) == len(targets) == len(epochs) == len(starts) == len(ordinals)):
            raise RuntimeError(f"repaired row-count mismatch for mint code {code}")
        pieces["features"].append(features)
        pieces["targets"].append(targets)
        pieces["observation_epoch"].append(epochs)
        pieces["campaign_start_epoch"].append(starts)
        pieces["campaign_ordinal"].append(ordinals)
        pieces["mint_code"].append(np.full(len(epochs), code, dtype=np.int32))
    merged = {name: np.concatenate(values) for name, values in pieces.items()}
    order = np.lexsort((merged["mint_code"], merged["observation_epoch"]))
    merged = {name: value[order] for name, value in merged.items()}

    repaired_keep = ~np.isin(merged["mint_code"], affected_codes)
    for name in ARRAY_NAMES:
        before = old_arrays[name][keep]
        after = merged[name][repaired_keep]
        if before.shape != after.shape or before.dtype != after.dtype:
            raise RuntimeError(f"unaffected {name} shape/dtype changed")
        if before.tobytes() != after.tobytes():
            raise RuntimeError(f"unaffected {name} values changed")
    return merged


def validate_arrays(arrays: dict[str, np.ndarray], mint_count: int) -> None:
    rows = len(arrays["observation_epoch"])
    if rows <= 0 or any(len(arrays[name]) != rows for name in ARRAY_NAMES):
        raise RuntimeError("final artifact arrays have inconsistent row counts")
    codes = arrays["mint_code"]
    if codes.min(initial=0) < 0 or codes.max(initial=-1) >= mint_count:
        raise RuntimeError("final artifact contains an invalid mint code")
    order = np.lexsort((codes, arrays["observation_epoch"]))
    if not np.array_equal(order, np.arange(rows)):
        raise RuntimeError("final artifact is not in canonical order")
    identity = np.rec.fromarrays(
        (codes, arrays["campaign_start_epoch"], arrays["observation_epoch"]),
        names=("mint", "campaign", "epoch"),
    )
    if len(np.unique(identity)) != rows:
        raise RuntimeError("final artifact contains duplicate row identities")
    if not np.isfinite(arrays["targets"]).all():
        raise RuntimeError("final artifact contains non-finite targets")


def repair_day(args: argparse.Namespace, value: date) -> dict[str, Any]:
    canonical = args.output_root / value.isoformat() / "trajectory_v3_usd.npz"
    old_manifest_path = canonical.with_suffix(".manifest.json")
    if not canonical.is_file() or not old_manifest_path.is_file():
        raise RuntimeError(f"canonical materialization is missing: {value}")
    old_manifest = json.loads(old_manifest_path.read_text())
    if sha256_file(canonical) != old_manifest["artifact_sha256"]:
        raise RuntimeError(f"canonical artifact hash mismatch before repair: {value}")
    windows = load_windows(args.universe_db, args.policy_version, value, args.timezone)
    affected_mints = sorted({
        row.mint for row in windows.values() if row.quote_mint == NATIVE_SOL_SENTINEL
    })
    if not affected_mints:
        return {"date": value.isoformat(), "status": "unaffected"}
    prior_repair = old_manifest.get("native_sol_selective_repair") or {}
    if (
        old_manifest.get("decoder_version") == DECODER_VERSION
        and prior_repair.get("version") == "native-sol-selective-repair-v1"
    ):
        return {
            "date": value.isoformat(),
            "status": "already_repaired",
            "affected_windows": int(prior_repair["affected_windows"]),
            "affected_mints": int(prior_repair["affected_mints"]),
        }
    if not args.execute:
        return {
            "date": value.isoformat(),
            "status": "planned",
            "affected_windows": sum(
                row.quote_mint == NATIVE_SOL_SENTINEL for row in windows.values()
            ),
            "affected_mints": len(affected_mints),
        }
    schedules = build_schedules(windows)
    if [item.mint for item in schedules] != list(old_manifest["mints"]):
        raise RuntimeError(f"mint-code contract changed since materialization: {value}")
    source = source_for_day(args.archive_root, args.policy_version, value)
    reference_root = args.output_root / "reference"
    reference = reference_root / f"sol_usd_{value.isoformat()}_context6h.json"
    if not reference.is_file():
        # August 4 was materialized before the context6h naming convention.
        reference = reference_root / f"sol_usd_{value.isoformat()}.json"
    if not reference.is_file():
        raise RuntimeError(f"reference series missing: {reference}")
    events, quality, audit = collect_repaired_events(
        source=source,
        windows=windows,
        reference_path=reference,
        old_quality=old_manifest["source_quality"],
    )
    schedule_by_mint = {item.mint: item for item in schedules}
    code_by_mint = {item.mint: index for index, item in enumerate(schedules)}
    repaired_by_code: dict[
        int, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]
    ] = {}
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(
                process_mint_events,
                str(args.universe_db),
                schedule_by_mint[mint],
                str(reference.resolve()),
                events.get(mint, []),
            ): mint
            for mint in affected_mints
        }
        for future in as_completed(futures):
            mint = futures[future]
            features, targets, epochs, starts, ordinals = future.result()
            # The reference worker returns a one-dimensional empty ndarray
            # when a mint has decoded events but no eligible observation row.
            # Normalize that edge case to the canonical matrix widths before
            # merging; a non-empty wrong width remains a hard failure below.
            features = np.asarray(features, dtype=np.float32).reshape(
                (-1, len(expanded_feature_names()))
            )
            targets = np.asarray(targets, dtype=np.float32).reshape(
                (-1, len(target_names()))
            )
            repaired_by_code[code_by_mint[mint]] = (
                features,
                targets,
                np.asarray(epochs, dtype=np.int64),
                np.asarray(starts, dtype=np.int64),
                np.asarray(ordinals, dtype=np.int16),
            )

    with np.load(canonical) as values:
        old_arrays = {name: values[name].copy() for name in ARRAY_NAMES}
    merged = merge_arrays(old_arrays, repaired_by_code)
    validate_arrays(merged, len(schedules))
    if merged["features"].shape[1] != len(expanded_feature_names()):
        raise RuntimeError("repaired feature width changed")
    if merged["targets"].shape[1] != len(target_names()):
        raise RuntimeError("repaired target width changed")

    staging = args.output_root / "native_sol_repair_staging" / value.isoformat()
    staging.mkdir(parents=True, exist_ok=True)
    staged_npz = staging / canonical.name
    staged_manifest = staged_npz.with_suffix(".manifest.json")
    _atomic_savez(staged_npz, **merged)
    staged_hash = sha256_file(staged_npz)
    manifest = dict(old_manifest)
    manifest.update({
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "artifact_sha256": staged_hash,
        "decoder_version": DECODER_VERSION,
        "rows": int(len(merged["observation_epoch"])),
        "source_quality": quality,
        "native_sol_selective_repair": {
            **audit,
            "version": "native-sol-selective-repair-v1",
            "old_artifact_sha256": old_manifest["artifact_sha256"],
            "unaffected_rows_preserved_exactly": True,
            "source_kind": source.kind,
        },
    })
    atomic_json(staged_manifest, manifest)
    if sha256_file(staged_npz) != json.loads(staged_manifest.read_text())["artifact_sha256"]:
        raise RuntimeError("staged artifact verification failed")
    with np.load(staged_npz) as values:
        staged_arrays = {name: values[name] for name in ARRAY_NAMES}
        validate_arrays(staged_arrays, len(schedules))

    backup = args.output_root / "native_sol_repair_backup" / value.isoformat()
    backup.mkdir(parents=True, exist_ok=True)
    backup_npz = backup / canonical.name
    backup_manifest = backup / old_manifest_path.name
    if backup_npz.exists() or backup_manifest.exists():
        raise RuntimeError(f"repair backup already exists: {backup}")
    shutil.copy2(canonical, backup_npz)
    shutil.copy2(old_manifest_path, backup_manifest)
    if sha256_file(backup_npz) != old_manifest["artifact_sha256"]:
        raise RuntimeError("repair backup hash mismatch")
    os.replace(staged_npz, canonical)
    os.replace(staged_manifest, old_manifest_path)
    if sha256_file(canonical) != manifest["artifact_sha256"]:
        raise RuntimeError("installed repaired artifact hash mismatch")
    return {
        "date": value.isoformat(),
        "status": "repaired",
        "old_rows": int(old_manifest["rows"]),
        "new_rows": int(manifest["rows"]),
        "old_unsupported_rate": old_manifest["source_quality"]["unsupported_rate"],
        "new_unsupported_rate": quality["unsupported_rate"],
        **audit,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universe-db", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--end-date", type=date.fromisoformat, required=True)
    parser.add_argument("--policy-version", default=POLICY)
    parser.add_argument("--timezone", default="America/Toronto")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.end_date < args.start_date:
        raise SystemExit("--end-date precedes --start-date")
    if not 1 <= args.workers <= 12:
        raise SystemExit("--workers must be between 1 and 12")
    value = args.start_date
    results = []
    while value <= args.end_date:
        result = repair_day(args, value)
        results.append(result)
        print(json.dumps(result, sort_keys=True), flush=True)
        value += timedelta(days=1)
    print(json.dumps({
        "status": "complete" if args.execute else "planned",
        "days": results,
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
