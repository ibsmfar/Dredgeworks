"""Read-only structural price screening; flags are not training exclusions."""
import argparse
import json
from pathlib import Path

import numpy as np

from .corpus_queue import atomic_json
from .trajectory import TrajectoryStore


def screen(store):
    records = []
    seconds = 0
    for identifier in store.ids():
        trajectory = store.get(identifier, verify_hash=True)
        names = trajectory.feature_names
        f = trajectory.features
        returns = f[:, names.index("return_1s")]
        volume = np.expm1(f[:, names.index("w5_log_total_usd")].astype(np.float64))
        ranges = f[:, names.index("range_1s")]
        seconds += len(returns)
        # Diagnostic screens only: neither marks nor inclusion are modified.
        tests = {
            "large_jump_with_under_one_cent_five_second_volume":
                ((returns > .5) | (returns < -1 / 3)) & (volume < .01),
            "tenfold_intrasecond_range": ranges > 9,
            "tenfold_mark_jump": (returns > 9) | (returns < -.9),
        }
        flags = {}
        for name, mask in tests.items():
            indices = np.flatnonzero(mask)
            if len(indices):
                flags[name] = {"count": len(indices), "examples": [
                    {"timestamp_ms": int(trajectory.timestamps_ms[i]),
                     "return_1s": float(returns[i]), "range_1s": float(ranges[i]),
                     "volume_5s_usd": float(volume[i])}
                    for i in indices[:5]]}
        if flags:
            records.append({"campaign_id": identifier, "mint": trajectory.mint, "flags": flags})
    return {"store": str(store.root), "trajectories": len(store.ids()),
            "seconds": seconds, "flagged_campaigns": records}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("preserve old diagnostic reports; choose a new output")
    results = []
    for path in args.store:
        store = TrajectoryStore(path)
        try:
            results.append(screen(store))
        finally:
            store.close()
    report = {"version": "observed-price-diagnostic-screen-v1", "results": results,
              "note": "Flags require raw-transaction inspection. Zero flags is not proof of price quality. No reward, label, inclusion, or price changed."}
    atomic_json(args.output, report)
    print(json.dumps([{k: v for k, v in r.items() if k != "flagged_campaigns"} |
                      {"flagged_campaigns": len(r["flagged_campaigns"])} for r in results]))


if __name__ == "__main__":
    main()
