# FC Archive: working notes for agents

A standalone archive of proofs of statements from Formal Conjectures (FC,
https://github.com/google-deepmind/formal-conjectures). Every proof is checked by comparator
against FC's own statement. See `docs/DESIGN.md` for the rationale and `docs/RECON.md` for verified
facts about FC and the tools.

**Phase 1: FC is read-only for us.** Never open issues or PRs, comment on, or push to FC or any other
upstream repository.

## Invariants (do not weaken; stop and ask if reality conflicts)

1. **No statements of our own.** Challenges are generated from FC at the pinned commit. An entry
   naming a declaration that does not exist in the pinned FC must fail.
2. **FC pin.** FC is a Lake dependency pinned to a commit reachable from `main` of
   `https://github.com/google-deepmind/formal-conjectures`. Never a fork. CI validates the URL in
   `lakefile.toml` and `lake-manifest.json` and checks reachability.
3. **Trusted vs untrusted.** Contributors may change only the untrusted paths:
   - `FCArchive/Solutions/**.lean`
   - `FCArchive/Lemmas/**.lean`
   - `entries/**.toml`

   Everything else is trusted (allowlist, so new paths default to trusted): `lakefile.toml`,
   `lake-manifest.json`, `lean-toolchain`, `FCArchive/Challenges/**`, `comparator/**`, `ledger/**`,
   `scripts/**`, `tools/**`, `tests/**`, `.github/**`, docs. Trusted files are produced by tooling or
   changed only by maintainers. This is enforced by CI (`validate --base <ref>`), CODEOWNERS and
   branch protection.
4. **One solution module per FC file, mirroring the FC path:**
   `FormalConjectures/ErdosProblems/125.lean` → `FCArchive/Solutions/ErdosProblems/125.lean`.
   - It contains the FC-local definitions **copied verbatim** (including `local notation`,
     `set_option`, namespaces, `open`s), plus the solved theorems with proofs, under the **same fully
     qualified names**.
   - It must **not** import its own FC problem module (the names would clash).
   - It may import Mathlib, `FormalConjecturesUtil`, `FormalConjecturesForMathlib`, `FCArchive.Lemmas.*`,
     and any *other* FC problem module that the FC file itself imports (59 FC files do this).
5. **Answer must be fixed by FC.** Reject an entry if, at the pinned commit:
   - a `sorryAx` is reachable from the target theorem's *type* through FC-local definitions
     (e.g. `<thm>.answer := sorry` for `@[question value]`). This is checked explicitly at the Lean
     level; don't rely on comparator failing incidentally;
   - or the theorem is `@[question]` (yes/no) and still `category research open`. It becomes eligible
     once FC re-tags it `research solved`;
   - or the FC file contains the deprecated `answer(` (its `answer(sorry) : Prop` elaborates to `True`
     and leaves no trace in the term).

   **Never use comparator's `definition_names`.**
6. **Axioms.** `permitted_axioms = ["propext", "Quot.sound", "Classical.choice"]`, nothing else. This
   rejects `native_decide`, `bv_decide`, etc. by design.
7. **Ledger is append-only.** Verification results go to `ledger/records/`. Existing record files are
   never modified or deleted. A status change (`stale`, `needs-repair`, `superseded`) is a *new*
   record that references the record it supersedes.

## Layout

| Path | Trust | What |
|---|---|---|
| `FCArchive/Solutions/<fc path>.lean` | untrusted | solution modules (invariant 4) |
| `FCArchive/Lemmas/**.lean` | untrusted | helper lemmas; never import FC problem modules |
| `entries/<fc path>.toml` | untrusted | metadata: FC module, theorem names, authors, provenance (incl. AI assistance), source link |
| `FCArchive/Challenges/<fc path>.lean` | trusted, generated | thin challenge modules |
| `comparator/<fc path>.json` | trusted, generated | comparator configs |
| `ledger/records/**.json` | trusted, append-only | verification records |
| `scripts/` | trusted | `fcarchive` CLI (Python 3 stdlib only), comparator wrapper |
| `tools/` | trusted | pinned external tool versions and install scripts; trusted Lean checks |
| `tests/` | trusted | negative test suite and fixtures |

`<fc path>` is relative to `FormalConjectures/` (e.g. `ErdosProblems/125`, `Arxiv/1609.08688/sIncreasingrTuples`).
Module names quote every component that is not a plain identifier:
`FCArchive.Solutions.ErdosProblems.«125»`, `FormalConjectures.Arxiv.«1609.08688».sIncreasingrTuples`.

The root namespace is `FCArchive`, not `Archive`, because Mathlib already defines a `lean_lib Archive`
with root module `Archive`.

## Commands

```sh
lake update                 # only via bump-fc; regenerates lake-manifest.json (trusted)
lake exe cache get          # Mathlib cache (FC has no cache; FC modules build from source)
lake build                  # default target: FCArchiveLemmas
lake build FormalConjecturesUtil
```

Planned (M2/M3): `scripts/fcarchive {scaffold,generate,validate,verify,ledger-record,bump-fc}` and
`scripts/comparator` (wrapper; backend = standalone comparator on 4.33.x, later `lake comparator`).

## Tool pins

- Lean `v4.33.1` (= FC's `lean-toolchain`). Mathlib via FC's manifest (`v4.33.1`, `0df444a3…`).
- FC `7bdc4a42f24c0316f81c73b26121794b2bed96a3` (main, 2026-11-02).
- Comparator route A: `leanprover/comparator` `v4.33.0`, `leanprover/lean4export` `v4.33.0`,
  `Zouuup/landrun` at a pinned commit. Pins will live in `tools/`.
- **Never pass `--inadvisably-no-sandbox`** (lake comparator) or a fake landrun outside local trusted
  development, and never in CI.

## Working rules

- Don't invent CLI flags or APIs: check `--help` or the source, and record versions here or in `docs/`.
- Never build untrusted code (solutions, lemmas) outside comparator's sandbox in a `.lake` that is
  later used to build or export a challenge. Every verification starts from a trusted `.lake`.
- Small commits with clear messages.
