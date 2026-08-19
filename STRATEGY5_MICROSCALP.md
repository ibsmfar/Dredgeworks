# Strategy 5 — impulse microscalp

## Objective

Harvest the brief manufactured buying impulses that Strategy 4 correctly notices
but that often fail to become sustained runners. Strategy 5 does not wait for a
regime change and never increases position size.

Strategy 4 remains an independent runner strategy. A token may complete a Strategy
5 scalp and later qualify independently for Strategy 4.

## Entry

- Jupiter trending discovery: four qualifying 30-second pulses.
- Helius exact-flow investigation after promotion.
- Use the inherited Strategy 4 volume, buy-share, activity, and advancing-price
  gates. Record buyer concentration for analysis, but do not block a scalp on it.
- Require the exact Helius price to have advanced 3–30% over the immediately
  preceding 30 seconds. Strategy 5 deliberately admits noisy 3–10% continuation
  bursts because its job is to harvest volatility, not identify durable coins;
  above 30% remains increasingly late.
- Begin with a separate $500 paper account and deploy its currently available
  balance immediately when that gate qualifies.
- Only one funded scalp can be open at a time. Realized gains and losses change
  the size of the next trade, so the experiment measures wallet survival rather
  than assuming an unlimited sequence of fresh $500 stakes.
- No virtual probe, throttle, averaging, or compounding.
- One still-active impulse can produce only one scalp. A new trade requires a
  genuine lull followed by four fresh qualifying Jupiter pulses, preventing the
  same elevated five-minute counters from repeatedly re-triggering entries.

## Exit

- Hard take-profit: +4% executable net return after modeled exit slippage and fees.
- The ordinary trailing exit is effectively disabled below +100%; this version
  takes the fixed scalp instead of trying to convert it into a runner.
- Profitable flow decay cannot pre-empt the +4% target.
- Hard loss cap: -15% executable net; a gap-through loss can be worse.
- Fast negative-flow confirmation: three seconds.
- Maximum hold: 60 seconds.
- Paper execution model: 50 bps entry slippage, 50 bps exit slippage, and 30 bps
  round-trip fees, inherited from Strategy 4.

All thresholds are Strategy 5 environment variables (`S5_*`) and can be replayed
without changing Strategy 4.

## Commands

- `s5` — health and running statistics.
- `s5watch` — continuously refresh status.
- `s5trades` — funded scalp ledger.
- `s5replay MINT "YYYY-MM-DD HH:MM:SS" "YYYY-MM-DD HH:MM:SS"` — historical replay
  using Strategy 4's immutable raw transaction cache when available.

## Initial questions

- Does the executable first-three-minute MFE cover fees and losing scalps?
- Is fixed +10% superior to +15%, +20%, or flow-decay-only exits?
- Does the inherited 75-second exact-flow gate enter too late for microscalping?
- Do repeat impulses on one token remain profitable after realistic cooldowns?

## Initial exact-flow study

Runs 17–19 provided 82 usable historical entries with exact swap-level price paths
after excluding CATE, the known-late DPG case, and one discontinuous price path.
Run 17 was used for discovery and runs 18–19 as a chronological holdout.

The original 10–30% impulse band selected 20 entries. A +4% executable-net target, -15%
stop, and 60-second deadline produced 16 wins, four losses, +3.55% mean return,
$35.46 P&L on fixed $50 stakes, 2.45 profit factor, and $12.94 maximum sequential
drawdown. Both chronological subsets were positive. This is encouraging but still
a small, threshold-searched paper sample—not proof of live edge.

The live all-balance experiment intentionally carries much greater dollar risk
than this fixed-$50 study. Its purpose is to measure whether the signal survives
sequential compounding and realistic gap-through losses before any real capital
is considered.

The broader live experiment records 3–5%, 5–10%, 10–20%, and 20–30% entry
impulses separately so the additional garbage can be judged by realized EV rather
than assumed quality.
