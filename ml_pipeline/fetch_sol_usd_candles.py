#!/usr/bin/env python3
"""Fetch and validate reproducible one-minute SOL-USD reference candles."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import ssl
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


API = "https://api.exchange.coinbase.com/products/SOL-USD/candles"
GRANULARITY = 60
MAX_CANDLES = 300
MAX_FORWARD_FILL_CANDLES = 5


def parse_time(value: str) -> int:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("timestamps must include a timezone")
    return int(parsed.timestamp())


def iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")


def request_json(url: str, attempts: int = 5) -> object:
    error: Exception | None = None
    macos_ca = Path("/etc/ssl/cert.pem")
    tls = ssl.create_default_context(cafile=str(macos_ca) if macos_ca.exists() else None)
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "kill-trenches-ml/1"})
            with urllib.request.urlopen(request, timeout=30, context=tls) as response:
                if response.status != 200:
                    raise RuntimeError(f"HTTP {response.status}")
                return json.loads(response.read())
        except Exception as exc:  # retries are bounded and surfaced on exhaustion
            error = exc
            if attempt + 1 < attempts:
                time.sleep(min(8, 2 ** attempt))
    raise RuntimeError(f"reference-price request failed after {attempts} attempts: {error}")


def complete_candles(
    candles: dict[int, float], start: int, end: int
) -> list[dict[str, float | int | bool]]:
    """Complete short provider gaps using only the last known causal close."""
    expected = list(range(start, end, GRANULARITY))
    completed: list[dict[str, float | int | bool]] = []
    last_close: float | None = None
    gap_run = 0
    unresolved: list[int] = []
    for epoch in expected:
        close = candles.get(epoch)
        forward_filled = False
        if close is None:
            gap_run += 1
            if last_close is None or gap_run > MAX_FORWARD_FILL_CANDLES:
                unresolved.append(epoch)
                continue
            close = last_close
            forward_filled = True
        else:
            gap_run = 0
            last_close = close
        completed.append({
            "start_epoch": epoch,
            "close_usd": close,
            "forward_filled": forward_filled,
        })
    if unresolved:
        raise RuntimeError(
            f"missing {len(unresolved)} SOL-USD candles beyond causal fill policy; "
            f"first={unresolved[:5]}"
        )
    return completed


def fetch(start: int, end: int) -> list[dict[str, float | int | bool]]:
    candles: dict[int, float] = {}
    cursor = start
    while cursor < end:
        chunk_end = min(end, cursor + MAX_CANDLES * GRANULARITY)
        query = urllib.parse.urlencode({
            "granularity": GRANULARITY,
            "start": iso(cursor),
            "end": iso(chunk_end),
        })
        payload = request_json(f"{API}?{query}")
        if not isinstance(payload, list):
            raise RuntimeError(f"unexpected Coinbase response: {payload!r}")
        for row in payload:
            if not isinstance(row, list) or len(row) < 5:
                raise RuntimeError(f"malformed candle: {row!r}")
            epoch = int(row[0])
            close = float(row[4])
            if cursor <= epoch < chunk_end and close > 0:
                prior = candles.setdefault(epoch, close)
                if abs(prior - close) > 1e-12:
                    raise RuntimeError(f"conflicting duplicate candle at {epoch}")
        cursor = chunk_end
    return complete_candles(candles, start, end)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(handle, "w") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, type=parse_time)
    parser.add_argument("--end", required=True, type=parse_time)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    start = args.start - args.start % GRANULARITY
    end = args.end - args.end % GRANULARITY
    if end <= start:
        raise SystemExit("--end must be after --start")
    if args.output.exists() and not args.replace:
        raise RuntimeError(f"output exists: {args.output}; use --replace")
    candles = fetch(start, end)
    payload = {
        "schema_version": "causal_reference_candles_v1",
        "source": "coinbase_exchange_public_candles",
        "product": "SOL-USD",
        "granularity_seconds": GRANULARITY,
        "causal_semantics": (
            "candle close for start_epoch becomes usable only at "
            "start_epoch + granularity_seconds"
        ),
        "gap_policy": (
            "provider gaps up to five consecutive minutes are forward-filled "
            "from the last completed close; leading or longer gaps fail closed"
        ),
        "start_epoch": start,
        "end_epoch_exclusive": end,
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "candles": candles,
    }
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode()
    atomic_write(args.output, encoded.decode())
    print(json.dumps({
        "status": "complete",
        "output": str(args.output),
        "candles": len(candles),
        "forward_filled_candles": sum(
            bool(row.get("forward_filled")) for row in candles
        ),
        "sha256": hashlib.sha256(encoded).hexdigest(),
        "start": iso(start),
        "end": iso(end),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
