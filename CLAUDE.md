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
     qualified names**. It uses FC's header style (`module`, `public import …`,
     `@[expose] public section`), so that it elaborates the way the FC file does.
   - It must **not** import its own FC problem module (the names would clash).
   - It may import Mathlib, `FormalConjecturesUtil`, `FormalConjecturesForMathlib`, `FCArchive.Lemmas.*`,
     and any *other* FC problem module that the FC file itself imports (59 FC files do this).
5. **Answer must be fixed by FC.** Reject an entry if, at the pinned commit:
   - a `sorryAx` is reachable from the target theorem's *type* through FC-local definitions
     (e.g. `<thm>.answer := sorry` for `@[question value]`). This is checked explicitly at the Lean
     level; don't rely on comparator failing incidentally;
   - or the theorem has a `@[question]` attribute (either kind) and is still `category research open`.
     It becomes eligible once FC re-tags it `research solved`;
   - or an FC-local `axiom` or `opaque` (an uninterpreted unknown) is reachable from the statement;
   - or the FC file contains the deprecated `answer(` (its `answer(sorry) : Prop` elaborates to `True`
     and leaves no trace in the term).

   **Never use comparator's `definition_names`.**
   **"Same statement"** means what comparator checks: the target's kernel type and every constant
   reachable from it are equal up to binder names and binder annotations (`Expr.eqv`). So `{n}` vs
   `(n)` is accepted: same proposition, and decided acceptable on 2026-11-02. Anything else differing,
   including reducibility hints (`def` vs `abbrev`), is rejected.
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
| `comparator/<fc path>.json` | trusted, generated | comparator configs; `challenge_module` is the FC module itself |
| `ledger/records/**.json` | trusted, append-only | verification records |
| `scripts/` | trusted | `fcarchive` CLI (Python 3 stdlib only), comparator wrapper |
| `tools/` | trusted | `versions.env` pins, `install.sh` (→ `.tools/`), `FCCheck.lean` (`fc_check`) |
| `tests/` | trusted | `negative.py`, `FCArchiveTest/Cases` (negative solutions), `FCArchiveTest/Fixtures` (stand-in FC files) |

`<fc path>` is relative to `FormalConjectures/` (e.g. `ErdosProblems/125`, `Arxiv/1609.08688/sIncreasingrTuples`).
Module names quote every component that is not a plain identifier:
`FCArchive.Solutions.ErdosProblems.«125»`, `FormalConjectures.Arxiv.«1609.08688».sIncreasingrTuples`.

The root namespace is `FCArchive`, not `Archive`, because Mathlib already defines a `lean_lib Archive`
with root module `Archive`.

## Commands

```sh
tools/install.sh                       # Go, landrun, comparator + lean4export (built on our toolchain), nanoda
lake exe cache get                     # Mathlib cache (FC has no cache; FC modules build from source)
lake build fc_check                    # trusted Lean-level checker
scripts/fcarchive validate [ENTRY...]  # static + Lean-level checks (no untrusted code is built)
scripts/fcarchive verify [--paranoid] [ENTRY...]   # validate, then comparator; JSON on stdout
scripts/fcarchive config ENTRY         # print the generated comparator config
scripts/comparator CONFIG [--paranoid] # sandboxed comparator; exit 0 accept / 1 reject / 2 cannot run
tests/negative.py                      # negative suite; every case rejected (bar documented accepts)
```

`lake update` is only ever run through `bump-fc` (M3); it rewrites the trusted manifest.
Planned for M3: `scaffold`, `generate`, `ledger-record`, `bump-fc`, and `validate --base`.

## Tool pins

- Lean `v4.33.1` (= FC's `lean-toolchain`). Mathlib via FC's manifest (`v4.33.1`, `0df444a3…`).
- FC `7bdc4a42f24c0316f81c73b26121794b2bed96a3` (main, 2026-11-02).
- Comparator route A, pinned in `tools/versions.env`: `leanprover/comparator` `v4.33.0` and
  `leanprover/lean4export` `v4.33.0` (both rebuilt on 4.33.1), `Zouuup/landrun` `ec104f6e`,
  Go `1.27.3` (sha256-checked), nanoda `8de7e0c4` (master; v0.3.2 cannot parse export format 3.1.0).
- `scripts/comparator` fails closed: Landlock ABI ≥ 8, a live sandbox probe (write outside the
  allowed path must fail), and `systemd-run --user` with `RestrictAddressFamilies=~AF_UNIX AF_INET
  AF_INET6`, which covers what ABI 8 cannot restrict (pathname UNIX sockets, UDP).
- **Never pass `--inadvisably-no-sandbox`** (lake comparator) or a fake landrun outside local trusted
  development, and never in CI.

## Working rules

- Don't invent CLI flags or APIs: check `--help` or the source, and record versions here or in `docs/`.
- Never build untrusted code (solutions, lemmas) outside comparator's sandbox in a `.lake` that is
  later used to build or export a challenge. Every verification starts from a trusted `.lake`.
- Small commits with clear messages.
