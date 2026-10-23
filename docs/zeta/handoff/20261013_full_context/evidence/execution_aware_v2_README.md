# Zeta 2.1 and Zeta 2.2

Offline research infrastructure. Archive inspection and execution-label preparation are implemented; consult `zeta/generated/zeta_v2_setup/status.json` for actual progress. Existing frozen model and Genesis artifacts remain intact. User authorized existing-data reuse and new challengers. No live limits changed or trading launched.

Zeta 2.1: +20% / -10%. Zeta 2.2: +20% / -5%. Both use a 300-second clock from delayed buy fill and existing decision-time features. Both barrier classification and executed net-return regression have been fitted as experimental comparisons. Following the user’s later concern about the target, **the final training target remains open**; neither fit is a deployment selection. `pipeline.py` implements resumable labels; `train.py` and `net_train.py` implement fixed 550-round training, without folds, parameter search or early stopping. A shared $100 portfolio replay remains separate required work; single-lot candidate payoff sums are explicitly not portfolio PnL.

## Provisional execution assumptions

| Setting | Initial assumption |
|---|---|
| Buy decision to modeled execution | 0.8641496 seconds proxy |
| Sell detection to modeled execution | 0.9009819 seconds proxy |
| Fast / slow sensitivity | 0.5 / 1.4 seconds on each side |
| Feed delay | Uncalibrated; explicit additional assumptions required |
| Confirmation response delay | Included in observed proxy; not proven necessary before execution |
| Network fee | 10,000 lamports per submitted transaction, including on-chain failures; 20,000 for successful buy/sell pair |
| Buy slippage constraint | 100 bps quote-to-fill minimum, matching measured pilot; may reject a buy, not an automatic haircut |
| Sell constraint | Zero minimum proceeds, matching pilot; cannot guarantee execution if pool/accounts are invalid |
| AMM fees / impact | Historical coherent pool state, effective fee rates and integer order-size calculation; no hard-coded flat percentage |
| Setup deposits | Separate refundable capital/cash constraints, not PnL expense |
| Liquidity filter | None; retain observations and record actual nonfillable/unresolved cases |

Timing proxies are from session 80319 successful fills. They are detection-to-confirmation-observation, not calibrated market-crossing-to-chain-execution. Historical whole-second times and slot/index ordering cannot identify exact placement of a 0.9-second delay. Do not fill using a future swap merely because it is the first event after the target time; reconstruct pool state as of execution when possible, and mark ordering uncertainty explicitly. Invalid/missing state must never become a fictional successful fill.

No independent random 22.6% buy failure rate: the 66/292 failed buys were tied to quote constraints and market movement. Reconstruct expected-at-submission versus arrival output and apply the minimum, retaining failure costs separately. Unsent cancellations have no network fee. Positive barrier labels may still have negative eventual payoff. No zero-liquidity mark-to-market success and no premature end-of-data forced liquidation. Partial/unresolved horizons remain explicit.

Hypothetical own buys and later sells must use consistent self-impact accounting; historical flows cannot respond to our trades. Verify immediate round trips and concurrent same-pool lots, and expose sensitivity of counterfactual impact assumptions. Do not copy the old flawed shadow reserve adjustment.

Replay target is $1 tickets, $100 initial cash and acquisition cap including pending orders; replay cash flows return on actual modeled exit resolution. That is an offline comparison, not permission to alter live wallet limits.

## Existing data and evaluation

Reuse existing source manifests and archive. Genesis Aug30-Sep2 and prior tuning/evaluation cohorts are exposed. Existing train/development/test boundaries may be reused for comparisons, but do not call reused cohorts untouched. Audit historical exposure before final test designation; if no unexposed cohort exists, report that limitation. Purge overlapping decision-to-execution label horizons across boundaries. Keep original features and first use previously selected tree parameters; new labels require re-evaluating the decision cutoff on development data. No broad search before label/fill verification.

## Commands

From repository root:

```
zeta/.venv/bin/python -m zeta.research.execution_aware_v2 prepare
.venv-ml/bin/python -m unittest discover -s zeta/research/execution_aware_v2/tests -v
```

Once the archive is attached, `prepare --archive-root /actual/archive/path` records directory availability only; it does not open raw data, repair/mount disks, train or trade. Manifests are generated in `zeta/generated/zeta_v2_setup/`, with individual `zeta_2_1/` and `zeta_2_2/` protocols. Each pins frozen identity and calibration source hashes. Four offline contract tests cover causal timing boundaries, unknown feed delay, slippage failure mechanics and cash-flow fee accounting. These are scaffold checks, not AMM/replay validation.

## Running work

`experiment.json` pins the original 5,000 training / 500 development / 1,000 reused evaluation coins and frozen tree parameters. Reconstructed original channels must match every cached feature row before labels are saved. Raw reserve and fee arithmetic is validated against actual event amounts, including historical cashback fees. Missing fields remain unknown. Features retain same-second transaction order; modeled arrival uses the last complete historical transaction at or before its timestamp. Whole-second timestamps mean fast/mean scenarios can produce identical outcomes; this is a quantization limitation, not evidence latency is irrelevant.

The explicit initial extra-feed-delay assumption is zero, not a calibration claim. Fees are held at the latest observed effective rates until another fee event. The single-lot overlay applies its own buy before pricing its sell; it assumes historical flows remain fixed. Barriers follow historical observed transaction marks relative to actual modeled acquisition price, preserving live trigger semantics. Timeout uses the clock even when no subsequent swap exists. Failed slippage buys retain fees; unknown/nonfillable horizons are excluded from classifier training and counted in evaluation.

```
.venv-rl/bin/python -u -m zeta.research.execution_aware_v2.pipeline prepare --limit 20
.venv-rl/bin/python -u -m zeta.research.execution_aware_v2.pipeline supervisor
```

The supervisor is locked against duplicate launches, prepares all coins and invokes `.venv-ml` for training. Per-coin digest-checked checkpoints permit resume. A failure records a traceback in `status.json`; fix the cause before resuming. The recurring five-minute monitor is `zeta-2-x-training-pulse`. Training completion does not mean shared-capacity replay validation is complete.

Each pulse runs `.venv-ml/bin/python -m zeta.research.execution_aware_v2.monitor` to save a timestamped snapshot under `zeta/generated/zeta_v2_setup/progress`. Check the process records alongside advancing completed counts; a live PID alone does not establish progress. `training_smoke_test.json` is a 20-coin plumbing check with 550 rounds per variant; it is not a trained final model or out-of-sample result.

The 22:31 UTC pulse found one null-creator coin whose events advertise 30 creator basis points but collect zero creator fee. `pool.py` now sets the effective creator rate to zero only for the null identity, matching existing direct execution semantics. Its prior outputs are preserved under `superseded/20261006T223203Z`; the rebuilt coin verifies all 904 swaps with no fee mismatches. `fee_repair_verified.json` records the repair and ten passing tests. Preparation resumed from existing checkpoints.

## Overshoot-aware training target

`target_revision.json` records the subsequent user-authorized target revision without changing the pinned data/execution experiment. Already-prepared `net_return` arrays include barrier jumps and movement during the modeled sell delay; no additional archive pass or preparation restart is needed. For each variant, `net_model.txt` uses fixed L2 regression to estimate the conditional mean net return. Inputs remain the original decision-time features. A +20% first touch followed by a negative delayed payoff is a **negative regression target**, even though the separate barrier label is positive. Known slippage-failed buys supply their network-fee loss as the target. Nonfillable/unresolved sells and missing-state outcomes have no invented target and remain explicitly outside this conditional estimate.

Tree settings and 550 rounds remain fixed. No return clipping, folds, hyperparameter search or validation early stopping are introduced. Regression scores are returns, not probabilities: `.01` means estimated +1% net return. Development selects a score cutoff; reused evaluation compares realized mean winners/losers, failed-attempt costs and score/return calibration against the barrier classifier. L2 can be sensitive to extreme returns; target tails and errors are reported instead of hiding them. Passing this comparison does not establish live positive EV or validate the shared $100 portfolio.

The original diagnostic model stays at `model.txt`/`TRAINED.json`; the experimental regression lives at `net_model.txt`/`NET_TRAINED.json`. `MODELS_TRAINED.json` requires both variants' regression outputs. Neither model is wired into live execution.

## Validation progress

All four fixed-setting fits completed on October 7. `audit_results.py` reconciles saved evaluation sums, separates failed-buy costs, and reports extreme-return and best-coin sensitivity without refitting or changing targets. Run `.venv-ml/bin/python -m zeta.research.execution_aware_v2.audit_results`. Timestamped `candidate_audit_*.json` files retain the checks. These sums concern overlapping independent $1 candidate outcomes; shared $100 cash/capacity, concurrent pool impact, deposits and feed-delay sensitivity remain unvalidated. Prior generated reports that call regression “primary” record the earlier provisional choice, not the user’s final target decision.

`SharedPool` in `pool.py` now retains integer reserve deltas from all hypothetical orders across historical baseline updates, including residual LP fees after closure. Three additional tests verify sequential two-lot cash flows, updates and unresolved inventory; 15 package tests pass. This component is not yet connected to a shared-capacity portfolio replay and does not model historical traders responding to our orders.

`cash.py` provides the offline integer-lamport cash ledger and integer USD acquisition-capacity bookkeeping. Five added tests distinguish pending reservations, actual failure fees, unsent cancellations, unresolved holdings and refundable deposits; all 20 package tests pass. Deposit amounts are explicit inputs. Cash and shared pool components still need integration with chronological historical replay; no portfolio results are available yet.

## Genesis barrier-classifier replay completed

The original 1,000 Genesis coins were scored by the two saved barrier classifiers, then replayed with shared $100 cash/acquisition capacity, $1 tickets, delayed buys/sells, integer fees and shared pool overlays. Outputs are in `zeta/generated/genesis_zeta_2_barrier_20261007_v1/replay/`: `results.json`, individual trade records, timelines, `REPORT.md`, chart and independent `VERIFICATION.json`. Standard ATA and existing-account scenarios are separate books, not additional fitted models. All four books reconcile trade, cash, fee and deposit sums; graph inspected. Both variants lost money in both account scenarios. Unresolved holdings remain reserved and excluded from realized PnL. Cost-book drawdown is not liquidation-equity drawdown. Shared-flow, timing, feed-delay, account-setup and cohort-exposure limitations remain; completion is computational/accounting verification, not verified live execution or precise counterfactual profitability.
