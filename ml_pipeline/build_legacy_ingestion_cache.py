#!/usr/bin/env python3
"""Consolidate a committed legacy page spool into one verified HSP3 cache.

The immutable external archive is never modified.  The cache is an optional,
rebuildable read optimization for model materialization: source pages are read
and authenticated once, then appended in canonical order to a local shard.
Only a fully reconciled cache receives a completion manifest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from archive_training_source import (
    LEGACY_PREFETCH_PAGES,
    LEGACY_READ_WORKERS,
    _legacy_requests,
    _ordered_bounded_load,
)
from legacy_completion_snapshot import load_snapshot
from sharded_spool_v3 import CompressedPage, ShardWriter, encode_transactions, page_key
from spool_checkpoint_v2 import canonical_json, durable_atomic_write
from spool_enrichment_pages import DEFAULT_COMPRESSION_CODEC


CACHE_VERSION = "legacy-ingestion-cache-v1"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--name", default="legacy-prefix")
    parser.add_argument("--read-workers", type=int, default=LEGACY_READ_WORKERS)
    parser.add_argument("--prefetch-pages", type=int, default=LEGACY_PREFETCH_PAGES)
    parser.add_argument(
        "--finalize-existing",
        action="store_true",
        help="Verify an already-refetched HSP3 shard and commit its cache manifest.",
    )
    parser.add_argument("--replace", action="store_true")
    return parser.parse_args()


def _page_from_source(
    meta: Any,
    source_compressed: bytes,
    payload: dict[str, Any],
) -> CompressedPage:
    rows = payload["transactions"]
    # HSP3 payloads are always zstd-json-v1.  Existing zstd source bytes could
    # be reused, but recompression here keeps this helper independent from the
    # legacy codec and produces one canonical cache representation.
    compressed = (
        source_compressed
        if meta.compression_codec == "zstd-json-v1"
        else encode_transactions(rows)
    )
    header = {
        "version": "helius-sharded-page-v3",
        "key": page_key(meta.window_id, meta.page_ordinal),
        "window_id": meta.window_id,
        "page_ordinal": meta.page_ordinal,
        "request_token": meta.request_token,
        "response_token": meta.response_token,
        "transactions": len(rows),
        "first_block_time": meta.first_block_time,
        "last_block_time": meta.last_block_time,
        "rpc_credits": meta.rpc_credits,
        "payload_sha256": hashlib.sha256(compressed).hexdigest(),
        "compression": DEFAULT_COMPRESSION_CODEC,
    }
    return CompressedPage(header["key"], header, compressed)


def build(args: argparse.Namespace) -> dict[str, Any]:
    snapshot = load_snapshot(args.snapshot)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = args.output_dir / f"{args.name}.manifest.json"
    shard_path = args.output_dir / f"{args.name}.hsp3"
    if manifest_path.exists() and not args.replace:
        manifest = json.loads(manifest_path.read_text())
        if manifest.get("status") != "complete":
            raise RuntimeError("legacy ingestion cache manifest is incomplete")
        if manifest.get("source_snapshot_sha256") != sha256_file(args.snapshot):
            raise RuntimeError("legacy ingestion cache names a different snapshot")
        if shard_path.stat().st_size != int(manifest["shard_bytes"]):
            raise RuntimeError("legacy ingestion cache shard size mismatch")
        return manifest
    if args.replace:
        for suffix in (
            ".hsp3", ".checkpoint.json", ".resume-index.json.zst",
            ".clean-resume.json", ".manifest.json", ".writer.lock",
        ):
            (args.output_dir / f"{args.name}{suffix}").unlink(missing_ok=True)

    records = {int(row["window_id"]): row for row in snapshot["window_records"]}
    token_by_window = {window_id: None for window_id in records}
    pages_by_window = {window_id: 0 for window_id in records}
    tx_by_window = {window_id: 0 for window_id in records}
    total_pages = total_transactions = 0
    pending: list[CompressedPage] = []
    with ShardWriter(args.output_dir, args.name) as writer:
        loaded = _ordered_bounded_load(
            iter(_legacy_requests(snapshot)),
            workers=args.read_workers,
            prefetch=args.prefetch_pages,
        )
        for request, meta, source_compressed, payload in loaded:
            if meta.request_token != token_by_window[meta.window_id]:
                raise RuntimeError(
                    f"broken source pagination chain {meta.window_id}:{meta.page_ordinal}"
                )
            token_by_window[meta.window_id] = meta.response_token
            pages_by_window[meta.window_id] += 1
            tx_by_window[meta.window_id] += meta.transactions_received
            total_pages += 1
            total_transactions += meta.transactions_received
            pending.append(_page_from_source(meta, source_compressed, payload))
            if len(pending) >= 32:
                writer.append_batch(pending)
                pending.clear()
            if total_pages % 1000 == 0:
                print(json.dumps({
                    "phase": "consolidate", "pages": total_pages,
                    "transactions": total_transactions,
                }), flush=True)
        if pending:
            writer.append_batch(pending)
        for window_id, record in records.items():
            if pages_by_window[window_id] != int(record["pages"]):
                raise RuntimeError(f"cache page reconciliation failed for {window_id}")
            if tx_by_window[window_id] != int(record["transactions"]):
                raise RuntimeError(f"cache transaction reconciliation failed for {window_id}")
            if token_by_window[window_id] is not None:
                raise RuntimeError(f"cache source window not exhausted: {window_id}")
        if len(writer.catalog) != total_pages:
            raise RuntimeError("cache logical record total does not match source pages")
        writer.write_clean_resume_snapshot()

    checkpoint = args.output_dir / f"{args.name}.checkpoint.json"
    manifest = {
        "version": CACHE_VERSION,
        "status": "complete",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_snapshot": str(args.snapshot.resolve()),
        "source_snapshot_sha256": sha256_file(args.snapshot),
        "windows": len(records),
        "pages": total_pages,
        "transactions": total_transactions,
        "shard": shard_path.name,
        "shard_bytes": shard_path.stat().st_size,
        "shard_sha256": sha256_file(shard_path),
        "checkpoint": checkpoint.name,
        "checkpoint_sha256": sha256_file(checkpoint),
    }
    durable_atomic_write(manifest_path, canonical_json(manifest))
    return manifest


def finalize_existing(args: argparse.Namespace) -> dict[str, Any]:
    """Commit a cache manifest only after full snapshot/shard reconciliation."""
    snapshot = load_snapshot(args.snapshot)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = args.output_dir / f"{args.name}.manifest.json"
    shard_path = args.output_dir / f"{args.name}.hsp3"
    checkpoint = args.output_dir / f"{args.name}.checkpoint.json"
    if not shard_path.is_file() or not checkpoint.is_file():
        raise RuntimeError("refetched legacy cache shard/checkpoint is missing")
    records = {int(row["window_id"]): row for row in snapshot["window_records"]}
    total_pages = total_transactions = 0
    with ShardWriter(args.output_dir, args.name, full_verify=True) as writer:
        shard_window_ids = set(writer.headers_by_window)
        if shard_window_ids != set(records):
            missing = sorted(set(records) - shard_window_ids)[:10]
            extra = sorted(shard_window_ids - set(records))[:10]
            raise RuntimeError(
                f"refetched cache window mismatch missing={missing} extra={extra}"
            )
        for window_id, record in records.items():
            headers = writer.window_headers(window_id)
            # Page boundaries are transport details, not transaction identity.
            # Helius can return the same ordered transactions with a different
            # page size across fetches. Completeness is established below by a
            # contiguous cursor chain, terminal cursor, and exact transaction
            # count; requiring the historical page count rejects valid refetches.
            token = None
            transactions = 0
            for ordinal, header in enumerate(headers):
                if int(header["page_ordinal"]) != ordinal:
                    raise RuntimeError(f"refetched cache ordinal gap: {window_id}")
                if header.get("request_token") != token:
                    raise RuntimeError(f"refetched cache token mismatch: {window_id}")
                token = header.get("response_token")
                transactions += int(header["transactions"])
            if token is not None:
                raise RuntimeError(f"refetched cache window is incomplete: {window_id}")
            if transactions != int(record["transactions"]):
                raise RuntimeError(f"refetched cache transaction mismatch: {window_id}")
            total_pages += len(headers)
            total_transactions += transactions
        writer.write_clean_resume_snapshot()
    manifest = {
        "version": CACHE_VERSION,
        "status": "complete",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_snapshot": str(args.snapshot.resolve()),
        "source_snapshot_sha256": sha256_file(args.snapshot),
        "provenance": "helius-legacy-window-refetch-v1",
        "windows": len(records),
        "pages": total_pages,
        "transactions": total_transactions,
        "shard": shard_path.name,
        "shard_bytes": shard_path.stat().st_size,
        "shard_sha256": sha256_file(shard_path),
        "checkpoint": checkpoint.name,
        "checkpoint_sha256": sha256_file(checkpoint),
    }
    durable_atomic_write(manifest_path, canonical_json(manifest))
    return manifest


def main() -> int:
    args = parse_args()
    if not 1 <= args.read_workers <= 16:
        raise SystemExit("--read-workers must be between 1 and 16")
    if args.prefetch_pages < args.read_workers:
        raise SystemExit("--prefetch-pages must be at least --read-workers")
    result = finalize_existing(args) if args.finalize_existing else build(args)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
