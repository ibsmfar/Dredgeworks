"""Post-execution PumpSwap observations and new-graduation discovery."""

import base64, struct, time
from collections import OrderedDict, Counter
from .base58 import b58encode, b58decode
from .pump_events import transaction_events, PROGRAM, EVENT_CPI_PREFIX
from .features import Features, Swap
from .versions import normalize

WSOL = "So11111111111111111111111111111111111111112"
PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
MIGRATION = "39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg"
DISC = bytes([189, 233, 93, 185, 92, 148, 234, 148])


class MarketDataError(ValueError):
    """A tracked coin is incomplete; other coins need not lose their histories."""


def migrations(tx):
    raws = []
    stack = []
    for group in tx["meta"].get("innerInstructions") or []:
        for ix in group["instructions"]:
            if ix.get("programId") == PUMP and ix.get("data"):
                b = b58decode(ix["data"])
                if b.startswith(EVENT_CPI_PREFIX + DISC):
                    raws.append(b[8:])
    if not raws:
        for line in tx["meta"].get("logMessages") or []:
            if line.startswith("Program ") and " invoke [" in line:
                stack.append(line.split()[1])
            elif line.startswith("Program ") and (
                " success" in line or " failed:" in line
            ):
                if stack:
                    stack.pop()
            elif line.startswith("Program data: ") and stack and stack[-1] == PUMP:
                b = base64.b64decode(line[14:], validate=True)
                if b.startswith(DISC):
                    raws.append(b)
    for b in raws:
        if len(b) not in (168, 200):
            raise ValueError("Unrecognized migration layout")
        # Legacy migration is SOL-only; newer layout appends explicit quote mint.
        yield {
            "mint": b58encode(b[40:72]),
            "pool": b58encode(b[136:168]),
            "start": struct.unpack_from("<q", b, 128)[0],
            "quote": (
                b58encode(b[168:200]) if len(b) == 200 and any(b[168:200]) else WSOL
            ),
        }


class Market:
    def __init__(self, feature_fx=None):
        self.coins = {}
        self.seen = OrderedDict()
        self.sequence = 0
        self.marks = {}
        self.gaps = 0
        self.feature_fx = feature_fx
        self.counts = Counter()

    def disconnected(self):
        self.gaps += 1
        for c in self.coins.values():
            c["eligible"] = False
        # Old coins need a verified backfill before re-entry. New graduations can initialize cleanly.

    def expire(self, now, owned_mints=()):
        owned = set(owned_mints)
        self.coins = {
            pool: c
            for pool, c in self.coins.items()
            if now - c["start"] < 43200 or c["mint"] in owned
        }
        watched = {c["mint"] for c in self.coins.values()} | owned
        self.marks = {m: v for m, v in self.marks.items() if m in watched}

    def consume(
        self,
        tx,
        slot,
        usd_per_sol,
        received_at,
        transaction_index=None,
        pool_scope=None,
    ):
        tx = normalize(tx)
        self.counts["transactions_received"] += 1
        if tx["meta"].get("err") is not None:
            self.counts["failed_transactions"] += 1
            return []
        signature = tx["transaction"]["signatures"][0]
        for m in migrations(tx):
            if pool_scope is not None and m["pool"] != pool_scope:
                continue
            if m["pool"] in self.coins:
                continue
            self.counts["graduations"] += 1
            eligible = m["quote"] == WSOL and received_at - m["start"] < 43200
            self.counts[
                "sol_graduations" if m["quote"] == WSOL else "non_sol_graduations"
            ] += 1
            feature_rate = usd_per_sol
            if eligible and self.feature_fx is not None:
                try:
                    feature_rate = self.feature_fx(m["start"])
                except (ValueError, OSError, KeyError, TypeError):
                    eligible = False
                    self.counts["missing_feature_fx"] += 1
            self.coins[m["pool"]] = {
                **m,
                "eligible": eligible,
                "features": Features(m["start"], feature_rate) if eligible else None,
                "first": True,
                "last_order": None,
            }
        keys = {
            k["pubkey"] if isinstance(k, dict) else k
            for k in tx["transaction"]["message"]["accountKeys"]
        }
        touched = {key for key in keys if key in self.coins}
        if pool_scope is not None:
            touched &= {pool_scope}
        fresh = {pool for pool in touched if (signature, pool) not in self.seen}
        if touched and not fresh:
            self.counts["duplicates"] += 1
            return []
        touched = fresh
        if not touched:
            self.counts["unwatched_transactions"] += 1
            return []
        self.counts["watched_transactions"] += 1
        for pool in touched:
            self.seen[(signature, pool)] = slot
        while len(self.seen) > 100_000:
            self.seen.popitem(last=False)
        try:
            es = transaction_events(tx)
        except (ValueError, KeyError, OverflowError):
            for pool in touched:
                self.coins[pool]["eligible"] = False
            self.counts["decode_errors"] += 1
            raise MarketDataError(
                "Tracked pool event decoding failed; entries disabled for affected coins"
            ) from None
        by_pool = {}
        for e in es:
            if e.get("event") in ("BuyEvent", "SellEvent"):
                by_pool.setdefault(e["pool"], []).append(e)
        signals = []
        for pool, ev in by_pool.items():
            if pool not in touched:
                continue
            c = self.coins.get(pool)
            if not c:
                continue
            if c["quote"] != WSOL:
                continue
            try:
                index = (
                    transaction_index
                    if transaction_index is not None
                    else tx.get("transactionIndex")
                )
                if type(index) is not int or index < 0:
                    self.counts["missing_transaction_index"] += 1
                    raise ValueError("Missing chain transaction order")
                order = (slot, index)
                if c["last_order"] is not None and order <= c["last_order"]:
                    self.counts["order_reversals"] += 1
                    raise ValueError("Reversed pool transaction order")
                c["last_order"] = order
                ds = {
                    b["uiTokenAmount"]["decimals"]
                    for k in ("preTokenBalances", "postTokenBalances")
                    for b in tx["meta"].get(k, [])
                    if b["mint"] == c["mint"]
                }
                if len(ds) != 1:
                    raise ValueError("Missing/ambiguous mint decimals")
                decimals = ds.pop()
                swaps = []
                times = {e["timestamp"] for e in ev}
                if len(times) != 1:
                    raise ValueError("Inconsistent transaction event times")
                t = times.pop()
                for event_index, e in enumerate(ev):
                    buy = e["event"] == "BuyEvent"
                    q = (
                        e["quote_amount_in_with_lp_fee"] - e["lp_fee"]
                        if buy
                        else e["quote_amount_out"]
                    )
                    base = e["base_amount_out"] if buy else e["base_amount_in"]
                    reserve = e["pool_quote_token_reserves"] + (
                        e["quote_amount_in_with_lp_fee"]
                        if buy
                        else -e["quote_amount_out"] + e["lp_fee"]
                    )
                    if "pool_creator_fees" in e:
                        # Current v2 routes keep fee buckets in the physical
                        # vault. Accept only a reconstruction witnessed by the
                        # next swap's pre-balance or final transaction balance.
                        if event_index + 1 < len(ev):
                            check = ev[event_index + 1]["pool_quote_token_reserves"]
                        else:
                            balances = [
                                b
                                for b in tx["meta"].get("postTokenBalances", [])
                                if b.get("owner") == pool and b["mint"] == WSOL
                            ]
                            if (
                                len(balances) != 1
                                or balances[0]["uiTokenAmount"]["decimals"] != 9
                            ):
                                raise ValueError("Missing physical quote vault balance")
                            check = int(balances[0]["uiTokenAmount"]["amount"])
                        retained = (
                            e["protocol_fee"]
                            - e["buyback_fee"]
                            + e["coin_creator_fee"]
                            + e["holder_rewards"]
                        )
                        if check != reserve:
                            # Observed v2 holder rewards repeat the creator
                            # fee amount; they are not a second debit. Accept
                            # that case only when the physical vault proves it.
                            if (
                                e["holder_rewards"] > 0
                                and e["holder_rewards"] == e["coin_creator_fee"]
                                and check == reserve + retained - e["holder_rewards"]
                            ):
                                retained -= e["holder_rewards"]
                                self.counts["shared_creator_holder_fee_verified"] += 1
                            if retained < 0 or check != reserve + retained:
                                self.counts["reserve_mismatches"] += 1
                                raise ValueError("Unreconciled physical quote reserve")
                            reserve = check
                            self.counts["retained_fee_reserves_verified"] += 1
                        self.counts["physical_reserves_verified"] += 1
                    swaps.append(Swap(buy, q / 1e9, base / 10**decimals, reserve / 1e9))
                if c["first"]:
                    # Frozen eligibility rejects an opening buy of >=100 SOL.
                    c["first"] = False
                    if swaps[0].buy and swaps[0].quote_amount >= 100:
                        c["eligible"] = False
                last = swaps[-1]
                if last.quote_amount > 0 and last.token_amount > 0:
                    self.marks[c["mint"]] = (
                        last.quote_amount * 1e9 / (last.token_amount * 10**decimals),
                        min(received_at, float(t)),
                    )
                if (
                    not c["eligible"]
                    or t - c["start"] >= 43200
                    or received_at - c["start"] >= 43200
                ):
                    continue
                row, scorable = c["features"].update(t, order, swaps)
                self.counts["feature_updates"] += 1
                if scorable:
                    signals.append(
                        {
                            "signal": signature + ":" + c["mint"],
                            "mint": c["mint"],
                            "pool": pool,
                            "row": row,
                            "received_at": received_at,
                            "price": self.marks[c["mint"]][0],
                            "decimals": decimals,
                        }
                    )
            except (ValueError, KeyError, OverflowError):
                c["eligible"] = False
                raise MarketDataError("Incomplete coin state; coin disabled") from None
        return signals
