#!/usr/bin/env bash
# Prepare a machine to judge TREE with this checkout's code. Runs locally and in CI.
#
# Usage: scripts/ci/setup.sh deps TREE    pinned elan, TREE's toolchain, tools, Lake deps, Mathlib cache
#        scripts/ci/setup.sh build TREE   trusted builds only (fc_check, FC utilities) + sandbox preflight
#
# The two phases exist so CI can restore the FC build cache in between. Nothing here builds
# untrusted code (solutions, lemmas): that only ever happens inside comparator's sandbox.
set -euo pipefail
phase=${1:?phase}; TREE=$(cd "${2:?tree}" && pwd)
CODE=$(cd "$(dirname "$0")/../.." && pwd)
source "$CODE/tools/versions.env"

add_path() { export PATH="$1:$PATH"; [ -n "${GITHUB_PATH:-}" ] && echo "$1" >> "$GITHUB_PATH"; true; }

case "$phase" in
deps)
  if ! command -v elan >/dev/null; then
    tmp=$(mktemp -d)
    curl -fsSL -o "$tmp/elan.tar.gz" \
      "https://github.com/leanprover/elan/releases/download/$ELAN_VERSION/elan-x86_64-unknown-linux-gnu.tar.gz"
    echo "$ELAN_SHA256  $tmp/elan.tar.gz" | sha256sum -c --quiet -
    tar -C "$tmp" -xzf "$tmp/elan.tar.gz"
    "$tmp/elan-init" -y --default-toolchain none --no-modify-path
    rm -rf "$tmp"
  fi
  add_path "$HOME/.elan/bin"
  # Toolchains: the code's (tools are built with it) and the tree's (equal unless a maintainer bumps).
  (cd "$CODE" && lean --version) && (cd "$TREE" && lean --version)
  if [ ! -x "$CODE/.tools/bin/comparator" ] || [ ! -x "$CODE/.tools/bin/landrun" ]; then
    "$CODE/tools/install.sh"
  fi
  (cd "$TREE" && lake exe cache get)
  ;;
build)
  add_path "$HOME/.elan/bin"
  (cd "$TREE" && lake build fc_check FormalConjecturesUtil)
  FCARCHIVE_ROOT="$TREE" "$CODE/scripts/comparator" --preflight
  ;;
*) echo "unknown phase $phase" >&2; exit 2 ;;
esac
