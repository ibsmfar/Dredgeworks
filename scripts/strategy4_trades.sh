#!/bin/zsh

set -eu

PROJECT_DIR="${0:A:h:h}"
DB_PATH="${S4_PAPER_DB_PATH:-$PROJECT_DIR/data/strategy4_helius_live_paper.sqlite}"

if [[ ! -f "$DB_PATH" ]]; then
    print "Strategy 4: no database at $DB_PATH" >&2
    exit 1
fi

run_id="$(sqlite3 "$DB_PATH" "SELECT MAX(id) FROM runs;")"
if [[ -z "$run_id" ]]; then
    print "Strategy 4: no runs found" >&2
    exit 1
fi

run_status="$(sqlite3 "$DB_PATH" "SELECT status FROM runs WHERE id=$run_id;")"
print "Strategy 4 trades | run $run_id | $run_status | times EDT"

sqlite3 -header -column "$DB_PATH" "
WITH latest_marks AS (
    SELECT w.mint,w.price_usd,
           ROW_NUMBER() OVER (PARTITION BY w.mint ORDER BY w.id DESC) AS position
    FROM worker_observations w
    WHERE w.run_id=$run_id AND w.state='position'
), account AS (
    SELECT COALESCE(starting_balance_usd,500.0) AS starting_balance
    FROM paper_accounts WHERE run_id=$run_id
), totals AS (
    SELECT
        COALESCE(SUM(CASE WHEN status='closed' THEN pnl_usd ELSE 0 END),0) AS realized_pnl,
        COALESCE(SUM(CASE WHEN status='open' THEN notional_usd ELSE 0 END),0) AS deployed,
        COALESCE(SUM(CASE WHEN status='open' AND m.price_usd IS NOT NULL
            THEN t.notional_usd*(m.price_usd/t.entry_price-1.0) ELSE 0 END),0) AS open_mark_pnl
    FROM paper_trades t
    LEFT JOIN latest_marks m ON m.mint=t.mint AND m.position=1
    WHERE t.run_id=$run_id
)
SELECT
    printf('\$%,.2f',a.starting_balance+r.realized_pnl+r.open_mark_pnl) AS paper_balance,
    printf('\$%,.2f',a.starting_balance+r.realized_pnl-r.deployed) AS available_cash,
    printf('\$%,.2f',r.deployed) AS deployed,
    printf('%+.2f',r.realized_pnl) AS realized_pnl,
    printf('%+.2f',r.open_mark_pnl) AS open_mark_pnl
FROM account a CROSS JOIN totals r;
"

sqlite3 -header -column "$DB_PATH" "
WITH latest_marks AS (
    SELECT w.mint,w.mcap_usd,
           ROW_NUMBER() OVER (PARTITION BY w.mint ORDER BY w.id DESC) AS position
    FROM worker_observations w
    WHERE w.run_id=$run_id AND w.state='position'
)
SELECT
    COALESCE(t.symbol,'?') AS symbol,
    t.mint,
    strftime('%Y-%m-%d %H:%M:%S',t.opened_at,'-4 hours') AS entry_edt,
    CASE WHEN t.closed_at IS NULL THEN 'OPEN'
         ELSE strftime('%Y-%m-%d %H:%M:%S',t.closed_at,'-4 hours') END AS exit_edt,
    printf('\$%,.0f',t.entry_mcap_usd) AS entry_mcap,
    printf('\$%,.2f',t.notional_usd) AS size,
    CASE
        WHEN t.exit_price IS NOT NULL
            THEN printf('\$%,.0f',t.entry_mcap_usd*t.exit_price/t.entry_price)
        WHEN m.mcap_usd IS NOT NULL THEN printf('\$%,.0f',m.mcap_usd)
        ELSE 'unknown'
    END AS exit_or_current_mcap,
    t.status,
    COALESCE(t.exit_reason,'-') AS exit_reason,
    CASE WHEN t.net_return_pct IS NULL THEN '-'
         ELSE printf('%+.2f%%',t.net_return_pct) END AS net_return
FROM paper_trades t
LEFT JOIN latest_marks m ON m.mint=t.mint AND m.position=1
WHERE t.run_id=$run_id AND t.notional_usd>0
ORDER BY t.opened_at;
"
