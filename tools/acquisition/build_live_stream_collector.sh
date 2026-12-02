#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$(realpath "$0")")/../.." && pwd)"
SDKROOT_VALUE="$(xcrun --sdk macosx --show-sdk-path)"
export SDKROOT="$SDKROOT_VALUE"
if [[ -x /opt/homebrew/opt/llvm/bin/clang++ ]]; then
  export CC=/opt/homebrew/opt/llvm/bin/clang
  export CXX=/opt/homebrew/opt/llvm/bin/clang++
fi
export CFLAGS="${CFLAGS:-} -isysroot $SDKROOT_VALUE"
export CXXFLAGS="${CXXFLAGS:-} -isysroot $SDKROOT_VALUE"
cd "$ROOT/ml_pipeline/live_stream_collector"
exec cargo "$@"
