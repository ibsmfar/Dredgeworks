# RL Trader

This is the clean namespace for the new one-coin recurrent RL policy. The
implementation has not started. Before adding code, read the authoritative
[`../RL_COIN_TRADING_DOSSIER_2026-09-02.md`](../RL_COIN_TRADING_DOSSIER_2026-09-02.md).

Do not import former Entry Evaluation models, fixed-horizon LightGBM outputs, or
their thresholds into this package. Reuse raw collection/decoding components
only through an explicit, tested causal data contract.
