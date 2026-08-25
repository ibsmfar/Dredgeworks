#!/bin/zsh

set -eu

PROJECT_DIR="${0:A:h:h}"
strategy="${1:-}"
requested_run="${2:-}"

case "$strategy" in
    4)
        DB_PATH="${S4_PAPER_DB_PATH:-$PROJECT_DIR/data/strategy4_helius_live_paper.sqlite}"
        ;;
    5)
        DB_PATH="${S5_PAPER_DB_PATH:-$PROJECT_DIR/data/strategy5_helius_live_paper.sqlite}"
        ;;
    *)
        print "Usage: ${0:t} <4|5> [run_id]" >&2
        exit 2
        ;;
esac

if [[ ! -f "$DB_PATH" ]]; then
    print "Strategy $strategy: no database at $DB_PATH" >&2
    exit 1
fi

if [[ -n "$requested_run" ]]; then
    if [[ ! "$requested_run" =~ '^[0-9]+$' ]]; then
        print "Run ID must be a positive integer" >&2
        exit 2
    fi
    run_id="$requested_run"
else
    run_id="$(sqlite3 "$DB_PATH" "SELECT MAX(id) FROM runs;")"
fi

if [[ -z "$run_id" ]] || [[ "$(sqlite3 "$DB_PATH" "SELECT COUNT(*) FROM runs WHERE id=$run_id;")" -eq 0 ]]; then
    print "Strategy $strategy: run $run_id not found" >&2
    exit 1
fi

run_status="$(sqlite3 "$DB_PATH" "SELECT status FROM runs WHERE id=$run_id;")"
print "Strategy $strategy candidates | run $run_id | $run_status | promotion times EDT"

terminal_link() {
    local label="$1"
    local url="$2"
    printf '\033]8;;%s\033\\%s\033]8;;\033\\' "$url" "$label"
}

use_osc_links=1
if [[ ! -t 1 ]]; then
    use_osc_links=0
fi

rows="$(sqlite3 -noheader -separator $'\t' "$DB_PATH" "
    SELECT
        strftime('%Y-%m-%d %H:%M:%S',promoted_at,'-4 hours'),
        COALESCE(NULLIF(symbol,''),'?'),
        status,
        mint
    FROM candidate_episodes
    WHERE run_id=$run_id
    ORDER BY promoted_at,id;
")"

if [[ -z "$rows" ]]; then
    print "No promoted candidates."
    exit 0
fi

while IFS=$'\t' read -r promoted_at symbol candidate_status mint; do
    url="https://dexscreener.com/solana/$mint"
    if (( use_osc_links )); then
        linked_mint="$(terminal_link "$mint" "$url")"
        mint_display="${linked_mint}"
    else
        mint_display="$mint"
    fi
    printf '%s  %-12s  %-11s  %s  %s\n' \
        "$promoted_at" "$symbol" "$candidate_status" "$mint_display" "$url"
done <<< "$rows"
