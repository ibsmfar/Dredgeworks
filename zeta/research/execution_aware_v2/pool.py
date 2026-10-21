"""Integer historical AMM arithmetic. No network, wallet or live dependencies."""
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Pool:
    base: int
    quote: int
    virtual: int
    lp: int
    protocol: int
    creator: int
    cashback: int

    @property
    def reserve(self):
        return self.quote + self.virtual

    @property
    def rates(self):
        return self.lp, self.protocol, self.creator, self.cashback

    def valid(self):
        return self.base > 0 and self.quote >= 0 and self.reserve > 0 and all(0 <= r <= 10000 for r in self.rates)


def fee(amount, bps):
    return (amount * bps + 9999) // 10000


def buy(pool, budget):
    if not pool.valid() or budget <= 0:
        raise ValueError('Unfillable buy state')
    net = budget * 10000 // (10000 + sum(pool.rates))
    net -= max(0, net + sum(fee(net, r) for r in pool.rates) - budget)
    if net <= 1:
        raise ValueError('Buy rounds to zero')
    tokens = pool.base * (net - 1) // (pool.reserve + net - 1)
    if tokens <= 0:
        raise ValueError('Buy rounds to zero tokens')
    spent = net + sum(fee(net, r) for r in pool.rates)
    deposit = net + fee(net, pool.lp)
    return tokens, spent, deposit


def sell(pool, tokens):
    if not pool.valid() or tokens <= 0:
        raise ValueError('Unfillable sell state')
    gross = pool.reserve * tokens // (pool.base + tokens)
    debit = gross - fee(gross, pool.lp)
    if debit > pool.quote:
        raise ValueError('Insufficient physical quote reserves')
    return gross - sum(fee(gross, r) for r in pool.rates), debit


def after_buy(pool, tokens, deposit):
    """Apply the buy before quoting its sell: never reset to unchanged reserves."""
    return replace(pool, base=pool.base-tokens, quote=pool.quote+deposit)


def overlay(pool, tokens, deposit):
    """Fixed historical-flow counterfactual; neither reserves nor impact are clipped."""
    return after_buy(pool, tokens, deposit)


class SharedPool:
    """Fixed historical-flow counterfactual with all own trades retained.

    Historical reserve updates replace the historical baseline only. Own buys,
    sells and retained LP fees remain as integer deltas; negative reserves are
    rejected instead of clipped. This does not model market response to impact.
    """
    def __init__(self, historical):
        self.historical = historical
        self.base_delta = 0
        self.quote_delta = 0
        self.lots = {}

    def state(self):
        p = replace(self.historical,
                    base=self.historical.base + self.base_delta,
                    quote=self.historical.quote + self.quote_delta)
        if not p.valid():
            raise ValueError('Shared overlay incompatible with historical reserves')
        return p

    def update(self, historical):
        self.historical = historical

    def buy(self, lot_id, budget):
        if lot_id in self.lots:
            raise ValueError('Duplicate lot inventory')
        tokens, spent, deposit = buy(self.state(), budget)
        self.base_delta -= tokens
        self.quote_delta += deposit
        self.lots[lot_id] = tokens
        return tokens, spent, deposit

    def sell(self, lot_id):
        # No mutation until the quote succeeds; unresolved lots keep inventory.
        tokens = self.lots[lot_id]
        proceeds, debit = sell(self.state(), tokens)
        self.base_delta += tokens
        self.quote_delta -= debit
        del self.lots[lot_id]
        return proceeds, debit


def event_pool(event):
    required = ('pool_base_token_reserves', 'pool_quote_token_reserves',
                'virtual_quote_reserves', 'lp_fee_basis_points',
                'protocol_fee_basis_points', 'coin_creator_fee_basis_points',
                'cashback_fee_basis_points')
    if any(k not in event for k in required):
        raise ValueError('Incomplete historical reserve/fee schema')
    values = [int(event[k]) for k in required]
    # The null creator disables collection even when the event advertises a
    # nominal creator rate. This is an identity rule, not an inferred fee waiver.
    if event.get('coin_creator') == '1'*32:
        values[5] = 0
    return Pool(*values)


def validate_event(event):
    """Replay actual raw amounts, separately from hypothetical exact-quote buys."""
    p = event_pool(event)
    if not p.valid():
        raise ValueError('Invalid historical pool')
    if event['event'] == 'SellEvent':
        gross = p.reserve * int(event['base_amount_in']) // (p.base+int(event['base_amount_in']))
        actual = int(event['quote_amount_out'])
        if abs(gross-actual) > 1:
            raise ValueError('Historical sell constant-product mismatch')
        net, _ = sell(p, int(event['base_amount_in']))
        if abs(net-int(event['user_quote_amount_out'])) > 4:
            raise ValueError('Historical sell fee mismatch')
    else:
        net = int(event['quote_amount_in_with_lp_fee'])-int(event['lp_fee'])
        # Legacy exact-base buys round quote upward. Exact-quote buys subtract
        # one lamport before calculating output. Accept either explicit path.
        tokens = int(event['base_amount_out'])
        exact_quote = p.base*(net-1)//(p.reserve+net-1)
        exact_base_quote = (p.reserve*tokens + (p.base-tokens)-1)//(p.base-tokens)
        if abs(exact_quote-tokens)>1 and abs(exact_base_quote-net)>1:
            raise ValueError('Historical buy constant-product mismatch')
    for rate, amount in (('lp_fee_basis_points','lp_fee'),
                         ('protocol_fee_basis_points','protocol_fee'),
                         ('coin_creator_fee_basis_points','coin_creator_fee'),
                         ('cashback_fee_basis_points','cashback')):
        anchor = int(event['quote_amount_out']) if event['event']=='SellEvent' else int(event['quote_amount_in_with_lp_fee'])-int(event['lp_fee'])
        effective_rate = p.creator if amount == 'coin_creator_fee' else int(event[rate])
        if abs(fee(anchor,effective_rate)-int(event[amount])) > 1:
            raise ValueError('Historical fee rounding mismatch: '+amount)
    return p
