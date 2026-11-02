#!/usr/bin/env bash
# Post (or update) the PR results comment. Runs in the workflow_run workflow with *default-branch code*;
# the artifact directory DIR is untrusted data.
#
# Usage: scripts/ci/comment.sh DIR    (env: GH_TOKEN REPO RUN_HEAD_SHA; DRY_RUN=1 = print only)
set -euo pipefail
DIR=${1:?dir}
CODE=$(cd "$(dirname "$0")/../.." && pwd)
: "${REPO:?}" "${RUN_HEAD_SHA:?}"
[[ "$RUN_HEAD_SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "bad head sha" >&2; exit 2; }

# The PR number comes from the artifact, so it is only trusted after GitHub confirms that this
# PR's head is the commit the run was for.
pr=$(python3 -I -c 'import json,sys
try:
    n = json.load(open(sys.argv[1]))["pr_number"]
except Exception:
    n = 0
print(n if isinstance(n, int) and 0 < n < 10**7 else 0)' "$DIR/meta.json")
[ "$pr" != 0 ] || { echo "no valid PR number in artifact" >&2; exit 1; }
head=$(gh api "repos/$REPO/pulls/$pr" --jq .head.sha)
[ "$head" = "$RUN_HEAD_SHA" ] || { echo "PR #$pr head $head is not the run's head $RUN_HEAD_SHA; not commenting" >&2; exit 0; }

body=$(mktemp)
python3 -I "$CODE/scripts/fcarchive.py" comment-body "$DIR" > "$body"
if [ "${DRY_RUN:-0}" = 1 ]; then cat "$body"; exit 0; fi
existing=$(gh api --paginate "repos/$REPO/issues/$pr/comments" \
  --jq '.[] | select(.user.login == "github-actions[bot]" and (.body | startswith("<!-- fcarchive-results -->"))) | .id' | head -1)
if [ -n "$existing" ]; then
  gh api -X PATCH "repos/$REPO/issues/comments/$existing" -F "body=@$body" > /dev/null
else
  gh api "repos/$REPO/issues/$pr/comments" -F "body=@$body" > /dev/null
fi
echo "commented on #$pr"
