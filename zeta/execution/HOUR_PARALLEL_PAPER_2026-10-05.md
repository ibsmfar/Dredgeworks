# One-hour cap comparison — operator launch

Implemented October 5, 2026. Not yet validated by an hour-long production run.

```sh
cd /Users/ibrahim/anon_code/kill_trenches
zeta/.venv/bin/python -u -m zeta.execution run --live-pilot --new-session --entry-seconds 3600 --parallel-paper
```

This command signs and submits REAL trades when the operator runs it. The live account retains its original funding allocation, protected balance, $0.50 lots and $5/10-position cap. No replenishment or capital expansion. Fees or available trading cash can restrict activity before the hour ends. A new session requires a previously closed, flat and reconciled ledger. One hour is permitted only with explicit parallel-paper mode; ordinary pilot limit remains 300 seconds. Frozen model/features/cutoff remain unchanged.

At 3600 seconds stop accepting entries. Continue existing live and simulated positions until +20% / -10% barrier or each lot's 300-second timeout. Execution delays or unavailable prices can extend drain beyond 65 minutes. No forced synthetic liquidation. Ctrl-C preserves state but interrupts management; it is not a liquidation command. Restart without --new-session retains the original deadline. A paper restart invalidates the uninterrupted comparison because missed signals cannot be reconstructed; held simulated lots still drain.

## Comparison contract

Seven independent books: $5, $10, $20, $30, $50, $80, $100 outstanding cost exposure, corresponding to 10/20/40/60/100/160/200 fixed $0.50 lots. Pending entries occupy capacity. Every book starts with the SAME $100 virtual trading bankroll and $50 virtual fee bankroll, converted at initial SOL/USD. These are exposure caps, not total wallet balances. This isolates exposure-cap effects from differing initial wealth. The $5 paper case is therefore NOT an exact clone of the real wallet's remaining cash/fees/accounts. No borrowed simulated capital; depletion reported separately.

Paper receives the exact positive live-model signals BEFORE live capacity filtering, plus the same transaction marks. It runs in a spawned process, does not own the wallet/keypair, never signs or submits, and does not duplicate the transaction stream. Each scenario has two build slots, exit priority, same-mint execution locking and same-mint exit admission blocking. Different coins may enter while others exit, subject to each scenario's cap. Preserve this as an explicit current policy, not a claim of future optimality.

Pricing uses current on-chain PumpSwap accounts and the direct builder's constant-product and fee math. Pool reads are shared across books: up to 15 pools per batch and four getMultipleAccounts calls/second, on the same Helius account. Process isolation avoids blocking the live event loop, but CPU and provider quota are still shared. Failed pools cannot monopolize refresh scheduling. Missing or >2-second-old snapshots cannot fill orders. Buys expire after one second before submission; submitted attempts wait. Token-program/mint validation uses the direct constructor's decoding. Paper quotes are not full transaction simulations.

Build delay assumption: 0.4 seconds. Confirmation/observation delays: deterministic common samples from 26 successful buys and 26 successful sells in direct pilot session 5250, bounded at that session's first drain_complete. No use of subsequent runs. Entries retain 1% minimum output and can fail at their delayed fill price, paying fees. Exits use minimum zero, matching the operator's latest explicit policy. This policy has unsigned verification but no subsequent measured live run yet.

Fees: 10,000 lamports per simulated attempt; estimated new mint account deposit 1,513,840; first user volume account 1,346,200. Deposits are assets locked separately from PnL, no refunds assumed. Concurrent buys do not double-charge the volume account. Approximate own reserve impact is carried forward per scenario; retained-fee redistribution and other traders' reactions cannot be faithfully reconstructed. The baseline market also includes the actual live bot. Larger-load builder/validator congestion, outages, dropped transactions and expiry probabilities are not calibrated from a 26-trade sample. Results are counterfactual estimates, not executable missed profit.

## Outputs

Status prints the exact folder: `zeta/execution/runtime/paper_comparison/<entry-deadline-ms>/`.

- `manifest.json`: caps, virtual bankrolls, fee assumptions, pinned latency observations and limitations.
- `cap_<N>.json`, `cap_<N>_events.jsonl`: per-book state, every attempted lot, fees/deposits, fills, cancellations, reason counts and timestamps.
- `comparison.json`: closed/open counts, wins/losses, average hold/entry/exit times and winning/losing returns, net SOL PnL, dollar cash flows, fees, deposits, blocked signals, RPC errors, priced pools, cap-minus-$5 simulated net SOL, and sampled MTM drawdown.
- `live_baseline.json` and `live_final.json`: actual engine account snapshots; underlying live ledger retains receipts/attempts.
- `COMPLETE.json`: drained paper books; `INVALID.json`: queue overflow/process failure; `INTERRUPTED.json`: interrupted paper worker. Also check each book's `valid` flag: feed gaps and restart invalidate the comparison even if positions later drain.

Interim net realized SOL subtracts all attempted network fees, including fees for still-open entries. Dollar cash flow includes open purchase outflows; interpret as PnL only after all positions close. Also expose initial-FX-converted SOL PnL. MTM quotes liquidate the aggregate held tokens in each pool to account for combined price impact; drawdown samples once per second only with fresh quotes for every holding. Missing samples mean drawdown may be understated. Deposits remain equity assets, not trading profits. Win/loss returns are before per-attempt network fees, which are reported in aggregate net PnL.

## Verification

117 offline tests passed, including cap reservations, common latency sampling, no stale fills, timeout drain, fee/deposit conservation, entry slippage failure, same-mint blocking, concurrent setup charging, own impact, isolated child completion and runtime drain waiting. A read-only three-second provider probe priced one actual pool, zero RPC errors, zero paper entries, zero signed/submitted transactions: `evidence/parallel_paper_read_probe_20261005/`. This proves current account decoding/pricing access, not sustained load or profitability. Funding SHA256 unchanged: `b652fcdd24a42956ab40978d71fdf08161432801bb9b5590b47155c9e405c8b9`.


## Post-experiment recovery fix (next process launch only)

The first hour attempt lost uninterrupted coverage after 33m27s. Original feed-error cause cannot be recovered from its type-only alert. Live also disabled entries following a worker ValueError at 10m24s, so its returns are not a matched full-period control. Preserved partial results: `evidence/experiment_33m_20261005/report.txt` and `summary.json`.

Next-run behavior supersedes the original permanent feed-gap entry stop: a gap sets `valid=false` permanently as a coverage warning, increments `coverage_gaps`, logs a timestamped paper event, clears cached marks/prices and pauses new entries. The first subsequent fresh, eligible model signal resumes paper admission, logs recovery and leaves the coverage warning intact. This does not restore old coins' feature eligibility: `Market.disconnected()` continues fencing old histories; only eligible signals can resume admission. Pending submissions and exits stay managed; unsubmitted buys are cancelled while paused. Restart or queue/process integrity failure still halts paper admission; a resume notification cannot override `halted`.

Feed errors now persist safe stack frame locations, exception type/cause chains, numerical subscription/activation metrics and watched-pool counts. Typed transport failures include fixed reason labels, numeric provider codes, HTTP status where available and WebSocket close codes. Raw provider error messages, exception text, locals, source lines and credential URLs are excluded. Worker and order errors also retain safe stack evidence and position/side. No change to the conservative live-worker failure entry stop until a concrete cause is diagnosed. 122 offline tests pass; no running process was restarted or patched, and these changes have not been production-verified.
