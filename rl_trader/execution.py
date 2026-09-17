from __future__ import annotations

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class SwapResult:
    input_amount: float
    output_amount: float
    average_price_usd: float


def _valid_reserves(tokens: float, real_quote: float, virtual_quote: float) -> bool:
    return (all(isfinite(value) for value in (tokens, real_quote, virtual_quote))
            and tokens > 0 and real_quote > 0 and real_quote + virtual_quote > 0)


def constant_product_buy_for_tokens(
    desired_tokens: float,
    token_reserve: float,
    quote_reserve_usd: float,
    *,
    fee_fraction: float = 0.0,
    virtual_quote_reserve_usd: float = 0.0,
) -> SwapResult | None:
    """Quote required to remove desired tokens from an x*y=k pool."""
    if (not isfinite(desired_tokens) or desired_tokens <= 0 or token_reserve <= desired_tokens
            or not _valid_reserves(token_reserve, quote_reserve_usd, virtual_quote_reserve_usd)):
        return None
    if not 0 <= fee_fraction < 1:
        return None
    net_quote = (quote_reserve_usd + virtual_quote_reserve_usd) * desired_tokens / (token_reserve - desired_tokens)
    # PumpSwap charges fees on the quote leg: added to raw buy quote, not
    # deducted from base tokens as in an input-fee constant-product AMM.
    gross_quote = net_quote * (1.0 + fee_fraction)
    return SwapResult(gross_quote, desired_tokens, gross_quote / desired_tokens)


def constant_product_buy_with_quote(
    quote_usd: float,
    token_reserve: float,
    quote_reserve_usd: float,
    *,
    fee_fraction: float = 0.0,
    virtual_quote_reserve_usd: float = 0.0,
) -> SwapResult | None:
    if (not isfinite(quote_usd) or quote_usd <= 0
            or not _valid_reserves(token_reserve, quote_reserve_usd, virtual_quote_reserve_usd)):
        return None
    if not 0 <= fee_fraction < 1:
        return None
    net_quote = quote_usd / (1.0 + fee_fraction)
    if net_quote <= 0:
        return None
    tokens = token_reserve * net_quote / (quote_reserve_usd + virtual_quote_reserve_usd + net_quote)
    return SwapResult(quote_usd, tokens, quote_usd / tokens)


def constant_product_sell_tokens(
    tokens: float,
    token_reserve: float,
    quote_reserve_usd: float,
    *,
    fee_fraction: float = 0.0,
    virtual_quote_reserve_usd: float = 0.0,
) -> SwapResult | None:
    if (not isfinite(tokens) or tokens <= 0
            or not _valid_reserves(token_reserve, quote_reserve_usd, virtual_quote_reserve_usd)):
        return None
    if not 0 <= fee_fraction < 1:
        return None
    raw_quote = (quote_reserve_usd + virtual_quote_reserve_usd) * tokens / (token_reserve + tokens)
    # Virtual reserves set the curve; they are not withdrawable funds. This
    # conservatively ignores LP-fee retention when testing the real reserve cap.
    if raw_quote > quote_reserve_usd * (1 + 1e-12):
        return None
    raw_quote = min(raw_quote, quote_reserve_usd)
    quote = raw_quote * (1.0 - fee_fraction)
    return SwapResult(tokens, quote, quote / tokens)


def liquidatable_sell_tokens(
    tokens: float, token_reserve: float, quote_reserve_usd: float, *,
    fee_fraction: float = 0.0, virtual_quote_reserve_usd: float = 0.0,
) -> SwapResult | None:
    """Best immediately executable partial sale, without inventing pool cash.

    An exact-size transaction would fail above the cap; the paper execution
    policy instead submits a smaller size. Returned input_amount is the actual
    amount sold, so callers must retain or explicitly write off residual tokens.
    """
    if (not isfinite(tokens) or tokens <= 0
            or not _valid_reserves(token_reserve, quote_reserve_usd, virtual_quote_reserve_usd)):
        return None
    maximum = (quote_reserve_usd * token_reserve / virtual_quote_reserve_usd
               if virtual_quote_reserve_usd > 0 else float("inf"))
    return constant_product_sell_tokens(
        min(tokens, maximum), token_reserve, quote_reserve_usd,
        fee_fraction=fee_fraction, virtual_quote_reserve_usd=virtual_quote_reserve_usd,
    )
