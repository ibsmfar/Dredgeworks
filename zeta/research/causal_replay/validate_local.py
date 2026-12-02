"""Bounded, hash-verified local diagnostic. No training, RPC or archive reads."""

import argparse
from dataclasses import asdict, replace
import hashlib
import json
import shutil
from pathlib import Path
import numpy as np

from .engine import Scenario, simulate
from zeta.execution.causal_policy import Policy

ROOT = Path("/Users/ibrahim/anon_code/kill_trenches")
G = ROOT / "zeta/generated"


def local(path):
    path = Path(path)
    if not path.is_absolute():
        path = ROOT / path
    if ".." in path.parts or not path.is_relative_to(ROOT):
        raise ValueError("Only local repository paths are allowed")
    # Check each ancestor without following directory links into protected storage.
    for p in [
        ROOT,
        *reversed(path.parents[: len(path.parents) - len(ROOT.parents) - 1]),
        path,
    ]:
        if p.is_symlink():
            raise ValueError("Symlinks are forbidden in diagnostic inputs/outputs")
    return path


def sha(path):
    return hashlib.sha256(local(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(local(path).read_text())


def run(output, count=25):
    if not 1 <= count <= 25:
        raise ValueError("This initial checkpoint is bounded to 25 coins")
    output = local(output)
    output.mkdir(parents=True, exist_ok=False)

    def save(name, value):
        (output / name).write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")

    parent = G / "genesis_snapshot_ticket10_bank1000_20261010_v1/ticket10_bank1000"
    rows = read(parent / "cohort.json")[:count]
    models = read(parent / "RUN_PROTOCOL.json")["models"]
    cut_path = G / "genesis_devrate_sensitivity_20261013_v1/DEVELOPMENT_CUTOFFS.json"
    cuts = read(cut_path)["models"]
    inputs = {
        str(cut_path): sha(cut_path),
        str(parent / "cohort.json"): sha(parent / "cohort.json"),
        str(parent / "RUN_PROTOCOL.json"): sha(parent / "RUN_PROTOCOL.json"),
    }
    source_paths = [
        Path(__file__),
        Path(__file__).with_name("engine.py"),
        ROOT / "zeta/execution/causal_policy.py",
        ROOT / "zeta/research/execution_aware_v2/cash.py",
    ]
    code = {str(p): sha(p) for p in source_paths}
    for p in source_paths:
        dest = output / "source" / p.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local(p), dest)
    scenarios = dict(
        mean_proxy=Scenario(),
        slow_feed=Scenario(feed_delay=1.0, buy_delay=1.4, sell_delay=1.4),
        failed_first_sell=Scenario(fail_first_sell=True),
        persistent_impact_stress=Scenario(impact="persistent_delta_stress"),
    )
    protocol = dict(
        schema=1,
        coins=count,
        selection="First 25 or fewer original Genesis cohort rows; no outcome selection",
        ticket_usd=1,
        bank_usd=100,
        setup_lamports=0,
        policy=asdict(Policy()),
        scenarios={k: asdict(v) for k, v in scenarios.items()},
        source_hashes=code,
        model_specs=models,
        cutoffs={m: cuts[m]["0.005"] for m in models},
        caveats=[
            "Implementation diagnostic only; old-label models, no corrected-label fit.",
            "Small previously exposed cohort; not a portfolio performance estimate.",
            "Arrivals occur after all recorded transactions at that whole second.",
            "Net liquidation barriers differ from gross marginal opportunity labels.",
            "Zero extra feed delay and failure scenarios are assumptions, not calibration.",
            "Historical 7-column tapes omit locked protocol/creator fee balances; assumed zero here.",
            "Persistent delta is an intentionally imperfect stress, not a repaired counterfactual.",
            "Existing accounts assumed; setup deposits are supported but not measured here.",
            "No historical order flow response or MEV model.",
        ],
        external_access=False,
        retrained=False,
        live_enabled=False,
    )
    save("PROTOCOL.json", protocol)
    tapes = []
    sizes = []
    for r in rows:
        tp = G / "genesis_zeta_2_barrier_20261007_v1/tapes" / (r["mint"] + ".npz")
        meta = read(tp.with_suffix(".json"))
        if (
            sha(tp) != meta["sha256"]
            or not meta["raw_digest_verified"]
            or not meta["signal_origin_verified"]
        ):
            raise ValueError("Tape provenance mismatch")
        if (meta["start"], meta["end"]) != (r["start"], r["end"]):
            raise ValueError("Coverage mismatch")
        cp = G / "zeta_unseen_20261004_v1/coins" / (r["mint"] + ".npz")
        if sha(cp) != r["sha256"]:
            raise ValueError("Cache digest mismatch")
        inputs[str(tp)] = meta["sha256"]
        inputs[str(cp)] = r["sha256"]
        inputs[str(tp.with_suffix(".json"))] = sha(tp.with_suffix(".json"))
        with np.load(local(tp), allow_pickle=False) as f:
            d = {
                k: f[k]
                for k in ("times", "pools", "valid", "signal_state", "signal_age")
            }
        with np.load(local(cp), allow_pickle=False) as f:
            k = f["k"]
            active = np.flatnonzero(k == 0)
            ages = f["age"][active]
        np.testing.assert_array_equal(ages, d["signal_age"])
        np.testing.assert_array_equal(d["times"][d["signal_state"]], ages)
        if len(active) != len(d["signal_state"]) or np.any(
            np.diff(d["signal_state"]) <= 0
        ):
            raise ValueError("Origin order mismatch")
        d["fx"] = meta["fx"]
        tapes.append(d)
        sizes.append((len(k), active))
    results = {}
    for model, spec in models.items():
        if (
            sha(spec["model"]) != spec["sha256"]
            or sha(spec["predictions"]) != spec["prediction_sha256"]
        ):
            raise ValueError("Frozen model/prediction mismatch")
        inputs[spec["model"]] = spec["sha256"]
        inputs[spec["predictions"]] = spec["prediction_sha256"]
        with np.load(local(spec["predictions"]), allow_pickle=False) as f:
            scores = f["p"]
        signals = []
        off = 0
        for ci, (n, active) in enumerate(sizes):
            ps = scores[off : off + n][active]
            off += n
            if not np.isfinite(ps).all():
                raise ValueError("Invalid prediction")
            signals.extend(
                (ci, int(tapes[ci]["signal_state"][j]))
                for j in np.flatnonzero(ps >= cuts[model]["0.005"]["cutoff"])
            )
        for name, scenario in scenarios.items():
            result = simulate(rows, tapes, signals, scenario=scenario)
            save(model + "_" + name + ".json", result)
            results[model + "_" + name] = {
                k: v for k, v in result.items() if k not in ("records", "unresolved")
            }
            print(
                json.dumps(
                    dict(
                        model=model,
                        scenario=name,
                        complete=result["complete"],
                        counts=result["counts"],
                    )
                ),
                flush=True,
            )
    # Read-only identity verification after all books, not just before them.
    for path, digest in {**inputs, **code}.items():
        if sha(path) != digest:
            raise ValueError("Input/source changed during diagnostic")
    save("INPUTS.json", inputs)
    save("SUMMARY.json", results)
    save(
        "COMPLETE.json",
        dict(
            books=len(results),
            coins=count,
            input_hashes_rechecked=True,
            complete_books=sum(r["complete"] for r in results.values()),
            profitability_validated=False,
            external_access=False,
            output_hashes={
                str(p.relative_to(output)): sha(p)
                for p in output.rglob("*")
                if p.is_file()
            },
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--coins", type=int, default=25)
    args = parser.parse_args()
    run(args.output, args.coins)
