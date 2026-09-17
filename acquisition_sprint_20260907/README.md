# Helius acquisition sprint — 2026-09-07

## Objective

Acquire reusable raw full-transaction histories only. No training, tuning,
reward changes, bundle forensics, slippage simulation, or raw deletion.

## Durable queues

1. `candidate`: every retained Strategy 4 candidate status plus historical
   Jupiter pulse mints that map to the graduated-mint universe. Coverage is the
   union of verified existing policies and newly fetched gaps from graduation
   through 24 hours after the first retained candidate observation.
2. `broad`: broad `rl_curve_source_v1` daily populations for September 4–6,
   then September 7 after the local day closes. Existing complete Aug 25–Sep 3
   HSP3 archives are reused.

Both queues stage on APFS, write HSP3 shards, verify them, copy sequentially to
the marked external archive, verify again, and only then remove matching local
staging. Transient network/rate-limit failures back off and resume. Only an
explicit Helius exhausted-credit/quota response stops requests. There is no
date or estimated-credit shutdown. No purchasing or subscription mutation is
implemented.

## Initial verified facts

- Archive mount: `/Volumes/Seagate Backup Plus Drive/ML`, marker present,
  NTFS, about 999 GiB free at start.
- Internal APFS: about 46 GiB free at start; queues pause below 30 GiB.
- `rl_curve_source_v1` Aug 25–Sep 3: 10 complete daily manifests; exact counts
  are read from those manifests rather than inferred from requested windows.
- Sep 2–3: 7,376,284 full transactions in complete manifests.
- Aug 26–Sep 1: 30,472,861 full transactions in complete manifests.
- Candidate population: generated durably in `candidate_population.json`;
  selection retains entered, expired, unsupported, and active observations.
- HSP3 write/concurrent/read-restart/torn-tail tests: 3 passed in 0.64 seconds.

## Status

Read `candidate_queue_status.json`, `broad_queue_status.json`, per-stage logs,
and external `archive.manifest.json` files. Credit counts in manifests are RPC
estimates; the user-reported account snapshot was 34M of 100M consumed at
sprint start and is not treated as a live balance.
