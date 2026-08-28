#!/usr/bin/env python3
"""Causal bundle-inventory reconstruction primitives.

The pool transaction archive is not sufficient to prove historical ownership:
token transfers can happen without touching the pool.  This module therefore
accepts wallet-centric balance events plus an explicit coverage watermark.  It
never substitutes a present-day balance for a historical value.

The reported inventory is intentionally a *known-owner lower bound*.  Tokens
sent to an owner outside the initial cohort stop counting as retained inventory,
even if that destination may secretly be controlled by the same operator.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


BUNDLE_STATE_VERSION = "known_owner_lower_bound_v1"


@dataclass(frozen=True)
class InitialBundleAccount:
    owner: str
    token_account: str
    tokens: float

    def validate(self) -> None:
        if not self.owner or not self.token_account:
            raise ValueError("bundle account identity cannot be empty")
        if self.tokens < 0:
            raise ValueError("initial bundle balance cannot be negative")


@dataclass(frozen=True)
class BundleBalanceEvent:
    """Post-transaction balance for one token account.

    Events must come from a wallet-centric reconstruction that sees transfers,
    not merely pool swaps. ``transaction_index`` makes ordering deterministic
    when multiple transactions share a block timestamp.
    """

    epoch: int
    slot: int
    transaction_index: int
    signature: str
    owner: str
    token_account: str
    post_balance: float

    @property
    def order_key(self) -> tuple[int, int, int, str, str]:
        return (
            self.epoch,
            self.slot,
            self.transaction_index,
            self.signature,
            self.token_account,
        )

    def validate(self) -> None:
        if self.epoch <= 0 or self.slot < 0 or self.transaction_index < -1:
            raise ValueError("bundle balance event ordering is invalid")
        if not self.signature or not self.owner or not self.token_account:
            raise ValueError("bundle balance event identity cannot be empty")
        if self.post_balance < 0:
            raise ValueError("post balance cannot be negative")


@dataclass(frozen=True)
class BundleTransferEvent:
    """Known transfer crossing the initial owner-set boundary."""

    epoch: int
    slot: int
    transaction_index: int
    signature: str
    source_owner: str
    destination_owner: str | None
    tokens: float

    @property
    def order_key(self) -> tuple[int, int, int, str]:
        return self.epoch, self.slot, self.transaction_index, self.signature

    def validate(self) -> None:
        if self.epoch <= 0 or self.slot < 0 or self.transaction_index < -1:
            raise ValueError("bundle transfer event ordering is invalid")
        if not self.signature or not self.source_owner or self.tokens < 0:
            raise ValueError("bundle transfer event is invalid")


@dataclass(frozen=True)
class BundleCoverage:
    """Proof boundary for the wallet-centric event stream."""

    complete_through_epoch: int
    accounts_truncated: bool = False
    owner_discovery_complete: bool = True
    transfer_history_complete: bool = True

    def valid_at(self, observation_epoch: int) -> bool:
        return (
            observation_epoch <= self.complete_through_epoch
            and not self.accounts_truncated
            and self.owner_discovery_complete
            and self.transfer_history_complete
        )


@dataclass(frozen=True)
class BundleStateSnapshot:
    observation_epoch: int
    available: bool
    known_owner_remaining_tokens: float | None
    known_owner_remaining_supply_pct: float | None
    known_owner_retention_pct: float | None
    unattributed_outflow_tokens: float | None
    unattributed_outflow_supply_pct: float | None
    tracked_owner_count: int
    tracked_account_count: int
    seconds_since_last_bundle_event: int | None
    coverage_complete_through_epoch: int
    reconstruction_version: str = BUNDLE_STATE_VERSION

    def feature_values(self) -> dict[str, float]:
        """Return scalar model inputs, preserving unavailable values as NaN."""

        nan = float("nan")
        return {
            "bundle_state_available": float(self.available),
            "bundle_known_owner_remaining_supply_pct": (
                self.known_owner_remaining_supply_pct
                if self.known_owner_remaining_supply_pct is not None
                else nan
            ),
            "bundle_known_owner_retention_pct": (
                self.known_owner_retention_pct
                if self.known_owner_retention_pct is not None
                else nan
            ),
            "bundle_unattributed_outflow_supply_pct": (
                self.unattributed_outflow_supply_pct
                if self.unattributed_outflow_supply_pct is not None
                else nan
            ),
            "bundle_tracked_owner_count": float(self.tracked_owner_count),
            "bundle_tracked_account_count": float(self.tracked_account_count),
            "bundle_seconds_since_last_event": (
                float(self.seconds_since_last_bundle_event)
                if self.seconds_since_last_bundle_event is not None
                else nan
            ),
        }


class CausalBundleTracker:
    def __init__(
        self,
        *,
        total_supply: float,
        initial_accounts: Iterable[InitialBundleAccount],
        balance_events: Iterable[BundleBalanceEvent],
        transfer_events: Iterable[BundleTransferEvent] = (),
        coverage: BundleCoverage,
    ) -> None:
        if total_supply <= 0:
            raise ValueError("total supply must be positive")
        accounts = tuple(initial_accounts)
        if not accounts:
            raise ValueError("initial bundle account set cannot be empty")
        for account in accounts:
            account.validate()
        if len({account.token_account for account in accounts}) != len(accounts):
            raise ValueError("initial bundle token accounts are duplicated")
        self.total_supply = total_supply
        self.initial_accounts = accounts
        self.initial_tokens = sum(account.tokens for account in accounts)
        self.known_owners = frozenset(account.owner for account in accounts)
        self.coverage = coverage
        self.balance_events = tuple(sorted(balance_events, key=lambda event: event.order_key))
        self.transfer_events = tuple(sorted(transfer_events, key=lambda event: event.order_key))
        for event in self.balance_events:
            event.validate()
        for event in self.transfer_events:
            event.validate()
        if len({event.order_key for event in self.balance_events}) != len(self.balance_events):
            raise ValueError("duplicate bundle balance events")

    def snapshot(self, observation_epoch: int) -> BundleStateSnapshot:
        if observation_epoch <= 0:
            raise ValueError("observation epoch must be positive")
        if not self.coverage.valid_at(observation_epoch):
            return BundleStateSnapshot(
                observation_epoch=observation_epoch,
                available=False,
                known_owner_remaining_tokens=None,
                known_owner_remaining_supply_pct=None,
                known_owner_retention_pct=None,
                unattributed_outflow_tokens=None,
                unattributed_outflow_supply_pct=None,
                tracked_owner_count=len(self.known_owners),
                tracked_account_count=len(self.initial_accounts),
                seconds_since_last_bundle_event=None,
                coverage_complete_through_epoch=self.coverage.complete_through_epoch,
            )

        balances = {account.token_account: account.tokens for account in self.initial_accounts}
        owners = {account.token_account: account.owner for account in self.initial_accounts}
        last_event_epoch: int | None = None
        for event in self.balance_events:
            if event.epoch > observation_epoch:
                break
            if event.owner in self.known_owners:
                owners[event.token_account] = event.owner
                balances[event.token_account] = event.post_balance
                last_event_epoch = event.epoch

        unattributed_outflow = 0.0
        for event in self.transfer_events:
            if event.epoch > observation_epoch:
                break
            if (
                event.source_owner in self.known_owners
                and event.destination_owner not in self.known_owners
            ):
                unattributed_outflow += event.tokens
                last_event_epoch = max(last_event_epoch or event.epoch, event.epoch)

        remaining = sum(
            balance for account, balance in balances.items()
            if owners.get(account) in self.known_owners
        )
        return BundleStateSnapshot(
            observation_epoch=observation_epoch,
            available=True,
            known_owner_remaining_tokens=remaining,
            known_owner_remaining_supply_pct=remaining / self.total_supply * 100.0,
            known_owner_retention_pct=(
                remaining / self.initial_tokens * 100.0 if self.initial_tokens else 0.0
            ),
            unattributed_outflow_tokens=unattributed_outflow,
            unattributed_outflow_supply_pct=(
                unattributed_outflow / self.total_supply * 100.0
            ),
            tracked_owner_count=len(self.known_owners),
            tracked_account_count=len(balances),
            seconds_since_last_bundle_event=(
                observation_epoch - last_event_epoch
                if last_event_epoch is not None
                else None
            ),
            coverage_complete_through_epoch=self.coverage.complete_through_epoch,
        )
