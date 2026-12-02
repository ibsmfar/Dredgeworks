"""Verified coin-window history and swap loading, without model imports."""

from collections import Counter
from dataclasses import dataclass, field
import json
from core.decoding.records import Swap
from core.decoding.transfers import direct_base_donation
from .transactions import ordered_transactions, iter_window_pages
from .corpus import helpers


@dataclass
class CoinSource:
    day: str
    coin: dict
    windows: list
    locations: dict
    non_swap_transfers: list = field(default_factory=list)

    def _helpers(self):
        return helpers()

    @property
    def graduation(self):
        return self.coin["migrated_epoch"]

    @property
    def coverage_end(self):
        return max(w["end_epoch_exclusive"] for w in self.windows)

    def pages(self):
        s = self._helpers()
        yield from iter_window_pages(
            self.windows,
            self.locations,
            self.graduation,
            decode_record=s.decode_record,
            decode_payload=lambda raw: json.loads(
                s.zstandard.ZstdDecompressor().decompress(raw)
            ),
        )

    def transactions(self):
        self.non_swap_transfers.clear()
        s = self._helpers()
        for tx in ordered_transactions(self.pages()):
            if tx["meta"].get("err") is not None:
                continue
            events = [
                e
                for e in s.transaction_events(tx)
                if e.get("pool") == self.coin["pool"]
            ]
            expected = sum(e["event"] in ("BuyEvent", "SellEvent") for e in events)
            audit = Counter()
            decoded = s.events(tx, self.coin, audit)
            if len(decoded) != expected:
                raise ValueError(f"Incomplete swap decoding: {dict(audit)}")
            if not decoded:
                # Pool-mutating unrecognized records cannot silently disappear.
                if not events and any(
                    b.get("owner") == self.coin["pool"]
                    for b in tx["meta"].get("postTokenBalances", [])
                ):
                    donation = direct_base_donation(tx, self.coin)
                    if donation is None:
                        raise ValueError(
                            "Pool transaction without supported events; inspect before training"
                        )
                    self.non_swap_transfers.append(donation)
                continue
            result = []
            scales = {
                b["uiTokenAmount"]["decimals"]
                for field in ("preTokenBalances", "postTokenBalances")
                for b in tx["meta"].get(field, [])
                if b["mint"] == self.coin["mint"]
            }
            if len(scales) != 1:
                raise ValueError("Ambiguous base decimals")
            scale = 10 ** next(iter(scales))
            for ei, buy, q, price, reserve in decoded:
                e = events[ei]
                lamports = (
                    int(e["quote_amount_in_with_lp_fee"] - e["lp_fee"])
                    if buy
                    else int(e["quote_amount_out"])
                )
                tokens = (e["base_amount_out"] if buy else e["base_amount_in"]) / scale
                result.append(
                    Swap(
                        s.transaction_signature(tx),
                        tx["slot"],
                        tx["transactionIndex"],
                        ei,
                        tx["blockTime"],
                        bool(buy),
                        q,
                        tokens,
                        reserve,
                        lamports,
                    )
                )
            yield result
