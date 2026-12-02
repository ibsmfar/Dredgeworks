#!/usr/bin/env python3
"""Read either completed historical archive format through one strict contract.

The August historical collection exists in two physical layouts:

* the legacy page-per-file spool, committed by a completion snapshot; and
* the HSP3 day shard, which may itself reference a legacy-spool prefix.

This module deliberately hides that distinction from downstream decoding.  A
page is yielded only after its checksum, pagination identity, transaction
count, time bounds, and final-token chain have been validated.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from concurrent.futures import Future, ThreadPoolExecutor
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import zstandard as zstd

from .manifests import manifest_path, validate_existing, load_snapshot
from .day_reader import iter_archived_pages
from .hsp3 import SUPPORTED_PAGE_VERSIONS, decode_record
from .spool_pages import (
    PageMeta,
    load_meta,
    page_paths,
    read_verified_spooled_page,
    window_dir,
)


LEGACY_READ_WORKERS = 4
LEGACY_PREFETCH_PAGES = 16
CACHE_VERSION = "legacy-ingestion-cache-v1"


@dataclass(frozen=True)
class SourcePage:
    window_id: int
    page_ordinal: int
    request_token: str | None
    response_token: str | None
    transactions_received: int
    first_block_time: int | None
    last_block_time: int | None
    rpc_credits: int
    source_reference: str
    transactions: list[dict[str, Any]]


@dataclass(frozen=True)
class LegacyPageRequest:
    directory: Path
    window_id: int
    page_ordinal: int


def _legacy_requests(snapshot: dict[str, Any]) -> Iterator[LegacyPageRequest]:
    root = Path(str(snapshot["legacy_spool_root"]))
    policy = str(snapshot["policy_version"])
    for record in snapshot["window_records"]:
        window_id = int(record["window_id"])
        directory = window_dir(root, policy, window_id)
        for ordinal in range(int(record["pages"])):
            yield LegacyPageRequest(directory, window_id, ordinal)


def _load_legacy_page(
    request: LegacyPageRequest,
) -> tuple[LegacyPageRequest, PageMeta, bytes, dict[str, Any]]:
    _, meta_path = page_paths(request.directory, request.page_ordinal)
    if not meta_path.is_file():
        raise RuntimeError(
            "missing committed legacy metadata "
            f"window={request.window_id} page={request.page_ordinal}"
        )
    meta = load_meta(meta_path)
    if meta.window_id != request.window_id or meta.page_ordinal != request.page_ordinal:
        raise RuntimeError(
            f"legacy page identity mismatch window={request.window_id} "
            f"page={request.page_ordinal}"
        )
    compressed, payload = read_verified_spooled_page(request.directory, meta)
    return request, meta, compressed, payload


def _ordered_bounded_load(
    requests: Iterator[LegacyPageRequest],
    *,
    workers: int,
    prefetch: int,
) -> Iterator[tuple[LegacyPageRequest, PageMeta, bytes, dict[str, Any]]]:
    """Load concurrently but yield in canonical request order.

    Only ``prefetch`` pages can be resident or in flight.  A later page may
    finish first, but it cannot pass an earlier page into pagination
    validation or downstream decoding.
    """
    if workers < 1 or prefetch < workers:
        raise ValueError("legacy prefetch must be at least the worker count")
    with ThreadPoolExecutor(max_workers=workers) as executor:
        pending: deque[
            Future[tuple[LegacyPageRequest, PageMeta, bytes, dict[str, Any]]]
        ] = deque()
        exhausted = False
        while pending or not exhausted:
            while len(pending) < prefetch and not exhausted:
                try:
                    request = next(requests)
                except StopIteration:
                    exhausted = True
                    break
                pending.append(executor.submit(_load_legacy_page, request))
            if pending:
                yield pending.popleft().result()


def _legacy_pages(snapshot_path: Path) -> Iterator[SourcePage]:
    snapshot = load_snapshot(snapshot_path)
    records = {int(row["window_id"]): row for row in snapshot["window_records"]}
    tokens: dict[int, str | None] = {window_id: None for window_id in records}
    transactions_seen: dict[int, int] = {window_id: 0 for window_id in records}
    pages_seen: dict[int, int] = {window_id: 0 for window_id in records}
    loaded = _ordered_bounded_load(
        iter(_legacy_requests(snapshot)),
        workers=LEGACY_READ_WORKERS,
        prefetch=LEGACY_PREFETCH_PAGES,
    )
    for request, meta, _compressed, payload in loaded:
        window_id = request.window_id
        if meta.request_token != tokens[window_id]:
            raise RuntimeError(
                f"broken legacy pagination chain window={window_id} "
                f"page={request.page_ordinal}"
            )
        rows = payload.get("transactions")
        if not isinstance(rows, list) or len(rows) != meta.transactions_received:
            raise RuntimeError(
                f"legacy payload count mismatch window={window_id} "
                f"page={request.page_ordinal}"
            )
        transactions_seen[window_id] += len(rows)
        pages_seen[window_id] += 1
        tokens[window_id] = meta.response_token
        yield SourcePage(
            window_id=window_id,
            page_ordinal=request.page_ordinal,
            request_token=meta.request_token,
            response_token=meta.response_token,
            transactions_received=meta.transactions_received,
            first_block_time=meta.first_block_time,
            last_block_time=meta.last_block_time,
            rpc_credits=meta.rpc_credits,
            source_reference=str(request.directory / meta.data_file),
            transactions=rows,
        )
    for window_id, record in records.items():
        if pages_seen[window_id] != int(record["pages"]):
            raise RuntimeError(
                f"legacy page total mismatch window={window_id}: "
                f"{pages_seen[window_id]} != {record['pages']}"
            )
        if tokens[window_id] is not None:
            raise RuntimeError(f"legacy window is not exhausted: {window_id}")
        if transactions_seen[window_id] != int(record["transactions"]):
            raise RuntimeError(
                f"legacy transaction total mismatch window={window_id}: "
                f"{transactions_seen[window_id]} != {record['transactions']}"
            )


def _small_file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _cached_legacy_pages(
    cache_manifest_path: Path,
    snapshot_path: Path,
) -> Iterator[SourcePage]:
    """Read a completed consolidation cache through HSP3 record checksums."""
    manifest = json.loads(cache_manifest_path.read_text())
    if manifest.get("version") != CACHE_VERSION or manifest.get("status") != "complete":
        raise RuntimeError("legacy ingestion cache is not complete")
    if manifest.get("source_snapshot_sha256") != _small_file_sha256(snapshot_path):
        raise RuntimeError("legacy ingestion cache source snapshot mismatch")
    shard = cache_manifest_path.parent / str(manifest["shard"])
    if not shard.is_file() or shard.stat().st_size != int(manifest["shard_bytes"]):
        raise RuntimeError("legacy ingestion cache shard missing or wrong size")
    snapshot = load_snapshot(snapshot_path)
    records = {int(row["window_id"]): row for row in snapshot["window_records"]}
    tokens = {window_id: None for window_id in records}
    pages_seen = {window_id: 0 for window_id in records}
    tx_seen = {window_id: 0 for window_id in records}
    offset = total_pages = total_transactions = 0
    decompressor = zstd.ZstdDecompressor()
    with shard.open("rb") as handle:
        size = shard.stat().st_size
        while offset < size:
            header, compressed, record_size = decode_record(handle, offset)
            window_id = int(header["window_id"])
            ordinal = int(header["page_ordinal"])
            if window_id not in records:
                raise RuntimeError(f"cache contains unknown window {window_id}")
            if ordinal != pages_seen[window_id]:
                raise RuntimeError(
                    f"cache page ordinal mismatch window={window_id} page={ordinal}"
                )
            if header.get("request_token") != tokens[window_id]:
                raise RuntimeError(f"cache pagination mismatch window={window_id}")
            payload = json.loads(decompressor.decompress(compressed))
            rows = payload.get("transactions")
            if payload.get("version") not in SUPPORTED_PAGE_VERSIONS:
                raise RuntimeError("unsupported legacy cache payload version")
            if not isinstance(rows, list) or len(rows) != int(header["transactions"]):
                raise RuntimeError("legacy cache transaction count mismatch")
            pages_seen[window_id] += 1
            tx_seen[window_id] += len(rows)
            total_pages += 1
            total_transactions += len(rows)
            tokens[window_id] = header.get("response_token")
            offset += record_size
            yield SourcePage(
                window_id=window_id,
                page_ordinal=ordinal,
                request_token=header.get("request_token"),
                response_token=header.get("response_token"),
                transactions_received=len(rows),
                first_block_time=header.get("first_block_time"),
                last_block_time=header.get("last_block_time"),
                rpc_credits=int(header.get("rpc_credits") or 0),
                source_reference=f"{shard}#{header['key']}",
                transactions=rows,
            )
    if offset != shard.stat().st_size:
        raise RuntimeError("legacy cache ended between records")
    for window_id, record in records.items():
        # Helius page boundaries are transport details and may change between
        # otherwise identical fetches. Completeness is established by the
        # contiguous ordinal/cursor chain above, a terminal cursor below, and
        # the exact historical transaction total. Requiring the old page count
        # rejects a valid refetch when Helius repaginates the same transactions.
        if tx_seen[window_id] != int(record["transactions"]):
            raise RuntimeError(
                f"legacy cache transaction reconciliation failed: {window_id}"
            )
        if tokens[window_id] is not None:
            raise RuntimeError(f"legacy cache window not exhausted: {window_id}")
    if total_pages != int(manifest["pages"]):
        raise RuntimeError("legacy cache total pages disagree with manifest")
    if total_transactions != int(manifest["transactions"]):
        raise RuntimeError("legacy cache total transactions disagree with manifest")


def iter_day_pages(
    *,
    archive_root: Path,
    policy: str,
    process_date: date,
    legacy_snapshot: Path | None = None,
    legacy_cache_manifest: Path | None = None,
) -> Iterator[SourcePage]:
    """Yield every committed page exactly once, validating both layouts."""
    day_manifest = manifest_path(archive_root, policy, process_date)
    seen_windows: set[int] = set()
    expected_windows: set[int] = set()
    if day_manifest.is_file():
        manifest = validate_existing(archive_root, policy, process_date, deep=False)
        legacy = manifest.get("legacy_completion")
        if legacy is not None:
            embedded = day_manifest.parent / str(legacy["file"])
            snapshot = load_snapshot(embedded, policy=policy, process_date=process_date)
            expected_windows.update(
                int(row["window_id"]) for row in snapshot["window_records"]
            )
            legacy_pages = (
                _cached_legacy_pages(legacy_cache_manifest, embedded)
                if legacy_cache_manifest is not None
                else _legacy_pages(embedded)
            )
            for page in legacy_pages:
                seen_windows.add(page.window_id)
                yield page
        shard_file = day_manifest.parent / str(manifest["shard"]["file"])
        for archived in iter_archived_pages(archive_root, policy, process_date):
            header = archived.header
            window_id = int(header["window_id"])
            expected_windows.add(window_id)
            seen_windows.add(window_id)
            yield SourcePage(
                window_id=window_id,
                page_ordinal=int(header["page_ordinal"]),
                request_token=header.get("request_token"),
                response_token=header.get("response_token"),
                transactions_received=int(header["transactions"]),
                first_block_time=(
                    int(header["first_block_time"])
                    if header.get("first_block_time") is not None
                    else None
                ),
                last_block_time=(
                    int(header["last_block_time"])
                    if header.get("last_block_time") is not None
                    else None
                ),
                rpc_credits=int(header["rpc_credits"]),
                source_reference=f"{shard_file}#{header['key']}",
                transactions=archived.transactions,
            )
        if len(expected_windows) != int(manifest["windows"]):
            raise RuntimeError(
                f"archive window total mismatch: {len(expected_windows)} "
                f"!= {manifest['windows']}"
            )
    else:
        if legacy_snapshot is None:
            raise RuntimeError(
                f"no HSP3 day archive or legacy completion snapshot for {process_date}"
            )
        snapshot = load_snapshot(
            legacy_snapshot, policy=policy, process_date=process_date
        )
        expected_windows = {int(row["window_id"]) for row in snapshot["window_records"]}
        if len(expected_windows) != int(snapshot["expected_windows"]):
            raise RuntimeError("legacy snapshot is not a complete calendar day")
        legacy_pages = (
            _cached_legacy_pages(legacy_cache_manifest, legacy_snapshot)
            if legacy_cache_manifest is not None
            else _legacy_pages(legacy_snapshot)
        )
        for page in legacy_pages:
            seen_windows.add(page.window_id)
            yield page
    if seen_windows != expected_windows:
        missing = sorted(expected_windows - seen_windows)[:10]
        extra = sorted(seen_windows - expected_windows)[:10]
        raise RuntimeError(
            f"day page coverage mismatch missing={missing} extra={extra}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--legacy-snapshot", type=Path)
    args = parser.parse_args()
    pages = transactions = 0
    windows: set[int] = set()
    for page in iter_day_pages(
        archive_root=args.archive_root,
        policy=args.policy_version,
        process_date=args.date,
        legacy_snapshot=args.legacy_snapshot,
    ):
        pages += 1
        transactions += len(page.transactions)
        windows.add(page.window_id)
    print(
        json.dumps(
            {
                "status": "verified",
                "date": args.date.isoformat(),
                "windows": len(windows),
                "pages": pages,
                "transactions": transactions,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
