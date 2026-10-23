# ML trajectory model: master design and development contract

Last updated: 2026-08-27

This is the master design document for the prediction component of the post-Pump.fun-
graduation trading project. It records the modelling decisions, unresolved assumptions,
causal-data requirements, proposed feature contract, evaluation standards, and promotion
criteria discussed on August 27, 2026.

The model must never become an opaque score trusted because one aggregate metric looks good.
Every important assumption must be written down, tested chronologically, and made visible in
the resulting model report.

## 1. What the prediction model is for

At each observation time `t`, the model receives only information that would have been known
at or before `t`. It produces a fresh probabilistic forecast of the coin's trajectory over
short horizons.

Initial horizons:

- 30 seconds;
- 1 minute;
- 2 minutes;
- 5 minutes.

The state is re-evaluated continuously. The model does not permanently classify a coin as a
winner or loser. A coin can transition from wait-worthy, to attractive, to strong-hold, to
dangerous as its price, flow, participation, supply, and market context change.

The prediction model does not initially decide position size, execute trades, or learn a
complete trading policy. Prediction and execution remain separate until the forecasts prove
useful out of sample. Reinforcement learning is therefore not part of the first model.

## 2. Exact questions the model should answer

Endpoint return alone is insufficient because it hides the path. A coin might fall 40%,
recover, and finish a horizon up 25%. That endpoint is positive, but the intervening collapse
may make the path untradeable.

The first model should expose three complementary descriptions of the future.

### 2.1 Return distribution

Estimate the distribution of terminal return at 30 seconds, 1 minute, 2 minutes, and 5
minutes. Represent this using calibrated cumulative thresholds, ordered probability bands,
and/or quantiles rather than a probability of one exact continuous return.

Examples of useful return thresholds:

- below -30%;
- below -20%;
- below -10%;
- below 0%;
- above +10%;
- above +20%;
- above +50%;
- above +100%.

Independent threshold predictions must be checked for monotonic consistency. For example,
`P(return > +50%)` cannot exceed `P(return > +20%)`. If independently trained heads violate
this, use an ordinal formulation or monotonic post-calibration.

### 2.2 Path distribution

Estimate maximum favorable excursion (MFE) and maximum adverse excursion (MAE) distributions
over the same horizons. Quantiles are more useful than only a mean because these returns are
heavy-tailed and right-skewed.

Candidate quantiles:

- 5th, 10th, 25th, 50th, 75th, 90th, and 95th percentiles.

### 2.3 Barrier ordering and tail events

Estimate concrete path-dependent events relevant to execution, such as:

- probability of +20% before -10%;
- probability of +50% before -15%;
- probability of +100% before -20%;
- probability of a -10%, -20%, or -30% adverse excursion;
- probability of a rug or rapid collapse;
- probability that neither barrier occurs within the horizon.

Barrier probabilities complement the return distribution; they do not replace it.

## 3. The right-tail and class-imbalance problem

The natural population is expected to contain many losers or untradeable coins and a small
minority of highly profitable runners. The exact prevalence must be measured rather than
assumed, but a strongly right-skewed outcome distribution is central to the problem.

A model optimized for ordinary accuracy could predict "not a runner" almost every time and
appear accurate while having no trading value. The design must therefore protect the rare
right tail without falsifying the true population probabilities.

Requirements:

- retain the natural runner/loser prevalence in validation and test periods;
- report precision-recall metrics, not accuracy alone;
- report runner recall among the highest-ranked predictions;
- report calibration, log loss, and Brier score;
- report false-positive losses and false-negative missed upside;
- evaluate simulated expected value after latency, fees, and slippage;
- evaluate results by day and by regime, not only in aggregate;
- never let one giant runner conceal persistent losses across many bad trades.

Rare runner observations may receive moderate training weight if necessary, but predictions
must then be recalibrated on an unweighted, naturally distributed chronological validation
set. The final untouched test set must never be class-balanced artificially.

Five-second rows from one coin are strongly correlated. Thousands of rows from one busy coin
are not thousands of independent examples. Dataset splits must be grouped by mint/campaign,
and evaluation must treat campaigns and days as the independent units. Row weighting or
sampling must prevent one long campaign from dominating training merely because it generated
more timestamps.

## 4. Initial model family

### 4.1 Mandatory transparent baseline

Use logistic regression as the sanity baseline for classification targets. The baseline
answers whether simple relationships contain genuine predictive signal and helps detect:

- leakage producing implausibly good results;
- broken or nearly unpredictable labels;
- class-imbalance tricks such as always predicting the majority outcome;
- complex models that add no real out-of-sample value;
- nonlinear gains that disappear outside the training data.

This is inexpensive insurance, not the intended production model.

### 4.2 First serious model

Use calibrated gradient-boosted decision trees, initially LightGBM or an equivalent
histogram-based implementation.

Why this family fits:

- handles nonlinear interactions among tabular state variables;
- does not require hardcoded feature conjunctions;
- allows the significance of one feature to depend on the rest of the state;
- handles mixed scales and missing values;
- works with less data than a deep sequence model;
- trains and iterates quickly;
- supports feature-level inspection and ablation;
- produces bounded, very fast live inference.

Model inference is technically proportional to the fixed number and depth of trees. Once the
model is trained, that cost is constant with respect to training-set size and elapsed market
history. Rolling features must also be maintained incrementally so feature construction does
not become the live bottleneck.

### 4.3 Later challengers, not initial dependencies

Only after the boosted-tree forecasts demonstrate walk-forward value should we compare:

- survival or competing-risk models for first-barrier timing;
- Hawkes-process features for transaction and buy/sell intensity;
- HMM/state-space models for latent market regimes;
- causal TCN/LSTM models for transaction ordering;
- transformers for longer sequence structure;
- bagged or stacked ensembles.

LightGBM is already an ensemble of boosted trees. A later ensemble is justified only when its
component models add independent unseen-day information. Bagging weak, redundant models adds
complexity without edge.

## 5. Dynamic predictions, not rigid trading rules

The model should learn nonlinear conditional relationships. For example, 60% buy share may
be constructive when participation is broad, price displacement is efficient, and bundled
supply is falling slowly, but meaningless during concentrated churn.

The intended behaviour is a continuously changing forecast, for example:

`P(+50% before -15%) = 0.38 -> 0.67 -> 0.81 -> 0.44`

The execution layer later decides what those changing probabilities justify. No feature
threshold should automatically become a hard trading rule merely because it sounds sensible.

## 6. Market regimes and recency

Regimes can reshape the upside and downside tails asymmetrically. Plausible outcomes include:

- runners becoming more frequent or larger while rug risk stays unchanged;
- both runner upside and rug frequency increasing during speculative frenzy;
- both upside and rug risk declining in a quiet, cleaner market;
- runner frequency falling while rug severity rises.

We must not encode "hot market" as a single assumption that moves the entire return
distribution in one direction.

Separate prediction heads receive the same causal regime context but may learn different
effects:

- upside-tail heads: MFE >= +20%, +50%, +100%;
- downside-tail heads: MAE <= -10%, -20%, -30%;
- rug/collapse head;
- terminal-return and excursion quantiles.

### 6.1 Recency weighting is not regime modelling

Giving newer training days more weight simply assumes newer observations are more relevant.
It cannot identify why conditions changed, and it can hurt if the market returns to an older
regime.

Plan:

- use explicit regime features as the primary mechanism;
- compare equal weighting against modest exponential decay;
- retrain from scratch daily rather than repeatedly mutating yesterday's model;
- test candidate half-lives chronologically, such as no decay, 60 days, and 30 days;
- permit different decay schedules for upside, downside, and rug heads;
- select decay using walk-forward validation, never the final untouched test set.

## 7. Proposed causal feature contract

One row represents one coin at observation time `t`, initially on a five-second grid. Every
feature must be reproducible live using information available at or before `t`.

The lists below define candidate feature families. Each family must earn inclusion through
chronological ablation; this is not permission to retain a permanent kitchen sink.

### 7.1 Coin and campaign state

- log market cap;
- log liquidity;
- seconds since graduation;
- seconds since current campaign began;
- time since prior campaign;
- number of earlier campaigns known at `t`;
- return since graduation;
- return since campaign start;
- distance from current campaign high;
- distance from lifetime high known at `t`.

### 7.2 Price behaviour

Across appropriate 5s, 15s, 30s, 60s, 120s, and 300s trailing windows:

- raw return;
- realized volatility;
- high-to-low range;
- drawdown from rolling high;
- price acceleration versus the preceding equal-duration window;
- directional efficiency: net displacement divided by total absolute movement;
- recent positive/negative return streak;
- time since last new high.

Directional efficiency helps distinguish retained displacement from high-volume chop.

### 7.3 Flow

Across appropriate 5s, 15s, 30s, 60s, and 300s trailing windows:

- log buy quote volume;
- log sell quote volume;
- buy share;
- signed net flow;
- net flow divided by liquidity;
- gross turnover divided by liquidity;
- buy-volume acceleration;
- sell-volume acceleration;
- recent sell volume relative to preceding buy volume;
- price response per unit of net flow;
- price response per unit of gross volume.

The price-response features help expose absorption and churn: substantial volume producing
little retained movement.

### 7.4 Participation and concentration

Across appropriate 15s, 60s, and 300s trailing windows:

- buy transaction count;
- sell transaction count;
- unique buyers;
- unique sellers;
- net buyer count;
- newly arriving buyer share;
- repeat-buyer share;
- median trade size;
- 90th-percentile trade size;
- largest trade as a percentage of volume;
- top-one and top-five wallet volume concentration;
- buyer-arrival acceleration.

These distinguish broad demand from a few wallets recycling flow.

### 7.5 Raw-candle and Heikin Ashi structure

- completed raw 1m return and range;
- completed raw 1m upper/lower wick ratios;
- completed 1m HA direction, body/range ratio, wick structure, and streak;
- last completed 5m HA direction, body/range ratio, wick structure, and streak;
- current partial 1m/5m return and range;
- seconds elapsed inside each partial candle.

Completed and partial candles must be separate features. A partial candle must never be
represented as if it had closed.

### 7.6 Bundle and supply state

Initial bundle fingerprinting is feasible and requires a separate bounded job for every mint.
Candidate initial features:

- initial bundled-supply percentage;
- initial largest-cluster percentage;
- number of initial clustered wallets;
- confidence and completeness of the fingerprint.

Historical bundle state uses `known_owner_lower_bound_v1`. The initial same-slot bundle owner
and token-account set is fixed from launch evidence. A separate wallet-centric reconstruction
then follows balance and transfer events in causal order. At observation time `t`, it reports
only inventory still held by owners identified at launch.

Important limits:

- a present-day account query is never accepted as historical state;
- pool-address transactions alone are insufficient;
- inventory transferred to an unlinked owner becomes unattributed outflow rather than being
  silently assigned to the original cluster;
- newly discovered token accounts are included only when their known owner can be established;
- a row is available only when the reconstruction watermark proves complete coverage through
  `t`; otherwise the values are missing and `bundle_state_available=0`;
- this is a lower bound on coordinated inventory, not proof that unlinked wallets are unrelated;
- current known-owner holdings may exceed launch inventory if those owners later accumulate.

Implemented candidate features:

- known-owner supply percentage at `t`;
- known-owner inventory as a percentage of initial bundled inventory;
- unattributed outflow as a percentage of supply;
- tracked owner/account counts;
- time since the last tracked bundle event;
- explicit reconstruction availability.

The implementation and causal invariants exist, but the feature remains excluded from training
until the wallet-history backfill is run, its coverage is reconciled, and historical/live parity
is demonstrated on known examples.

### 7.7 Minimal market-regime context

All values use trailing information only:

- aggregate PumpSwap-graduate buy volume over 5m and 1h;
- number of actively traded graduated coins over 5m and 1h;
- share of graduate activity captured by the five most active coins;
- cross-sectional median and 90th-percentile 5m return;
- fraction of active graduated coins positive over 5m;
- SOL return and realized volatility over 5m and 1h;
- BTC return and realized volatility over 1h;
- hour of day encoded cyclically.

Experimental regime features, added and tested separately:

- trailing graduation count;
- fraction of active coins making new highs;
- 24-hour BTC/SOL context;
- day of week.

Graduation count has no assumed sign. Many launches might fragment attention or indicate broad
risk appetite. It remains only if unseen-day evidence supports it.

### 7.8 Data quality is not alpha

Incomplete coverage, unsupported transaction types, missing source data, and sampling state
must be recorded for audit and abstention. They should not casually become predictive inputs,
because the model could learn artifacts of our collection process rather than market behaviour.

## 8. Explicit feature exclusions

Never use:

- final campaign peak;
- future lifetime high;
- future campaign duration;
- whether the coin eventually became a runner;
- an enrichment-window ending reason derived using future data;
- a current wallet balance masquerading as a historical balance;
- Jupiter/Fomo observations that cannot be reconstructed historically;
- mint address or token name as identity shortcuts;
- a data-quality gap represented as ordinary zero activity;
- any statistic normalized using a future day's final total;
- labels, future columns, or label-derived metadata in the feature matrix.

## 9. Leakage and causal-data contract

For every feature row at observation time `t`:

- all contributing transactions must have event time <= `t`;
- availability latency must match what live collection can achieve;
- all rolling windows must end at `t`;
- bundle state must be reconstructed as of `t`, not queried from the present;
- market-wide features must use only coins and events visible by `t`;
- future-horizon labels must remain physically separate from model features;
- changing any event after `t` must not change that row's features;
- the complete label horizon must lie inside verified decoded coverage;
- campaign/window selection must not leak a future outcome into decision eligibility.

Required automated causal test: mutate all data after an observation timestamp and prove that
the observation's feature vector remains byte-for-byte unchanged while its future labels may
change.

## 10. Training design

- construct rows chronologically;
- group rows by mint and campaign;
- keep all rows from a mint/campaign in one chronological partition;
- never randomly mix future campaigns into training;
- train the logistic baseline and boosted-tree candidate on identical splits;
- fit calibrators only on validation data not used to fit the underlying model;
- version feature formulas, targets, windows, weights, and source-data policy;
- persist the exact training date boundaries and dataset fingerprint;
- rerun from scratch daily when updating the production candidate.

Candidate weighting components must remain separately auditable:

- natural row weight;
- campaign-correlation adjustment;
- rare-tail training adjustment;
- recency decay;
- any regime balancing.

Do not silently multiply several weights together without reporting the resulting effective
weight distribution by day, campaign type, and outcome.

## 11. Walk-forward evaluation

Use expanding or rolling chronological evaluation:

1. train on an initial sequence of earlier days;
2. validate on the next unseen days;
3. move the boundary forward and repeat;
4. preserve the newest block as a completely untouched final test;
5. inspect that final test only after model and hyperparameter decisions are frozen.

All related rows from a mint/campaign stay together. Market regime and time are part of the
evaluation structure, not random shuffle variables.

Report:

- event prevalence and constant-probability baseline;
- logistic-regression baseline;
- calibration curves and expected calibration error;
- log loss and Brier score;
- PR-AUC, ROC-AUC where useful, and top-ranked hit rates;
- MFE/MAE quantile coverage and error;
- monotonic consistency of probability thresholds;
- runner recall and captured upside;
- average, median, and tail loss on false positives;
- results per day and per observed regime;
- stability across walk-forward folds;
- execution replay after realistic latency, fees, slippage, and sizing;
- portfolio-level drawdown and survival through long loser sequences.

No one metric establishes edge.

## 12. Feature-family ablation

Feature inclusion is empirical, not aesthetic. Compare chronologically:

1. price and flow core;
2. plus participation/concentration;
3. plus candle/HA structure;
4. plus initial bundle fingerprint;
5. plus minimal market regime context;
6. each experimental regime subgroup separately;
7. remaining-bundle features only after reconstruction is proven.

Keep a feature family only when it improves unseen-day calibration, tail detection, and/or
simulated expected value without unacceptable instability or worst-case regressions.

Feature importance and SHAP values explain model usage; they do not establish causality.

## 13. Model visibility contract

### Before training

- exact prediction question and horizon;
- exact feature formulas and live availability argument;
- label formula, including barrier ordering and missing-future handling;
- train, validation, walk-forward, and untouched test dates;
- every exclusion, unsupported transaction class, and sampling decision;
- all weighting formulas and their effective distributions;
- causal test proving future mutations cannot change earlier features.

### After training

- dataset fingerprint and model version;
- model type and full hyperparameters;
- event prevalence and naive baselines;
- calibration and ranking quality;
- metrics by day, horizon, outcome tail, and market regime;
- feature-family ablations;
- concrete best predictions, false positives, and false negatives with mint/time;
- probability traces through representative campaigns;
- performance after realistic execution constraints;
- plain status: plumbing test, research candidate, paper eligible, or live eligible.

## 14. Current implementation status

The repository now contains two deliberately separate layers.

The versioned research contract layer:

- `model_contract.py` declares every proposed feature, its historical/live source,
  availability status, horizon, target family, split requirements, and recency-policy
  candidates. A trainer must reject undeclared or unavailable features.
- `trajectory_targets_v2.py` constructs causal 30-second, 1-minute, 2-minute, and 5-minute
  terminal-return, MFE, MAE, threshold-event, and barrier-ordering targets. It rejects
  incomplete future coverage and marks same-bucket dual barrier hits ambiguous rather than
  inventing intrabucket order.
- `training_policy.py` assigns complete mint/campaign groups chronologically, purges groups
  whose labels cross split boundaries, and balances repeated rows at campaign level before
  applying any experimental recency decay.
- The corresponding unit tests currently exercise contract validity, historical/live feature
  availability, multi-horizon causality, incomplete-label rejection, barrier ambiguity,
  chronological group purging, campaign weighting, and future-row rejection.

This contract is still marked `draft_research_contract` and `production_eligible=false`.
It is infrastructure for honest experiments, not a trained model or evidence of edge.

The repository also contains a preliminary causal five-second dataset and baseline pipeline:

- `build_trajectory_dataset.py` currently defines 25 smoke-test features;
- `train_trajectory_baseline.py` trains inspectable histogram-gradient-boosting classifiers
  and regressors;
- `inspect_trajectory_prediction.py` exposes individual predictions and feature sensitivity.

`trajectory_baseline_v1` predicts:

- probability of +50% before -20% over five minutes;
- probability of -20% before +50% over five minutes;
- expected five-minute MFE;
- expected five-minute MAE.

This is a plumbing smoke test, not evidence of trading edge and not the final feature or target
contract. It proves the dataset, leakage controls, training, persistence, reporting, and
per-prediction inspection path before the full historical dataset is admitted.

## 15. Promotion rule

No model is promoted because it improves one aggregate score, looks profitable on selected
coins, or explains familiar historical examples.

Promotion requires:

- consistent walk-forward improvement over transparent baselines;
- useful probability calibration;
- acceptable false-positive and worst-case losses;
- runner recall sufficient to retain the strategy's right-tail opportunity;
- stability across observed market regimes;
- no unresolved leakage or historical/live feature mismatch;
- improvement in an execution replay not used for tuning;
- successful paper operation before any real-money consideration.

## 16. Settled decisions versus unresolved questions

### Settled

- predictions are causal, rolling, dynamic, and multi-horizon;
- forecast both terminal distributions and path-dependent outcomes;
- model upside, downside, and rugs separately enough to allow asymmetric regime effects;
- logistic regression is the mandatory sanity baseline;
- calibrated gradient-boosted trees are the first serious model;
- prediction and execution remain separate initially;
- chronological grouped evaluation is mandatory;
- natural class prevalence remains intact in validation/test;
- initial bundle fingerprinting is useful context, not automatically a hard rejection;
- correctness and auditability outrank model sophistication.

### Unresolved and requiring evidence

- exact return thresholds, probability bands, and quantiles;
- exact observation frequency and treatment of highly repetitive states;
- optimal campaign-level row weighting;
- whether rare-tail upweighting improves useful ranking without harming calibration;
- whether any recency decay helps, and whether each prediction head needs a different decay;
- which minimal market-regime features genuinely add value;
- whether graduation count matters;
- how often historical known-owner bundle state can be reconstructed with complete coverage;
- whether deep sequence models add independent value after the tabular baseline;
- the later mapping from probability forecasts to buy, hold, exit, and sizing actions.

These questions must be answered with chronological evidence, not intuition alone.

## 17. August 24 causal USD baseline and boosted-tree challenger

The first serious single-day comparison now uses `trajectory_5s_v3_aug24_usd`:

- 210,384 rolling observations from 924 graduated mints;
- 138 declared features and 80 forward targets;
- 30-second, 60-second, 2-minute, and 5-minute horizons;
- 123,522 train rows, 39,070 validation rows, and 40,744 untouched test rows;
- 7,048 rows purged because their future labels crossed a split boundary.

### USD and market-cap contract

All token prices, quote volumes, price paths, candles, and labels are normalized to USD
before feature or target calculation. SOL-quoted pools use the latest completed Coinbase
SOL-USD one-minute candle known at the event time. USDC/USDT pools use a one-dollar quote.
Unknown quote assets fail closed.

The matrix contains `log_market_cap_usd`, calculated as causal token USD price times the
standard 1-billion-token Pump.fun supply. It deliberately does not also contain absolute
token price: for a fixed supply those are the same signal plus a constant. SOL returns and
volatility remain separate regime features, so SOL movement is not hidden inside market cap.

### Liquidity representation

Exact reserve liquidity is not fabricated. `log_liquidity` and reserve-normalized flow remain
missing until reserve reconstruction is audited. The usable matrix already contains causal
economic depth footprints: price displacement per net flow, price displacement per gross
flow, directional efficiency, ranges, volatility, and trade-size/flow distributions. These
show how much price moved in response to USD flow. Initial reserve and expected-depth
features should be added only after their historical and live formulas agree exactly.

### Fixed one-day comparison

Both models used the identical chronological campaign-purged split. Logistic regression was
the mandatory transparent baseline. LightGBM used one fixed conservative configuration,
without hyperparameter search; its probability calibration was fitted on validation only.

| Horizon | Terminal log loss logistic / LightGBM | +50% MFE AUC logistic / LightGBM | -20% MAE AUC logistic / LightGBM |
|---:|---:|---:|---:|
| 30s | 1.1269 / 1.0738 | 0.9013 / 0.9133 | 0.8888 / 0.9056 |
| 60s | 1.3004 / 1.2351 | 0.8863 / 0.8983 | 0.8861 / 0.9057 |
| 120s | 1.4530 / 1.3801 | 0.8727 / 0.8833 | 0.8887 / 0.9066 |
| 300s | 1.5743 / 1.4946 | 0.8526 / 0.8628 | 0.8857 / 0.9002 |

LightGBM won all twelve primary single-day comparisons. The top-decile opportunity score
(`P(MFE >= 50%) - P(MAE <= -20%)`) also improved the selected test rows at most horizons,
but it remains a retrospective ranking diagnostic, not executable PnL.

Conclusion: nonlinear interactions exist and LightGBM is the preliminary challenger leader.
It is not a selected production model. Promotion requires expanding-day walk-forward folds,
campaign-balanced and regime-specific diagnostics, stable calibration, an untouched newest
multi-day holdout, and then a frozen execution replay including fees, slippage, and latency.

Artifacts:

- `data/ml_model/trajectory_v3_aug24_usd.npz`
- `data/ml_model/trajectory_v3_aug24_usd.manifest.json`
- `data/ml_model/models/trajectory_logistic_v3_aug24_usd_baseline/report.json`
- `data/ml_model/models/trajectory_lightgbm_v3_aug24_usd_challenger/report.json`
- `data/ml_model/models/trajectory_v3_aug24_model_comparison.md`

## 18. Initial-launch versus reactivation split experiment

The August 24 comparison was repeated without changing features, chronological boundaries,
model parameters, or calibration rules. The only changed variable was the training cohort.

- Mixed training: initial launches plus later campaigns.
- Launch-only training: ordinal-zero campaigns only.
- Unseen-launch test: 145 later initial campaigns from mints absent from launch training.
- Reactivation test: 146 later campaigns.
- Strict unseen-mint reactivation diagnostic: 29 campaigns from mints absent from both launch
  training and launch validation. This last subgroup is small and must not drive selection.

Campaign-balanced LightGBM results:

| Cohort | Horizon | Mixed terminal LL / launch-only | Mixed +50% AUC / launch-only | Mixed -20% AUC / launch-only |
|---|---:|---:|---:|---:|
| Unseen initial launch | 30s | 1.444 / 1.445 | .849 / .846 | .823 / .825 |
| Unseen initial launch | 60s | 1.607 / 1.612 | .817 / .812 | .822 / .824 |
| Unseen initial launch | 120s | 1.697 / 1.700 | .783 / .785 | .832 / .829 |
| Unseen initial launch | 300s | 1.524 / 1.526 | .762 / .762 | .844 / .849 |
| Later reactivation | 30s | .745 / .783 | .889 / .771 | .902 / .883 |
| Later reactivation | 60s | .902 / .960 | .883 / .730 | .877 / .850 |
| Later reactivation | 120s | 1.090 / 1.172 | .844 / .668 | .833 / .807 |
| Later reactivation | 300s | 1.408 / 1.559 | .797 / .611 | .776 / .750 |

Conclusions:

- Later-campaign examples did not materially harm unseen initial-launch performance.
- Initial-launch relationships transfer somewhat to reactivations at short horizons, but the
  transfer degrades sharply as the horizon grows.
- Mixed training learned additional reactivation structure and was materially stronger there.
- Mixed headline metrics are partly aided by the model knowing whether it is observing a launch
  or reactivation, whose outcome base rates differ substantially. This is valid causal context,
  but a single blended metric can overstate within-cohort discrimination.
- Keep the mixed model as the current challenger; do not replace it with launch-only training.
- Every future walk-forward report must show unseen initial launches, reactivations, and the
  combined population separately. Specialized heads remain an experiment, not an assumption.

Artifact: `data/ml_model/models/campaign_transfer_aug24.json`.

## 19. Multi-day archive ingestion contract

The completed historical archive currently covers August 4 through August 23 in two
physical formats. August 4–13 uses committed HSP3 day shards, with some windows retained
as checksummed legacy-spool prefixes. August 14–23 uses the committed legacy page spool.
Those layouts must never become a model feature or create different decoding behaviour.

`archive_training_source.py` exposes one strict page stream over both formats. It validates
checksums, page identities, transaction totals, pagination-token continuity, and complete
window exhaustion before a day is accepted. `stage_archived_training_day.py` decodes one
day into a disposable SQLite source and reconciles planned windows, pages, transaction
memberships, decode audits, normalized swaps, and SQLite integrity. The immutable raw data
remains on the external archive.

`prepare_archived_model_days.py` then creates one independently checksummed USD trajectory
shard per day. It deletes a temporary source only after the final shard passes its feature,
target, row-count, and checksum contract. A restart skips only days whose final artifacts
validate. `trajectory_dataset_index.py` reads selected features and targets one day at a
time and remaps mint identities globally, avoiding a memory-heavy physical merge.

This prepares the data; it does not authorize a final model fit. The first multi-day model
evaluation must retain mixed launch/reactivation training while reporting unseen initial
launches and reactivations separately. Splits must be chronological by whole calendar days,
use expanding-window/roll-forward evaluation, purge labels crossing boundaries, and leave
the newest multi-day holdout untouched until the pipeline and model configuration freeze.
