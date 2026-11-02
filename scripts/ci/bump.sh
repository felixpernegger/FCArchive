#!/usr/bin/env bash
# Scheduled FC bump: move the pin to FC main's head, re-verify, open a PR *in this repo only*.
#
# Usage: scripts/ci/bump.sh OUT     (run in a main checkout; env PUSH=1 + GH_TOKEN to push and open the PR)
set -euo pipefail
OUT=${1:?out}
CODE=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
cd "$CODE"
fca() { python3 -I "$CODE/scripts/fcarchive.py" "$@"; }
FC_URL=https://github.com/google-deepmind/formal-conjectures.git
pins=(lakefile.toml lake-manifest.json lean-toolchain)

new=$(git ls-remote "$FC_URL" refs/heads/main | cut -f1)
old=$(python3 -I -c 'import tomllib; print(tomllib.load(open("lakefile.toml","rb"))["require"][0]["rev"])')
[[ "$new" =~ ^[0-9a-f]{40}$ ]] || { echo "cannot resolve FC main" >&2; exit 2; }
if [ "$new" = "$old" ]; then echo "FC pin is up to date ($old)"; exit 0; fi
branch="bump/fc-${new:0:12}"
if git ls-remote --exit-code origin "refs/heads/$branch" >/dev/null 2>&1; then
  echo "$branch already proposed"; exit 0
fi

status=0
fca bump-fc "$new" --paranoid --out "$OUT/bump.json" > /dev/null || status=$?
if ! python3 -I -c 'import json,sys; sys.exit(0 if "results" in json.load(open(sys.argv[1])) else 1)' "$OUT/bump.json"; then
  echo "bump refused or failed before verification:"; cat "$OUT/bump.json"
  git checkout -- "${pins[@]}"
  exit 1
fi
other=$(git status --porcelain --untracked-files=no | awk '{print $2}' | grep -vxF -e lakefile.toml -e lake-manifest.json -e lean-toolchain || true)
[ -z "$other" ] || { echo "bump touched more than the pin files: $other" >&2; exit 1; }

fca bump-pr-body "$OUT/bump.json" > "$OUT/body.md"
cat "$OUT/body.md"
if [ "${PUSH:-0}" = 1 ]; then
  git switch -c "$branch"
  git add "${pins[@]}"
  git -c user.name="fcarchive-bump[bot]" -c user.email="fcarchive-bump@users.noreply.github.com" \
      commit -qm "bump: Formal Conjectures ${old:0:12} -> ${new:0:12}"
  git push origin "HEAD:refs/heads/$branch"
  gh pr create --base main --head "$branch" --title "Bump Formal Conjectures to ${new:0:12}" --body-file "$OUT/body.md"
fi
exit $status
