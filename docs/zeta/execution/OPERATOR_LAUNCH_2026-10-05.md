# User-operated automatic signing/submission

Current October 6 twenty-minute prepared-dispatch test (supersedes the five-minute launch below):

```sh
cd /Users/ibrahim/anon_code/kill_trenches && zeta/.venv/bin/python -u -m zeta.execution run --live-pilot --capital-plan wallet23 --new-session --entry-seconds 1200
```

Prepared local dispatch is selected automatically. This requests $1 tickets/$23 simultaneous cap under the existing wallet23 funding plan; it does not replenish trading losses or fees. New entries stop after twenty minutes. Held lots retain +20%/-10%/300-second-from-fill exits, and unknown transactions remain reserved/reconciled. Normal drain may extend the total run to about twenty-five minutes; unresolved exits/receipts may take longer. No parallel paper comparison is requested. The ledger was checked read-only before preparing this command: zero open positions/unknown attempts, previous entry window closed. The command has not been executed by the assistant.

User requested a runnable command and completed automatic signing/submission. Implemented explicit `run --live-pilot --entry-seconds 300`. This selects the bounded user-operated pilot without falsely marking general production readiness as established. Ordinary --live remains gated by live_enabled; --live-pilot separately requires the completed instruction checks, corrected-reservation evidence, bounded-stop tests and fresh reserve-fix evidence. No assistant tool invoked the live entrypoint.

Run from a terminal:

```sh
cd /Users/ibrahim/anon_code/kill_trenches && zeta/.venv/bin/python -u -m zeta.execution run --live-pilot --entry-seconds 300
```

The process loads the existing private wallet file itself; no key needs to be supplied in command arguments. It signs and submits accepted orders automatically, with no per-transaction prompts. Entries cease after the persisted five-minute deadline; existing positions retain their original +20%/-10%/five-minute-from-fill exits. Process continues managing inventory and uncertain receipts until reconciled, which can exceed ten minutes if exits fail. Keep it running through the drain. Status prints every 15 seconds, plus a final account summary; no credentials or transaction wires are printed. Own-order evidence lives in `runtime/live/ledger.sqlite`. Restarting the same command preserves the original entry deadline and reconciles the existing ledger; it does not create a new pilot window.

Existing limits remain $0.50/entry, $5 maximum simultaneous acquisition, ten positions, 100 bps slippage, 10,000-lamport transaction fee ceiling, 5,000,000-lamport setup ceiling. Fixed funding snapshot and protected allocation unchanged. Setup allocated from simulated cost; speculative per-entry setup holds remain removed. Recovery rejects unexplained inventory/accounting differences.

Verification: 81 tests pass. New disposable-key/in-process-RPC test exercises actual solders signatures for both buy/sell, verifies cryptographic signatures, verifies the signed transaction is durably journaled before sendTransaction, uses normal Broker.submit RPC parameters, reconciles receipts and tests a transient status-query error without duplicate submission. A timing-sensitive older test now explicitly triggers the second lot's own timeout rather than assuming both fills have the same whole-second blockTime. Actual real wallet key was not loaded, signed or submitted during these tests. CLI help, real launch prerequisites and pinned model loading verified without network calls. Wallet file existence/private permissions checked without reading its contents. No live ledger existed at this checkpoint.

Transient reconciliation RPC failures now retain reservations/inventory and retry rather than dropping the receipt worker. Accounting/decoding failures remain explicit failures; they are not retried as transport issues.

Still unverified: actual separate real-money fills, realized slippage/landing performance, recovery against a genuinely traded wallet, continuous twelve-hour/reconnect completeness. Code-path testing does not establish those facts. Global live_enabled remains false; explicit user-operated --live-pilot is a separate, bounded launch mode.
