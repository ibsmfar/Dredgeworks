# Repository cleanup freeze

For cleanup and portfolio preparation, read [CLEANUP_FREEZE.md](docs/CLEANUP_FREEZE.md)
and `docs/cleanup_freeze/manifest.json` before moving, renaming or deleting files.
This is a location freeze, not permission to resume historical workflows.

- Keep the repository root, protected source layouts, compatibility symlinks,
  local interpreter locations, pinned executables and data/state roots in place.
- A file absent from the manifest is **not** automatically safe to move or delete.
  Directory holds also apply; dynamic references are not exhaustively resolved.
- Preserve completed research outputs and immutable snapshots. Do not rewrite
  recorded paths/hashes simply to make a check pass.
- Removing a virtual environment from Git tracking is separate from deleting or
  moving the local environment. Preserve local execution until a migration is verified.
- Run `python3 docs/cleanup_freeze/audit.py` after proposed cleanup changes.
  Explain each content change; do not silently rebuild the baseline.
- Do not access the external archive, change services, restart collectors/training,
  spend API credits, or trade as part of cleanup. Do not read or publish credentials.
- Existing `alpha/AGENTS.md` and `zeta/AGENTS.md` remain applicable in those trees.

The freeze may be revised through an explicitly reviewed migration that updates
all consumers and validates the affected behavior. No OS permissions or immutable
filesystem flags were set by the freeze.

Shared-component cleanup now uses `core/` as the canonical Python
home. See `docs/shared_components/COMPONENTS.txt` for completed extractions and
remaining families, and `migration.json` beside it for reviewed source hashes.
Keep legacy import interfaces and explicit historical schema versions. Shared
execution utilities must not import strategy/research/model modules. Preserve
checksum-locked experiment scripts; do not rewrite old protocol hashes to resume
them. Test extractions with offline parity fixtures before migrating consumers.

Canonical core subpackages are util/, decoding/, readers/, prices/ and ml/.
Use those names for new imports; root module/core.archive aliases serve older
callers. Keep package initializers light so decoding never imports ML or readers.

Project reports and handoffs now live under docs/, mirroring their former
repository paths. docs/relocations.json records moves and verified hashes.
Keep the zeta/handoff compatibility link; packaged handoffs are unchanged.

Shared historical preparation now lives in core/ml/{tracked_features,quiet_features}.
Keep core/readers and core/prices importable without Torch or experiment packages;
Torch belongs only to explicit tensor-preparation consumers. GRU fitting and
experiment-specific cohort selection remain outside core. Preserve the locked
zeta/research/downside_v3/run.py source and its compatibility imports.

Historical Alpha, candidate ML, RL and analysis now live in past_experiments/.
The root alpha/, ml_lab/, rl_trader/ and analysis/ paths are compatibility links;
keep their Python package names and old command paths working. Root discovery
must account for the extra directory level after resolving a link. Do not move
shared infrastructure or rewrite saved experiment records. The reviewed relocation
record and verifier are docs/experiments/{relocations.json,verify_relocations.py}.
The checkout was already moved to /Users/ibrahim/code/kill_trenches before this
migration; the original cleanup-freeze manifest is retained unchanged.
