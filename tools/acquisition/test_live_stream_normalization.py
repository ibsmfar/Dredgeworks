#!/usr/bin/env python3
"""Offline integration test using a previously captured LaserStream fixture DB."""
from __future__ import annotations

import argparse
import json
import sqlite3
import tempfile
import zlib
from pathlib import Path

from normalize_live_stream import DECODER, normalize_once


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--fixture-db",
        type=Path,
        default=Path("data/ml_universe/live_stream.sqlite"),
    )
    args = parser.parse_args()
    if not args.fixture_db.exists():
        raise SystemExit(f"fixture database missing: {args.fixture_db}")

    with tempfile.TemporaryDirectory() as tmp:
        test_db = Path(tmp) / "fixture.sqlite"
        source = sqlite3.connect(args.fixture_db)
        target = sqlite3.connect(test_db)
        source.backup(target)
        source.close()
        target.row_factory = sqlite3.Row

        row = target.execute(
            """
            SELECT m.signature,COUNT(*) AS pool_count,t.raw_codec,t.raw_blob
            FROM live_transaction_pool_matches m
            JOIN exact_transactions t ON t.signature=m.signature
            GROUP BY m.signature
            HAVING COUNT(*)>1
            ORDER BY EXISTS(
              SELECT 1 FROM exact_swaps s
              WHERE s.signature=m.signature AND s.decoder_version=?
            ) DESC,m.signature
            LIMIT 1
            """,
            (DECODER,),
        ).fetchone()
        if row is None:
            raise AssertionError("fixture has no multi-pool routed transaction")
        assert row["raw_codec"] == "zlib-json-v1"
        transaction = json.loads(zlib.decompress(row["raw_blob"]))
        assert transaction.get("blockTime") is not None
        assert transaction.get("slot") is not None
        assert transaction.get("transactionIndex") is not None
        assert transaction.get("transaction", {}).get("signatures")
        assert transaction.get("transaction", {}).get("message", {}).get("accountKeys")
        assert transaction.get("meta", {}).get("preTokenBalances") is not None
        assert transaction.get("meta", {}).get("postTokenBalances") is not None

        signature = str(row["signature"])
        expected = int(row["pool_count"])
        with target:
            target.execute("DELETE FROM exact_swaps WHERE signature=?", (signature,))
            target.execute(
                "DELETE FROM exact_transaction_decode_audits WHERE signature=?",
                (signature,),
            )
        target.close()

        normalized = 0
        for _ in range(100):
            count = normalize_once(test_db, 500)
            normalized += count
            probe = sqlite3.connect(test_db)
            audited_now = probe.execute(
                "SELECT count(*) FROM exact_transaction_decode_audits "
                "WHERE signature=? AND decoder_version=?",
                (signature, DECODER),
            ).fetchone()[0]
            probe.close()
            if audited_now == expected or count == 0:
                break
        check = sqlite3.connect(test_db)
        audited = check.execute(
            "SELECT count(*) FROM exact_transaction_decode_audits "
            "WHERE signature=? AND decoder_version=?",
            (signature, DECODER),
        ).fetchone()[0]
        unsupported = check.execute(
            "SELECT count(*) FROM exact_transaction_decode_audits "
            "WHERE signature=? AND decoder_version=? AND status='unsupported'",
            (signature, DECODER),
        ).fetchone()[0]
        integrity = check.execute("PRAGMA quick_check").fetchone()[0]
        check.close()
        assert normalized >= expected
        assert audited == expected
        assert unsupported == 0
        assert integrity == "ok"
        print(
            f"PASS: canonical fixture normalized signature={signature} "
            f"pool_matches={expected}"
        )


if __name__ == "__main__":
    main()
