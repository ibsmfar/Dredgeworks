#!/bin/zsh

set -u

PROJECT_DIR="${0:A:h:h}"
DB_PATH="${S4_PAPER_DB_PATH:-$PROJECT_DIR/data/strategy4_helius_live_paper.sqlite}"
STATUS_PATH="${S4_REPORT_DIR:-$PROJECT_DIR/data/strategy4_helius_live_report}/live_status.json"

print_status() {
    if [[ ! -f "$DB_PATH" ]]; then
        print "Strategy 4: NO DATABASE"
        print "Database: $DB_PATH"
        return 1
    fi

    local pid run_id started db_status pulse pulse_at pulse_age
    pid="$(pgrep -f 'target/release/[s]trategy4_live_paper' | head -n 1 || true)"
    IFS='|' read -r run_id started db_status <<< "$(
        sqlite3 -separator '|' "$DB_PATH" \
            "SELECT id,started_at,status FROM runs ORDER BY id DESC LIMIT 1;"
    )"
    IFS='|' read -r pulse pulse_at pulse_age <<< "$(
        sqlite3 -separator '|' "$DB_PATH" \
            "SELECT pulse,captured_at,MAX(0,CAST((julianday('now')-julianday(captured_at))*86400 AS INTEGER)) FROM radar_pulses WHERE run_id=$run_id ORDER BY id DESC LIMIT 1;"
    )"

    if [[ -n "$pid" ]]; then
        print "Strategy 4: RUNNING (PID $pid)"
    else
        print "Strategy 4: STOPPED"
    fi
    print "Run: $run_id | DB status: $db_status | Started: $started"
    print "Latest pulse: ${pulse:-none} | ${pulse_at:-none} | age ${pulse_age:-?}s"

    sqlite3 -header -column "$DB_PATH" "
        SELECT
            (SELECT COUNT(*) FROM radar_pulses WHERE run_id=$run_id) AS pulses,
            (SELECT COUNT(DISTINCT ro.mint) FROM radar_observations ro JOIN radar_pulses rp ON rp.id=ro.pulse_id WHERE rp.run_id=$run_id) AS coins,
            (SELECT COUNT(*) FROM candidate_episodes WHERE run_id=$run_id) AS promoted,
            (SELECT COUNT(*) FROM candidate_episodes WHERE run_id=$run_id AND status='active') AS active,
            (SELECT COUNT(*) FROM candidate_episodes WHERE run_id=$run_id AND status='expired') AS expired,
            (SELECT COUNT(*) FROM candidate_episodes WHERE run_id=$run_id AND status='unsupported') AS unsupported,
            (SELECT COUNT(*) FROM paper_trades WHERE run_id=$run_id AND notional_usd=0) AS virtual_probes,
            (SELECT COUNT(*) FROM paper_trades WHERE run_id=$run_id AND notional_usd>0) AS funded_trades,
            (SELECT COUNT(*) FROM paper_trades WHERE run_id=$run_id AND status='open' AND notional_usd>0) AS open,
            (SELECT COUNT(*) FROM paper_trades WHERE run_id=$run_id AND status='closed' AND notional_usd>0) AS closed,
            (SELECT ROUND(COALESCE(SUM(pnl_usd),0),2) FROM paper_trades WHERE run_id=$run_id) AS pnl_usd;
    "

    if [[ -f "$STATUS_PATH" ]] && command -v jq >/dev/null 2>&1; then
        print "Helius estimated credits: $(jq -r '.estimated_helius_credits // "unknown"' "$STATUS_PATH")"
    fi

    local error_row
    error_row="$(sqlite3 -separator '|' "$DB_PATH" \
        "SELECT observed_at,detail FROM run_errors WHERE run_id=$run_id ORDER BY id DESC LIMIT 1;")"
    if [[ -n "$error_row" ]]; then
        print "Last fatal error: $error_row"
    elif [[ -z "$pid" ]]; then
        print "Last fatal error: none recorded"
    fi
}

if [[ "${1:-}" == "--watch" ]]; then
    interval="${2:-5}"
    while true; do
        clear
        print_status
        sleep "$interval"
    done
else
    print_status
fi
