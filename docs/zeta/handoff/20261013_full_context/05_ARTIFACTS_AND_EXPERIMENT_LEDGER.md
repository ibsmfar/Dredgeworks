# Zeta artifacts and experiment ledger

All original paths in this document are beneath `/Users/ibrahim/anon_code/kill_trenches` unless explicitly stated. Historical commands identify reproducibility entry points; do not run them without a current authorized task. This bundle retains aggregate evidence without raw wallet/secret files or the huge dataset.

## Core implementation and source locations

| Purpose | Source |
|---|---|
| Original features and labels | zeta/generated/zeta_scale_20261003_v1/coins; zeta/research/scale.py; alpha/barrier_lightgbm/labels.py |
| Genesis feature caches | zeta/generated/zeta_unseen_20261004_v1/coins |
| Genesis decoded tapes | zeta/generated/genesis_zeta_2_barrier_20261007_v1/tapes |
| Zeta3 severity construction | zeta/research/downside_v3/run.py and core.py; zeta/generated/zeta_3_20261009_v1/severity |
| Local reduced fits | zeta/research/downside_v3/reduced_fit.py; zeta/generated/zeta_3_20261010_reduced_v1 |
| Pool integer arithmetic and historic decoding | zeta/research/execution_aware_v2/pool.py and pipeline.py |
| Same-state sequential pool replay | zeta/research/downside_v3/policy_overlap_compare.py, EpochPool |
| Conservative winner and impact admission | zeta/research/downside_v3/liquidity_risk_policy.py |
| Common-development fair cutoffs | zeta/research/downside_v3/matched_devrate_compare.py; development_rate_sensitivity.py |
| Latest target and quote diagnostic | genesis_postswap_label_audit_20261013_v1/{audit,control,present}.py |
| Exact signal-to-lot mapping and price decomposition | genesis_label_return_gap_20261013_v1/{analyze,explain}.py; ENTRY_PRICE_GAP.json |
| Fee fields and receipts verification | fee_field_verification_20261012_v1; execution/evidence/live_fee_audit_20261010/receipts |
| Raw live ledger | zeta/execution/runtime/live/ledger.sqlite, READ ONLY if needed; never load wallet config |
| Latest local source availability | relabel_local_availability_20261013_v1/REPORT.json and inventories |
| Historic engine/live implementation | legacy/Zeta_execution_20261005_historical.md; zeta/execution/*.md |

The exact module filename for a comparison should be verified locally before invocation; do not infer it from a report folder. All matching runner files are listed below. `.venv-ml/bin/python` is the verified analysis/fit environment. `.venv-rl` lacks LightGBM; never resolve the Python symlink to its system target.

## Tape and mapping schema

`tapes/{mint}.npz`: times(int64 relative seconds),pools(int64 N×7),valid(bool),market(transaction state indices with decoded swaps),prices(float64 last swap-average price),signal_state(active feature origin state indices),signal_age(active ages). Pools columns: base raw token, physical quote lamports, virtual quote lamports, LP/protocol/creator/cashback bps. `.json` pins mint, historical FX, source start/end, tape SHA, audit, raw_digest_verified and signal_origin_verified.

Genesis predictions are full original feature-row order, including quiet rows. Filter k==0 to match signal_state; maintain original cohort order. Lot ID is initial signal-event serial, not an arbitrary chronological fill counter. The label audit uses exact saved mapping and independently verifies origin ages.

Genesis original predictions SHA:6b90f42a071686ecd1561cc50807cbc507bd3d5003c90d1ecce71acee3845d8e. Equal prediction SHA:56d6e79ebd566eb61bbb4421f5d966699689426102999f26ba6872c11bd38546. Unnormalized:0cc21e722f86d529fe8edad40e2948941aa5c79182afe09122d81de2148f4ab0. Model hashes are in research document and protocol copies. Assert current hashes before any future run rather than trusting a filename.

## Graphs and descriptive reports

`liquidity_analysis_20261011_v1/Liquidity analysis.html`: 01_liquidity_universe,02_entry_depth_outcomes,03_trade_age,04_age_liquidity_heatmap,05_tails_concentration,06_sizing,07_liquidity_change_execution PNGs plus SUMMARY/JOINED_RECORDS/INPUT_HASHES. `genesis_first_swap_liquidity_20261010_v1/REPORT.json` covers first states. `liquidity_origin_audit_20261011_v1` concerns origin diagnostics.

`mark_to_market_20261012_v1`, `bankroll_paths_20261012_v1`, and `liquidation_equity_20261012_v1` contain earlier equity explorations. The user settled on cash+tokens×current mark, not hypothetical liquidation. Use newest curve definitions, not a chart merely because it has equity in the name. `genesis_filtered_sizes_20261012_v1` contains absolute/normalized charts for all 12 ticket/bankroll pairs under sequential fills. `genesis_devrate_sensitivity_20261013_v1/Comparison.html` and comparison.png contain the latest fair-rate books. Latest label chart is copied into evidence and displayed in original Audit.html.

## Historical experiment identity

The automatically extracted ledger below contains saved result fields, not recomputed new simulations. Multiple rows may refer to root and sub-book copies of the same result. Status labels distinguish superseded kernels; never sum overlapping books or compare account scenarios as independent datasets. Full numerical fields are in EXPERIMENT_LEDGER.json; ARTIFACT_INDEX.json lists original run folders and root checks. The legacy October10 document includes full first-generation sizing/ATA/trade-count tables and earlier live-loss context.

## Research runner filenames

`__init__.py`, `core.py`, `development_rate_sensitivity.py`, `filtered_size_comparison.py`, `genesis_baseline_audit.py`, `genesis_cutoff_sweep.py`, `genesis_simulation.py`, `genesis_size5.py`, `genesis_size5_bank500.py`, `genesis_snapshot_compare.py`, `genesis_snapshot_liquidity1000.py`, `genesis_snapshot_scaledbank20_50.py`, `genesis_snapshot_sizes20_50.py`, `genesis_snapshot_ticket10.py`, `genesis_top2.py`, `liquidity_risk_policy.py`, `matched_devrate_compare.py`, `matched_devrate_ticket1.py`, `monitor.py`, `policy_overlap_compare.py`, `policy_screen.py`, `reduced_fit.py`, `run.py`, `unresolved_audit.py`, `zeta1_zeta3_risk_compare.py`

## Verified artifact folders

| Folder | Interpretation | Root evidence |
|---|---|---|
| [bankroll_paths_20261012_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/bankroll_paths_20261012_v1) | Supporting evidence; inspect specific protocol/result scope | REPORT.json, COMPLETE.json, VERIFICATION.json |
| [fee_field_verification_20261012_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/fee_field_verification_20261012_v1) | Supporting evidence; inspect specific protocol/result scope | REPORT.json |
| [genesis_context_20261006](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_context_20261006) | Supporting evidence; inspect specific protocol/result scope | RESULTS.json |
| [genesis_devrate_sensitivity_20261013_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_devrate_sensitivity_20261013_v1) | Latest 0.5/1/2% development rates, $1/$100, risk rules | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json, INDEPENDENT_VERIFICATION.json |
| [genesis_filtered_sizes_20261012_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_filtered_sizes_20261012_v1) | Same-state sequential fill size books; see ledger | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json, INDEPENDENT_VERIFICATION.json |
| [genesis_first_swap_liquidity_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_first_swap_liquidity_20261010_v1) | Supporting evidence; inspect specific protocol/result scope | REPORT.json |
| [genesis_label_return_gap_20261013_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_label_return_gap_20261013_v1) | Exact origin/label versus return diagnostic | REPORT.json, VERIFICATION.json |
| [genesis_liquidity_risk_policy_20261012_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_liquidity_risk_policy_20261012_v1) | Conservative policy, prior unmatched model selectivity | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json, INDEPENDENT_VERIFICATION.json |
| [genesis_matched_devrate_20261012_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_matched_devrate_20261012_v1) | Fair 0.5% development rate, $10/$1000, risk rules | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json, INDEPENDENT_VERIFICATION.json |
| [genesis_matched_devrate_ticket1_20261012_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_matched_devrate_ticket1_20261012_v1) | Fair 0.5% development rate, $1/$100, risk rules | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json, INDEPENDENT_VERIFICATION.json |
| [genesis_overlap_policy_20261012_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_overlap_policy_20261012_v1) | Same-state sequential fill comparison; unrestricted concentration risk | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json, INDEPENDENT_VERIFICATION.json |
| [genesis_pnl_reconciliation_20261012_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_pnl_reconciliation_20261012_v1) | Accounting diagnostic; ablations not independent strategies | REPORT.json, VERIFICATION.json |
| [genesis_postswap_label_audit_20261013_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_postswap_label_audit_20261013_v1) | Corrected-target diagnostic; no fit/no PnL change | PROTOCOL.json, REPORT.json, COMPLETE.json, status.json |
| [genesis_size5_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_size5_20261010_v1) | Historical overlay; unresolved-size interpretation superseded | RUN_PROTOCOL.json, COMPLETE.json, status.json, VERIFICATION.json |
| [genesis_size5_bank500_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_size5_bank500_20261010_v1) | Historical overlay; unresolved-size interpretation superseded | RUN_PROTOCOL.json, COMPLETE.json, status.json, VERIFICATION.json |
| [genesis_snapshot_compare_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_snapshot_compare_20261010_v1) | Independent snapshot approximation; superseded by same-state sequencing | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json |
| [genesis_snapshot_liquidity1000_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_snapshot_liquidity1000_20261010_v1) | Independent snapshot approximation; superseded by same-state sequencing | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json |
| [genesis_snapshot_sizes20_50_bank1000_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_snapshot_sizes20_50_bank1000_20261010_v1) | Independent snapshot approximation; superseded | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json |
| [genesis_snapshot_sizes20_50_scaledbank_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_snapshot_sizes20_50_scaledbank_20261010_v1) | Independent snapshot approximation; positive sizing results superseded | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json |
| [genesis_snapshot_ticket10_bank1000_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_snapshot_ticket10_bank1000_20261010_v1) | Independent snapshot approximation; +836.81 superseded | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json |
| [genesis_ticket1_cost_attribution_20261012_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_ticket1_cost_attribution_20261012_v1) | Same-trade price layers; not a rerun | REPORT.json, VERIFICATION.json |
| [genesis_top2_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_top2_20261010_v1) | Historical overlay; performance interpretation superseded | RUN_PROTOCOL.json, COMPLETE.json, status.json, VERIFICATION.json |
| [genesis_unresolved_audit_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_unresolved_audit_20261010_v1) | Diagnostic of invalid overlay, not strategy result | REPORT.json, COMPLETE.json |
| [genesis_zeta1_zeta3_risk_compare_20261012_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_zeta1_zeta3_risk_compare_20261012_v1) | Before fairness correction; compare development activity | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json, INDEPENDENT_VERIFICATION.json |
| [genesis_zeta3_cutoff_sweep_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_zeta3_cutoff_sweep_20261010_v1) | Historical overlay; cutoff-profit interpretation superseded | PROTOCOL.json, RESULTS.json, COMPLETE.json, status.json |
| [genesis_zeta_1_baseline_audit_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_zeta_1_baseline_audit_20261010_v1) | Supporting evidence; inspect specific protocol/result scope | RUN_PROTOCOL.json, COMPLETE.json, status.json, VERIFICATION.json |
| [genesis_zeta_2_barrier_20261007_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_zeta_2_barrier_20261007_v1) | Historical overlay; tape data still used; performance interpretation superseded | RUN_PROTOCOL.json, status.json |
| [genesis_zeta_3_20261010_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/genesis_zeta_3_20261010_v1) | Historical overlay; performance interpretation superseded | RUN_PROTOCOL.json, COMPLETE.json, status.json |
| [liquidity_analysis_20261011_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/liquidity_analysis_20261011_v1) | Supporting evidence; inspect specific protocol/result scope | SUMMARY.json, COMPLETE.json |
| [liquidity_origin_audit_20261011_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/liquidity_origin_audit_20261011_v1) | Supporting evidence; inspect specific protocol/result scope | REPORT.json |
| [mark_to_market_20261012_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/mark_to_market_20261012_v1) | Supporting evidence; inspect specific protocol/result scope | REPORT.json, COMPLETE.json |
| [relabel_local_availability_20261013_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/relabel_local_availability_20261013_v1) | Supporting evidence; inspect specific protocol/result scope | REPORT.json |
| [zeta_3_20261009_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/zeta_3_20261009_v1) | Supporting evidence; inspect specific protocol/result scope | PROTOCOL.json, ERROR.json, status.json |
| [zeta_3_20261010_reduced_v1](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/zeta_3_20261010_reduced_v1) | Supporting evidence; inspect specific protocol/result scope | PROTOCOL.json, COMPLETE.json, status.json |
| [zeta_v2_setup](/Users/ibrahim/anon_code/kill_trenches/zeta/generated/zeta_v2_setup) | Supporting evidence; inspect specific protocol/result scope | PROTOCOL.json, status.json |

## Saved numerical portfolio ledger

| Run and book | Net USD entry day FX | Closed | Coins | Win rate | Unresolved |
|---|---:|---:|---:|---:|---:|
| genesis_devrate_sensitivity_20261013_v1 / ./original_existing_rate0.005 | -3.6229 | 473 | 221 | 36.36% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./original_ATA_rate0.005 | -3.6229 | 473 | 221 | 36.36% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./original_existing_rate0.01 | -22.3840 | 1355 | 394 | 40.22% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./original_ATA_rate0.01 | -19.9628 | 1128 | 366 | 42.29% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./original_existing_rate0.02 | -97.2613 | 4024 | 318 | 36.53% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./original_ATA_rate0.02 | -52.6727 | 2582 | 213 | 37.53% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./equal_coin_existing_rate0.005 | -8.0981 | 361 | 182 | 35.73% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./equal_coin_ATA_rate0.005 | -8.0981 | 361 | 182 | 35.73% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./equal_coin_existing_rate0.01 | -60.9717 | 2306 | 414 | 34.43% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./equal_coin_ATA_rate0.01 | -45.2512 | 1338 | 248 | 33.26% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./equal_coin_existing_rate0.02 | -97.2117 | 4002 | 294 | 34.33% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./equal_coin_ATA_rate0.02 | -55.6179 | 2767 | 200 | 35.06% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./unnormalized_existing_rate0.005 | -7.0986 | 430 | 203 | 36.51% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./unnormalized_ATA_rate0.005 | -7.0986 | 430 | 203 | 36.51% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./unnormalized_existing_rate0.01 | -68.0712 | 2902 | 450 | 34.15% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./unnormalized_ATA_rate0.01 | -45.4908 | 1641 | 247 | 33.03% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./unnormalized_existing_rate0.02 | -98.5556 | 3349 | 159 | 31.77% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / ./unnormalized_ATA_rate0.02 | -72.8753 | 2499 | 122 | 31.65% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / unnormalized_ATA_rate0.02 | -72.8753 | 2499 | 122 | 31.65% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / original_ATA_rate0.01 | -19.9628 | 1128 | 366 | 42.29% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / equal_coin_ATA_rate0.02 | -55.6179 | 2767 | 200 | 35.06% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / equal_coin_existing_rate0.02 | -97.2117 | 4002 | 294 | 34.33% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / equal_coin_existing_rate0.005 | -8.0981 | 361 | 182 | 35.73% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / original_existing_rate0.02 | -97.2613 | 4024 | 318 | 36.53% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / unnormalized_existing_rate0.02 | -98.5556 | 3349 | 159 | 31.77% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / unnormalized_ATA_rate0.005 | -7.0986 | 430 | 203 | 36.51% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / original_ATA_rate0.005 | -3.6229 | 473 | 221 | 36.36% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / equal_coin_ATA_rate0.01 | -45.2512 | 1338 | 248 | 33.26% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / equal_coin_existing_rate0.01 | -60.9717 | 2306 | 414 | 34.43% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / original_ATA_rate0.02 | -52.6727 | 2582 | 213 | 37.53% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / unnormalized_ATA_rate0.01 | -45.4908 | 1641 | 247 | 33.03% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / original_existing_rate0.005 | -3.6229 | 473 | 221 | 36.36% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / equal_coin_ATA_rate0.005 | -8.0981 | 361 | 182 | 35.73% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / unnormalized_existing_rate0.005 | -7.0986 | 430 | 203 | 36.51% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / original_existing_rate0.01 | -22.3840 | 1355 | 394 | 40.22% | 0 |
| genesis_devrate_sensitivity_20261013_v1 / unnormalized_existing_rate0.01 | -68.0712 | 2902 | 450 | 34.15% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_existing_ticket1_bank100 | 64.4534 | 2515 | 186 | 57.81% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_ATA_ticket1_bank100 | -11.7214 | 1831 | 182 | 51.01% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_existing_ticket5_bank100 | -94.9031 | 580 | 177 | 37.93% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_ATA_ticket5_bank100 | -70.6057 | 366 | 112 | 39.89% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_existing_ticket5_bank500 | -23.3575 | 2163 | 186 | 53.72% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_ATA_ticket5_bank500 | -94.6645 | 2013 | 182 | 52.41% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_existing_ticket10_bank1000 | -508.4253 | 1740 | 186 | 50.80% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_ATA_ticket10_bank1000 | -563.1570 | 1635 | 182 | 50.34% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_existing_ticket20_bank1000 | -861.0933 | 920 | 185 | 44.13% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_ATA_ticket20_bank1000 | -927.8713 | 885 | 177 | 42.94% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_existing_ticket30_bank1000 | -955.0490 | 608 | 176 | 42.11% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_ATA_ticket30_bank1000 | -931.7835 | 535 | 147 | 43.36% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_existing_ticket40_bank1000 | -948.5577 | 423 | 128 | 41.13% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_ATA_ticket40_bank1000 | -923.0969 | 416 | 127 | 40.87% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_existing_ticket50_bank1000 | -944.0219 | 340 | 115 | 39.71% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_ATA_ticket50_bank1000 | -923.8651 | 335 | 113 | 39.70% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_existing_ticket20_bank2000 | -1553.5644 | 1325 | 186 | 44.38% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_ATA_ticket20_bank2000 | -1613.7891 | 1276 | 182 | 44.04% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_existing_ticket30_bank3000 | -2247.7341 | 1270 | 186 | 42.44% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_ATA_ticket30_bank3000 | -2274.6101 | 1246 | 182 | 42.30% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_existing_ticket40_bank4000 | -3289.1437 | 1141 | 186 | 39.70% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_ATA_ticket40_bank4000 | -3383.8612 | 1106 | 182 | 39.15% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_existing_ticket50_bank5000 | -4220.5061 | 1074 | 186 | 38.08% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./equal_coin_ATA_ticket50_bank5000 | -4258.3257 | 1059 | 182 | 37.96% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_existing_ticket1_bank100 | 23.8140 | 2401 | 209 | 55.39% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_ATA_ticket1_bank100 | -48.9854 | 1646 | 203 | 47.02% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_existing_ticket5_bank100 | -94.7421 | 476 | 128 | 37.82% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_ATA_ticket5_bank100 | -71.1151 | 399 | 111 | 38.60% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_existing_ticket5_bank500 | 103.9899 | 2276 | 209 | 53.91% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_ATA_ticket5_bank500 | 75.4920 | 2216 | 203 | 53.52% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_existing_ticket10_bank1000 | 34.7402 | 2050 | 209 | 52.10% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_ATA_ticket10_bank1000 | 28.9168 | 2014 | 203 | 52.23% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_existing_ticket20_bank1000 | -223.8666 | 1437 | 209 | 47.81% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_ATA_ticket20_bank1000 | -243.7722 | 1403 | 203 | 47.90% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_existing_ticket30_bank1000 | -675.3184 | 1085 | 209 | 43.13% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_ATA_ticket30_bank1000 | -709.3100 | 1032 | 203 | 42.64% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_existing_ticket40_bank1000 | -964.4284 | 557 | 174 | 40.22% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_ATA_ticket40_bank1000 | -919.4213 | 493 | 145 | 39.76% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_existing_ticket50_bank1000 | -949.9946 | 364 | 114 | 37.36% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_ATA_ticket50_bank1000 | -923.4143 | 353 | 109 | 38.53% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_existing_ticket20_bank2000 | -485.0274 | 1699 | 209 | 46.56% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_ATA_ticket20_bank2000 | -502.1376 | 1674 | 203 | 46.59% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_existing_ticket30_bank3000 | -1201.0893 | 1508 | 209 | 42.77% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_ATA_ticket30_bank3000 | -1211.3194 | 1487 | 203 | 42.84% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_existing_ticket40_bank4000 | -1897.2987 | 1363 | 209 | 40.79% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_ATA_ticket40_bank4000 | -1910.1650 | 1343 | 203 | 40.88% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_existing_ticket50_bank5000 | -2245.3192 | 1277 | 209 | 41.11% | 0 |
| genesis_filtered_sizes_20261012_v1 / ./unnormalized_ATA_ticket50_bank5000 | -2266.9675 | 1258 | 203 | 41.18% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_existing_ticket30_bank3000 | -2247.7341 | 1270 | 186 | 42.44% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_ATA_ticket40_bank1000 | -919.4213 | 493 | 145 | 39.76% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_ATA_ticket40_bank4000 | -3383.8612 | 1106 | 182 | 39.15% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_ATA_ticket20_bank1000 | -927.8713 | 885 | 177 | 42.94% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_existing_ticket5_bank500 | 103.9899 | 2276 | 209 | 53.91% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_ATA_ticket20_bank1000 | -243.7722 | 1403 | 203 | 47.90% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_ATA_ticket40_bank4000 | -1910.1650 | 1343 | 203 | 40.88% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_existing_ticket30_bank3000 | -1201.0893 | 1508 | 209 | 42.77% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_ATA_ticket40_bank1000 | -923.0969 | 416 | 127 | 40.87% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_existing_ticket5_bank100 | -94.7421 | 476 | 128 | 37.82% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_existing_ticket20_bank2000 | -485.0274 | 1699 | 209 | 46.56% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_ATA_ticket50_bank1000 | -923.4143 | 353 | 109 | 38.53% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_existing_ticket10_bank1000 | -508.4253 | 1740 | 186 | 50.80% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_ATA_ticket30_bank1000 | -931.7835 | 535 | 147 | 43.36% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_ATA_ticket50_bank5000 | -2266.9675 | 1258 | 203 | 41.18% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_ATA_ticket5_bank100 | -70.6057 | 366 | 112 | 39.89% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_ATA_ticket50_bank5000 | -4258.3257 | 1059 | 182 | 37.96% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_ATA_ticket30_bank1000 | -709.3100 | 1032 | 203 | 42.64% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_existing_ticket10_bank1000 | 34.7402 | 2050 | 209 | 52.10% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_ATA_ticket5_bank500 | 75.4920 | 2216 | 203 | 53.52% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_ATA_ticket5_bank100 | -71.1151 | 399 | 111 | 38.60% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_ATA_ticket50_bank1000 | -923.8651 | 335 | 113 | 39.70% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_existing_ticket20_bank2000 | -1553.5644 | 1325 | 186 | 44.38% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_existing_ticket1_bank100 | 64.4534 | 2515 | 186 | 57.81% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_ATA_ticket5_bank500 | -94.6645 | 2013 | 182 | 52.41% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_ATA_ticket30_bank3000 | -2274.6101 | 1246 | 182 | 42.30% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_existing_ticket40_bank1000 | -964.4284 | 557 | 174 | 40.22% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_existing_ticket20_bank1000 | -861.0933 | 920 | 185 | 44.13% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_existing_ticket40_bank4000 | -3289.1437 | 1141 | 186 | 39.70% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_existing_ticket20_bank1000 | -223.8666 | 1437 | 209 | 47.81% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_ATA_ticket1_bank100 | -11.7214 | 1831 | 182 | 51.01% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_existing_ticket5_bank500 | -23.3575 | 2163 | 186 | 53.72% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_existing_ticket40_bank4000 | -1897.2987 | 1363 | 209 | 40.79% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_existing_ticket5_bank100 | -94.9031 | 580 | 177 | 37.93% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_ATA_ticket30_bank3000 | -1211.3194 | 1487 | 203 | 42.84% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_ATA_ticket1_bank100 | -48.9854 | 1646 | 203 | 47.02% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_existing_ticket40_bank1000 | -948.5577 | 423 | 128 | 41.13% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_ATA_ticket20_bank2000 | -502.1376 | 1674 | 203 | 46.59% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_existing_ticket50_bank1000 | -949.9946 | 364 | 114 | 37.36% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_existing_ticket30_bank1000 | -955.0490 | 608 | 176 | 42.11% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_ATA_ticket10_bank1000 | -563.1570 | 1635 | 182 | 50.34% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_existing_ticket50_bank5000 | -2245.3192 | 1277 | 209 | 41.11% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_existing_ticket30_bank1000 | -675.3184 | 1085 | 209 | 43.13% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_existing_ticket50_bank5000 | -4220.5061 | 1074 | 186 | 38.08% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_ATA_ticket10_bank1000 | 28.9168 | 2014 | 203 | 52.23% | 0 |
| genesis_filtered_sizes_20261012_v1 / unnormalized_existing_ticket1_bank100 | 23.8140 | 2401 | 209 | 55.39% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_existing_ticket50_bank1000 | -944.0219 | 340 | 115 | 39.71% | 0 |
| genesis_filtered_sizes_20261012_v1 / equal_coin_ATA_ticket20_bank2000 | -1613.7891 | 1276 | 182 | 44.04% | 0 |
| genesis_liquidity_risk_policy_20261012_v1 / ./equal_coin_existing | -83.5149 | 362 | 182 | 35.36% | 0 |
| genesis_liquidity_risk_policy_20261012_v1 / ./equal_coin_ATA | -83.5149 | 362 | 182 | 35.36% | 0 |
| genesis_liquidity_risk_policy_20261012_v1 / ./unnormalized_existing | -72.5385 | 430 | 203 | 36.51% | 0 |
| genesis_liquidity_risk_policy_20261012_v1 / ./unnormalized_ATA | -72.5385 | 430 | 203 | 36.51% | 0 |
| genesis_liquidity_risk_policy_20261012_v1 / unnormalized_ATA | -72.5385 | 430 | 203 | 36.51% | 0 |
| genesis_liquidity_risk_policy_20261012_v1 / unnormalized_existing | -72.5385 | 430 | 203 | 36.51% | 0 |
| genesis_liquidity_risk_policy_20261012_v1 / equal_coin_existing | -83.5149 | 362 | 182 | 35.36% | 0 |
| genesis_liquidity_risk_policy_20261012_v1 / equal_coin_ATA | -83.5149 | 362 | 182 | 35.36% | 0 |
| genesis_matched_devrate_20261012_v1 / ./original_existing | -53.0580 | 463 | 221 | 36.50% | 0 |
| genesis_matched_devrate_20261012_v1 / ./original_ATA | -53.0580 | 463 | 221 | 36.50% | 0 |
| genesis_matched_devrate_20261012_v1 / ./equal_coin_existing | -83.5149 | 362 | 182 | 35.36% | 0 |
| genesis_matched_devrate_20261012_v1 / ./equal_coin_ATA | -83.5149 | 362 | 182 | 35.36% | 0 |
| genesis_matched_devrate_20261012_v1 / ./unnormalized_existing | -72.5385 | 430 | 203 | 36.51% | 0 |
| genesis_matched_devrate_20261012_v1 / ./unnormalized_ATA | -72.5385 | 430 | 203 | 36.51% | 0 |
| genesis_matched_devrate_20261012_v1 / unnormalized_ATA | -72.5385 | 430 | 203 | 36.51% | 0 |
| genesis_matched_devrate_20261012_v1 / original_ATA | -53.0580 | 463 | 221 | 36.50% | 0 |
| genesis_matched_devrate_20261012_v1 / unnormalized_existing | -72.5385 | 430 | 203 | 36.51% | 0 |
| genesis_matched_devrate_20261012_v1 / original_existing | -53.0580 | 463 | 221 | 36.50% | 0 |
| genesis_matched_devrate_20261012_v1 / equal_coin_existing | -83.5149 | 362 | 182 | 35.36% | 0 |
| genesis_matched_devrate_20261012_v1 / equal_coin_ATA | -83.5149 | 362 | 182 | 35.36% | 0 |
| genesis_matched_devrate_ticket1_20261012_v1 / ./original_existing | -3.6229 | 473 | 221 | 36.36% | 0 |
| genesis_matched_devrate_ticket1_20261012_v1 / ./original_ATA | -3.6229 | 473 | 221 | 36.36% | 0 |
| genesis_matched_devrate_ticket1_20261012_v1 / ./equal_coin_existing | -8.0981 | 361 | 182 | 35.73% | 0 |
| genesis_matched_devrate_ticket1_20261012_v1 / ./equal_coin_ATA | -8.0981 | 361 | 182 | 35.73% | 0 |
| genesis_matched_devrate_ticket1_20261012_v1 / ./unnormalized_existing | -7.0986 | 430 | 203 | 36.51% | 0 |
| genesis_matched_devrate_ticket1_20261012_v1 / ./unnormalized_ATA | -7.0986 | 430 | 203 | 36.51% | 0 |
| genesis_matched_devrate_ticket1_20261012_v1 / unnormalized_ATA | -7.0986 | 430 | 203 | 36.51% | 0 |
| genesis_matched_devrate_ticket1_20261012_v1 / original_ATA | -3.6229 | 473 | 221 | 36.36% | 0 |
| genesis_matched_devrate_ticket1_20261012_v1 / unnormalized_existing | -7.0986 | 430 | 203 | 36.51% | 0 |
| genesis_matched_devrate_ticket1_20261012_v1 / original_existing | -3.6229 | 473 | 221 | 36.36% | 0 |
| genesis_matched_devrate_ticket1_20261012_v1 / equal_coin_existing | -8.0981 | 361 | 182 | 35.73% | 0 |
| genesis_matched_devrate_ticket1_20261012_v1 / equal_coin_ATA | -8.0981 | 361 | 182 | 35.73% | 0 |
| genesis_overlap_policy_20261012_v1 / ./equal_coin_existing_repeated | -508.4253 | 1740 | 186 | 50.80% | 0 |
| genesis_overlap_policy_20261012_v1 / ./equal_coin_existing_one_open | -88.2830 | 291 | 182 | 31.96% | 0 |
| genesis_overlap_policy_20261012_v1 / ./equal_coin_ATA_repeated | -563.1570 | 1635 | 182 | 50.34% | 0 |
| genesis_overlap_policy_20261012_v1 / ./equal_coin_ATA_one_open | -88.2830 | 291 | 182 | 31.96% | 0 |
| genesis_overlap_policy_20261012_v1 / ./unnormalized_existing_repeated | 34.7402 | 2050 | 209 | 52.10% | 0 |
| genesis_overlap_policy_20261012_v1 / ./unnormalized_existing_one_open | -71.9540 | 348 | 203 | 34.20% | 0 |
| genesis_overlap_policy_20261012_v1 / ./unnormalized_ATA_repeated | 28.9168 | 2014 | 203 | 52.23% | 0 |
| genesis_overlap_policy_20261012_v1 / ./unnormalized_ATA_one_open | -71.9540 | 348 | 203 | 34.20% | 0 |
| genesis_overlap_policy_20261012_v1 / equal_coin_existing_one_open | -88.2830 | 291 | 182 | 31.96% | 0 |
| genesis_overlap_policy_20261012_v1 / equal_coin_ATA_one_open | -88.2830 | 291 | 182 | 31.96% | 0 |
| genesis_overlap_policy_20261012_v1 / unnormalized_ATA_one_open | -71.9540 | 348 | 203 | 34.20% | 0 |
| genesis_overlap_policy_20261012_v1 / unnormalized_ATA_repeated | 28.9168 | 2014 | 203 | 52.23% | 0 |
| genesis_overlap_policy_20261012_v1 / equal_coin_ATA_repeated | -563.1570 | 1635 | 182 | 50.34% | 0 |
| genesis_overlap_policy_20261012_v1 / equal_coin_existing_repeated | -508.4253 | 1740 | 186 | 50.80% | 0 |
| genesis_overlap_policy_20261012_v1 / unnormalized_existing_repeated | 34.7402 | 2050 | 209 | 52.10% | 0 |
| genesis_overlap_policy_20261012_v1 / unnormalized_existing_one_open | -71.9540 | 348 | 203 | 34.20% | 0 |
| genesis_size5_20261010_v1 / smoke_20/original_standard_ata | 74.5348 | — | — | 45.02% | 8 |
| genesis_size5_20261010_v1 / smoke_20/original_existing_accounts | 79.4474 | — | — | 45.37% | 9 |
| genesis_size5_20261010_v1 / smoke_20/equal_coin_standard_ata | 3.5720 | — | — | 32.14% | 0 |
| genesis_size5_20261010_v1 / smoke_20/equal_coin_existing_accounts | 4.2196 | — | — | 41.38% | 0 |
| genesis_size5_20261010_v1 / smoke_20/unnormalized_standard_ata | 5.9215 | — | — | 36.36% | 0 |
| genesis_size5_20261010_v1 / smoke_20/unnormalized_existing_accounts | 4.0734 | — | — | 38.24% | 0 |
| genesis_size5_20261010_v1 / replay/original_standard_ata | 63.4235 | — | — | 40.34% | 20 |
| genesis_size5_20261010_v1 / replay/original_existing_accounts | 16.2408 | — | — | 39.29% | 20 |
| genesis_size5_20261010_v1 / replay/equal_coin_standard_ata | -44.6940 | — | — | 33.61% | 8 |
| genesis_size5_20261010_v1 / replay/equal_coin_existing_accounts | -45.9610 | — | — | 33.05% | 10 |
| genesis_size5_20261010_v1 / replay/unnormalized_standard_ata | -51.6332 | — | — | 33.54% | 7 |
| genesis_size5_20261010_v1 / replay/unnormalized_existing_accounts | -57.0200 | — | — | 32.48% | 8 |
| genesis_size5_bank500_20261010_v1 / smoke_20/original_standard_ata | 5.1750 | — | — | 43.51% | 8 |
| genesis_size5_bank500_20261010_v1 / smoke_20/original_existing_accounts | 10.0877 | — | — | 43.82% | 9 |
| genesis_size5_bank500_20261010_v1 / smoke_20/equal_coin_standard_ata | 3.5720 | — | — | 32.14% | 0 |
| genesis_size5_bank500_20261010_v1 / smoke_20/equal_coin_existing_accounts | 4.2196 | — | — | 41.38% | 0 |
| genesis_size5_bank500_20261010_v1 / smoke_20/unnormalized_standard_ata | 5.9215 | — | — | 36.36% | 0 |
| genesis_size5_bank500_20261010_v1 / smoke_20/unnormalized_existing_accounts | 4.0734 | — | — | 38.24% | 0 |
| genesis_size5_bank500_20261010_v1 / replay/original_standard_ata | -194.0578 | — | — | 36.56% | 57 |
| genesis_size5_bank500_20261010_v1 / replay/original_existing_accounts | -210.1389 | — | — | 36.58% | 57 |
| genesis_size5_bank500_20261010_v1 / replay/equal_coin_standard_ata | 324.8672 | — | — | 45.69% | 100 |
| genesis_size5_bank500_20261010_v1 / replay/equal_coin_existing_accounts | 323.7382 | — | — | 47.17% | 100 |
| genesis_size5_bank500_20261010_v1 / replay/unnormalized_standard_ata | 73.2319 | — | — | 43.89% | 93 |
| genesis_size5_bank500_20261010_v1 / replay/unnormalized_existing_accounts | 165.3830 | — | — | 44.75% | 100 |
| genesis_snapshot_compare_20261010_v1 / ticket5_bank500/smoke_20/original_standard_ata | -494.3397 | — | — | 23.28% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket5_bank500/smoke_20/original_existing_accounts | -496.5665 | — | — | 23.21% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket5_bank500/smoke_20/equal_coin_standard_ata | -41.9069 | — | — | 13.79% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket5_bank500/smoke_20/equal_coin_existing_accounts | -45.1923 | — | — | 13.33% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket5_bank500/smoke_20/unnormalized_standard_ata | -54.1706 | — | — | 11.43% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket5_bank500/smoke_20/unnormalized_existing_accounts | -57.4560 | — | — | 11.11% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket5_bank500/replay/original_standard_ata | -494.1606 | — | — | 19.89% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket5_bank500/replay/original_existing_accounts | -496.8423 | — | — | 20.16% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket5_bank500/replay/equal_coin_standard_ata | -484.4354 | — | — | 15.53% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket5_bank500/replay/equal_coin_existing_accounts | -498.3079 | — | — | 15.64% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket5_bank500/replay/unnormalized_standard_ata | -485.8329 | — | — | 10.68% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket5_bank500/replay/unnormalized_existing_accounts | -496.7458 | — | — | 10.50% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket1_bank100/smoke_20/original_standard_ata | -32.5546 | — | — | 41.97% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket1_bank100/smoke_20/original_existing_accounts | -33.7670 | — | — | 41.73% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket1_bank100/smoke_20/equal_coin_standard_ata | -0.7124 | — | — | 27.59% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket1_bank100/smoke_20/equal_coin_existing_accounts | -1.1939 | — | — | 26.67% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket1_bank100/smoke_20/unnormalized_standard_ata | -0.6123 | — | — | 31.43% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket1_bank100/smoke_20/unnormalized_existing_accounts | -1.0938 | — | — | 30.56% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket1_bank100/replay/original_standard_ata | -89.8887 | — | — | 32.64% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket1_bank100/replay/original_existing_accounts | -99.1895 | — | — | 32.68% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket1_bank100/replay/equal_coin_standard_ata | -54.6223 | — | — | 38.91% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket1_bank100/replay/equal_coin_existing_accounts | -97.5239 | — | — | 40.07% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket1_bank100/replay/unnormalized_standard_ata | -72.9232 | — | — | 31.14% | 0 |
| genesis_snapshot_compare_20261010_v1 / ticket1_bank100/replay/unnormalized_existing_accounts | -98.0701 | — | — | 37.47% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket5_bank500/smoke_20/original_standard_ata | -60.4668 | — | — | 46.40% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket5_bank500/smoke_20/original_existing_accounts | -59.4661 | — | — | 46.64% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket5_bank500/smoke_20/equal_coin_standard_ata | -1.0700 | — | — | 33.33% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket5_bank500/smoke_20/equal_coin_existing_accounts | -1.0700 | — | — | 33.33% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket5_bank500/smoke_20/unnormalized_standard_ata | -1.0886 | — | — | 0.00% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket5_bank500/smoke_20/unnormalized_existing_accounts | -1.0886 | — | — | 0.00% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket5_bank500/replay/original_standard_ata | -448.2082 | — | — | 37.00% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket5_bank500/replay/original_existing_accounts | -487.5202 | — | — | 36.87% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket5_bank500/replay/equal_coin_standard_ata | 380.3011 | — | — | 57.85% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket5_bank500/replay/equal_coin_existing_accounts | 433.9331 | — | — | 58.30% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket5_bank500/replay/unnormalized_standard_ata | 158.5016 | — | — | 55.49% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket5_bank500/replay/unnormalized_existing_accounts | 198.9161 | — | — | 55.83% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket1_bank100/smoke_20/original_standard_ata | -12.2906 | — | — | 46.40% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket1_bank100/smoke_20/original_existing_accounts | -12.0912 | — | — | 46.64% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket1_bank100/smoke_20/equal_coin_standard_ata | -0.2157 | — | — | 33.33% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket1_bank100/smoke_20/equal_coin_existing_accounts | -0.2157 | — | — | 33.33% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket1_bank100/smoke_20/unnormalized_standard_ata | -0.2186 | — | — | 0.00% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket1_bank100/smoke_20/unnormalized_existing_accounts | -0.2186 | — | — | 0.00% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket1_bank100/replay/original_standard_ata | -77.1933 | — | — | 36.03% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket1_bank100/replay/original_existing_accounts | -97.6278 | — | — | 37.13% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket1_bank100/replay/equal_coin_standard_ata | 0.8741 | — | — | 51.78% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket1_bank100/replay/equal_coin_existing_accounts | 76.5210 | — | — | 58.12% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket1_bank100/replay/unnormalized_standard_ata | -30.3421 | — | — | 49.55% | 0 |
| genesis_snapshot_liquidity1000_20261010_v1 / ticket1_bank100/replay/unnormalized_existing_accounts | 34.4574 | — | — | 55.75% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket50_bank1000/smoke_20/original_standard_ata | -722.1721 | — | — | 34.18% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket50_bank1000/smoke_20/original_existing_accounts | -712.8859 | — | — | 34.59% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket50_bank1000/smoke_20/equal_coin_standard_ata | -12.5001 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket50_bank1000/smoke_20/equal_coin_existing_accounts | -12.5001 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket50_bank1000/smoke_20/unnormalized_standard_ata | -12.2347 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket50_bank1000/smoke_20/unnormalized_existing_accounts | -12.2347 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket50_bank1000/replay/original_standard_ata | -970.5450 | — | — | 35.75% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket50_bank1000/replay/original_existing_accounts | -981.6260 | — | — | 35.89% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket50_bank1000/replay/equal_coin_standard_ata | -917.5541 | — | — | 39.36% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket50_bank1000/replay/equal_coin_existing_accounts | -946.1577 | — | — | 39.76% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket50_bank1000/replay/unnormalized_standard_ata | -916.9646 | — | — | 37.23% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket50_bank1000/replay/unnormalized_existing_accounts | -945.0170 | — | — | 37.21% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket30_bank1000/smoke_20/original_standard_ata | -447.0396 | — | — | 40.20% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket30_bank1000/smoke_20/original_existing_accounts | -441.2036 | — | — | 40.49% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket30_bank1000/smoke_20/equal_coin_standard_ata | -7.0129 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket30_bank1000/smoke_20/equal_coin_existing_accounts | -7.0129 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket30_bank1000/smoke_20/unnormalized_standard_ata | -6.9775 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket30_bank1000/smoke_20/unnormalized_existing_accounts | -6.9775 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket30_bank1000/replay/original_standard_ata | -982.1297 | — | — | 31.80% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket30_bank1000/replay/original_existing_accounts | -982.3475 | — | — | 31.94% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket30_bank1000/replay/equal_coin_standard_ata | -576.2811 | — | — | 42.34% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket30_bank1000/replay/equal_coin_existing_accounts | -247.4125 | — | — | 44.58% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket30_bank1000/replay/unnormalized_standard_ata | -924.6792 | — | — | 41.99% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket30_bank1000/replay/unnormalized_existing_accounts | -960.1434 | — | — | 40.61% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket40_bank1000/smoke_20/original_standard_ata | -590.3706 | — | — | 36.26% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket40_bank1000/smoke_20/original_existing_accounts | -582.6834 | — | — | 36.61% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket40_bank1000/smoke_20/equal_coin_standard_ata | -9.6763 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket40_bank1000/smoke_20/equal_coin_existing_accounts | -9.6763 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket40_bank1000/smoke_20/unnormalized_standard_ata | -9.5465 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket40_bank1000/smoke_20/unnormalized_existing_accounts | -9.5465 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket40_bank1000/replay/original_standard_ata | -963.3576 | — | — | 33.55% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket40_bank1000/replay/original_existing_accounts | -974.5622 | — | — | 33.62% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket40_bank1000/replay/equal_coin_standard_ata | -910.8798 | — | — | 40.17% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket40_bank1000/replay/equal_coin_existing_accounts | -723.5256 | — | — | 41.29% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket40_bank1000/replay/unnormalized_standard_ata | -925.8538 | — | — | 38.37% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket40_bank1000/replay/unnormalized_existing_accounts | -952.7315 | — | — | 38.08% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket20_bank1000/smoke_20/original_standard_ata | -306.9802 | — | — | 44.14% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket20_bank1000/smoke_20/original_existing_accounts | -303.0427 | — | — | 44.39% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket20_bank1000/smoke_20/equal_coin_standard_ata | -4.5120 | — | — | 33.33% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket20_bank1000/smoke_20/equal_coin_existing_accounts | -4.5120 | — | — | 33.33% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket20_bank1000/smoke_20/unnormalized_standard_ata | -4.5295 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket20_bank1000/smoke_20/unnormalized_existing_accounts | -4.5295 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket20_bank1000/replay/original_standard_ata | -971.4717 | — | — | 35.07% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket20_bank1000/replay/original_existing_accounts | -982.3997 | — | — | 35.06% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket20_bank1000/replay/equal_coin_standard_ata | 58.4660 | — | — | 48.05% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket20_bank1000/replay/equal_coin_existing_accounts | 360.3713 | — | — | 49.82% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket20_bank1000/replay/unnormalized_standard_ata | -385.0561 | — | — | 47.88% | 0 |
| genesis_snapshot_sizes20_50_bank1000_20261010_v1 / ticket20_bank1000/replay/unnormalized_existing_accounts | -102.5524 | — | — | 49.82% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket50_bank5000/smoke_20/equal_coin_standard_ata | -12.5001 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket50_bank5000/smoke_20/equal_coin_existing_accounts | -12.5001 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket50_bank5000/smoke_20/unnormalized_standard_ata | -12.2347 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket50_bank5000/smoke_20/unnormalized_existing_accounts | -12.2347 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket50_bank5000/replay/equal_coin_standard_ata | 2405.1653 | — | — | 56.36% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket50_bank5000/replay/equal_coin_existing_accounts | 2910.8557 | — | — | 57.05% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket50_bank5000/replay/unnormalized_standard_ata | -15.6331 | — | — | 53.14% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket50_bank5000/replay/unnormalized_existing_accounts | 92.6446 | — | — | 53.16% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket40_bank4000/smoke_20/equal_coin_standard_ata | -9.6763 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket40_bank4000/smoke_20/equal_coin_existing_accounts | -9.6763 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket40_bank4000/smoke_20/unnormalized_standard_ata | -9.5465 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket40_bank4000/smoke_20/unnormalized_existing_accounts | -9.5465 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket40_bank4000/replay/equal_coin_standard_ata | 2246.9302 | — | — | 56.81% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket40_bank4000/replay/equal_coin_existing_accounts | 2543.1226 | — | — | 57.22% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket40_bank4000/replay/unnormalized_standard_ata | 326.6521 | — | — | 53.97% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket40_bank4000/replay/unnormalized_existing_accounts | 430.2783 | — | — | 54.01% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket20_bank2000/smoke_20/equal_coin_standard_ata | -4.5120 | — | — | 33.33% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket20_bank2000/smoke_20/equal_coin_existing_accounts | -4.5120 | — | — | 33.33% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket20_bank2000/smoke_20/unnormalized_standard_ata | -4.5295 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket20_bank2000/smoke_20/unnormalized_existing_accounts | -4.5295 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket20_bank2000/replay/equal_coin_standard_ata | 1374.1125 | — | — | 57.33% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket20_bank2000/replay/equal_coin_existing_accounts | 1518.1463 | — | — | 57.66% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket20_bank2000/replay/unnormalized_standard_ata | 515.4692 | — | — | 55.11% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket20_bank2000/replay/unnormalized_existing_accounts | 592.8729 | — | — | 55.22% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket30_bank3000/smoke_20/equal_coin_standard_ata | -7.0129 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket30_bank3000/smoke_20/equal_coin_existing_accounts | -7.0129 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket30_bank3000/smoke_20/unnormalized_standard_ata | -6.9775 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket30_bank3000/smoke_20/unnormalized_existing_accounts | -6.9775 | — | — | 0.00% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket30_bank3000/replay/equal_coin_standard_ata | 1937.2703 | — | — | 57.18% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket30_bank3000/replay/equal_coin_existing_accounts | 2158.3790 | — | — | 57.56% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket30_bank3000/replay/unnormalized_standard_ata | 627.0091 | — | — | 54.86% | 0 |
| genesis_snapshot_sizes20_50_scaledbank_20261010_v1 / ticket30_bank3000/replay/unnormalized_existing_accounts | 680.8327 | — | — | 54.79% | 0 |
| genesis_snapshot_ticket10_bank1000_20261010_v1 / ticket10_bank1000/smoke_20/original_standard_ata | -123.3373 | — | — | 46.40% | 0 |
| genesis_snapshot_ticket10_bank1000_20261010_v1 / ticket10_bank1000/smoke_20/original_existing_accounts | -121.3457 | — | — | 46.64% | 0 |
| genesis_snapshot_ticket10_bank1000_20261010_v1 / ticket10_bank1000/smoke_20/equal_coin_standard_ata | -2.1757 | — | — | 33.33% | 0 |
| genesis_snapshot_ticket10_bank1000_20261010_v1 / ticket10_bank1000/smoke_20/equal_coin_existing_accounts | -2.1757 | — | — | 33.33% | 0 |
| genesis_snapshot_ticket10_bank1000_20261010_v1 / ticket10_bank1000/smoke_20/unnormalized_standard_ata | -2.2045 | — | — | 0.00% | 0 |
| genesis_snapshot_ticket10_bank1000_20261010_v1 / ticket10_bank1000/smoke_20/unnormalized_existing_accounts | -2.2045 | — | — | 0.00% | 0 |
| genesis_snapshot_ticket10_bank1000_20261010_v1 / ticket10_bank1000/replay/original_standard_ata | -936.6799 | — | — | 36.96% | 0 |
| genesis_snapshot_ticket10_bank1000_20261010_v1 / ticket10_bank1000/replay/original_existing_accounts | -975.7984 | — | — | 36.95% | 0 |
| genesis_snapshot_ticket10_bank1000_20261010_v1 / ticket10_bank1000/replay/equal_coin_standard_ata | 758.9613 | — | — | 57.87% | 0 |
| genesis_snapshot_ticket10_bank1000_20261010_v1 / ticket10_bank1000/replay/equal_coin_existing_accounts | 836.8056 | — | — | 58.20% | 0 |
| genesis_snapshot_ticket10_bank1000_20261010_v1 / ticket10_bank1000/replay/unnormalized_standard_ata | 331.8442 | — | — | 55.72% | 0 |
| genesis_snapshot_ticket10_bank1000_20261010_v1 / ticket10_bank1000/replay/unnormalized_existing_accounts | 372.2224 | — | — | 55.77% | 0 |
| genesis_top2_20261010_v1 / smoke_20/original_standard_ata | 35.3475 | — | — | 48.21% | 11 |
| genesis_top2_20261010_v1 / smoke_20/original_existing_accounts | 36.6736 | — | — | 48.31% | 12 |
| genesis_top2_20261010_v1 / smoke_20/equal_coin_standard_ata | 14.6204 | — | — | 48.51% | 0 |
| genesis_top2_20261010_v1 / smoke_20/equal_coin_existing_accounts | 13.7404 | — | — | 48.06% | 0 |
| genesis_top2_20261010_v1 / smoke_20/unnormalized_standard_ata | 12.2689 | — | — | 40.69% | 0 |
| genesis_top2_20261010_v1 / smoke_20/unnormalized_existing_accounts | 11.8953 | — | — | 40.62% | 0 |
| genesis_top2_20261010_v1 / replay/original_standard_ata | 296.5327 | — | — | 42.12% | 100 |
| genesis_top2_20261010_v1 / replay/original_existing_accounts | 320.6539 | — | — | 43.14% | 100 |
| genesis_top2_20261010_v1 / replay/equal_coin_standard_ata | -10.9529 | — | — | 33.16% | 32 |
| genesis_top2_20261010_v1 / replay/equal_coin_existing_accounts | -64.2951 | — | — | 31.87% | 34 |
| genesis_top2_20261010_v1 / replay/unnormalized_standard_ata | -74.0315 | — | — | 31.66% | 7 |
| genesis_top2_20261010_v1 / replay/unnormalized_existing_accounts | -70.7788 | — | — | 33.00% | 28 |
| genesis_zeta1_zeta3_risk_compare_20261012_v1 / ./original_existing | -971.1726 | 3783 | 301 | 36.11% | 0 |
| genesis_zeta1_zeta3_risk_compare_20261012_v1 / ./original_ATA | -910.0091 | 3627 | 289 | 36.28% | 0 |
| genesis_zeta1_zeta3_risk_compare_20261012_v1 / ./equal_coin_existing | -83.5149 | 362 | 182 | 35.36% | 0 |
| genesis_zeta1_zeta3_risk_compare_20261012_v1 / ./equal_coin_ATA | -83.5149 | 362 | 182 | 35.36% | 0 |
| genesis_zeta1_zeta3_risk_compare_20261012_v1 / ./unnormalized_existing | -72.5385 | 430 | 203 | 36.51% | 0 |
| genesis_zeta1_zeta3_risk_compare_20261012_v1 / ./unnormalized_ATA | -72.5385 | 430 | 203 | 36.51% | 0 |
| genesis_zeta1_zeta3_risk_compare_20261012_v1 / unnormalized_ATA | -72.5385 | 430 | 203 | 36.51% | 0 |
| genesis_zeta1_zeta3_risk_compare_20261012_v1 / original_ATA | -910.0091 | 3627 | 289 | 36.28% | 0 |
| genesis_zeta1_zeta3_risk_compare_20261012_v1 / unnormalized_existing | -72.5385 | 430 | 203 | 36.51% | 0 |
| genesis_zeta1_zeta3_risk_compare_20261012_v1 / original_existing | -971.1726 | 3783 | 301 | 36.11% | 0 |
| genesis_zeta1_zeta3_risk_compare_20261012_v1 / equal_coin_existing | -83.5149 | 362 | 182 | 35.36% | 0 |
| genesis_zeta1_zeta3_risk_compare_20261012_v1 / equal_coin_ATA | -83.5149 | 362 | 182 | 35.36% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/smoke_20/equal_coin_standard_ata | 4.3780 | — | — | 37.93% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/smoke_20/equal_coin_existing_accounts | 3.8993 | — | — | 36.67% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/smoke_20/unnormalized_standard_ata | 6.2372 | — | — | 40.00% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/smoke_20/unnormalized_existing_accounts | 5.7578 | — | — | 38.89% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/diagnostics/smoke_20/equal_coin_standard_ata | 4.3780 | — | — | 37.93% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/diagnostics/smoke_20/equal_coin_existing_accounts | 3.8993 | — | — | 36.67% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/diagnostics/smoke_20/unnormalized_standard_ata | 6.2372 | — | — | 40.00% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/diagnostics/smoke_20/unnormalized_existing_accounts | 5.7578 | — | — | 38.89% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/diagnostics/replay/equal_coin_standard_ata | 244.7385 | — | — | 52.23% | 41 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/diagnostics/replay/equal_coin_existing_accounts | 267.8250 | — | — | 52.62% | 42 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/diagnostics/replay/unnormalized_standard_ata | 231.3713 | — | — | 49.66% | 58 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/diagnostics/replay/unnormalized_existing_accounts | 253.4395 | — | — | 50.14% | 60 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/replay/equal_coin_standard_ata | 244.7385 | — | — | 52.23% | 41 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/replay/equal_coin_existing_accounts | 267.8250 | — | — | 52.62% | 42 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/replay/unnormalized_standard_ata | 231.3713 | — | — | 49.66% | 58 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.005/replay/unnormalized_existing_accounts | 253.4395 | — | — | 50.14% | 60 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/smoke_20/equal_coin_standard_ata | 10.8905 | — | — | 44.97% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/smoke_20/equal_coin_existing_accounts | 10.2933 | — | — | 44.27% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/smoke_20/unnormalized_standard_ata | 11.6663 | — | — | 42.86% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/smoke_20/unnormalized_existing_accounts | 11.0575 | — | — | 41.49% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/diagnostics/smoke_20/equal_coin_standard_ata | 10.8905 | — | — | 44.97% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/diagnostics/smoke_20/equal_coin_existing_accounts | 10.2933 | — | — | 44.27% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/diagnostics/smoke_20/unnormalized_standard_ata | 11.6663 | — | — | 42.86% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/diagnostics/smoke_20/unnormalized_existing_accounts | 11.0575 | — | — | 41.49% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/diagnostics/replay/equal_coin_standard_ata | 30.4428 | — | — | 35.27% | 33 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/diagnostics/replay/equal_coin_existing_accounts | 183.1174 | — | — | 37.43% | 82 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/diagnostics/replay/unnormalized_standard_ata | 26.2798 | — | — | 34.79% | 28 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/diagnostics/replay/unnormalized_existing_accounts | 189.5695 | — | — | 37.70% | 97 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/replay/equal_coin_standard_ata | 30.4428 | — | — | 35.27% | 33 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/replay/equal_coin_existing_accounts | 183.1174 | — | — | 37.43% | 82 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/replay/unnormalized_standard_ata | 26.2798 | — | — | 34.79% | 28 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.01/replay/unnormalized_existing_accounts | 189.5695 | — | — | 37.70% | 97 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/smoke_20/equal_coin_standard_ata | -1.0717 | — | — | 25.00% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/smoke_20/equal_coin_existing_accounts | -1.0717 | — | — | 25.00% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/smoke_20/unnormalized_standard_ata | 2.0319 | — | — | 31.25% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/smoke_20/unnormalized_existing_accounts | 1.7602 | — | — | 29.41% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/diagnostics/smoke_20/equal_coin_standard_ata | -1.0717 | — | — | 25.00% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/diagnostics/smoke_20/equal_coin_existing_accounts | -1.0717 | — | — | 25.00% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/diagnostics/smoke_20/unnormalized_standard_ata | 2.0319 | — | — | 31.25% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/diagnostics/smoke_20/unnormalized_existing_accounts | 1.7602 | — | — | 29.41% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/diagnostics/replay/equal_coin_standard_ata | 89.5683 | — | — | 61.97% | 16 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/diagnostics/replay/equal_coin_existing_accounts | 96.8470 | — | — | 62.11% | 16 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/diagnostics/replay/unnormalized_standard_ata | 177.4271 | — | — | 53.07% | 25 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/diagnostics/replay/unnormalized_existing_accounts | 182.5301 | — | — | 53.46% | 25 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/replay/equal_coin_standard_ata | 89.5683 | — | — | 61.97% | 16 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/replay/equal_coin_existing_accounts | 96.8470 | — | — | 62.11% | 16 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/replay/unnormalized_standard_ata | 177.4271 | — | — | 53.07% | 25 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.001/replay/unnormalized_existing_accounts | 182.5301 | — | — | 53.46% | 25 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/smoke_20/equal_coin_standard_ata | 0.5743 | — | — | 36.64% | 1 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/smoke_20/equal_coin_existing_accounts | 1.4513 | — | — | 36.88% | 1 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/smoke_20/unnormalized_standard_ata | -1.1431 | — | — | 37.81% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/smoke_20/unnormalized_existing_accounts | -1.2162 | — | — | 37.82% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/diagnostics/smoke_20/equal_coin_standard_ata | 0.5743 | — | — | 36.64% | 1 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/diagnostics/smoke_20/equal_coin_existing_accounts | 1.4513 | — | — | 36.88% | 1 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/diagnostics/smoke_20/unnormalized_standard_ata | -1.1431 | — | — | 37.81% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/diagnostics/smoke_20/unnormalized_existing_accounts | -1.2162 | — | — | 37.82% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/diagnostics/replay/equal_coin_standard_ata | -91.4869 | — | — | 23.66% | 1 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/diagnostics/replay/equal_coin_existing_accounts | -98.2010 | — | — | 23.33% | 1 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/diagnostics/replay/unnormalized_standard_ata | -92.3674 | — | — | 29.88% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/diagnostics/replay/unnormalized_existing_accounts | -99.0246 | — | — | 29.98% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/replay/equal_coin_standard_ata | -91.4869 | — | — | 23.66% | 1 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/replay/equal_coin_existing_accounts | -98.2010 | — | — | 23.33% | 1 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/replay/unnormalized_standard_ata | -92.3674 | — | — | 29.88% | 0 |
| genesis_zeta3_cutoff_sweep_20261010_v1 / top_0.05/replay/unnormalized_existing_accounts | -99.0246 | — | — | 29.98% | 0 |
| genesis_zeta_1_baseline_audit_20261010_v1 / replay/original_standard_ata | -90.7323 | — | — | 32.67% | 3 |
| genesis_zeta_1_baseline_audit_20261010_v1 / replay/original_existing_accounts | -95.0584 | — | — | 32.59% | 4 |
| genesis_zeta_2_barrier_20261007_v1 / smoke_20/zeta_2_1_standard_ata | -12.7759 | — | — | 37.72% | 2 |
| genesis_zeta_2_barrier_20261007_v1 / smoke_20/zeta_2_1_existing_accounts | -12.8524 | — | — | 37.69% | 2 |
| genesis_zeta_2_barrier_20261007_v1 / smoke_20/zeta_2_2_standard_ata | 28.5102 | — | — | 30.69% | 3 |
| genesis_zeta_2_barrier_20261007_v1 / smoke_20/zeta_2_2_existing_accounts | 25.9146 | — | — | 30.63% | 3 |
| genesis_zeta_2_barrier_20261007_v1 / replay/zeta_2_1_standard_ata | -78.7949 | — | — | 37.51% | 11 |
| genesis_zeta_2_barrier_20261007_v1 / replay/zeta_2_1_existing_accounts | -83.0689 | — | — | 37.75% | 16 |
| genesis_zeta_2_barrier_20261007_v1 / replay/zeta_2_2_standard_ata | -44.4572 | — | — | 30.71% | 23 |
| genesis_zeta_2_barrier_20261007_v1 / replay/zeta_2_2_existing_accounts | -49.1031 | — | — | 30.77% | 43 |
| genesis_zeta_2_barrier_20261007_v1 / smoke_1/zeta_2_1_standard_ata | -1.1322 | — | — | 28.28% | 0 |
| genesis_zeta_2_barrier_20261007_v1 / smoke_1/zeta_2_1_existing_accounts | -1.1322 | — | — | 28.28% | 0 |
| genesis_zeta_2_barrier_20261007_v1 / smoke_1/zeta_2_2_standard_ata | -20.0346 | — | — | 2.99% | 0 |
| genesis_zeta_2_barrier_20261007_v1 / smoke_1/zeta_2_2_existing_accounts | -20.0346 | — | — | 2.99% | 0 |
| genesis_zeta_3_20261010_v1 / smoke_20/equal_coin_standard_ata | -97.2034 | — | — | 39.22% | 0 |
| genesis_zeta_3_20261010_v1 / smoke_20/equal_coin_existing_accounts | -80.7417 | — | — | 39.28% | 1 |
| genesis_zeta_3_20261010_v1 / smoke_20/unnormalized_standard_ata | -46.7706 | — | — | 40.61% | 1 |
| genesis_zeta_3_20261010_v1 / smoke_20/unnormalized_existing_accounts | -44.0431 | — | — | 40.73% | 1 |
| genesis_zeta_3_20261010_v1 / replay/equal_coin_standard_ata | -93.4577 | — | — | 28.86% | 1 |
| genesis_zeta_3_20261010_v1 / replay/equal_coin_existing_accounts | -98.0307 | — | — | 29.09% | 1 |
| genesis_zeta_3_20261010_v1 / replay/unnormalized_standard_ata | -94.5857 | — | — | 30.63% | 1 |
| genesis_zeta_3_20261010_v1 / replay/unnormalized_existing_accounts | -98.0708 | — | — | 30.43% | 1 |
