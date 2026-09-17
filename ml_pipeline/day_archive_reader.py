#!/usr/bin/env python3
"""Stream and exhaustively validate a committed HSP3 day archive."""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import zstandard as zstd
from archive_day_shard import archive_directory, validate_existing
from sharded_spool_v3 import SUPPORTED_PAGE_VERSIONS, decode_record


@dataclass(frozen=True)
class ArchivedPage:
    header: dict
    transactions: list[dict]


def iter_archived_pages(
    archive_root: Path,
    policy: str,
    value: date,
    *,
    verify_file_sha256: bool = False,
) -> Iterator[ArchivedPage]:
    manifest = validate_existing(archive_root, policy, value, deep=verify_file_sha256)
    directory = archive_directory(archive_root, policy, value)
    shard = directory / manifest["shard"]["file"]
    offset = records = transactions_seen = 0
    keys: set[str] = set()
    with shard.open("rb") as handle:
        while offset < shard.stat().st_size:
            header, payload, record_bytes = decode_record(handle, offset)
            key = str(header["key"])
            if key in keys:
                raise RuntimeError(f"duplicate logical page in archive: {key}")
            keys.add(key)
            decoded = json.loads(zstd.ZstdDecompressor().decompress(payload))
            rows = decoded.get("transactions")
            if decoded.get("version") not in SUPPORTED_PAGE_VERSIONS:
                raise RuntimeError(f"unsupported page payload: {key}")
            if not isinstance(rows, list) or len(rows) != int(header["transactions"]):
                raise RuntimeError(f"archive transaction count mismatch: {key}")
            records += 1
            transactions_seen += len(rows)
            offset += record_bytes
            yield ArchivedPage(header=header, transactions=rows)
    if offset != shard.stat().st_size:
        raise RuntimeError("archive ended between records")
    if records != int(manifest["records"]) or records != int(manifest["pages"]):
        raise RuntimeError("archive page total disagrees with manifest")
    if transactions_seen != int(manifest["transactions"]):
        raise RuntimeError("archive transaction total disagrees with manifest")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--policy-version", required=True)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--deep-file-checksum", action="store_true")
    args = parser.parse_args()
    pages = transactions = 0
    for page in iter_archived_pages(
        args.archive_root,
        args.policy_version,
        args.date,
        verify_file_sha256=args.deep_file_checksum,
    ):
        pages += 1
        transactions += len(page.transactions)
    print(
        json.dumps({"status": "verified", "pages": pages, "transactions": transactions})
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
