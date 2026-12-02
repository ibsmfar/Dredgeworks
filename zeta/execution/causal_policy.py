"""Pure, versioned policy shared by corrected replay and execution adapters.

No wallet, network, research imports, or defaults that enable live execution.
Pool quote is physical vault balance; locked fee balances are not sellable cash.
"""

from dataclasses import dataclass, replace
import math


@dataclass(frozen=True)
class Pool:
    base: int
    quote: int
    virtual: int
    lp: int
    protocol: int
    creator: int
    cashback: int
    locked_quote: int = 0

    @property
    def reserve(self):
        return self.quote + self.virtual

    @property
    def rates(self):
        return self.lp, self.protocol, self.creator, self.cashback

    def valid(self):
        # PumpSwap subtracts retained fees from signed virtual reserves. Negative
        # virtual alone is valid; the effective quote reserve must stay positive.
        return (
            self.base > 0
            and 0 <= self.locked_quote <= self.quote
            and self.reserve > 0
            and all(0 <= r <= 10000 for r in self.rates)
            and sum(self.rates) < 10000
        )


def fee(amount, bps):
    return (amount * bps + 9999) // 10000


def buy(pool, budget):
    if not pool.valid() or budget <= 0:
        raise ValueError("Unknown or unfillable buy")
    net = budget * 10000 // (10000 + sum(pool.rates))
    net -= max(0, net + sum(fee(net, r) for r in pool.rates) - budget)
    if net <= 1:
        raise ValueError("Dust buy")
    tokens = pool.base * (net - 1) // (pool.reserve + net - 1)
    if tokens <= 0:
        raise ValueError("Dust tokens")
    spent = net + sum(fee(net, r) for r in pool.rates)
    return tokens, spent, net + fee(net, pool.lp)


def sell(pool, tokens):
    if not pool.valid() or tokens <= 0:
        raise ValueError("Unknown or unfillable sell")
    gross = pool.reserve * tokens // (pool.base + tokens)
    debit = gross - fee(gross, pool.lp)
    proceeds = gross - sum(fee(gross, r) for r in pool.rates)
    if debit > pool.quote - pool.locked_quote or proceeds < 0:
        raise ValueError("Insufficient spendable pool quote")
    return proceeds, debit


def marginal(pool):
    if not pool.valid():
        raise ValueError("Unknown pool price")
    return pool.reserve / pool.base


@dataclass(frozen=True)
class Policy:
    liquidity_floor_usd: float = 1000.0
    impact_limit: float = 0.01
    buy_slippage_bps: int = 100
    upper: float = 0.20
    lower: float = -0.10
    timeout: float = 300.0

    def __post_init__(self):
        if not all(
            math.isfinite(x)
            for x in (
                self.liquidity_floor_usd,
                self.impact_limit,
                self.upper,
                self.lower,
                self.timeout,
            )
        ):
            raise ValueError("Nonfinite policy")
        if not (
            self.liquidity_floor_usd >= 0
            and 0 < self.impact_limit < 1
            and 0 <= self.buy_slippage_bps <= 1000
            and self.upper > 0
            and -1 < self.lower < 0
            and self.timeout > 0
        ):
            raise ValueError("Invalid policy")

    def admission(self, pool, budget, fx, held, pending, exit_fee):
        """Local pre-submission check. Never an assumed on-chain veto.

        held records contain tokens, spent, buy_fee; unknown/pending sells count
        as owned inventory at the adapter boundary and prevent new admissions.
        """
        if pending:
            return "coin_pending"
        if not math.isfinite(fx) or fx <= 0 or not pool.valid():
            return "unknown_pool"
        if (pool.quote - pool.locked_quote) * fx / 1e9 < self.liquidity_floor_usd:
            return "liquidity"
        tokens, spent, deposit = buy(pool, budget)
        net = budget * 10000 // (10000 + sum(pool.rates))
        net -= max(0, net + sum(fee(net, r) for r in pool.rates) - budget)
        if 1 - tokens * pool.reserve / (pool.base * (net - 1)) > self.impact_limit:
            return "buy_impact"
        total = sum(a["tokens"] for a in held)
        if total:
            proceeds, _ = sell(pool, total)
            if any(
                proceeds * a["tokens"] / total <= a["spent"] + a["buy_fee"] + exit_fee
                for a in held
            ):
                return "existing_lot_not_profitable"
        post = replace(pool, base=pool.base - tokens, quote=pool.quote + deposit)
        combined = total + tokens
        sell(post, combined)
        gross = post.reserve * combined // (post.base + combined)
        if 1 - gross * post.base / (combined * post.reserve) > self.impact_limit:
            return "exit_impact"
        return None

    def exit_reason(self, pool, lot, now, exit_fee):
        """Thresholds on size-specific net liquidation, including both fees.

        Marginal-price labels remain a separate opportunity target, not these
        fee/size-dependent realized outcomes. A quote is not a guaranteed fill.
        """
        if now - lot["entry_at"] >= self.timeout:
            return "timeout"
        proceeds, _ = sell(pool, lot["tokens"])
        value = (proceeds - lot["spent"] - lot["buy_fee"] - exit_fee) / lot["spent"]
        return (
            "upper" if value >= self.upper else "lower" if value <= self.lower else None
        )
