# Final bounded paper and unsigned timing check — October 5

Evidence folder: `evidence/paper_20261005T194909Z`. Run lasted 300.005 seconds and stopped cleanly. No wallet private key loaded, no signing, no submission. Fixed model/funding unchanged.

Production feed with corrected reservation policy: four graduations, all SOL, all four activated. 1,836 predictions, 947 above frozen cutoff, 137 paper entries. 127 paper closes (65 take-profit, 62 stop-loss), ten open at stop. 810 signals skipped by the ten-position cap; zero fee-budget skips. Paper network-fee assumption charged 2,640,000 lamports; setup-deposit assumption locked 20,000,000 (5m once per mint). Gross realized paper PnL 39,006,006 lamports is a mark-based simulation, not executable profitability. Quote/build sampling runs beside paper trading; paper fills do NOT wait for or require a successful unsigned build.

Unsigned timing sampled on actual newly accepted model signals (at most one concurrent request, ten-second sampling interval, maximum twenty checks): nine buy builds, eight successful unsigned mainnet simulations. Successful signal-to-build age 0.3689–0.5264 seconds; all below the one-second admission limit. One initial request returned Jupiter HTTP 400; its exact reason was not captured, so do not assert router indexing delay as established fact. No retry of that same stale signal. Three supplemental builds on a previous probe coin passed in 0.3677–0.4607 seconds; these are not fresh-signal tests. This does not benchmark a full two-worker live queue or network landing/confirmation. Separate sell fills remain unverified.

Network: one discovery subscription plus four individual pool subscriptions; 130,319,135 bytes JSON text. No whole-PumpSwap stream. No activation failures observed with context-lag retry code present; the retry branch itself has no production invocation counter and is not proven exercised.

## Reserve-check issue found and repaired

During the run, the fourth coin was disabled after 53 reserve mismatches. Post-run confirmed-history triage examined a bounded 1,000-transaction sample from that pool and found thirteen reproducible mismatches (four sells, nine buys). Each had nonzero holder_rewards equal to coin_creator_fee; the prior reconstruction added both, while physical vault balances showed just one retained amount. The retained-protocol component remains protocol_fee minus buyback_fee. A preserved full sell receipt independently shows pool WSOL transfers of 88,966,583 to the user and 22,512 to buyback, matching the final physical balance.

`market.py` now accepts this shared creator/holder amount ONLY when the two fields are equal and the resulting balance exactly matches the next event's pre-balance or final vault balance. No unchecked fee subtraction, schema truncation, feature change or model change. Unexplained one-lamport differences still reject.

73 tests pass. Patched replay over the same bounded confirmed-history range: 1,000 transactions, 237 swap reserve checks, thirteen shared-fee cases, zero errors (`patched_reserve_verification_final.json`). Earlier `patched_reserve_verification.json` records the intermediate sell-only repair, which still rejected nine buys; it is retained as historical evidence. The final patch covers both observed directions. The patch was not loaded into the five-minute process; its verification is confirmed-history replay plus tests, not a second production stream run. Do not retroactively repair the paper ledger or claim all 53 errors were individually reproduced from this sample.

## Current boundary

Speculative setup reservation removal is verified on production-feed paper; current buy builder timing is below one second in eight successful fresh samples. Frozen model and funding hashes preserved. Signing remains disabled. Continuous twelve-hour/reconnect coverage, real separate order landing, real receipt/restart reconciliation, and executable PnL remain unverified. The new shared-fee arithmetic has captured production-data verification but no subsequent live-feed run. No unattended job remains from this check.
