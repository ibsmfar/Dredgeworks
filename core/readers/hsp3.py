"""Original HSP3 record constants and authenticated binary reader."""

from __future__ import annotations
import hashlib
import json
import struct
from typing import Any

MAGIC = b"HSP3"
PREFIX = struct.Struct(">4sIQ")  # magic, header bytes, payload bytes
DIGEST_BYTES = 32
FORMAT_VERSION = "helius-sharded-page-v3"
RESUME_INDEX_VERSION = "helius-sharded-resume-index-v1"
FULL_PAGE_VERSION = "helius-full-page-v1"
SWAP_DECODER_PAGE_VERSION = "helius-swap-decoder-page-v1"
SUPPORTED_PAGE_VERSIONS = {FULL_PAGE_VERSION, SWAP_DECODER_PAGE_VERSION}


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
