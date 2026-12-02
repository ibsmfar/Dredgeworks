"""Per-entry lifecycle with globally serialized reservations and idempotent fills.

Network workers return facts through these methods. A timeout in transport is
UNKNOWN, never FAILED. Unknown buys retain capital; unknown sells retain tokens.
"""

import copy
from enum import Enum
import math
import time
import uuid

from .config import Settings


class JournalFailure(RuntimeError):
    pass


class OrderState(str, Enum):
    BUY_RESERVED = "BUY_RESERVED"
    BUY_SUBMITTED = "BUY_SUBMITTED"
    BUY_UNKNOWN = "BUY_UNKNOWN"
    BUY_FAILED = "BUY_FAILED"
    OPEN = "OPEN"
    EXIT_REQUIRED = "EXIT_REQUIRED"
    SELL_RESERVED = "SELL_RESERVED"
    SELL_SUBMITTED = "SELL_SUBMITTED"
    SELL_UNKNOWN = "SELL_UNKNOWN"
    CLOSED = "CLOSED"


OPEN = (
    OrderState.BUY_RESERVED.value,
    OrderState.BUY_SUBMITTED.value,
    OrderState.BUY_UNKNOWN.value,
    OrderState.OPEN.value,
    OrderState.EXIT_REQUIRED.value,
    OrderState.SELL_RESERVED.value,
    OrderState.SELL_SUBMITTED.value,
    OrderState.SELL_UNKNOWN.value,
)

EXITING = (
    OrderState.EXIT_REQUIRED.value,
    OrderState.SELL_RESERVED.value,
    OrderState.SELL_SUBMITTED.value,
    OrderState.SELL_UNKNOWN.value,
)


class Engine:
    def __init__(self, ledger, settings=None):
        self.ledger = ledger
        self.settings = settings or Settings()
        self.state = ledger.load()
        self._last_committed = copy.deepcopy(self.state)
        # Reconcile chain state before enabling after restart.
        self.entries_enabled = False

    def initialize(self, balance_lamports, wallet_address, mode):
        if self.state:
            if self.state["wallet"] != wallet_address or self.state["mode"] != mode:
                raise ValueError("Ledger wallet/mode mismatch")
            # NEVER reset budgets at restart or after a deposit.
            return

        if not isinstance(balance_lamports, int) or balance_lamports <= 0:
            raise ValueError("Invalid balance")

        budget = balance_lamports // 2
        trading = budget * 2 // 3
        self.state = {
            "wallet": wallet_address,
            "mode": mode,
            "initial_balance": balance_lamports,
            "protected_lamports": balance_lamports - budget,
            "trading_initial": trading,
            "cash": trading,
            "fee_initial": budget - trading,
            "fees_available": budget - trading,
            "fees_reserved": 0,
            "fees_spent": 0,
            "setup_locked": 0,
            "positions": {},
            "seen_signals": {},
            "attempts": {},
            "skips": {},
            "alerts": [],
            "gross_pnl_lamports": 0,
            "realized_net_pnl_usd": 0.0,
            "created": time.time(),
        }
        self._save(
            "initialized",
            {
                "budget_lamports": budget,
                "protected_lamports": balance_lamports - budget,
            },
        )

    def apply_wallet23_plan(self, balance_lamports, usd_per_sol):
        """Explicit operator opt-in; one-time reallocation, never a restart top-up."""
        state = self.state
        if (
            self.settings.position_usd,
            self.settings.cap_usd,
            self.settings.max_positions,
        ) != (1.0, 23.0, 23):
            raise ValueError("Wallet23 settings mismatch")
        if state.get("capital_plan") == "wallet23_v1":
            return
        if any(pos["state"] in OPEN for pos in state["positions"].values()) or any(
            not attempt["resolved"] for attempt in state["attempts"].values()
        ):
            raise ValueError("Capital reallocation requires flat reconciled ledger")
        if (
            type(balance_lamports) is not int
            or balance_lamports <= 0
            or not math.isfinite(usd_per_sol)
            or usd_per_sol <= 0
        ):
            raise ValueError("Invalid funding observation")

        trading = math.ceil(23 / usd_per_sol * 1e9)
        fees = balance_lamports - trading
        if fees < 2 * self.settings.max_fee_lamports:
            raise ValueError("Wallet cannot fund 23 dollars plus transaction fees")

        previous = {
            key: state.get(key)
            for key in (
                "protected_lamports",
                "trading_initial",
                "cash",
                "fee_initial",
                "fees_available",
                "fee_deficit_lamports",
            )
        }
        state.update(
            protected_lamports=0,
            cash=trading,
            trading_initial=trading - state["gross_pnl_lamports"],
            fees_available=fees,
            fee_initial=fees + state["fees_spent"] + state["setup_locked"],
            fee_deficit_lamports=0,
            capital_plan="wallet23_v1",
            capital_plan_fx=usd_per_sol,
            capital_plan_balance=balance_lamports,
        )
        self._save(
            "capital_plan_applied",
            {
                "plan": "wallet23_v1",
                "previous": previous,
                "balance_lamports": balance_lamports,
                "usd_per_sol": usd_per_sol,
                "trading_lamports": trading,
                "fee_lamports": fees,
                "position_usd": 1,
                "cap_usd": 23,
            },
        )

    def _save(self, kind, details):
        self.check()
        try:
            self.ledger.commit(self.state, kind, details)
        except Exception:
            if self._last_committed is not None and self.state is not None:
                self.state.clear()
                self.state.update(copy.deepcopy(self._last_committed))
            else:
                self.state = copy.deepcopy(self._last_committed)
            self.entries_enabled = False
            raise JournalFailure("Durable order journal unavailable") from None
        self._last_committed = copy.deepcopy(self.state)

    def check(self):
        state = self.state
        for key in (
            "cash",
            "fees_available",
            "fees_reserved",
            "fees_spent",
            "setup_locked",
        ):
            if state[key] < 0:
                raise AssertionError("Negative " + key)

        live = [pos for pos in state["positions"].values() if pos["state"] in OPEN]
        if len(live) > self.settings.max_positions:
            raise AssertionError("Open position count exceeds max_positions")
        if sum(pos["commit_usd"] for pos in live) > self.settings.cap_usd + 1e-9:
            raise AssertionError("Committed USD exceeds cap_usd")
        if state["fees_available"] + state["fees_reserved"] + state[
            "fees_spent"
        ] + state["setup_locked"] != state["fee_initial"] + state.get(
            "fee_deficit_lamports", 0
        ):
            raise AssertionError("Fee budget conservation invariant violated")
        if (
            state["cash"] + sum(pos["cost_lamports"] for pos in live)
            != state["trading_initial"] + state["gross_pnl_lamports"]
        ):
            raise AssertionError("Trading cash conservation invariant violated")

    def skip(self, reason):
        skips = self.state["skips"]
        skips[reason] = skips.get(reason, 0) + 1
        self._save("skipped", {"reason": reason})
        return None

    def available_fee_funds(self):
        # Historical overruns are already-paid costs, not a permanent stop flag.
        return max(
            0,
            self.state["fees_available"] - self.state.get("fee_deficit_lamports", 0),
        )

    def reserve_buy(
        self, signal, mint, usd_per_sol, reference_price, received_at, now=None
    ):
        now = time.time() if now is None else now
        state = self.state
        if state.get("entry_window_closed") or (
            state.get("entry_deadline") is not None and now >= state["entry_deadline"]
        ):
            self.entries_enabled = False
            return self.skip("entry_window_closed")
        if not self.entries_enabled:
            return self.skip("entries_disabled")
        if not all(math.isfinite(x) and x > 0 for x in (usd_per_sol, reference_price)):
            return self.skip("invalid_price")
        if (
            now - received_at < 0
            or now - received_at > self.settings.max_signal_age_seconds
        ):
            return self.skip("stale_signal")
        if signal in state["seen_signals"]:
            return self.skip("duplicate_signal")

        # Mark all considered signals, including capacity misses, to prevent delayed replay entries.
        state["seen_signals"][signal] = now
        live = [pos for pos in state["positions"].values() if pos["state"] in OPEN]
        if any(pos["mint"] == mint and pos["state"] in EXITING for pos in live):
            return self.skip("exit_priority")
        if (
            len(live) >= self.settings.max_positions
            or sum(pos["commit_usd"] for pos in live) + self.settings.position_usd
            > self.settings.cap_usd + 1e-9
        ):
            return self.skip("capacity")

        amount = int(self.settings.position_usd / usd_per_sol * 1e9)
        if amount <= 0 or state["cash"] < amount:
            return self.skip("cash")

        fee = self.settings.max_fee_lamports or 0
        # Only network fees are reserved at signal time; setup is measured later.
        if self.available_fee_funds() < 2 * fee:
            return self.skip("fee_budget")

        state["fees_available"] -= 2 * fee
        state["fees_reserved"] += 2 * fee
        state["cash"] -= amount
        position_id = uuid.uuid4().hex
        position = {
            "id": position_id,
            "signal": signal,
            "mint": mint,
            "state": OrderState.BUY_RESERVED.value,
            "cost_lamports": amount,
            "commit_usd": self.settings.position_usd,
            "tokens": 0,
            "fee_reserve": 2 * fee,
            "protected_lamports": state["protected_lamports"],
            "signal_price": reference_price,
            "signal_received_at": received_at,
            "signal_usd_per_sol": usd_per_sol,
            "entry_at": None,
            "entry_price": None,
            "entry_usd_per_sol": None,
            "exit_reason": None,
            "attempt": None,
        }
        state["positions"][position_id] = position
        self._save("buy_reserved", position)
        return position_id

    def reserve_costs(self, id, setup=0, side="buy"):
        position = self.state["positions"][id]
        if type(setup) is not int or setup < 0:
            raise ValueError("Invalid setup cost")

        required = setup + (self.settings.max_fee_lamports or 0) * (
            2 if side == "buy" else 1
        )
        short = max(0, required - position["fee_reserve"])
        if short > self.available_fee_funds():
            if side == "sell":
                self.entries_enabled = False
                self.alert("fee_budget_insufficient_for_exit")
            return False

        if short:
            self.state["fees_available"] -= short
            self.state["fees_reserved"] += short
            position["fee_reserve"] += short
            self._save(
                "measured_cost_reserved",
                {"position": id, "lamports": short, "side": side},
            )
        return True

    def reserve_exit_fee(self, id):
        return self.reserve_costs(id, side="sell")

    def prepared(self, id, side, signature, raw_transaction, last_valid_height, quote):
        position = self.state["positions"][id]
        allowed = (
            (OrderState.BUY_RESERVED.value,)
            if side == "buy"
            else (OrderState.EXIT_REQUIRED.value,)
        )
        if position["state"] not in allowed:
            raise ValueError("Invalid submission state")
        if signature in self.state["attempts"]:
            raise ValueError("Duplicate attempt signature")

        attempt = {
            "signature": signature,
            "position": id,
            "side": side,
            "wire": raw_transaction,
            "last_valid_height": last_valid_height,
            "quote": quote,
            "prepared_at": time.time(),
            "submitted_at": None,
            "resolved": False,
        }
        self.state["attempts"][signature] = attempt
        position["attempt"] = signature
        position["state"] = (
            OrderState.BUY_SUBMITTED.value
            if side == "buy"
            else OrderState.SELL_SUBMITTED.value
        )
        self._save(
            "prepared",
            {"position": id, "side": side, "signature": signature, "quote": quote},
        )

    def submitted(self, signature):
        attempt = self.state["attempts"][signature]
        attempt["submitted_at"] = time.time()
        self._save("submitted", {"signature": signature, "at": attempt["submitted_at"]})

    def unknown(self, signature):
        attempt = self.state["attempts"][signature]
        if attempt["resolved"]:
            return
        position = self.state["positions"][attempt["position"]]
        position["state"] = (
            OrderState.BUY_UNKNOWN.value
            if attempt["side"] == "buy"
            else OrderState.SELL_UNKNOWN.value
        )
        self._save("outcome_unknown", {"signature": signature})

    def _fees(self, position, fee, setup):
        if fee < 0 or setup < 0 or fee + setup > position["fee_reserve"]:
            raise ValueError("Fee/setup exceeds reserved allowance; reconcile manually")
        self.state["fees_reserved"] -= fee + setup
        position["fee_reserve"] -= fee + setup
        self.state["fees_spent"] += fee
        self.state["setup_locked"] += setup

    def _release_fees(self, position):
        self.state["fees_available"] += position["fee_reserve"]
        self.state["fees_reserved"] -= position["fee_reserve"]
        position["fee_reserve"] = 0

    def failed(self, signature, fee=0, proven=False):
        if not proven:
            raise ValueError("Uncertainty must not release reservations")
        attempt = self.state["attempts"][signature]
        if attempt["resolved"]:
            return

        position = self.state["positions"][attempt["position"]]
        self._fees(position, fee, 0)
        attempt["resolved"] = True
        position["attempt"] = None
        if attempt["side"] == "buy":
            self.state["cash"] += position["cost_lamports"]
            position["state"] = OrderState.BUY_FAILED.value
            self._release_fees(position)
        else:
            position["state"] = OrderState.EXIT_REQUIRED.value
        self._save("failed", {"signature": signature, "fee_lamports": fee})

    def cancel_unsent(self, id, reason="unspecified"):
        position = self.state["positions"][id]
        if position["state"] != OrderState.BUY_RESERVED.value or position["attempt"]:
            raise ValueError("Cannot cancel a possibly submitted order")
        self.state["cash"] += position["cost_lamports"]
        position["state"] = OrderState.BUY_FAILED.value
        self._release_fees(position)
        self._save("unsent_cancelled", {"position": id, "reason": reason})

    def fill(
        self,
        signature,
        tokens,
        quote_lamports,
        fee,
        setup,
        at,
        usd_per_sol,
        measurements=None,
    ):
        attempt = self.state["attempts"][signature]
        if attempt["resolved"]:
            return

        position = self.state["positions"][attempt["position"]]
        if (
            not isinstance(tokens, int)
            or tokens <= 0
            or quote_lamports < 0
            or not math.isfinite(usd_per_sol)
            or usd_per_sol <= 0
        ):
            raise ValueError("Invalid actual fill")
        if attempt["side"] == "buy" and quote_lamports > position["cost_lamports"]:
            raise ValueError("Buy exceeds reservation")
        if attempt["side"] == "sell" and tokens != position["tokens"]:
            raise ValueError("Partial/unexpected sale requires reconciliation")

        # A finalized receipt is a fact, not a new spending request. Never lose
        # real inventory because a preflight estimate was too small. Preserve
        # already-reserved exit fees and explicitly record any incurred deficit.
        if type(fee) is not int or type(setup) is not int or fee < 0 or setup < 0:
            raise ValueError("Invalid actual costs")

        retain = (
            min(position["fee_reserve"], self.settings.max_fee_lamports or 0)
            if attempt["side"] == "buy"
            else 0
        )
        short = max(0, fee + setup + retain - position["fee_reserve"])
        funded = min(short, self.available_fee_funds())
        deficit = short - funded
        self.state["fees_available"] -= funded
        self.state["fees_reserved"] += short
        position["fee_reserve"] += short
        if deficit:
            self.state["fee_deficit_lamports"] = (
                self.state.get("fee_deficit_lamports", 0) + deficit
            )

        self._fees(position, fee, setup)
        attempt["resolved"] = True
        attempt["landed_at"] = at
        position["attempt"] = None

        if attempt["side"] == "buy":
            self.state["cash"] += position["cost_lamports"] - quote_lamports
            position.update(
                state=OrderState.OPEN.value,
                tokens=tokens,
                cost_lamports=quote_lamports,
                entry_at=at,
                entry_price=quote_lamports / tokens,
                entry_usd_per_sol=usd_per_sol,
                buy_fee_lamports=fee,
            )
        else:
            pnl = quote_lamports - position["cost_lamports"]
            self.state["cash"] += quote_lamports
            self.state["gross_pnl_lamports"] += pnl
            position.update(
                state=OrderState.CLOSED.value,
                tokens=0,
                exit_at=at,
                exit_lamports=quote_lamports,
                gross_pnl_lamports=pnl,
            )
            self._release_fees(position)

        self._save(
            "fill",
            {
                "signature": signature,
                "position": position["id"],
                "side": attempt["side"],
                "tokens": tokens,
                "quote_lamports": quote_lamports,
                "fee_lamports": fee,
                "setup_lamports": setup,
                "usd_per_sol": usd_per_sol,
                "at": at,
                "measurements": measurements or {},
            },
        )
        if deficit:
            self.alert("confirmed_fill_fee_deficit")
        if self.state["cash"] == 0 and not any(
            pos["state"] in OPEN for pos in self.state["positions"].values()
        ):
            self.alert("trading_bankroll_exhausted")

    def exits(self, now, marks):
        due = []
        for position in self.state["positions"].values():
            if position["state"] == OrderState.OPEN.value:
                reason = None
                if now - position["entry_at"] >= self.settings.timeout_seconds:
                    reason = "timeout"
                elif position["mint"] in marks:
                    ret = marks[position["mint"]] / position["entry_price"] - 1
                    if ret >= self.settings.take_profit:
                        reason = "take_profit"
                    elif ret <= self.settings.stop_loss:
                        reason = "stop_loss"
                if reason:
                    position["state"] = OrderState.EXIT_REQUIRED.value
                    position["exit_reason"] = reason
                    position["exit_triggered_at"] = now
                    self._save(
                        "exit_triggered",
                        {"position": position["id"], "reason": reason, "at": now},
                    )
            if position["state"] == OrderState.EXIT_REQUIRED.value:
                due.append(position["id"])
        return due

    def alert(self, reason):
        self.state["alerts"].append({"at": time.time(), "reason": reason})
        self._save("alert", {"reason": reason})

    def summary(self):
        state = self.state
        live = [pos for pos in state["positions"].values() if pos["state"] in OPEN]
        return {
            "mode": state["mode"],
            "cash_lamports": state["cash"],
            "protected_lamports": state["protected_lamports"],
            "committed_usd": sum(pos["commit_usd"] for pos in live),
            "positions": len(live),
            "closed": sum(
                pos["state"] == OrderState.CLOSED.value
                for pos in state["positions"].values()
            ),
            "gross_pnl_lamports": state["gross_pnl_lamports"],
            "fees_spent_lamports": state["fees_spent"],
            "fee_budget_remaining_lamports": self.available_fee_funds()
            + state["fees_reserved"],
            "fee_budget_available_lamports": self.available_fee_funds(),
            "fee_deficit_lamports": state.get("fee_deficit_lamports", 0),
            "setup_locked_lamports": state["setup_locked"],
            "skips": state["skips"],
            "alerts": state["alerts"],
        }
