"""Offline portfolio cash reservations; no wallet or network dependencies.

Lamports are cash units. Acquisition capacity uses integer USD micro-units at
entry sizing; exchange-rate revaluation is not silently mixed into trade PnL.
Account deposits must be supplied explicitly, never inferred from PnL.
"""
from dataclasses import dataclass


@dataclass
class Lot:
    budget: int
    capacity: int
    buy_fee: int
    exit_fee: int
    setup: int
    state: str = 'pending'
    cost: int = 0


class CashBook:
    def __init__(self, initial_lamports, acquisition_cap_micro_usd):
        if initial_lamports < 0 or acquisition_cap_micro_usd < 0:
            raise ValueError('Negative cash or cap')
        self.initial = initial_lamports
        self.cash = initial_lamports
        self.cap = acquisition_cap_micro_usd
        self.lots = {}
        self.deposits = 0
        self.fees = 0
        self.realized = 0

    @property
    def committed_capacity(self):
        return sum(l.capacity for l in self.lots.values())

    @property
    def available(self):
        return self.cash - sum(
            l.budget+l.buy_fee+l.exit_fee+l.setup if l.state == 'pending'
            else l.exit_fee for l in self.lots.values())

    def reserve(self, lot_id, budget, capacity, buy_fee, exit_fee, setup):
        if lot_id in self.lots:
            raise ValueError('Duplicate lot')
        if min(budget, capacity) <= 0 or min(buy_fee, exit_fee, setup) < 0:
            raise ValueError('Invalid reservation')
        if self.committed_capacity+capacity > self.cap:
            return 'capacity'
        if budget+buy_fee+exit_fee+setup > self.available:
            return 'cash'
        self.lots[lot_id] = Lot(budget, capacity, buy_fee, exit_fee, setup)
        return 'admitted'

    def cancel(self, lot_id):
        if self.lots[lot_id].state != 'pending':
            raise ValueError('Cannot cancel owned inventory')
        del self.lots[lot_id]

    def resolve_buy(self, lot_id, *, filled, spent=0, setup_paid=0):
        l = self.lots[lot_id]
        if l.state != 'pending':
            raise ValueError('Buy already resolved')
        if not 0 <= spent <= l.budget or not 0 <= setup_paid <= l.setup:
            raise ValueError('Buy exceeds reservation')
        if not filled and (spent or setup_paid):
            raise ValueError('Failed atomic buy cannot debit token/setup costs')
        if filled and spent <= 0:
            raise ValueError('Filled buy requires positive cost')
        self.cash -= spent+l.buy_fee+setup_paid
        self.fees += l.buy_fee
        self.deposits += setup_paid
        if filled:
            l.cost = spent
            l.state = 'open'
        else:
            self.realized -= l.buy_fee
            del self.lots[lot_id]

    def resolve_sell(self, lot_id, *, filled, proceeds=0, fee):
        l = self.lots[lot_id]
        if l.state != 'open' or proceeds < 0 or fee < 0:
            raise ValueError('Invalid sell resolution')
        if not filled and proceeds:
            raise ValueError('Failed sell has no proceeds')
        if self.cash+proceeds < fee:
            raise ValueError('Sell fee exceeds actual cash')
        self.cash += proceeds-fee
        self.fees += fee
        if filled:
            self.realized += proceeds-l.cost-l.buy_fee-fee
            del self.lots[lot_id]
        else:
            # Failure fees reduce PnL immediately; inventory/cap stay reserved.
            self.realized -= fee

    def refund_deposit(self, amount):
        if not 0 <= amount <= self.deposits:
            raise ValueError('Invalid deposit refund')
        self.cash += amount
        self.deposits -= amount

    def reconcile(self):
        open_cost = sum(l.cost+l.buy_fee for l in self.lots.values() if l.state == 'open')
        return self.cash+self.deposits+open_cost-self.initial == self.realized
