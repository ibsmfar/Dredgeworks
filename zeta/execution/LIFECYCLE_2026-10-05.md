# Lifecycle and cost-bounded paper check, October 5

Changes:
- Reserve both entry and exit setup/fee ceilings upfront, matching what the broker permits on each side. Previously entries reserved two network fees but only one setup allowance; exit reservation could subsequently fail. With the current 5m setup ceiling this conservatively limits initial pending entries to four under the unchanged 41,917,220-lamport fee allocation. The ten-position/$5 acquisition limit is unchanged and remains an upper bound.
- Optional `Runtime(..., paper_costs=True)` charges the configured network ceiling per paper fill and the setup ceiling once per mint. `probe(300, costs=True)` uses the selected pilot settings. These are synthetic cost assumptions; mark fills still omit slippage, quote rejection and real landing delay. Ordinary paper mode retains its previous behavior.
- Reject an existing owner WSOL account before signing rather than letting cleanup sweep preexisting tokens/rent into proceeds. Newly created temporary WSOL closes within the same transaction; persistent coin accounts remain open for independent lots. Unexpected receipt refunds still stop reconciliation rather than count as profit. Account rent recovery is not implemented.
- First five-minute probe observed `RPC error -32016: getTransactionsForAddress` during initial catch-up. [Agave's error definition](https://github.com/anza-xyz/agave/blob/master/rpc-client-api/src/custom_error.rs) identifies this as MinContextSlotNotReached. Added at most six attempts for this exact error on the same range/page, with 0.25/0.5/1/2/4-second backoff under the existing 30-second activation bound. Other errors still fail; overlap/order validation is unchanged. This does not prove the cause of all earlier activation failures.

Verification boundaries:
- 69 tests pass. Synthetic receipts pass through the production Runtime/Engine reconciliation path for two independent lots sharing inventory, separate exits, a lost submission response, restart with an unresolved exit, a failed exit followed by retry, and duplicate reconciliation. Account deposit, fees, gross proceeds and protected reserve stay separate. No signer/network is used in these tests.
- Tests explicitly verify the two-sided setup reservation and rejection of preexisting WSOL; targeted retry tests cover eventual success and exhaustion while preserving the query range.
- Updated unsigned mainnet buy simulation passed with the WSOL guard (`evidence/orders_20261005/unsigned_buy_after_guard.json`): 140,023 CU, 4,164,166 input lamports, 10,000 fee, 2,860,040 net setup debit. No private wallet key was loaded or transaction submitted.
- The bounded production-feed paper run starts from source hashes stored alongside its ledger. The subsequently added WSOL guard and context-lag retry were not loaded into that running process. Do not describe that run as production validation of either change.

Real signing remains disabled. Separate live sell landing, real account-deposit reconciliation/recovery, restart inventory checks against a traded wallet, and twelve-hour/reconnect completeness remain unverified. The current probe covers pool transactions, not every venue involving the token. No model, feature order, cutoff, wallet funding, unrelated process or archived artifact was changed.

## Five-minute production-feed result

Evidence: `evidence/paper_20261005T193212Z/result.json` and `paper.sqlite`. Duration 300.002 seconds; nine graduations (eight SOL, one outside frozen-model scope); seven completed eligible activations; 4,264 predictions; 2,167 positive signals; seven paper entries, four closes, three open at stop. Close reasons: {"take_profit": 4}. Fee-budget skips: 2,160; no account alerts. Simulated network fees: 110,000 lamports; simulated locked deposits: 10,000,000. Gross paper realized PnL: 3,341,944 lamports, not executable profitability. All positions and balances are synthetic.

Received 263,887,205 bytes of JSON text across one discovery subscription and at most nine individual pool subscriptions; no whole-PumpSwap subscription. This is about 264 MB uncompressed application payload, not measured billed network traffic. Production bandwidth at twelve-hour concurrency remains a material unknown. Only bounded samples, counters and the paper ledger were saved.

One SOL pool remained disabled after the observed -32016 catch-up failure. The one non-SOL pool accounts for the ineligible replay count; it is intentionally excluded by the frozen model. The retry patch added during this run has only offline verification. The probe stopped cleanly; no real trades, no signing, no wallet-key loading. Funding file unchanged.

## Superseding reservation change — user requested removal

Removed speculative per-entry setup reservations, including the exit setup allowance. Signal-time reservation is now only two network fees (20,000 lamports total); simulated setup debit is allocated from the existing fee budget before sending, then reconciled to receipts. Paper cost scenarios still charge their explicitly synthetic per-mint setup assumptions. No fixed capital budget or per-transaction cost ceiling was raised. Previously reserved ledgers are retained unchanged; old evidence is historical.

The 2,160 skips were not measured price/slippage/fee violations: the paper run made no quotes for them. Each was rejected by the speculative 10,020,000-lamport reservation requirement. Reconstructed free fee-budget / deficit / count: 1,837,220 / 8,182,780 / 1,381; 6,837,220 / 3,182,780 / 76; 6,817,220 / 3,202,780 / 9; 6,777,220 / 3,242,780 / 694. Already earmarked money caused these shortages; actual fee-budget depletion was not observed.

70 tests pass. Regression test admits all ten pending $0.50 entries using just 200,000 lamports of network reserves; an eleventh hits the intended position cap. Actual setup remains bounded by available fee funds. Updated policy has offline coverage, not a new production paper run.
