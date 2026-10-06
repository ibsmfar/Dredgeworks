# PumpSwap event suffix resolved

The extra eight bytes are the pool's accumulated creator-fee balance, an unsigned
little-endian quote-token amount. `pool_creator_fees` is our descriptive field name;
the public JSON event IDL still omits it. This is a deployed-binary/account finding,
not an assertion that an updated official event IDL has been published.

Evidence in `evidence/suffix_20261005/`:

- Finalized ProgramData 6naEzKeUuFh1Jeeu51NXQgr5qkXgXtc9WKNct4xynVJc,
  deployment slot 452654882, read context 453666140. Full allocated ELF bytes
  SHA256 `2e2608ddce89d1d23216756f0ace0f718e9164660bcdb4a40221318dc56db4ca`,
  retained compressed as deployed_amm.so.gz (includes account allocation padding).
- Disassembly via LLVM `--triple=bpfel`. Buy serializer PC 81338..82067 emits
  its final u64 from event-struct offset 0x1e8. Sell serializer PC 82084..82654
  emits its final u64 from offset 0x1a8. Both append it after holder_rewards.
  Buy construction PCs 16573/16663 and 28195/28310 copy pool memory offset
  0x110 into that final field. Sell construction PCs 34358/34455 does likewise.
  The complete current Pool deserializer PCs 45915..46369 reads its final u64
  into offset 0x108 of the decoded struct (0x110 in the enclosing account).
  Relevant full ranges are retained in deployed_trace.txt.
- The official-docs-linked pump-rust-client 0.2.0 Pool IDL names the final two
  serialized account fields protocol_fees and creator_fees, at account offsets
  271 and 279. Its IDL and AMM fee math are retained. The public-docs JSON lacks
  these Pool fields as well as the event tail.
- Same-context finalized account/history comparisons: accumulated creator fees
  560949 and 16626611 match latest event tails for two independent pools. A third
  pool has zero after SweepCreatorFee despite its last swap reporting 7016121;
  the intervening sweep receipt is preserved. This is a cumulative pool balance,
  not an additional fee to charge on each trade.
- Original failing captures now decode exactly: BuyEvent 504 bytes / 1793789,
  SellEvent 441 bytes / 441548. Older complete layouts remain readable without
  fabricating absent values. Truncated or additional unexplained bytes still fail.

## Reserve accounting and verification

A bounded 60-receipt audit contains 83 swaps. All 83 now decode and reconcile to
the next swap's pre-reserve or final physical WSOL vault balance. One v2 buy
requires adding retained protocol fee less buyback fee plus creator/holder fee:
38237 - 19118 + 12335 = 31454 quote units. The old physical-reserve formula was
short by precisely 31454. The cumulative tail is NOT added to the reserve.

Modern-event ingestion now requires a matching physical-reserve observation.
It accepts the old transfer formula or the fee-retaining formula only when the
observed reserve equals it exactly; missing/ambiguous balances or any other
mismatch disable the coin. This preserves the frozen physical-reserve feature;
virtual pricing reserves are not substituted. General multi-operation liquidity
transactions can still fail this conservative check and are not silently admitted.

50 tests pass, including real nonzero tails, buy/sell/v2 receipts, bad balances,
unknown extensions, old layouts, and existing frozen feature/prediction tests.
Model, cutoff, fixed funding, signing policy and order builder are unchanged.

Sources: [official Pump documentation](https://github.com/pump-fun/pump-public-docs),
[linked Rust client 0.2.0](https://crates.io/crates/pump-rust-client/0.2.0).
Issue comments supplied an investigation lead only; the deployed trace and
independent receipts above are the evidence used for implementation.

## Production check after repair

`evidence/paper_20261005T190235Z/`: 60.004 seconds, one graduation,
281 physical reserve checks, zero decoder errors or reserve mismatches,
11,682,497 WebSocket bytes. Catch-up failed its separate history/overlap stage
(one activation_failures counter), so the coin stayed ineligible and produced
no inference or orders. That catch-up failure was not diagnosed by this probe;
the current counter does not preserve its reason. It must be investigated next.
This verifies the decoder on production traffic, NOT a completed execution engine.
