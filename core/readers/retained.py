"""Original bounded retained-transaction loader and signature lookup."""
from __future__ import annotations
import hashlib
import json
import zlib
from collections import OrderedDict
from pathlib import Path
from typing import Any, Sequence
from .spool_pages import DEFAULT_SPOOL, window_dir, load_meta, decode_page_bytes

def transaction_signature(transaction: dict[str, Any]) -> str | None:
    signatures = transaction.get("transaction", {}).get("signatures") or []
    return str(signatures[0]) if signatures else transaction.get("signature")

class RawTransactionReader:
    """Resolve retained SQLite payloads with a bounded, checksum-verified page cache."""

    def __init__(self, spool_roots: Sequence[Path] = (DEFAULT_SPOOL,)) -> None:
        self.spool_roots = tuple(spool_roots)
        self.pages: OrderedDict[tuple[str, str], list[dict]] = OrderedDict()

    def read(self, codec: str, blob: bytes, signature: str) -> dict:
        if codec == "zlib-json-v1":
            transaction = json.loads(zlib.decompress(blob))
        elif codec == "spool-page-ref-v1":
            reference = json.loads(blob)
            filename = str(reference["data_file"])
            if Path(filename).name != filename:
                raise ValueError("invalid spool reference filename")
            paths = [window_dir(root, str(reference["policy"]),
                                int(reference["window_id"])) / filename
                     for root in self.spool_roots]
            path = next((value for value in paths if value.is_file()), None)
            if path is None:
                raise FileNotFoundError(f"missing retained spool page: {paths}")
            key = (str(path), str(reference["sha256"]))
            transactions = self.pages.get(key)
            if transactions is None:
                compressed = path.read_bytes()
                if hashlib.sha256(compressed).hexdigest() != reference["sha256"]:
                    raise ValueError("spool reference checksum mismatch")
                meta = load_meta(path.parent / f"{int(reference['page_ordinal']):08d}.meta.json")
                if meta.data_file != filename or meta.sha256 != reference["sha256"]:
                    raise ValueError("spool reference metadata mismatch")
                transactions = decode_page_bytes(compressed, meta.compression_codec)["transactions"]
                self.pages[key] = transactions
                if len(self.pages) > 8:
                    self.pages.popitem(last=False)
            self.pages.move_to_end(key)
            offset = int(reference["transaction_offset"])
            if not 0 <= offset < len(transactions):
                raise ValueError("spool transaction offset outside page")
            transaction = transactions[offset]
        else:
            raise ValueError(f"unsupported exact transaction codec: {codec}")
        if transaction_signature(transaction) != signature:
            raise ValueError("retained transaction signature mismatch")
        return transaction
