"""Original legacy-page metadata, paths, codecs and integrity checks."""

from __future__ import annotations
import hashlib
import json
import re
import threading
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any
import zstandard as zstd

DEFAULT_SPOOL = Path("data/ml_universe/raw_page_spool")
SPOOL_VERSION = "helius-full-page-v1"
COMPRESSION_STATE = threading.local()


def zstd_decompressor() -> zstd.ZstdDecompressor:
    decompressor = getattr(COMPRESSION_STATE, "decompressor", None)
    if decompressor is None:
        decompressor = zstd.ZstdDecompressor()
        COMPRESSION_STATE.decompressor = decompressor
    return decompressor


@dataclass(frozen=True)
class PageMeta:
    window_id: int
    page_ordinal: int
    request_token: str | None
    response_token: str | None
    transactions_received: int
    first_block_time: int | None
    last_block_time: int | None
    rpc_credits: int
    compressed_bytes: int
    sha256: str
    data_file: str
    compression_codec: str = "zlib-json-v1"


def safe_policy(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)


def window_dir(root: Path, policy: str, window_id: int) -> Path:
    return root / safe_policy(policy) / str(window_id)


def page_paths(directory: Path, ordinal: int) -> tuple[Path, Path]:
    stem = f"{ordinal:08d}"
    return directory / f"{stem}.json.zst", directory / f"{stem}.meta.json"


def decode_page_bytes(compressed: bytes, codec: str) -> dict[str, Any]:
    if codec == "zstd-json-v1":
        raw = zstd_decompressor().decompress(compressed)
    elif codec == "zlib-json-v1":
        raw = zlib.decompress(compressed)
    else:
        raise RuntimeError(f"unsupported spool compression codec: {codec}")
    return json.loads(raw)


def load_meta(path: Path) -> PageMeta:
    return PageMeta(**json.loads(path.read_text()))


def verify_spooled_page(directory: Path, meta: PageMeta) -> None:
    load_verified_spooled_page(directory, meta)


def load_verified_spooled_page(
    directory: Path,
    meta: PageMeta,
) -> dict[str, Any]:
    """Read, authenticate, and decode a committed page exactly once.

    Archive consumers previously called ``verify_spooled_page`` and then read
    the payload a second time for decoding.  Returning the already-decoded
    payload keeps the same validation contract without doubling external-drive
    I/O.
    """
    _compressed, payload = read_verified_spooled_page(directory, meta)
    return payload


def read_verified_spooled_page(
    directory: Path,
    meta: PageMeta,
) -> tuple[bytes, dict[str, Any]]:
    """Return authenticated compressed bytes and their decoded payload."""
    data_path = directory / meta.data_file
    compressed = data_path.read_bytes()
    if len(compressed) != meta.compressed_bytes:
        raise RuntimeError(f"spool size mismatch: {data_path}")
    if hashlib.sha256(compressed).hexdigest() != meta.sha256:
        raise RuntimeError(f"spool checksum mismatch: {data_path}")
    payload = decode_page_bytes(compressed, meta.compression_codec)
    if payload.get("version") != SPOOL_VERSION:
        raise RuntimeError(f"unsupported spool version: {data_path}")
    if len(payload.get("transactions") or []) != meta.transactions_received:
        raise RuntimeError(f"spool transaction count mismatch: {data_path}")
    return compressed, payload
