"""Compatibility interface for the preserved october PumpSwap schema.

Canonical implementation: core.decoding.pumpswap. Historical schema
selection is deliberate; extending it requires a separate protocol change.
"""

from core.decoding import pumpswap as _shared
from core.util.base58 import b58decode, b58encode
from core.decoding.pumpswap import (
    PROGRAM,
    EVENT_CPI_PREFIX,
    DISCRIMINATORS,
    _fields,
    _PARTIES,
    _FEES,
)

LAYOUTS = _shared.OCTOBER_2026_LAYOUTS
_TAIL = _shared._TAIL + _fields("holder_rewards_bps holder_rewards pool_creator_fees")


def decode_event(data: bytes) -> dict | None:
    return _shared.decode_event(data, layouts=LAYOUTS)


def transaction_events(transaction: dict) -> list[dict]:
    return _shared.transaction_events(transaction, decoder=decode_event)
