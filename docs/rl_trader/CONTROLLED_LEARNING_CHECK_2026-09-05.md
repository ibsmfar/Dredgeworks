# Controlled learning diagnostic

User approved a controlled check after the real-data policy failed to demonstrate
profitable behaviour even on its training coins. This is a separate investigation,
not another attempt to optimize against the already-opened real test set.

## Question

Can the existing recurrent learner learn to favor rising prices and avoid falling
prices when the useful pattern is deliberately easy and visible before acting?
This does not test whether real Pump.fun prices contain a tradable pattern.

## Frozen design

`python -m rl_trader.controlled_learning` creates a new, isolated directory at
`data/rl_diagnostics/predictable_prices_v1`. It refuses to overwrite an existing
investigation. Its machine-readable `protocol.json` is persisted before training.

Two fresh initializations (seeds 7 and 19), each trained for exactly 1,000 updates.
Each gets eight six-minute training paths, balanced between persistent rises and
falls with small noise. Eight separately generated paths are reserved for final
evaluation. Paths differ in their initial prices, drift rates and noise.

The same 134-dimensional feature interface, recurrent network, five exposure
levels, 30-second decisions, log-equity reward, optimizer, ten-step targets and
observed-next-swap execution are used. Batch eight and importance beta one match
the real training run. Assumed costs remain 0.3% fee, 0.5% adverse slippage and
$0.001 per swap. No reward shaping, imitation labels or forced entries are added.

Only causal price features are populated; unused features are deliberately zero.
This is NOT a realistic simulated transaction feed and does not validate the
collector or historical feature construction. Path IDs and generator direction
are never network inputs. A prefix-invariance test verifies that changing later
prices leaves earlier inputs unchanged.

Replay begins with the existing eight fixed/sticky action variants on each
training path. New exploratory rollouts are collected at updates 0, 250, 500 and
750, with epsilon 1.0, 0.7, 0.4 and 0.1. Final evaluation has exploration off.
Heldout paths are never admitted to replay or scaler fitting.

## Pass criteria, fixed before training

Both seeds must satisfy every condition on BOTH training and heldout paths at
update 1,000: rising mean target exposure at least 75%; falling mean target at
most 25%; average falling-path account return no worse than -5%; and average
log return at least half the causal reference's average log return.

The reference holds full exposure on a rising path and stays flat on a falling
path, based on the direction already visible before the first decision. It has
the same fills and costs. This is an attainable toy-market reference, not a claim
of knowing the optimal action in a real market. All five fixed exposure baselines
are also retained. Intermediate training results are diagnostic only; no best
checkpoint selection or budget extension is allowed in this version.

## Interpretation boundaries

Passing establishes basic learning and simple synthetic generalization. It does
not establish learning through reversals, rare runners, hidden catalysts, rug
prediction, robust recurrent memory, realistic execution or profitable live edge.
The 2,000-step target-update setting remains unchanged; this shorter check does
not exercise target-network refresh. Failure means failure of this configuration
within this fixed budget, not mathematical proof that the learner cannot learn.

Synthetic stores, replay and checkpoints remain isolated. The real final
checkpoint is hashed before and after. No synthetic weights are deployed, no
real test reports are opened, and the paused scheduled monitor stays paused.
