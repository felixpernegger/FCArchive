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
- **CI check** (`fcarchive validate --base <base sha>`): reports every non-allowlisted path a PR
  touches, and fails unless the PR comes from a maintainer. The exact signal is decided in M4, either
  author association or the bot that opens bump PRs. Regenerating the challenges and configs must
  give a zero diff.
- **CODEOWNERS:** `* @maintainers` plus explicit lines for the trusted directories. Untrusted paths
  get no owner, so they don't require maintainer review for the ownership check, but still need the
  required status checks.
- **Branch protection on `main`:** required status checks, required CODEOWNERS review, no force-push,
  linear history.

Why an allowlist: a new top-level file (e.g. a second lakefile, a `.github` workflow) is trusted by
default, which fails closed.

## Sandbox and `.lake` hygiene
Comparator builds and exports the challenge before the solution, and its trust model assumes the
solution was never built beforehand. CI therefore runs each entry from a `.lake` restored from a
trusted cache (Mathlib cache plus FC built from the pin), and never runs a plain `lake build` of
solutions outside comparator.

Backend (route A, FC on Lean 4.33.1): standalone `leanprover/comparator` `v4.33.0` with `lean4export`
`v4.33.0` and landrun, wrapped in `systemd-run --property=RestrictAddressFamilies=~AF_UNIX` (landrun
hole, fixed in Linux 7.1). The wrapper fails closed if Landlock is unavailable, because comparator
calls landrun with `--best-effort`. When FC reaches Lean ≥ 4.35, the wrapper switches to
`lake comparator --paranoid`, which needs bwrap with user namespaces. On Ubuntu 24.04 that means an
AppArmor profile, the sysctl, or a setuid bwrap.

## Entries
`entries/<p>.toml`, one per FC file (draft schema, finalised in M3):

```toml
fc_module = "FormalConjectures.ErdosProblems.«125»"   # must equal the path-derived module
theorems  = ["Erdos125.erdos_125"]                    # fully qualified, must exist in pinned FC
source    = "https://…"                               # original (informal or formal) source

[[authors]]
name   = "…"
github = "…"

[provenance]
ai_assistance = "none"        # none | assisted | generated
ai_tools      = []
notes         = ""
```

## Ledger (invariant 7)
One JSON file per record: `ledger/records/<YYYY-MM>/<timestamp>-<slug>-<archive sha7>.json`.
Using one file per record avoids merge conflicts and makes "append-only" checkable: CI rejects any
diff under `ledger/` whose status is not `A` (added). A record holds the entry, FC declarations, FC
commit, archive commit, toolchain, kernels, result (`ok`, `rejected`, `stale`, `needs-repair`,
`superseded`), timestamp, statement fingerprint, and `supersedes` (the previous record id). An entry's
current status is that of its latest record.

## FC bumps
`bump-fc <commit>` updates the pin (lakefile + manifest), regenerates challenges and configs, finds
the entries whose FC file changed between the old and new pin, re-verifies only those, and classifies
each one:
- `ok`: still accepted.
- `stale`: the FC statement or definitions changed and the old solution no longer matches.
- `needs-repair`: the statement is unchanged but the proof broke, e.g. Mathlib drift.

These results are written as new ledger records.

## Deviations from the original brief
- The root is `FCArchive/` rather than `Archive/`, because Mathlib defines a library `Archive`.
- There are no generated challenge modules: `challenge_module` names the FC module directly (M2).
- The core of `validate`/`verify` landed in M2, because the negative suite needs entry-level checks.
- Comparator route A (standalone, Lean 4.33.1) for now, since FC is below 4.35. See `docs/RECON.md` §3.
- The "answer placeholder" is defined against FC's current `@[question]` mechanism; `answer()` is
  deprecated. See `docs/RECON.md` §2.
