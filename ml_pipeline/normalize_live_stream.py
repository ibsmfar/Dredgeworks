#!/usr/bin/env python3
"""Materialize live canonical transactions into the historical exact_swaps shape."""
from __future__ import annotations
import argparse, json, sqlite3, time, zlib
from pathlib import Path

from decode_enrichment_windows import DECODER_VERSION, decode_swap_with_reason

DECODER = DECODER_VERSION

def normalize_once(path: Path, batch: int) -> int:
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("""
      SELECT t.signature,m.mint,m.pool,t.raw_codec,t.raw_blob,g.quote_mint
      FROM exact_transactions t
      JOIN live_transaction_pool_matches m ON m.signature=t.signature
      JOIN graduated_mints g ON g.mint=m.mint
      LEFT JOIN exact_transaction_decode_audits a
        ON a.signature=t.signature AND a.mint=m.mint AND a.decoder_version=?
      WHERE a.signature IS NULL ORDER BY t.slot,t.transaction_index,m.mint LIMIT ?
    """, (DECODER, batch)).fetchall()
    with conn:
        for row in rows:
            if row["raw_codec"] != "zlib-json-v1":
                raise RuntimeError(f"unsupported live codec {row['raw_codec']}")
            tx = json.loads(zlib.decompress(row["raw_blob"]))
            swap, reason = decode_swap_with_reason(
                tx, str(row["mint"]), str(row["pool"]), str(row["quote_mint"])
            )
            status = "decoded_swap" if swap else "not_swap"
            conn.execute("INSERT INTO exact_transaction_decode_audits(signature,mint,decoder_version,status,reason) VALUES(?,?,?,?,?)",
                         (row["signature"], row["mint"], DECODER, status, reason))
            if swap:
                conn.execute("""INSERT INTO exact_swaps(signature,mint,pool,block_time,slot,side,
                 token_amount,quote_mint,quote_amount,execution_price_quote,pool_price_quote,trader,decoder_version)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                 (swap.signature,swap.mint,swap.pool,swap.block_time,swap.slot,swap.side,
                  swap.token_amount,swap.quote_mint,swap.quote_amount,swap.execution_price_quote,
                  swap.pool_price_quote,swap.trader,DECODER))
    conn.close()
    return len(rows)

def main() -> None:
    p=argparse.ArgumentParser()
    p.add_argument("--db",type=Path,required=True);p.add_argument("--batch",type=int,default=500)
    p.add_argument("--watch",action="store_true");p.add_argument("--interval",type=float,default=1.0)
    a=p.parse_args()
    while True:
        try:
            count=normalize_once(a.db,a.batch)
        except sqlite3.OperationalError as exc:
            if a.watch and ("no such table" in str(exc) or "unable to open" in str(exc)):
                time.sleep(a.interval); continue
            raise
        if not a.watch: print(f"normalized={count}");return
        if count==0: time.sleep(a.interval)

if __name__=="__main__":main()
