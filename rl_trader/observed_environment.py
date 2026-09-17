"""Deliberately simple paper fills, not an AMM simulator or live execution claim."""
from math import log

from .config import OBSERVED_SCHEMAS, OBSERVED_EXECUTION
from .environment import ReplayEnvironment, StepResult


class ObservedPriceEnvironment(ReplayEnvironment):
    def __init__(self, trajectory, config, *, track_equity_path=False):
        config.validate()
        trajectory.validate()
        if config.execution_model != OBSERVED_EXECUTION or trajectory.feature_schema_version not in OBSERVED_SCHEMAS:
            raise ValueError("observed-price replay requires its matching corpus and execution contract")
        self.trajectory, self.config = trajectory, config
        self._interval = config.decision_interval_seconds
        self.track_equity_path = track_equity_path
        self.reset()

    def _mark_equity(self, index):
        # Inventory is marked, not declared sold. Charge an estimated exit cost
        # in the mark; a terminal residual is explicitly reported as unrealized.
        price = float(self.trajectory.mark_prices_usd[index])
        exit_multiplier = (1 - self.config.slippage_fraction) * (1 - self.config.pool_fee_fraction)
        return max(0., self.cash + self.tokens * price * exit_multiplier)

    def _paper_rebalance(self, index, requested):
        price = float(self.trajectory.mark_prices_usd[index])
        quote = float(self.trajectory.quote_reserves_usd[index])
        if price <= 0 or quote <= 0:
            return False, 0.
        gross_equity = self.cash + self.tokens * price
        difference = requested * gross_equity - self.tokens * price
        if abs(difference) < 1e-9 * max(1., gross_equity):
            return True, 0.
        cap = quote * self.config.max_trade_to_quote_reserve
        fee = self.config.network_fee_usd_per_swap
        if difference > 0:
            multiplier = (1 + self.config.slippage_fraction) * (1 + self.config.pool_fee_fraction)
            notional = min(difference, cap, max(0., self.cash - fee) / multiplier)
            if notional <= 0:
                return False, 0.
            self.tokens += notional / price
            self.cash = max(0., self.cash - notional * multiplier - fee)
            # Spending all available cash satisfies a full-exposure request even
            # though costs reduce the acquired notional.
            filled = difference <= cap and (requested == 1 or notional >= difference * (1 - 1e-9))
        else:
            multiplier = (1 - self.config.slippage_fraction) * (1 - self.config.pool_fee_fraction)
            notional = min(-difference, cap, self.tokens * price)
            if notional <= 0 or self.cash + notional * multiplier < fee:
                return False, 0.
            self.tokens = max(0., self.tokens - notional / price)
            self.cash += notional * multiplier - fee
            filled = notional >= -difference * (1 - 1e-9)
        return filled, notional

    def step(self, action):
        if self._terminal or not 0 <= action < self.action_count:
            raise ValueError("terminal episode or invalid action")
        index = self._decision_index
        next_index = min(index + self._interval, len(self.trajectory.timestamps_ms) - 1)
        before = max(self._mark_equity(index), self.config.bankruptcy_equity_floor_usd)
        requested = self.config.exposure_levels[action]
        fill_index = next((j for j in range(index + 1, next_index + 1)
                           if self.trajectory.executable_buy[j] and self.trajectory.executable_sell[j]), None)
        # An order expires at the next decision, rather than waiting minutes
        # and filling at a future price selected with hindsight.
        prefix_end = fill_index if fill_index is not None else next_index + 1
        path = ([self._mark_equity(j) for j in range(index, prefix_end)]
                if self.track_equity_path else None)
        filled, traded = (self._paper_rebalance(fill_index, requested)
                          if fill_index is not None else (requested == 0 and self.tokens == 0, 0.))
        if filled:
            self.target_exposure = requested
        if traded:
            self.last_change_index = fill_index
        self.last_action_unfilled = not filled
        if path is not None and fill_index is not None:
            path.extend(self._mark_equity(j) for j in range(fill_index, next_index + 1))
        after = max(self._mark_equity(next_index), self.config.bankruptcy_equity_floor_usd)
        done = next_index == len(self.trajectory.timestamps_ms) - 1
        self.bankrupt = after <= self.config.bankruptcy_equity_floor_usd
        self._decision_index, self._terminal = next_index, done
        info = {"campaign_id": self.trajectory.campaign_id,
                "timestamp_ms": int(self.trajectory.timestamps_ms[index]),
                "fill_timestamp_ms": int(self.trajectory.timestamps_ms[fill_index]) if traded else None,
                "requested_exposure": requested, "filled": filled, "traded_usd": traded,
                "equity_before": before, "equity_after": after, "bankrupt": self.bankrupt}
        if path is not None:
            info["equity_path"] = path
        if done:
            info.update(terminal_inventory_mark_only=self.tokens > 0,
                        terminal_inventory_value_usd=max(0., after - self.cash),
                        terminal_cash_usd=self.cash)
        return StepResult(None if done else self._observation(), log(after / before), done, info)
