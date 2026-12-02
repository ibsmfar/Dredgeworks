"""Decode a batch of captured transactions into the research SQLite schema."""

from contextlib import closing
import json
import sqlite3
import zlib
from pathlib import Path


def normalize_once(path: Path, batch: int, *, decoder_version: str, decode_swap) -> int:
    with closing(sqlite3.connect(path, timeout=30)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
          SELECT t.signature,m.mint,m.pool,t.raw_codec,t.raw_blob,g.quote_mint
          FROM exact_transactions t
          JOIN live_transaction_pool_matches m ON m.signature=t.signature
          JOIN graduated_mints g ON g.mint=m.mint
          LEFT JOIN exact_transaction_decode_audits a
            ON a.signature=t.signature AND a.mint=m.mint AND a.decoder_version=?
          WHERE a.signature IS NULL ORDER BY t.slot,t.transaction_index,m.mint LIMIT ?
        """,
            (decoder_version, batch),
        ).fetchall()
        with conn:
            for row in rows:
                if row["raw_codec"] != "zlib-json-v1":
                    raise RuntimeError(f"unsupported live codec {row['raw_codec']}")
                tx = json.loads(zlib.decompress(row["raw_blob"]))
                swap, reason = decode_swap(
                    tx, str(row["mint"]), str(row["pool"]), str(row["quote_mint"])
                )
                status = "decoded_swap" if swap else "not_swap"
                conn.execute(
                    "INSERT INTO exact_transaction_decode_audits(signature,mint,decoder_version,status,reason) VALUES(?,?,?,?,?)",
                    (row["signature"], row["mint"], decoder_version, status, reason),
                )
                if swap:
                    conn.execute(
                        """INSERT INTO exact_swaps(signature,mint,pool,block_time,slot,side,
                     token_amount,quote_mint,quote_amount,execution_price_quote,pool_price_quote,trader,decoder_version)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            swap.signature,
                            swap.mint,
                            swap.pool,
                            swap.block_time,
                            swap.slot,
                            swap.side,
                            swap.token_amount,
                            swap.quote_mint,
                            swap.quote_amount,
                            swap.execution_price_quote,
                            swap.pool_price_quote,
                            swap.trader,
                            decoder_version,
                        ),
                    )
    return len(rows)
