# Strategy 5 — impulse microscalp

## Objective

Use Strategy 4's volume-first discovery shape with deliberately lighter vetting,
then manage every funded signal as a short fixed-size scalp. Strategy 5 never
increases position size and uses one funded exit rule: sell on a completed red
one-minute Heikin Ashi candle.

Strategy 4 remains an independent runner strategy. A token may complete a Strategy
5 scalp and later qualify independently for Strategy 4.

## Entry

Strategy 5 deliberately admits more noisy opportunities than Strategy 4:

- Jupiter radar promotes after two positive decisions among the last three
  determinate observations; cached samples are neutral.
- Discovery keeps the market-cap universe, five-minute buy-volume floor, at least
  50% buy share, fresh activity, and the high-turnover exception.
- Every promoted token is investigated; there is no simultaneous-candidate cap.
- Helius applies one 15-second exact-flow gate: market cap, at least
  `max($10k, 0.5% mcap)` buys, at least 50% buy share, buying present, and price
  not declining over the window.
- Passing that gate funds immediately. There is no virtual probe or separate
  overwhelming-flow/retained-displacement branch.
- Funding is always one fixed $50 position. There is no scaling, averaging, or
  compounding after entry.

Strategy 4's later sizing and exit machinery is intentionally not inherited.

## Exit

- The only funded exit is a completed red one-minute Heikin Ashi candle.
- The current unfinished minute does not count.
- No hard stop, take-profit, trailing stop, negative-flow exit, buy-exhaustion
  exit, max-hold exit, partial exit, or scale-out.
- Paper execution model: 50 bps entry slippage, 50 bps exit slippage, and 30 bps
  round-trip fees, inherited from Strategy 4.

Entry thresholds use Strategy 5 environment variables (`S5_*`) with Strategy 4's
current defaults. Exit behavior is intentionally minimal.

## Commands

- `s5` — health and running statistics.
- `s5watch` — continuously refresh status.
- `s5trades` — funded scalp ledger.
- `s5replay MINT "YYYY-MM-DD HH:MM:SS" "YYYY-MM-DD HH:MM:SS"` — historical replay
  using Strategy 4's immutable raw transaction cache when available.
