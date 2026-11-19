# ML Lab

> **OBSOLETE FOR CURRENT POLICY DEVELOPMENT (2026-09-02).** This directory
> contains historical supervised candidate-label and Entry Evaluation work. Do
> not resume, train, or deploy it as the current trading intelligence. Read
> [`../RL_COIN_TRADING_DOSSIER_2026-09-02.md`](../../docs/RL_COIN_TRADING_DOSSIER_2026-09-02.md).
> Preserve these files for provenance until an explicit, reviewed archive or
> deletion operation is authorized.

Offline research tools for Strategy 4 / Strategy 5 candidate quality.

The first goal is not live reinforcement learning. The first goal is a clean table:
when a candidate appeared, what happened next?

## Build Candidate Labels

```sh
python3 ml_lab/build_candidate_dataset.py
```

Default inputs:

- `data/strategy4_helius_live_paper.sqlite`
- `data/strategy5_helius_live_paper.sqlite`

Default output:

- `ml_lab/out/candidate_labels.csv`

The builder uses stored local data only. It does not call Helius or Jupiter.

It labels each candidate from the decision timestamp, not merely from the promotion timestamp.
If an Helius entry evaluation exists, that evaluation time is used as `decision_at`; otherwise the
Jupiter promotion time is used.

It labels each candidate with:

- forward returns at `15s`, `30s`, `60s`, `120s`, `300s`
- max favorable return in those windows
- max drawdown in those windows
- time to `+4%`, `+8%`, `+10%`, `+20%`, `+50%`, `+100%`
- exact-flow buy/sell/tx summaries when exact swap data exists
- `label_source`, so exact-flow labels can be separated from weaker Jupiter observation labels

## Report

```sh
python3 ml_lab/report_candidate_dataset.py
```

This prints hit rates, rough feature separation, and buckets for market cap / volume.
If sklearn is installed, it also fits a small random forest and prints feature importance.

Strategy 4 and Strategy 5 must be evaluated separately because they have different jobs:

- Strategy 4: sustained runner detection and position management
- Strategy 5: short impulse scalping

```sh
python3 ml_lab/report_candidate_dataset.py --strategy 4 --target hit_20pct
python3 ml_lab/report_candidate_dataset.py --strategy 5 --target hit_4pct
```

The report also runs a pure-stdlib one-rule threshold search. Treat those rules as candidate
hypotheses, not final trading rules.

## Train Models

```sh
scripts/ml_train.sh
```

Default models:

- `s4_hit_100pct`: Strategy 4 runner model, target is candidate reaching `+100%`
- `s4_hit_50pct`: Strategy 4 runner model, looser `+50%` target for more positive examples
- `s5_hit_20pct`: Strategy 5 scalp model, target is candidate reaching `+20%`
- `s5_hit_10pct`: Strategy 5 scalp model, looser `+10%` target for more positive examples

Outputs:

- `ml_lab/out/models/model_report.json`
- `ml_lab/out/models/*.joblib`
- `ml_lab/out/models/*_scored_candidates.csv`

Model type:

- soft-voting ensemble of `HistGradientBoostingClassifier` and `RandomForestClassifier`
- walk-forward validation by candidate time
- exact-flow labels only by default

These models are research/ranking tools. Do not wire them into live trading until their top-score
buckets keep working on fresh paper runs.

## Include Replay DB

```sh
python3 ml_lab/build_candidate_dataset.py \
  --db data/strategy4_helius_live_paper.sqlite \
  --db data/strategy5_helius_live_paper.sqlite \
  --db data/strategy4_replay.sqlite \
  --out ml_lab/out/candidate_labels_with_replays.csv
```

Use live-only data for generalization checks. Replay data is useful for case studies but is biased
toward coins we already cared about.
