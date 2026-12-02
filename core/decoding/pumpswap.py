"""Ordered PumpSwap event decoding with explicit historical schema profiles.

September profile: original RL decoder, IDL inspected 2026-09-04.
October profile: original Zeta decoder, IDL inspected 2026-10-05, including
pool_creator_fees verified at slot 452654882. See
zeta/execution/SUFFIX_RESOLUTION_2026-10-05.md for the original audit.
Absent suffix fields remain absent. Unknown and partial suffixes still fail.
"""

from __future__ import annotations

import base64
import hashlib
from ..util.base58 import b58decode, b58encode

PROGRAM = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
EVENT_CPI_PREFIX = bytes.fromhex("e445a52e51cb9a1d")


def _fields(names, kind="u64"):
    return [(name, kind) for name in names.split()]


_PARTIES = _fields(
    "pool user user_base_token_account user_quote_token_account "
    "protocol_fee_recipient protocol_fee_recipient_token_account coin_creator",
    "pubkey",
)
_TAIL = _fields(
    "cashback_fee_basis_points cashback buyback_fee_basis_points buyback_fee"
) + [("virtual_quote_reserves", "i128"), ("can_boost", "bool"), ("base_supply", "u64")]
_FEES = _fields("coin_creator_fee_basis_points coin_creator_fee")
SEPTEMBER_2026_LAYOUTS = {
    "WithdrawEvent": [("timestamp", "i64")]
    + _fields(
        "lp_token_amount_in min_base_amount_out min_quote_amount_out user_base_token_reserves "
        "user_quote_token_reserves pool_base_token_reserves pool_quote_token_reserves "
        "base_amount_out quote_amount_out lp_mint_supply"
    )
    + _fields(
        "pool user user_base_token_account user_quote_token_account user_pool_token_account",
        "pubkey",
    ),
    # Pool initialization transfers are liquidity, not purchases. Keep the
    # authenticated pool identity so balance fallback cannot mislabel them.
    "CreatePoolEvent": [("timestamp", "i64"), ("index", "u16")]
    + _fields("creator base_mint quote_mint", "pubkey")
    + [("base_mint_decimals", "u8"), ("quote_mint_decimals", "u8")]
    + _fields(
        "base_amount_in quote_amount_in pool_base_amount pool_quote_amount "
        "minimum_liquidity initial_liquidity lp_token_amount_out"
    )
    + [("pool_bump", "u8")]
    + _fields(
        "pool lp_mint user_base_token_account user_quote_token_account coin_creator",
        "pubkey",
    )
    + [("is_mayhem_mode", "bool")],
    # Official pump-public-docs/idl/pump_amm.json DepositEvent. A deposit
    # changes physical balances but MUST NOT be counted as a market swap.
    "DepositEvent": [("timestamp", "i64")]
    + _fields(
        "lp_token_amount_out max_base_amount_in max_quote_amount_in user_base_token_reserves "
        "user_quote_token_reserves pool_base_token_reserves pool_quote_token_reserves "
        "base_amount_in quote_amount_in lp_mint_supply"
    )
    + _fields(
        "pool user user_base_token_account user_quote_token_account user_pool_token_account",
        "pubkey",
    ),
    "BuyEvent": [("timestamp", "i64")]
    + _fields(
        "base_amount_out max_quote_amount_in user_base_token_reserves user_quote_token_reserves "
        "pool_base_token_reserves pool_quote_token_reserves quote_amount_in lp_fee_basis_points "
        "lp_fee protocol_fee_basis_points protocol_fee quote_amount_in_with_lp_fee user_quote_amount_in"
    )
    + _PARTIES
    + _FEES
    + [("track_volume", "bool")]
    + _fields("total_unclaimed_tokens total_claimed_tokens current_sol_volume")
    + [
        ("last_update_timestamp", "i64"),
        ("min_base_amount_out", "u64"),
        ("ix_name", "string"),
    ]
    + _TAIL,
    "SellEvent": [("timestamp", "i64")]
    + _fields(
        "base_amount_in min_quote_amount_out user_base_token_reserves user_quote_token_reserves "
        "pool_base_token_reserves pool_quote_token_reserves quote_amount_out lp_fee_basis_points "
        "lp_fee protocol_fee_basis_points protocol_fee quote_amount_out_without_lp_fee user_quote_amount_out"
    )
    + _PARTIES
    + _FEES
    + _TAIL,
    "InitBoostEvent": [("timestamp", "i64")]
    + _fields("mint bonding_curve pool", "pubkey")
    + [("virtual_quote_reserves", "i128"), ("real_quote_reserves_after", "u64")],
    "BoostBuyAndBurnEvent": [("timestamp", "i64")]
    + _fields("mint bonding_curve pool authority", "pubkey")
    + _fields("quote_amount_in_requested quote_amount_in_used base_amount_burned")
    + [("virtual_quote_reserves", "i128")]
    + _fields("real_quote_reserves_after base_reserves_after boost_vault_remaining"),
}
DISCRIMINATORS = {
    hashlib.sha256(("event:" + name).encode()).digest()[:8]: name
    for name in SEPTEMBER_2026_LAYOUTS
}


# October adds audited suffixes; the September profile still rejects them.
OCTOBER_2026_LAYOUTS = {
    name: list(fields) for name, fields in SEPTEMBER_2026_LAYOUTS.items()
}
for _name in ("BuyEvent", "SellEvent"):
    OCTOBER_2026_LAYOUTS[_name] += _fields(
        "holder_rewards_bps holder_rewards pool_creator_fees"
    )
OCTOBER_2026_LAYOUTS["CreatePoolEvent"] += [
    ("creator_fee_bps", "u64"),
    ("can_edit_creator_fee", "bool"),
    ("is_holder_reward", "bool"),
]
LAYOUTS = SEPTEMBER_2026_LAYOUTS


def decode_event(data: bytes, *, layouts=SEPTEMBER_2026_LAYOUTS) -> dict | None:
    name = DISCRIMINATORS.get(data[:8])
    if name is None:
        return None
    if name == "CreatePoolEvent" and len(data) < 333:
        raise ValueError("truncated PumpSwap pool creation event")
    result = {"event": name}
    offset = 8
    for field, kind in layouts[name]:
        if offset == len(data):
            break  # Complete older layout prefix, not fabricated zeros.
        size = {
            "u8": 1,
            "u16": 2,
            "u64": 8,
            "i64": 8,
            "i128": 16,
            "pubkey": 32,
            "bool": 1,
        }.get(kind)
        if kind == "string":
            if offset + 4 > len(data):
                raise ValueError("truncated PumpSwap event string length")
            size = 4 + int.from_bytes(data[offset : offset + 4], "little")
            if size > 260:
                raise ValueError("unexpected PumpSwap instruction name length")
        if size is None or offset + size > len(data):
            raise ValueError("truncated PumpSwap event field")
        raw = data[offset : offset + size]
        if kind == "pubkey":
            value = b58encode(raw)
        elif kind == "string":
            value = raw[4:].decode("utf-8")
        elif kind == "bool":
            if raw[0] not in (0, 1):
                raise ValueError("invalid PumpSwap event boolean")
            value = bool(raw[0])
        else:
            value = int.from_bytes(raw, "little", signed=kind.startswith("i"))
        result[field] = value
        offset += size
    if offset != len(data):
        raise ValueError("unknown PumpSwap event suffix; audit the new layout")
    return result


def transaction_events(transaction: dict, *, decoder=decode_event) -> list[dict]:
    if transaction.get("meta", {}).get("err") is not None:
        return []
    result = []
    for group in transaction.get("meta", {}).get("innerInstructions", []) or []:
        for instruction in group.get("instructions", []):
            if instruction.get("programId") != PROGRAM or not instruction.get("data"):
                continue
            data = b58decode(instruction["data"])
            if data.startswith(EVENT_CPI_PREFIX):
                event = decoder(data[8:])
                if event is not None:
                    result.append(event)
    if result:
        return result  # Prefer ordered CPI records; don't double-count log mirrors.
    stack = []
    for line in transaction.get("meta", {}).get("logMessages", []) or []:
        if line.startswith("Program ") and " invoke [" in line:
            stack.append(line.split()[1])
        elif line.startswith("Program ") and (" success" in line or " failed:" in line):
            if stack:
                stack.pop()
        elif line.startswith("Program data: ") and stack and stack[-1] == PROGRAM:
            event = decoder(base64.b64decode(line[14:], validate=True))
            if event is not None:
                result.append(event)
    return result
