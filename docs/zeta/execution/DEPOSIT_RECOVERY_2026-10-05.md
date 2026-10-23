# Confirmed buy / unexpected deposit recovery

The unresolved signature in `evidence/pending_buy_20261005/receipt.json` finalized successfully: bought 1,163,613,122 atomic tokens for 4,118,107 lamports, paid 10,000 network fee and 1,513,840 account deposit. Read-only chain check confirmed the tokens remained in the wallet. Position `84f311d8ea3b444e85a0e64c6cae52b5` retained only 20,000 fee reserve with 1,382,058 available. The old fill handler therefore raised before recording real inventory; normal timeout handling never saw an OPEN position.

Direct setup estimation incorrectly relied on wallet balances from separate RPC snapshots. Concurrent activity in another mint can hide a real deposit; a regression test reproduces this. Exact historical wallet snapshots were not retained, so concurrency is a supported mechanism rather than conclusively proved historical timing. Setup estimation now sums positive lamport changes of the user's token account and volume accumulator returned by simulation. The wallet-delta check and protected-balance checks remain additional guards.

Confirmed fill handling now records actual costs and inventory even when the estimate was insufficient. It consumes available fee allocation, retains already-reserved exit fees, and records any unavoidable incurred shortfall as `fee_deficit_lamports`. The funding identity includes that explicit debt; it is NOT new funding or permission to spend more. Any deficit blocks new buys, including after restart. Existing exits use their reserved fees. Original funding and protected reserve are unchanged. Recovery's wallet reconciliation subtracts the already-incurred deficit from accounted cash requirements rather than misrepresenting the wallet balance.

Evidence: `evidence/deposit_recovery_20261005/offline_replay.sqlite` is an isolated SQLite backup, not the live journal. Replayed exact finalized receipt produces EXIT_REQUIRED (timeout), 1,163,613,122 tokens, 10,000 reserved exit fee, 131,782-lamport deficit, unchanged protected reserve and disabled entries. `result.json` records the result. 124 tests pass, including wallet-credit/deposit race, overrun inventory recognition, duplicate-fill idempotency, reserved-fee exit and blocked subsequent entries.

No live journal edits, signing or submission were performed during diagnosis. Last process check found no existing engine. Operator recovery command, using the existing CLOSED entry window (do not add --new-session):

```
cd /Users/ibrahim/anon_code/kill_trenches
zeta/.venv/bin/python -u -m zeta.execution run --live-pilot
```

This signs/submits the overdue exit when the operator launches it. It does not open a new entry window. Confirm actual liquidation and reconcile the explicit fee shortfall before any future entry run. Software fix is offline-tested; recovery/exit has not yet been production-verified.


## Superseding fee admission policy

The permanent deficit gate has been removed at the user's direction. `available_fee_funds()` now returns max(0, fees_available - fee_deficit_lamports). Buy admission and incremental setup reservations check that spendable amount. A recorded historical deficit does not itself disable entries, including on restart. Confirmed receipts continue to recognize actual inventory and paid costs; allocated exit reserves stay usable. Funding identity and protected reserve are unchanged. 127 tests pass, including admission with a historical deficit and sufficient funds, rejection of phantom fee funds, and setup accounting after overruns.

Current wallet verified at 226,222,878 lamports, no active inventory or unresolved orders. Protected reserve 125,751,660; unprotected liquid balance 100,471,218. Separate fee allocation is actually exhausted: 39,192,200 locked in deposits and 2,856,802 paid fees against initial 41,917,220 (131,782 overrun). This is a present allocation shortage, not a historical-error lock. No live ledger/funding changes or budget transfer performed. A proposed 20,000,000-lamport internal transfer from trading to fee allocation would leave 80,603,000 trading cash and 19,868,218 net available fee cash, without increasing total budget or touching reserve. Requires explicit allocation decision; proposal/evidence saved in `evidence/fee_admission_20261005/result.json`.
