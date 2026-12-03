#!/bin/zsh
set -euo pipefail

project_dir="/Users/ibrahim/anon_code/dredgeworks"
cd "$project_dir"
exec python3 "$project_dir/scripts/strategy4_benchmark.py" "$@"
