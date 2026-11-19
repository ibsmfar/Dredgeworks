"""Structural admission audit; does not score policies or inspect test returns."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import json

import numpy as np

from .config import FeatureConfig, OBSERVED_SCHEMAS
from .features import feature_names
from .contracts import Trajectory
from .corpus_queue import atomic_json
from .trajectory import TrajectoryStore


def check_trajectory(trajectory: Trajectory) -> None:
    trajectory.validate()
    if trajectory.feature_schema_version in OBSERVED_SCHEMAS:
        if trajectory.feature_names != feature_names(FeatureConfig(schema_version=trajectory.feature_schema_version)):
            raise ValueError("observed feature names disagree with schema")
        if trajectory.virtual_quote_reserves_usd is not None:
            raise ValueError("observed corpus must not silently supply curve state")
        stale = trajectory.features[:, trajectory.feature_names.index("price_stale")] == 1
        eligible = (~stale) & (trajectory.quote_reserves_usd > 0) & (trajectory.token_reserves > 0)
        if not np.array_equal(eligible, trajectory.executable_buy) or not np.array_equal(eligible, trajectory.executable_sell):
            raise ValueError("observed fill eligibility requires a fresh trade and liquidity")
        if not np.allclose(trajectory.features[:, 0], np.log1p(trajectory.mark_prices_usd), rtol=1e-6, atol=1e-9):
            raise ValueError("observed price feature disagrees with recorded mark")
        if np.any(np.diff(trajectory.mark_prices_usd)[stale[1:]] != 0):
            raise ValueError("observed price changed without a new swap")
        for prices in (trajectory.buy_prices_usd, trajectory.sell_prices_usd):
            if not np.array_equal(prices[eligible], trajectory.mark_prices_usd[eligible]) or np.any(prices[~eligible] != 0):
                raise ValueError("observed fill reference differs from trade price")
        if int(trajectory.timestamps_ms[0]) != int(trajectory.activation["activated_at_ms"]) + 1000:
            raise ValueError("historical activation/frame alignment mismatch")
        if trajectory.retirement_reason not in {"five_minutes_below_70k", "thirty_minutes_without_meaningful_volume"}:
            raise ValueError("artificial observed campaign termination")
        return
    if trajectory.feature_schema_version != FeatureConfig().schema_version:
        raise ValueError("obsolete feature schema")
    tokens, quote = trajectory.token_reserves, trajectory.quote_reserves_usd
    if not np.isfinite(tokens).all() or not np.isfinite(quote).all():
        raise ValueError("non-finite pool reserves")
    virtual = trajectory.virtual_quote_reserves_usd
    if virtual is None:
        raise ValueError("missing explicit virtual reserves")
    effective = quote + virtual
    executable = (tokens > 0) & (quote > 0) & (effective > 0)
    mid = np.divide(effective, tokens, out=np.zeros_like(quote), where=executable)
    sell_size = np.divide(FeatureConfig().standardized_trade_usd, mid,
                          out=np.zeros_like(mid), where=executable)
    raw_sell_quote = np.divide(effective * sell_size, tokens + sell_size,
                               out=np.zeros_like(mid), where=executable)
    sell_executable = executable & (raw_sell_quote <= quote * (1 + 1e-12))
    if not np.array_equal(executable, trajectory.executable_buy) or not np.array_equal(sell_executable, trajectory.executable_sell):
        raise ValueError("executability disagrees with reserves")
    if not np.allclose(mid, trajectory.mark_prices_usd, rtol=1e-9, atol=1e-14):
        raise ValueError("mark disagrees with final pool reserves")
    if np.any(trajectory.buy_prices_usd[executable] < mid[executable] * (1 - 1e-9)):
        raise ValueError("buy execution is better than pool mid")
    if np.any(trajectory.sell_prices_usd[sell_executable] > mid[sell_executable] * (1 + 1e-9)):
        raise ValueError("sell execution is better than pool mid")
    if np.any(trajectory.buy_prices_usd[~executable] != 0) or np.any(trajectory.sell_prices_usd[~sell_executable] != 0):
        raise ValueError("empty pool retains executable quote")
    if trajectory.source in {"historical_helius", "historical_helius_curve"}:
        if int(trajectory.timestamps_ms[0]) != int(trajectory.activation["activated_at_ms"]) + 1000:
            raise ValueError("historical activation/frame alignment mismatch")
        if trajectory.retirement_reason not in {"five_minutes_below_70k", "thirty_minutes_without_meaningful_volume"}:
            raise ValueError("historical campaign has an artificial terminal boundary")


def audit(store: TrajectoryStore, report_root: Path) -> dict:
    expected: set[str] = set()
    statuses: Counter = Counter()
    errors: dict[str, str] = {}
    attempts = 0
    latest: dict[str, tuple[tuple, dict, str]] = {}
    provenance: dict[str, list[dict]] = {}
    for path in sorted(report_root.glob("*.json")):
        report = json.loads(path.read_text())
        observed = report.get("contract") in {"observed-swap-price-flow-v1", "observed-swap-price-flow-v2"}
        if report.get("version") != "historical-rl-materialization-v2-verified-coverage" and not observed:
            errors[str(path)] = "unverified materialization version"
            continue
        expected.update((row["campaign_id"] for row in report["results"] if row.get("campaign_id"))
                        if observed else report["stored_campaign_ids"])
        attempts += report["candidates"]
        rank = (report.get("horizon_seconds", 0), path.stat().st_mtime_ns, str(path))
        for row in report["results"]:
            mint = row["mint"]
            provenance.setdefault(mint, []).append({
                "report": str(path), "status": row["status"],
                "horizon_seconds": report.get("horizon_seconds", 0),
            })
            previous = latest.get(mint)
            if previous is None or rank > previous[0]:
                latest[mint] = (rank, row, str(path))
    for mint, (_, row, path) in latest.items():
        statuses[row["status"]] += 1
        if row["status"] != "terminal" and any(
            attempt["status"] == "terminal" for attempt in provenance[mint]
        ):
            errors[mint] = f"previously terminal campaign regressed in {path}"
    ids = store.ids()
    mints: set[str] = set()
    seconds = 0
    for identifier in ids:
        try:
            trajectory = store.get(identifier, verify_hash=True)
            check_trajectory(trajectory)
            if trajectory.mint in mints:
                raise ValueError("multiple first-campaign trajectories for one mint")
            mints.add(trajectory.mint)
            seconds += len(trajectory.timestamps_ms)
        except Exception as error:
            errors[identifier] = str(error)
    missing = sorted(expected - set(ids))
    unreported = sorted(set(ids) - expected)
    hold_path = store.root / "TRAINING_BLOCKED.json"
    return {
        "version": "rl-corpus-structural-audit-v2",
        "trajectories": len(ids), "unique_mints": len(mints), "seconds": seconds,
        "reported_candidates": len(latest), "materialization_attempts": attempts,
        "materialization_statuses": dict(statuses),
        "retried_candidates": {mint: rows for mint, rows in provenance.items() if len(rows) > 1},
        "errors": errors, "missing_reported_trajectories": missing,
        "unreported_trajectories": unreported,
        "structurally_valid": bool(ids) and not (errors or missing or unreported),
        "training_authorized_by_this_audit": False,
        "admission_hold": json.loads(hold_path.read_text()) if hold_path.exists() else None,
        "note": "Structural checks do not establish population coverage, causal stream parity, or trading edge. In-progress daily reports may temporarily leave unreported trajectories.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trajectory-store", type=Path, required=True)
    parser.add_argument("--report-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    store = TrajectoryStore(args.trajectory_store)
    try:
        result = audit(store, args.report_root)
    finally:
        store.close()
    atomic_json(args.output, result)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["structurally_valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
