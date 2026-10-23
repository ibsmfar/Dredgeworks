# 100/50/50 preflight: blocked, no training started

Later update: the user approved narrow zero-output-sell handling, and this specific
coin now passes. See [the policy and recheck](ZERO_OUTPUT_POLICY.md). The complete
cohort still needs revalidation; the original failed attempt remains preserved.

Authorized next experiment: chronological 100 training / 50 validation / 50 test
coins, opening filter applied, complete available first-12-hour histories retained.
Candidate order was frozen before decoding for August 4 training, August 8
validation, August 9 test, America/Toronto. Later days avoid August 4–7 exploratory
cohorts. Those dates and counts are a proposed bounded experiment, not a broad
cross-market generalization claim.

The preflight stopped during validation of the **second training coin**. One
training coin passed. No model was instantiated, no weights changed, validation
and test swap histories were not processed, and the final 200-member eligible
cohort is NOT complete. The frozen candidate lists are not a completed eligibility
manifest. No coin was replaced because of a feature error.

## Confirmed blocker

Mint: `CjnHBEZqpnuUzyun8FezUHM4eQ8cEt2fzaCTMTc1pump`.

Transaction: `3tWc9CDya2XXMaZf9Xd5rLGMdMerxvVU1w3hSBpP8o9vCd3vyTYPQFnK6PGNuxJqyRFT3KzuoAXFK8X9irkjWKy6`.

Slot 437104802; timestamp 1785816888; successful transaction (`meta.err` null).
The primary-pool SellEvent reports positive `base_amount_in=20252171` raw units,
but `quote_amount_out=0`, `user_quote_amount_out=0`, and zero fee amounts.
This is a recorded zero-output sale, not a missing quote field. The raw event
was inspected directly via validated archive page offsets after the failure.

Current features require strictly positive execution-price observations for log
price ratios. `TrackedContext` treats zero-quote or zero-token execution as an
undefined usable price; encoding rejects `price_change=None`. Feeding a zero
price into the existing logarithm would also be invalid. Thus the guard did what
it was designed to do; this specific failure does not by itself establish a decoder
bug. It does not establish that the entire coin had zero market value either.

No skipping, imputation, pool-price substitution, event-type feature, or alternate
price-mark policy was silently adopted. A policy for zero-proceeds events must
be explicitly resolved before rerunning this same cohort. The failure is a data
representation boundary, not a GRU training result.

## Artifacts and next boundary

- [Frozen candidates](../../../alpha/generated/multicoin_100_50_50_preflight_v1/frozen_candidates.json)
- [Status, exact failing coin and passing-coin audit](../../../alpha/generated/multicoin_100_50_50_preflight_v1/status.json)
- [Runner](../../../alpha/gru/cohort_preflight.py)

The sequential archive lookup saved **metadata offsets only** for the first shard
under this run directory, with source size, mtime and archive manifest. These can
avoid rescanning on an explicitly implemented retry; verify source identity and
selected record checksums before reuse. No raw-data copy or transaction DB exists.
Historical August 4 FX was checked from the local causal Coinbase reference.

Twenty-nine synthetic regression tests passed before the attempt. The raw archive,
legacy services and all existing checkpoints remain untouched. Resolve the
zero-output policy before further preprocessing/training; do not bypass the guard
or select a different coin merely to finish the count.
