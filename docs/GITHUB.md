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
  The settings form re-ticked both boxes on save (2026-11-03); the API sets them reliably:
  `gh api -X PUT repos/<owner>/<repo>/actions/permissions/selected-actions --input -` with
  `{"github_owned_allowed": false, "verified_allowed": false, "patterns_allowed": [<the list above>]}`.
  Check with `gh api repos/<owner>/<repo>/actions/permissions/selected-actions`.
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

## 6. The archive's GitHub App (`fcarchive-bot`)

One App serves two purposes.

**The unforgeable `trusted-paths` check.** GitHub runs a PR's workflows from the PR's own copy of
`.github/workflows/`, so a malicious PR can replace `gate` and `verify` with jobs that just succeed.
The `trusted paths` workflow is immune to that:
- It runs on `pull_request_target`, which always uses `main`'s workflow file and scripts.
- It never checks out or executes PR code. The PR's changed files come from the GitHub API and are
  read as data.
- It posts its verdict as a check run **by this App**.

In the ruleset, `trusted-paths` is required with this App as the only accepted source. GitHub then
blocks the merge if the status comes from anyone else, for example a same-named job in the PR.

**Bump PRs.** The scheduled `bump` workflow opens PRs with the App's token. A PR opened with the
workflow's own token would not trigger the `PR` workflow, so its required checks would never run.

Setup:
1. Create a GitHub App (Settings → Developer settings → GitHub Apps → New), e.g. `fcarchive-bot`.
   Untick "Webhook → Active". Repository permissions: **Checks: read and write**, **Contents: read and
   write**, **Pull requests: read and write**, Metadata: read. "Where can this app be installed": only
   on this account.
2. Generate a private key: App settings → Credentials → Key pairs → New key (it downloads a `.pem`;
   delete it once stored as the secret). Install the App (sidebar "Install App") on **this repository only**.
3. Repository → Settings → Secrets and variables → Actions: add the **variable**
   `FCARCHIVE_APP_CLIENT_ID` (the App's client ID) and the **secret** `FCARCHIVE_APP_PRIVATE_KEY`
   (the whole `.pem` content).
4. Add the App's bot user to `.github/maintainers.json` with `"scope": "pin"` (pin files only):
   `gh api 'users/fcarchive-bot[bot]' --jq .id`.
5. After the first PR shows a `trusted-paths` check by the App: in the `main` ruleset, under
   "Require status checks", add **`trusted-paths`** and set its source to **fcarchive-bot**, not
   "any source". GitHub can only offer the App as a source once it has posted a check.

### What the checks can and cannot prove

| Check | Runs from | Can a malicious PR fake it? |
|---|---|---|
| `gate`, `verify` | the PR's own workflow file | **Yes**, in principle. They catch honest mistakes, and give contributors comparator feedback. |
| PR results comment | `main` (`workflow_run`) | It is built from the PR's artifact, so its content can be faked. Its gate line is only as good as `gate`. |
| `trusted-paths` | `main` (`pull_request_target`), posted by the App | **No**: main's code, GitHub API data, App-only source. |
| Ledger records | `main` workflow after merge, with main's code | **No**: a bad solution is recorded as `rejected`, never as `ok`. |

So an outside PR cannot get trusted files merged without your review, and nothing unverified ever
reaches the ledger as `ok`. Before `trusted-paths` is required, check the "Files changed" tab of
every outside PR yourself.

## 7. What runs where

| Workflow | Trigger | Token | What it does |
|---|---|---|---|
| `PR` | `pull_request` | read-only | `gate` (base code: trusted paths, allowlist, schema, FC pin); `verify` (comparator `--paranoid` on changed entries); uploads `results-*` |
| `PR results` | `workflow_run` of `PR` | `pull-requests: write` | Default-branch code reads the artifact as data, confirms the PR's head equals the run's head, then posts or updates one comment |
| `main` | push to `main`; manual "Run workflow" (re-verifies **all** entries; main only) | `contents: write` | Verifies affected entries, writes ledger records, pushes **only** the `ledger` branch (credentials only in that last step) |
| `ledger guard` | daily, after `main`, manual | read-only | Whole `ledger` history: linear, only additions of well-formed records |
| `bump` | daily 05:17 UTC, manual | App token, last step only | `bump-fc` to FC main, re-verify, open a PR in this repo |
| `trusted paths` | `pull_request_target` | App token (checks write) | From main's code and the API file list, never PR code: posts the `trusted-paths` check |

Required checks for merging: `gate`, `verify`, and (once the App exists) `trusted-paths` with source
= the App.

## 8. Status of the setup (2026-11-03)

Tested on GitHub (runner kernel Landlock ABI 8, `COMPARATOR_SYSTEMD=system`):
- `PR`: `gate` (incl. maintainer self-tests) and `verify` (comparator, Lean kernel + nanoda);
  artifact upload/download; the `PR results` comment.
- `trusted paths`: App token, API file listing, the check run posted by `fcarchive-bot`; it is
  required in the `main` ruleset with the App as its only source.
- `main`: records to the `ledger` branch; `ledger guard`; cache save/restore.
- `bump` (dispatched): no FC change at the time, so `bump.sh propose` and a bump PR are still untested.
- `actionlint` v1.7.12: no findings. Rerun after workflow edits:
  `GOBIN=$PWD/.tools/bin .tools/go/bin/go install github.com/rhysd/actionlint/cmd/actionlint@v1.7.12 && .tools/bin/actionlint`.

`tests/test_fcarchive.py` checks the workflow security rules: SHA pins, no `${{ }}` in `run:`,
`pull_request_target` only in `trusted-paths.yml` and without PR checkout, explicit permissions, no
persisted credentials, and no cache saves in PR workflows.

## 9. Running CI locally

```sh
# PR gate and verify: base code in a worktree, PR tree = your checkout with the change
git worktree add --detach /tmp/base main && ln -s "$PWD/.tools" /tmp/base/.tools
BASE_SHA=$(git rev-parse main) AUTHOR_ID=188575194 HEAD_REPO=me/x BASE_REPO=me/x \
  /tmp/base/scripts/ci/pr.sh gate . out
BASE_SHA=$(git rev-parse main) /tmp/base/scripts/ci/affected.sh .   # 0 entries: CI skips the Lean setup
BASE_SHA=$(git rev-parse main) /tmp/base/scripts/ci/pr.sh verify . out
scripts/fcarchive comment-body out          # the comment that would be posted

BEFORE_SHA=$(git rev-parse HEAD~1) scripts/ci/main.sh record . out   # commits to the local ledger branch
scripts/ci/bump.sh run . out                # no-op while the pin equals FC main
scripts/ci/sandbox.sh
```
