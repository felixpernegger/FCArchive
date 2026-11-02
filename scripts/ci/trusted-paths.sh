#!/usr/bin/env bash
# Unforgeable trusted-paths check. Runs in `pull_request_target`, i.e. with *main's* code; it never
# checks out or executes PR code. The PR's changed files come from the GitHub API, the few PR-head
# files it needs (changed comparator configs and their entries) are fetched as data, and the verdict
# is posted as a check run *by the archive's GitHub App*. Required in the main ruleset with that App
# as the only accepted source, so a same-named job in a PR's own workflow cannot satisfy it.
#
# Usage: scripts/ci/trusted-paths.sh OUT
#   env: GH_TOKEN (App token, checks:write) REPO PR_NUMBER HEAD_SHA AUTHOR_ID HEAD_REPO; DRY_RUN=1 = don't post
set -euo pipefail
OUT=$(realpath -m "${1:?out}"); mkdir -p "$OUT/contents"
CODE=$(cd "$(dirname "$0")/../.." && pwd)
fca() { FCARCHIVE_ROOT="$CODE" python3 -I "$CODE/scripts/fcarchive.py" "$@"; }
: "${REPO:?}" "${HEAD_REPO:?}"
[[ "${PR_NUMBER:-}" =~ ^[0-9]+$ && "${AUTHOR_ID:-}" =~ ^[0-9]+$ && "${HEAD_SHA:-}" =~ ^[0-9a-f]{40}$ ]] \
  || { echo "bad PR_NUMBER / AUTHOR_ID / HEAD_SHA" >&2; exit 2; }

head_now() { gh api "repos/$REPO/pulls/$PR_NUMBER" --jq .head.sha; }
before=$(head_now)
changed=$(gh api "repos/$REPO/pulls/$PR_NUMBER" --jq .changed_files)
gh api --paginate "repos/$REPO/pulls/$PR_NUMBER/files?per_page=100" \
  --jq '.[] | {filename, status, previous_filename}' > "$OUT/files.jsonl"
python3 -I -c 'import json,sys; json.dump([json.loads(l) for l in open(sys.argv[1]) if l.strip()], open(sys.argv[2], "w"))' \
  "$OUT/files.jsonl" "$OUT/files.json"

# PR-head copies of changed configs and their entries. Paths are untrusted: only strict config paths.
python3 -I -c '
import json, re, sys
seg = r"[A-Za-z0-9_][A-Za-z0-9_.\-]*"
pat = re.compile(rf"comparator/(?:{seg}/)*{seg}\.json")
for f in json.load(open(sys.argv[1])):
    p = f.get("filename") or ""
    if f.get("status") != "removed" and pat.fullmatch(p) and ".." not in p.split("/"):
        print(p)
        print("entries/" + p[len("comparator/"):-len(".json")] + ".toml")
' "$OUT/files.json" | while read -r path; do
  mkdir -p "$OUT/contents/$(dirname "$path")"
  gh api -H "Accept: application/vnd.github.raw" "repos/$REPO/contents/$path?ref=$HEAD_SHA" \
    > "$OUT/contents/$path" 2>/dev/null || rm -f "$OUT/contents/$path"
done

status=0
fca trusted-paths --files "$OUT/files.json" --changed-files "$changed" --contents "$OUT/contents" \
    --author-id "$AUTHOR_ID" --head-repo "$HEAD_REPO" --base-repo "$REPO" > "$OUT/verdict.json" || status=1
after=$(head_now)
python3 -I - "$OUT/verdict.json" "$HEAD_SHA" "$before" "$after" > "$OUT/summary.md" <<'PY'
import json, sys
v, head, before, after = json.load(open(sys.argv[1])), *sys.argv[2:]
lines = []
if not (head == before == after):
    lines.append("The PR head changed while it was being checked; the new head gets its own check.")
lines.append(f"Maintainer: `{v.get('maintainer') or 'no'}`, same-repository branch: `{v.get('same_repo')}`, files: {v.get('files')}.")
problems = v.get("violations", [])
if problems:
    lines += ["", "Changes contributors may not make (file names are PR data, shown inert):", "~~~text",
              *[str(p).replace("~~~", "~ ~ ~")[:500] for p in problems[:100]], "~~~"]
notes = v.get("maintainer_notes", [])
if notes:
    lines += ["", "Trusted paths changed (allowed for this maintainer):", "~~~text",
              *[str(p).replace("~~~", "~ ~ ~")[:500] for p in notes[:100]], "~~~"]
print("\n".join(lines))
PY
if [ "$status" = 0 ] && [ "$HEAD_SHA" = "$before" ] && [ "$HEAD_SHA" = "$after" ]; then
  conclusion=success; title="Only contributor paths changed, or a maintainer changed trusted paths"
else
  conclusion=failure; title="Trusted paths changed by a non-maintainer, or the PR changed during the check"
fi
cat "$OUT/summary.md"
echo "trusted-paths: $conclusion"
if [ "${DRY_RUN:-0}" = 1 ]; then exit 0; fi
gh api -X POST "repos/$REPO/check-runs" -f name=trusted-paths -f head_sha="$HEAD_SHA" -f status=completed \
  -f conclusion="$conclusion" -f "output[title]=$title" -F "output[summary]=@$OUT/summary.md" > /dev/null
