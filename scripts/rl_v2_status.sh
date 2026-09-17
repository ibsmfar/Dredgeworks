#!/bin/zsh

set -u

PROJECT_DIR="${0:A:h:h}"
DB="$PROJECT_DIR/data/rl_coin_agent_v1/live/collector.sqlite"
if [[ -n "${1:-}" ]]; then
    RUN="$1"
else
    recent_runs=($PROJECT_DIR/data/rl_coin_agent_v2/runs/dev-*(N/om))
    RUN="${recent_runs[1]:-$PROJECT_DIR/data/rl_coin_agent_v2/runs}"
fi

collector_pid="$(pgrep -f 'target/release/[r]l_live_collector' | head -n 1 || true)"
trainer_pid="$(pgrep -if '[p]ython.*-m rl_trader.v2 train' | head -n 1 || true)"

if [[ -n "$collector_pid" ]]; then
    print "Live collector: RUNNING PID $collector_pid"
else
    print "Live collector: STOPPED"
fi

if [[ -n "$trainer_pid" ]]; then
    print "V2 training: RUNNING PID $trainer_pid"
else
    print "V2 training: STOPPED"
fi

if [[ -f "$DB" ]]; then
    sqlite3 -header -column "$DB" "
        SELECT
          (SELECT COUNT(*) FROM rl_graduates) AS graduates,
          (SELECT COUNT(*) FROM rl_gate_snapshots) AS gates,
          (SELECT COUNT(*) FROM rl_campaigns) AS campaigns,
          (SELECT COUNT(*) FROM rl_campaigns WHERE status='active') AS active,
          (SELECT COUNT(*) FROM rl_campaigns WHERE status='retired') AS retired,
          (SELECT COUNT(*) FROM rl_swaps) AS swaps,
          CAST(strftime('%s','now') AS INTEGER) -
            (SELECT MAX(observed_second) FROM rl_heartbeats) AS heartbeat_age_s;
    "
fi

PYTHONPATH="$PROJECT_DIR" "$PROJECT_DIR/.venv-rl/bin/python" - "$RUN" <<'PY'
import json
import sys
from pathlib import Path

run = Path(sys.argv[1])
metrics = run / "training_metrics.jsonl"
summary = run / "training_summary.json"
print(f"Run: {run}")
if not metrics.exists():
    print("Training metrics: none yet")
    raise SystemExit
rows = [json.loads(line) for line in metrics.read_text().splitlines() if line.strip()]
iterations = [row for row in rows if row.get("event") == "training_iteration"]
validations = [row for row in rows if "validation" in row]
print(f"Completed iterations: {iterations[-1]['iteration'] if iterations else 0}")
if validations:
    row = validations[-1]
    value = row["validation"]
    label = row.get("iteration", "initial")
    print(
        "Latest validation "
        f"({label}): mean {value['mean_return_pct']:.2f}%, "
        f"median {value['median_return_pct']:.2f}%, "
        f"exposure {value['mean_exposure_pct']:.1f}%, "
        f"profitable {value['positive_campaigns']}/{value['campaigns']}, "
        "profitable on >=50% upside "
        f"{value['profitable_policy_on_50pct_upside_campaigns']}/"
        f"{value['campaigns_with_50pct_mark_upside']}"
    )
if summary.exists():
    value = json.loads(summary.read_text())
    print(f"Training status: {value['status']}")
PY
