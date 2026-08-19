#!/usr/bin/env bash
set -euo pipefail

cd /Users/ibrahim/anon_code/kill_trenches

PYTHON_BIN="python3"
if [[ -x ".venv/bin/python" ]]; then
  PYTHON_BIN=".venv/bin/python"
fi

"$PYTHON_BIN" ml_lab/report_candidate_dataset.py "$@"
