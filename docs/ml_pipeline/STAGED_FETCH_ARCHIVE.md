# Staged historical fetch archive

## Why this exists

The original fetcher commits two small files per Helius page directly to the
external NTFS volume. It is correct and resumable, but hundreds of thousands
of durable small-file writes create severe NTFS metadata contention.

The staged pipeline changes storage, not selection or RPC semantics:

1. Each selected window still paginates serially using Helius's returned token.
2. Every response is validated before its next token is used.
3. Independent windows fetch concurrently.
4. Pages are compressed and appended to one internal APFS shard per day.
5. Each record contains its logical page key, pagination tokens and payload hash.
6. The completed local shard receives an exhaustive record/window verification.
7. The shard and checkpoint are copied sequentially to external NTFS.
8. Both external files are rehashed before the completion manifest is committed.
9. Local files are deleted only after that committed external archive verifies.

## Commit and recovery rules

- A page is committed only after the shard record and checkpoint are durable.
- An identical repeated page is idempotent; a conflicting duplicate fails closed.
- A torn uncommitted tail is truncated during recovery.
- Corruption inside the committed boundary fails closed.
- A clean drain writes a checksummed resume index and verifies the shard tail.
- A crash without a valid clean index triggers a full record scan.
- The external archive is complete only when `archive.manifest.json` exists.
- A partial external copy never receives a completion manifest.
- A restart may delete leftover local data only when it hashes identically to the
  committed external archive.
- Training/import streams every record and reconciles page/transaction totals
  against the manifest; it need not load an entire day into memory.

## Prepared remaining batch

`launch_remaining_11d_staged.sh` covers July 24 through August 3, 2026. It is
prepared but must not run concurrently with the current NTFS-heavy 10-day v1
batch. Its defaults use two concurrent APFS day shards and serialize external
archive copies.

## Relevant tests

- grouped write/checkpoint failure and exact resume equivalence;
- torn shard tail and committed-region corruption;
- conflicting duplicate logical pages and cursor metadata;
- clean fast resume and corrupt-index full-scan fallback;
- interrupted external copy and conflicting destination;
- external checksum corruption detection;
- manifest-before-delete ordering and restart cleanup;
- streaming archive read with exact page/transaction reconciliation;
- fast supervisor interruption and restart.
