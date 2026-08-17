#!/bin/zsh

set -eu

PROJECT_DIR="${0:A:h:h}"
cd "$PROJECT_DIR"

# Keep the Mac awake only while the paper trader itself is alive. launchd owns
# this wrapper, so closing a terminal or ending a Codex command cannot reap it.
exec /usr/bin/caffeinate -dimsu ./target/release/strategy4_live_paper
