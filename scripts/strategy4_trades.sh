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
), first_funded_event_candidates AS (
    SELECT t.id AS trade_id,
           e.observed_at AS funded_at,
           CAST(substr(
               e.detail,
               instr(e.detail,'scale_price=')+length('scale_price='),
               instr(substr(e.detail,instr(e.detail,'scale_price=')+length('scale_price=')),';')-1
           ) AS REAL) AS funded_price,
           ROW_NUMBER() OVER (
               PARTITION BY t.id ORDER BY e.observed_at ASC,e.id ASC
           ) AS position
    FROM paper_trades t
    JOIN worker_events e
      ON e.run_id=t.run_id
     AND e.promotion_window=t.promotion_window
     AND e.mint=t.mint
     AND e.event='paper_scale_in'
     AND e.detail LIKE '%added_notional_usd=%'
     AND e.observed_at>=t.opened_at
     AND (t.closed_at IS NULL OR e.observed_at<=t.closed_at)
    WHERE t.run_id=$run_id
      AND t.notional_usd>0
), first_funded_events AS (
    SELECT trade_id,funded_at,funded_price
    FROM first_funded_event_candidates
    WHERE position=1
), funded_entry_marks_after AS (
    SELECT t.id AS trade_id,w.mcap_usd,w.price_usd,
           ROW_NUMBER() OVER (
               PARTITION BY t.id
               ORDER BY w.observed_at ASC,w.id ASC
           ) AS position
    FROM paper_trades t
    JOIN first_funded_events f ON f.trade_id=t.id
    JOIN worker_observations w
      ON w.run_id=t.run_id
     AND w.promotion_window=t.promotion_window
     AND w.mint=t.mint
     AND w.state='position'
     AND w.observed_at>=f.funded_at
    WHERE t.run_id=$run_id
), funded_entry_marks_before AS (
    SELECT t.id AS trade_id,w.mcap_usd,w.price_usd,
           ROW_NUMBER() OVER (
               PARTITION BY t.id
               ORDER BY w.observed_at DESC,w.id DESC
           ) AS position
    FROM paper_trades t
    JOIN first_funded_events f ON f.trade_id=t.id
    JOIN worker_observations w
      ON w.run_id=t.run_id
     AND w.promotion_window=t.promotion_window
     AND w.mint=t.mint
     AND w.state='position'
     AND w.observed_at<f.funded_at
    WHERE t.run_id=$run_id
), close_marks_after AS (
    SELECT t.id AS trade_id,w.mcap_usd,
           ROW_NUMBER() OVER (
               PARTITION BY t.id
               ORDER BY w.observed_at ASC,w.id ASC
           ) AS position
    FROM paper_trades t
    JOIN worker_observations w
      ON w.run_id=t.run_id
     AND w.promotion_window=t.promotion_window
     AND w.mint=t.mint
     AND w.state='position'
     AND t.closed_at IS NOT NULL
     AND w.observed_at>=t.closed_at
    WHERE t.run_id=$run_id
), close_marks_before AS (
    SELECT t.id AS trade_id,w.mcap_usd,
           ROW_NUMBER() OVER (
               PARTITION BY t.id
               ORDER BY w.observed_at DESC,w.id DESC
           ) AS position
    FROM paper_trades t
    JOIN worker_observations w
      ON w.run_id=t.run_id
     AND w.promotion_window=t.promotion_window
     AND w.mint=t.mint
     AND w.state='position'
     AND t.closed_at IS NOT NULL
     AND w.observed_at<t.closed_at
    WHERE t.run_id=$run_id
)
SELECT
    substr(COALESCE(t.symbol,'?'),1,8) AS sym,
    t.mint,
    strftime('%H:%M:%S',t.opened_at,'-4 hours') || ' ' ||
        printf('\$%.2fM',t.entry_mcap_usd/1000000.0) AS probe,
    CASE
        WHEN f.funded_at IS NULL THEN '-'
        WHEN fa.mcap_usd IS NOT NULL AND fa.price_usd>0 AND f.funded_price>0
            THEN strftime('%H:%M:%S',f.funded_at,'-4 hours') || ' ' || printf('\$%.2fM',(fa.mcap_usd/fa.price_usd*f.funded_price)/1000000.0)
        WHEN fb.mcap_usd IS NOT NULL AND fb.price_usd>0 AND f.funded_price>0
            THEN strftime('%H:%M:%S',f.funded_at,'-4 hours') || ' ' || printf('\$%.2fM',(fb.mcap_usd/fb.price_usd*f.funded_price)/1000000.0)
        ELSE strftime('%H:%M:%S',f.funded_at,'-4 hours') || ' ' || printf('\$%.2fM',t.entry_mcap_usd/1000000.0)
    END AS first_entry,
    CASE
        WHEN fa.mcap_usd IS NOT NULL AND fa.price_usd IS NOT NULL AND fa.price_usd>0
            THEN printf('\$%.2fM',(fa.mcap_usd/fa.price_usd*t.entry_price)/1000000.0)
        WHEN fb.mcap_usd IS NOT NULL AND fb.price_usd IS NOT NULL AND fb.price_usd>0
            THEN printf('\$%.2fM',(fb.mcap_usd/fb.price_usd*t.entry_price)/1000000.0)
        ELSE printf('\$%.2fM',t.entry_mcap_usd/1000000.0)
    END AS avg_entry,
    printf('\$%.0f',t.notional_usd) AS size,
    CASE
        WHEN t.closed_at IS NULL AND m.mcap_usd IS NOT NULL THEN 'OPEN ' || printf('\$%.2fM',m.mcap_usd/1000000.0)
        WHEN t.closed_at IS NULL THEN 'OPEN'
        WHEN fa.mcap_usd IS NOT NULL AND fa.price_usd>0 AND t.exit_price IS NOT NULL
            THEN strftime('%H:%M:%S',t.closed_at,'-4 hours') || ' ' || printf('\$%.2fM',(fa.mcap_usd/fa.price_usd*t.exit_price)/1000000.0)
        WHEN fb.mcap_usd IS NOT NULL AND fb.price_usd>0 AND t.exit_price IS NOT NULL
            THEN strftime('%H:%M:%S',t.closed_at,'-4 hours') || ' ' || printf('\$%.2fM',(fb.mcap_usd/fb.price_usd*t.exit_price)/1000000.0)
        WHEN ca.mcap_usd IS NOT NULL THEN strftime('%H:%M:%S',t.closed_at,'-4 hours') || ' ' || printf('\$%.2fM',ca.mcap_usd/1000000.0)
        WHEN cb.mcap_usd IS NOT NULL THEN strftime('%H:%M:%S',t.closed_at,'-4 hours') || ' ' || printf('\$%.2fM',cb.mcap_usd/1000000.0)
        WHEN m.mcap_usd IS NOT NULL THEN strftime('%H:%M:%S',t.closed_at,'-4 hours') || ' ' || printf('\$%.2fM',m.mcap_usd/1000000.0)
        ELSE 'unknown'
    END AS exit,
    CASE WHEN t.status='closed' THEN 'cl' ELSE 'op' END AS st,
    COALESCE(t.exit_reason,'-') AS exit_reason,
    CASE WHEN t.net_return_pct IS NULL THEN '-'
         ELSE printf('%+.1f%%',t.net_return_pct) END AS ret
FROM paper_trades t
LEFT JOIN latest_marks m ON m.mint=t.mint AND m.position=1
LEFT JOIN first_funded_events f ON f.trade_id=t.id
LEFT JOIN funded_entry_marks_after fa ON fa.trade_id=t.id AND fa.position=1
LEFT JOIN funded_entry_marks_before fb ON fb.trade_id=t.id AND fb.position=1
LEFT JOIN close_marks_after ca ON ca.trade_id=t.id AND ca.position=1
LEFT JOIN close_marks_before cb ON cb.trade_id=t.id AND cb.position=1
WHERE t.run_id=$run_id AND t.notional_usd>0
ORDER BY t.opened_at;
"
