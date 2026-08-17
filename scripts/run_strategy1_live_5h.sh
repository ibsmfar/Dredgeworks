#!/bin/bash

set -Eeuo pipefail

REPO="/Users/ibrahim/anon_code/kill_trenches"
DATA_DIR="$REPO/data"
RUN_TAG="${1:-$(date -u +%Y%m%dT%H%M%SZ)}"
DURATION_SECONDS="${KT_RUN_SECONDS:-18000}"
CHECK_INTERVAL_SECONDS=15
WAKE_ADDR="127.0.0.1:9472"

COLLECTOR_BIN="$REPO/target/release/kill-trenches"
WATCHER_BIN="$REPO/watcher/target/release/kill-trenches-watcher"
PYTHON_BIN="$REPO/.venv/bin/python"
WALLETS_FILE="$REPO/watcher/wallets_2cq.txt"
HISTORY_JSON="$DATA_DIR/deployer_outcomes_seed.json"

MAIN_DB="$DATA_DIR/strategy1_live5h_${RUN_TAG}.sqlite"
WATCHER_DB="$DATA_DIR/watcher_2cq_live5h_${RUN_TAG}.sqlite"
LEDGER_DB="$DATA_DIR/paper_strategy1_sizes_live5h_${RUN_TAG}.sqlite"
SUPERVISOR_LOG="$DATA_DIR/strategy1_live5h_${RUN_TAG}_supervisor.log"
COLLECTOR_LOG="$DATA_DIR/strategy1_live5h_${RUN_TAG}_collector.log"
WATCHER_LOG="$DATA_DIR/strategy1_live5h_${RUN_TAG}_watcher.log"
PAPER_LOG="$DATA_DIR/strategy1_live5h_${RUN_TAG}_paper.log"
PID_FILE="$DATA_DIR/strategy1_live5h_${RUN_TAG}.pid"
LATEST_FILE="$DATA_DIR/strategy1_live5h_latest.txt"

COLLECTOR_PID=""
WATCHER_PID=""
PAPER_PID=""
CAFFEINATE_PID=""
SHUTTING_DOWN=0

mkdir -p "$DATA_DIR"

log() {
    printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" | tee -a "$SUPERVISOR_LOG"
}

require_file() {
    if [[ ! -f "$1" ]]; then
        log "required file missing: $1"
        exit 1
    fi
}

process_alive() {
    [[ -n "$1" ]] && kill -0 "$1" 2>/dev/null
}

sleep_assertions_active() {
    local assertions
    assertions="$(/usr/bin/pmset -g assertions 2>/dev/null || true)"
    # Check that this exact caffeinate process owns the idle-sleep assertion.
    # PreventSystemSleep is reported as inactive while macOS is on battery even
    # though caffeinate owns it; PreventUserIdleSystemSleep is the operative
    # assertion on both battery and AC power.
    printf '%s\n' "$assertions" | grep -Eq \
        "pid ${CAFFEINATE_PID}\\(caffeinate\\): .*PreventUserIdleSystemSleep named"
}

start_caffeinate() {
    /usr/bin/caffeinate -dimsu -w "$$" >>"$SUPERVISOR_LOG" 2>&1 &
    CAFFEINATE_PID=$!
    sleep 1
    if ! process_alive "$CAFFEINATE_PID"; then
        log "caffeinate failed to start"
        return 1
    fi
    log "caffeinate active pid=$CAFFEINATE_PID flags=-dimsu tied_to_supervisor=$$"
}

ensure_caffeinate() {
    if ! process_alive "$CAFFEINATE_PID" || ! sleep_assertions_active; then
        log "sleep assertion missing; restarting caffeinate"
        if process_alive "$CAFFEINATE_PID"; then
            kill "$CAFFEINATE_PID" 2>/dev/null || true
            wait "$CAFFEINATE_PID" 2>/dev/null || true
        fi
        start_caffeinate
        sleep 1
        if ! sleep_assertions_active; then
            log "sleep prevention could not be verified; aborting run"
            return 1
        fi
    fi
}

stop_process() {
    local pid="$1"
    local signal="$2"
    local label="$3"
    if process_alive "$pid"; then
        log "stopping $label pid=$pid signal=$signal"
        kill "-$signal" "$pid" 2>/dev/null || true
    fi
}

cleanup() {
    local exit_code=$?
    if [[ "$SHUTTING_DOWN" -eq 1 ]]; then
        return
    fi
    SHUTTING_DOWN=1

    # The Rust processes drain their SQLite write queues on SIGINT.
    stop_process "$PAPER_PID" TERM "paper engine"
    stop_process "$WATCHER_PID" INT "wallet watcher"
    stop_process "$COLLECTOR_PID" INT "launch collector"

    local deadline=$(( $(date +%s) + 20 ))
    while [[ $(date +%s) -lt $deadline ]]; do
        if ! process_alive "$PAPER_PID" && ! process_alive "$WATCHER_PID" && ! process_alive "$COLLECTOR_PID"; then
            break
        fi
        sleep 1
    done

    for pid in "$PAPER_PID" "$WATCHER_PID" "$COLLECTOR_PID"; do
        if process_alive "$pid"; then
            log "process pid=$pid did not drain in time; terminating"
            kill -TERM "$pid" 2>/dev/null || true
        fi
    done
    for pid in "$PAPER_PID" "$WATCHER_PID" "$COLLECTOR_PID"; do
        if [[ -n "$pid" ]]; then
            wait "$pid" 2>/dev/null || true
        fi
    done

    if process_alive "$CAFFEINATE_PID"; then
        kill "$CAFFEINATE_PID" 2>/dev/null || true
        wait "$CAFFEINATE_PID" 2>/dev/null || true
    fi
    rm -f "$PID_FILE"
    log "supervisor stopped exit_code=$exit_code"
}

trap cleanup EXIT INT TERM

require_file "$COLLECTOR_BIN"
require_file "$WATCHER_BIN"
require_file "$PYTHON_BIN"
require_file "$WALLETS_FILE"
require_file "$HISTORY_JSON"

printf '%s\n' "$$" > "$PID_FILE"
printf 'run_tag=%s\nmain_db=%s\nwatcher_db=%s\nledger_db=%s\nstarted_at=%s\n' \
    "$RUN_TAG" "$MAIN_DB" "$WATCHER_DB" "$LEDGER_DB" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$LATEST_FILE"

log "starting Strategy 1 five-hour forward paper run tag=$RUN_TAG duration_seconds=$DURATION_SECONDS"
log "power status: $(/usr/bin/pmset -g batt | head -n 1)"
start_caffeinate
ensure_caffeinate

(
    cd "$REPO"
    export KT_DB_PATH="$MAIN_DB"
    export KT_CAPTURE_SCOPE="launches_and_followup"
    export KT_STREAM_MODE="transactions"
    export KT_COMMITMENT="processed"
    export KT_PRICE_WATCH_SECONDS="120"
    export KT_DETAILED_WATCH_SECONDS="30"
    export KT_CANDIDATE_DETAILED_WATCH_SECONDS="30"
    export KT_CONTROL_SAMPLE_PERCENT="0"
    export KT_PROMOTION_MULTIPLE_BPS="14000"
    export KT_PROMOTION_DETAIL_SECONDS="15"
    export KT_PAPER_WAKE_ADDR="$WAKE_ADDR"
    export RUST_LOG="kill_trenches=info"
    exec "$COLLECTOR_BIN"
) >>"$COLLECTOR_LOG" 2>&1 &
COLLECTOR_PID=$!

(
    cd "$REPO"
    export WATCHER_DB_PATH="$WATCHER_DB"
    export WATCHER_WALLETS_FILE="$WALLETS_FILE"
    export WATCHER_COMMITMENT="processed"
    export KT_PAPER_WAKE_ADDR="$WAKE_ADDR"
    export RUST_LOG="kill_trenches_watcher=info"
    exec "$WATCHER_BIN"
) >>"$WATCHER_LOG" 2>&1 &
WATCHER_PID=$!

log "collectors launched collector_pid=$COLLECTOR_PID watcher_pid=$WATCHER_PID"

# Let each writer initialize its SQLite schema before opening read-only connections.
schema_deadline=$(( $(date +%s) + 30 ))
while [[ $(date +%s) -lt $schema_deadline ]]; do
    if [[ -s "$MAIN_DB" && -s "$WATCHER_DB" ]]; then
        break
    fi
    if ! process_alive "$COLLECTOR_PID" || ! process_alive "$WATCHER_PID"; then
        log "a collector exited during database initialization"
        exit 1
    fi
    sleep 1
done
if [[ ! -s "$MAIN_DB" || ! -s "$WATCHER_DB" ]]; then
    log "collector databases were not initialized within 30 seconds"
    exit 1
fi

(
    cd "$REPO/analysis"
    export PYTHONUNBUFFERED="1"
    exec "$PYTHON_BIN" -m killtrenches_analysis.live_strategy1 live \
        --main-db "$MAIN_DB" \
        --watcher-db "$WATCHER_DB" \
        --ledger-db "$LEDGER_DB" \
        --history-json "$HISTORY_JSON" \
        --stake-sol 0.10 0.15 0.20 0.325 \
        --cost-rate 0.04 \
        --sol-usd 77.97 \
        --poll-ms 10 \
        --wake-addr "$WAKE_ADDR"
) >>"$PAPER_LOG" 2>&1 &
PAPER_PID=$!

log "paper engine launched pid=$PAPER_PID sizes_sol=0.10,0.15,0.20,0.325"

RUN_STARTED_EPOCH=$(date +%s)
RUN_DEADLINE_EPOCH=$(( RUN_STARTED_EPOCH + DURATION_SECONDS ))
next_assertion_log=$RUN_STARTED_EPOCH

while [[ $(date +%s) -lt $RUN_DEADLINE_EPOCH ]]; do
    for process_spec in "collector:$COLLECTOR_PID" "watcher:$WATCHER_PID" "paper:$PAPER_PID"; do
        label="${process_spec%%:*}"
        pid="${process_spec##*:}"
        if ! process_alive "$pid"; then
            log "$label exited unexpectedly pid=$pid; aborting run"
            exit 1
        fi
    done

    ensure_caffeinate
    now=$(date +%s)
    if [[ $now -ge $next_assertion_log ]]; then
        log "health ok collector=$COLLECTOR_PID watcher=$WATCHER_PID paper=$PAPER_PID caffeinate=$CAFFEINATE_PID remaining_seconds=$((RUN_DEADLINE_EPOCH - now))"
        next_assertion_log=$(( now + 300 ))
    fi
    sleep "$CHECK_INTERVAL_SECONDS"
done

log "five-hour collection window complete"
exit 0
