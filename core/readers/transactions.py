"""Bounded slot ordering and verified per-coin raw-page iteration."""

from __future__ import annotations
import json
import zstandard as zstd
from .hsp3 import decode_record


def ordered_transactions(pages, max_slot_transactions=20000):
    """Bounded same-slot sorting/dedup; no whole-coin transaction storage."""
    pending, slot = {}, None
    for page in pages:
        for tx in page:
            current = tx["slot"]
            if slot is not None and current < slot:
                raise ValueError("Archive slot reversal")
            if slot is not None and current != slot:
                yield from flush(pending)
                pending = {}
            slot = current
            sig = tx["transaction"]["signatures"][0]
            if sig in pending and pending[sig] != tx:
                raise ValueError("Conflicting duplicate transaction")
            pending[sig] = tx
            if len(pending) > max_slot_transactions:
                raise MemoryError("Same-slot transaction buffer cap exceeded")
    yield from flush(pending)


def flush(pending):
    rows = list(pending.values())
    indices = [t.get("transactionIndex") for t in rows]
    if any(not isinstance(i, int) or i < 0 for i in indices) or len(
        set(indices)
    ) != len(indices):
        raise ValueError("Unresolved transaction order")
    return sorted(rows, key=lambda t: t["transactionIndex"])


def _decode_payload(raw):
    return json.loads(zstd.ZstdDecompressor().decompress(raw))


def iter_window_pages(
    windows,
    locations,
    graduation,
    *,
    decode_record=decode_record,
    decode_payload=_decode_payload,
):
    end = graduation
    for w in sorted(windows, key=lambda x: x["start_epoch"]):
        if w["start_epoch"] != end:
            raise ValueError("Coverage gap/overlap or late history start")
        end = w["end_epoch_exclusive"]
        pages = sorted(locations[w["id"]])
        if not pages:
            raise ValueError("Missing archived window")
        cursor = None
        with pages[0][1].open("rb") as f:
            for ordinal, (_, path, offset) in enumerate(pages):
                if path != pages[0][1]:
                    raise ValueError("Window spans unexpected shard files")
                h, raw, _ = decode_record(f, offset)
                if (
                    h["window_id"] != w["id"]
                    or h["page_ordinal"] != ordinal
                    or h.get("request_token") != cursor
                ):
                    raise ValueError("Broken page chain")
                data = decode_payload(raw)
                if data.get("version") not in (
                    "helius-full-page-v1",
                    "helius-swap-decoder-page-v1",
                ):
                    raise ValueError(
                        "Supported full or swap-decoder archive page required"
                    )
                txs = data["transactions"]
                if len(txs) != h["transactions"]:
                    raise ValueError("Page count mismatch")
                for tx in txs:
                    if not w["start_epoch"] <= tx["blockTime"] < end:
                        raise ValueError("Transaction outside request bounds")
                yield txs
                cursor = h.get("response_token")
        if cursor is not None:
            raise ValueError("Incomplete archive window")
