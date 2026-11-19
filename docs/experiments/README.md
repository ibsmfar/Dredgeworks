# Experiment relocation

Alpha, ML Lab, RL Trader and analysis now live under `past_experiments/`.
The old root paths remain relative symlinks so imports, module names, historical
artifact references, editable-package paths and launchers keep their interfaces.

`relocations.json` pins the pre-move Git commit, every tracked file's before/after
hash, the four directory mappings, and all 13 explicitly retargeted nested links.
Python edits are limited to repository-root lookups affected by the extra level.
Markdown links were adjusted for their new locations. Original generated results,
models and frozen experiment code were not rewritten. Local artifacts were checked
for unchanged inode, size and modification time across the directory rename.
Ignored output paths remain ignored in their new locations.

The checkout was already at `/Users/ibrahim/code/kill_trenches` before this move.
The record acknowledges that fact so the original cleanup baseline can still be
used without rebuilding it. It does not repair absolute references to the earlier
`anon_code` location in local virtualenv command shebangs or host configuration.
Interpreters, services, raw datasets and acquisition infrastructure were not moved.

Offline checks from the repository root:

```sh
python3 docs/experiments/verify_relocations.py
python3 docs/cleanup_freeze/audit.py
PYTHONPATH="$PWD:$PWD/ml_pipeline:$PWD/analysis" .venv-rl/bin/python -m unittest discover -s tests
```

The relocation verifier checks the pinned Git inventory and permits only the
specified root-lookup edits in Python source. The existing shared-component
verifiers follow explicit before/after source-hash transitions without rewriting
the earlier migration records. The freeze audit still rejects missing files,
unapproved aliases, external/traversing paths and changed immutable contents.

The regression checks use local/synthetic fixtures. They do not launch research,
collection, paid APIs or trading, and do not claim a complete historical rerun.
