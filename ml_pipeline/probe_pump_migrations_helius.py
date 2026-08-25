#!/usr/bin/env python3
"""
Tiny Helius probe for recent Pump.fun migration events.

Default behavior is dry-run only. It does not touch Helius unless --execute is
passed. The reliable mode fetches recent full transactions for the Pump.fun
program and locally decodes CompletePumpAmmMigrationEvent from Anchor
`Program data:` logs.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import ssl
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


PUMP_FUN_PROGRAM_ID = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMP_MIGRATION_ACCOUNT = "39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg"
MIGRATION_EVENT_DISCRIMINATOR = bytes([189, 233, 93, 185, 92, 148, 234, 148])
MIGRATE_INSTRUCTION_DISCRIMINATOR = bytes([155, 234, 231, 146, 236, 158, 162, 30])
MIGRATE_V2_INSTRUCTION_DISCRIMINATOR = bytes([187, 203, 18, 31, 206, 237, 254, 41])
BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


@dataclass
class MigrationEvent:
    signature: str
    slot: int | None
    block_time: int | None
    log_index: int | None
    timestamp: int
    user: str
    mint: str
    bonding_curve: str
    pool: str
    quote_mint: str
    mint_amount: int
    sol_amount: int
    pool_migration_fee: int
    source: str = "event_log"


def b58encode(raw: bytes) -> str:
    n = int.from_bytes(raw, "big")
    out = ""
    while n:
        n, rem = divmod(n, 58)
        out = BASE58_ALPHABET[rem] + out
    pad = 0
    for byte in raw:
        if byte == 0:
            pad += 1
        else:
            break
    return "1" * pad + (out or "")


def b58decode(value: str) -> bytes:
    n = 0
    for char in value:
        n = n * 58 + BASE58_ALPHABET.index(char)
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\x00" * (len(value) - len(value.lstrip("1"))) + raw


def get_api_key() -> str | None:
    direct = os.environ.get("HELIUS_API_KEY")
    if direct:
        return direct
    for env_name in ("HELIUS_RPC_URL", "SOLANA_RPC_URL", "SOLANA_WSS_URL"):
        value = os.environ.get(env_name)
        if not value:
            continue
        parsed = urllib.parse.urlparse(value.replace("wss://", "https://", 1).replace("ws://", "http://", 1))
        params = urllib.parse.parse_qs(parsed.query)
        keys = params.get("api-key") or params.get("api_key")
        if keys and keys[0]:
            return keys[0]
    return None


def rpc_url(api_key: str) -> str:
    return f"https://mainnet.helius-rpc.com/?api-key={urllib.parse.quote(api_key)}"


def post_json(
    url: str,
    payload: dict[str, Any],
    timeout: float,
    *,
    insecure_ssl: bool = False,
) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        context = ssl._create_unverified_context() if insecure_ssl else None
        with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    data = json.loads(body)
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(f"RPC error: {data['error']}")
    return data


def parse_pubkey(buf: bytes, offset: int) -> tuple[str, int]:
    return b58encode(buf[offset : offset + 32]), offset + 32


def parse_u64(buf: bytes, offset: int) -> tuple[int, int]:
    return struct.unpack_from("<Q", buf, offset)[0], offset + 8


def parse_i64(buf: bytes, offset: int) -> tuple[int, int]:
    return struct.unpack_from("<q", buf, offset)[0], offset + 8


def decode_migration_event(raw: bytes) -> dict[str, Any] | None:
    if not raw.startswith(MIGRATION_EVENT_DISCRIMINATOR):
        return None
    offset = len(MIGRATION_EVENT_DISCRIMINATOR)
    user, offset = parse_pubkey(raw, offset)
    mint, offset = parse_pubkey(raw, offset)
    mint_amount, offset = parse_u64(raw, offset)
    sol_amount, offset = parse_u64(raw, offset)
    pool_migration_fee, offset = parse_u64(raw, offset)
    bonding_curve, offset = parse_pubkey(raw, offset)
    timestamp, offset = parse_i64(raw, offset)
    pool, offset = parse_pubkey(raw, offset)
    quote_mint, offset = parse_pubkey(raw, offset)
    return {
        "timestamp": timestamp,
        "user": user,
        "mint": mint,
        "bonding_curve": bonding_curve,
        "pool": pool,
        "quote_mint": quote_mint,
        "mint_amount": mint_amount,
        "sol_amount": sol_amount,
        "pool_migration_fee": pool_migration_fee,
    }


def iter_strings(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, list):
        for item in value:
            found.extend(iter_strings(item))
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(iter_strings(item))
    return found


def decode_events_from_tx(tx: dict[str, Any]) -> list[MigrationEvent]:
    signature = (
        tx.get("signature")
        or tx.get("transaction", {}).get("signatures", [None])[0]
        or tx.get("transaction", {}).get("signatures", [None])[0]
        or ""
    )
    slot = tx.get("slot")
    block_time = tx.get("blockTime") or tx.get("block_time")
    events: list[MigrationEvent] = []

    for idx, line in enumerate(iter_strings(tx)):
        if not line.startswith("Program data: "):
            continue
        encoded = line.removeprefix("Program data: ").strip()
        # Some log formats can append tokens after the base64 payload.
        encoded = encoded.split()[0]
        try:
            raw = base64.b64decode(encoded, validate=False)
        except Exception:
            continue
        decoded = decode_migration_event(raw)
        if not decoded:
            continue
        events.append(
            MigrationEvent(
                signature=signature,
                slot=slot,
                block_time=block_time,
                log_index=idx,
                **decoded,
            )
        )
    return events


def resolved_account_keys(tx: dict[str, Any]) -> list[str]:
    message = tx.get("transaction", {}).get("message", {})
    keys = list(message.get("accountKeys") or [])
    loaded = tx.get("meta", {}).get("loadedAddresses") or {}
    keys.extend(loaded.get("writable") or [])
    keys.extend(loaded.get("readonly") or [])
    return keys


def tx_signature(tx: dict[str, Any]) -> str:
    return (
        tx.get("signature")
        or tx.get("transaction", {}).get("signatures", [None])[0]
        or ""
    )


def iter_all_instructions(tx: dict[str, Any]) -> Iterable[dict[str, Any]]:
    """Yield top-level and CPI instructions from a full JSON transaction."""
    message = tx.get("transaction", {}).get("message", {})
    yield from message.get("instructions") or []
    for group in tx.get("meta", {}).get("innerInstructions") or []:
        yield from group.get("instructions") or []


def resolve_instruction_accounts(ix: dict[str, Any], keys: list[str]) -> list[str]:
    resolved: list[str] = []
    for account in ix.get("accounts") or []:
        if isinstance(account, int):
            if account >= len(keys):
                return []
            resolved.append(keys[account])
        elif isinstance(account, str):
            resolved.append(account)
        elif isinstance(account, dict) and isinstance(account.get("pubkey"), str):
            resolved.append(account["pubkey"])
        else:
            return []
    return resolved


def instruction_program_id(ix: dict[str, Any], keys: list[str]) -> str | None:
    if isinstance(ix.get("programId"), str):
        return ix["programId"]
    program_idx = ix.get("programIdIndex")
    if isinstance(program_idx, int) and program_idx < len(keys):
        return keys[program_idx]
    return None


def decode_migrate_instructions_from_tx(tx: dict[str, Any]) -> list[MigrationEvent]:
    """Decode Pump.fun Migrate/MigrateV2 at any invocation depth.

    The migration event log is not always emitted in the Pump.fun logs we see via
    Helius history. Routers may also invoke Pump through CPI, so inspect both the
    message and meta.innerInstructions. Identify instruction versions from their
    Anchor discriminators rather than global log text.
    """
    if tx.get("meta", {}).get("err") is not None:
        return []
    keys = resolved_account_keys(tx)
    if not keys:
        return []
    events: list[MigrationEvent] = []
    seen: set[tuple[str, str]] = set()
    for ix in iter_all_instructions(tx):
        if instruction_program_id(ix, keys) != PUMP_FUN_PROGRAM_ID:
            continue
        data = ix.get("data")
        if not isinstance(data, str):
            continue
        try:
            discriminator = b58decode(data)[:8]
        except ValueError:
            continue
        accounts = resolve_instruction_accounts(ix, keys)
        if discriminator == MIGRATE_V2_INSTRUCTION_DISCRIMINATOR:
            layout = {"mint": 2, "quote": 3, "bonding": 4, "user": 7, "pool": 10}
        elif discriminator == MIGRATE_INSTRUCTION_DISCRIMINATOR:
            layout = {"mint": 2, "quote": 14, "bonding": 3, "user": 5, "pool": 9}
        else:
            continue
        try:
            mint = accounts[layout["mint"]]
            pool = accounts[layout["pool"]]
            quote_mint = accounts[layout["quote"]]
            bonding_curve = accounts[layout["bonding"]]
            user = accounts[layout["user"]]
        except IndexError:
            continue
        identity = (mint, pool)
        if identity in seen:
            continue
        seen.add(identity)
        events.append(
            MigrationEvent(
                signature=tx_signature(tx),
                slot=tx.get("slot"),
                block_time=tx.get("blockTime") or tx.get("block_time"),
                log_index=None,
                timestamp=tx.get("blockTime") or 0,
                user=user,
                mint=mint,
                bonding_curve=bonding_curve,
                pool=pool,
                quote_mint=quote_mint,
                mint_amount=0,
                sol_amount=0,
                pool_migration_fee=0,
                source="migrate_instruction",
            )
        )
    return events


def fmt_time(epoch: int | None) -> str:
    if epoch is None:
        return "-"
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def print_event(event: MigrationEvent) -> None:
    print(
        json.dumps(
            {
                "signature": event.signature,
                "slot": event.slot,
                "block_time": event.block_time,
                "block_time_utc": fmt_time(event.block_time),
                "event_timestamp": event.timestamp,
                "event_timestamp_utc": fmt_time(event.timestamp),
                "mint": event.mint,
                "pool": event.pool,
                "bonding_curve": event.bonding_curve,
                "quote_mint": event.quote_mint,
                "user": event.user,
                "mint_amount": event.mint_amount,
                "sol_amount": event.sol_amount,
                "pool_migration_fee": event.pool_migration_fee,
                "source": event.source,
            },
            sort_keys=True,
        )
    )


def dry_run(args: argparse.Namespace) -> int:
    print("dry_run: true")
    print(f"source: {args.source}")
    print(f"address: {args.address}")
    print(f"max_events: {args.max_events}")
    print(f"page_limit: {args.page_limit}")
    print(f"max_pages: {args.max_pages}")
    if args.source == "rpc-full":
        print("planned_method: getTransactionsForAddress")
        print("transactionDetails: full")
        print("sortOrder: desc")
        print("filters.status: succeeded")
        print("estimated_credit_shape: 50 credits per getTransactionsForAddress request")
        print(f"worst_case_pages_credits: {args.max_pages * 50}")
    else:
        print("planned_method: POST /v1/parsed-events/transaction-history")
        print("note: this probes whether Parsed Events exposes enough decoded migration data")
    print("pass --execute to actually query Helius")
    return 0


def fetch_rpc_full(args: argparse.Namespace, api_key: str) -> list[MigrationEvent]:
    events: list[MigrationEvent] = []
    pagination_token = None

    for page in range(args.max_pages):
        params: dict[str, Any] = {
            "transactionDetails": "full",
            "sortOrder": "desc",
            "limit": args.page_limit,
            "encoding": "json",
            "maxSupportedTransactionVersion": 0,
            "filters": {"status": "succeeded"},
        }
        if pagination_token:
            params["paginationToken"] = pagination_token

        payload = {
            "jsonrpc": "2.0",
            "id": f"pump-migration-probe-{page + 1}",
            "method": "getTransactionsForAddress",
            "params": [args.address, params],
        }
        data = post_json(rpc_url(api_key), payload, args.timeout, insecure_ssl=args.insecure_ssl)
        result = data.get("result") or {}
        txs = result.get("data") if isinstance(result, dict) else result
        if not txs:
            break
        for tx in txs:
            decoded = decode_events_from_tx(tx)
            if not decoded:
                decoded = decode_migrate_instructions_from_tx(tx)
            for event in decoded:
                events.append(event)
                if len(events) >= args.max_events:
                    return events
        pagination_token = result.get("paginationToken") if isinstance(result, dict) else None
        if not pagination_token:
            break
        if args.sleep_seconds:
            time.sleep(args.sleep_seconds)
    return events


def fetch_parsed_history_probe(args: argparse.Namespace, api_key: str) -> list[dict[str, Any]]:
    """Probe Parsed Events history for decoded Pump migration events."""
    url = f"https://mainnet.helius-rpc.com/v1/parsed-events/transaction-history?api-key={urllib.parse.quote(api_key)}"
    matches: list[dict[str, Any]] = []
    pagination_token = None
    page_limit = min(args.page_limit, 100)
    for _page in range(args.max_pages):
        payload = {
            "address": args.address,
            "limit": page_limit,
            "sortOrder": "desc",
            "commitment": "confirmed",
        }
        if pagination_token:
            payload["paginationToken"] = pagination_token
        data = post_json(url, payload, args.timeout, insecure_ssl=args.insecure_ssl)
        rows = data.get("data") or []
        if not rows:
            break
        for row in rows:
            parsed = row.get("parsed") or {}
            for ix in parsed.get("instructions") or []:
                program_id = ix.get("programId")
                ix_name = ix.get("instructionName") or ""
                ix_name_lower = ix_name.lower()
                if program_id != PUMP_FUN_PROGRAM_ID:
                    continue
                if ix_name != "CompletePumpAmmMigrationEvent" and "migration" not in ix_name_lower:
                    continue
                decoded = ix.get("decoded") or {}
                matches.append(
                    {
                        "signature": row.get("signature"),
                        "slot": parsed.get("slot"),
                        "blockTime": parsed.get("blockTime"),
                        "blockTimeUtc": fmt_time(parsed.get("blockTime")),
                        "instructionName": ix_name,
                        "programName": ix.get("programName"),
                        "decoded": decoded,
                        "summary": ix.get("summary"),
                    }
                )
                if len(matches) >= args.max_events:
                    return matches
        pagination_token = data.get("paginationToken")
        if not pagination_token:
            break
        if args.sleep_seconds:
            time.sleep(args.sleep_seconds)
    return matches


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe recent Pump.fun migration events via Helius.")
    parser.add_argument("--source", choices=("rpc-full", "parsed-events"), default="rpc-full")
    parser.add_argument("--address", default=PUMP_MIGRATION_ACCOUNT)
    parser.add_argument("--max-events", type=int, default=5)
    parser.add_argument("--page-limit", type=int, default=100)
    parser.add_argument("--max-pages", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--sleep-seconds", type=float, default=0.0)
    parser.add_argument("--insecure-ssl", action="store_true", help="Disable local TLS certificate verification for this probe only.")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()

    if not args.execute:
        return dry_run(args)

    api_key = get_api_key()
    if not api_key:
        raise SystemExit("HELIUS_API_KEY, HELIUS_RPC_URL, SOLANA_RPC_URL, or SOLANA_WSS_URL is required")

    if args.source == "rpc-full":
        events = fetch_rpc_full(args, api_key)
        for event in events:
            print_event(event)
        print(f"events_found: {len(events)}", file=sys.stderr)
    else:
        matches = fetch_parsed_history_probe(args, api_key)
        for match in matches:
            print(json.dumps(match, sort_keys=True))
        print(f"parsed_event_matches_found: {len(matches)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
