"""Narrow current PumpSwap/Jupiter route-v2 contract; unknown routes fail closed."""

import base64
import struct
from solders.pubkey import Pubkey

JUPITER = "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4"
SYSTEM = "11111111111111111111111111111111"
TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN22 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
ATA = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"
WSOL = "So11111111111111111111111111111111111111112"
PUMP = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"


def associated(owner, mint, program):
    return str(
        Pubkey.find_program_address(
            [bytes(Pubkey.from_string(x)) for x in (owner, program, mint)],
            Pubkey.from_string(ATA),
        )[0]
    )


def validate_order(q, owner, mint, pool, side, amount, slippage):
    def check(ok, why):
        if not ok:
            raise ValueError(why)

    check(side in ("buy", "sell"), "Unknown side")
    im, om = (WSOL, mint) if side == "buy" else (mint, WSOL)
    check(
        (q["inputMint"], q["outputMint"], int(q["inAmount"]), q["swapMode"])
        == (im, om, amount, "ExactIn"),
        "Quote intent mismatch",
    )
    ix = q["swapInstruction"]
    raw = base64.b64decode(ix["data"], validate=True)
    check(
        ix["programId"] == JUPITER
        and len(raw) == 39
        and raw[:8].hex() == "bb64facc31c4af14",
        "Unsupported Jupiter route",
    )
    inp, out, slip, fee, positive, count, variant, bps, src, dst = struct.unpack(
        "<QQHHHIBHBB", raw[8:]
    )
    check(
        inp == amount and out == int(q["outAmount"]) and out > 0,
        "Encoded amount mismatch",
    )
    check(slip == slippage and fee == positive == 0, "Encoded fee or slippage mismatch")
    check(
        (count, variant, bps, src, dst)
        == (1, 99 if side == "buy" else 100, 10000, 0, 1),
        "Unsupported PumpSwap route",
    )
    # Require quote threshold to agree within integer rounding of the encoded tolerance.
    minimum = int(q["otherAmountThreshold"])
    check(
        out * (10000 - slip) // 10000
        <= minimum
        <= (out * (10000 - slip) + 9999) // 10000
        and minimum > 0,
        "Quote threshold mismatch",
    )
    a = ix["accounts"]
    keys = [v["pubkey"] for v in a]
    check(len(a) == (39 if side == "buy" else 37), "Unexpected route accounts")
    sp, dp = keys[5:7]
    check(sp in (TOKEN, TOKEN22) and dp in (TOKEN, TOKEN22), "Unexpected token program")
    check((sp if im == WSOL else dp) == TOKEN, "Unexpected WSOL program")
    source, dest = associated(owner, im, sp), associated(owner, om, dp)
    event = str(
        Pubkey.find_program_address(
            [b"__event_authority"], Pubkey.from_string(JUPITER)
        )[0]
    )
    check(
        keys[:10] == [owner, source, dest, im, om, sp, dp, JUPITER, event, JUPITER],
        "Swap destination or authority mismatch",
    )
    check(
        a[0]["isSigner"] and a[1]["isWritable"] and a[2]["isWritable"],
        "Missing swap permissions",
    )
    coin, wrapped = (dest, source) if side == "buy" else (source, dest)
    cp = dp if side == "buy" else sp
    check(
        keys[10:13] == [PUMP, pool, owner]
        and keys[14:18] == [mint, WSOL, coin, wrapped]
        and keys[22:26] == [cp, TOKEN, SYSTEM, ATA],
        "Pool adapter mismatch",
    )
    check(
        not q.get("tipInstruction") and not q.get("otherInstructions"),
        "Unexpected ancillary instructions",
    )
    setup = q.get("setupInstructions", [])
    native = 0
    for item in setup:
        p = item["programId"]
        d = base64.b64decode(item["data"], validate=True)
        k = [v["pubkey"] for v in item["accounts"]]
        if p == ATA:
            check(d == b"\x01" and len(k) == 6, "Unsupported ATA setup")
            check(
                k
                in (
                    [owner, wrapped, owner, WSOL, SYSTEM, TOKEN],
                    [owner, coin, owner, mint, SYSTEM, cp],
                ),
                "ATA setup mismatch",
            )
        elif p == SYSTEM:
            check(
                len(d) == 12 and d[:4] == b"\x02\x00\x00\x00" and k == [owner, wrapped],
                "Unsafe SOL transfer",
            )
            native += int.from_bytes(d[4:], "little")
        else:
            check(p == TOKEN and d == b"\x11" and k == [wrapped], "Unsafe token setup")
    check(native == (amount if side == "buy" else 0), "Wrapped SOL amount mismatch")
    cleanup = q.get("cleanupInstruction")
    check(
        cleanup is not None
        and cleanup["programId"] == TOKEN
        and base64.b64decode(cleanup["data"], validate=True) == b"\x09"
        and [v["pubkey"] for v in cleanup["accounts"]] == [wrapped, owner, owner],
        "Unsafe cleanup",
    )
    for item in [*setup, ix, cleanup]:
        check(
            all(not v["isSigner"] or v["pubkey"] == owner for v in item["accounts"]),
            "Unexpected signer",
        )
