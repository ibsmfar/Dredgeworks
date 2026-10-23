# Zeta 3.0

Research, execution simulation, and storage incident handoff — October 10, 2026.

This document consolidates the decisions and experiments from the Zeta 1.0 diagnosis through Zeta 3.0 downside weighting, the Seagate/macOS incident, and the latest Genesis position-size comparisons. It is written so an agent without access to this computer can understand the work. Local paths identify the supporting evidence; they are not accessible to an off-device reader without separately sharing the files.

## 1. Current position

Two Zeta 3.0 binary LightGBM classifiers were trained and validated on a user-authorized reduced cohort of 6,423 coins: 4,992 training, 468 selection, and 963 evaluation. The original 6,500-coin preparation remains incomplete because 77 coins could not be prepared reliably. Those coins were explicitly excluded from a separate run; they were not replaced or given invented outcomes.

Zeta 3.0 retains Zeta 1.0's features, binary barrier labels, and 550 boosting rounds. The principal training change is greater sample weight for stop-first examples with severe deterioration during the four seconds following the stop crossing. The two variants differ in whether per-coin influence is restored after severity weighting.

The latest Genesis replays cover all 1,000 original Genesis coins using local feature caches and decoded tapes. They include fixed buy/sell latency proxies, integer pool fees, order-size curve impact, network submission costs, independent cash books shared across coins, and capacity limits. The latest positive results also require a fixed $1,000 minimum in actual physical SOL-side reserves at both signal and buy arrival. Virtual reserves do not satisfy that filter.

The current replay uses independent historical snapshots to price each order. It does not preserve our cumulative effect on future pools or simulate the response of other traders. Its numerical accounting is checked, but it is still an approximation on an already-exposed historical cohort. Positive results are not verified live profitability.

An earlier replay engine mixed accumulated hypothetical reserve changes with changing historical snapshots, producing impossible reserve states and artificial unresolved positions. That invalidated earlier interpretations of profitability and size effects. Those results remain preserved and explicitly superseded; they must not be combined with the replacement engine's results.

The external drive is outside the current research workflow. The latest user instruction prohibits all drive access, including reads, writes, mount checks, diagnostic probes, and repair. This document was assembled from local evidence and the conversation, without touching the drive.

## 2. Why Zeta 1.0 needed another experiment

The original question was: will price reach +20% before reaching −10%, within five minutes? A positive label means the upper barrier was reached first within the horizon. A lower-barrier-first example is negative. Timeout examples remain negative under the retained binary formulation. Insufficient or invalid coverage must be handled through the original coverage rules, not silently turned into a completed trade.

The flaw was in interpreting that label as a payoff contract. A −10% trigger is not a guarantee of a −10% realized loss. Price can cross from −8% to −25%, fall further while the exit is processed, or become difficult to sell. Similarly, a +20% trigger does not guarantee a +20% executed sale. A binary first-touch label discards the size of the overshoot.

The strategy therefore cannot use a fixed +20/−10 payoff table to calculate EV. It needs the distribution of realized or credibly modeled outcomes, including fees, failed entries, unresolved inventory, and capacity. Classification precision is also not automatically transaction win rate: a barrier-positive prediction can execute at a loss, and a barrier-negative timeout can have a positive eventual price-proxy outcome.

The user’s intended improvement was explicit: reject more severe losers while retaining winners. A hard guaranteed downside cap has not been achieved. Downside weighting is a predictive attempt to reduce harmful selections, not a stop-loss guarantee.

Earlier discussion considered labeling a manageable −10% loss as a success if price stayed above a tolerance for 10–30 seconds. That would make classification success include actual losing trades. A model could score well by finding coins that reliably lose money slowly. We rejected treating a manageable loss as a trading win.

Other ideas discussed included four outcome classes, a separate downside-risk classifier, and return or downside regression. They were proposals, not completed Zeta 3.0 experiments. The chosen experiment kept the original binary task and changed sample influence.

## 3. Zeta 2.1 and 2.2: why they are a separate branch

Zeta 2 introduced execution-aware preparation rather than simply adding a small delay to the old label. Modeled dollar tickets, delayed pool quotes, AMM fees, price impact, a buy slippage constraint, and resolvable exits affected which examples were eligible and how their outcomes were assessed. Zeta 2.1 used a −10% lower barrier and Zeta 2.2 a −5% lower barrier; both retained the +20% upper barrier and five-minute horizon in the barrier-classifier work.

The dollar amount was needed by that preparation because token output and curve impact depend on order size. It was not a claim that a model fundamentally must predict token quantities. It made that execution-aware target/preparation conditional on the selected trade size and assumptions. This was one reason the user preferred returning to the original price-based formulation for Zeta 3.0.

The cutoff objective also changed. Original Zeta cutoff selection emphasized recall while meeting an equal-coin precision requirement. Execution-aware selection sought modeled economic contribution rather than retaining the same 50% precision constraint. Therefore a recall or precision change could not be attributed solely to latency or to the absence of new hyperparameter tuning.

Parameters were reused rather than running fresh folds and tuning. We did not establish a numerical decomposition proving how much of the Zeta 2 performance change came from labels, eligibility, cutoff objective, features, or execution. The earlier discussion should not be converted into such a causal finding.

## 4. Exact Zeta 3.0 training scheme

For every stop-first example, reconstruct the original ordered price path, identify the first lower-barrier crossing, and find the minimum observed return from that crossing through four seconds afterward, inclusive. Earlier events sharing the crossing's whole-second timestamp are excluded if they precede the crossing in event order. The crossing itself is included, so an immediate gap through the stop counts.

Let L be the positive magnitude of that worst loss. Define x = max(1, L / 0.10), then severity multiplier = 1 + x ln(x). Wins and timeouts receive multiplier 1. This specific experiment does not increase winner weight for larger upside or penalize deterioration after an upper-barrier-first outcome.

| Four-second worst loss | x | Severity multiplier |
|---|---:|---:|
| −10% | 1.0 | 1.0000 |
| −12% | 1.2 | 1.2188 |
| −15% | 1.5 | 1.6082 |
| −20% | 2.0 | 2.3863 |
| −25% | 2.5 | 3.2907 |
| −50% | 5.0 | 9.0472 |
| −100% | 10.0 | 24.0259 |

The penalty enters through sample weights in the binary training loss. It does not change a negative label to another class. During optimization, an error on a severely weighted negative example contributes more to loss than an error on a mildly weighted negative example. This encourages the learner to reduce scores in feature regions associated with costly negative outcomes, if the features contain useful predictive information.

The four-second statistic is a conservative deterioration measure. It is not a claim that measured execution latency is four seconds or that we would sell at the worst mark in that window. The training statistic and the later replay's sub-second latency proxies are different quantities.

In `equal_coin`, original weights are multiplied by severity, then original per-coin active/quiet weight mass is restored, followed by global scaling to sum to the row count. Severe examples gain influence relative to other examples within that coin/activity group without allowing crash-heavy coins automatically to dominate the dataset.

In `unnormalized`, original weights are multiplied by severity and only globally rescaled. Severity therefore changes total influence between coins. “Unnormalized” does not mean equal weight per trade: it preserves the original weights and adds severity-induced differences. Both variants remain row-level learning with correlated examples within coins.

The weighted model scores are not calibrated win probabilities. A lower score after cost-sensitive training is not necessarily a lower true success probability. Cutoffs must be evaluated for the intended policy; comparing raw numerical thresholds across models is misleading.

Fixed model settings: binary objective; learning rate 0.04; 63 leaves; depth 9; minimum leaf data 200; feature fraction 0.7; L2 penalty 1; L1 penalty 0; bagging fraction 1; seed 7; deterministic column-wise fitting; two CPU threads; 550 rounds. There was no new hyperparameter search, new fold experiment, early stopping, or live training deployment.

The exact ordered 24 features are included in the evidence appendix. No order-size variable or hypothetical ticket enters Zeta 3.0 training. Its original labels and entry-price reference remain unchanged.

## 5. Preparation, scope reduction, and integrity

Original preparation aimed at 5,000 training, 500 selection, and 1,000 evaluation coins. It reconstructed original features and labels from transaction archives, checked them against preserved caches, and stored compact severity and price-proxy arrays. This work was much slower than the final tree fits: archive reads, decoding, path reconstruction, integrity checks, and repeated drive stalls dominated elapsed time. The verified equal-coin fit itself took about 163 seconds for 6,211,653 retained training rows.

Checkpoints were retained so completed coins would not need to be rebuilt after ordinary failures. Resume required matching digests, source/protocol compatibility, original coin identity, and original row parity. A deferral wrapper initially skipped one unreadable train shard. A later user-authorized preparation-only pass skipped unreadable shards and integrity failures, retained missing original coins as pending, and used a supervisor to stop sustained hangs. Neither wrapper was allowed to launch fits or declare the original full dataset ready.

The final pending count was 77, not the earlier interim 43. The user explicitly authorized excluding those 77 and proceeding locally. A new reduced run was created; the original protocol and incomplete original run were preserved.

| Split | Original coins | Excluded | Retained coins | Retained rows |
|---|---:|---:|---:|---:|
| Training | 5,000 | 8 | 4,992 | 6,211,653 |
| Selection | 500 | 32 | 468 | 2,128,479 |
| Evaluation | 1,000 | 37 | 963 | 5,179,719 |
| Total | 6,500 | 77 | 6,423 | 13,519,851 |

All retained checkpoint digests were verified. Training matrix verification reported exact retained original rows, with coin IDs remapped to contiguous retained order. It correctly reported `exact_original_matrix: false`, because the complete original matrix includes excluded coins. Forty-nine checkpoint metadata ordinals shifted by one under the early deferral wrapper; the reduced runner reconciled this explicitly against the original records rather than editing the old checkpoints or assuming the shift was harmless.

The fixed baseline still reflects its original 5,000 training coins, while the new models use 4,992. Both are evaluated on the same retained 963 evaluation coins. The 77 exclusions are 1.18% of the overall cohort, but exclusion is not demonstrably random: selection/evaluation exclusions are more concentrated than training exclusions. Small overall count alone does not prove zero bias.

Only retained Aug 23 development coins selected the new policies. Aug 22 retained coins remained preparation artifacts for this selection procedure. All reused cohorts had prior exposure; they are not a newly untouched test set.

The original preparation interpreter was `.venv-rl/bin/python`; it did not contain LightGBM. The fixed local fits used `.venv-ml/bin/python`, verified with LightGBM 4.7.0. The virtualenv path must be used as written, without resolving its interpreter symlink. This environment compatibility issue was separate from external filesystem EIO errors.

The reduced run reached validated completion at 2026-10-10 11:46:02 UTC. The completion validation verified both model hashes, checkpoint digests, retained-row parity, evaluation predictions, recomputed equal-coin classification, and matched-count price-proxy outcomes.

## 6. How training was evaluated, and what the metrics mean

The first before/after economic evaluation was an independent price proxy, not an executable portfolio replay. Entry was referenced to original decision price. Exit used the observed held mark at crossing +1 second, or timeout deadline +1 second. Illustrative $1 tickets and a fixed 20,000-lamport round-trip network cost at historical daily FX were used. There was no AMM impact, ATA setup, failed submission, shared cash, or capacity model in that evaluation.

The development objective selected maximum equal-coin proxy contribution with at least 20 called coins. That is a policy objective, distinct from a training objective. Its low saved cutoffs were 0.17331503299940124 for equal-coin and 0.15506738227455963 for unnormalized. A baseline cutoff selected with the same proxy objective was 0.40892398046055134; the baseline's original frozen cutoff remained 0.3391516388651443.

A later score-band exploration used fixed development thresholds for top 20%, 10%, 5%, and 2%, followed by Zeta 3.0 top 5%, 1%, 0.5%, and 0.1% Genesis exploration. Those fractions refer to development scores, not ranking Genesis and taking that exact fraction of its rows. Thresholds were frozen before each replay, but exploring many policies on already-exposed Genesis makes the apparent best result exploratory.

Equal-coin precision/recall/F1, row-level barrier precision, transaction win rate, and profitable-coin fraction use different denominators. The earlier 55.80% baseline precision belongs to the reduced validation report's equal-coin evaluation; it is not a universal baseline live win rate. The preserved frozen baseline metadata separately reports fresh equal-coin precision 48.27%, recall 62.34%, and F1 54.41% for that earlier evaluation. Those values can coexist because they describe different recorded evaluations and policies.

Accuracy was not included in the inspected reduced validation report. We should not infer it from precision/recall or quote an unverified historical accuracy. Even a correctly measured high accuracy can be unhelpful if negative outcomes dominate; severe false positives also have different economic costs despite sharing one label.

The matched-count comparison admitted 858,722 independent active candidates per model. Both weighted fits reduced the average loser and severe tail relative to the baseline. Equal-coin did not improve mean proxy return at that count; unnormalized modestly improved it. Thus the intended tail reduction had evidence, but universal superiority on precision, recall, F1, or economic return did not.

Exact training metrics and matched-count results are tabulated in the evidence appendix. Dollar sums across hundreds of thousands of overlapping $1 candidates must not be described as bankroll profits.

## 7. The external drive and macOS incident

### What was connected and what the user observed

The archive was on a Seagate Backup Plus Drive connected through a DisplayLink adapter/hub. Recorded USB logs identify the storage device as `BUP Slim SL`. The user could not directly connect it to the Mac, did not have a replacement drive cable or another computer, and changed USB 3.0/2.0 ports and a power outlet during troubleshooting. The hub remained on while the drive LED intermittently went out. At times the volume remained mounted despite file errors; at other times the USB device appeared without a usable disk or volume.

The user said the drive was roughly a decade old, with relatively light use until the preceding month. It contains irreplaceable family photos outside ML and about 882 GB could not feasibly be backed up to available space. The user reported responsible unmounting. We have no evidence that the user did something wrong, and the timing alone does not prove a particular cause.

LED state, USB enumeration, disk enumeration, mounting, and successful file reads are separate levels. A mounted volume can remain listed while actual requests fail. A controller can answer a small descriptor request while disk data requests fail. A working hub does not establish a healthy storage device. None of these facts alone diagnoses a cable, power supply, head, sector, filesystem, or driver fault.

### Confirmed OS and filesystem failures

The preparation initially made substantial progress and then encountered unreadable records/shards. Persistent Aug 11 p001 failures were especially visible, but errors and integrity failures were not confined to that day. Earlier comparisons recorded failures involving Aug 12/13/15 as well. Later pending records included Aug 10, 12, 13, 17, 22, 23, 25, 27, and 28.

The Oct 9 file comparison read the Aug 11 manifest successfully (682 bytes), but both `stat` and `open` on the Aug 11 p001 archive returned `[Errno 5] Input/output error`. Sampled Aug 12, Aug 13, and Aug 15 archives successfully returned their first 65,536 bytes during the same comparison. This ruled out complete loss of all access at that moment. It did not establish that the other complete archives were healthy.

Apple's `UVFSService` / `livefiles_ntfs.dylib` logged `plugin_fsops_lookup` EIO. The operation failed below the model and archive decoder: a model training bug cannot explain OS file lookup EIO. A Paragon `ufsd_NTFS` read-only comparison also failed on the same Aug 11 file while reading the sampled Aug 13 archive successfully. This weakens the claim that the problem was exclusively Apple's NTFS handler, although neither test is a complete hardware isolation experiment.

USB logs recorded endpoint 0x81 timeout status `0xe00002d6`, followed by repeated `0xe0005000` pipe stalls with zero bytes transferred. A read-only restart-from-coin-1 diagnostic stalled on the Aug 10 first coin's manifest, with a 30-second timeout. Another first-coin pass also made zero record progress. These are evidence of transport/storage request failures, not a log literally proving “intermittent cable failure.” The failing component could still be the drive/controller, bridge, hub/cable, media, filesystem path, or interactions between them.

### Successful light probes, and why they did not settle the cause

A five-minute read-only monitoring interval completed 131 samples, zero failures, no USB/mount changes, and 127 distinct verified records. Later failures still occurred. Intermittency explains why one clean interval did not certify the device.

A USB standard 18-byte device descriptor test completed 15 successful requests over roughly 30 seconds without a disk read, reset, detach, or interface claim. This confirmed the device could respond to those control requests at that time. It did not verify bulk storage I/O or the health of NTFS metadata.

The user authenticated a small raw read:

```text
sudo /bin/dd if=/dev/rdisk4s1 of=/dev/null bs=4096 count=16
16+0 records in
16+0 records out
65536 bytes transferred in 3.265278 secs (20071 bytes/sec)
```

That read accessed only 64 KiB near the partition start. It proved those bytes were readable through that raw path then. It did not rule out bad regions elsewhere, corrupt file metadata, or intermittent failures. `/dev/disk4s1` was a historical device identity; it must not be reused blindly after reconnection.

Changing the outlet and a read-only remount did not consistently eliminate failures. At another point the user reported closing the NTFS app, reconnecting, and obtaining a mount, whereas reconnection with the app open had failed. That is an observation worth retaining, not proof the GUI itself caused the entire incident.

### Paragon checker and metadata findings

The user ran this after unmounting:

```text
diskutil unmount /dev/disk4s1
sudo /Library/Filesystems/ufsd_NTFS.fs/Contents/Resources/fsck_ufsd_NTFS -n /dev/rdisk4s1
```

The output explicitly said `Running chkntfs in read-only mode`, identified NTFS serial `BCBC77F1-BC77A494`, marked the volume dirty, and began verifying 1,135,609 records. It reported a corrupt attribute-list entry of type `0x80`, multiple problematic `0x80` attributes, and file `0x65e1 ($UGM)` lacking a data attribute. The checker printed “Deleting” language despite being requested in read-only mode. That wording is not proof that deletions were committed. The user cancelled the check; there was no completed clean health result.

These findings support filesystem metadata inconsistency as a real concern. They do not establish when it arose or distinguish conclusively between stored corruption and bad reads induced by another failing layer. They do not tell us which family photos are intact or recoverable. No successful writable repair is established in this handoff.

A subsequent local record at 2026-10-10 04:49:04 UTC showed a Paragon probe process stuck in state `U` for 9:13 before check/mount. The GUI showed a 1.5 TB partition, disabled Mount, and an ExFAT label inconsistent with the previously verified NTFS identification. Settings interactions timed out; the record says settings were not changed, no repair checker was running, and no external writes were performed. The inconsistent GUI label must not be treated as a verified filesystem conversion.

Tuxera and other repair tools were discussed. This document does not claim that installing or opening an alternative utility repaired the archive. A filesystem repair can alter metadata; it is not equivalent to a read-only diagnosis, a clone, or professional recovery.

### Broader Mac hangs and local storage

During the incident, commands against repository paths under `/Users/ibrahim/anon_code/kill_trenches` stopped returning: text search, directory listing, report save-and-verification, file metadata checks, and later process listing. Earlier blocked `rg` and `ls` showed state `U`, an uninterruptible kernel wait commonly associated with I/O. The combined save/readback command did not establish whether the stall occurred before writing, during writing, or while verifying the result.

Those paths looked local, but the evidence at that point had not established whether affected paths resolved onto external storage or whether command service/kernel I/O was more broadly wedged. A stalled `ps` likewise did not prove internal SSD corruption. The user restarted/shut down multiple times, including with the drive disconnected; responsiveness improved sufficiently to resume local work. There is no completed forensic verification certifying all internal storage healthy, and no established internal SSD corruption diagnosis.

Preparation enforced a 10 GiB local free-space floor. The reduced-run completion record reported 31.08 GiB free; later local snapshots were around 30 GiB. These are historical measurements, not a present drive health claim. Storage capacity, command hangs, NTFS metadata faults, and the missing-LightGBM virtualenv issue are separate issues and should not be collapsed into one explanation.

### What process of elimination established

| Candidate | Evidence | Status |
|---|---|---|
| Model or label code causing file lookup EIO | OS stat/open failed before decoding | Ruled out as the source of those lookup errors |
| Complete loss of all drive access | Other small file reads succeeded alongside failures | Ruled out for those sampled intervals |
| Apple NTFS implementation alone | Same Aug 11 failure also reproduced through Paragon | Not supported as a complete explanation |
| NTFS metadata inconsistency | Dirty flag and attribute errors in read-only checker | Supported concern; root cause unresolved |
| Bad media or drive/controller/bridge | Persistent file-specific failures plus USB request stalls | Plausible; not uniquely proven |
| Hub/cable/power instability | USB timeouts, intermittent enumeration/LED; changes did not consistently fix it | Plausible; no conclusive isolation or cable diagnosis |
| Internal Mac SSD corruption | Local command hangs, later local recovery | Not established |
| Room interference, Wi-Fi issue, overheating | User hypotheses and coincident observations | No direct causal evidence |

A useful explanation for apparently spontaneous failures is that later operations may touch metadata or regions not reached earlier, or an intermittent component may fail under a different request sequence. That explains why “we read thousands of coins earlier” does not logically certify the whole disk. It does not prove a specific mechanism here.

The practical decision was to protect the family archive, stop further drive access, and use already-prepared local research data. No repeated surface scans, repair attempts, or stress probes are authorized by the current research task. Any future recovery operation needs its own explicit scope and current device identification.

## 8. Why the old Genesis simulation kept changing its answer

The original engine kept a hypothetical reserve delta for our buys/sells, then repeatedly added that delta to later historical pool snapshots. Historical snapshots already reflect what actual traders did, but do not reflect our hypothetical orders. Their token balances could later shrink below the hypothetical token withdrawal. The resulting combined reserve could become negative even though the unchanged historical snapshot could still quote a sell.

In plain language: it kept carrying our imaginary changes forward onto a different real-world pool, then interpreted impossible arithmetic as inability to exit. Larger tickets made that mismatch larger. The engine also attempted a triggered exit once, then left the inventory unresolved indefinitely instead of continuing exit management. The artificial inventory consumed acquisition capacity and changed which later opportunities were admitted.

An audit reconstructed 981 unresolved records across 18 books spanning $1/$100, $5/$100, and $5/$500 and both account scenarios. Every one failed with `Shared overlay incompatible with historical reserves`. Every corresponding historical-only sell diagnostic formed a valid quote. Those diagnostic quotes are not proven counterfactual fills, but they show that the old unresolved count was not evidence that all those positions genuinely could not be sold.

In the $5/$500 existing-account equal-coin book, 99 of 100 unresolved failures involved negative combined base reserves and one involved quote reserves; unnormalized had 96 base and four quote failures. The old claim that larger tickets necessarily caused real liquidation failures was therefore withdrawn.

Accounting reconciliation verified sums but could not validate an incoherent pool path. Older positive Zeta 1.0 top-2% results and positive Zeta 3.0 cutoff results came from this affected engine. Their artifacts and graphs remain historical records, with validity notices. They are not reliable evidence that a stricter threshold by itself solved the strategy.

## 9. The simplest replacement and its boundary

The user authorized a simple repair and rerun, without touching the drive. The replacement quotes each entry and exit against the saved historical pool state with the modeled token quantity and actual integer AMM calculation. It retains inventory, cash, fees, deposits, and chronological capacity, but does not carry our reserve deltas into later historical snapshots.

This avoids negative accumulated-overlay reserves. It also omits the liquidity our own buys add, our cumulative market impact, other traders' reactions, and competition between simultaneous hypothetical orders. Calling it an independent historical-snapshot approximation is more accurate than calling it a fully repaired shared-pool counterfactual.

The local tapes contain reserve snapshots and prices, not the complete original order amounts required to sequentially reconstruct all historical orders alongside ours. We did not invent those missing order amounts, infer pool depth from market cap as a universal law, or access the archive to obtain more data.

Exit handling now retains a position if no quote can be formed, then retries after the next recorded state plus the sell delay through tape end. No network fee is fabricated for a quote that was never submitted. Unknown positions remain unknown if the data ends. In the completed replacement books, every filled buy closed: no retry was actually needed and unresolved count was zero.

The first replacement comparison, without a liquidity floor, lost nearly the entire starting bankroll for all compared models/sizes. That was a different method from the invalid old overlay engine, not a mysterious new measurement of an unchanged method.

## 10. Liquidity investigation and the entry filter

We inspected all 1,000 Genesis coins' first recorded swap states. This means the first swap in the saved Genesis observation window, not necessarily the pool's creation or first-ever swap. State reserves are post-transaction snapshots.

Two depth definitions were separated: actual physical SOL-side reserves converted to dollars, and total physical pool value with token reserves marked at the marginal price. Where virtual quote reserves affect marginal price, they affect the token mark but are not themselves physical cash. Total quoted pool value and spendable quote liquidity are not interchangeable.

| Physical SOL-side USD at first recorded swap | Coins |
|---|---:|
| Below $10 | 207 |
| $10–$100 | 204 |
| $100–$1,000 | 29 |
| $1,000–$5,000 | 1 |
| $5,000–$10,000 | 460 |
| $10,000–$20,000 | 94 |
| $20,000+ | 5 |

Physical SOL-side median was about $6,767.34 and minimum about $0.3519. Total physical pool value median was about $15,297.53 and minimum about $0.7037. The population therefore includes many pools far below the assumed minimum of several thousand dollars. Some selected entry states were even thinner than the broad cohort suggests.

For example, the unfiltered $5 equal-coin book closed 211 trades, 143 of which entered at less than $100 physical SOL-side reserves; its median entry reserve was about $6.75. The replay was not assuming all $5 buys occurred in deep pools.

The first-swap total-liquidity bucket analysis of $1 existing-account trades showed most losses in the lowest buckets. Equal-coin below $10 had 13 wins/110 losses and −$54.12; $10–$100 had 203/382 and −$49.75. Unnormalized had 16/125 and −$56.77, and 154/340 and −$49.28 respectively. The $10,000–$20,000 total-value bucket was positive for both. This supported testing a prospective entry floor, while recognizing first-swap buckets differ from actual entry liquidity and deleting recorded losses is not a chronological replay.

The adopted floor was fixed at $1,000 physical SOL-side reserves at both signal and delayed buy arrival. Virtual quote reserves cannot qualify. A buy failing the arrival check is cancelled before submission and does not incur an invented network fee. Each filled entry was checked against the floor. This was one fixed filter, not a liquidity-threshold optimization search.

## 11. Shared settings in the replacement size experiments

All replacement experiments retain the same 1,000 Genesis coins and frozen models. Zeta 1.0 uses its development top-2% cutoff 0.4856208563234133. Equal-coin uses development top-0.5% cutoff 0.43642426752730523; unnormalized uses 0.4137037844122893. These are research policy thresholds, not changes to frozen model files or a deployed live policy.

Buy latency is 0.8641496000036729 seconds and sell latency is 0.9009818556034459 seconds. They are pinned proxies derived from the earlier live session 80319's detection/confirmation measurements, not a guaranteed chain execution time, latency distribution, or p95 bound. Historical timestamps are whole seconds. The replay uses available historical state without reading future states for a fill, but assumes no additional feed delay.

The upper/lower barriers are +20%/−10%, with a 300-second timeout measured from modeled fill. Each buy is checked against a 1% minimum-output tolerance relative to its quote. This tolerance includes movement over the delay and quote/fill differences; it does not mean a $1 order necessarily moves the pool by 1%. Sell minimum output is zero in these simulations. A modeled stop can therefore still execute well below −10%.

Integer AMM charges use each recorded pool state's LP, protocol, creator, and cashback fee components. Submitted buys/sells are charged 10,000 lamports per modeled transaction; failed slippage buys can incur submission fees. Unsent liquidity cancellations or unavailable quotes do not automatically pay a fee. Cashback accrual is separately reported, unclaimed, and not reinvested or silently added to cash PnL.

Initial funding and acquisition cap are both fixed for each book. Cash is shared across all coins within that book; different model/scenario books do not share money. Pending orders reserve capacity, as do open positions. A $10 ticket with a $1,000 acquisition cap admits at most 100 pending/open lots; a $50 ticket with the same cap admits at most 20. Profit does not silently increase the fixed acquisition cap.

Historical entry-day SOL/USD FX is used for each trade's USD PnL. Initial funding uses the recorded initial FX (105.07 USD/SOL in the inspected books). Other Genesis days use their saved daily rates, including 101.95. Summed USD trade PnL therefore need not equal total net SOL multiplied by one common exchange rate. These are historical conversions, not current quotes.

Drawdown is computed from the cash/deposit/open-cost book, with holdings at acquisition cost. It is not executable liquidation equity or an unrealized mark-to-market risk estimate. Position-level tails can remain severe even in a positive total book.

## 12. Account deposits and live fee reconciliation

“Existing accounts” means the simulation assumes token accounts are already available and charges no new account deposit. It does not assert that all such accounts actually existed for our wallet or that creating them is free. “Standard ATA” charges 2,039,280 lamports per new coin account, about 0.00203928 SOL, approximately $0.21 at 105.07 USD/SOL.

The deposit is refundable capital, not an AMM fee or an immediate PnL loss. It lowers available cash and changes which trades can be admitted. The current standard-ATA replay does not implement account-close refunds, so it must not be described as realistic managed cleanup. It can be materially conservative or distort the admission path.

The user correctly challenged leaving deposits locked forever. A real cleanup scheme would need zero token balance, no pending orders requiring that account, explicit close timing and network fees, and recreation cost if another entry occurs later. A coin can have multiple lots, so finishing one trade is not necessarily permission to close its account. No live account closing or refund implementation is claimed here.

The preserved live fee audit examined 989 of 1,000 requested receipts and decoded all 897 successful swaps. Eleven absent/non-landed failed receipts were ledgered at zero fee. Successful swap fees must be read from actual event/transaction fields, not inferred from the amount of capital or multiplied twice.

The live audit found roughly 1.05–1.25% per-side pool charges in common cases, with rare approximately 0.3% cases; observed round-trip drag was around 2.25–2.48%, plus network fees. These historical rates are not assumed universal for every Genesis state. Buyback/holder reward allocations are subdivisions, not additional fees on top of a fee already counted. A pool's cumulative creator-fee balance is not the per-trade creator fee. Earlier gross/net BuyEvent field interpretation was corrected using the preserved event evidence.

If winners average W, losses have positive magnitude L, and additional not-yet-included cost is c, EV = pW − (1−p)L − c; break-even p = (L+c)/(W+L). If W and L are already fully net, c must not count those costs again. Precision is not substituted for p unless it is actually the relevant realized win rate. The earlier illustrative +18.98%/−11.59% pair was not a universal payoff bound or a substitute for each replay's measured winner/loser distribution.

## 13. What the size comparisons showed

The replacement engine without a liquidity floor was negative. Adding the fixed physical-reserve filter made both Zeta 3.0 variants positive in existing-account books at $1/$100 and $5/$500, while Zeta 1.0 remained negative. At $10/$1,000, equal-coin returned +$836.81 and unnormalized +$372.22 in the existing-account scenarios. Both used the same fee/latency approximation and at most 100 pending/open positions.

Holding bankroll/cap at $1,000 while increasing ticket size reduced maximum concurrent positions to 50, 33, 25, and 20 for $20, $30, $40, and $50. Equal-coin's PnL became +$360.37, −$247.41, −$723.53, and −$946.16. Unnormalized was negative at all four sizes. This combined size effects with funding and admission restrictions; it was not a pure slippage experiment.

Scaling bankroll and acquisition cap proportionally to 100 tickets restored positive existing-account PnL for both variants at all four sizes. Equal-coin produced +$1,518.15, +$2,158.38, +$2,543.12, and +$2,910.86 on $2,000/$3,000/$4,000/$5,000 starting funding. Unnormalized produced +$592.87, +$680.83, +$430.28, and +$92.64.

Equal-coin therefore leads this particular latest comparison, but its total-bankroll returns decline from 75.91% to 71.95%, 63.58%, and 58.22% as size rises. Unnormalized declines much more sharply: 29.64%, 22.69%, 10.76%, and 1.85%. The $10/$1,000 equal-coin return was 83.68%. These are returns over the saved Genesis replay window, not daily/hourly rates or repeatable compounding rates.

The proportional-funding comparison establishes sensitivity to combined cash and acquisition cap. It does not uniquely attribute the remaining decline to slippage: order size also changes fills, triggers, failed buys, and the chronological admissions path. Equal signal counts across sizes do not imply equal filled trades. The detailed ledger below separates signals, closed trades, failures, cash skips, and capacity skips.

Profit concentration remains relevant. The latest saved sensitivity removing the five largest recorded profitable-coin contributions turns the $10 equal-coin +$836.81 book into −$597.63, and the $20 equal-coin +$1,518.15 book into −$1,335.68. This is arithmetic removal of recorded contributions, not a rerun excluding those coins or proof that one coin rescued the strategy. It nevertheless shows that trade-level win rate and broad coin counts alone do not establish robust dollar profitability. Earlier concentration statements from the invalid overlay engine cannot settle concentration in the replacement engine.

## 14. Evidence-backed conclusions and open questions

Downside weighting reduced severe price-proxy tails in the retained evaluation, while classification metrics did not uniformly improve. The latest filtered replay favors equal-coin economically under its assumptions. Neither statement proves a hard stop-loss cap, fresh-cohort generalization, or live profitability.

The largest change from the first replacement replay to positive books was the fixed liquidity admission rule. Because that rule changes the entire chronological book, its benefit should be assessed through the filtered replay rather than subtracting old losses. The original overlay defect independently invalidated earlier unresolved-position interpretations.

Latency is included as fixed historical proxies, but real latency tails, feed delay, congestion, route availability, failed exits, MEV/adverse selection, concurrent own-order impact, and account cleanup are not fully modeled. Each is a boundary of the current positive results, not an assertion that the strategy necessarily fails.

We have not measured the original tuning improvement sufficiently in this document to claim that new tuning will fix remaining economics. We have not run fresh folds or optimized features for Zeta 3.0. Cost-sensitive weighting is an experiment on the existing signal, and liquidity filtering is an execution admission policy, not a new model target.

No new experiment, live deployment, storage repair, or model change is authorized by this documentation request. A next agent should preserve the frozen artifacts, keep external storage untouched, separate the two replay engines, and use a genuinely fresh confirmation design before describing an explored policy as validated.

## 15. Artifact map for continuation

Canonical repository: `/Users/ibrahim/anon_code/kill_trenches`. All paths below are relative to that repository unless given as absolute. The files are local; share the relevant reports separately with an off-device agent.

| Purpose | Path |
|---|---|
| Workspace rules | `zeta/AGENTS.md` |
| Zeta 3.0 methodology and experiment chronology | `zeta/research/downside_v3/README.md` |
| Fixed original model | `zeta/generated/zeta_tune_20261004_v1/model.txt` |
| Original incomplete preparation | `zeta/generated/zeta_3_20261009_v1/` |
| Final readable preparation pass/pending identities | `zeta/generated/zeta_3_20261009_v1/progress/skip_unreadable_20261010T015914Z/` |
| Reduced training, protocol, parity, metrics, models | `zeta/generated/zeta_3_20261010_reduced_v1/` |
| Local original Genesis features | `zeta/generated/zeta_unseen_20261004_v1/coins/` |
| Local decoded Genesis tapes | `zeta/generated/genesis_zeta_2_barrier_20261007_v1/tapes/` |
| Earlier Zeta 3.0 Genesis replay | `zeta/generated/genesis_zeta_3_20261010_v1/` |
| Score-band development diagnostic | `zeta/generated/zeta_policy_screen_20261010_v1/` |
| Superseded top-2% replay | `zeta/generated/genesis_top2_20261010_v1/` |
| Superseded cutoff exploration | `zeta/generated/genesis_zeta3_cutoff_sweep_20261010_v1/` |
| Superseded $5/$100 and $5/$500 | `zeta/generated/genesis_size5_20261010_v1/`; `zeta/generated/genesis_size5_bank500_20261010_v1/` |
| Unresolved-overlay audit | `zeta/generated/genesis_unresolved_audit_20261010_v1/REPORT.json` |
| Replacement without liquidity filter | `zeta/generated/genesis_snapshot_compare_20261010_v1/` |
| First-swap depth distribution | `zeta/generated/genesis_first_swap_liquidity_20261010_v1/REPORT.json` |
| First-swap bucket outcomes | `zeta/generated/genesis_snapshot_compare_20261010_v1/FIRST_SWAP_LIQUIDITY_OUTCOMES.json` |
| Fixed $1,000 quote-side floor | `zeta/generated/genesis_snapshot_liquidity1000_20261010_v1/` |
| $10/$1,000 | `zeta/generated/genesis_snapshot_ticket10_bank1000_20261010_v1/` |
| $20/$30/$40/$50 with $1,000 | `zeta/generated/genesis_snapshot_sizes20_50_bank1000_20261010_v1/` |
| $20/$2,000 through $50/$5,000 | `zeta/generated/genesis_snapshot_sizes20_50_scaledbank_20261010_v1/` |
| Live receipt/fee audit | `zeta/execution/evidence/live_fee_audit_20261010/REPORT.json` |
| Storage diagnostics and preserved logs | `zeta/execution/evidence/storage_diagnostic_20261009/` |

For each finished replacement group, inspect root `PROTOCOL.json`, `INPUTS_VERIFIED.json`, `RESULTS.json`, `COMPLETE.json`, and the relevant position/filter verification. Each size subfolder retains `RUN_PROTOCOL.json`, replay kernel source, `replay/results.json`, detailed trade records, and verification output. `COMPLETE.json` means the specified computation finished; it is not a declaration of executable profitability.

Exact runner modules: `reduced_fit.py`, `genesis_simulation.py`, `policy_screen.py`, `genesis_top2.py`, `genesis_cutoff_sweep.py`, `genesis_size5.py`, `genesis_size5_bank500.py`, `unresolved_audit.py`, `genesis_snapshot_compare.py`, `genesis_snapshot_liquidity1000.py`, `genesis_snapshot_ticket10.py`, `genesis_snapshot_sizes20_50.py`, and `genesis_snapshot_scaledbank20_50.py`, under `zeta/research/downside_v3/`.

Historical commands are identifiers for reproducibility, not instructions to launch another run now. The reduced fit used `.venv-ml/bin/python -u -m zeta.research.downside_v3.reduced_fit`. Earlier five-minute monitors verified recorded PIDs and exact task commands before continuation, saved local timestamped snapshots, avoided duplicate jobs, and paused on completion or a missing prerequisite. Old recorded PIDs must not be assumed current after restarts.

## 16. Evidence appendix

The following tables are generated directly from the preserved local JSON reports at document creation. They supplement the narrative with exact denominators and account scenarios. They do not rerun models, simulations, or drive diagnostics.


### A. Model identities and feature order

`zeta/generated/zeta_tune_20261004_v1/model.txt`

SHA-256: `5915222a16d758768367b063dd43480aeb68937482d32057ce6bf267fe7d3f8f`

`zeta/generated/zeta_3_20261010_reduced_v1/equal_coin/model.txt`

SHA-256: `9b95b5ae0fad6f68cfbcbb439202d88b35e30aaed346631449107bf9a98ae0f4`

`zeta/generated/zeta_3_20261010_reduced_v1/unnormalized/model.txt`

SHA-256: `96f189439eff8516b111de654a071b2e947d5ec3d4ef80749c2721eaa2d6609b`

Ordered features:

```text
01. transaction_net_usd_signed_log1p
02. transaction_price_change_log
03. elapsed_since_prior_transaction_log1p
04. quote_reserve_usd_log1p
05. coin_age
06. cumulative_usd_log1p
07. return_since_start_log
08. drawdown
09. is_trade
10. price_age_log1p
11. return_30s_log
12. return_120s_log
13. return_300s_log
14. volume_30s_log1p
15. buy_share_30s
16. volume_120s_log1p
17. buy_share_120s
18. transaction_count_30s_log1p
19. transaction_count_120s_log1p
20. volatility_120s
21. size_vs_prior_mean120
22. volume_rate_vs_prior120
23. transaction_rate_vs_prior120
24. no_prior_activity120
```

### B. Retained evaluation classification

Equal-coin classification from `VALIDATION_REPORT.json`, 963 retained evaluation coins; these are not transaction win rates. Baseline precision in this table is the source of the earlier 55.80% quotation.

| Model | Precision | Recall | F1 | ROC AUC | Average precision |
|---|---:|---:|---:|---:|---:|
| original | 55.80% | 43.25% | 48.73% | 0.7313 | 0.5654 |
| equal_coin | 48.41% | 36.94% | 41.90% | 0.6749 | 0.5013 |
| unnormalized | 46.56% | 39.64% | 42.82% | 0.6720 | 0.4982 |

### C. Matched-count independent price-proxy evaluation

858,722 admitted candidates per model. Independent overlapping candidates; no shared bankroll or executable fill model. Worst 5% is the mean of the worst 5% recorded proxy returns.

| Model | Mean proxy net return | Proxy win rate | Average winner | Average loser | Worst 5% mean | Below −20% | Below −50% |
|---|---:|---:|---:|---:|---:|---:|---:|
| original | 2.63% | 43.36% | 25.87% | -15.17% | -46.31% | 10.49% | 1.37% |
| equal_coin | 1.47% | 39.86% | 21.07% | -11.51% | -29.71% | 4.06% | 0.36% |
| unnormalized | 2.70% | 38.90% | 24.80% | -11.37% | -29.01% | 3.83% | 0.33% |

### D. Pending/excluded coins by day

From the final preparation `PENDING.json`. Every listed coin is excluded from the reduced fit; no synthetic replacement.

| Split | Day | Excluded coins |
|---|---|---:|
| evaluation | 2026-08-25 | 3 |
| evaluation | 2026-08-27 | 6 |
| evaluation | 2026-08-28 | 28 |
| selection | 2026-08-22 | 22 |
| selection | 2026-08-23 | 10 |
| train | 2026-08-10 | 2 |
| train | 2026-08-11 | 1 |
| train | 2026-08-12 | 2 |
| train | 2026-08-13 | 2 |
| train | 2026-08-17 | 1 |

Blocked shard policy identities:

```text
rl_continuous_primary_first12h_20260908T155907Z_20260810_p008
rl_continuous_primary_first12h_20260908T155907Z_20260811_p001
rl_continuous_primary_first12h_20260908T155907Z_20260812_p006
rl_continuous_primary_first12h_20260908T155907Z_20260813_p002
rl_continuous_primary_first12h_20260908T155907Z_20260813_p003
rl_continuous_primary_first12h_20260908T155907Z_20260817_p011
rl_continuous_primary_first12h_20260908T155907Z_20260822_p009
rl_continuous_primary_first12h_20260908T155907Z_20260823_p006
rl_continuous_primary_first12h_20260908T155907Z_20260825_p010
rl_continuous_primary_first12h_20260908T155907Z_20260827_p008
rl_continuous_primary_first12h_20260908T155907Z_20260828_p007
```

The common prefix identifies the preserved acquisition campaign. A blocked shard is not proof that every byte in it is corrupt. Known payload/header integrity failures are retained separately from OS EIO failures. In particular, Aug 25 p010 recorded `invalid shard record magic`; other entries recorded EIO or were skipped because their shard was already blocked.

### E. Replacement without liquidity floor

Source: `zeta/generated/genesis_snapshot_compare_20261010_v1/`. `existing` means existing-account assumption; `ATA` means standard deposit without close refunds. USD is net realized cash PnL at entry-day FX; SOL is net realized SOL. Cashback accrual is excluded. All are historical-snapshot approximations.

#### ticket1_bank100

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | -89.89 | -0.855513 | 1,354 | 32.64% | +35.71% | -27.10% | 22.57 | 0.957782 |
| original / existing | -99.19 | -0.944033 | 1,472 | 32.68% | +34.90% | -26.89% | 21.71 | 1.046302 |
| equal_coin / ATA | -54.62 | -0.527095 | 897 | 38.91% | +44.35% | -38.14% | 53.87 | 0.527095 |
| equal_coin / existing | -97.52 | -0.946491 | 1,510 | 40.07% | +37.58% | -35.83% | 54.55 | 0.946491 |
| unnormalized / ATA | -72.92 | -0.694044 | 607 | 31.14% | +49.38% | -39.70% | 52.73 | 0.705181 |
| unnormalized / existing | -98.07 | -0.942727 | 1,137 | 37.47% | +41.53% | -38.60% | 48.24 | 0.953864 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | 74,718 | 538 | 72,814 | 0 | 0 | 0.087689 | 0.032460 | 0 |
| original / existing | 74,718 | 574 | 72,672 | 0 | 0 | 0.000000 | 0.035180 | 0 |
| equal_coin / ATA | 12,841 | 398 | 11,515 | 0 | 0 | 0.416013 | 0.021920 | 0 |
| equal_coin / existing | 12,841 | 599 | 10,732 | 0 | 0 | 0.000000 | 0.036190 | 0 |
| unnormalized / ATA | 9,936 | 292 | 9,017 | 0 | 0 | 0.248792 | 0.015060 | 0 |
| unnormalized / existing | 9,936 | 497 | 8,302 | 0 | 0 | 0.000000 | 0.027710 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

#### ticket5_bank500

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | -494.16 | -4.703156 | 372 | 19.89% | +40.28% | -43.16% | 15.81 | 4.793928 |
| original / existing | -496.84 | -4.728679 | 377 | 20.16% | +39.26% | -42.92% | 15.68 | 4.819451 |
| equal_coin / ATA | -484.44 | -4.610597 | 206 | 15.53% | +22.43% | -59.79% | 59.61 | 4.610597 |
| equal_coin / existing | -498.31 | -4.742628 | 211 | 15.64% | +22.05% | -60.07% | 59.73 | 4.742628 |
| unnormalized / ATA | -485.83 | -4.623898 | 234 | 10.68% | +25.08% | -49.48% | 42.55 | 4.623898 |
| unnormalized / existing | -496.75 | -4.727760 | 238 | 10.50% | +25.08% | -49.58% | 42.27 | 4.727760 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | 74,718 | 136 | 74,203 | 0 | 0 | 0.026511 | 0.008800 | 0 |
| original / existing | 74,718 | 136 | 74,205 | 0 | 0 | 0.000000 | 0.008900 | 0 |
| equal_coin / ATA | 12,841 | 99 | 12,531 | 0 | 0 | 0.128475 | 0.005110 | 0 |
| equal_coin / existing | 12,841 | 99 | 12,531 | 0 | 0 | 0.000000 | 0.005210 | 0 |
| unnormalized / ATA | 9,936 | 100 | 9,600 | 0 | 0 | 0.110121 | 0.005680 | 0 |
| unnormalized / existing | 9,936 | 100 | 9,598 | 0 | 0 | 0.000000 | 0.005760 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

### F. Fixed $1,000 physical SOL-side entry floor

Source: `zeta/generated/genesis_snapshot_liquidity1000_20261010_v1/`. `existing` means existing-account assumption; `ATA` means standard deposit without close refunds. USD is net realized cash PnL at entry-day FX; SOL is net realized SOL. Cashback accrual is excluded. All are historical-snapshot approximations.

#### ticket1_bank100

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | -77.19 | -0.734684 | 2,753 | 36.03% | +21.86% | -16.62% | 35.69 | 0.750027 |
| original / existing | -97.63 | -0.943067 | 5,779 | 37.13% | +23.25% | -16.34% | 36.40 | 0.958727 |
| equal_coin / ATA | +0.87 | +0.027177 | 1,970 | 51.78% | +21.77% | -23.25% | 72.05 | 0.942574 |
| equal_coin / existing | +76.52 | +0.783034 | 2,574 | 58.12% | +21.15% | -22.22% | 71.35 | 1.023848 |
| unnormalized / ATA | -30.34 | -0.285242 | 1,873 | 49.55% | +21.48% | -24.27% | 60.62 | 0.823996 |
| unnormalized / existing | +34.46 | +0.363520 | 2,454 | 55.75% | +20.69% | -22.85% | 59.16 | 0.876741 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | 74,718 | 1,272 | 44,275 | 0 | 26,375 | 0.208007 | 0.067780 | 0 |
| original / existing | 74,718 | 2,679 | 39,873 | 0 | 26,375 | 0.000000 | 0.142370 | 0 |
| equal_coin / ATA | 12,841 | 289 | 7,242 | 627 | 2,696 | 0.371149 | 0.042290 | 0 |
| equal_coin / existing | 12,841 | 349 | 5,741 | 1,481 | 2,696 | 0.000000 | 0.054970 | 0 |
| unnormalized / ATA | 9,936 | 375 | 4,458 | 0 | 3,209 | 0.413974 | 0.041210 | 0 |
| unnormalized / existing | 9,936 | 414 | 3,570 | 289 | 3,209 | 0.000000 | 0.053220 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

#### ticket5_bank500

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | -448.21 | -4.334572 | 5,744 | 37.00% | +23.41% | -16.21% | 36.34 | 4.412838 |
| original / existing | -487.52 | -4.714886 | 5,874 | 36.87% | +23.31% | -16.23% | 36.43 | 4.794828 |
| equal_coin / ATA | +380.30 | +3.893099 | 2,503 | 57.85% | +21.48% | -22.26% | 73.34 | 5.001075 |
| equal_coin / existing | +433.93 | +4.425924 | 2,597 | 58.30% | +21.52% | -22.07% | 72.33 | 5.116563 |
| unnormalized / ATA | +158.50 | +1.674540 | 2,377 | 55.49% | +20.82% | -22.96% | 59.78 | 4.304225 |
| unnormalized / existing | +198.92 | +2.081866 | 2,472 | 55.83% | +20.85% | -22.69% | 59.05 | 4.384156 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | 74,718 | 2,687 | 39,841 | 0 | 26,375 | 0.377267 | 0.141750 | 0 |
| original / existing | 74,718 | 2,712 | 39,745 | 0 | 26,375 | 0.000000 | 0.144600 | 0 |
| equal_coin / ATA | 12,841 | 349 | 5,940 | 1,336 | 2,696 | 0.371149 | 0.053550 | 0 |
| equal_coin / existing | 12,841 | 349 | 5,718 | 1,481 | 2,696 | 0.000000 | 0.055430 | 0 |
| unnormalized / ATA | 9,936 | 410 | 3,918 | 0 | 3,209 | 0.413974 | 0.051640 | 0 |
| unnormalized / existing | 9,936 | 417 | 3,549 | 289 | 3,209 | 0.000000 | 0.053610 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

### G. $10 tickets / $1,000 bankroll, fixed floor

Source: `zeta/generated/genesis_snapshot_ticket10_bank1000_20261010_v1/`. `existing` means existing-account assumption; `ATA` means standard deposit without close refunds. USD is net realized cash PnL at entry-day FX; SOL is net realized SOL. Cashback accrual is excluded. All are historical-snapshot approximations.

#### ticket10_bank1000

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | -936.68 | -9.051453 | 5,730 | 36.96% | +23.29% | -16.24% | 36.24 | 9.214192 |
| original / existing | -975.80 | -9.425921 | 5,795 | 36.95% | +23.19% | -16.25% | 36.38 | 9.591888 |
| equal_coin / ATA | +758.96 | +7.773824 | 2,521 | 57.87% | +21.41% | -22.26% | 73.24 | 10.084516 |
| equal_coin / existing | +836.81 | +8.544312 | 2,586 | 58.20% | +21.46% | -22.13% | 72.36 | 10.229451 |
| unnormalized / ATA | +331.84 | +3.501126 | 2,405 | 55.72% | +20.72% | -22.96% | 59.51 | 8.699692 |
| unnormalized / existing | +372.22 | +3.910197 | 2,462 | 55.77% | +20.78% | -22.78% | 59.08 | 8.756158 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | 74,718 | 2,687 | 39,855 | 0 | 26,375 | 0.377267 | 0.141470 | 0 |
| original / existing | 74,718 | 2,690 | 39,846 | 0 | 26,375 | 0.000000 | 0.142800 | 0 |
| equal_coin / ATA | 12,841 | 349 | 5,777 | 1,481 | 2,696 | 0.371149 | 0.053910 | 0 |
| equal_coin / existing | 12,841 | 349 | 5,729 | 1,481 | 2,696 | 0.000000 | 0.055210 | 0 |
| unnormalized / ATA | 9,936 | 410 | 3,890 | 0 | 3,209 | 0.413974 | 0.052200 | 0 |
| unnormalized / existing | 9,936 | 415 | 3,561 | 289 | 3,209 | 0.000000 | 0.053390 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

### H. $20–$50 with fixed $1,000 bankroll, fixed floor

Source: `zeta/generated/genesis_snapshot_sizes20_50_bank1000_20261010_v1/`. `existing` means existing-account assumption; `ATA` means standard deposit without close refunds. USD is net realized cash PnL at entry-day FX; SOL is net realized SOL. Cashback accrual is excluded. All are historical-snapshot approximations.

#### ticket20_bank1000

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | -971.47 | -9.245947 | 1,058 | 35.07% | +21.31% | -18.57% | 27.16 | 9.566547 |
| original / existing | -982.40 | -9.349955 | 1,064 | 35.06% | +21.15% | -18.52% | 27.24 | 9.676390 |
| equal_coin / ATA | +58.47 | +0.829143 | 1,486 | 48.05% | +21.46% | -19.47% | 66.98 | 10.459867 |
| equal_coin / existing | +360.37 | +3.825330 | 1,628 | 49.82% | +21.47% | -19.10% | 66.82 | 10.725543 |
| unnormalized / ATA | -385.06 | -3.589030 | 1,577 | 47.88% | +21.23% | -21.84% | 56.78 | 9.453794 |
| unnormalized / existing | -102.55 | -0.766821 | 1,710 | 49.82% | +21.07% | -21.51% | 57.53 | 8.974263 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | 74,718 | 525 | 46,748 | 0 | 26,375 | 0.093807 | 0.026410 | 0 |
| original / existing | 74,718 | 525 | 46,753 | 0 | 26,375 | 0.000000 | 0.026530 | 0 |
| equal_coin / ATA | 12,841 | 264 | 7,510 | 868 | 2,696 | 0.369110 | 0.032360 | 0 |
| equal_coin / existing | 12,841 | 282 | 7,285 | 950 | 2,696 | 0.000000 | 0.035380 | 0 |
| unnormalized / ATA | 9,936 | 346 | 4,676 | 107 | 3,209 | 0.413974 | 0.035000 | 0 |
| unnormalized / existing | 9,936 | 364 | 4,546 | 107 | 3,209 | 0.000000 | 0.037840 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

#### ticket30_bank1000

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | -982.13 | -9.347385 | 522 | 31.80% | +20.93% | -18.95% | 25.60 | 9.836056 |
| original / existing | -982.35 | -9.349457 | 526 | 31.94% | +20.69% | -18.85% | 25.52 | 9.845917 |
| equal_coin / ATA | -576.28 | -5.453386 | 940 | 42.34% | +21.66% | -19.45% | 59.37 | 10.437001 |
| equal_coin / existing | -247.41 | -2.192635 | 1,088 | 44.58% | +21.65% | -18.78% | 59.98 | 11.031693 |
| unnormalized / ATA | -924.68 | -8.894318 | 755 | 41.99% | +22.10% | -23.03% | 58.83 | 9.898019 |
| unnormalized / existing | -960.14 | -9.224065 | 852 | 40.61% | +22.21% | -21.51% | 55.68 | 10.227766 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | 74,718 | 219 | 47,596 | 0 | 26,375 | 0.034668 | 0.012630 | 0 |
| original / existing | 74,718 | 219 | 47,598 | 0 | 26,375 | 0.000000 | 0.012710 | 0 |
| equal_coin / ATA | 12,841 | 219 | 8,195 | 774 | 2,696 | 0.369110 | 0.020990 | 0 |
| equal_coin / existing | 12,841 | 236 | 7,835 | 986 | 2,696 | 0.000000 | 0.024120 | 0 |
| unnormalized / ATA | 9,936 | 246 | 5,707 | 0 | 3,209 | 0.354835 | 0.017560 | 0 |
| unnormalized / existing | 9,936 | 263 | 5,612 | 0 | 3,209 | 0.000000 | 0.019670 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

#### ticket40_bank1000

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | -963.36 | -9.168722 | 465 | 33.55% | +20.61% | -18.20% | 24.84 | 9.810597 |
| original / existing | -974.56 | -9.275361 | 470 | 33.62% | +20.37% | -18.12% | 24.14 | 9.926325 |
| equal_coin / ATA | -910.88 | -8.767729 | 600 | 40.17% | +21.73% | -20.93% | 59.40 | 10.076699 |
| equal_coin / existing | -723.53 | -6.909124 | 804 | 41.29% | +21.77% | -19.15% | 55.25 | 11.126170 |
| unnormalized / ATA | -925.85 | -8.908972 | 503 | 38.37% | +21.71% | -20.98% | 55.44 | 10.231043 |
| unnormalized / existing | -952.73 | -9.143191 | 520 | 38.08% | +22.18% | -21.03% | 55.10 | 10.465262 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | 74,718 | 198 | 47,674 | 0 | 26,375 | 0.034668 | 0.011280 | 0 |
| original / existing | 74,718 | 197 | 47,676 | 0 | 26,375 | 0.000000 | 0.011370 | 0 |
| equal_coin / ATA | 12,841 | 151 | 8,582 | 798 | 2,696 | 0.352795 | 0.013510 | 0 |
| equal_coin / existing | 12,841 | 200 | 8,343 | 798 | 2,696 | 0.000000 | 0.018080 | 0 |
| unnormalized / ATA | 9,936 | 194 | 6,014 | 0 | 3,209 | 0.234517 | 0.012000 | 0 |
| unnormalized / existing | 9,936 | 197 | 6,010 | 0 | 3,209 | 0.000000 | 0.012370 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

#### ticket50_bank1000

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | -970.55 | -9.237128 | 414 | 35.75% | +20.14% | -18.50% | 24.40 | 10.019532 |
| original / existing | -981.63 | -9.342591 | 418 | 35.89% | +19.88% | -18.45% | 24.17 | 10.134735 |
| equal_coin / ATA | -917.55 | -8.816229 | 404 | 39.36% | +21.60% | -21.51% | 59.42 | 9.562482 |
| equal_coin / existing | -946.16 | -9.087493 | 415 | 39.76% | +21.53% | -21.78% | 58.98 | 9.733033 |
| unnormalized / ATA | -916.96 | -8.807690 | 411 | 37.23% | +21.33% | -19.75% | 57.05 | 10.440041 |
| unnormalized / existing | -945.02 | -9.047269 | 430 | 37.21% | +21.93% | -19.99% | 56.27 | 10.679619 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| original / ATA | 74,718 | 180 | 47,743 | 0 | 26,375 | 0.034668 | 0.010080 | 0 |
| original / existing | 74,718 | 185 | 47,740 | 0 | 26,375 | 0.000000 | 0.010210 | 0 |
| equal_coin / ATA | 12,841 | 117 | 9,617 | 0 | 2,696 | 0.258989 | 0.009250 | 0 |
| equal_coin / existing | 12,841 | 117 | 9,613 | 0 | 2,696 | 0.000000 | 0.009470 | 0 |
| unnormalized / ATA | 9,936 | 162 | 6,138 | 0 | 3,209 | 0.228399 | 0.009840 | 0 |
| unnormalized / existing | 9,936 | 162 | 6,135 | 0 | 3,209 | 0.000000 | 0.010220 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

### I. $20–$50 with proportional bankroll, fixed floor

Source: `zeta/generated/genesis_snapshot_sizes20_50_scaledbank_20261010_v1/`. `existing` means existing-account assumption; `ATA` means standard deposit without close refunds. USD is net realized cash PnL at entry-day FX; SOL is net realized SOL. Cashback accrual is excluded. All are historical-snapshot approximations.

#### ticket20_bank2000

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| equal_coin / ATA | +1,374.11 | +14.121933 | 2,517 | 57.33% | +21.36% | -22.30% | 73.34 | 20.200918 |
| equal_coin / existing | +1,518.15 | +15.546165 | 2,572 | 57.66% | +21.42% | -22.20% | 72.66 | 20.457463 |
| unnormalized / ATA | +515.47 | +5.538768 | 2,395 | 55.11% | +20.67% | -22.98% | 59.76 | 17.525507 |
| unnormalized / existing | +592.87 | +6.321005 | 2,443 | 55.22% | +20.73% | -22.85% | 59.40 | 17.385619 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| equal_coin / ATA | 12,841 | 349 | 5,926 | 1,336 | 2,696 | 0.371149 | 0.053830 | 0 |
| equal_coin / existing | 12,841 | 349 | 5,743 | 1,481 | 2,696 | 0.000000 | 0.054930 | 0 |
| unnormalized / ATA | 9,936 | 410 | 3,900 | 0 | 3,209 | 0.413974 | 0.052000 | 0 |
| unnormalized / existing | 9,936 | 413 | 3,582 | 289 | 3,209 | 0.000000 | 0.052990 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

#### ticket30_bank3000

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| equal_coin / ATA | +1,937.27 | +19.959188 | 2,501 | 57.18% | +21.24% | -22.32% | 73.29 | 30.343142 |
| equal_coin / existing | +2,158.38 | +22.144344 | 2,554 | 57.56% | +21.30% | -22.24% | 72.81 | 30.650635 |
| unnormalized / ATA | +627.01 | +6.863567 | 2,375 | 54.86% | +20.58% | -23.06% | 60.00 | 26.571013 |
| unnormalized / existing | +680.83 | +7.416625 | 2,411 | 54.79% | +20.65% | -22.94% | 59.69 | 26.259097 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| equal_coin / ATA | 12,841 | 349 | 5,942 | 1,336 | 2,696 | 0.371149 | 0.053510 | 0 |
| equal_coin / existing | 12,841 | 349 | 5,761 | 1,481 | 2,696 | 0.000000 | 0.054570 | 0 |
| unnormalized / ATA | 9,936 | 410 | 3,920 | 0 | 3,209 | 0.413974 | 0.051600 | 0 |
| unnormalized / existing | 9,936 | 410 | 3,906 | 0 | 3,209 | 0.000000 | 0.052320 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

#### ticket40_bank4000

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| equal_coin / ATA | +2,246.93 | +23.275068 | 2,475 | 56.81% | +21.08% | -22.47% | 73.23 | 40.452746 |
| equal_coin / existing | +2,543.12 | +26.203933 | 2,529 | 57.22% | +21.14% | -22.39% | 72.72 | 40.871251 |
| unnormalized / ATA | +326.65 | +4.089671 | 2,331 | 53.97% | +20.41% | -23.17% | 60.63 | 35.885216 |
| unnormalized / existing | +430.28 | +5.143918 | 2,368 | 54.01% | +20.49% | -23.07% | 60.35 | 35.435700 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| equal_coin / ATA | 12,841 | 349 | 6,401 | 903 | 2,696 | 0.371149 | 0.052990 | 0 |
| equal_coin / existing | 12,841 | 349 | 5,931 | 1,336 | 2,696 | 0.000000 | 0.054070 | 0 |
| unnormalized / ATA | 9,936 | 410 | 3,964 | 0 | 3,209 | 0.413974 | 0.050720 | 0 |
| unnormalized / existing | 9,936 | 410 | 3,949 | 0 | 3,209 | 0.000000 | 0.051460 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

#### ticket50_bank5000

| Model / accounts | Net USD | Net SOL | Closed trades | Win rate | Avg winner | Avg loser | Hold (s) | Cost-book drawdown (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| equal_coin / ATA | +2,405.17 | +25.088741 | 2,445 | 56.36% | +21.00% | -22.61% | 73.37 | 50.701934 |
| equal_coin / existing | +2,910.86 | +30.096101 | 2,510 | 57.05% | +21.03% | -22.54% | 72.77 | 51.034515 |
| unnormalized / ATA | -15.63 | +0.905680 | 2,294 | 53.14% | +20.48% | -23.25% | 61.13 | 45.263303 |
| unnormalized / existing | +92.64 | +2.012245 | 2,329 | 53.16% | +20.56% | -23.16% | 60.85 | 44.741422 |

| Model / accounts | Signals | Failed buys | Cash skips | Capacity skips | Low-liquidity signal skips | Deposits (SOL) | Network fees (SOL) | Unresolved |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| equal_coin / ATA | 12,841 | 349 | 6,431 | 903 | 2,696 | 0.371149 | 0.052390 | 0 |
| equal_coin / existing | 12,841 | 349 | 5,969 | 1,317 | 2,696 | 0.000000 | 0.053690 | 0 |
| unnormalized / ATA | 9,936 | 408 | 4,003 | 0 | 3,209 | 0.413974 | 0.049960 | 0 |
| unnormalized / existing | 9,936 | 409 | 3,989 | 0 | 3,209 | 0.000000 | 0.050670 | 0 |

Counts describe this exact chronological path. Displayed skip categories are selected counters, not an exhaustive mutually exclusive signal reconciliation; account setup failures and arrival cancellations are retained in the full JSON.

### J. Verification and safe handoff

The appendix contains 70 replacement replay books across the five groups above. It was generated by reading local JSON only. Model SHA-256 values were recomputed from the local model files; the simulations were not rerun for this document.

For more detail, preserve raw trade ledgers and protocol/kernel hashes rather than relying only on rounded tables. Do not merge superseded overlay results with these snapshot results. Do not infer current process state or current disk health from a historical completion record. The latest instruction remains: no external drive access.


### K. Superseded overlay-engine history

These numbers document what was previously reported and why discussion changed. They are **not reliable counterfactual PnL**. The shared-overlay defect and one-shot exit handling affect the path and later admissions. The replacement experiments in E–I are separate and supersede these interpretations.

#### genesis_zeta_2_barrier_20261007_v1

| Book | Old net USD | Closed | Win rate | Avg winner | Avg loser | Unresolved |
|---|---:|---:|---:|---:|---:|---:|
| zeta_2_1_standard_ata | -78.79 | 5,446 | 37.51% | +24.03% | -16.66% | 11 |
| zeta_2_1_existing_accounts | -83.07 | 13,436 | 37.75% | +25.56% | -16.40% | 16 |
| zeta_2_2_standard_ata | -44.46 | 9,601 | 30.71% | +31.54% | -14.57% | 23 |
| zeta_2_2_existing_accounts | -49.10 | 24,202 | 30.77% | +31.05% | -14.03% | 43 |

#### genesis_zeta_3_20261010_v1

| Book | Old net USD | Closed | Win rate | Avg winner | Avg loser | Unresolved |
|---|---:|---:|---:|---:|---:|---:|
| equal_coin_standard_ata | -93.46 | 3,354 | 28.86% | +20.98% | -12.38% | 1 |
| equal_coin_existing_accounts | -98.03 | 3,520 | 29.09% | +20.71% | -12.37% | 1 |
| unnormalized_standard_ata | -94.59 | 4,160 | 30.63% | +18.87% | -11.55% | 1 |
| unnormalized_existing_accounts | -98.07 | 4,226 | 30.43% | +18.98% | -11.59% | 1 |

#### genesis_top2_20261010_v1

| Book | Old net USD | Closed | Win rate | Avg winner | Avg loser | Unresolved |
|---|---:|---:|---:|---:|---:|---:|
| original_standard_ata | +296.53 | 6,980 | 42.12% | +45.99% | -26.04% | 100 |
| original_existing_accounts | +320.65 | 6,009 | 43.14% | +47.79% | -26.78% | 100 |
| equal_coin_standard_ata | -10.95 | 5,579 | 33.16% | +32.37% | -16.29% | 32 |
| equal_coin_existing_accounts | -64.30 | 7,709 | 31.87% | +30.83% | -15.59% | 34 |
| unnormalized_standard_ata | -74.03 | 2,849 | 31.66% | +25.74% | -15.69% | 7 |
| unnormalized_existing_accounts | -70.78 | 8,587 | 33.00% | +29.01% | -15.46% | 28 |

#### genesis_size5_20261010_v1

| Book | Old net USD | Closed | Win rate | Avg winner | Avg loser | Unresolved |
|---|---:|---:|---:|---:|---:|---:|
| original_standard_ata | +63.42 | 414 | 40.34% | +48.37% | -27.55% | 20 |
| original_existing_accounts | +16.24 | 728 | 39.29% | +40.38% | -25.38% | 20 |
| equal_coin_standard_ata | -44.69 | 119 | 33.61% | +29.64% | -26.30% | 8 |
| equal_coin_existing_accounts | -45.96 | 118 | 33.05% | +29.70% | -26.28% | 10 |
| unnormalized_standard_ata | -51.63 | 158 | 33.54% | +28.05% | -23.98% | 7 |
| unnormalized_existing_accounts | -57.02 | 157 | 32.48% | +28.47% | -24.44% | 8 |

#### genesis_size5_bank500_20261010_v1

| Book | Old net USD | Closed | Win rate | Avg winner | Avg loser | Unresolved |
|---|---:|---:|---:|---:|---:|---:|
| original_standard_ata | -194.06 | 1,994 | 36.56% | +41.49% | -26.96% | 57 |
| original_existing_accounts | -210.14 | 2,086 | 36.58% | +41.01% | -26.81% | 57 |
| equal_coin_standard_ata | +324.87 | 2,445 | 45.69% | +34.64% | -24.22% | 100 |
| equal_coin_existing_accounts | +323.74 | 2,279 | 47.17% | +34.71% | -25.59% | 100 |
| unnormalized_standard_ata | +73.23 | 2,119 | 43.89% | +35.52% | -26.53% | 93 |
| unnormalized_existing_accounts | +165.38 | 2,125 | 44.75% | +35.96% | -26.29% | 100 |

#### Superseded Zeta 3.0 cutoff sweep

| Development top fraction | Book | Cutoff | Old net USD | Closed | Win rate | Unresolved |
|---|---|---:|---:|---:|---:|---:|
| 5.0% | equal_coin_standard_ata | 0.236980491446681 | -91.49 | 1,834 | 23.66% | 1 |
| 5.0% | equal_coin_existing_accounts | 0.236980491446681 | -98.20 | 1,916 | 23.33% | 1 |
| 5.0% | unnormalized_standard_ata | 0.217787538800360 | -92.37 | 2,928 | 29.88% | 0 |
| 5.0% | unnormalized_existing_accounts | 0.217787538800360 | -99.02 | 3,165 | 29.98% | 0 |
| 1.0% | equal_coin_standard_ata | 0.321963044485159 | +30.44 | 5,710 | 35.27% | 33 |
| 1.0% | equal_coin_existing_accounts | 0.321963044485159 | +183.12 | 11,385 | 37.43% | 82 |
| 1.0% | unnormalized_standard_ata | 0.298929943725044 | +26.28 | 6,433 | 34.79% | 28 |
| 1.0% | unnormalized_existing_accounts | 0.298929943725044 | +189.57 | 12,256 | 37.70% | 97 |
| 0.5% | equal_coin_standard_ata | 0.436424267527305 | +244.74 | 3,684 | 52.23% | 41 |
| 0.5% | equal_coin_existing_accounts | 0.436424267527305 | +267.82 | 3,759 | 52.62% | 42 |
| 0.5% | unnormalized_standard_ata | 0.413703784412289 | +231.37 | 3,870 | 49.66% | 58 |
| 0.5% | unnormalized_existing_accounts | 0.413703784412289 | +253.44 | 3,927 | 50.14% | 60 |
| 0.1% | equal_coin_standard_ata | 0.668338794786589 | +89.57 | 752 | 61.97% | 16 |
| 0.1% | equal_coin_existing_accounts | 0.668338794786589 | +96.85 | 776 | 62.11% | 16 |
| 0.1% | unnormalized_standard_ata | 0.535796491994561 | +177.43 | 1,500 | 53.07% | 25 |
| 0.1% | unnormalized_existing_accounts | 0.535796491994561 | +182.53 | 1,545 | 53.46% | 25 |

### L. Earlier live-loss observations retained from the conversation

These are the previously quoted live-run summaries supplied in the conversation. Unlike the local replay tables above, this document does not independently recalculate these six rows from receipts. They are historical context for the stop-overshoot concern, not matched-size experiments or evidence assigning every loss to liquidity. A causal liquidity breakdown for these exact live losses remains unresolved.

| Run | Completed trades | Losing trades | Average loser | Median loser | Worst loser |
|---|---:|---:|---:|---:|---:|
| Initial five-minute run | 14 | 3 | −34.77% | −20.88% | −66.10% |
| Five-minute, session 5250 | 26 | 6 | −27.63% | −11.95% | −67.20% |
| Interrupted approximately 33-minute run | 65 | 30 | −34.77% | −28.28% | −99.97% |
| Hour, session 49931 | 107 | 57 | −17.06% | −11.33% | −87.27% |
| $1 five-minute, session 76588 | 1 | 1 | −63.60% | −63.60% | −63.60% |
| Latest 20-minute, session 80319 | 226 | 157 | −18.53% | −15.56% | −80.37% |

These summaries motivated severity-aware learning. They do not establish that the model alone, execution alone, or a particular reserve-depth bucket caused the observed damage. The model chooses opportunities; the execution engine determines admission, actual fills, fee handling, inventory reconciliation, and exit management. Both influence the final return distribution.
