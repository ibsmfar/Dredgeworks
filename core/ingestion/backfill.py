"""Day windows and rate-budgeted RPC requests for historical acquisition."""

from __future__ import annotations

import gzip
import http.client
import json
import os
import ssl
import threading
import time
import urllib.parse
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

UTC = timezone.utc


@dataclass(frozen=True)
class DayWindow:
    local_date: date
    timezone_name: str
    start_epoch: int
    end_epoch_exclusive: int

    @property
    def start_utc(self) -> str:
        return datetime.fromtimestamp(self.start_epoch, UTC).isoformat()

    @property
    def end_utc_exclusive(self) -> str:
        return datetime.fromtimestamp(self.end_epoch_exclusive, UTC).isoformat()


def descending_dates(start_date: date, days: int) -> list[date]:
    if days < 1:
        raise ValueError("days must be positive")
    return [start_date - timedelta(days=offset) for offset in range(days)]


def day_window(local_date: date, timezone_name: str) -> DayWindow:
    tz = ZoneInfo(timezone_name)
    start = datetime.combine(local_date, datetime_time.min, tzinfo=tz)
    end = datetime.combine(local_date + timedelta(days=1), datetime_time.min, tzinfo=tz)
    return DayWindow(
        local_date=local_date,
        timezone_name=timezone_name,
        start_epoch=int(start.timestamp()),
        end_epoch_exclusive=int(end.timestamp()),
    )


def default_start_date(timezone_name: str) -> date:
    return datetime.now(ZoneInfo(timezone_name)).date() - timedelta(days=1)


class RpcClient:
    def __init__(
        self,
        api_key: str,
        timeout: float,
        retries: int,
        before_request: Callable[[], None] | None = None,
    ) -> None:
        self.host = "mainnet.helius-rpc.com"
        self.path = f"/?api-key={urllib.parse.quote(api_key)}"
        self.timeout = timeout
        self.retries = retries
        self._ids = 0
        self._lock = threading.Lock()
        self._connections = threading.local()
        self._ssl_context = self._create_ssl_context()
        self._before_request = before_request

    @staticmethod
    def _create_ssl_context() -> ssl.SSLContext:
        candidates = [
            os.environ.get("SSL_CERT_FILE"),
            ssl.get_default_verify_paths().cafile,
            "/etc/ssl/cert.pem",
            "/opt/homebrew/etc/openssl@3/cert.pem",
        ]
        for candidate in candidates:
            if candidate and Path(candidate).is_file():
                return ssl.create_default_context(cafile=candidate)
        return ssl.create_default_context()

    def _connection(self) -> http.client.HTTPSConnection:
        connection = getattr(self._connections, "connection", None)
        if connection is None:
            connection = http.client.HTTPSConnection(
                self.host,
                timeout=self.timeout,
                context=self._ssl_context,
            )
            self._connections.connection = connection
        return connection

    def _drop_connection(self) -> None:
        connection = getattr(self._connections, "connection", None)
        if connection is not None:
            try:
                connection.close()
            finally:
                self._connections.connection = None

    def call(self, method: str, params: list[Any]) -> Any:
        with self._lock:
            self._ids += 1
            request_id = self._ids
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": f"ml-backfill-{request_id}",
                "method": method,
                "params": params,
            }
        ).encode()
        for attempt in range(self.retries + 1):
            try:
                if self._before_request is not None:
                    self._before_request()
                connection = self._connection()
                connection.request(
                    "POST",
                    self.path,
                    body=payload,
                    # The same machine also consumes the causal live stream.
                    # Uncompressed full-transaction JSON can saturate its link
                    # and turn live arrivals into a delayed backlog.
                    headers={
                        "Content-Type": "application/json",
                        "Accept-Encoding": "gzip",
                    },
                )
                response = connection.getresponse()
                status = response.status
                raw_body = response.read()
                encoding = (
                    (response.getheader("Content-Encoding") or "identity")
                    .strip()
                    .lower()
                )
                if encoding == "gzip":
                    raw_body = gzip.decompress(raw_body)
                elif encoding != "identity":
                    raise RuntimeError(f"unsupported RPC content encoding: {encoding}")
            except (OSError, EOFError, TimeoutError, http.client.HTTPException) as exc:
                self._drop_connection()
                if attempt >= self.retries:
                    raise RuntimeError(f"RPC transport failure: {exc}") from exc
                time.sleep(min(2**attempt, 16))
                continue

            if status == 200:
                try:
                    body = json.loads(raw_body)
                except json.JSONDecodeError:
                    self._drop_connection()
                    if attempt >= self.retries:
                        raise RuntimeError("RPC returned malformed JSON")
                    time.sleep(min(2**attempt, 16))
                    continue
                if body.get("error"):
                    error = body["error"]
                    error_text = json.dumps(error, sort_keys=True)
                    retryable_rpc = any(
                        marker in error_text.lower()
                        for marker in (
                            "429",
                            "rate limit",
                            "timeout",
                            "temporarily unavailable",
                        )
                    )
                    if not retryable_rpc or attempt >= self.retries:
                        raise RuntimeError(f"RPC error: {error}")
                    time.sleep(min(2**attempt, 16))
                    continue
                return body.get("result")
            detail = raw_body.decode(errors="replace").strip()
            retryable = status == 429 or status >= 500
            if not retryable or attempt >= self.retries:
                raise RuntimeError(f"RPC HTTP {status}: {detail}".rstrip())
            self._drop_connection()
            time.sleep(min(2**attempt, 16))
        raise RuntimeError("RPC retry loop exhausted")


def aggregate_signature_page(
    rows: Iterable[dict[str, Any]],
    migrated_epoch: int,
    bucket_seconds: int,
    scan_upper_epoch: int | None = None,
) -> tuple[dict[int, dict[str, int | None]], int, int | None, int | None]:
    buckets: dict[int, dict[str, int | None]] = defaultdict(
        lambda: {
            "total": 0,
            "success": 0,
            "failed": 0,
            "min_slot": None,
            "max_slot": None,
        }
    )
    included = 0
    oldest: int | None = None
    newest: int | None = None
    for row in rows:
        block_time = row.get("blockTime")
        if (
            block_time is None
            or block_time < migrated_epoch
            or (scan_upper_epoch is not None and block_time > scan_upper_epoch)
        ):
            continue
        block_time = int(block_time)
        slot = int(row["slot"])
        bucket_start = block_time - (block_time % bucket_seconds)
        bucket = buckets[bucket_start]
        bucket["total"] = int(bucket["total"] or 0) + 1
        if row.get("err") is None:
            bucket["success"] = int(bucket["success"] or 0) + 1
        else:
            bucket["failed"] = int(bucket["failed"] or 0) + 1
        bucket["min_slot"] = (
            slot if bucket["min_slot"] is None else min(int(bucket["min_slot"]), slot)
        )
        bucket["max_slot"] = (
            slot if bucket["max_slot"] is None else max(int(bucket["max_slot"]), slot)
        )
        included += 1
        oldest = block_time if oldest is None else min(oldest, block_time)
        newest = block_time if newest is None else max(newest, block_time)
    return dict(buckets), included, oldest, newest
