# Design

## Goal
Host proofs of Formal Conjectures (FC) statements, and accept a proof only if it proves *exactly*
FC's statement at a pinned FC commit, uses only `propext`, `Quot.sound` and `Classical.choice`, and is
accepted by the kernel(s). FC is read-only for us. The invariants are listed in `CLAUDE.md`.

## Flow

```
entries/<p>.toml ──(generate)──▶ comparator/<p>.json   [trusted; challenge_module = FC module]
        │                                 │
        ├──(validate: schema, fc_check, imports)
        ▼                                 ▼
FCArchive/Solutions/<p>.lean ──▶ comparator (sandboxed build+export, kernel replay) ──▶ result JSON
                                                                                   │
                                                          (main only) ledger-record ─▶ ledger/records/
```

1. **Challenge.** `challenge_module` is the FC problem module itself, e.g.
   `FormalConjectures.Wikipedia.CarmichaelTotient`, built from the pinned FC package. The statement
   therefore comes from FC and from nowhere else. M2 showed that a thin wrapper module works equally
   well (`docs/VERIFICATION.md`), but it adds a trusted file without adding any guarantee, so there
   are no `FCArchive/Challenges/` files.
2. **Solution.** It mirrors the FC file: verbatim FC-local definitions plus proofs, under the same
   names. Comparator checks that every declaration the statement depends on is identical in both
   environments, so a changed definition or statement is a mismatch.
3. **Pre-checks (`validate`)** happen before any untrusted code is built. They check the schema, that
   the declaration exists in the pinned FC, that the answer is fixed (Lean-level: no `sorryAx`
   reachable from the statement type through FC-local constants, plus the category/question rule), that
   the solution doesn't import its own FC module, and that only untrusted paths changed relative to
   the base ref. The Lean-level checks run as a trusted `lean_exe` (in `tools/`) that imports only FC,
   never solutions.
4. **Verify.** Comparator runs once per entry with `permitted_axioms` fixed, never `definition_names`.

## Trust boundary (invariant 3)
The allowlist of untrusted paths is `FCArchive/Solutions/**.lean`, `FCArchive/Lemmas/**.lean` and
`entries/**.toml`. Anything else is trusted. It is enforced three ways:
- **CI check** (`fcarchive validate --base <base sha>`): fails on every non-allowlisted path a PR
  touches, unless the change is a maintainer's (`--allow-trusted`; the signal is decided in M4).
  Further rules:
  - Untrusted files must be regular files: symlinks and submodules are rejected.
  - Deleting an entry or solution is a maintainer action.
  - Generated `comparator/**` files may change only if they are byte-identical to what `generate`
    produces from the entries.
  - `ledger/**` is never touched by a PR; only the main-branch workflow appends records.
  - **CI runs the base revision's `scripts/` and `tools/` against the PR tree**, so a PR cannot
    change the checker that judges it.
- **CODEOWNERS:** `* @maintainers` plus explicit lines for the trusted directories. Untrusted paths
  get no owner, so they don't require maintainer review for the ownership check, but still need the
  required status checks.
- **Branch protection on `main`:** required status checks, required CODEOWNERS review, no force-push,
  linear history.

Why an allowlist: a new top-level file (e.g. a second lakefile, a `.github` workflow) is trusted by
default, which fails closed.

## CI (M4)
Workflows are thin wrappers around `scripts/ci/*.sh`. GitHub settings and the trigger/token table
are in `docs/GITHUB.md`.
- **PR**: `gate` then `verify`, under `pull_request` with a read-only token and no secrets. Both
  check out the merge commit as `tree/` and its first parent as `base/`, then run `base/`'s scripts
  with `FCARCHIVE_ROOT=tree`.
  - `gate` builds nothing. It runs `ci-gate` and `check-pin`, plus the PR's own unit tests if the
    author is an allowlisted maintainer on a same-repo branch.
  - `verify` builds only trusted parts outside the sandbox (`fc_check`, FC utilities), then runs
    comparator `--paranoid` on `changed` entries.
- **PR results** (`workflow_run`) holds the write token but checks out only default-branch code. It
  reads the artifact as data (`comment-body` renders it inert) and comments only after confirming
  with the API that the PR's head equals the run's head.
- **main**: re-runs `check-pin`, verifies changed entries (all of them if trusted infrastructure
  changed or `before` is unknown), writes records, runs `ledger-check`, then pushes `ledger` in a
  separate final step. That step is the only one with credentials.
- **bump**: `bump-fc` to FC main, then opens a PR with a GitHub App token. The App is in the
  allowlist with scope `pin`. Its token is created only after verification, for the propose step.
- **trusted paths** (`pull_request_target`, main's code, never PR code): fetches the PR's changed
  files from the API and checks the same path rules as `gate` (shared `classify_changes`).
  Changed comparator configs must equal what the PR's own entries generate; those files are fetched
  from the API as data. The result is posted as a check run by the archive's App and required with
  that App as the source. This is the unforgeable boundary: `gate` and `verify` run from the PR's
  own workflow file and can be faked by a malicious PR.
- **Caches**: elan, comparator tools, `~/.cache/mathlib`, and FC's build directory keyed per FC
  commit and toolchain. All are saved only by the `main` workflow, from trusted builds, before any
  solution is built. PR workflows only restore. The brief's "cache challenge exports per FC commit"
  isn't possible on route A, because comparator v4.33.0 has no `--challenge-from-export`. The FC
  build cache is the equivalent: the challenge build then only replays. Export caching comes with
  `lake comparator`.

## Sandbox and `.lake` hygiene
Comparator builds and exports the challenge before the solution, and its trust model assumes the
solution was never built beforehand. CI restores Mathlib and the FC build from trusted caches, and
never runs a plain `lake build` of solutions outside comparator.

Comparator's sandbox gives the builds write access to the project's whole `.lake` (comparator
`v4.33.0`, `safeLakeBuild`: `writablePaths := #[projectDir / ".lake"]`), and a solution can run
arbitrary IO while it elaborates (`#eval`). With Lake's default layout that includes every
dependency's build (`.lake/packages/…`) and the `fc_check` binary, so a second entry checked in the
same workspace could build its challenge from tampered files, or run them outside the sandbox
(`fc_check`, `lake build`, the wrapper's `lake env`). Found and demonstrated on 2026-11-03.
Therefore:
- The dependencies live in **`.deps/`** (`packagesDir` in `lakefile.toml` and the manifest; checked
  by `check-pin` and, fail-closed, by `scripts/comparator`). The sandbox can read them, not write them.
- `scripts/comparator` **deletes `.lake` before and after every run**. It only holds the archive's own
  build (lemmas, solutions, test cases, `fc_check`), which is rebuilt as needed: `fc_check` by
  `validate` (about 10 s), the rest inside the sandbox.
- Trusted Lean steps (`lake build` of the FC module, `fc_check`) therefore always see a `.lake` that
  no solution has written. The negative case `sandbox_writes` checks both halves.

Backend (route A, FC on Lean 4.33.1): standalone `leanprover/comparator` `v4.33.0` with `lean4export`
`v4.33.0` and landrun, wrapped in `systemd-run --property=RestrictAddressFamilies=~AF_UNIX` (landrun
hole, fixed in Linux 7.1). The wrapper fails closed if Landlock is unavailable, because comparator
calls landrun with `--best-effort`. When FC reaches Lean ≥ 4.35, the wrapper switches to
`lake comparator --paranoid`, which needs bwrap with user namespaces. On Ubuntu 24.04 that means an
AppArmor profile, the sysctl, or a setuid bwrap.

## Entries
`entries/<p>.toml`, one per FC file. Unknown keys are rejected. `fc_module` must equal the
path-derived module, `theorems` is non-empty with no duplicates, `authors` is non-empty and each
author has a `name`, and `ai_assistance` is one of the listed values. `unknown` is for proofs whose
author made no statement about AI use (e.g. ported from another repository); never guess `none`.
`scaffold DECL` writes it.

```toml
fc_module = "FormalConjectures.ErdosProblems.«125»"   # must equal the path-derived module
theorems  = ["Erdos125.erdos_125"]                    # fully qualified, must exist in pinned FC
source    = "https://…"                               # original (informal or formal) source

[[authors]]
name   = "…"
github = "…"

[provenance]
ai_assistance = "none"        # none | assisted | generated | unknown
ai_tools      = []
notes         = ""
```

## Ledger (invariant 7)
The ledger is the **`ledger` branch**, an orphan branch checked out as a worktree at `ledger/`
(gitignored on main). It lives there so that `main` can be protected with no bypass at all: the
main-branch workflow pushes records to `ledger` with the built-in token and never writes to `main`.
The `ledger` ruleset blocks force-pushes and deletion. `ledger-history` checks the whole branch:
linear history, root commit = README + records, every later commit only adds well-formed records. It
runs in every `main` run before appending, and daily from `main`. A push-triggered guard on `ledger`
would never fire: GitHub reads push workflows from the pushed branch, and that branch holds no workflows. The bootstrap records were *moved* there in M4; they are also still in `main`'s history.

One JSON file per record: `records/<YYYY-MM>/<timestamp>-<slug>-<archive sha7>.json` on that branch.
Files are created exclusively and never overwritten. Using one file per record avoids merge
conflicts and makes "append-only" checkable: `validate --base` rejects any change under `ledger/`
other than an added, well-formed record whose file name equals its id.

A record (schema 1) holds:
- `id`, `entry`, `fc_module`, `declarations` and `fc_commit`;
- `archive_commit` and `archive_dirty`;
- `lean_toolchain`, `kernels` (with versions) and `backend` (comparator, lean4export, landrun revs);
- `result`, `reasons` and `timestamp`;
- `statement_fingerprint` (placeholder: sha256 of the FC source file);
- `supersedes`.

`result` is one of:
- `ok`
- `rejected`: never accepted.
- `stale`: FC's statement or definitions moved; detected from comparator's mismatch messages or a
  failed `fc_check`.
- `needs-repair`: previously accepted, the statement is unchanged, and the proof broke.
- `superseded`: also written automatically when an entry file disappears.
- `error`: infrastructure; says nothing about the proof.

An entry's current status is the head of its `supersedes` chain. Timestamps are verification times,
so they only break ties.

`ledger-record` refuses a dirty tree, and refuses results that weren't produced at `HEAD`.
`ledger-mark` appends manual `stale`, `needs-repair` or `superseded` records.

## FC bumps
`bump-fc <commit>` resolves the commit in a blob-less mirror of FC's `main`, fetched from the
official URL, and refuses anything not reachable from `main`. It then diffs the old and new pins and
selects the affected entries:
- those whose FC file, or any FC problem module that file imports, changed;
- **all entries** if FC's `lean-toolchain`, `lake-manifest.json`, lakefile, `FormalConjecturesUtil`
  or `FormalConjecturesForMathlib` changed, since any statement or proof can depend on those. This
  goes beyond the brief's "entries whose FC file changed", which would miss Util/Mathlib-driven breakage.

Next it rewrites the pin, runs `lake update formal_conjectures`, rebuilds `fc_check`, re-runs
`check-pin`, and re-verifies only the affected entries. Each one is classified `ok`, `stale` or
`needs-repair`. The PR shows this report; the main-branch workflow writes the ledger records after
merge.

It fails closed in two cases:
- **A toolchain change** needs `--allow-toolchain-change`, after a maintainer has updated
  `tools/versions.env`, or switched `scripts/comparator` to `lake comparator` at Lean ≥ 4.35.
- **`fc_check` no longer builds** against the new FC. The checker reads FC's attribute extensions
  (`categoryExt`, `questionExt`), so a change to FC's attribute API has to be adapted to first. This
  happened in testing when bumping back to before FC introduced `@[question]`.

Tested on real FC history (2026-11-02):
- `7bdc4a42 → f5f23b44` (pre-`question`): refused, `fc_check` does not build.
- `f5f23b44 → 7bdc4a42`: both entries `ok`, and the manifest came out byte-identical to the committed one.
- `c77fdd44 → 7bdc4a42` with an extra entry for `WrittenOnTheWallII.Test.petersen_max_deg`, which
  was accepted at `c77fdd44`: FC redefined `PetersenGraph`, and the entry was classified `stale`
  ("theorem statement do not match").

No real `needs-repair` case exists in that history (same toolchain and Mathlib); it is unit-tested only.

## Deviations from the original brief
- The root is `FCArchive/` rather than `Archive/`, because Mathlib defines a library `Archive`.
- There are no generated challenge modules: `challenge_module` names the FC module directly (M2).
- The core of `validate`/`verify` landed in M2, because the negative suite needs entry-level checks.
- The ledger is a separate branch (`ledger`), not a directory on `main`, so `main` needs no bypass.
- Comparator's Landlock floor is ABI 3, not the local ABI 8: CI kernels are older, and seccomp covers
  what Landlock can't (reasoning in `scripts/comparator`).
- `bump-fc` re-verifies all entries when FC's Util, ForMathlib, manifest or toolchain change, not only
  entries whose FC file changed.
- `scaffold` copies the FC file verbatim, including FC's own proofs and the `sorry`s of non-target
  theorems, and does no textual surgery. Non-target `sorry`s are harmless: comparator checks only the
  targets, and a target whose proof uses a sorried lemma fails on `sorryAx`.
- Comparator route A (standalone, Lean 4.33.1) for now, since FC is below 4.35. See `docs/RECON.md` §3.
- The "answer placeholder" is defined against FC's current `@[question]` mechanism; `answer()` is
  deprecated. See `docs/RECON.md` §2.
