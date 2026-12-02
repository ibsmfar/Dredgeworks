"""Explicit corrected-policy adapter; the legacy launch path is unchanged."""

from .causal_policy import Policy
from .engine import OPEN


class PolicyAdapter:
    def __init__(self, engine, broker, policy=None):
        self.engine, self.broker = engine, broker
        self.policy = policy or Policy()

    def lot(self, p):
        return dict(
            tokens=p["tokens"],
            spent=p["cost_lamports"],
            buy_fee=p["buy_fee_lamports"],
            entry_at=p["entry_at"],
        )

    def admission(self, pool, mint, fx, budget, exclude=None):
        positions = [
            p
            for p in self.engine.state["positions"].values()
            if p["mint"] == mint and p["state"] in OPEN and p["id"] != exclude
        ]
        try:
            snapshot = self.broker.policy_pool(pool)
            return self.policy.admission(
                snapshot,
                budget,
                fx,
                [self.lot(p) for p in positions if p["state"] == "OPEN"],
                any(p["state"] != "OPEN" for p in positions),
                self.engine.settings.max_fee_lamports,
            )
        except (ValueError, KeyError, TypeError, AttributeError):
            return "policy_state_or_costs_unknown"

    def exits(self, now):
        due = []
        for p in self.engine.state["positions"].values():
            if p["state"] == "OPEN":
                reason = (
                    "timeout" if now - p["entry_at"] >= self.policy.timeout else None
                )
                if reason is None:
                    try:
                        reason = self.policy.exit_reason(
                            self.broker.policy_pool(p["pool"]),
                            self.lot(p),
                            now,
                            self.engine.settings.max_fee_lamports,
                        )
                    except (ValueError, KeyError, TypeError, AttributeError):
                        # Do not substitute swap-average marks. An inability to
                        # value owned inventory requests an exit, without
                        # pretending that this exit has landed.
                        reason = "exit_quote_unavailable"
                if reason:
                    p.update(
                        state="EXIT_REQUIRED", exit_reason=reason, exit_triggered_at=now
                    )
                    self.engine._save(
                        "exit_triggered",
                        {
                            "position": p["id"],
                            "reason": reason,
                            "at": now,
                            "policy": "causal_v1_net_liquidation",
                        },
                    )
            if p["state"] == "EXIT_REQUIRED":
                due.append(p["id"])
        return due
