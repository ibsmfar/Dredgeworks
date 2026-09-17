# Frozen-policy later-cohort validation

## COMPLETE September5 11:27UTC

Audit passed: AUDITED_POPULATION.json hash4150e8f1112b8221d0cd30fa3df12197dba960f215608514f01185dd87ec7cd0.
All200 accounted:64terminal,136 verified24h no-gate. All114 unit
tests pass including frozen-summary test. Scorer2951/session90013 completed both
frozen policies,64pairedcoins each. Evaluation REPORT.json/SUMMARY.md/IDENTITY.json
persisted. All equity/return/log identities verified; protected hashes unchanged.
One-step mean-9.11%, median-0.48%, meanlog-0.3817; original mean-15.29%,median-9.15%,
meanlog-0.3441. Primary pairedmeanlogdifference-0.03760,bootstrap[-0.36945,+0.25400].
Both lose to flat; candidate reduced fills2859to706 but worstreturn-99.67%.
No profitable transfer established. Do not tune or launch variants automatically.
Pause watch-bounded-rl-diagnostics now; preserve livecollector42002 and keep old
watch-rl-corpus-build paused. Evaluation complete; human review next.

## LATEST PROBE September5 11:17UTC

Audit1831 continues healthy99%CPU,117MB. OriginalAug26 verification completed
all54,099pages; OriginalAug27 passed25,000pages. No failures or AUDITED_POPULATION
yet; no scoring. Session95368 remains active. Livecollector42002 healthy,
53GiBfree,55%memoryfree. No restart, experiment changes, or extra downloads needed.
Fresh scorer remains prepared but unlaunched; finish audit before scoring.

## LATEST PROBE September5 11:09UTC

Audit1831 healthy97%CPU,120MB, session95368. Original Aug26 archive verification
passed35,000 pages and continues (54,099total); this full source scan is slower
than selected-coin decoding. No audit artifact yet, no policy scoring. Collector
42002 alive;53GiBfree. No duplicate processes or failures.

Prepared rl_trader.fresh_validation_score (NOT launched). It requires frozen
AUDITED_POPULATION.json, checks protocol/model/scaler/report/archive/trajectory
hashes, uses _load_policy and rollout_episode with epsilon0 on CPU2threads, no
Trainer/optimizer. Checks identical frozen execution configs and feature names.
It writes evaluation/IDENTITY.json, per-policy/per-coin resumable JSON, status.json,
and final REPORT.json with paired log-return bootstrap, summary/top2 dependence,
per-coin peaks, fills, exposures, drawdown and marked inventory. Summary unittest
added; py_compile passed. Next: finish audit, inspect any assertions, run tests,
then launch PYTHONPATH=ml_pipeline:. .venv-rl/bin/python -m rl_trader.fresh_validation_score.
Do NOT launch until audit actually passes. Read/review final report then create
plain-English SUMMARY.md and pause monitor; no further training/tuning.

## LATEST PROBE September5 11:01UTC

Both decoder_v2 dates completed normally (Aug26:27terminal/67no-gate/1decoder;
Aug27:26terminal/68no-gate). Added official WithdrawEvent layout and liquidity-only
regression;113tests pass. Single remaining CHQ7 rebuilt by
rl_trader.fresh_validation_last_decode into decoder_v3:1113decoded transactions,
NO errors, no_observed_gate_activation. Rebuild complete.json exists. Original
reports preserved. Combined population=64terminal (including11preserved),136no-gate.

ACTIVE NEXT: rl_trader.fresh_validation_audit, unified exec session95368. It
reconciles all200 frozen identities, verifies protected models/scalers, exhaustively
reads source archives to obtain actual verified window IDs, checks migration-to-end
coverage (24h for no-gate; real retirement for terminal), validates one-second
trajectories and hashes, then creates AUDITED_POPULATION.json WITHOUT scoring.
Find PID with pgrep -fl rl_trader.fresh_validation_audit. No optimizer/deployment.
It scans both original source dates for preserved11 provenance and both repair
dates; prints progress per5000pages. Collector42002 healthy;53GiB internal free.
If audit assertion fails, inspect exact evidence; do not relax it merely to score.

After audit: implement frozen scoring over its terminal population using
cli._load_policy + trainer.rollout_episode(epsilon=0) and original scalers.
Existing cli.command_evaluate lines383+ has the complete per-coin reporting
pattern. Do not call Trainer or admit trajectories to training. Can keep each
trajectory in its audited source store and verify hash; no need duplicate corpus.
Save per-policy incremental results with checkpoint/scaler/audit hashes; compare
paired log returns and all preregistered metrics. No evaluation has run yet.

## LATEST PROBE September5 10:52UTC

decoder_v2 Aug26 COMPLETE:27 terminal,67 no-gate,1 remaining decoder case.
Aug27 child428 CPU100%,544MB, still reconstructing in session84964; parent148.
Collector42002 healthy and53GiB free. No policy scoring or new downloads.

Remaining Aug26 case CHQ7 has six additional errors AFTER its creation event.
Verified all six exact signatures in decoder_v2/reports/2026-08-26.json via RPC:
every one has authenticated264-byte CPI record e445a52e51cb9a1d1609851aa02c47c0.
Official pump-public-docs/idl/pump_amm.json identifies this as WithdrawEvent,
not a swap. It has timestamp i64; ten u64 fields lp_token_amount_in,
min_base_amount_out,min_quote_amount_out,user_base_token_reserves,
user_quote_token_reserves,pool_base_token_reserves,pool_quote_token_reserves,
base_amount_out,quote_amount_out,lp_mint_supply; then five pubkeys pool,user,
user_base_token_account,user_quote_token_account,user_pool_token_account.
No decoder change yet while Aug27 uses the frozen v2 source. Next: after this
run ends, add/test this liquidity-only event (preserve physical balances, no
invented trade volume), rerun the remaining failed mint into decoder_v3 with
separate manifest/report/store. Do not rescan all189 unless additional failures
justify it. Reconcile v2+v3+11preserved before coverage audit and scoring.

Coverage audit must verify full migration-to-24h for no-gate. iter_day_pages
already exhaustively checks record/pagination integrity; record the actual
verified window IDs and load_coverage against them, not merely planned DB rows.
Repair archive manifests contain one full24h window per repaired candidate.
Both repaired dates and preserved original terminal provenance must be included.

## CURRENT PROBE September5 10:43UTC heartbeat

Repair24h parent96820 completed normally. Reports: Aug26=27 terminal/65 no-gate/3
decode; Aug27=26 terminal/64 no-gate/4 decode. Plus11 preserved initial terminal
paths gives64 terminal,129 provisional no-gate,7 decoder items; no scoring yet.
Collector42002 alive;53GiB free. All four protected checkpoint/scaler hashes match.

Verified ALL SEVEN first_decode_error signatures through direct getTransaction:
each contains only PumpSwap create instruction e992d18ecf6840bc plus authenticated
CreatePoolEvent b1310cd2a076a774 (342bytes including CPI prefix). Official
https://raw.githubusercontent.com/pump-fun/pump-public-docs/main/idl/pump_amm.json
confirms layout. Added CreatePoolEvent layout/u8/u16 support in pumpswap_events.py;
pool funding now remains non-swap liquidity, following BuyEvents still retained.
Regression test covers creation alone and creation plus buy; all112 tests pass.
No reward/features/gate/weights changed. Other unknown events still fail normally.
First error samples do not prove there are no additional errors; rerun validates.

ACTIVE: sequential two-day curve_corpus rebuild of the189 repair identities using
the SAME repair24h/plan.json, source policy rl_observed_fresh_validation24h_v1,
86400 horizon, observed-clean representation. Unified exec session84964. Find
exact current child with pgrep -fl rl_trader.curve_corpus. Outputs go separately to
data/rl_diagnostics/fresh_validation_v1/decoder_v2/reports/YYYY-MM-DD.json and
decoder_v2/market. Original outputs untouched; no additional bulk download.
This shell runs Aug26 thenAug27 and exits on failure; do not launch duplicates.
Next monitor: inspect those reports, reconcile189+11, verify no-gate full coverage
and terminal provenance before immutable freeze and frozen-policy scoring.
The prior repair24h status is completed, not the active reconstruction indicator.

User authorized the next necessary work after the one-step diagnostic improved
reused development. This stage evaluates transfer before another training change.
No deployment or real money. Preserve live collection and the archive downloader.

## Frozen scope

`data/rl_diagnostics/fresh_validation_v1/protocol.json` is the preregistration.
It protects the candidate/baseline final weights and scalers by SHA256 and fixes
200 mint identities: 100 deterministic hash-sampled graduates on each of August
26 and 27 (EDT dates). These are graduates to screen, NOT 200 confirmed funnel
activations. All identities found in existing trajectory-store indices were
excluded, without reading test returns. No sampling on future performance,
bundle completeness, volume peaks or which paths are easiest to reconstruct.
This exclusion proves no indexed trajectory overlap, not that nobody has ever
seen a chart or metadata for these coins. Do not overstate independence.

Same observed-clean feature contract, funnel, terminal conditions, 30-second
decisions, five exposure levels, independent $500 paper accounts and assumed
costs as the diagnostic. No AMM reconstruction detour. Source archives use
`rl_curve_source_v1`; the 24-hour initial reconstruction horizon is a fetch limit,
NOT a forced episode ending. Keep unresolved and no-gate rows in the population.

## Running preparation

Command from repository root (load the existing .env without printing secrets):

```sh
set -a
source .env
set +a
PYTHONPATH=ml_pipeline:. .venv-rl/bin/python -m rl_trader.fresh_validation_prepare --resume --execute
```

Status and per-day bundle/materialize logs are in the fresh-validation directory.
It skips completed stage markers on resume. Do not run duplicate processes.
The initial attempt stopped before fetching because its environment lacked the
Helius key; restarted with .env loaded, same frozen membership. No policy results
were generated. Bundle reconstruction reuses the existing causal history tool,
four workers, not an investigation of bundle attribution design.

Preparation intentionally stops at `awaiting_coverage_review_not_evaluated`.
Before evaluation, reconcile all 200 identities and structurally audit paths.
`no_observed_gate_activation` alone is NOT proof of no qualifying activity if
source coverage is missing. Check coverage provenance, including the time before
the reported activation. Do not classify missing data as inactivity, invent a
terminal at a fetch boundary, or evaluate only convenient complete survivors.
Fetch necessary missing information using the existing Helius/repair workflow,
keeping the original membership and accounting for every case. Missing bundle
fingerprints require reconstruction or explicit unresolved status, not zeros.
Repair scripts may expect trigger-mcap fields absent from this graduate manifest;
inspect their input contract rather than inventing a gate trigger.

## Evaluation after coverage is resolved

Save audited immutable trajectory identities/hashes and coverage decisions before
opening policy results. Run the candidate and original FINAL checkpoints exactly
once, exploration OFF, using their protected scalers; do not refit or train.
Include always-flat zero as the primary safety baseline. Main comparison is paired
mean log account return; report median, mean, signs, fills, exposure, drawdowns,
per-coin peaks and unsold inventory. Bootstrap coin-level uncertainty descriptively;
only two dates cannot establish regime robustness. Report sensitivity to excluding
the top two winners as preregistered, not as a way to choose a better story.

If coverage cannot be resolved safely, stop and report the concrete limitation.
If results are weak, do not tune against this evaluation or launch new variants
automatically. This is a later historical-graduate transfer check, not Jupiter-feed
validation or a prospective-live result. No real TEST28 replay. No synthetic
experience or evaluation trajectories admitted to the live learner.

## Monitoring and tests

Existing temporary monitor `watch-bounded-rl-diagnostics` is repurposed for this
bounded validation, not the completed training jobs. Keep old corpus monitor
paused. Notify only meaningful completion, actionable failure or required input;
pause after evaluation/report or an irreducible blocker. Preserve ongoing collector
and independent downloader. 111 unit tests pass, including selection order
invariance, seen-mint exclusion and independence from quality/outcome fields.

## Probe September 5, 09:35 UTC

Preparation parent94968 / materializer95029 healthy, approximately94% CPU and
243MB RSS; August26 at124,356 selected raw transactions /1,300 pages. First-day
bundle stage completed with no failures. No policy scoring has occurred. Protected
checkpoints/scalers and candidate-manifest hashes verified unchanged. Internal
47GiB available, memory55% free. Collector42002 remains alive; downloader50605
has advanced to archiving August25 (child95142), the final requested day.

Three selected mints so far have explicit decode exceptions for pool trades
without authenticated curve events: CHQ7kCfBGMwa8nQ8cET5boVc8dJTKn5utoYRu3s9pump,
9pYZ2gQqMLHzGLQ7QsVY2e9YLhfnxALhqNrjRHtvpump,
CzoL2QPs1yvwsmPg3RgXoE9HQ8U5S1CHxNccas1opump. Exact signatures are in the
materialize log's first_decode_error records. These are retained repair items,
not inactivity or grounds to drop a coin. Let the unchanged archive scan finish;
inspect/refetch those exact transactions before deciding whether source payloads
or decoder support need repair. No decoder changes mid-scan. Temporary validation
monitor remains active; old corpus monitor remains paused.

## Probe September 5, 09:42 UTC

The independent recent archive job completed all ten dates, August25 through
September3, at09:37UTC. Its exited PID50605 is expected completion, not failure.
Livecollector42002 remains active. Fresh preparation94968/materializer95029 is
healthy at96%CPU,400MB RSS; August26 has finished the archive-decode phase and
is constructing individual candidate paths (9/100 at probe). Internal55GiB free,
memory59% free. No model changes or policy evaluation.

Several early candidates explicitly reach missing_market_coverage after an
activation, often300seconds later. This confirms source-window gaps need repair;
do not label these as terminal or assume the market died. Wait for both daily
reports to reconcile fixed membership before creating the coverage repair plan.
The existing observed_repair loader requires trigger_market_cap_usd/share fields
which this graduate manifest intentionally lacks. Its repair loop also hardcodes
old source policies. Reuse lower-level fetch/planning helpers or adapt a separate
fresh repair wrapper; do not invent trigger values or change running materializer
semantics. No scoring of only the conveniently complete subset.

## Probe September 5, 09:49 UTC

August26 report complete: 100 identities = 7 terminal,23 missing_market_coverage,
66 no_observed_gate_activation,3 source_decode_repair_required,1 rejected for
missing launch bundle fingerprint (DPxk9o57vZPpSBHrTF1DaTWMV6vziQq3zN36EY8kpump).
Do not evaluate the seven alone. The66 no-gate cases still require source coverage
review before exclusion. August27 materializer95814 healthy95%CPU,314MB RSS,
149,939 raw transactions/1,600 pages; four decode errors retained so far. Its bundle
stage completed and parent94968 advanced normally. Collector42002 remains alive.
Internal55GiB free, memory62% free. No experiment or core-source change.

Coverage helper notes for next-stage repair: historical_materialize.load_coverage
trusts only verified archive window IDs or explicitly database-completed policies;
CoverageLedger also accepts explicitly recorded zero-count coarse buckets, never
missing buckets. historical_plan.RepairWindow and store_plan can plan raw requests
without fabricating Candidate trigger-mcap/share fields. Missing fingerprint tool
backfill_bundle_fingerprints.py only exposes date/policy filters, not --mint;
inspect/reuse its per-mint worker rather than refetching a whole day blindly.

## Probe September 5, 09:55 UTC

August27 progressed to38/100 constructed candidates; materializer95814 at98%CPU,
412MB RSS with current parent status. Collector alive,55GiB free,59%memory free.
No failures requiring process restart and no scoring. Preparation still running.
For the eventual no-gate audit, a read-only optimistic check counted coverage even
if every planned rl_curve_source_v1 window were verified: this is only a way to
prove remaining gaps, NOT an admission certificate. Do not reuse those optimistic
window IDs for materialization or positive completeness claims. All66 August26
no-gate cases still had gaps under that generous assumption; none can yet be
excluded as a verified24-hour no-gate coin. Completed archive
August26 contains54,099 pages /4,674,519 transactions; the scan is not stalled.

## Preparation complete; coverage repair launched — September5 10:01UTC

Both daily reports complete, all200 identities reconciled:13 terminal episodes,
49 missing_market_coverage,130 provisional no-gate,7 source-decode repair items,
1 missing-fingerprint rejection. Two of13 terminal paths lack complete earlier
history, so only11 are preserved without refetch;189 are in a frozen repair plan.
The200 original identities and protected weights/scalers are unchanged. No scoring.

NEW active job: `rl_trader.fresh_validation_repair --execute`. Monitor
`data/rl_diagnostics/fresh_validation_v1/repair24h/status.json`, not the completed
initial prepare PID. Exact resume command from repo root after loading .env:
`PYTHONPATH=ml_pipeline:. .venv-rl/bin/python -m rl_trader.fresh_validation_repair --execute`.
It holds owner.lock and skips verified stage markers; do not run duplicate jobs.

New policy rl_observed_fresh_validation24h_v1 requests one continuous24-hour
span from migration for each unresolved identity, using existing full-source
Helius fetch/archive tools (8 HTTP workers,4 compression workers). The source
plan uses RepairWindow directly, no invented trigger price/share. Fingerprint
backfill is restricted by this exact policy to missing selected mints. Bundle
history uses the same horizon. Original reports/stores remain intact; repaired
outputs live under repair24h/market and repair24h/reports. No decoder/model changes.
Initial scratch shards are retained after archiving (no deletion); monitor disk.
If necessary, reclaim only verified archived repair scratch via the existing
validated archive workflow, never delete protected artifacts or broad directories.

After completion reconcile repaired189 plus preserved11. Genuine terminal paths
remain required;24h is not a forced termination. Provisional no-gate must have
verified full coverage; decoder problems must be inspected, not discarded. This
job stops for final coverage review before policy evaluation; monitoring continues.

## Probe September5 10:15UTC

August26 repairs fetched95 windows /477,447 transactions /4,819 pages for240,950
reported Helius credits; archive and bundle stages complete. Materializer97343
is CPU-active98%,555MB RSS, at336,639 decoded transactions. Parent96820 healthy,
collector42002 alive;54GiB internal free and66%memory free. No scoring/model edits.

Same missing-event signatures recur after full refetch. A direct getTransaction
read for CHQ7... signature4jQpuq2hcqKDxhkw6cQKPrurunz1V7iW4RV7uQfGffASQqbVwqaSgq6HCLotC3RMoAgVTbese1BaAQqWcn2X818S
returned155 log messages ending with `Log truncated`, zero decoded events, and
one inner-instruction group. Thus this example is not repaired by blindly
refetching the same RPC payload. Once reconstruction finishes, inspect authenticated
inner-instruction event data / existing decoder support before deciding a targeted
parser repair or explicit unresolved limitation. Do not interpret as no trading
or add a speculative price fallback; do not alter the running decoder mid-scan.

## Probe September5 10:29UTC — decoder cause narrowed

August26 repaired report:27 terminal,65 no-gate,3 decoder-repair mints (95total).
All earlier coverage-gap statuses resolved for this day's refetched population;
no-gate completeness still needs the final provenance audit. August27 fetch97888
remains active; parent96820 andcollector42002 healthy,53GiB free,65%memory free.

CORRECTION to prior truncated-log hypothesis: direct inspection of the first CHQ7
signature's inner instructions reveals TWO authenticated PumpSwap instructions:
60-byte create instruction prefixe992d18ecf6840bc and342-byte event-CPI instruction
prefixe445a52e51cb9a1d followed byb1310cd2a076a774. The latter exactly equals
SHA256('event:CreatePoolEvent')[:8]. No PumpSwap buy/sell instructions appear in
that transaction; its outer invocation is Pump.fun migration. Existing event
decoder handles Buy/Sell/Deposit but NOT CreatePoolEvent, so returnszero known
events. The balance-based swap fallback then mistakes initial pool funding for a
possible trade. The truncated log is real but not the relevant missing evidence:
authenticated CPI data is present. Do not keep refetching it.

Next: verify remaining flagged transaction types against official PumpSwap IDL;
implement/test narrowly scoped pool-creation handling if consistent. Preserve
genuine unsupported-swap failures; do not blanket-ignore all unknown events.
No source edit yet while repair runner is progressing. Any decoder change needs
documented hashes and separate reconstruction outputs before final admission.
