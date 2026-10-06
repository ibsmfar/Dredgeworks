# Graduation-to-paper-exit verification

The full path now ran on production traffic: targeted graduation discovery,
subscription ACK, initial history replay, frozen features and model, independent
paper entries, and take-profit/stop-loss exits. Signing remains disabled.

## Catch-up diagnosis and changes

The previously failing graduation (slot 453667364, stream index 756) was found
later in address history at exactly the same slot/index. Its original failure
reason was not retained, so the precise historical cause cannot be proven.
A subsequent three-minute run completed all three activation histories without
reproducing that failure. Do not describe the original root cause as established.

Code review identified two transient timing cases that previously disabled a coin
immediately: the HTTP processed tip behind the WSS graduation, and observed
transactions missing from the initial historical-index response. The first now
uses at least the witnessed graduation slot and waits for confirmation. The
second retries the same fixed slot range at most three times (0.5/1 second
backoffs), within the existing 30-second total timeout and buffer limits. Changed
chain order is a hard failure. Existing four-page/per-attempt history bounds
remain, so retrying can use up to twelve pages total per activation.

Failures retain at most five sanitized pool/slot/reason records. No credential-
bearing exception payloads are recorded. Added tests cover a lagging HTTP tip,
missing history followed by availability, and changed order without retry.
53 tests pass, including prior schema, frozen parity, budget and independent
position/timeout tests.

## Production paper evidence

`evidence/paper_20261005T190526Z/`: 60-second diagnostic window; no graduations.

`evidence/paper_20261005T190634Z/`: 180.026-second run, before the final timing
hardening (with failure diagnostics added). Three graduations: two SOL eligible,
one non-SOL correctly excluded. Three historical fetch/overlap checks completed;
two eligible feature histories rebuilt. The single runtime replay-failure counter
was the excluded non-SOL coin, not a failed SOL history.

1,066 predictions, 674 positive signals/independent paper entries. 671 lots closed:
336 take-profit, 335 stop-loss. Three lots remained open in the preserved paper
ledger at the time bound; the probe does not pretend to liquidate them on stop.
674 distinct signal identities and independent entry timestamps verified in
`ledger_validation.json`. No new production decoder errors or reserve mismatches.

178,308,519 WebSocket text bytes, up to three watched pools; no whole-program
stream. Peak process RSS 118,358,016 bytes. Runtime callback p99 23.9 ms and max
52.7 ms; event-loop lag p99 101.7 ms. These are not execution/fill latencies.

Paper fills use last trade marks, with no fees, impact or executable liquidity
checks. Very short holds and rapid barrier crossings do not establish achievable
profit. A three-minute run cannot verify the five-minute timeout in production;
that behavior remains offline-tested. Twelve-hour coverage and reconnect
reconstruction are also not demonstrated. Funding/model hashes are unchanged.

Next: unsigned transaction/account/minimum-output validation and concrete finite
execution limits. This checkpoint does not authorize or enable live signing.

## Final-code production check

`evidence/paper_20261005T191023Z/`: 60.003 seconds, one fresh SOL graduation,
successful nine-transaction catch-up, 132 predictions, 23 paper entries and
19 closes; four paper lots retained at stop. Zero activation, decoding or reserve
errors. 7,984,395 WebSocket bytes. One retained-fee reserve correction verified.
Source hashes match the final Python implementation. No history retry was needed
in this particular production sample, so the retry branch is offline-tested only.
Across this turn, network probes were bounded to 60 + 180 + 60 seconds.
