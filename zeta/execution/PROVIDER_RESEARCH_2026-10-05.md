# Provider decisions — October 5, 2026

## BAM / Helius Preconfs

Helius lists Preconfirmations on **Professional and higher**, priced at 10 credits per streamed transaction. They describe scheduled, not yet executed transactions, with coverage limited to participating validators. Source: https://www.helius.dev/preconfirmations

BAM announced distribution through Helius and Triton on September 9. Its reported 5–10 ms p50 advantage over shred streams was early partner testing, not our measured end-to-end performance. A leader commitment is not finality. Source: https://bam.dev/blog/bam-preconfirmations-are-live/

Decision: retain processed Enhanced WebSockets for the $49 pilot. Zeta needs actual completed-transaction swap amounts and reserves. Preconfs could eventually prepare work earlier, but must not be mistaken for executed swaps, fills or a complete replacement feed.

## Transaction v1

Solana Foundation reports activation at **epoch 1035, September 15, 2026**, rather than epoch 1032. Readers must opt into version 1 and understand `transactionConfig`. Its priority fee is total lamports, unlike v0's micro-lamports/CU price. Legacy and v0 submission remain supported. Source: https://solana.com/upgrades/larger-transaction-sizes

Implementation: `maxSupportedTransactionVersion: 1` on reads/subscriptions; reject unsupported versions/missing v1 config; keep loaded-address normalization; outgoing broker constructs v0 explicitly. Solders 0.29.0 is pinned. No raw v1 wire or Geyser protobuf decoder is used.

## Swap submission

Jupiter V2 `/build` returns raw swap instructions, with self-managed submission supported. This avoids copying the deprecated V1 API client from older endeavors. Source: https://developers.jup.ag/docs/swap/build

The current builder uses standard Helius RPC, not a claim of Sender Max/Jito landing. Costs, rate limits and realized latency require actual integration measurements. No transactions sent during implementation.
