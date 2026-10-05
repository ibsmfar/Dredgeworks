"""In-memory replay adapter. Not a live collector or trading engine."""
import copy
import math
import torch
from .features import TrackedContext, Standardizer, is_zero_output_sell


class CoinSession:
    def __init__(self, model, graduation, daily_quote_usd, *, quote_asset='SOL', scaler=None):
        if model.training:
            raise ValueError('Use model.eval() for inference sessions')
        self.model = model
        self.tracked = TrackedContext(graduation, daily_quote_usd)
        self.scaler = scaler if scaler is not None else Standardizer()
        self.quote_asset = quote_asset
        self.hidden = None
        self.eligibility = 'pending'

    @torch.inference_mode()
    def observe_transaction(self, swaps, *, complete):
        """One coin, all its swaps in ONE completed primary-pool transaction.

        Completeness/pool membership and detection timing are the adapter's
        responsibility. No forecast is exposed between internal swaps.
        """
        if not complete:
            raise ValueError('Incomplete transaction must remain buffered')
        if not swaps:
            return None
        if self.eligibility == 'excluded':
            return None
        ids = {(s.signature, s.slot, s.transaction_index) for s in swaps}
        if len(ids) != 1:
            raise ValueError('Expected exactly one transaction')
        if self.quote_asset != 'SOL':
            raise ValueError('Opening eligibility for non-SOL pools is unresolved')
        if self.eligibility == 'pending':
            for s in swaps:
                if s.buy:
                    if not isinstance(s.quote_lamports, int) or s.quote_lamports < 0:
                        raise ValueError('Exact fee-exclusive SOL buy lamports required')
                    if not math.isclose(s.quote_amount, s.quote_lamports / 1e9, rel_tol=1e-12, abs_tol=1e-12):
                        raise ValueError('SOL amount/lamport mismatch')
            if any(s.buy and s.quote_lamports >= 100_000_000_000 for s in swaps):
                self.eligibility = 'excluded'
                return None
        # Invalid transactions must not partially advance tracked or learned state.
        tracked = copy.deepcopy(self.tracked)
        rows = [self.scaler.encode(tracked.update(s)) for s in swaps]
        x = torch.stack(rows)[None].to(next(self.model.parameters()).device)
        logits, hidden, _ = self.model(x, self.hidden)
        self.tracked, self.hidden = tracked, hidden.detach()
        self.eligibility = 'eligible'
        if is_zero_output_sell(swaps[-1]):
            return None
        return logits[0, -1].softmax(-1).cpu()
