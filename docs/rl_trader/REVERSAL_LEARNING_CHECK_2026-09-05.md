# Synthetic pullback/reversal control

User approved this follow-up after the simpler persistent-rise/fall check passed.
This is a bounded diagnostic, not evidence of real-market edge or a deployment.
The actual frozen specification is `data/rl_diagnostics/pullback_reversal_v1/protocol.json`,
written before any optimizer step. Code: `rl_trader/reversal_learning.py`.

## What is different

Eight training pairs (16 trajectories) each begin with the same upward move and
then the same downward price path. One member recovers; the other continues down.
Turn timing, pullback duration, initial price, drift and small noise vary by pair.
Each path lasts eight minutes. Four independently generated pairs are reserved
for final policy evaluation. Both seeds use the same four heldout pairs; those
are not sixteen independent test paths.

There is an intentionally informative synthetic cue: buying share remains near
68% during a recoverable pullback, but shifts near 32% when a sustained reversal
begins. Only observed trailing flow enters the features. The generator's future
turn/recovery times and subtype metadata are never network inputs. Price histories
are identical until the recovery fork. Unit tests check prefix invariance and
paired equivalence before the cue appears. This is a causal toy construction,
not empirical proof that actual coins reveal their future this reliably.
Prices and flow are scripted independently; this is a learning-control fixture,
not a physically faithful pool/transaction simulation.

## Unchanged machinery

Fresh seeds 7 and 19; 2,400 optimizer steps each, batch eight, beta one. Same
134-input recurrent distributional Q network, five exposure levels, 30-second
decisions, log-equity reward, observed-next-swap fills and assumed costs (0.3%
fee, 0.5% adverse slippage, $0.001 network fee). No imitation targets, missed-runner
penalties, forced actions, special pullback rewards or real-model weight changes.

Eight existing fixed/sticky counterfactual variants per TRAIN path. Exploratory
rollouts at steps 0/600/1200/1800 with epsilon 1/.7/.4/.1. Training checks at those
boundaries and final 2400. Heldout policy evaluation only at final. Target refresh
remains at step 2000 and is verified, leaving 400 further updates afterward.
Scaler fitting and replay contain training paths only. No best-checkpoint
selection, early stopping based on score, extra training or threshold adjustment.

## Fixed scoring

Both seeds must meet all criteria on training and heldout: capture at least half
the causal reference's mean log return; mean exposure at least 50% during the
initial rise and after recoveries; exposure at most 25% during sustained declines
starting 60 seconds after the turn; and positive mean log returns separately
on both recoverable-pullback and sustained-reversal paths.

The evaluation-only reference uses full exposure when the currently observed
trailing 30-second net flow is positive and flat otherwise. It uses the same
fills and costs; it receives no future timestamps. All five fixed-exposure
baselines and per-decision actions, rewards, drawdown and terminal marked
inventory are retained for diagnosis.

Holding through a pullback is NOT mandatory. Exiting and profitably re-entering
can be better and must not be punished to match a preferred narrative. The
exposure difference between paired declines is reported separately; it is not
a compulsory holding rule. Phase timestamps are used only after the run for
scoring, never for the policy's decisions or training reward.

## Limits and isolation

This does not validate real collectors, real feature accuracy, rare-event base
rates, subtle signal strength, long campaign memory, unseen market regimes,
portfolio allocation or live profitability. Most unused feature columns are
zero. Test behavior must be described precisely: eventual re-entry after a price
recovery is not proof of anticipating the recovery from flow.

Everything lives under a new `data/rl_diagnostics/pullback_reversal_v1` directory.
It refuses overwrite. Existing real weights are hashed before/after, no real
test outcomes are opened, synthetic experience never enters live replay, and
the scheduled monitor remains paused. Passive live collection is preserved.

## Completed results — September5 06:27UTC

Both original ten-step seeds learned the pullback/reversal distinction but
failed only the preset early-entry requirement. Both one-step comparison seeds
passed all preset criteria on TRAIN and the same eight heldout paths.

| Heldout measure | Original seeds7/19 | One-step seeds7/19 |
|---|---:|---:|
| Initial-rise exposure | 35% / 35% | 75% / 75% |
| Recovery exposure | 100% / 100% | 100% / 100% |
| Sustained-decline exposure | 0% / 0% | 0% / 0% |
| Reference mean-log capture | 71.88% / 70.70% | 107.26% / 105.49% |

All four runs have exactly2400 sequential optimizer steps and192 episodes from
16TRAIN paths, no heldout replay admissions, successful target refresh2000,
unchanged protected real weights and matching protocol source hashes. Initial
weights match across methods for each seed. Two seeds share the same eight
heldout paths; do not claim16 independent heldout examples per method.

The one-step policy sometimes exits before the synthetic turn. Restricted
generator timing and observable campaign age can help; this is not evidence of
a discovered real trading fingerprint. The reference is not an optimal upper
bound. No synthetic weights are deployed or merged into real replay.

The separate real one-step run is complete: reused DEVELOPMENT mean +23.76%
versus -5.12% originally, median +7.11%, 293 fills versus 1,640. This is not fresh
validation. Both monitors are paused; live collection continues. See the final
section in DIAGNOSTIC_INVESTIGATION_2026-09-05.md for verification and limitations.
