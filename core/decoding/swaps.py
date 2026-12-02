"""Verified SOL-pool swap conversion using the September event schema.

This preserves the historical research contract. Live Zeta decoding selects its
October profile separately; changing either profile is not part of extraction.
"""

from decimal import Decimal
from .pumpswap import transaction_events
from .quotes import WSOL_MINT, normalize_quote_mint


def events(tx, coin, audit, *, decoder=transaction_events):
    if tx["meta"].get("err") is not None:
        audit["failed_transactions"] += 1
        return []
    if normalize_quote_mint(coin["quote_mint"]) != WSOL_MINT:
        audit["non_sol_quote_transactions_unavailable"] += 1
        return []
    balances = tx["meta"].get("preTokenBalances", []) + tx["meta"].get(
        "postTokenBalances", []
    )
    scales = {}
    for mint in (coin["mint"], WSOL_MINT):
        ds = {b["uiTokenAmount"]["decimals"] for b in balances if b["mint"] == mint}
        if len(ds) != 1:
            audit["transactions_missing_decimals"] += 1
            return []
        scales[mint] = 10 ** next(iter(ds))
    if scales[WSOL_MINT] != 10**9:
        raise ValueError("WSOL decimal mismatch")
    for b in balances:
        if b["mint"] in scales:
            t = b["uiTokenAmount"]
            if Decimal(t["uiAmountString"]) != Decimal(t["amount"]) / scales[b["mint"]]:
                raise ValueError("raw/UI token decimal mismatch")
    all_events = [e for e in decoder(tx) if e.get("pool") == coin["pool"]]
    swaps = []
    for ei, e in enumerate(all_events):
        if e["event"] not in ("BuyEvent", "SellEvent"):
            continue
        buy = e["event"] == "BuyEvent"
        # Actual quote exchanged with AMM excluding fees. Exact-quote buys have
        # a requested amount in quote_amount_in; use the realized LP-inclusive
        # transfer less the separately reported LP fee for both buy variants.
        quote = (
            (e["quote_amount_in_with_lp_fee"] - e["lp_fee"])
            if buy
            else e["quote_amount_out"]
        )
        base = e["base_amount_out"] if buy else e["base_amount_in"]
        post_quote = (
            (e["pool_quote_token_reserves"] + e["quote_amount_in_with_lp_fee"])
            if buy
            else (e["pool_quote_token_reserves"] - e["quote_amount_out"] + e["lp_fee"])
        )
        if quote < 0 or base < 0 or post_quote < 0:
            raise ValueError("negative swap amounts/reserves")
        # Verify the reconstructed post-event physical reserve against the next
        # event's pre-reserve, or final transaction balance when it is last.
        next_e = all_events[ei + 1] if ei + 1 < len(all_events) else None
        check = next_e.get("pool_quote_token_reserves") if next_e else None
        # Boost wraps its already-emitted buy in a buy-and-burn event. This
        # event reports AFTER reserves under a different field name. Match the
        # mint and amounts to this buy before using it as corroboration.
        if (
            buy
            and next_e
            and next_e.get("event") == "BoostBuyAndBurnEvent"
            and next_e.get("mint") == coin["mint"]
            and next_e.get("base_amount_burned") == base
            and next_e.get("quote_amount_in_used") == quote
            and e["lp_fee"] == 0
        ):
            check = next_e.get("real_quote_reserves_after")
        if next_e is None:
            final = [
                int(b["uiTokenAmount"]["amount"])
                for b in tx["meta"].get("postTokenBalances", [])
                if b["mint"] == WSOL_MINT and b.get("owner") == coin["pool"]
            ]
            check = final[0] if len(final) == 1 else None
        reserve = post_quote / 1e9 if check == post_quote else None
        audit["reserve_verified" if reserve is not None else "reserve_unverified"] += 1
        q = quote / 1e9
        price = q / (base / scales[coin["mint"]]) if quote > 0 and base > 0 else None
        audit["valid_price" if price is not None else "invalid_zero_amount_price"] += 1
        swaps.append((ei, int(buy), q, price, reserve))
    audit["multi_swap_transactions"] += int(len(swaps) > 1)
    audit["transactions_without_swap_events"] += int(not swaps)
    return swaps
