# Short-term price forecasting

These experiments used causal swap histories to predict how prices move after graduation over windows of 30 seconds to five minutes. They include the original dataset builder and baseline, later
logistic and LightGBM comparisons, and walk-forward validation and execution
replay. See the [pipeline notes](../../tools/acquisition/README.md) for the original
workflow and data requirements.

Run historical Python commands from the repository root with
`PYTHONPATH="$PWD:$PWD/ml_pipeline"`. The old scripts in `ml_pipeline/`
point here so existing commands and recorded paths still work. The forecasting feature builders, targets and dataset materializers also live here.
