# Enrichment policy history

## Purpose

The coarse activity database identifies when graduated Pump.fun pools were
active without decoding every transaction. Enrichment converts that map into
historical time ranges whose exact transactions may later be fetched for
causal model features.

## Version 1: `causal_enrichment_v1`

Version 1 was intentionally conservative with Helius credits:

- Always plan the first 30 minutes after migration.
- Plan at most four later activity reactivations per mint.
- Stop any activity window after 60 minutes.
- Fetch at most 2,000 launch transactions or 1,500 reactivation transactions.
- Fetch transactions from the beginning of each window in ascending order.

The 32-day preview covered 33,219 coins and estimated 4.67M credits.

### Problems found during the v1 audit

- The four-reactivation limit was a budget heuristic, not an empirical market
  boundary. It skipped 34,316 otherwise qualifying windows across 2,859 coins.
- Prefix transaction caps discarded the later structure of large campaigns.
  Known runners including CATALYST and GUNICORN were among the affected coins.
- The 60-minute limit cut 6,441 active windows across 3,181 coins.
- Removing every bound and decoding every exact transaction would cost about
  68.97M credits for 32 days, which is infeasible under the current budget.

## Version 2: `causal_enrichment_v2`

Version 2 optimizes for information coverage rather than transaction count:

- No fixed limit on the number of qualifying post-launch reactivations.
- Launch and reactivation windows remain open until coarse activity becomes
  quiet; there is no arbitrary 60-minute termination.
- Small campaigns that fit within their transaction budget are decoded fully.
- Oversized campaigns retain the same bounded budget, but that budget is
  distributed across five-minute slices spanning the complete active window.
  The beginning and end are always represented.
- The coarse lifetime activity map remains available after dense decoding
  stops, so a later campaign can reopen enrichment.

### Decoder-stage adaptive stopping

The zero-credit planner has transaction counts but no decoded price. It cannot
causally identify a price collapse. During exact decoding, a later adaptive
stage should stop dense collection after a confirmed collapse plus 5-10
minutes of post-collapse context. Cheap coarse activity monitoring continues.

### Known information risks

Stratification can miss rare intrabucket transaction sequences, gradual
accumulation, wallet behavior during quiet periods, and exact transient price
extremes. Stopping after collapse also creates informative censoring if
recoveries are not retained. Mitigations are:

- sparse heartbeat samples during dead periods;
- full decoding of a random control sample of dead periods;
- dense decoding around acceleration, reversal and collapse;
- recording the reason and timestamp for every sampling decision;
- reopening on gradual or sudden renewed activity.

Version 1 remains reproducible under its original policy identifier. Version 2
must be previewed and audited before any Helius-backed decoder execution.

## Version 2 preview result

The August 24 through July 24, 2026 local preview planned 32 days and 33,219
coins without making an RPC call:

- 322,925 stored sampling slices, 262,517 of them stratified across oversized
  campaigns;
- 245,611,474 transactions present in the selected coarse time ranges;
- 38,486,995 transactions retained after per-campaign sampling budgets;
- 38,486,995 coarse-estimated transactions retained by the sampling policy;
- 134,958,000 maximum allocated transactions across all stored slices;
- at the current Helius price of 50 credits per full-detail request and a
  100-transaction page, the absolute allocation ceiling is 67,479,000 credits.

The former 5,232,360-credit estimate was invalid: it treated billing as a
function of returned transactions instead of 50 credits per request. The
one-day pilot is required to measure actual page occupancy before forecasting
the full run. No full-run decoder should be launched from the obsolete estimate.

No Helius credits were spent producing or storing this plan.

## Version 3: `causal_enrichment_v3_complete`

Version 3 is the Business-plan pilot policy. It keeps v2's causal dead-gap
selection but removes both sources of dense-data truncation:

- selected launch/reactivation windows stay open until three quiet buckets;
- dead calendar gaps remain excluded and later activity reopens a new window;
- active windows are never split into sampled five-minute slices;
- the decoder ignores the legacy `max_transactions` field and paginates every
  selected window until Helius returns no continuation token;
- the global run credit ceiling remains an emergency brake, not a successful
  per-window completion state.

`complete_budget` is therefore not valid completion. Interrupted or formerly
capped scans retain their cursor and are resumable; verification accepts only
exhausted `complete` windows.

The August 24 zero-credit preview contains 1,701 contiguous windows across
1,178 graduates and approximately 30.83M transactions. At 100 full records and
50 credits per request, the coarse estimate is 15.41M credits. The paid pilot
uses a 20M hard ceiling to accommodate page underfill and retries.

## Version 4: `causal_enrichment_v4_information`

Version 4 replaces "decode activity until it is nearly dead" with causal
information episodes. It is designed to remove redundant baseline grinding
without selecting examples according to whether their future price ultimately
won or lost.

- Keep the first five minutes after every migration in full.
- Open an expansion episode only when a completed five-minute activity bucket
  enters a materially stronger regime relative to its trailing history.
- Open a contraction episode only after a genuine expansion has occurred and
  activity subsequently falls to half or less of that episode's peak. Ordinary
  low-volume oscillation is not treated as a collapse.
- Reopen after any qualifying hard inactivity gap; there is no lifetime limit
  on later campaigns.
- Each event window retains the preceding five minutes as context, the completed
  trigger bucket, and the following five minutes as outcome evidence.
- Suppress duplicate triggers while that evidence is already covered, and use
  two-bucket hysteresis before treating the same activity regime as new.
- Retain one 15-minute continuation checkpoint for an outcome-independent 25%
  sample of sustained expansion episodes. This supplies positive "keep
  holding" examples without selecting known winners or decoding every plateau.
- Sample at most one stable control opportunity per hour block, selected by a
  deterministic outcome-independent 10% hash. This supplies examples of
  "nothing happened" without decoding every minute of chop.
- Merge overlapping ranges so every exact transaction is fetched once.
- Never impose a transaction-count cap inside a selected episode. Ultra-dense
  selected episodes remain complete rather than silently truncating runners.
- Record the selection reason and `decision_eligible_epoch`. Pre-trigger context
  and post-trigger outcomes can never be exposed as live features before their
  actual timestamps.

The August 24 zero-credit stress preview contains 3,539 windows across 1,178
graduates and approximately 18.40M transactions, versus 30.83M under v3. At
100 records per page this is a coarse estimate of 9.20M credits, before retry
overhead or page underfill. August 24 is unusually transaction-heavy, so this
is a stress-day measurement, not a full-dataset forecast.

Version 4 deliberately does not claim that coarse transaction counts can
identify a price collapse. Price-aware stopping and recovery selection must be
performed only after exact swaps reconstruct the price path. Until that second
stage exists, v4 keeps complete selected episodes and does not discard data
using a guessed price outcome.
