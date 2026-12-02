#!/usr/bin/env python3
"""Measure signature-first every-N transaction retrieval on one exact window.

This is a paid comparison utility, not a production decoder. It inventories all
matching signatures, fetches every Nth transaction with ``getTransaction``,
verifies every selected record, and writes only a compact manifest. Raw records
already exist in the full-decoding ground truth and are not duplicated here.
"""

from __future__ import annotations

import argparse
import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backfill_daily import RpcClient
from probe_pump_migrations_helius import get_api_key


UTC = timezone.utc
MAX_WORKERS = 128


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mint", required=True)
    parser.add_argument("--pool", required=True)
    parser.add_argument("--start-epoch", required=True, type=int)
    parser.add_argument("--end-epoch-exclusive", required=True, type=int)
    parser.add_argument("--every", type=int, default=3)
    parser.add_argument("--workers", type=int, default=64)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--retries", type=int, default=5)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def signature_from_row(row: Any) -> str:
    if isinstance(row, str):
        return row
    if isinstance(row, dict):
        value = row.get("signature")
        if value:
            return str(value)
    raise RuntimeError(f"signature response contains unsupported row: {type(row).__name__}")


def main() -> int:
    args = parse_args()
    if args.every < 2:
        raise SystemExit("--every must be at least 2")
    if not 1 <= args.workers <= MAX_WORKERS:
        raise SystemExit(f"--workers must be between 1 and {MAX_WORKERS}")
    if args.start_epoch >= args.end_epoch_exclusive:
        raise SystemExit("invalid half-open time window")
    if not args.execute:
        print(json.dumps({
            "execute": False,
            "method": f"signature_inventory_plus_every_{args.every}_getTransaction",
            "mint": args.mint,
            "pool": args.pool,
            "start_epoch": args.start_epoch,
            "end_epoch_exclusive": args.end_epoch_exclusive,
            "rpc_calls_made": 0,
        }, sort_keys=True))
        return 0

    api_key = get_api_key()
    if not api_key:
        raise SystemExit("Helius API key/URL is required")
    inventory_rpc = RpcClient(api_key, args.timeout, args.retries)
    signatures: list[str] = []
    token: str | None = None
    inventory_requests = 0
    seen_tokens: set[str] = set()
    while True:
        options: dict[str, Any] = {
            "transactionDetails": "signatures",
            "sortOrder": "asc",
            "limit": 1000,
            "commitment": "finalized",
            "filters": {
                "blockTime": {"gte": args.start_epoch, "lt": args.end_epoch_exclusive},
                "status": "succeeded",
                "tokenTransfer": {"mint": args.mint},
            },
        }
        if token:
            options["paginationToken"] = token
        result = inventory_rpc.call("getTransactionsForAddress", [args.pool, options]) or {}
        inventory_requests += 1
        if not isinstance(result, dict):
            raise RuntimeError("signature inventory response is not an object")
        rows = result.get("data") or []
        page = [signature_from_row(row) for row in rows]
        if len(page) != len(set(page)):
            raise RuntimeError("duplicate signature inside inventory page")
        signatures.extend(page)
        next_token = result.get("paginationToken")
        if next_token and next_token in seen_tokens:
            raise RuntimeError("signature inventory pagination token loop")
        if not next_token:
            break
        seen_tokens.add(str(next_token))
        token = str(next_token)
    if len(signatures) != len(set(signatures)):
        raise RuntimeError("duplicate signature across inventory pages")

    selected_indices = list(range(0, len(signatures), args.every))
    if signatures and selected_indices[-1] != len(signatures) - 1:
        selected_indices.append(len(signatures) - 1)
    selected = [signatures[index] for index in selected_indices]
    thread_state = threading.local()

    def fetch(signature: str) -> tuple[str, int, int]:
        rpc = getattr(thread_state, "rpc", None)
        if rpc is None:
            rpc = RpcClient(api_key, args.timeout, args.retries)
            thread_state.rpc = rpc
        transaction = rpc.call("getTransaction", [signature, {
            "encoding": "jsonParsed",
            "commitment": "finalized",
            "maxSupportedTransactionVersion": 0,
        }])
        if not isinstance(transaction, dict):
            raise RuntimeError(f"getTransaction returned no record for {signature}")
        block_time = transaction.get("blockTime")
        slot = transaction.get("slot")
        if block_time is None or slot is None:
            raise RuntimeError(f"getTransaction missing time/slot for {signature}")
        if not args.start_epoch <= int(block_time) < args.end_epoch_exclusive:
            raise RuntimeError(f"sampled transaction outside requested window: {signature}")
        returned = transaction.get("transaction", {}).get("signatures") or []
        if returned and str(returned[0]) != signature:
            raise RuntimeError(f"getTransaction signature mismatch for {signature}")
        return signature, int(block_time), int(slot)

    verified: dict[str, tuple[int, int]] = {}
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(fetch, signature): signature for signature in selected}
        for future in as_completed(futures):
            signature, block_time, slot = future.result()
            verified[signature] = (block_time, slot)
    if len(verified) != len(selected):
        raise RuntimeError("not every selected transaction was verified")

    manifest = {
        "method": f"signature_inventory_plus_every_{args.every}_getTransaction",
        "mint": args.mint,
        "pool": args.pool,
        "start_epoch": args.start_epoch,
        "end_epoch_exclusive": args.end_epoch_exclusive,
        "inventory_transactions": len(signatures),
        "inventory_requests": inventory_requests,
        "sampled_transactions": len(selected),
        "get_transaction_requests": len(selected),
        "total_rpc_requests": inventory_requests + len(selected),
        "sample_fraction": (len(selected) / len(signatures)) if signatures else 0.0,
        "selected_signatures": selected,
        "completed_at_utc": datetime.now(UTC).isoformat(),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps({key: value for key, value in manifest.items() if key != "selected_signatures"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
