#!/usr/bin/env bash
# Push to main: verify affected entries and append ledger records on the `ledger` branch.
#
# Usage: scripts/ci/main.sh OUT     (run in a main checkout with the ledger branch at ledger/)
#   env: BEFORE_SHA (push's previous head; all-zero or unknown = verify everything), PUSH=1 to push.
set -euo pipefail
OUT=${1:?out}
CODE=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
cd "$CODE"
fca() { python3 -I "$CODE/scripts/fcarchive.py" "$@"; }
[ -d ledger/.git ] || [ -f ledger/.git ] || { echo "ledger branch not checked out at ledger/" >&2; exit 2; }

fca check-pin > "$OUT/pin.json" || { cat "$OUT/pin.json"; exit 1; }
before=${BEFORE_SHA:-}
if [[ -n "$before" && ! "$before" =~ ^0+$ ]] && git merge-base --is-ancestor "$before" HEAD 2>/dev/null; then
  mapfile -t entries < <(fca changed --base "$before" | python3 -I -c 'import json,sys; print(*json.load(sys.stdin)["entries"], sep="\n")' | sed '/^$/d')
else
  mapfile -t entries < <(cd "$CODE" && find entries -name '*.toml' | sort)
fi

vstatus=0
if [ ${#entries[@]} -eq 0 ]; then
  echo '{"ok": true, "paranoid": true, "results": []}' > "$OUT/verify.json"
else
  fca verify --paranoid --out "$OUT/verify.json" "${entries[@]}" > /dev/null || vstatus=1
fi
fca ledger-record "$OUT/verify.json" | tee "$OUT/ledger.json"

ledger_base=$(git -C ledger rev-parse HEAD)
if [ -n "$(git -C ledger status --porcelain)" ]; then
  fca ledger-check --base "$ledger_base" > "$OUT/ledger-check.json" || { cat "$OUT/ledger-check.json"; exit 1; }
  git -C ledger add records
  git -C ledger -c user.name="github-actions[bot]" \
      -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
      commit -qm "ledger: records for $(git rev-parse --short=12 HEAD)"
  if [ "${PUSH:-0}" = 1 ]; then git -C ledger push origin HEAD:refs/heads/ledger; fi
fi
python3 -I -c 'import json,sys
for r in json.load(open(sys.argv[1]))["results"]: print(r["entry"], r["result"], sep=" | ")
' "$OUT/verify.json"
exit $vstatus
