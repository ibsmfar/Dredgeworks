# Controlled standardization experiment

Approved September 30, 2026. Completion and measurements live in the generated
run directory; this protocol does not claim an improvement.

Change only preprocessing: after the existing log transforms and age unit
conversion, standardize all nine continuous channels with training-only mean and
population standard deviation. Leave buy direction and is-trade flags unchanged.
The eleven-feature order is unchanged. Age and drawdown are included among the
standardized continuous inputs; no additional log or clipping is introduced.

Fit moments from the 100 training coins, using the existing eligible-row ordinary
loss weights (equal total mass per coin and 80/20 active/quiet where both exist).
Internally masked rows and coverage-end ungraded rows have zero fitting mass, but
all input rows still receive the same transform and update model context. Scaler
fitting never uses class values or validation/test moments. Population variance
uses a float64 second pass; standard deviation is floored at 1e-6. Any constant
training channels and unexpectedly large transformed values remain inspectable;
no observations are clipped or removed. Fitted statistics stay frozen.

Keep ordinary loss, targets, chronological 100/50/50 split, full sequences, quiet
updates, initialization seed 7, GRU32 one layer, Adam .001, clipping, batching,
shuffling and checkpoint selection unchanged. The existing fitter selects minimum
natural-frequency validation 80/20 cross-entropy with patience five, min delta .001,
maximum 100 epochs. Macro-F1 is reported, not substituted as the selector in this
single-change comparison. There is no hyperparameter search or class weighting.

The saved unstandardized ordinary-loss GRU is the control. Core code hashes,
source manifest, raw files, decoded audits and original baseline test report must
match. The standardized model starts fresh from the same initialization. Original
weights remain unchanged. Prepared tensors are held in RAM, not a new raw database.

Temporary training checkpoints need the adjacent standardizer.json. On successful
fit, best/latest checkpoints embed the scaler and use a distinct standardized
schema so old loaders reject them. `load_scaled` returns the model and its scaler;
callers must apply `apply_scaler` to prepared inputs exactly once, upstream of the
network. Reload and batch-versus-event scaling are tested. This is not deployment.

Evaluate both frozen models on validation and the already-used evaluation cohort:
per-class precision/recall/F1, macro-F1, balanced accuracy, confusion matrices,
cross-entropy, Brier and +20% probability ranking/calibration, active and quiet
separately. Raw prediction counts accompany coin-weighted class metrics. No
recalibration, execution, path audit, new target, CV or parameter tuning.

One seed and reused dates make this exploratory. Improvement would justify further
investigation, not establish profitability or fresh out-of-sample performance.

Runner: `alpha/gru/scaling_trial.py --execute` as a Python module.
Tests: `alpha/gru/test_scaling_trial.py`.
Artifacts: `alpha/generated/scaling_20260930_v1/`.
