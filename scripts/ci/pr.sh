#!/usr/bin/env bash
# PR jobs, run with the *base* revision's code against the PR tree.
#
# Usage: scripts/ci/pr.sh gate TREE OUT     (env: BASE_SHA AUTHOR_ID HEAD_REPO BASE_REPO PR_NUMBER HEAD_SHA)
#        scripts/ci/pr.sh verify TREE OUT   (env: BASE_SHA)
# Writes OUT/gate.json + OUT/meta.json, or OUT/verify.json. Exit status = verdict.
set -euo pipefail
job=${1:?job}; TREE=$(cd "${2:?tree}" && pwd); OUT=${3:?out}
CODE=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
export FCARCHIVE_ROOT="$TREE"
fca() { python3 -I "$CODE/scripts/fcarchive.py" "$@"; }
: "${BASE_SHA:?}"

case "$job" in
gate)
  : "${AUTHOR_ID:?}" "${HEAD_REPO:?}" "${BASE_REPO:?}"
  python3 -I -c 'import json,sys; json.dump({"pr_number": int(sys.argv[1]), "head_sha": sys.argv[2]},
                 open(sys.argv[3], "w"))' "${PR_NUMBER:-0}" "${HEAD_SHA:-}" "$OUT/meta.json"
  status=0
  fca ci-gate --base "$BASE_SHA" --author-id "$AUTHOR_ID" --head-repo "$HEAD_REPO" \
      --base-repo "$BASE_REPO" --out "$OUT/gate.json" > /dev/null || status=1
  fca check-pin > "$OUT/pin.json" || status=1
  # A maintainer's PR (allowlisted, same-repo branch) may change scripts/tests: run *its* unit tests.
  # Contributor PRs never get their code executed outside the sandbox.
  if python3 -I -c 'import json,sys; g=json.load(open(sys.argv[1])); sys.exit(0 if g["maintainer"] and g["same_repo"] else 1)' "$OUT/gate.json"; then
    st=0; env -u FCARCHIVE_ROOT python3 -I "$TREE/tests/test_fcarchive.py" > "$OUT/selftest.log" 2>&1 || st=1
    tail -20 "$OUT/selftest.log"
    python3 -I -c 'import json,sys; json.dump({"ok": sys.argv[1] == "0", "tail": open(sys.argv[2]).read().splitlines()[-30:]}, open(sys.argv[3], "w"))' \
      "$st" "$OUT/selftest.log" "$OUT/selftest.json"
    [ "$st" = 0 ] || status=1
  fi
  python3 -I -c 'import json,sys; g=json.load(open(sys.argv[1])); p=json.load(open(sys.argv[2]))
print("gate:", "ok" if g["ok"] else "FAILED", "| pin:", "ok" if p["ok"] else "FAILED")
for v in g["trusted_paths"]["violations"] + g["consistency"]["problems"] + p.get("problems", []): print("  -", v)
' "$OUT/gate.json" "$OUT/pin.json"
  exit $status
  ;;
verify)
  mapfile -t entries < <(fca changed --base "$BASE_SHA" | python3 -I -c 'import json,sys; print(*json.load(sys.stdin)["entries"], sep="\n")' | sed '/^$/d')
  if [ ${#entries[@]} -eq 0 ]; then
    echo '{"ok": true, "paranoid": true, "results": []}' > "$OUT/verify.json"
    echo "no entries affected"
    exit 0
  fi
  (cd "$TREE" && fca verify --paranoid --out "$OUT/verify.json" "${entries[@]}" > /dev/null) || status=$?
  python3 -I -c 'import json,sys
for r in json.load(open(sys.argv[1]))["results"]: print(r["entry"], r["result"], *r["reasons"][:3], sep=" | ")
' "$OUT/verify.json"
  exit ${status:-0}
  ;;
*) echo "unknown job $job" >&2; exit 2 ;;
esac
