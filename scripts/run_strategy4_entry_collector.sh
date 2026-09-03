#!/bin/zsh

set -eu

PROJECT_DIR="${0:A:h:h}"
cd "$PROJECT_DIR"

export S4_COLLECTION_ONLY=true
export S4_PAPER_DB_PATH="./data/entry_evaluation_model_v1/live/collector.sqlite"
export S4_REPORT_DIR="./data/entry_evaluation_model_v1/live/report"
export S4_MIN_ENTRY_MCAP_USD=120000
export S4_MAX_ENTRY_MCAP_USD=7000000
export S4_MAX_CANDIDATE_MCAP_USD=7000000
export S4_DISCOVERY_MIN_BUY_SHARE=0.48
export S4_DISCOVERY_PULSES=1
export S4_CANDIDATE_TIMEOUT_SECONDS=240
export S4_MAX_EXACT_CANDIDATES=32
export S4_MAX_HELIUS_CREDITS=100000000
export S4_OBSERVER_INTERVAL_SECONDS=60
export S4_MONITOR_PUMPFUN_GRADUATES=true
export S4_GRADUATE_WATCH_SECONDS=86400
export S4_GRADUATE_EVALUATION_SECONDS=120

exec /usr/bin/caffeinate -dimsu ./target/release/strategy4_live_paper
