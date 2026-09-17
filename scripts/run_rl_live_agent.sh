#!/bin/zsh

set -eu

PROJECT_DIR="${0:A:h:h}"
cd "$PROJECT_DIR"

mkdir -p "$PROJECT_DIR/data/rl_coin_agent_v1/live/agent"

export PYTHONPATH="$PROJECT_DIR"
exec /usr/bin/caffeinate -dimsu "$PROJECT_DIR/.venv-rl/bin/python" -m rl_trader live \
    --collector-db "$PROJECT_DIR/data/rl_coin_agent_v1/live/collector.sqlite" \
    --output "$PROJECT_DIR/data/rl_coin_agent_v1/live/agent" \
    --epsilon-start 0.0 \
    --epsilon-end 0.0 \
    --epsilon-decay-steps 100000 \
    --train-every-seconds 5 \
    --train-steps 5 \
    --max-train-steps-per-campaign 25 \
    --device auto
