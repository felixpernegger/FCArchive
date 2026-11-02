# GitHub setup (one-time, by the maintainer)

Everything here is configuration that tooling can't do from a local checkout. The workflows are in
`.github/workflows/`, and their logic is in `scripts/ci/`, where you can run all of it locally (see the
end of this file).

## 1. Create the repository and push both branches

```sh
gh repo create <GITHUB_USER>/<REPO_NAME> --private --source . --remote origin
git push origin main
git push origin ledger          # the ledger branch, checked out locally at ledger/
```

Create the `ledger` branch **before** the first push to `main`, because the main workflow checks it out.

## 2. Actions settings (Settings → Actions → General)

- **Actions permissions:** "Allow <owner>, and select non-<owner>, actions", with both "created by
  GitHub" and "Marketplace verified creators" **unticked**, and this list:
  `actions/checkout@*, actions/cache/*, actions/upload-artifact@*, actions/download-artifact@*,
  actions/create-github-app-token@*`. `actions/cache/*` covers the `restore` and `save` sub-actions.
  Turn on **"Require actions to be pinned to a full-length commit SHA"**; all workflows already pin by SHA.
- **Fork pull request workflows:** while the repository is **private**, GitHub doesn't run workflows
  for fork PRs at all (and the approval setting doesn't apply). When it goes public, require approval
  for **all external contributors**: PR jobs run untrusted Lean inside comparator's sandbox, and
  approval stops drive-by resource abuse.
- **Workflow permissions:** "Read repository contents and packages permissions", and leave
  "Allow GitHub Actions to create and approve pull requests" **off**. Workflows that need more
  request it explicitly: `main.yml` asks for `contents: write`, `pr-results.yml` for
  `pull-requests: write`.

## 3. Rulesets (Settings → Rules → Rulesets)

**`main`** (target: default branch), as configured on 2026-11-02:
- Require a pull request before merging, with **0** required approvals. With a single maintainer,
  GitHub never lets a PR's author approve their own PR, so requiring an approval (or a Code Owner
  review) would block every maintainer and bump PR. Merging a contributor PR is the review. When a
  second maintainer joins, raise this to 1 approval plus Code Owner review.
- Require status checks: **`gate`** and **`verify`** (added manually), with branches required to be
  up to date. Don't add `verify and record`: that's the `main` workflow's job and never runs on PRs.
- Block force pushes. Restrict deletions. Require linear history.
- **No bypass actors.** No bot ever writes to `main`; the ledger lives on its own branch.

**`ledger`** (target: branch `ledger`):
- Block force pushes. Restrict deletions.
- Leave updates unrestricted: the main workflow pushes with the built-in token.
- GitHub reads push-triggered workflows from the pushed branch, and `ledger` holds no workflows, so
  pushes to it trigger nothing. The `ledger-history` check therefore runs from `main` instead: in
  every `main` run before appending, daily, and after each `main` run (`ledger guard`). It checks the
  whole history: linear, and only additions of well-formed records.

## 4. Code owners

`.github/CODEOWNERS` assigns `* @felixpernegger`. When you add a maintainer, add them to both
`.github/CODEOWNERS` and `.github/maintainers.json`, in one maintainer PR.

## 5. Maintainer allowlist

`.github/maintainers.json` lists who may change trusted paths, matched by **numeric GitHub id**. CI
always reads it from the PR's **base** commit, so a PR can't add its own author. Trusted changes are
accepted only from same-repository branches, never from forks. Find an id with
`gh api users/<login> --jq .id`.

## 6. Bump bot (GitHub App)

The scheduled `bump` workflow opens PRs with a GitHub App token. A PR opened with the workflow's
own token would not trigger the `PR` workflow, so it would get no required checks.

1. Create a GitHub App (Settings → Developer settings → GitHub Apps), for example `fcarchive-bump`.
   Disable the webhook. Repository permissions: **Contents: read and write**, **Pull requests:
   read and write**, Metadata: read. Install it on **this repository only**.
2. Store its client id as the repository **variable** `BUMP_APP_CLIENT_ID`, and a private key as the
   repository **secret** `BUMP_APP_PRIVATE_KEY`.
3. Add its bot user to `.github/maintainers.json` with `"scope": "pin"`, so the gate lets it change
   only `lakefile.toml`, `lake-manifest.json` and `lean-toolchain`:
   `gh api 'users/fcarchive-bump[bot]' --jq .id`.
4. Branch protection still applies: you review and merge every bump PR.

## 7. What runs where

| Workflow | Trigger | Token | What it does |
|---|---|---|---|
| `PR` | `pull_request` | read-only | `gate` (base code: trusted paths, allowlist, schema, FC pin); `verify` (comparator `--paranoid` on changed entries); uploads `results-*` |
| `PR results` | `workflow_run` of `PR` | `pull-requests: write` | Default-branch code reads the artifact as data, confirms the PR's head equals the run's head, then posts or updates one comment |
| `main` | push to `main`; manual "Run workflow" (re-verifies **all** entries; main only) | `contents: write` | Verifies affected entries, writes ledger records, pushes **only** the `ledger` branch (credentials only in that last step) |
| `ledger guard` | daily, after `main`, manual | read-only | Whole `ledger` history: linear, only additions of well-formed records |
| `bump` | daily 05:17 UTC, manual | App token, last step only | `bump-fc` to FC main, re-verify, open a PR in this repo |

Required checks for merging: `gate` and `verify`.

## 8. Things I could not test from here

- **No workflow has run on GitHub.** Everything they call was run locally: `scripts/ci/pr.sh gate|verify`,
  `main.sh record`, `bump.sh run`, `ledger-guard.sh`, `sandbox.sh`, `comment-body`. The GitHub-only
  steps are untested: artifact upload/download, the API calls in `comment.sh` and `bump.sh propose`,
  the App token, and the cache save/restore pairing.
- **`COMPARATOR_SYSTEMD=system`**, the CI sandbox mode (`sudo -n systemd-run --uid=… PrivateNetwork=yes`),
  needs passwordless sudo, which this machine doesn't have. If it can't run, `sandbox.sh` and the
  wrapper's preflight fail closed.
- **The runner kernel's Landlock ABI** is unknown until the first run; `sandbox.sh` prints it. Below
  ABI 3 the workflows fail closed. See `scripts/comparator` for why 3 is the floor.
- **Workflow syntax:** `actionlint` was not run, because installing it was not permitted in this session.
  Run it once locally:
  `GOBIN=$PWD/.tools/bin .tools/go/bin/go install github.com/rhysd/actionlint/cmd/actionlint@v1.7.12 && .tools/bin/actionlint`.
  `tests/test_fcarchive.py` checks the security rules: SHA pins, no `${{ }}` in `run:`, no
  `pull_request_target`, explicit permissions, no persisted credentials, and no cache saves in PR workflows.

## 9. Running CI locally

```sh
# PR gate and verify: base code in a worktree, PR tree = your checkout with the change
git worktree add --detach /tmp/base main && ln -s "$PWD/.tools" /tmp/base/.tools
BASE_SHA=$(git rev-parse main) AUTHOR_ID=188575194 HEAD_REPO=me/x BASE_REPO=me/x \
  /tmp/base/scripts/ci/pr.sh gate . out
BASE_SHA=$(git rev-parse main) /tmp/base/scripts/ci/pr.sh verify . out
scripts/fcarchive comment-body out          # the comment that would be posted

BEFORE_SHA=$(git rev-parse HEAD~1) scripts/ci/main.sh record . out   # commits to the local ledger branch
scripts/ci/bump.sh run . out                # no-op while the pin equals FC main
scripts/ci/sandbox.sh
```
