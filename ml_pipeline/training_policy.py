#!/usr/bin/env python3
"""Chronological split and auditable sample-weighting primitives.

These functions intentionally operate without an ML library.  They define the
research contract that every later trainer must follow.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Iterable

from model_contract import recency_weight


@dataclass(frozen=True)
class GroupSpan:
    """Complete causal extent of one grouping unit.

    ``last_label_epoch`` includes the latest future event used by any label in
    the group.  A group whose labels cross a split boundary must not enter the
    earlier split.
    """

    mint: str
    campaign: str
    first_observation_epoch: int
    last_observation_epoch: int
    last_label_epoch: int

    @property
    def key(self) -> tuple[str, str]:
        return self.mint, self.campaign

    def validate(self) -> None:
        if not self.mint or not self.campaign:
            raise ValueError("group identity cannot be empty")
        if not (
            self.first_observation_epoch
            <= self.last_observation_epoch
            <= self.last_label_epoch
        ):
            raise ValueError("group span epochs are inconsistent")


@dataclass(frozen=True)
class SplitAssignment:
    train: frozenset[tuple[str, str]]
    validation: frozenset[tuple[str, str]]
    test: frozenset[tuple[str, str]]
    purged: frozenset[tuple[str, str]]


def assign_chronological_groups(
    groups: Iterable[GroupSpan],
    *,
    train_end_epoch: int,
    validation_end_epoch: int,
) -> SplitAssignment:
    """Assign whole groups without label-boundary or group overlap leakage."""

    if train_end_epoch >= validation_end_epoch:
        raise ValueError("train boundary must precede validation boundary")
    result: dict[str, set[tuple[str, str]]] = {
        "train": set(), "validation": set(), "test": set(), "purged": set()
    }
    seen: set[tuple[str, str]] = set()
    for group in groups:
        group.validate()
        if group.key in seen:
            raise ValueError(f"duplicate group span: {group.key}")
        seen.add(group.key)
        if group.last_label_epoch < train_end_epoch:
            result["train"].add(group.key)
        elif (
            group.first_observation_epoch >= train_end_epoch
            and group.last_label_epoch < validation_end_epoch
        ):
            result["validation"].add(group.key)
        elif group.first_observation_epoch >= validation_end_epoch:
            result["test"].add(group.key)
        else:
            result["purged"].add(group.key)
    return SplitAssignment(**{name: frozenset(items) for name, items in result.items()})


@dataclass(frozen=True)
class TrainingRow:
    mint: str
    campaign: str
    observation_epoch: int

    @property
    def key(self) -> tuple[str, str]:
        return self.mint, self.campaign


def campaign_balanced_recency_weights(
    rows: Iterable[TrainingRow],
    *,
    reference_epoch: int,
    half_life_days: float | None,
) -> list[float]:
    """Balance total campaign influence, then apply campaign-level recency.

    Every row in one campaign receives the same recency multiplier based on the
    campaign's first observed timestamp.  This avoids accidentally calling
    thousands of highly correlated rows thousands of independent examples.
    Returned weights have mean one.
    """

    values = list(rows)
    if not values:
        raise ValueError("cannot weight an empty training set")
    counts = Counter(row.key for row in values)
    first_epoch: dict[tuple[str, str], int] = {}
    for row in values:
        if row.observation_epoch > reference_epoch:
            raise ValueError("training row occurs after the recency reference")
        first_epoch[row.key] = min(first_epoch.get(row.key, row.observation_epoch), row.observation_epoch)
    raw: list[float] = []
    for row in values:
        age_days = (reference_epoch - first_epoch[row.key]) / 86_400.0
        campaign_weight = recency_weight(age_days, half_life_days)
        raw.append(campaign_weight / counts[row.key])
    mean = sum(raw) / len(raw)
    return [value / mean for value in raw]


def aggregate_weight_by_group(
    rows: Iterable[TrainingRow], weights: Iterable[float]
) -> dict[tuple[str, str], float]:
    result: dict[tuple[str, str], float] = {}
    values = list(rows)
    weight_values = list(weights)
    if len(values) != len(weight_values):
        raise ValueError("row and weight lengths differ")
    for row, weight in zip(values, weight_values, strict=True):
        result[row.key] = result.get(row.key, 0.0) + weight
    return result
