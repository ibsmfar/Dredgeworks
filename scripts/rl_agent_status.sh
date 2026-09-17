#!/bin/zsh

set -eu

PROJECT_DIR="${0:A:h:h}"
cd "$PROJECT_DIR"

show_status() {
    PYTHONPATH="$PROJECT_DIR" "$PROJECT_DIR/.venv-rl/bin/python" -c '
from pathlib import Path
from rl_trader.status import render_status
print(render_status(
    Path("data/rl_coin_agent_v1/live/collector.sqlite"),
    Path("data/rl_coin_agent_v1/live/agent"),
))
'
}

if [[ "${1:-}" == "--watch" ]]; then
    interval="${2:-5}"
    while true; do
        clear
        show_status
        sleep "$interval"
    done
else
    show_status
fi
