#!/bin/zsh

set -eu

PROJECT_DIR="${0:A:h:h}"
cd "$PROJECT_DIR"

if [[ -f "$PROJECT_DIR/.env.strategy5" ]]; then
    set -a
    source "$PROJECT_DIR/.env.strategy5"
    set +a
fi

# Keep the Mac awake only while the paper trader itself is alive. launchd owns
# this wrapper, so closing a terminal or ending a Codex command cannot reap it.
exec /usr/bin/caffeinate -dimsu ./target/release/strategy5_live_paper
