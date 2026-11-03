#!/usr/bin/env bash
# Which entries does the PR tree affect? Pure Python + git, so it runs before any Lean setup.
#
# Usage: scripts/ci/affected.sh TREE   (env: BASE_SHA)
# Prints the affected entries. In CI, sets the step output `none=true` when there are none, so the
# verify job can skip the toolchain, sandbox and build steps (there is nothing to verify).
set -euo pipefail
TREE=$(cd "${1:?tree}" && pwd)
CODE=$(cd "$(dirname "$0")/../.." && pwd)
: "${BASE_SHA:?}"
export FCARCHIVE_ROOT="$TREE"
n=$(python3 -I "$CODE/scripts/fcarchive.py" changed --base "$BASE_SHA" \
    | python3 -I -c 'import json,sys; e=json.load(sys.stdin)["entries"]; print(*e, sep="\n", file=sys.stderr); print(len(e))')
echo "affected entries: $n"
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  if [ "$n" = 0 ]; then echo "none=true" >> "$GITHUB_OUTPUT"; else echo "none=false" >> "$GITHUB_OUTPUT"; fi
fi
