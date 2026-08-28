#!/usr/bin/env python3
"""Zero-credit contract test: historical and live canonical table shapes agree."""
from __future__ import annotations
import os, sqlite3, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")]

def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        live_path = Path(tmp) / "live.sqlite"
        env = {**os.environ, "ML_LIVE_DB": str(live_path),
               "ML_UNIVERSE_DB": str(Path(tmp) / "absent.sqlite")}
        subprocess.run([str(ROOT / "ml_pipeline/build_live_stream_collector.sh"),
                        "run", "--", "--check"], cwd=ROOT, env=env, check=True)
        live = sqlite3.connect(live_path)
        historical = sqlite3.connect(":memory:")
        sys.path.insert(0, str(ROOT / "ml_pipeline"))
        from ml_db import SCHEMA
        historical.executescript(SCHEMA)
        for table in ("exact_transactions", "exact_swaps",
                      "exact_transaction_decode_audits"):
            assert columns(live, table) == columns(historical, table), table
        provenance = set(columns(live, "live_transaction_provenance"))
        assert {"observed_at_ms", "commitment", "replayed"} <= provenance
        assert columns(live, "live_transaction_pool_matches") == [
            "signature", "mint", "pool", "primary_match"]
        assert columns(live, "live_block_times") == ["slot", "block_time"]
        transport_only = {"observed_at_ms", "commitment", "source_filters",
                          "replayed", "canonicalizer_version"}
        assert not (transport_only & set(columns(live, "exact_transactions")))
        assert not (transport_only & set(columns(live, "exact_swaps")))
    print("PASS: live and historical canonical schemas match exactly")

if __name__ == "__main__": main()
