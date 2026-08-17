#!/bin/zsh
set -euo pipefail

project_dir="/Users/ibrahim/anon_code/kill_trenches"
binary="$project_dir/target/release/strategy4_replay"

if (( $# < 3 )); then
    echo 'usage: s4replay MINT "YYYY-MM-DD HH:MM:SS" "YYYY-MM-DD HH:MM:SS"'
    echo 'example: s4replay <mint> "2026-08-15 16:00:00" "2026-08-15 16:30:00"'
    exit 2
fi

cd "$project_dir"
if [[ ! -x "$binary" ]]; then
    cargo build --release --bin strategy4_replay
fi
exec "$binary" "$@"
