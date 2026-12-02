"""Transaction-ordered offline replay, deliberately separate from old books.

Whole-second arrivals are placed after all chain observations at that timestamp.
That is a stated scenario, not recovered subsecond ordering. Signals always retain
their exact transaction index. Missing execution state blocks a conclusive book.
"""

from collections import Counter
from dataclasses import asdict, dataclass, replace
import heapq
import math

from zeta.execution.causal_policy import Pool, Policy, buy, sell
from zeta.research.execution_aware_v2.cash import CashBook


@dataclass(frozen=True)
class Scenario:
    buy_delay: float = 0.8641496000036729
    sell_delay: float = 0.9009818556034459
    feed_delay: float = 0.0
    fee: int = 10000
    retry_delay: float = 1.0
    max_sell_attempts: int = 3
    impact: str = "epoch_reset"
    # Explicit deterministic stress, not an estimated random failure rate.
    fail_first_sell: bool = False

    def __post_init__(self):
        if (
            not all(
                math.isfinite(x)
                for x in (
                    self.buy_delay,
                    self.sell_delay,
                    self.feed_delay,
                    self.retry_delay,
                )
            )
            or min(self.buy_delay, self.sell_delay, self.retry_delay) <= 0
            or self.feed_delay < 0
            or self.fee < 0
            or self.max_sell_attempts < 1
            or self.impact not in ("epoch_reset", "persistent_delta_stress")
        ):
            raise ValueError("Invalid replay scenario")


class Impact:
    def __init__(self, mode):
        self.mode = mode
        self.index = None
        self.pool = None
        self.base_delta = self.quote_delta = 0
        self.invalid_states = 0
        self.resets_with_impact = 0

    def observe(self, index, pool):
        if self.pool is not None and (self.base_delta or self.quote_delta):
            self.resets_with_impact += 1
        self.index = index
        if self.mode == "epoch_reset":
            self.base_delta = self.quote_delta = 0
        self.pool = (
            None
            if pool is None
            else replace(
                pool,
                base=pool.base + self.base_delta,
                quote=pool.quote + self.quote_delta,
            )
        )
        if self.pool is not None and not self.pool.valid():
            self.pool = None
            self.invalid_states += 1

    def fill_buy(self, budget):
        tokens, spent, deposit = buy(self.pool, budget)
        self.base_delta -= tokens
        self.quote_delta += deposit
        self.pool = replace(
            self.pool, base=self.pool.base - tokens, quote=self.pool.quote + deposit
        )
        return tokens, spent

    def fill_sell(self, tokens):
        proceeds, debit = sell(self.pool, tokens)
        self.base_delta += tokens
        self.quote_delta -= debit
        self.pool = replace(
            self.pool, base=self.pool.base + tokens, quote=self.pool.quote - debit
        )
        return proceeds


def simulate(
    rows,
    tapes,
    signals,
    *,
    scenario=Scenario(),
    policy=Policy(),
    ticket=1.0,
    bank=100.0,
    max_positions=100,
    setup=0,
):
    """signals = (coin index, exact tape state index), in any input order.

    No prediction fitting, wallet access, file writes, source discovery or RPC.
    Tape valid flags and start/end coverage must be verified by the caller.
    """
    if (
        not rows
        or len(rows) != len(tapes)
        or min(ticket, bank, max_positions) <= 0
        or setup < 0
    ):
        raise ValueError("Invalid scope/capital")
    if not all(math.isfinite(x) for x in (ticket, bank)):
        raise ValueError("Nonfinite capital")
    fx = float(tapes[min(range(len(rows)), key=lambda i: rows[i]["start"])]["fx"])
    if fx <= 0 or not math.isfinite(fx):
        raise ValueError("Invalid FX")
    book = CashBook(round(bank * 1e9 / fx), round(bank * 1e6))
    world = [Impact(scenario.impact) for _ in rows]
    calls = set()
    for ci, state in signals:
        if not 0 <= ci < len(rows) or not 0 <= state < len(tapes[ci]["times"]):
            raise ValueError("Signal outside tape")
        if (ci, state) in calls:
            raise ValueError("Duplicate signal origin")
        calls.add((ci, state))
    positions = {}
    records = []
    counts = Counter()
    unknown = []
    created = set()
    events = []
    serial = 0
    lot_serial = 0
    stopped = False

    def push(t, phase, ci, state, kind, data=None):
        nonlocal serial
        serial += 1
        heapq.heappush(
            events, (float(t), phase, rows[ci]["mint"], state, serial, ci, kind, data)
        )

    def tape_pool(ci, index):
        z = tapes[ci]
        return Pool(*map(int, z["pools"][index])) if z["valid"][index] else None

    def schedule_state(ci, index):
        if index < len(tapes[ci]["times"]):
            push(rows[ci]["start"] + tapes[ci]["times"][index], 0, ci, index, "chain")

    for ci, z in enumerate(tapes):
        ts = z["times"]
        if len(ts) != len(z["pools"]) or len(ts) != len(z["valid"]) or len(ts) == 0:
            raise ValueError("Invalid tape dimensions")
        if (
            any(b < a for a, b in zip(ts, ts[1:]))
            or ts[0] < 0
            or rows[ci]["start"] + ts[-1] >= rows[ci]["end"]
        ):
            raise ValueError("Invalid tape order/coverage")
        if not math.isfinite(z["fx"]) or z["fx"] <= 0:
            raise ValueError("Invalid coin FX")
        schedule_state(ci, 0)

    def owned(ci):
        return [p for p in positions.values() if p["coin"] == ci]

    def incomplete(t, ci, reason):
        nonlocal stopped
        stopped = True
        unknown.append(dict(at=t, coin=ci, reason=reason))

    def submit_exit(t, p, reason, trigger_pool=None):
        if p["state"] != "open":
            return
        if book.available < scenario.fee:
            # Already reserved exit fee is available for the first attempt.
            if book.lots[p["lot"]].exit_fee < scenario.fee:
                incomplete(t, p["coin"], "insufficient_exit_fee")
                return
        p["state"] = "selling"
        p["reason"] = reason
        p.setdefault("trigger_at", t)
        if "trigger_pool" not in p:
            q = trigger_pool if trigger_pool is not None else world[p["coin"]].pool
            p["trigger_pool"] = asdict(q) if q is not None else None
        p["sell_attempts"] += 1
        push(t + scenario.sell_delay, 1, p["coin"], -1, "sell", p["lot"])

    def observation(t, ci, index):
        nonlocal lot_serial
        w = world[ci]
        # With delayed feeds, never replace this delivered snapshot with a newer
        # chain state. Same-epoch own fills may already be known to the caller.
        p = w.pool if w.index == index else tape_pool(ci, index)
        current = owned(ci)
        if p is None:
            if current:
                incomplete(t, ci, "unknown_observed_pool_with_exposure")
            counts["unknown_observation"] += 1
            return
        check_positions(t, ci, p)
        if (ci, index) not in calls or stopped:
            return
        counts["signals"] += 1
        # Deterministic cutoff based on the known recording window, not last swap.
        if (
            t + scenario.buy_delay + policy.timeout + scenario.sell_delay
            >= rows[ci]["end"]
        ):
            counts["skip_coverage_boundary"] += 1
            return
        if len(positions) >= max_positions:
            counts["skip_capacity"] += 1
            return
        budget = round(ticket * 1e9 / tapes[ci]["fx"])
        try:
            reason = policy.admission(
                p,
                budget,
                tapes[ci]["fx"],
                [a for a in current if a["state"] == "open"],
                any(a["state"] != "open" for a in current),
                scenario.fee,
            )
            if reason:
                counts["skip_" + reason] += 1
                return
            quoted, _, _ = buy(p, budget)
        except ValueError:
            counts["skip_nonfillable_quote"] += 1
            return
        lot_serial += 1
        deposit = setup if ci not in created else 0
        admission = book.reserve(
            lot_serial, budget, round(ticket * 1e6), scenario.fee, scenario.fee, deposit
        )
        if admission != "admitted":
            counts["skip_" + admission] += 1
            return
        positions[lot_serial] = dict(
            lot=lot_serial,
            coin=ci,
            origin=index,
            state="buying",
            submitted_at=t,
            budget=budget,
            quoted=quoted,
            setup=deposit,
            buy_fee=scenario.fee,
            sell_attempts=0,
            failed_exit_fees=0,
        )
        positions[lot_serial]["decision_pool"] = asdict(p)
        counts["submitted_buys"] += 1
        push(t + scenario.buy_delay, 1, ci, -1, "buy", lot_serial)

    def check_positions(t, ci, p):
        for lot in owned(ci):
            if lot["state"] == "open":
                try:
                    reason = policy.exit_reason(p, lot, t, scenario.fee)
                except ValueError:
                    # Cannot quote liquidation; attempt an exit rather than
                    # silently hold a stale mark until a hypothetical recovery.
                    reason = "unfillable_exit_quote"
                if reason:
                    submit_exit(t, lot, reason, p)

    while events and not stopped:
        t, phase, mint, index, seq, ci, kind, data = heapq.heappop(events)
        if t >= rows[ci]["end"]:
            if owned(ci):
                incomplete(t, ci, "coverage_ended_with_exposure")
            continue
        if kind == "chain":
            world[ci].observe(index, tape_pool(ci, index))
            schedule_state(ci, index + 1)
            if scenario.feed_delay:
                push(t + scenario.feed_delay, 2, ci, index, "observation")
            else:
                observation(t, ci, index)
        elif kind == "observation":
            observation(t, ci, index)
        elif kind == "timeout":
            lot = positions.get(data)
            if lot is not None:
                submit_exit(t, lot, "timeout")
        elif kind == "retry":
            lot = positions.get(data)
            if lot is not None and lot["state"] == "retry_wait":
                lot["state"] = "open"
                submit_exit(t, lot, lot["reason"])
        elif kind == "buy":
            lot = positions[data]
            w = world[ci]
            if w.pool is None:
                incomplete(t, ci, "unknown_buy_execution_state")
                continue
            lot["entry_pool_before"] = asdict(w.pool)
            lot["entry_state"] = w.index
            try:
                tokens, _, _ = buy(w.pool, lot["budget"])
                filled = (
                    tokens >= lot["quoted"] * (10000 - policy.buy_slippage_bps) // 10000
                )
            except ValueError:
                filled = False
            if not filled:
                book.resolve_buy(data, filled=False)
                records.append(
                    dict(lot, status="failed_buy", net_lamports=-scenario.fee)
                )
                del positions[data]
                counts["failed_buys"] += 1
            else:
                # No arrival-time liquidity/profit/impact veto: only the encoded
                # minimum output and pool arithmetic can reject a submitted buy.
                tokens, spent = w.fill_buy(lot["budget"])
                book.resolve_buy(
                    data, filled=True, spent=spent, setup_paid=lot["setup"]
                )
                created.add(ci)
                lot.update(
                    state="open",
                    tokens=tokens,
                    spent=spent,
                    entry_at=t,
                    entry_pool_after=asdict(w.pool),
                )
                counts["filled_buys"] += 1
                push(t + policy.timeout, 1, ci, -1, "timeout", data)
                check_positions(t, ci, w.pool)
        elif kind == "sell":
            lot = positions[data]
            w = world[ci]
            if w.pool is None:
                incomplete(t, ci, "unknown_sell_execution_state")
                continue
            try:
                if scenario.fail_first_sell and lot["sell_attempts"] == 1:
                    raise ValueError("Explicit failed-first-sell stress")
                lot["exit_pool_before"] = asdict(w.pool)
                lot["exit_state"] = w.index
                proceeds = w.fill_sell(lot["tokens"])
            except ValueError:
                book.resolve_sell(data, filled=False, fee=scenario.fee)
                lot["failed_exit_fees"] += scenario.fee
                counts["failed_sells"] += 1
                if lot["sell_attempts"] >= scenario.max_sell_attempts:
                    incomplete(t, ci, "exit_attempt_limit_inventory_retained")
                elif book.available < 0:
                    incomplete(t, ci, "exit_retry_fee_not_funded")
                else:
                    lot["state"] = "retry_wait"
                    push(t + scenario.retry_delay, 1, ci, -1, "retry", data)
            else:
                book.resolve_sell(
                    data, filled=True, proceeds=proceeds, fee=scenario.fee
                )
                net = (
                    proceeds
                    - lot["spent"]
                    - lot["buy_fee"]
                    - scenario.fee
                    - lot["failed_exit_fees"]
                )
                records.append(
                    dict(
                        lot,
                        status="closed",
                        exit_at=t,
                        proceeds=proceeds,
                        net_lamports=net,
                    )
                )
                del positions[data]
                counts["closed"] += 1
                check_positions(t, ci, w.pool)
        assert book.reconcile() and book.cash >= 0
        if not stopped:
            assert book.available >= 0
    if positions and not unknown:
        unknown.append(dict(reason="remaining_inventory_or_pending_orders"))
    complete = not positions and not unknown
    closed = [r for r in records if r["status"] == "closed"]
    if complete:
        assert sum(r["net_lamports"] for r in records) == book.realized
    return dict(
        complete=complete,
        counts=dict(counts),
        unknown=unknown,
        unresolved=list(positions.values()),
        records=records,
        realized_lamports=book.realized,
        ending_cash_lamports=book.cash,
        setup_locked_lamports=book.deposits,
        fees_lamports=book.fees,
        net_usd_fixed_fx=book.realized * fx / 1e9 if complete else None,
        win_rate=sum(r["net_lamports"] > 0 for r in closed) / len(closed)
        if closed
        else None,
        impact_resets=sum(w.resets_with_impact for w in world),
        invalid_counterfactual_states=sum(w.invalid_states for w in world),
    )
