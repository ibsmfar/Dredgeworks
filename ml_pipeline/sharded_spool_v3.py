#!/usr/bin/env python3
"""Prototype crash-safe append-only archive for high-throughput Helius pages.

This is deliberately isolated from the active v1 fetch job.  It replaces two
small files per page with sequential records in larger shard files.  A single
writer owns each shard; producers may compress concurrently and submit through
a bounded queue.  Logical page keys are deterministic, so replayed pages are
idempotent and conflicting duplicates fail closed.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import queue
import struct
import threading
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import zstandard as zstd
from spool_checkpoint_v2 import canonical_json, durable_atomic_write

MAGIC = b"HSP3"
PREFIX = struct.Struct(">4sIQ")  # magic, header bytes, payload bytes
DIGEST_BYTES = 32
FORMAT_VERSION = "helius-sharded-page-v3"
RESUME_INDEX_VERSION = "helius-sharded-resume-index-v1"
FULL_PAGE_VERSION = "helius-full-page-v1"
SWAP_DECODER_PAGE_VERSION = "helius-swap-decoder-page-v1"
SUPPORTED_PAGE_VERSIONS = {FULL_PAGE_VERSION, SWAP_DECODER_PAGE_VERSION}


@dataclass(frozen=True)
class RecordLocation:
    key: str
    offset: int
    record_bytes: int
    payload_sha256: str
    header_sha256: str
    transactions: int


@dataclass(frozen=True)
class CompressedPage:
    key: str
    header: dict[str, Any]
    payload: bytes


def page_key(window_id: int, ordinal: int) -> str:
    return f"{window_id}:{ordinal}"


def encode_transactions(transactions: Sequence[Mapping[str, Any]]) -> bytes:
    projected = [
        row.get("archiveProjection") == "swap-decoder-input-v1"
        for row in transactions
    ]
    if any(projected) and not all(projected):
        raise ValueError("cannot mix full and projected transactions in one page")
    payload_version = SWAP_DECODER_PAGE_VERSION if projected else FULL_PAGE_VERSION
    raw = json.dumps(
        {"version": payload_version, "transactions": transactions},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return zstd.ZstdCompressor(level=6).compress(raw)


def build_page(
    *,
    window_id: int,
    ordinal: int,
    request_token: str | None,
    response_token: str | None,
    transactions: Sequence[Mapping[str, Any]],
    rpc_credits: int = 0,
) -> CompressedPage:
    payload = encode_transactions(transactions)
    digest = hashlib.sha256(payload).hexdigest()
    header = {
        "version": FORMAT_VERSION,
        "key": page_key(window_id, ordinal),
        "window_id": window_id,
        "page_ordinal": ordinal,
        "request_token": request_token,
        "response_token": response_token,
        "transactions": len(transactions),
        "first_block_time": min(
            (int(row["blockTime"]) for row in transactions), default=None
        ),
        "last_block_time": max(
            (int(row["blockTime"]) for row in transactions), default=None
        ),
        "rpc_credits": rpc_credits,
        "payload_sha256": digest,
        "compression": "zstd-json-v1",
    }
    return CompressedPage(header["key"], header, payload)


def record_bytes(page: CompressedPage) -> bytes:
    header = canonical_json(page.header)
    body = PREFIX.pack(MAGIC, len(header), len(page.payload)) + header + page.payload
    return body + hashlib.sha256(body).digest()


def decode_record(handle, offset: int) -> tuple[dict[str, Any], bytes, int]:
    handle.seek(offset)
    prefix = handle.read(PREFIX.size)
    if not prefix:
        raise EOFError
    if len(prefix) != PREFIX.size:
        raise RuntimeError("truncated shard prefix")
    magic, header_size, payload_size = PREFIX.unpack(prefix)
    if magic != MAGIC:
        raise RuntimeError("invalid shard record magic")
    if header_size > 1_000_000 or payload_size > 512 * 1024**2:
        raise RuntimeError("implausible shard record length")
    header_raw = handle.read(header_size)
    payload = handle.read(payload_size)
    footer = handle.read(DIGEST_BYTES)
    if (
        len(header_raw) != header_size
        or len(payload) != payload_size
        or len(footer) != DIGEST_BYTES
    ):
        raise RuntimeError("truncated shard record")
    body = prefix + header_raw + payload
    if hashlib.sha256(body).digest() != footer:
        raise RuntimeError("shard record checksum mismatch")
    header = json.loads(header_raw)
    if hashlib.sha256(payload).hexdigest() != header["payload_sha256"]:
        raise RuntimeError("shard payload checksum mismatch")
    return header, payload, len(body) + DIGEST_BYTES


class ShardWriter:
    """One sequential durable writer with deterministic logical deduplication."""

    def __init__(
        self, directory: Path, shard_name: str, *, full_verify: bool = False
    ) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / f"{shard_name}.hsp3"
        self.checkpoint_path = directory / f"{shard_name}.checkpoint.json"
        self.resume_index_path = directory / f"{shard_name}.resume-index.json.zst"
        self.clean_resume_path = directory / f"{shard_name}.clean-resume.json"
        self.lock_path = directory / f"{shard_name}.writer.lock"
        self._lock_handle = self.lock_path.open("a+b")
        try:
            fcntl.flock(self._lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self._lock_handle.close()
            raise RuntimeError(
                f"shard already has an active writer: {self.path}"
            ) from exc
        self.lock = threading.Lock()
        self.closed = False
        self.catalog: dict[str, RecordLocation] = {}
        self.headers: dict[str, dict[str, Any]] = {}
        self.headers_by_window: dict[int, list[dict[str, Any]]] = {}
        try:
            self._recover(full_verify=full_verify)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self.closed:
            return
        fcntl.flock(self._lock_handle.fileno(), fcntl.LOCK_UN)
        self._lock_handle.close()
        self.closed = True

    def __enter__(self) -> ShardWriter:
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        self.close()

    def _recover(self, *, full_verify: bool = False) -> None:
        self.path.touch(exist_ok=True)
        committed_bytes = 0
        if self.checkpoint_path.exists():
            checkpoint = json.loads(self.checkpoint_path.read_text())
            if checkpoint.get("version") != FORMAT_VERSION:
                raise RuntimeError("unsupported shard checkpoint version")
            if checkpoint.get("shard") != self.path.name:
                raise RuntimeError("shard checkpoint names another file")
            committed_bytes = int(checkpoint.get("committed_bytes") or 0)
        actual = self.path.stat().st_size
        if committed_bytes > actual:
            raise RuntimeError("committed shard is shorter than its checkpoint")
        if not full_verify and self._load_clean_resume(actual, committed_bytes):
            return
        good_end = 0
        with self.path.open("rb") as handle:
            while True:
                try:
                    header, _payload, size = decode_record(handle, good_end)
                except EOFError:
                    break
                except RuntimeError:
                    if good_end < committed_bytes:
                        raise RuntimeError("corruption inside committed shard")
                    # Bytes after the durable checkpoint are an uncertain tail
                    # and may be discarded if they do not form a valid record.
                    break
                key = str(header["key"])
                location = RecordLocation(
                    key=key,
                    offset=good_end,
                    record_bytes=size,
                    payload_sha256=str(header["payload_sha256"]),
                    header_sha256=hashlib.sha256(canonical_json(header)).hexdigest(),
                    transactions=int(header["transactions"]),
                )
                previous = self.catalog.get(key)
                if previous and (
                    previous.payload_sha256 != location.payload_sha256
                    or previous.header_sha256 != location.header_sha256
                ):
                    raise RuntimeError(f"conflicting duplicate page in shard: {key}")
                self.catalog[key] = previous or location
                if key not in self.headers:
                    self.headers[key] = header
                    self.headers_by_window.setdefault(
                        int(header["window_id"]), []
                    ).append(header)
                good_end += size
        if good_end < committed_bytes:
            raise RuntimeError("committed shard ended before checkpoint boundary")
        if good_end != actual:
            with self.path.open("r+b") as handle:
                handle.truncate(good_end)
                handle.flush()
                os.fsync(handle.fileno())
        self._commit_checkpoint(good_end)

    def _load_clean_resume(self, actual: int, committed_bytes: int) -> bool:
        """Load a checksummed catalog after a clean drain and verify its tail.

        Any inconsistency falls back to the exhaustive record scan. Final day
        archival always requests ``full_verify=True`` before copying bytes off
        APFS, so this optimization cannot bypass final integrity validation.
        """
        if not self.clean_resume_path.exists() or not self.resume_index_path.exists():
            return False
        try:
            marker = json.loads(self.clean_resume_path.read_text())
            if marker.get("version") != RESUME_INDEX_VERSION:
                return False
            if marker.get("shard") != self.path.name:
                return False
            if int(marker.get("shard_bytes", -1)) != actual:
                return False
            if int(marker.get("shard_bytes", -1)) != committed_bytes:
                return False
            compressed = self.resume_index_path.read_bytes()
            if hashlib.sha256(compressed).hexdigest() != marker.get("index_sha256"):
                return False
            payload = json.loads(zstd.ZstdDecompressor().decompress(compressed))
            if payload.get("version") != RESUME_INDEX_VERSION:
                return False
            if payload.get("shard") != self.path.name:
                return False
            entries = payload.get("entries")
            if not isinstance(entries, list):
                return False
            catalog: dict[str, RecordLocation] = {}
            headers: dict[str, dict[str, Any]] = {}
            headers_by_window: dict[int, list[dict[str, Any]]] = {}
            for row in entries:
                header = row["header"]
                location = RecordLocation(**row["location"])
                if location.key != str(header["key"]):
                    return False
                if location.offset < 0 or location.record_bytes <= 0:
                    return False
                if location.offset + location.record_bytes > actual:
                    return False
                if location.key in catalog:
                    return False
                catalog[location.key] = location
                headers[location.key] = header
                headers_by_window.setdefault(int(header["window_id"]), []).append(
                    header
                )
            if len(catalog) != int(marker.get("records", -1)):
                return False
            if catalog:
                tail = max(catalog.values(), key=lambda item: item.offset)
                with self.path.open("rb") as handle:
                    header, _payload, size = decode_record(handle, tail.offset)
                if size != tail.record_bytes or str(header["key"]) != tail.key:
                    return False
                if tail.offset + size != actual:
                    return False
                if (
                    hashlib.sha256(canonical_json(header)).hexdigest()
                    != tail.header_sha256
                ):
                    return False
            elif actual != 0:
                return False
            self.catalog = catalog
            self.headers = headers
            self.headers_by_window = headers_by_window
            return True
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, zstd.ZstdError):
            self.catalog.clear()
            self.headers.clear()
            self.headers_by_window.clear()
            return False

    def write_clean_resume_snapshot(self) -> None:
        """Commit a compact catalog only after all page writes have drained."""
        if self.closed:
            raise RuntimeError("shard writer is closed")
        with self.lock:
            entries = [
                {
                    "location": {
                        "key": location.key,
                        "offset": location.offset,
                        "record_bytes": location.record_bytes,
                        "payload_sha256": location.payload_sha256,
                        "header_sha256": location.header_sha256,
                        "transactions": location.transactions,
                    },
                    "header": self.headers[key],
                }
                for key, location in sorted(
                    self.catalog.items(), key=lambda item: item[1].offset
                )
            ]
            raw = canonical_json(
                {
                    "version": RESUME_INDEX_VERSION,
                    "shard": self.path.name,
                    "entries": entries,
                }
            )
            compressed = zstd.ZstdCompressor(level=6).compress(raw)
            durable_atomic_write(self.resume_index_path, compressed)
            durable_atomic_write(
                self.clean_resume_path,
                canonical_json(
                    {
                        "version": RESUME_INDEX_VERSION,
                        "shard": self.path.name,
                        "shard_bytes": self.path.stat().st_size,
                        "records": len(entries),
                        "index_sha256": hashlib.sha256(compressed).hexdigest(),
                    }
                ),
            )

    def _commit_checkpoint(self, end_offset: int) -> None:
        durable_atomic_write(
            self.checkpoint_path,
            canonical_json(
                {
                    "version": FORMAT_VERSION,
                    "shard": self.path.name,
                    "committed_bytes": end_offset,
                    "records": len(self.catalog),
                }
            ),
        )

    def append(self, page: CompressedPage) -> RecordLocation:
        return self.append_batch([page])[0]

    def append_batch(self, pages: Sequence[CompressedPage]) -> list[RecordLocation]:
        """Durably append a group with one shard fsync and one checkpoint.

        The checkpoint is advanced only after every record in the group has
        reached the filesystem.  A crash before that point leaves, at worst,
        a checksummed uncertain tail which recovery validates or truncates.
        """
        if self.closed:
            raise RuntimeError("shard writer is closed")
        with self.lock:
            results: list[RecordLocation | None] = [None] * len(pages)
            pending: list[tuple[int, CompressedPage, str, str, bytes]] = []
            seen: dict[str, tuple[str, str]] = {}
            first_index: dict[str, int] = {}
            aliases: dict[int, int] = {}
            for index, page in enumerate(pages):
                digest = str(page.header["payload_sha256"])
                header_digest = hashlib.sha256(canonical_json(page.header)).hexdigest()
                previous_in_batch = seen.get(page.key)
                if previous_in_batch and previous_in_batch != (digest, header_digest):
                    raise RuntimeError(f"conflicting duplicate page: {page.key}")
                if previous_in_batch:
                    aliases[index] = first_index[page.key]
                    continue
                seen[page.key] = (digest, header_digest)
                first_index[page.key] = index
                existing = self.catalog.get(page.key)
                if existing:
                    if (
                        existing.payload_sha256 != digest
                        or existing.header_sha256 != header_digest
                    ):
                        raise RuntimeError(f"conflicting duplicate page: {page.key}")
                    results[index] = existing
                    continue
                pending.append((index, page, digest, header_digest, record_bytes(page)))

            if not pending:
                for alias, original in aliases.items():
                    results[alias] = results[original]
                return [row for row in results if row is not None]

            with self.path.open("ab") as handle:
                end_offset = handle.tell()
                for index, page, digest, header_digest, encoded in pending:
                    location = RecordLocation(
                        key=page.key,
                        offset=end_offset,
                        record_bytes=len(encoded),
                        payload_sha256=digest,
                        header_sha256=header_digest,
                        transactions=int(page.header["transactions"]),
                    )
                    handle.write(encoded)
                    results[index] = location
                    end_offset += len(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            for index, page, _digest, _header_digest, _encoded in pending:
                location = results[index]
                assert location is not None
                self.catalog[page.key] = location
                self.headers[page.key] = dict(page.header)
                self.headers_by_window.setdefault(
                    int(page.header["window_id"]), []
                ).append(self.headers[page.key])
            for alias, original in aliases.items():
                results[alias] = results[original]
            self._commit_checkpoint(end_offset)
            return [row for row in results if row is not None]

    def window_headers(self, window_id: int) -> list[dict[str, Any]]:
        with self.lock:
            rows = [dict(value) for value in self.headers_by_window.get(window_id, [])]
        rows.sort(key=lambda row: int(row["page_ordinal"]))
        return rows

    def read_transactions(self, key: str) -> list[dict[str, Any]]:
        with self.lock:
            location = self.catalog.get(key)
        if location is None:
            raise KeyError(key)
        with self.path.open("rb") as handle:
            header, payload, size = decode_record(handle, location.offset)
        if size != location.record_bytes or str(header["key"]) != key:
            raise RuntimeError(f"shard catalog mismatch: {key}")
        decoded = json.loads(zstd.ZstdDecompressor().decompress(payload))
        if decoded.get("version") not in SUPPORTED_PAGE_VERSIONS:
            raise RuntimeError(f"unsupported sharded payload: {key}")
        transactions = decoded.get("transactions")
        if (
            not isinstance(transactions, list)
            or len(transactions) != location.transactions
        ):
            raise RuntimeError(f"shard transaction count mismatch: {key}")
        return transactions


@dataclass
class _WriteRequest:
    page: CompressedPage
    future: Future[RecordLocation]


class BoundedShardPipeline:
    """Concurrent compression feeding one ordered writer through backpressure."""

    def __init__(
        self,
        directory: Path,
        shard_name: str,
        *,
        compression_workers: int = 4,
        queue_pages: int = 32,
        commit_pages: int = 16,
        commit_interval_seconds: float = 0.5,
    ) -> None:
        if commit_pages < 1:
            raise ValueError("commit_pages must be positive")
        if commit_interval_seconds <= 0:
            raise ValueError("commit_interval_seconds must be positive")
        self.writer = ShardWriter(directory, shard_name)
        self.compressors = ThreadPoolExecutor(max_workers=compression_workers)
        self.requests: queue.Queue[_WriteRequest | None] = queue.Queue(
            maxsize=queue_pages
        )
        self.commit_pages = commit_pages
        self.commit_interval_seconds = commit_interval_seconds
        self.thread = threading.Thread(
            target=self._write_loop, name=f"writer-{shard_name}"
        )
        self.thread.start()
        self.closed = False

    def _write_loop(self) -> None:
        stopping = False
        while True:
            request = self.requests.get()
            if request is None:
                self.requests.task_done()
                return
            batch = [request]
            deadline = time.monotonic() + self.commit_interval_seconds
            while len(batch) < self.commit_pages:
                timeout = deadline - time.monotonic()
                if timeout <= 0:
                    break
                try:
                    candidate = self.requests.get(timeout=timeout)
                except queue.Empty:
                    break
                if candidate is None:
                    self.requests.task_done()
                    stopping = True
                    break
                batch.append(candidate)
            try:
                locations = self.writer.append_batch([item.page for item in batch])
                for item, location in zip(batch, locations, strict=True):
                    item.future.set_result(location)
            except BaseException as exc:
                for item in batch:
                    item.future.set_exception(exc)
            finally:
                for _item in batch:
                    self.requests.task_done()
            if stopping:
                return

    def submit(
        self,
        *,
        window_id: int,
        ordinal: int,
        request_token: str | None,
        response_token: str | None,
        transactions: Sequence[Mapping[str, Any]],
        rpc_credits: int = 0,
    ) -> Future[RecordLocation]:
        if self.closed:
            raise RuntimeError("pipeline is closed")
        result: Future[RecordLocation] = Future()

        def compressed_ready(future) -> None:
            try:
                page = future.result()
                self.requests.put(_WriteRequest(page, result))
            except BaseException as exc:
                result.set_exception(exc)

        compressed = self.compressors.submit(
            build_page,
            window_id=window_id,
            ordinal=ordinal,
            request_token=request_token,
            response_token=response_token,
            transactions=transactions,
            rpc_credits=rpc_credits,
        )
        compressed.add_done_callback(compressed_ready)
        return result

    def drain_and_close(self) -> None:
        if self.closed:
            return
        self.compressors.shutdown(wait=True)
        self.requests.join()
        self.requests.put(None)
        self.thread.join()
        self.writer.write_clean_resume_snapshot()
        self.writer.close()
        self.closed = True
