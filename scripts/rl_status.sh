#!/bin/zsh

set -u

PROJECT_DIR="${0:A:h:h}"
DB="$PROJECT_DIR/data/rl_coin_agent_v1/live/collector.sqlite"
AGENT_STATUS="$PROJECT_DIR/data/rl_coin_agent_v1/live/agent/status.json"

collector_pid="$(pgrep -f 'target/release/[r]l_live_collector' | head -n 1 || true)"
agent_pid="$(pgrep -f '[p]ython.*-m rl_trader live' | head -n 1 || true)"
if [[ -n "$collector_pid" ]]; then print "Collector: RUNNING PID $collector_pid"; else print "Collector: STOPPED"; fi
if [[ -n "$agent_pid" ]]; then print "Agent: RUNNING PID $agent_pid"; else print "Agent: STOPPED"; fi

if [[ -f "$DB" ]]; then
    sqlite3 -header -column "$DB" "
        SELECT
          (SELECT COUNT(*) FROM rl_graduates) AS graduates,
          (SELECT COUNT(*) FROM rl_gate_snapshots) AS gates,
          (SELECT COUNT(*) FROM rl_campaigns) AS campaigns,
          (SELECT COUNT(*) FROM rl_campaigns WHERE status='active') AS active,
          (SELECT COUNT(*) FROM rl_campaigns WHERE status='retired') AS retired,
          (SELECT COUNT(*) FROM rl_swaps) AS swaps;
    "
fi

if [[ -f "$AGENT_STATUS" ]]; then
    jq '{updated_at,agent_active_campaigns,replay_episodes,max_replay_decisions,optimizer_step,device,epsilon_for_next_campaign,quarantined_active_campaigns}' "$AGENT_STATUS"
fi
