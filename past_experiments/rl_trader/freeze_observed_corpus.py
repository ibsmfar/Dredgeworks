"""Freeze a reviewed observed-price cohort; never grants training admission."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sqlite3

from .config import OBSERVED_CLEAN_SCHEMA
from .corpus_audit import check_trajectory
from .corpus_queue import atomic_json
from .trajectory import TrajectoryStore


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def resolve_population(reports):
    """Source order is explicit: base cohort first, completed repairs later."""
    population = {}
    for report in reports:
        if report.get("contract") != "observed-swap-price-flow-v2":
            raise ValueError("only clean observed reports can be combined")
        for row in report["results"]:
            previous = population.get(row["mint"])
            if previous and previous["status"] == "terminal":
                raise ValueError("duplicate or regressed terminal mint")
            population[row["mint"]] = dict(row)
    if any(r["status"] not in {"terminal", "no_observed_gate_activation"}
           for r in population.values()):
        raise ValueError("unresolved population exclusions require review before freezing")
    return population


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    output = Path(plan["output"])
    if output.exists():
        raise ValueError("preserve existing corpus; choose a new output")
    split_path = Path(plan["protected_split"])
    split = json.loads(split_path.read_text())
    with sqlite3.connect(f"file:{plan['protected_index']}?mode=ro", uri=True) as conn:
        protected = set()
        for identifier in split["test"]:
            row = conn.execute("SELECT mint FROM trajectories WHERE campaign_id=?", (identifier,)).fetchone()
            if row is None:
                raise ValueError("protected test identity missing")
            protected.add(row[0])
    if len(protected) != plan["expected_protected_mints"]:
        raise ValueError("protected test count changed")
    sources, reports, hashes, indexed_mints = [], [], {}, set()
    try:
        for source in plan["sources"]:
            store = TrajectoryStore(Path(source["store"]))
            rows = store.connection.execute(
                "SELECT campaign_id,mint,sha256,feature_schema_version FROM trajectories ORDER BY campaign_id"
            ).fetchall()
            sources.append((store, rows))
            expected = set()
            for path in sorted(Path(source["reports"]).glob("*.json")):
                hashes[str(path)] = digest(path)
                report = json.loads(path.read_text())
                reports.append(report)
                expected.update(r["campaign_id"] for r in report["results"] if r["status"] == "terminal")
            if expected != {r[0] for r in rows}:
                raise ValueError("source index/report mismatch")
            for _, mint, _, schema in rows:
                if schema != OBSERVED_CLEAN_SCHEMA or mint in indexed_mints:
                    raise ValueError("mixed schema or duplicated mint")
                indexed_mints.add(mint)
        population = resolve_population(reports)
        if len(population) != plan["expected_candidates"]:
            raise ValueError("candidate population changed")
        if not protected <= indexed_mints:
            raise ValueError("protected test cohort unexpectedly missing")
        output.mkdir(parents=True)
        atomic_json(output / "TRAINING_BLOCKED.json", {
            "contract": "observed-swap-price-flow-v2", "reason": "frozen union awaits final admission review"})
        destination = TrajectoryStore(output)
        provenance = []
        try:
            for store, rows in sources:
                for identifier, mint, source_hash, _ in rows:
                    if mint in protected:
                        population[mint].pop("campaign_id", None)
                        population[mint]["status"] = "protected_pilot_test_excluded"
                        continue
                    trajectory = store.get(identifier, verify_hash=True)
                    check_trajectory(trajectory)
                    destination.put(trajectory)
                    provenance.append({"campaign_id": identifier, "mint": mint,
                                       "source_store": str(store.root), "source_sha256": source_hash})
                current = store.connection.execute(
                    "SELECT campaign_id,mint,sha256,feature_schema_version FROM trajectories ORDER BY campaign_id"
                ).fetchall()
                if current != rows:
                    raise ValueError("source changed during freeze")
            if any(digest(path) != value for path, value in hashes.items()):
                raise ValueError("source report changed during freeze")
            atomic_json(output / "reports" / "population.json", {
                "contract": "observed-swap-price-flow-v2", "candidates": len(population),
                "counts": dict(Counter(r["status"] for r in population.values())),
                "results": list(population.values()), "training_ready": False})
            atomic_json(output / "PROVENANCE.json", {
                "plan_sha256": digest(args.plan), "protected_split_sha256": digest(split_path),
                "source_reports_sha256": hashes, "protected_mints": sorted(protected),
                "trajectories": provenance, "training_authorized": False})
            print(json.dumps({"output": str(output), "retained": len(destination.ids()),
                              "counts": dict(Counter(r["status"] for r in population.values()))}))
        finally:
            destination.close()
    finally:
        for store, _ in sources:
            store.close()


if __name__ == "__main__":
    main()
