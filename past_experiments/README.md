# Past experiments

Earlier approaches preserved alongside the latest work in [Zeta](../zeta/).
Shared Python infrastructure lives in [core](../core/).

| Folder | Approach |
|---|---|
| [alpha](alpha/) | GRU forecasts, LightGBM return/barrier models and dollar-bar experiments |
| [ml_lab](ml_lab/) | Candidate ranking and entry-quality models for Strategies 4 and 5 |
| [rl_trader](rl_trader/) | Recurrent RL agents, environments, corpus preparation and diagnostics |
| [forecasting](forecasting/) | Short-term price forecasts using logistic regression and LightGBM, plus validation and replay |
| [analysis](analysis/) | Launch clustering, wallet/copy-trading research, rule-based policies and paper trading |

These are historical approaches, not a list of profitable or deployed strategies.
Their original code, local results and research history remain available for
future work. Older READMEs describe the state at the time; the latest findings
are recorded in the [final Zeta dossier](../docs/zeta/handoff/20261020_final_dossier/DOSSIER.txt).

## Running historical tools

Run from the repository root and keep the original Python package names, such as
`python -m rl_trader --help`. The root `alpha/`, `ml_lab/`, `rl_trader/` and
`analysis/` entries are compatibility symlinks, not duplicate implementations.
`pip install -e analysis` and `PYTHONPATH=analysis` still select the analysis
package through its compatibility path. Use the same dependencies as before.

This move does not make every historical experiment self-contained. Recorded
inputs, original source-hash guards and training/admission blocks still apply.
It does not authorize restarting collection, training or trading.

The source/link inventory and offline verification live in
[docs/experiments](../docs/experiments/). No stored result or model was rewritten.
