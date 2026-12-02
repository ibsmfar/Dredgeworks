"""Load existing day/cohort window records without selecting experimental splits."""

import json
import sqlite3
from core.util.paths import REPOSITORY_ROOT


def candidates(day, *, root=REPOSITORY_ROOT):
    parts = json.loads(
        (
            root / "acquisition_sprint_20260907/continuous_first12h/parts.json"
        ).read_text()
    )["parts"]
    policies = [p["policy_version"] for p in parts if p["cohort_local_date"] == day]
    if not policies:
        raise ValueError(f"No cohort for {day}")
    with sqlite3.connect(
        f"file:{root}/data/ml_universe/universe.sqlite?mode=ro", uri=True
    ) as db:
        db.row_factory = sqlite3.Row
        rows = [
            dict(r)
            for r in db.execute(
                """SELECT g.mint,g.pool,g.quote_mint,g.migrated_epoch,g.migrated_slot,
            w.id,w.policy_version,w.start_epoch,w.end_epoch_exclusive FROM graduated_mints g
            JOIN enrichment_windows w ON w.mint=g.mint WHERE w.policy_version IN (%s)
            ORDER BY g.migrated_epoch,g.migrated_slot,g.mint,w.start_epoch"""
                % ",".join("?" for _ in policies),
                policies,
            )
        ]
    grouped = {}
    for r in rows:
        grouped.setdefault(r["mint"], []).append(r)
    return list(grouped.values())
