# Approved zero-output sell handling

Scope: a decoded SELL with strictly positive token input and exactly zero quote
output. This is not a general missing-value or zero-trade imputation policy.

Keep the event in the recurrent sequence. Direction, elapsed time, age and
physical quote reserves reflect the event; quote-volume contribution is zero.
When a preceding positive execution price exists, use that existing mark for
return-since-start and drawdown, and encode price change as zero. Do not update
the first/high/previous positive price or its timestamp. The next ordinary priced
swap compares against the last positive price, but its elapsed-time feature still
measures time since the preceding event, including any zero-output event.

This introduces no new model input channels. The nine-feature model cannot
directly observe the amount of token inventory sold for zero quote or the age of
the held price mark; that is a known representation limitation.

Training keeps all input rows but masks the forecast loss when the transaction's
final swap is a zero-output sell. The target price tape receives only positively
priced transaction-end observations; a zero-output transaction cannot refresh a
mark's freshness at someone else's five-minute endpoint. Existing staleness and
coverage rules still apply. Inference updates context but returns no forecast for
that transaction. Internal swaps remain unavailable as execution opportunities.

Zero-output sells before any positive price still fail explicitly: no initial
price is invented. Zero-token buys, all-zero events, missing reserves and malformed
records remain outside this narrowly approved exception and are not silently filled.

## Actual blocked-coin verification

`CjnHBEZqpnuUzyun8FezUHM4eQ8cEt2fzaCTMTc1pump` now passes the full historical
feature/label inspection: 355 swaps, 355 transactions, one unpriced transaction,
313 valid targets, 41 stale targets, and one unscored zero-output origin.
Bucket counts (0–4): 220, 16, 10, 14, 53. Positive transaction-end price tape:
354 entries, 5,664 bytes. Decoded source digest:
`9ae8b2427d7ecdf4196f683b5215479ea560ebd56f8ac7d0eb803eb19ae7968c`.

Used the persisted first-shard offset metadata after verifying archive size and
mtime; page checksums were still checked. No transaction was dropped and no
training occurred. The original preflight status remains a historical blocked
attempt; the full 100/50/50 cohort has not yet been revalidated or completed.

Tests cover retained feature context, unchanged price timestamp, stale future
endpoints despite a nearby zero-output event, masked origin labels, updated runtime
hidden state with withheld forecast, and explicit failure without an initial mark.
All 33 GRU/preprocessing tests passed. Existing weights and raw archives unchanged.
This preprocessing change is recorded as
`zero-output-sell-held-mark-no-refresh-no-origin-v1` in new inspection reports.
Older diagnostic results describe their original policy; reruns encountering
zero-output events must not be treated as directly identical datasets.
