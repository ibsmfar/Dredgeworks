"""Decoded swap records and zero-output sell classification; no ML imports."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Swap:
    signature: str
    slot: int
    transaction_index: int
    event_index: int
    timestamp: int
    buy: bool
    quote_amount: float  # actual fee-exclusive amount, in the pool quote asset
    token_amount: float  # decimal-adjusted tokens exchanged
    quote_reserve_after: float | None = None  # physical, not virtual reserve
    quote_lamports: int | None = None  # exact SOL amount used by the opening gate


def is_zero_output_sell(swap):
    """Only the approved positive-token, zero-quote SELL case; no general filling."""
    return not swap.buy and swap.token_amount > 0 and swap.quote_amount == 0
