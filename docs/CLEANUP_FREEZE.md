# Cleanup freeze — October 21, 2026

The original working repository is frozen against unreviewed moves, renames and
deletions while we decide how to present it. This is a dependency safeguard, not
a claim that every file is necessary or every historical workflow still works.
No operational source, service, configuration, dataset or original artifact was
changed to establish this freeze. The only additions are this guide, the root
cleanup instructions, and the audit files under `docs/cleanup_freeze/`.

Initial baseline: **1,126 operational/import/path/host/critical file holds**,
**6,411 additional historical-reference-only file holds**, and **47 symlinks**.
The scan examined 1,042 source/build-contract files and 31,050 bounded text files,
recording 32,930 reference edges with no Python syntax-parse failures. Static
import candidates are evidence of coupling, not a claim that each workflow runs.
The initial strict baseline check passed with no missing files or hash changes;
temporary-fixture checks also detected renames, alias changes, immutable/hash
changes, and refused external symlink targets and parent traversal.

## The concrete decision

Keep `/Users/ibrahim/anon_code/kill_trenches` at its current location. Keep the
following layouts in place until their consumers have been deliberately migrated:

| Hold | Why moving it can break function |
|---|---|
| `src/`, root `Cargo.toml` and `Cargo.lock` | Rust module paths, `include_str!`/`include!` where used, and Cargo's automatic `src/bin` discovery. |
| `watcher/src/`, `watcher/Cargo.*` | Separate Rust crate; supervisors expect its executable under `watcher/target/release`. |
| `ml_pipeline/` | Bare sibling imports such as `from archive_day_shard import ...`; launchers set `PYTHONPATH=ml_pipeline`. |
| `analysis/killtrenches_analysis/`, `analysis/pyproject.toml` | Package identity and installed `kt-research`/`kt-paper` entry points. |
| `rl_trader/`, `alpha/`, `zeta/`, `ml_lab/` | Package imports, `python -m` entry points, sibling imports, and file-relative root discovery. Historical names do not make shared decoders disposable. |
| `scripts/` | LaunchAgents and shell shortcuts use exact paths; scripts also derive the repository root from their own depth. |
| `.venv/`, `.venv-ml/`, `.venv-rl/`, `zeta/.venv/` if present | Existing launchers and script shebangs use local interpreter locations. Untracking dependencies is possible without deleting local environments. |
| `target/rl-deployed/`, `target/release/`, `watcher/target/release/` | Installed services/supervisors refer to exact executable paths. The RL collector is pinned to a deployed executable rather than the next Cargo build. |
| `data/`, acquisition controls, generated artifacts and runtime state | Code and saved manifests use their exact identities and paths. Some are input dependencies; others are mutable output/state locations. No blanket deletion or relocation. |
| Frozen snapshots, completed evidence and handoffs | Recorded hashes and provenance must remain intact. Preserve original artifacts; do not edit old reports into a new history. |

These are conservative directory holds. Within them, the machine-readable manifest
also enumerates individually observed files and records their consumers. Source
files are protected provisionally even if no static importer was found: a CLI,
host command, dynamic import or Rust convention can still depend on the path.

## Verified dependency examples

- `zeta/execution/config.py` discovers the root using `Path(__file__).resolve().parents[2]`
  and constructs `ROOT / 'zeta'`. Changing directory depth can point it elsewhere.
- `zeta/execution/model.py` loads `zeta/research/FROZEN_CURRENT.json`,
  `zeta/frozen/zeta_20261004_v1/feature_order.json`, and the exact model at
  `zeta/frozen/zeta_20261004_v1/workspace/alpha/generated/zeta_tune_20261004_v1/model.txt`.
  It verifies the model hash, feature count and boosting rounds.
- `zeta/execution/direct_pumpswap.py` loads `direct_pumpswap_idl.json` beside itself.
- `zeta/execution/__main__.py` reads `execution/readiness.json` and the pinned
  `execution/runtime/funding.json`. Cleanup must not reset readiness or allowances.
- `zeta/research/scale.py` still references `alpha/generated/...` and imports
  `alpha.gru`, `alpha.lightgbm` and `alpha.barrier_lightgbm` utilities.
- `alpha/gru/archive.py` uses `alpha/summarize_first10.py`; that utility in turn
  depends on shared acquisition/decoder code. Legacy naming is not isolation.
- `scripts/run_strategy1_live_5h.sh` hard-codes the absolute repository root,
  `.venv/bin/python`, collector/watcher binaries, wallet list and data seed.
- `scripts/run_rl_live_collector.sh` pins
  `target/rl-deployed/rl_live_collector-capture-v3-20260904`.

## Compatibility symlinks are part of the interface

In particular preserve:

| Alias | Stored link target |
|---|---|
| `alpha/zeta` | `../zeta/research` |
| `alpha/frozen/zeta_20261004_v1` | `../../zeta/frozen/zeta_20261004_v1` |
| `alpha/generated/zeta*` links | Corresponding canonical paths under `zeta/generated/` |

The manifest records the exact targets of all discovered local symlinks, including
interpreter links, without opening external targets. Removing aliases because
they look redundant can break imports and preserved experiment paths.

## Host dependencies outside Git

The audit inspected path references in local LaunchAgent plists and shell startup
files. It did not change or load/unload them, and their presence does not establish
that a service is running.

- `com.killtrenches.rl-agent.plist` -> `scripts/run_rl_live_agent.sh`.
- `com.killtrenches.rl-collector.plist` -> `scripts/run_rl_live_collector.sh`.
- `com.killtrenches.strategy4-entry-collector.plist` -> `scripts/run_strategy4_entry_collector.sh`.
- `com.killtrenches.strategy4-shadow.plist` -> `target/release/strategy4_live_paper`
  with the repository as its working directory.
- `.zshrc` contains exact paths to RL status and Strategy 4/5 helper scripts.

The manifest retains only consumer paths and referenced repository paths, not
complete command lines, environment values or credential contents. Host bindings
are inventory evidence; the checker does not re-read host configuration.

## Using the freeze

Run from the repository root:

```sh
python3 docs/cleanup_freeze/audit.py
```

The checker reads local pinned files and symlink metadata only. It rejects missing
or renamed pinned files, changed symlink targets, missing held directories and
changes to individually hashed immutable snapshot inputs. It reports other hashed
file content changes for review, without prohibiting separately authorized edits.
Use `--strict-content` to make every recorded hash change an error.

`manifest.json` contains the frozen file list, baseline hashes, directory holds,
aliases, known host consumers, missing-at-baseline critical paths and scope limits.
`dependencies.json` contains source/line evidence for static Python import
candidates, code path literals, historical references and layout-sensitive code.
Historical references are deliberately distinguished from executable code edges.

Rebuilding requires both `--build` and `--acknowledge-new-baseline`. Do not use
those flags to conceal a broken dependency after cleanup. Preserve/review the
old baseline and explain the migration before accepting a replacement.

## Coverage limits and cleanup implications

This is a static, conservative audit. It does not run project imports, launch
services, call APIs, retrain, execute trading code or access the external drive.
It excludes installed dependency trees, credential contents, raw `data/`, build
trees and snapshot copies from text analysis. Selected known local model inputs
are hashed; entire data/evidence/snapshot trees are **not** recursively hashed.
Nested contents of held directories therefore remain policy holds, not a claim
of complete automated tamper detection. Runtime/database contents are not hashed.

Importlib, composed paths, arbitrary user commands, external automation configs,
shell expansion and paths embedded in large serialized artifacts are not fully
resolved. Files outside the explicit list are not certified safe to move. Existing
broken references are not repaired by freezing them.

Presentation changes to the root README can proceed without relocating operational
paths. A curated export can omit environments, runtime state and bulky evidence
while the original remains in place; it must not be advertised as a runnable clone
until its retained dependencies and demonstration are verified.
