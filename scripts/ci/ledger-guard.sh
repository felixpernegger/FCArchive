#!/usr/bin/env bash
# The ledger branch's whole history is linear, append-only and well-formed.
# Runs from main (schedule / after each main run): push-triggered workflows would be read from the
# ledger branch itself, which holds no workflows.
#
# Usage: scripts/ci/ledger-guard.sh TREE    (TREE: main checkout with the ledger branch at TREE/ledger)
set -euo pipefail
TREE=$(cd "${1:?tree}" && pwd)
CODE=$(cd "$(dirname "$0")/../.." && pwd)
FCARCHIVE_ROOT="$TREE" python3 -I "$CODE/scripts/fcarchive.py" ledger-history
