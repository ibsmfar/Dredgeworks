from __future__ import annotations

import json
import sqlite3
import statistics
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


EASTERN = ZoneInfo("America/Toronto")


def _money(value: float) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}${abs(value):,.2f}"


def _percent(value: float) -> str:
    return f"{value:+.2f}%"


def _time(timestamp_ms: int | None) -> str:
    if timestamp_ms is None:
        return "-"
    return datetime.fromtimestamp(timestamp_ms / 1_000, timezone.utc).astimezone(EASTERN).strftime(
        "%b %d %I:%M:%S %p %Z"
    )


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _action_rows(action_dir: Path) -> list[dict]:
    rows: list[dict] = []
    if not action_dir.exists():
        return rows
    for path in action_dir.glob("*.jsonl"):
        for line in path.read_text().splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            row.setdefault("event", "decision")
            rows.append(row)
    return rows


def _evaluation_rows(evaluation_dir: Path) -> list[dict]:
    rows: list[dict] = []
    if not evaluation_dir.exists():
        return rows
    for path in evaluation_dir.glob("*.json"):
        row = _load_json(path)
        if row.get("evaluation_version") == "forward-greedy-v1":
            rows.append(row)
    return rows


def render_status(collector_db: Path, agent_root: Path, recent: int = 10) -> str:
    agent_status = _load_json(agent_root / "status.json")
    actions = _action_rows(agent_root / "actions")
    evaluations = _evaluation_rows(agent_root / "evaluations")
    statuses: dict[str, str] = {}
    campaign_rows: list[sqlite3.Row] = []
    if collector_db.exists():
        connection = sqlite3.connect(f"file:{collector_db.resolve()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        campaign_rows = list(connection.execute(
            "SELECT campaign_id,mint,source,status,activated_at,retired_at,retirement_reason "
            "FROM rl_campaigns ORDER BY activated_at"
        ))
        statuses = {row["campaign_id"]: row["status"] for row in campaign_rows}
        gate_count = connection.execute("SELECT COUNT(*) FROM rl_gate_snapshots").fetchone()[0]
        graduate_count = connection.execute("SELECT COUNT(*) FROM rl_graduates").fetchone()[0]
        swap_count = connection.execute(
            "SELECT COUNT(*) FROM rl_swaps s JOIN rl_campaigns c USING(campaign_id) "
            "WHERE c.status IN ('active','retired')"
        ).fetchone()[0]
        latest_heartbeat = connection.execute(
            "SELECT MAX(observed_second) FROM rl_heartbeats"
        ).fetchone()[0]
        connection.close()
    else:
        gate_count = graduate_count = swap_count = 0
        latest_heartbeat = None

    valid_ids = {campaign_id for campaign_id, status in statuses.items() if status in {"active", "retired"}}
    invalid_ids = set(statuses) - valid_ids
    quarantined = agent_status.get("quarantined_active_campaigns", {})
    quarantined_ids = set(quarantined)
    active = agent_status.get("active_campaigns", [])
    active_ids = {row.get("campaign_id") for row in active}
    completed_ids = {
        row.get("campaign_id") for row in actions
        if row.get("event") == "retired" and row.get("campaign_id") in valid_ids
    }
    # Only show decisions belonging to a currently live policy session or a
    # policy episode that reached a valid terminal record. Interrupted,
    # quarantined, and retroactively reconstructed action logs are audit
    # artifacts, not live-agent performance.
    reportable_ids = (active_ids | completed_ids) - quarantined_ids
    valid_actions = [row for row in actions if row.get("campaign_id") in reportable_ids]
    decisions = [row for row in valid_actions if row.get("event") == "decision"]
    completed = [row for row in valid_actions if row.get("event") == "retired"]
    action_ids = {
        row.get("campaign_id") for row in actions if row.get("event") == "decision"
    }
    excluded_ids = invalid_ids | quarantined_ids | (action_ids - reportable_ids)
    traded = {
        row["campaign_id"] for row in decisions
        if row.get("filled") and float(row.get("requested_exposure", 0.0)) > 0
    }

    lines = ["RL COIN AGENT — LIVE PAPER", "=" * 72]
    now = datetime.now(timezone.utc)
    collector_age = now.timestamp() - latest_heartbeat if latest_heartbeat else float("inf")
    try:
        agent_updated = datetime.fromisoformat(agent_status["updated_at"])
        agent_age = (now - agent_updated.astimezone(timezone.utc)).total_seconds()
    except (KeyError, ValueError):
        agent_age = float("inf")
    lines.append(
        f"Collector: {'HEALTHY' if collector_age <= 5 else 'STALE'} ({collector_age:.0f}s)  |  "
        f"Agent: {'HEALTHY' if agent_age <= 5 else 'STALE'} ({agent_age:.0f}s)"
    )
    lines.append(
        f"Updated: {agent_status.get('updated_at', 'no agent status')}  |  Device: "
        f"{agent_status.get('device', '-')}  |  Optimizer steps: {agent_status.get('optimizer_step', 0)}"
    )
    lines.append(
        f"Radar gates: {gate_count:,}  |  Graduates tracked: {graduate_count:,}  |  "
        f"Campaigns: {len(valid_ids):,}  |  Decoded swaps: {swap_count:,}"
    )
    lines.append(
        f"Coins actually exposed: {len(traded):,}  |  Completed: {len(completed):,}  |  "
        f"Replay: {agent_status.get('replay_campaigns', 0):,} campaigns / "
        f"{agent_status.get('replay_episodes', 0):,} paths  |  "
        f"Excluded interrupted/test campaigns: {len(excluded_ids):,}"
    )
    lines.append(
        f"Training budget: {agent_status.get('optimizer_step', 0):,} / "
        f"{agent_status.get('training_target_steps', 0):,} steps  |  "
        f"Remaining: {agent_status.get('training_steps_remaining', 0):,}"
    )
    lines.append(
        "All completed live paths (includes legacy exploration): "
        f"{_money(len(completed) * 500.0)} start → "
        f"{_money(sum(float(row.get('final_equity_usd', 500.0)) for row in completed))} final  |  "
        f"PnL {_money(sum(float(row.get('pnl_usd', 0.0)) for row in completed))}"
    )
    lines.append("Note: each campaign has its own $500 account; this is not yet one shared bankroll.")

    lines.extend(["", f"HONEST FORWARD GREEDY RESULTS ({len(evaluations)})"])
    if not evaluations:
        lines.append("  None yet — older epsilon-random outcomes are training evidence, not this test.")
    else:
        policy_returns = [float(row["policy"]["return_pct"]) for row in evaluations]
        full_returns = [
            float(row["baselines"]["fixed-100"]["return_pct"]) for row in evaluations
        ]
        drawdowns = [float(row["policy"]["maximum_drawdown_pct"]) for row in evaluations]
        mean_edge_over_full = statistics.fmean(
            policy - full for policy, full in zip(policy_returns, full_returns)
        )
        wins = sum(value > 0 for value in policy_returns)
        lines.append(
            f"  Mean {_percent(statistics.fmean(policy_returns))}  |  "
            f"Median {_percent(statistics.median(policy_returns))}  |  "
            f"Winning campaigns {wins}/{len(evaluations)}"
        )
        lines.append(
            f"  Mean max drawdown {_percent(statistics.fmean(drawdowns))}  |  "
            f"Edge vs always-100% {_percent(mean_edge_over_full)}"
        )
        for row in sorted(evaluations, key=lambda item: int(item["ended_at_ms"]), reverse=True)[:recent]:
            policy = row["policy"]
            full = row["baselines"]["fixed-100"]
            lines.append(
                f"  {row['mint']}  policy {_percent(float(policy['return_pct']))}  |  "
                f"always-100% {_percent(float(full['return_pct']))}  |  "
                f"drawdown {_percent(float(policy['maximum_drawdown_pct']))}"
            )

    lines.extend(["", f"ACTIVE CAMPAIGNS — PENDING, NOT YET TRAINING ({len(active)})"])
    if not active:
        lines.append("  None — waiting for the funnel.")
    else:
        for row in active:
            lines.append(
                f"  {row['mint']}  |  {_money(float(row['equity_usd']))}  "
                f"({_percent(float(row['return_pct']))})  |  exposure "
                f"{float(row['actual_exposure_pct']):.0f}%  |  decisions {row['decisions']}"
            )
            lines.append(
                f"    source {row['source']}  |  activated {_time(row['activated_at_ms'])}  |  "
                f"policy {row['policy_version']}  |  mode {row.get('selection_mode', 'legacy')}"
            )

    recent_decisions = sorted(decisions, key=lambda row: int(row.get("timestamp_ms", 0)), reverse=True)[:recent]
    lines.extend(["", f"RECENT DECISIONS ({len(recent_decisions)})"])
    if not recent_decisions:
        lines.append("  None yet.")
    else:
        for row in recent_decisions:
            lines.append(
                f"  {_time(int(row['timestamp_ms']))}  {str(row['campaign_id']).split('-')[0]}  "
                f"target {float(row['requested_exposure']) * 100:.0f}%  "
                f"{'FILLED' if row.get('filled') else 'UNFILLED'}  "
                f"{row.get('selection_mode', 'legacy')}  equity {_money(float(row['equity_usd']))}"
            )

    lines.extend(["", f"COMPLETED RESULTS ({len(completed)})"])
    if not completed:
        lines.append("  None yet.")
    else:
        for row in sorted(completed, key=lambda item: int(item["timestamp_ms"]), reverse=True)[:recent]:
            lines.append(
                f"  {str(row['campaign_id']).split('-')[0]}  final "
                f"{_money(float(row['final_equity_usd']))}  PnL {_money(float(row['pnl_usd']))}  "
                f"({_percent(float(row['return_pct']))})  decisions {row['decisions']}  "
                f"mode {row.get('selection_mode', 'legacy')}"
            )

    if quarantined:
        lines.extend(["", "QUARANTINED"])
        lines.extend(f"  {campaign}: {reason}" for campaign, reason in quarantined.items())
    return "\n".join(lines)
