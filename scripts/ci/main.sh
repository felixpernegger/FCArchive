#!/usr/bin/env bash
# Push to main: verify affected entries and append ledger records on the `ledger` branch.
#
# Usage: scripts/ci/main.sh record TREE OUT   verify + write + commit records (no credentials needed)
#          env: BEFORE_SHA (push's previous head; all-zero or unknown = verify everything)
#        scripts/ci/main.sh push TREE         push the ledger branch (env: GH_TOKEN), after verification
# TREE is a main checkout with the ledger branch checked out at TREE/ledger.
set -euo pipefail
job=${1:?job}; TREE=$(cd "${2:?tree}" && pwd)
CODE=$(cd "$(dirname "$0")/../.." && pwd)
if [ "$job" = record ]; then  # resolve OUT before cd: a relative OUT must not land inside the tree
  OUT=$(realpath -m "${3:?out}")
  case "$OUT/" in "$TREE"/*) echo "OUT must be outside the tree" >&2; exit 2 ;; esac
  mkdir -p "$OUT"
fi
export FCARCHIVE_ROOT="$TREE"
fca() { python3 -I "$CODE/scripts/fcarchive.py" "$@"; }
cd "$TREE"
[ -e ledger/.git ] || { echo "ledger branch not checked out at $TREE/ledger" >&2; exit 2; }

case "$job" in
record)
  fca check-pin > "$OUT/pin.json" || { cat "$OUT/pin.json"; exit 1; }
  fca ledger-history > "$OUT/ledger-history.json" || { cat "$OUT/ledger-history.json"; exit 1; }
  before=${BEFORE_SHA:-}
  if [[ -n "$before" && ! "$before" =~ ^0+$ ]] && git merge-base --is-ancestor "$before" HEAD 2>/dev/null; then
    mapfile -t entries < <(fca changed --base "$before" | python3 -I -c 'import json,sys; print(*json.load(sys.stdin)["entries"], sep="\n")' | sed '/^$/d')
  else
    mapfile -t entries < <(find entries -name '*.toml' | sort)
  fi
  vstatus=0
  if [ ${#entries[@]} -eq 0 ]; then
    echo '{"ok": true, "paranoid": true, "results": []}' > "$OUT/verify.json"
  else
    fca verify --paranoid --out "$OUT/verify.json" "${entries[@]}" > /dev/null || vstatus=1
  fi
  # Show the verdicts (and, for failures, why) in the job log before anything else can fail.
  python3 -I -c 'import json,sys
for r in json.load(open(sys.argv[1]))["results"]:
    print(r["entry"], r["result"], sep=" | ")
    if r["result"] != "ok":
        for x in r["reasons"] + r.get("comparator_log_tail", [])[-25:]: print("    " + x)
' "$OUT/verify.json"
  fca ledger-record "$OUT/verify.json" | tee "$OUT/ledger.json"
  if [ -n "$(git -C ledger status --porcelain)" ]; then
    fca ledger-check --base "$(git -C ledger rev-parse HEAD)" > "$OUT/ledger-check.json" \
      || { cat "$OUT/ledger-check.json"; exit 1; }
    git -C ledger add records
    git -C ledger -c user.name="github-actions[bot]" \
        -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
        commit -qm "ledger: records for $(git rev-parse --short=12 HEAD)"
  fi
  exit $vstatus
  ;;
push)
  : "${GH_TOKEN:?}"
  fca ledger-check --base "$(git -C ledger rev-parse '@{upstream}' 2>/dev/null || git -C ledger rev-parse origin/ledger)" > /dev/null
  auth=$(printf 'x-access-token:%s' "$GH_TOKEN" | base64 -w0)
  git -C ledger -c "http.https://github.com/.extraheader=AUTHORIZATION: basic $auth" \
      push origin HEAD:refs/heads/ledger
  ;;
*) echo "unknown job $job" >&2; exit 2 ;;
esac
