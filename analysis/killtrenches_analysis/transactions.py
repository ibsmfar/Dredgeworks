from __future__ import annotations

import base64
import io
import json
import sqlite3
from collections import defaultdict

import zstandard
from solders.transaction import VersionedTransaction


def extract_signer_edges(
    connection: sqlite3.Connection,
) -> tuple[list[dict[str, object]], dict[str, int]]:
    """Extract signer co-control evidence from already-paid full transactions."""
    decompressor = zstandard.ZstdDecompressor()
    edges: dict[tuple[str, str], int] = defaultdict(int)
    known_mints = {str(row[0]) for row in connection.execute("SELECT mint FROM launches")}
    stats = {"full_transactions": 0, "decoded_transactions": 0, "decode_failures": 0}
    rows = connection.execute(
        "SELECT signature, payload_zstd FROM raw_transactions WHERE payload_kind='full_transaction'"
    )
    for row in rows:
        stats["full_transactions"] += 1
        try:
            with decompressor.stream_reader(io.BytesIO(row["payload_zstd"])) as reader:
                payload = json.load(reader)
            encoded = payload["params"]["result"]["transaction"]["transaction"][0]
            transaction = VersionedTransaction.from_bytes(base64.b64decode(encoded))
            message = transaction.message
            account_keys = [str(key) for key in message.account_keys]
            signer_count = int(message.header.num_required_signatures)
            signers = account_keys[:signer_count]
            for index, source in enumerate(signers):
                for target in signers[index + 1 :]:
                    edges[tuple(sorted((source, target)))] += 1
            stats["decoded_transactions"] += 1
        except (KeyError, IndexError, TypeError, ValueError, zstandard.ZstdError):
            stats["decode_failures"] += 1
    records = [
        {
            "source": source,
            "source_kind": "mint" if source in known_mints else "wallet",
            "target": target,
            "target_kind": "mint" if target in known_mints else "wallet",
            "co_signed_transactions": count,
        }
        for (source, target), count in edges.items()
    ]
    return records, stats
