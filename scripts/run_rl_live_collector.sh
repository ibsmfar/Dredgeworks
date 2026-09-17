#!/bin/zsh

set -eu

PROJECT_DIR="${0:A:h:h}"
cd "$PROJECT_DIR"

mkdir -p "$PROJECT_DIR/data/rl_coin_agent_v1/live"

export RL_LIVE_DB_PATH="$PROJECT_DIR/data/rl_coin_agent_v1/live/collector.sqlite"
export RL_MIN_MCAP_USD=120000
export RL_MAX_MCAP_USD=7000000
export RL_MIN_BUY_VOLUME_USD=10000
export RL_MIN_BUY_MCAP_RATIO=0.005
export RL_MIN_BUY_SHARE=0.48
export RL_RADAR_SECONDS=30
export RL_GRADUATE_EVALUATION_SECONDS=120
export RL_GRADUATE_WATCH_SECONDS=86400
export RL_BUNDLE_REFRESH_SECONDS=60
export RL_RETIRE_MCAP_USD=70000
export RL_RETIRE_BELOW_FLOOR_SECONDS=300
export RL_RETIRE_INACTIVITY_SECONDS=1800

# Pin the installed executable. A diagnostic cargo build must not silently
# change what launchd starts after a crash/reboot.
COLLECTOR_BINARY="${RL_COLLECTOR_BINARY:-$PROJECT_DIR/target/rl-deployed/rl_live_collector-capture-v3-20260904}"
exec /usr/bin/caffeinate -dimsu "$COLLECTOR_BINARY"
