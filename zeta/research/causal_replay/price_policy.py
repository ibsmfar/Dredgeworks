"""Research-only gross pool-price barriers; cash PnL is calculated separately."""

from fractions import Fraction
from zeta.execution.causal_policy import Policy


class PriceBarrierPolicy(Policy):
    def exit_reason(self, pool, lot, now, exit_fee):
        if now - lot["entry_at"] >= self.timeout:
            return "timeout"
        if not pool.valid():
            raise ValueError("Unknown pool price")
        entry = lot["entry_pool_after"]
        ratio = Fraction(
            pool.reserve * entry["base"],
            pool.base * (entry["quote"] + entry["virtual"]),
        )
        if ratio >= 1 + Fraction(str(self.upper)):
            return "upper"
        if ratio <= 1 + Fraction(str(self.lower)):
            return "lower"
        return None
