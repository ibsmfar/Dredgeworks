# RL diagnostic investigation — September 5

## Final outcome — bounded diagnosis complete

The single-change real comparison finished all 4,000 updates in 55.2 minutes.
Changing the learning target from ten recorded steps to one improved both TRAIN
and reused DEVELOPMENT. No reward shaping, forced buying, new exit rule, model
architecture change or deployment was involved. This supports a credit-assignment
problem as an important contributor, not a proven sole cause or established edge.

| Reused development: 21 coins | Original ten-step | One-step |
|---|---:|---:|
| Mean paper account return | -5.12% | +23.76% |
| Median paper account return | -14.63% | +7.11% |
| Mean log return | -0.1440 | +0.1303 |
| Positive / negative / flat coins | 6 / 15 / 0 | 13 / 6 / 2 |
| Filled transactions | 1,640 | 293 |
| Mean requested exposure | 40.61% | 9.38% |

Fourteen of the 21 coins improved. Excluding the one-step model's two largest
winners still leaves a +8.55% mean. TRAIN mean improved from -12.45% to +18.15%,
and mean log return from -0.2718 to +0.0724. These are independent $500 paper
accounts, not a shared chronological portfolio; do not compound them into an
achieved bankroll trajectory.

Sizing remained variable: targets 0/25/50/75/100% of current equity, without
leverage. Fifteen development coins requested 100% at least once; the 9.38% mean
includes time spent flat and is not a maximum position size. Largest development
fill was $773.60 after gains. Seven final accounts retained marked inventory,
worth $1,053.71 in aggregate; not all reported profit was closed into cash.

Remaining failures are material. Worst development return was -48.86%, worst
peak-to-trough account drawdown -50.75%; one TRAIN coin lost 98.27%. ErWFD...,
previously of special user interest, improved from -24.03% to +8.27% but still
captured little compared with its +558.1% peak above the first decision price.
This is not yet evidence of reliably milking rare runners.

The largest new winner, 73gwDCKrY5KRs3Et7WXBjdDkUsQszvxLi2hZCQnEpump,
returned +219.20% despite a peak only +16.73% above its first decision price.
Its 26 fills include repeated later dip/rebound trades: for example a buy at
$0.000282861 followed by a sell at $0.000355160, and a buy at $0.000194105
followed by a sell at $0.000231813. It finished with $1,596.00 cash and no tokens.
The peak comparison uses a different baseline from these later entries, so this
is not an arithmetic contradiction. Verified replay accounting does NOT independently
validate raw-price accuracy or live executability of rebound fills.

`rl_trader.final_diagnostic_audit` reproduced every development result exactly,
verified all 293 fills' cash/token arithmetic, strictly post-decision execution
within 30 seconds and the existing 5%-of-quote-reserve notional limit. Exactly
4,000 sequential updates used 1,428 replay episodes from the same 119 TRAIN coins;
sampled IDs, target refresh, finite metrics, original/source hashes and matched
initialization/configuration were checked. No real TEST replay was used.

Artifacts:
- `data/rl_diagnostics/real_one_step_comparison_v1/FINAL_AUDIT.json`
- `data/rl_diagnostics/real_one_step_comparison_v1/DEVELOPMENT_COINS.md`
- New final checkpoint SHA256: `1216ca21b1cba14bd9e999329c39bf2a84fc4dcbc6133e0078a31de6da2919c4`
- Preserved original SHA256: `6dabdbfe8158b09510f062db3527f5eb32d5115382e5426addd5e68e2cf2d693`

Interpretation: one real seed and reused development are exploratory evidence,
not fresh validation. Synthetic success only establishes controlled learnability.
Entry under-sampling, extreme-return clipping, weak demonstrated long-memory use,
market coverage/selection and execution assumptions remain unresolved limitations.
Do not stack more training changes against these 21 examples. The next justified
step is a preregistered, frozen-policy paper evaluation on genuinely untouched,
relevant campaigns, with no exploration or tuning during that evaluation.

No further experiment was launched. The temporary `watch-bounded-rl-diagnostics`
monitor is now PAUSED via the app automation tool. The old corpus monitor remains
PAUSED. Live collection and the historical download were left running. No weights
were deployed or merged into the live learner.

The user authorized autonomous diagnosis while asleep. Preserve live collection,
real model weights, and the already-opened real-market test reports. No live
deployment, real-money trading or reward shopping. Completed bounded training
comprised two seeds each for the original reversal and one-step-target controls,
2,400 updates per seed, plus the 4,000-update real comparison above. No extensions.

## Completed read-only real-data checks

All use only the 119 TRAINING campaigns. No new test or development evaluation.
These are diagnostic, in-sample measurements, not validated candidate strategies.

| Original optimizer step | Mean training return | Mean log return | Mean requested exposure |
|---|---:|---:|---:|
| 1,000 | -1.73% | -0.0673 | 31.55% |
| 2,000 | -0.83% | -0.0635 | 32.01% |
| 3,000 | -9.36% | -0.2608 | 38.89% |
| 4,000 (frozen final) | -12.45% | -0.2718 | 44.19% |

Code/report: `rl_trader.training_curve_audit`,
`data/rl_diagnostics/real_training_curve_v1/RESULTS.json` plus original
`data/rl_coin_agent_v6/training/cohort_seed7/learning_audit_v1/train.json`.
The later checkpoints perform worse even on training coins. This is not evidence
of a simple train-good/test-bad overfit story. It does not prove that more updates
could never recover performance. Do not promote the 2,000-step checkpoint based
on this retrospective comparison or treat it as profitable (-0.83% is still negative).

Two deliberately simple, fixed causal comparators also failed on training coins:
50% exposure when trailing30s return is positive, or when trailing30s net flow is
positive; otherwise flat. Mean returns -30.25% and -30.27%, respectively, with
mean exposure28.53%/29.33%. These are not tuned rules or proposed deployments.
Report: `data/rl_diagnostics/real_training_signals_v1/RESULTS.json`.

First-decision value calibration does not show simple runaway optimism. Mean
predicted greedy log value at steps1000/2000/3000/4000 is respectively
-0.0910/-0.1326/-0.3160/-0.2493; realized means are
-0.0673/-0.0635/-0.2608/-0.2718. At step4000 only4/119 first states have positive
maximum predicted value. All five actions, including flat-now, are estimated
negative on the rest. Report: `data/rl_diagnostics/real_value_estimates_v1/RESULTS.json`.

Important distinction: flat NOW followed by a bad future policy can lose money.
Flat FOREVER from an uninvested account returns zero in this environment.
An optimal state value cannot be below that available zero-return policy, but an
imperfect learned value/policy can be. The negative estimates alone are not proof
of a software bug. They are evidence against interpreting the critic as a reliable
estimate of optimally managed opportunity or equating loss reduction with progress.

Original per-cycle mean training losses0.0571/0.0518/0.0550/0.0505 and mean TD
errors0.510/0.515/0.458/0.434 did not reveal the worsening decisions. All gradients
were finite; maximum norms0.790/1.429/1.001/3.151 were below clip10. The first target
refresh and rollout-policy changes coincide near step2000; chronology alone does
not identify which caused deterioration.

## Representation and sample-coverage checks

`real_representation_v1`: all544,386 TRAIN frames examined. No134feature column
was entirely constant. At845 sampled decisions, resetting market memory to the
last120seconds plus current30-second block changed zero greedy actions; mean
absolute Q difference9.06e-7, max0.000999. This argues against a large current
full-history/truncated-history mismatch, not proof that long memory is learned.

The scaler clips7.17% of one-second-return values at approximately +/-2.458%.
That feature therefore cannot distinguish a5% second from a50% second once
clipped. Longer-window returns and other price context remain available; do not
claim all extreme-move information disappears. Four features exceed1% clipping:
one-second return, log price,120-second and300-second turnover/mcap.

`real_chunk_coverage_v1`: the sampler chooses a uniform starting point for each
20-decision training chunk. An interior decision can occur in20 different chunks,
but the first decision occurs in only one. This20x boundary disadvantage applies
to100/119 TRAIN coins. Using actual32000 campaign draws from the original4000-step
ledger, the expected number of first-decision gradient inclusions is median2.5
per coin;17coins have less than one expected inclusion,76less than five. These
are expected counts conditional on random origins, NOT observed counts: chunk
origins were not logged. This is a sampling-design limitation, not proven sole
cause of poor entries. It does not apply to the short synthetic episodes that
fit in one20-decision chunk. No sampler or objective changes made during the
one-step comparison.

## Targeted credit-assignment hypothesis

`Trainer.train_step` sums ten rewards from the recorded behaviour path before
bootstrapping. Intermediate recorded actions may differ markedly from the current
greedy policy. Replay sampling beta=1 corrects sampling frequencies; it does not
correct those action-policy differences. This is a known off-policy multi-step
issue, not automatically an implementation error: methods such as
[Retrace](https://arxiv.org/abs/1606.02647) specifically study such corrections.
Do not claim its tabular convergence guarantees automatically apply to our
nonlinear recurrent distributional model.

A read-only synthetic example (`synthetic-reversal-train-1`) has the SAME initial
full-exposure buy and immediate log reward +0.08665. Continuing to hold gives
ten-step reward sum -0.40483; following the causal flow exit gives +0.18436.
All eight synthetic reversal examples show this sign difference. These are the
reward-sum components, not the full bootstrapped targets. Future rewards are
legitimate RL feedback; this is not a claim of input leakage. The question is
whether bad later exploratory decisions obscure the value of the current choice.

One-step control: `rl_trader.one_step_learning`, isolated output
`data/rl_diagnostics/pullback_reversal_one_step_v1`. Change ONLY n_step10->1;
same generators, two seeds, reward, network, costs, batch, target-update interval,
2,400-step budget and evaluator. This removes intermediate behaviour rewards but
increases dependence on bootstrapping and may learn more slowly or fail. Protocol
was saved before either baseline heldout policy result was available. No reward
changes or production-learner edits have been made. Both synthetic controls are
now complete; the real-data comparison is also complete (final findings above).

Original ten-step control completed at06:18UTC. BOTH seeds fail only the preset
early-entry criterion: heldout pre-turn exposure35%, recovery100%, sustained
decline0%; reference mean-log capture71.88%/70.70% for seeds7/19. Both DID learn
the pullback/reversal distinction and earn positive average log returns on each
subtype. This is not a failure to learn anything. BOTH one-step seeds pass:
heldout early exposure75%, recovery100%, sustained decline0%, with reference
mean-log capture107.26%/105.49% for seeds7/19. Each passes on TRAIN as well.
Both original seeds verified: exactly2400 sequential optimizer steps,192 replay
episodes from16TRAIN-only paths, all sampled episode IDs present, target refresh
at2000 successful, protocol source hashes and protected real weights unchanged.
Original control runtime3255seconds (54.3minutes) includes concurrent workloads.
One-step control runtime2575seconds (42.9minutes), also with concurrent workloads.
Its two2400-step checkpoints/ledgers,192TRAIN-only replay episodes per seed,
target refresh2000, all sampledIDs, and source/protected hashes were verified.
Initial weights match the corresponding original seed exactly. This strengthens
the claim that the backup setting matters on this controlled problem; it does
not establish that this setting fixes real-market losses.
The one-step policy sometimes exits BEFORE the synthetic turn and re-enters
before recovery. The generator has a restricted turn-time range and campaign age
is observable: synthetic timing priors may help. Do not market this as discovery
of a real flow fingerprint. The reference is a comparator, not an optimal upper
bound, so capture greater than100% is possible.

## Bounded real-data comparison

After the user authorized broader autonomous diagnosis, a fresh seed7 run was
preregistered and launched through `rl_trader.real_one_step_experiment` under
`data/rl_diagnostics/real_one_step_comparison_v1`. Exactly four cycles of 1,000
updates on the same119 TRAIN coins, original bootstrap/exploration schedule,
same network/reward/costs/scaler fitting. Only n_step10->1 changes. Compare the
final4000 checkpoint with the frozen original on TRAIN and the already-used21
DEVELOPMENT coins. Development is reused, NOT fresh validation. The28 real TEST
coins remain untouched by this diagnostic. No checkpoint cherry-picking, budget
extensions or deployment. The wrapper verifies original hashes, identical fresh
initial weights and configuration equality apart from n_step. Final results and
verification are recorded above.

## Safety and interpretation

Synthetic informative flow is a generative assumption, not a discovered market
fingerprint. Temporary-pullback holding is not compulsory: profitable exit/re-entry
is valid. Toy success cannot establish rare-runner edge. A failed toy criterion
must be explained by its actual component, not reduced to 'RL cannot learn'.
Synthetic prices and flow are scripted independently: these controls are not
physically faithful simulations of pool transactions or conservation laws.

109 automated tests currently pass. Protocols, source hashes, ledgers and original
weights are preserved. CPU timing-only microbenchmarks used temporary synthetic
buffers which were discarded and never admitted to either experiment. Live
collector42002 and historical downloader50605 remained active at the last check.

## Unattended continuation

The user's request to continue diagnosis while asleep is now covered by a NEW,
temporary same-task five-minute heartbeat, `watch-bounded-rl-diagnostics` (now PAUSED).
The old `watch-rl-corpus-build` remains PAUSED. The new monitor is limited to the
three already-launched fixed-budget jobs, necessary failure triage, final artifact
verification and reporting. No new training variants or deployment. It must pause
itself after the final diagnostic report. Healthy progress stays quiet. This uses
the [official OpenAI scheduled-task workflow](https://learn.chatgpt.com/docs/automations?surface=app).
Keep the local app and machine running; the existing collector has caffeinate.

At06:11UTC all three trainers were alive/CPU-active; real one-step step714/4000.
Original final/scaler and new initialization/config equality verified before
training progressed; final verification is also built into the real wrapper.
The real wrapper status timestamp does not advance during command_train: use
`training/models/training_ledger.jsonl` for progress. Do not mistake that for a hang.

Historical bundle timing was also inspected: BundleTimeline.estimate(epoch)
applies only balance events at or before epoch, and the observed materializer
requests progressively timed estimates. No future-holdings backfill leak was
found in that route. This is not independent validation of wallet attribution.

At06:27UTC the only remaining diagnostic trainer is real one-step PID87438,
step1898/4000, CPU-active with current ledger and the1000-step checkpoint saved.
Live collector14 and archive download remain healthy. Internal50GiB free and
memory60% free. Temporary diagnostic monitor stays active until real evaluation
and final verification finish. No experiment settings changed.
