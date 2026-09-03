# Pump.fun Launch-Inventory Attribution Specification

**Status:** revised 2026-09-03 for commercial mass-launch platforms; current
detector is not approved for model input  
**Purpose:** defensively estimate how much launch supply was acquired or remains
controlled by a token operator using bundlers, stealth wallets, and related
serial-launch infrastructure.

**RL v1 output contract:** this attribution system supplies best-estimate point
values for launch operator supply, current remaining operator supply, recent
attributed selling/transfers, and attributed-wallet count. The trading policy
does not receive a confidence score or missingness flag. Attribution evidence
and diagnostics remain internal for auditing. A technical estimation failure
must exclude or repair the affected episode; it must never be converted to a
zero bundle estimate.

This specification is about the tools used by coordinated and sometimes
malicious launch operators. It is not merely a Jito-usage detector. A legitimate
team can use Jito, an independent sniper can land in the creation slot, and a
rug operator can deliberately avoid an obvious one-bundle pattern. The object
we care about is **operator-controlled launch inventory**, with exact Jito bundle
membership retained as one strong source of evidence.

## 1. What the relevant platforms actually do

The primary threat model is not a hobbyist Jito script. It is a serial operator
using commercial deployment platforms such as J7, RapidLaunch, LaunchBlitz, and
Uxento to create many coins, coordinate multiple wallets, bundle or snipe their
own launches, and automate exits.

### 1.1 J7

J7's first-party API documentation exposes the complete pattern directly:

- `multi_deploy` creates up to ten coins from one request;
- `anon_wallets` can be enabled for multi-deploys;
- `bundle_wallets` specifies multiple wallets and their SOL purchase amounts,
  with those wallets buying in the same block as creation;
- `sniper_wallets` specifies multiple wallets, amounts, and individual delays
  after creation;
- `auto_sell` and `auto_sell_wallets` automate exits.

This means one J7-controlled launch may include an atomic bundle cohort plus a
second, delayed sniper cohort. Measuring only same-slot buys will systematically
understate operator inventory.

Sources:

- <https://docs.j7tracker.io/docs/create-token>
- <https://docs.j7tracker.io/docs/create-token/bundle>

### 1.2 RapidLaunch

RapidLaunch's public application documentation and launch interface expose:

- `multi_deploy_count` from zero to ten, with only the first coin bundled;
- `default`, `bundle`, and `snipe` modes;
- selected account sniper wallets;
- Block 0 atomic bundle buys and Block 1-2 sniper buys;
- wallet-specific auto-sells;
- Pump/Bonk supply-transfer configuration.

The important implication is that sibling coins created by one multi-deploy can
have different on-chain launch shapes. Platform and operator linkage must be
modelled across the whole deployment batch, not inferred independently from
each coin's creation slot.

Source: <https://rapidlaunch.io/>

### 1.3 LaunchBlitz

LaunchBlitz's first-party documentation confirms infrastructure for rapid and
automated serial launching:

- tweet-triggered and graph-triggered token creation;
- wallet collections with explicit Dev, Sniper, Bot, and Funding roles;
- generation/import of many wallets;
- SOL dispersion from one source across a wallet group;
- multi-deploy counts in launch requests;
- post-launch position management, supply transfers, and delayed developer
  selling.

Its public Pump.fun API documentation currently shows standard create/buy/sell
requests; it does **not** document enough of the Pump.fun bundle construction to
claim a precise LaunchBlitz-specific atomic signature. We must learn that from
confirmed LaunchBlitz launches instead of guessing.

Sources:

- <https://docs.launchblitz.ai/>
- <https://docs.launchblitz.ai/features/wallets>
- <https://docs.launchblitz.ai/features/mixer>
- <https://docs.launchblitz.ai/api/pump-fun>

### 1.4 Uxento

Uxento's first-party uDev documentation describes:

- selectable multi-wallet sniper and bundler configurations;
- multi-deploy and cross-deploy, including duplicate tokens;
- Multi-Dev, which launches duplicate tokens from different wallets;
- configurable wallet-level purchase amounts;
- millisecond-delay auto-sells;
- an Advanced bypass mode marketed as obscuring association with Uxento;
- very fast feed-, browser-, and tweet-triggered deployment.

The bypass claim is marketing, not proof of invisibility. It does establish that
platform-name detection alone is an adversarial and unstable feature.

Sources:

- <https://www.uxento.io/>
- <https://uxento.gitbook.io/uxento/tools/udev>

### 1.5 Shared mechanics

Across these platforms, the relevant behaviours are:

1. Mass-create coins in a short burst, possibly from anonymous or alternating
   developer wallets.
2. Buy from several designated wallets atomically at creation and/or in the
   first subsequent blocks.
3. Pre-fund those wallets directly, through a dispersion service, or through
   paths intended to obscure their common source.
4. Transfer supply among controlled wallets.
5. Auto-sell quickly or coordinate later exits.
6. Reuse platform transaction templates, fee infrastructure, wallet cohorts,
   metadata, social inputs, images, and funding/sweep paths across launches.

Jito's five-transaction, same-slot, sequential, all-or-nothing limit remains the
mechanical boundary for one Jito bundle. Pump supports creator create-and-buy in
one transaction. Open-source scripts remain useful only as mechanical fixtures;
they are not our primary behavioural model.

Supporting sources:

- Jito: <https://docs.jito.wtf/lowlatencytxnsend/>
- Pump creation:
  <https://github.com/pump-fun/pump-public-docs/blob/main/docs/instructions/COIN_CREATION.md>
- Pump buy:
  <https://github.com/pump-fun/pump-public-docs/blob/main/docs/instructions/BUY.md>
- Cross-launch cohort research: <https://arxiv.org/abs/2607.02795>

Platform claims describe available functionality, not proof that every user is
malicious or that every advertised attribution bypass succeeds.

## 2. The quantities we will calculate

There must not be one field named `bundled_supply_pct`. We will calculate and
retain these distinct quantities:

| Quantity | Meaning | Epistemic status |
|---|---|---|
| `creator_atomic_buy_supply_pct` | Supply bought by the creator in the creation transaction | Exact from chain data |
| `same_transaction_coordinated_supply_pct` | Supply bought by all users whose Pump buys were assembled in the same transaction | Exact coordination within that transaction; operator identity may remain unknown |
| `confirmed_jito_launch_bundle_supply_pct` | Supply bought by transactions belonging to a Jito bundle confirmed from its bundle ID/status | Exact bundle membership when confirmation is available |
| `inferred_jito_launch_bundle_supply_pct` | Supply bought by the strongest reconstructed creation-linked Jito candidate | High-confidence inference, never called confirmed |
| `creation_slot_all_buy_supply_pct` | Supply bought by everyone in the creation slot | Upper bound; includes independent snipers |
| `operator_attributed_launch_supply_pct` | Supply bought near launch by wallets attributed to the creator/operator | Confidence-weighted estimate; can span transactions, slots, or bundles |
| `early_120s_all_buy_supply_pct` | Supply bought by every buyer in the first 120 seconds | Market context only, not a bundle estimate |
| `operator_known_remaining_supply_pct` | Attributed inventory still held by known operator wallets/token accounts at time `t` | Causal lower bound unless wallet graph coverage is proven complete |

Attribution also records `deployment_platform_candidate`, platform-confidence
evidence, `serial_operator_cohort_id`, sibling multi-deploy candidates, and the
number and timing of prior launches attributed to that cohort. Platform usage
is context; operator inventory is still computed from the transactions.

Also store wallet count, transaction count, SOL spent, token amount, current
retention, sold amount, transferred-out amount, and an evidence/confidence
breakdown for every quantity.

## 3. Exact arithmetic

The denominator is the mint's actual token supply at creation, decoded from the
mint/bonding-curve state using the correct Pump program version. Never assume
one billion tokens merely because that has often been Pump's convention.

For each attributed Pump buy, decode raw integer base-token units from the Pump
trade event/instruction and reconcile them with pre/post token balances. Then:

```text
supply_pct = 100 * sum(unique attributed token base units) / creation token supply
```

Deduplicate by signature plus event/instruction ordinal and destination token
account. Amounts are stored as integers and converted only for presentation.
Transfers are not additional buys and must never increase initially acquired
supply.

## 4. Detection pipeline

### 4.1 Decode the launch completely

Locate the real Pump creation transaction and fetch the entire Solana block,
not only transactions returned for the mint address. The full block is required
because a standalone Jito-tip transaction may not mention the mint.

For every transaction in the relevant block, decode:

- absolute transaction index and slot;
- recent blockhash;
- fee payer and every required signer;
- top-level and inner/CPI SOL transfers to the current Jito tip accounts;
- every Pump create and buy event for the mint;
- buyer, destination token account, raw token amount, and quote amount;
- pre/post SOL and token balances;
- account-creation, funding, and transfer edges among participants.

The Jito tip-account list should be retrieved and versioned. A tip may be in a
buy transaction or in its own transaction.

### 4.2 Establish exact coordination inside transactions

All Pump buys for the mint inside the creation transaction are the atomic
creator/launch buy. All buyers inside any one multi-buy transaction are known
to have participated in a transaction whose required signatures were assembled
before submission. This proves transaction-level coordination, though it does
not by itself prove that the creator controlled every private key.

### 4.3 Reconstruct Jito candidates

Starting at the creation transaction, consider ordered contiguous groups of at
most five transactions in the same slot. A strong candidate:

- contains the Pump creation transaction;
- contains one or more Pump buys for the new mint;
- contains a transfer to a recognized Jito tip account, top-level or CPI;
- preserves exact block ordering;
- has compatible recent blockhashes;
- may contain a create-only anchor or a tip-only tail transaction;
- may contain several buyer wallets in each buy transaction.

Shared fee payer, shared signers, direct pre-funding, and identical construction
patterns strengthen the candidate. They are not mandatory because stealth tools
can obscure them.

For a live launch, if a candidate bundle ID can be derived or observed while
Jito status remains queryable, query `getBundleStatuses` and retain the returned
transaction signatures. That upgrades membership from inferred to confirmed.
For older launches without an observed/derivable bundle ID, on-chain adjacency
and tipping remain an inference; Solana blocks do not label transactions with
their private Jito bundle membership forever.

### 4.4 Identify platform and deployment-batch fingerprints

Maintain a versioned catalogue learned from confirmed launches for each
platform. Candidate evidence can include:

- platform/referral text explicitly left in metadata;
- stable fee recipients, service payers, or known platform accounts;
- instruction order, compute-budget settings, account layout, and transaction
  grouping;
- deployment timing and sibling mints created in a tight burst;
- identical or transformed image, description, social URL, and metadata-host
  fingerprints;
- matching bundle/sniper/auto-sell transaction templates.

No single mutable platform signature is authoritative. Platform attribution is
reported with evidence and version because providers can change backends and
bypass modes can deliberately suppress obvious identifiers.

### 4.5 Estimate the broader operator cohort

Build a weighted attribution graph around the creator and launch buyers. Strong
edges include:

- multiple buyers signing the same transaction;
- a common private fee payer;
- direct funding from the creator or a creator-linked staging wallet shortly
  before launch;
- later token/SOL consolidation or sweeping to a common wallet;
- the same wallets repeatedly co-buying early across several launches;
- the same funding and exit topology recurring across a serial launcher's
  tokens.

Weaker edges include similar timing, similar buy sizes, same slot, fresh wallet
age, or funding from the same large CEX/hot wallet. Weak edges may support a
cluster but must not create one by themselves. In particular, a common Binance
or exchange withdrawal wallet is not proof of common control.

The graph produces:

- a conservative high-confidence operator inventory lower bound;
- a broader probable-operator estimate;
- the creation-slot all-buy upper bound;
- the wallets and evidence contributing to each result.

Cross-launch evidence is the centre of the serial-launcher detector, not an
optional enhancement. The graph must connect mints, creators, launch buyers,
funding wallets, sweep destinations, metadata/image/social fingerprints, and
candidate deployment batches. A wallet pair or cohort that repeatedly appears
among the earliest buyers across many tokens is much less likely to be a
coincidental launch neighbour. It still needs calibration because shared bots
and popular independent snipers can also recur.

### 4.6 Track what the cohort does afterward

From the attributed initial owners, follow token accounts causally through the
campaign. Record direct sales, transfers, newly discovered related wallets,
partial consolidation, and remaining balance. Never report transferred-out
tokens as sold unless a swap is observed. Never report tokens outside the known
wallet set as still held by the original cohort.

The initial acquisition is fixed. The live point estimate of remaining
inventory is calculated from the current balances of attributed launch wallets
and any directly traced recipient wallets. Looking only at the original wallets
would undercount inventory moved to another operator-controlled wallet. No
`coverage_complete`, confidence, or missingness field is passed to the RL
policy; the evidence graph remains estimator diagnostics. A technical failure
to complete the required lookup excludes or repairs the episode rather than
substituting zero.

For an older coin resurfaced by Jupiter, do not reconstruct every intervening
trade merely to initialize the policy. Identify the launch-attributed cohort
from the historical launch slot, inspect that cohort's current holdings and
direct token-transfer descendants, and calculate the current remaining point
estimate. In many resurgence campaigns the launch cohort will already have sold
out; that is a legitimate estimated value of zero after checking, not an assumed
zero caused by absent data. Initial bundled supply remains static provenance,
while remaining bundled supply is the live risk input.

## 5. Internal attribution evidence contract

This section governs estimator auditing and is not part of the RL policy input.

Do not compress unrelated evidence into an unexplained score. Each attributed
wallet receives boolean/typed evidence plus a calibrated probability after
validation. Until calibration exists, use tiers:

- **Tier A — confirmed:** observed Jito bundle membership, or creator buy in the
  creation transaction.
- **Tier B — transaction-certain:** buyer co-signed a multi-buy transaction tied
  to the launch.
- **Tier C — strongly inferred operator:** several independent strong graph
  edges, such as direct creator funding plus later common sweep.
- **Tier D — weakly associated:** timing/amount/fresh-wallet/repeated-cohort
  evidence only. Exclude from the conservative total.
- **Unattributed:** creation-slot buyer with no sufficient operator evidence.

The model may eventually receive separate exact, conservative, probable, and
upper-bound fields plus missingness masks. It must not receive an uncalibrated
single `bundle confidence` scalar.

## 6. Required stored evidence

The existing `bundle_fingerprints` row is too lossy. The replacement schema
needs versioned tables equivalent to:

```text
launch_attribution_runs
  mint, version, creation_signature, slot, block_time, total_supply,
  block_complete, jito_status_attempted, status, error

launch_transactions
  mint, signature, transaction_index, fee_payer, recent_blockhash,
  has_create, has_pump_buy, has_jito_tip, jito_tip_lamports,
  confirmed_bundle_id, raw_evidence_reference

launch_buy_events
  mint, signature, event_ordinal, buyer, token_account,
  token_base_units, quote_base_units, supply_pct

launch_wallet_attributions
  mint, wallet, tier, conservative_included, probable_included,
  evidence_json, attribution_version

launch_attribution_summary
  mint, all distinct supply/transaction/wallet quantities from section 2,
  lower_bound_pct, probable_pct, upper_bound_pct, coverage flags

operator_graph_edges
  wallet_a, wallet_b, evidence_type, mint, signature, epoch,
  weight_or_calibrated_probability, evidence_reference

deployment_platform_evidence
  mint, platform_candidate, evidence_type, evidence_value,
  confidence_tier, detector_version, evidence_reference

serial_launch_batches
  batch_id, platform_candidate, first_epoch, last_epoch,
  mint_count, creator_count, cohort_id, evidence_json
```

The original raw block/transactions remain immutable evidence. A new detector
version writes new rows; it does not overwrite old attribution results.

## 7. What is wrong with the current implementation

`src/bundle_fingerprint.rs` currently starts at the creation transaction and
accepts only consecutive same-slot transactions that each contain a Pump buy
and positive signer token deltas, with a five-transaction cap. This fails or
misstates several real launcher patterns:

- a create-only transaction causes the sequence to stop immediately;
- a standalone tip transaction causes the sequence to stop;
- mint-address history can omit a tip-only transaction;
- several buyers can exist inside one transaction;
- independent snipers can be consecutive in the same slot;
- one operator can use multiple bundles or delayed stealth buys;
- signer token deltas alone do not establish creator control;
- the 120-second cohort is market activity, not bundled supply.

Therefore `same_slot_consecutive_v2` must remain quarantined from RL inputs. It
should be replaced, not renamed in place, by a new `launch_attribution_v1`
pipeline implementing this specification.

## 8. Validation before model use

We need ground truth, not visual agreement with a bundle checker.

1. Build a confirmed-launch corpus for J7, RapidLaunch, LaunchBlitz, and Uxento.
   Use launches explicitly identified by their platform UI/API/metadata or a
   contemporaneous capture; do not infer the corpus using the detector being
   evaluated.
2. Construct positive bundle fixtures from those transactions and any launches
   for which bundle IDs and signatures are public or captured live.
3. Construct negative fixtures from busy organic launches containing many
   independent creation-slot snipers.
4. Add unit fixtures for create-only, create-plus-buy, several buyers in one
   transaction, tip-in-buy, tip-only tail, maximum five transactions, unrelated
   interleaving, multiple candidate bundles, duplicate token accounts, CPI tips,
   delayed platform snipers, sibling multi-deploys, and post-launch
   transfers/sweeps.
5. Manually audit random launches from every predicted tier and every candidate
   platform.
6. Measure precision and recall separately for exact Jito membership, platform
   attribution, deployment-batch linkage, and broader
   operator attribution. Calibrate wallet probabilities from those results.
7. Compare against public bundle scanners only as a disagreement source, never
   as ground truth.
8. Verify historical/live parity and missingness. A missing block, incomplete
   transaction, unknown supply, or truncated wallet graph produces unknown—not
   zero bundled supply.

Admission criterion for the RL state: the conservative operator-supply estimate
must demonstrate high precision on unseen launches, and historical and live
calculations must have identical semantics. Probable and upper-bound estimates
can initially remain diagnostic-only.

## 9. Concrete implementation order

1. Preserve the current detector and database as legacy evidence.
2. Build the confirmed-platform launch corpus and versioned signature catalogue.
3. Implement full-block launch decoding and exact Pump buy arithmetic.
4. Implement multi-buyer transaction and Jito-tip detection.
5. Emit the distinct launch quantities and evidence rows.
6. Add live Jito-status confirmation when possible.
7. Add direct funding, delayed sniper, supply-transfer, and later sweep edges.
8. Add deployment-batch and cross-launch cohort detection for serial launchers.
9. Build and score the validation set by platform and natural launch frequency.
10. Only after validation, expose conservative fields to the RL feature contract.

## 10. Fixed assumptions and pushback

- A Jito bundle is not synonymous with a rug.
- Same slot is not synonymous with a Jito bundle or common control.
- Many apparent holders do not imply distributed ownership.
- CEX-funded fresh wallets defeat simple common-funder tracing.
- A launch-time detector alone cannot capture delayed operator accumulation or
  a later volume bot; this is why launch attribution and dynamic cohort tracking
  are separate.
- The exact private operator set may be unknowable from public data. The correct
  output is defensible bounds plus evidence, not false certainty.
- Bundle data can provide strong risk context, but it cannot be assumed to make
  the eventual trading policy profitable.
