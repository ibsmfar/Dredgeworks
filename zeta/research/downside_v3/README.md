# Zeta 3.0 downside weighting

User-authorized October 9: retain original frozen Zeta binary +20% before -10% within300s labels, original decision features/cohorts and550-round tree settings. No folds, hyperparameter search, early stopping or live trading.

For stop-first examples, reconstruct the original ordered price tape and find the minimum observed return from the first stop crossing through4seconds afterward, inclusive. Earlier rows at the same second are excluded. Historical timestamps are whole-second; this is a deterioration statistic, not measured latency or a fill price. x=max(1,loss magnitude/.10); multiplier=1+x ln(x). Wins/timeouts have multiplier1. Severe-winner deterioration is not included in this specific experiment.

Two fits: `equal_coin` restores original per-coin active/quiet mass after multiplying severity, then globally rescales weights to sum to row count; `unnormalized` retains severity-induced differences between coins and only rescales globally. Scores are cost-sensitive, not calibrated probabilities. Preserve the original model. Pin PROTOCOL.json and feature/cache/model hashes. Resume only digest-checked checkpoints; no missing severity fabrication or silent coin substitution. Source code hash changes require preserved protocol/diagnostics and explicit compatibility review before resume.

Outputs: `zeta/generated/zeta_3_20261009_v1/`. Preparation reconstructs features and original labels from source transactions, verifies against preserved cache, saves compact severity and price-proxy arrays. Fixed ML child validates exact original train2 x/y/k/ids matrix order. The archive stays read-only; local free-space floor10GiB protects preparation. Models fit sequentially with2CPUthreads.

Before/after economic evaluation is explicitly limited: observed mark at crossing+1second (or timeout+1second), original decision-price entry reference; illustrative independent$1 evaluation ticket and20,000-lamport network pair cost at original dailyFX. No size-specific target, pool accounting, impact, failed submissions or setup model. This is NOT executable net PnL, not the four-second worst assumed fill, not shared$100-cap portfolio results. Additional costs/executable validation remain required. Same development objective for baseline and both variants: maximum equal-coin proxy net contribution, >=20 calledcoins, Aug23 only. Original saved baseline cutoff also reported. Matched-count top-score evaluation is selection diagnostic, not a deployable hindsight cutoff. All cohorts previously exposed. Report equal-coin classification metrics and actual row-average independent price-proxy outcomes separately; do not hide tails.

Run from repo root:

```
.venv-ml/bin/python -m unittest discover -s zeta/research/downside_v3/tests -v
.venv-rl/bin/python -u -m zeta.research.downside_v3.run all
.venv-ml/bin/python -m zeta.research.downside_v3.monitor
```

Five-minute heartbeat monitors only this run. Check exact recorded process commands before restarting; never duplicate a running job. Preserve errors before routine repairs. Pause when both models and verified report finish or a missing external prerequisite prevents progress.

## October 10: authorized reduced-cohort training

The user explicitly authorized excluding all77 unavailable coins and proceeding,
with **no external-drive reads or writes**. The preserved original run remains
incomplete. A separate local-only run is
`zeta/generated/zeta_3_20261010_reduced_v1`:4992 train,468 selection,963 evaluation.
Run only `.venv-ml/bin/python -u -m zeta.research.downside_v3.reduced_fit` for this
scope. The ML environment was verified to contain LightGBM4.7.0; the RL environment
has no LightGBM. Both variants retain550 rounds and original target/features/weights.
The runner validates local checkpoint digests and severity, verifies exact retained
original training rows and remaps coin IDs. Earlier single-shard deferral generated
49 checkpoint metadata ordinals shifted by one; these are explicitly reconciled
against DEFERRED_SHARD.json and require exact original-row parity before any fit.
The original checkpoints are not edited. All exclusions and changed counts are
pinned in the new protocol. Frozen baseline evaluation uses the same963 retained
coins; its original5000-coin training exposure differs from the new4992-coin fits.
Missingness and previously exposed cohorts limit interpretation. Do not prepare,
mount/probe the external drive, run original `all`, or declare the original full
cohort complete. Five-minute automation now follows this local-only reduced run.

## October 10: score-band and cashback diagnostic

User authorized assessing top 20%, 10%, 5%, and 2% entry policies for frozen
Zeta 1.0 and both Zeta 3 variants. `policy_screen.py` saves a separate local-only
diagnostic in `zeta/generated/zeta_policy_screen_20261010_v1`. It preserves all
models, saved cutoffs, prior replays and training artifacts. Genesis cashback
accrual is reconstructed from exact historical fee rates and shared pool fills;
it is reported separately from cash, without fabricated claims or reinvestment.

The 240 retained Aug23 development coins have local independent execution-outcome
caches, but no chronological reserve tapes for shared-cash replay. Consequently
the twelve score-band results are overlapping independent candidate diagnostics,
not portfolio PnL or validated entry policies. Cashback components are absent
from those development caches and cannot be credited by assumption. No policy
is selected; the +1% / 200 closed trades / 30 coins chronological acceptance
gate is not evaluated. `CONCENTRATION_SENSITIVITY.json` removes highest-profit
coins for diagnostic sensitivity only, not a hindsight trading filter.
`VERIFICATION.json` checks input hashes, score cutoffs, counts and payoff sums.
Chronological development replay and fresh confirmation remain blocked by
missing local tapes and a verified unexposed cohort; do not access the drive.

## October 10: matched Genesis portfolio replay

`genesis_top2.py` completed a separate local-only six-book replay in
`zeta/generated/genesis_top2_20261010_v1`: all 1000 original Genesis coins,
frozen Zeta 1.0 and both Zeta 3 variants, each with independent USD100 initial
cash/acquisition cap and USD1 tickets. Cutoffs are the fixed development top-2%
thresholds from the preceding diagnostic, not Genesis-ranked thresholds. Both
standard ATA deposits and existing-account scenarios use the same pinned
execution kernel, latency proxies, historical integer AMM fees, shared pool
overlay and submission fees. Original models, saved cutoffs and prior runs remain
unchanged. COMPLETE, VERIFICATION and INDEPENDENT_AUDIT preserve scope, input
hashes, cash reconciliation, capacity checks and contribution sensitivities.

Zeta 1.0 has positive realized cash PnL in both scenarios but ends with 100
unresolved positions exhausting the acquisition cap. Report that exposure and
full-writeoff sensitivity alongside cash PnL; do not fabricate liquidation.
Cashback is separate accrued value, not collected or reinvested cash. This is an
exposed-cohort historical counterfactual, not verified live profitability.

## October 10: authorized Zeta 3 cutoff exploration

`genesis_cutoff_sweep.py` completed 16 additional books in
`zeta/generated/genesis_zeta3_cutoff_sweep_20261010_v1`, testing both frozen
Zeta 3 variants at fixed Aug23 development top5%,1%,0.5%,0.1% thresholds.
The earlier top2% replay is retained separately as the comparison point.
All books retain the full1000 Genesis scope and identical bankroll, fee,
latency, shared pool and account assumptions. No training or saved live policy
changes occurred, and no external drive was accessed. RESULTS contains cash
PnL, unresolved full-writeoff sensitivity, profit concentration and counts;
each policy folder contains cash/pool/fee reconciliation. METADATA_CORRECTION
documents a corrected display-only top2% label inherited from the helper,
with original reports retained. Numerical cutoffs and trades are unchanged.
Top0.5% was the most profitable tested fraction for both variants on this
exposed Genesis cohort; this hindsight observation does not select a validated
deployment policy. Average losses still exceeded the nominal stop substantially.

## October 10: USD5 ticket sensitivity

`genesis_size5.py` completed six local-only books in
`zeta/generated/genesis_size5_20261010_v1`: frozen Zeta1 at its development
top2% threshold, and both Zeta3 variants at their development top0.5%
thresholds. Starting cash and acquisition cap remain USD100. The preserved
kernel is copied in memory with exactly two documented replacements: quote
budget USD1 to USD5 and per-order acquisition reservation USD1 to USD5.
Original source is unchanged; the exact copied function and its digest are
saved. Full1000 scope, tape/model/prediction digests, integer shared pool
fills, fees, cash, deposits and USD100 capacity are verified. No external
drive access or live policy changes occurred. Both Zeta3 books lose cash
at USD5; Zeta1 has positive closed cash PnL but turns negative after a full
unresolved-position writeoff. Larger tickets change fills and chronological
admissions, so this is not five times the USD1 replay and does not isolate
pool impact from bankroll-path effects.

## October 10: USD5 tickets with USD500 cash/cap

`genesis_size5_bank500.py` completed six separate local-only books in
`zeta/generated/genesis_size5_bank500_20261010_v1`. This repeats the pinned
USD5 sensitivity while scaling both starting cash and acquisition cap to
USD500 (100 full-size concurrent positions). The copied-kernel patch records
the exact initial CashBook change in addition to ticket size/reservation;
all original source and prior outputs are preserved. The full1000 cohort,
initial funding, hashes, cash/fees and USD500 capacity were verified.
Zeta3 closed cash PnL is positive but the existing-account books each retain
100 unresolved USD5 positions; full unresolved-cost writeoffs make both
negative. Zeta1 loses cash. No liquidation is invented; improved funding does
not establish size-independent execution, and causes remain mixed with the
chronological admission path. No external drive access occurred.

## October 10: unresolved-exit audit invalidates liquidity interpretation

`unresolved_audit.py` reconstructed all981 unresolved records across18 books
covering USD1/USD100, USD5/USD100 and USD5/USD500, both account scenarios,
and all three frozen classifiers at the compared cutoffs. Every failure is
`Shared overlay incompatible with historical reserves`, not a physical-quote
insufficiency or unknown historical state. Unchanged historical pools quote
each inventory successfully without own deltas; these diagnostic quotes are
not consistent alternative replay fills. Persistent own deltas make combined
base or quote reserves negative when the fixed historical baseline changes.
Larger tickets amplify that incompatibility. The replay also attempts a
triggered exit only once, then retains inventory permanently without retries.
Both issues affect cash/capacity admissions and hence subsequent PnL.
All earlier numerical outputs are preserved with COUNTERFACTUAL_VALIDITY_NOTICE.
Accounting reconciliation does not validate the counterfactual market path;
do not treat unresolved counts as established real-world inability to sell,
or earlier profitability/size comparisons as reliable until a coherent flow
and exit-management approach is established. Do not clip/reset reserves or
invent successful liquidation. Evidence: genesis_unresolved_audit_20261010_v1.

## October 10: simple historical-snapshot replacement and size comparison

User authorized the simplest sensible repair and matched USD1/USD100 versus
USD5/USD500 replay, with no drive access. `genesis_snapshot_compare.py` saves
a new12-book comparison in `genesis_snapshot_compare_20261010_v1`, preserving
all prior runs and kernels. Each fill uses the saved historical pool snapshot
and actual modeled token amount, including per-order integer AMM fees and
curve impact; no own-trade deltas persist into later snapshots or other fills.
This is explicitly an independent historical-liquidity approximation, not a
full shared-pool counterfactual. Cumulative own impact, own liquidity deposits,
market response and competition among simultaneous own orders are excluded.
Unavailable exit quotes retain inventory and retry after the next recorded
state plus the pinned sell delay, through tape end; no network submission or
fee is invented for a quote that cannot be formed. No retry was needed in
these12 completed books: every filled buy closes, with zero unresolved exits.
Both sizes retain fixed original top2% / Zeta3 top0.5% development cutoffs,
all1000 coins, fees and latency proxies, and both ATA scenarios. All books
lose realized cash under this approximation. Checks cover lot recovery,
unchanged snapshots, order-size impact, fees, all recorded fills, cash,
deposits, capacity and drawdown. POOL_DEPTH_DIAGNOSTIC shows many selected
entries have less than USD100 historical quote-side reserves; the assumed
minimum thousands of dollars is not present in those saved states. This
diagnostic is conditional on each book's admitted trades and does not isolate
liquidity effects from chronological bankroll differences. No live policy
or model changed; all data access remained local.

## October 10: fixed entry-liquidity floor

After the user accepted an entry filter, `genesis_snapshot_liquidity1000.py`
completed a separate12-book USD1/USD100 vs USD5/USD500 comparison in
`genesis_snapshot_liquidity1000_20261010_v1`. The fixed floor is USD1000 of
actual physical SOL-side reserves at both decision and buy-arrival time;
virtual quote reserves do not qualify. Arrival-time rejection cancels an
unsent buy without an invented network fee. Every filled entry was independently
checked against the recorded reserve floor. Models, cutoffs, latency, fees,
all1000 coins and both account scenarios are unchanged. All filled buys closed,
with no unresolved exits. Existing-account Zeta3 books have positive cash PnL
at both sizes; Zeta1 remains negative. Standard ATA sensitivity remains separate.
This retains the prior independent historical-snapshot approximation and all
its limitations, including no cumulative own impact or response of other traders.
No further cutoff or liquidity-floor search was performed; no drive accessed.

## October 10: USD10 tickets / USD1000 bankroll

User authorized increasing ticket and bankroll while limiting concurrent
positions to100. `genesis_snapshot_ticket10.py` completed six separate books
in `genesis_snapshot_ticket10_bank1000_20261010_v1`, retaining the fixed
USD1000 physical SOL-side floor at signal and arrival, all1000 coins and
unchanged models/cutoffs/fees/latency and snapshot approximation. Per-order
reservation is USD10 and acquisition cap USD1000, so pending buys and open
inventory combined cannot exceed100. POSITION_LIMIT_VERIFICATION checks all
recorded capacity values in exact USD10 increments; observed maxima are
59 for Zeta1,100 for equal-coin,99/100 for unnormalized by account scenario.
All filled buys close and no unresolved exits remain. Existing-account cash
PnL: Zeta1 -USD975.80; equal-coin +USD836.81; unnormalized +USD372.22.
These are exposed historical-liquidity approximation results, not executable
profitability. No external drive access or live-policy change occurred.

## October 10: USD20/30/40/50 with fixed USD1000 bankroll

User authorized four larger ticket sizes with unchanged USD1000 initial cash
and acquisition cap. `genesis_snapshot_sizes20_50.py` completed24 books in
`genesis_snapshot_sizes20_50_bank1000_20261010_v1`. Retains fixed physical
SOL-side floor USD1000 at signal/fill, frozen thresholds/models, all1000
coins and the identical historical-snapshot approximation and fees/latency.
The acquisition cap enforces at most50/33/25/20 pending/open lots respectively,
all below the requested100-position ceiling. LIMIT_FILTER_VERIFICATION checks
actual entry reserves and timeline reservation counts; all filled buys close.
Existing-account equal-coin cash PnL at20/30/40/50: +360.37/-247.41/-723.53/-946.16
USD; unnormalized: -102.55/-960.14/-952.73/-945.02 USD. No external drive,
retraining, cutoff change or live trading. Interpret as exposed approximation
results, not an optimized or live-validated sizing policy.

## October 10: isolate proportional funding/capacity at larger sizes

User asked whether larger-ticket losses reflected order-size execution or
unchanged funding/capacity. `genesis_snapshot_scaledbank20_50.py` completed
16 Zeta3 books in `genesis_snapshot_sizes20_50_scaledbank_20261010_v1`, using
20/2000,30/3000,40/4000,50/5000 USD ticket/initial cash and equal acquisition
caps (100 positions maximum). Other settings, snapshot method, models and
cutoffs remain identical. Both existing-account variants are positive at all
four sizes, unlike the fixed1000 cases. Equal-coin cash PnL:1518.15,2158.38,
2543.12,2910.86; unnormalized:592.87,680.83,430.28,92.64 USD. Percentage
returns decline with increasing ticket size even at proportional funding.
This distinguishes sensitivity to combined bankroll and acquisition cap;
it does not uniquely attribute residual effects to slippage rather than
other fill/trigger/admission changes. All positions close, cash/hashes and
100-position bounds verified. Still approximate exposed historical replay.
The standard ATA scenario intentionally still lacks account-close refunds;
it should not be described as realistic managed account cleanup. Deposits
are refundable capital, excluded from PnL, but affect available cash and
admissions. No drive access or live account operations occurred.
