# Zeta small live pilot: user decisions

Status: design decisions recorded; this note does not indicate a running trading engine or completed live validation. Preserve the frozen model and cutoff in FROZEN_CURRENT.json.

## Capital and loss tolerance

Later user funding instruction supersedes the nominal dollar totals below: wallet holds approximately $30 in SOL; use no more than half its current SOL. At first verified balance snapshot, pin a fixed lamport budget of half that balance and protect the other half. Allocate two-thirds of that pilot budget to trading and one-third to fees/setup. Do not automatically expand it for deposits or price appreciation. Retain $0.50 entries and $5 simultaneous acquisition cap. Balance snapshot is now pinned in `zeta/execution/runtime/funding.json`: initial 251,503,319 lamports, protected 125,751,660, trading 83,834,439, fees/setup 41,917,220. These are fixed historical allowances, not a current balance quote.

- Each positive prediction may create a separate $0.50 entry.
- Starting trading bankroll: $10. Maximum total acquisition capital committed at once: $5, including pending buys (at most ten full-size entries).
- Separate fee allocation: $5. Do not silently use this as additional trading capital or replenish either budget.
- User explicitly accepts losing the entire $10 trading bankroll; no smaller cumulative-loss stop is requested. Notify the user if that bankroll is exhausted. Also report inability to fund another $0.50 entry, distinguishing cash temporarily tied up in positions from actual exhaustion.
- Track the fee budget separately and notify on depletion. No automatic top-ups.

## Position and execution behavior

Each entry owns its actual filled token quantity, fill price, and timer, even when multiple entries share a mint and wallet. Coordinate reservations and sells to avoid double spending inventory. Reserve purchase capacity when an order is pending; reconcile unknown outcomes before replacing orders.

Attempt exits at +20%, -10%, or 300 seconds after the actual entry fill. The timeout clock runs independently of incoming swaps. Triggered, submitted, landed, failed, and unresolved exits are distinct states; a failed exit is still an open position. Actual exit prices can overshoot either barrier. Reconcile positions and pending orders after restart before new buys.

## Required real-world measurements

The purpose of this pilot is to measure what survives real execution, including external factors, rather than assume replay returns are obtainable.

- Actual entry/exit token amounts and fill prices; gross and net realized PnL; cash, committed capital, open inventory, bankroll curve and drawdown. Label cost-basis versus marked-to-market values explicitly and flag stale marks.
- Fees itemized per attempted transaction, including failed attempts: network/priority fees, tips and identifiable pool/router fees. Track account-creation deposits and recoveries separately from permanent costs. Avoid double-counting fees already reflected in fills.
- Slippage: record the signal/reference price, pre-submission quote and expected output for the exact order size, minimum output, and actual fill. Distinguish signal-to-fill movement from quote-to-fill slippage; missing quotes are missing evidence, not zero slippage.
- Timestamp feed receipt, feature completion, prediction, submission, observed landing and confirmation; report latency distributions and tails, separately for entries and exits. Do not claim exact chain-to-client latency from coarse chain timestamps.
- Failed/rejected/expired orders, retries, ambiguous outcomes, disconnections, stale data, and time spent unable to exit. Record triggered exit reason versus actual completion.
- Count positive signals, accepted entries and skips by cause (exposure cap, cash, stale state, execution backlog or other errors). This measures whether the ten-position limit constrains participation without changing it during the pilot.
- Preserve equal-coin weighting for model headline metrics. Actual dollar PnL and budget accounting remain sums of actual cash flows; label the distinction clearly.

## Scope and remaining implementation decisions

Bulk transaction archiving to the external drive is deferred. Future analysis storage must be isolated from execution failures and bounded against backlog growth. Minimal own-order/position recovery records and execution measurements are still required locally; never record private keys.

User expects small slippage but no numerical slippage limit has been agreed. A finite minimum-output policy and fee limits remain implementation decisions to resolve before launch; unlimited slippage is not implied. Wallet setup and runtime implementation are completed; live readiness is NOT established. See `zeta/HANDOFF_2026-10-05.md` and `zeta/execution/readiness.json` for validation gaps.
