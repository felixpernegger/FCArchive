#!/usr/bin/env bash
# Push to the ledger branch: history only grows, and only by well-formed new records.
#
# Usage: scripts/ci/ledger-guard.sh BEFORE    (run in a main checkout with the ledger branch at ledger/)
set -euo pipefail
before=${1:?before}
CODE=$(cd "$(dirname "$0")/../.." && pwd)
cd "$CODE"
if [[ "$before" =~ ^0+$ ]]; then echo "new ledger branch"; exit 0; fi
git -C ledger merge-base --is-ancestor "$before" HEAD || { echo "ledger history was rewritten" >&2; exit 1; }
python3 -I scripts/fcarchive.py ledger-check --base "$before"
