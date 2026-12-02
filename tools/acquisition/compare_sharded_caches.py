#!/usr/bin/env python3
"""Compare two HSP3 shards by logical page identity, not append order."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from sharded_spool_v3 import ShardWriter


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--left-dir", type=Path, required=True)
    parser.add_argument("--left-name", required=True)
    parser.add_argument("--right-dir", type=Path, required=True)
    parser.add_argument("--right-name", required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    with ShardWriter(args.left_dir, args.left_name, full_verify=True) as left:
        with ShardWriter(args.right_dir, args.right_name, full_verify=True) as right:
            left_keys = set(left.catalog)
            right_keys = set(right.catalog)
            if left_keys != right_keys:
                raise RuntimeError(
                    "logical page set mismatch "
                    f"missing_right={sorted(left_keys - right_keys)[:10]} "
                    f"missing_left={sorted(right_keys - left_keys)[:10]}"
                )
            transactions = 0
            for key in sorted(left_keys):
                left_location = left.catalog[key]
                right_location = right.catalog[key]
                if left_location.payload_sha256 != right_location.payload_sha256:
                    raise RuntimeError(f"transaction payload mismatch: {key}")
                if left_location.header_sha256 != right_location.header_sha256:
                    raise RuntimeError(f"logical page header mismatch: {key}")
                if left_location.transactions != right_location.transactions:
                    raise RuntimeError(f"transaction count mismatch: {key}")
                transactions += left_location.transactions
            print(
                json.dumps(
                    {
                        "status": "identical",
                        "logical_pages": len(left_keys),
                        "transactions": transactions,
                        "note": "physical shard byte order may differ",
                    },
                    sort_keys=True,
                )
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
