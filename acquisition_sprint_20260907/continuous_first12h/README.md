# Continuous primary-pool first-12-hour acquisition

- Frozen population: every `graduated_mints` record in America/Toronto cohorts 2026-08-04 through 2026-09-07, inclusive.
- Count: 39,226 mints. The 16,993 mints from Aug 25-Sep 7 exactly match the distinct `rl_curve_source_v1` population; Aug 4-Aug 24 contributes 22,233 records, including the bridge day.
- Frozen finalized cutoff: see `plan.json` (`cutoff_finalized_slot`, `cutoff_epoch`, and `cutoff_utc`).
- Exact request bound per mint: `[graduated_epoch, min(graduated_epoch + 43,200 seconds, cutoff_epoch + 1 second))`.
- Acquisition is continuous inside that bound. It does not use information windows, quiet-period closing, candidate observation times, or outcome selection.
- Scope covered by the request is the stored primary pool in `graduated_mints`. It does not claim all venues. Additional venue coverage is explicitly unresolved in `venue_coverage.json` because the local corpus has no normalized additional-pool registry.
- Existing sampled HSP3 pages are preserved but not relabeled or cross-linked: their pagination chains are bound to different policy/window IDs, so full bounded refetch is the safer verifiable path.
- Large cohorts are partitioned into independently verified HSP3 parts, targeted at roughly four million activity-map transactions each, so APFS staging remains bounded. Every split interval is adjacent with no gap or overlap.
- `parts.json` is the immutable queue; `progress.json` tracks fully archived, partial, and pending parts. External `archive.manifest.json` files are the completion commits.
- The queue admits at most three distinct parts concurrently, with 16 Helius fetch workers per part. Atomic policy claims and the existing per-job writer locks prevent duplicate writers.
- A singleton supervisor lease fences obsolete or stopped supervisors from later launching duplicate work. Stopped claim owners are not charged as active reservations; their claim directories are preserved with a stale suffix when reclaimed.
- This queue uses a 0.05-second group-commit interval, selected by a bounded 16-worker durable-writer probe. It changes batching latency only: shard fsync, checksums, checkpoint durability, and checkpoint-before-pagination-cursor ordering are unchanged.
- Admission preserves a hard 30 GiB APFS reserve after projected unfinished growth for every active part plus the candidate. Projection uses the largest archived bytes-per-estimated-transaction ratio with a further 25% safety margin; this replaced the initial flat 5 GiB allowance after active estimates showed that a future part could exceed it.
- Admission also requires at least 15% system-wide free memory. A candidate waits in `waiting_for_resources` instead of weakening either reserve.
- Parts are semantically independent. If the next chronological part is too large for the reserve, the supervisor may admit the earliest later part that passes the same projection instead of leaving a safe lane idle.
- External archive copies remain serialized by `.external-archive-copy.lock`; fetching the other admitted part can continue during a verified copy.
- `queue_status.json` records aggregate active-part state, while `part_status/<policy>.json` records independent lifecycle state for each attempted part.
