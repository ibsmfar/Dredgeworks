# Direct PumpSwap construction

Current CLI and paper probe use `DirectPumpSwapBroker` in `direct_pumpswap.py`. Jupiter is no longer used for swap quotes, instructions or SOL/USD in those paths. `broker.py` retains its historical Jupiter implementation for preserved tests/reproduction scripts; the direct subclass reuses only signing, RPC submission, status/expiry handling and identical-byte rebroadcast. No routing fallback to Jupiter. Coinbase public SOL-USD spot supplies sizing/reporting FX at the existing refresh cadence; frozen model and feature arithmetic are unchanged, but a different FX provider can change observed numeric inputs.

## Construction

Read and validate pool, mint, fee config and vault accounts from RPC. Mutable pool state and reserves are batched at the same context slot. Compute integer exact-input quotes, fee tiers and ceiling-rounded fees locally, including signed virtual quote reserves and retained protocol/creator fee buckets. Bind watched pool, mints, user, token programs, exact input and finite minimum output directly into PumpSwap instructions. Derive user ATAs, event authority, volume accumulator and fee config PDAs locally. Create/wrap/close transient WSOL inside the transaction, without sweeping pre-existing WSOL balances. Check fee, setup, token amount, SOL debit and protected balance in unsigned simulation before inherited signing can occur. Submission stays through Helius.

Uses `buy_exact_quote_in_v2` and `sell_v2`. Supports WSOL-quoted non-cashback pools and SPL Token / Token-2022 metadata extensions. Rejects cashback pools (these require a separate legacy account layout), non-WSOL quotes, transfer-fee/hook and unrecognized mint extensions explicitly. This is a support boundary, not evidence that those variants are untradeable. No silent zero-fee or reserve fallback.

Protocol references:
- https://github.com/pump-fun/pump-public-docs/blob/main/docs/PUMP_SWAP_README.md
- pump-rust-client 0.2.0, preserved client IDL/math in `evidence/suffix_20261005/`; v2 account builder in the SDK source was checked, including buyback recipient ATA rather than wallet at index 14.
- `direct_pumpswap_idl.json` is the minimal schema extraction (WSOL only needs the first fee schedule); SHA256 f20e40e38c83ca6b25abdd7c55eeb4e7c2249b7eadca76eade6bc0d65877ddba.

## Verification

104 offline tests pass, including 13 new direct-builder checks: mainnet fixture quote/output parity; account ownership and truncation; retained fees; disabled trading; encoded pool/wallet/input/minimum; exact sell lot; inventory, existing WSOL, fee/setup/protected reserve rejection; failed slippage simulation without signing. Existing signing tests use disposable keys and mocked RPC.

Read-only mainnet evidence in `evidence/direct_pumpswap_20261005/`: unsigned buys simulated successfully on three pools with exact quote/output matches. Latest build plus simulation times: 0.440, 0.381 and 0.313 seconds. An earlier moving-market simulation correctly rejected at custom error 6040 (minimum output); it was not sent. Unsigned atomic buy/sell simulation also passed: 869 bytes, 130432 compute units. Its intermediate sell amount was chosen from a preceding simulation; market movement left simulated residual tokens, so this is instruction validation, not a fully liquidated real round trip or realized profit. Standalone sell validation is offline-tested; standalone real fills for this new path remain unverified.

No private wallet key loaded in these probes; only the public owner is supplied. Zero signatures, `sigVerify:false`, no sendTransaction calls. No live launch or user process control. Existing evidence preserved. Funding hash unchanged: b652fcdd24a42956ab40978d71fdf08161432801bb9b5590b47155c9e405c8b9.

## Stopped second run — reconciliation still needed

User stopped run beginning at ledger event 4155. At stop, ledger had seven unsold filled positions plus unresolved sell and buy attempts. Read-only receipt lookup found the pending buy successful. Receipt amount 4,215,972 lamports exceeds its 4,144,852-lamport reservation by 71,120; `Engine.fill` rejects it with Buy exceeds reservation. Do not silently raise limits or fabricate reconciliation. Pending sell had no receipt at observation.

Later confirmed token-account reads found no nonzero balances, and three ledger-open mints had zero on-chain balances. User was asked whether they sold/moved tokens externally; no answer was available while writing this note. Ledger was not edited, and state has not been reset. `--new-session` should remain refused with this unresolved ledger. Reconcile external transactions and actual cash/deposits first; old filled lots must not be re-sold. These facts are separate from direct builder validation.

## Superseding exit-price policy

User subsequently requested immediate disposal at any available price. Sell minimum output is now zero; buy minimum remains the 1% slippage bound. This supersedes the finite-minimum-output description for sells above. Quote estimates remain for measurement. Inventory and fee/reserve checks still apply. 104 offline tests and unsigned mainnet zero-minimum buy/sell simulation passed; live zero-minimum exits remain unverified. Evidence: `evidence/exit_no_minimum_20261005/`.
