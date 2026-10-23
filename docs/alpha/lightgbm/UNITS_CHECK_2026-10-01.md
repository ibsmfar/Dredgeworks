# Input units check — October 1, 2026

One user-authorized fixed fit checked whether existing monotonic transformations
hurt the LightGBM baseline. Original units were reconstructed from cached values:
inverse log1p for amounts/gaps/counts, inverse log returns for price changes,
and age multiplied by 43,200. Flags, fractions and drawdown stayed unchanged.
Volatility stayed a dispersion of log returns: this is a feature definition,
not merely scalar scaling, and changing it would not be the same controlled check.

Same 21 features, 100/50 coins, five-minute labels, weights, fixed 300-round
configuration and seed. No tuning, calibration, test coins or feature selection.
Float64 inverse transforms preserved every original float32 ordering and tie.
This reconstructs units, not higher-precision raw amounts lost before caching.

**Training and validation probabilities were exactly identical**, maximum absolute
difference 0.0. No top-bucket predictions changed.

| Active metric | Transformed train | Original units train | Transformed validation | Original units validation |
|---|---:|---:|---:|---:|
| CE | .692483 | .692483 | 1.144813 | 1.144813 |
| Macro-F1 | .634233 | .634233 | .357272 | .357272 |
| Accuracy | .754680 | .754680 | .615089 | .615089 |

This check finds no harm from these monotonic transformations in this fixed
LightGBM setup. It does not test alternative volatility definitions or every
possible preprocessing change. Original model hash stayed unchanged and new model
save/reload predictions matched. Total preparation, fit and comparison: 68 seconds.

[Full result](../../../alpha/generated/lightgbm_units_check_20261001_v1/result.json),
[protocol](../../../alpha/generated/lightgbm_units_check_20261001_v1/protocol.json),
[runner](../../../alpha/lightgbm/units_check.py). Both models remain saved. No next fit is scheduled.
