#!/usr/bin/env python3
"""Build a non-hindsight Jupiter/Strategy 4 acquisition population."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3


ROOT = Path(__file__).resolve().parents[1]
UNIVERSE = ROOT / "data/ml_universe/universe.sqlite"
STRATEGY4 = ROOT / "data/strategy4_helius_live_paper.sqlite"
JUPITER = ROOT / "data/jupiter_organic_pulse_20260813/observations.csv"
OUTPUT = Path(__file__).resolve().parent / "candidate_population.json"


def epoch(value: str) -> int:
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())


def main() -> None:
    connection = sqlite3.connect(UNIVERSE)
    connection.row_factory = sqlite3.Row
    universe = {
        row["mint"]: dict(row)
        for row in connection.execute(
            "SELECT mint,pool,migrated_epoch,migrated_at_utc,migrated_slot,source "
            "FROM graduated_mints"
        )
    }
    fingerprints = {
        row["mint"]: dict(row)
        for row in connection.execute(
            "SELECT mint,creation_signature,creation_slot,creation_epoch,total_supply,"
            "initial_cluster_wallet_count,bundle_sequence_complete,accounts_truncated "
            "FROM bundle_fingerprints"
        )
    }
    selected: dict[str, dict] = {}
    excluded_mints: dict[str, set[str]] = {"strategy4_absent_from_universe": set(),
                                          "jupiter_absent_from_universe": set()}

    with sqlite3.connect(STRATEGY4) as source:
        source.row_factory = sqlite3.Row
        rows = source.execute(
            "SELECT mint,MIN(promoted_at) AS first_seen,"
            "MAX(promoted_mcap_usd) AS observed_mcap,"
            "GROUP_CONCAT(DISTINCT status) AS statuses,COUNT(*) AS episodes "
            "FROM candidate_episodes GROUP BY mint"
        )
        for row in rows:
            mint = str(row["mint"])
            if mint not in universe:
                excluded_mints["strategy4_absent_from_universe"].add(mint)
                continue
            selected[mint] = {
                "mint": mint,
                "trigger_epoch": max(universe[mint]["migrated_epoch"], epoch(row["first_seen"])),
                "trigger_market_cap_usd": float(row["observed_mcap"] or 0),
                "trigger_buy_share": 0.0,
                "selection_sources": ["strategy4_candidate_episode"],
                "strategy4_statuses": sorted((row["statuses"] or "").split(",")),
                "strategy4_episodes": int(row["episodes"]),
            }

    with JUPITER.open(newline="") as handle:
        for row in csv.DictReader(handle):
            mint = row["token_address"]
            if mint not in universe:
                excluded_mints["jupiter_absent_from_universe"].add(mint)
                continue
            observed = epoch(row["captured_at_utc"])
            buy = float(row["buy_volume_m5_usd"] or 0)
            sell = float(row["sell_volume_m5_usd"] or 0)
            item = selected.get(mint)
            if item is None:
                item = {
                    "mint": mint,
                    "trigger_epoch": max(universe[mint]["migrated_epoch"], observed),
                    "trigger_market_cap_usd": float(row["mcap_usd"] or 0),
                    "trigger_buy_share": buy / (buy + sell) if buy + sell else 0.0,
                    "selection_sources": [],
                    "strategy4_statuses": [],
                    "strategy4_episodes": 0,
                }
                selected[mint] = item
            item["trigger_epoch"] = min(item["trigger_epoch"],
                                        max(universe[mint]["migrated_epoch"], observed))
            if "jupiter_organic_pulse" not in item["selection_sources"]:
                item["selection_sources"].append("jupiter_organic_pulse")

    candidates = []
    for mint, item in selected.items():
        base = universe[mint]
        fingerprint = fingerprints.get(mint)
        candidates.append({
            **item,
            "pool": base["pool"],
            "migrated_epoch": int(base["migrated_epoch"]),
            "migrated_at_utc": base["migrated_at_utc"],
            "migrated_slot": base["migrated_slot"],
            "graduation_source": base["source"],
            "source_file": str(OUTPUT),
            "explicit_cutoff_epoch": int(item["trigger_epoch"]) + 86_400,
            "cutoff_rule": "24 hours after first retained candidate observation",
            "mint_decimals": None,
            "mint_supply_tokens": fingerprint["total_supply"] if fingerprint else None,
            "creation_signature": fingerprint["creation_signature"] if fingerprint else None,
            "creation_slot": fingerprint["creation_slot"] if fingerprint else None,
            "creation_epoch": fingerprint["creation_epoch"] if fingerprint else None,
            "launch_buyer_context": ({
                "source": "existing_bundle_fingerprint_only",
                "initial_cluster_wallet_count": fingerprint["initial_cluster_wallet_count"],
                "sequence_complete": bool(fingerprint["bundle_sequence_complete"]),
                "accounts_truncated": bool(fingerprint["accounts_truncated"]),
            } if fingerprint else {
                "source": "not_present_in_existing_bundle_fingerprints",
            }),
        })
    candidates.sort(key=lambda value: (value["migrated_epoch"], value["mint"]))
    excluded = {key: len(value) for key, value in excluded_mints.items()}
    payload = {
        "version": "acquisition-candidate-population-v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "selection": (
            "Union of every recorded Strategy 4 candidate status and every retained Jupiter "
            "pulse mint that maps to the existing graduated-mint universe; winners and failures retained."
        ),
        "candidates": len(candidates),
        "excluded": excluded,
        "candidates_detail": candidates,
    }
    temporary = OUTPUT.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    temporary.replace(OUTPUT)
    print(json.dumps({"candidates": len(candidates), "excluded": excluded}, sort_keys=True))


if __name__ == "__main__":
    main()
