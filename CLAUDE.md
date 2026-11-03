# FC Archive: working notes for agents

A standalone archive of proofs of statements from Formal Conjectures (FC,
https://github.com/google-deepmind/formal-conjectures). Every proof is checked by comparator
against FC's own statement. See `docs/DESIGN.md` for the rationale and `docs/RECON.md` for verified
facts about FC and the tools.

**Phase 1: FC is read-only for us.** Never open issues or PRs, comment on, or push to FC or any other
upstream repository.

## Invariants (do not weaken; stop and ask if reality conflicts)

1. **No statements of our own.** The challenge is the FC module at the pinned commit itself
   (`challenge_module` in the generated config); the archive contains no statement files. An entry
   naming a declaration that does not exist in the pinned FC must fail.
2. **FC pin.** FC is a Lake dependency pinned to a commit reachable from `main` of
   `https://github.com/google-deepmind/formal-conjectures`. Never a fork. CI validates the URL in
   `lakefile.toml` and `lake-manifest.json` and checks reachability.
3. **Trusted vs untrusted.** Contributors may change only the untrusted paths:
   - `FCArchive/Solutions/**.lean`
   - `FCArchive/Lemmas/**.lean`
   - `entries/**.toml`

   Everything else is trusted (allowlist, so new paths default to trusted): `lakefile.toml`,
   `lake-manifest.json`, `lean-toolchain`, `comparator/**` (generated), `ledger/**`,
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
7. **Ledger is append-only.** Verification results go to the **`ledger` branch** (checked out as a
   worktree at `ledger/`, gitignored on main; `git worktree add ledger ledger`), under `records/`.
   Only the main-branch workflow appends; existing record files are never modified or deleted. A status change (`stale`, `needs-repair`, `superseded`) is a *new*
   record that references the record it supersedes.

## Layout

| Path | Trust | What |
|---|---|---|
| `FCArchive/Solutions/<fc path>.lean` | untrusted | solution modules (invariant 4) |
| `FCArchive/Lemmas/**.lean` | untrusted | helper lemmas; never import FC problem modules |
| `entries/<fc path>.toml` | untrusted | metadata: FC module, theorem names, authors, provenance (incl. AI assistance), source link |
| `comparator/<fc path>.json` | trusted, generated | comparator configs; `challenge_module` is the FC module itself |
| `ledger/` (branch `ledger`) | trusted, append-only | verification records, `records/<YYYY-MM>/<id>.json` |
| `.github/` | trusted | workflows, `maintainers.json` (allowlist by numeric id), `CODEOWNERS` |
| `scripts/` | trusted | `fcarchive` CLI (Python 3 stdlib only), comparator wrapper, `ci/*.sh` (all CI logic) |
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

scripts/fcarchive scaffold DECL --author NAME [--github U] [--ai none|assisted|generated|unknown]
                                       # entry + verbatim FC copy as solution + config; refuses ineligible DECL
scripts/fcarchive generate [--check]   # comparator/ from entries/; --check = report drift only
scripts/fcarchive validate [ENTRY...] [--base REF [--allow-trusted]]
                                       # entries; with --base also trusted paths, ledger, generated, consistency
scripts/fcarchive changed --base REF   # entries affected by changes since REF
scripts/fcarchive verify [--paranoid] [ENTRY...] [--out F]   # validate + comparator; JSON results
scripts/fcarchive ledger-record F      # append records for `verify --out F` (clean tree, results from HEAD)
scripts/fcarchive ledger-mark ENTRY --status stale|needs-repair|superseded --note TEXT [--by ENTRY]
scripts/fcarchive check-pin [--rev R]  # official URL, reachable from FC main, manifest + toolchain = FC's
scripts/fcarchive bump-fc COMMIT [--dry-run] [--paranoid] [--allow-toolchain-change]
scripts/comparator CONFIG [--paranoid] # sandboxed comparator; exit 0 accept / 1 reject / 2 cannot run
scripts/harvest.py all                 # M5: classify FC's formal_proof links -> docs/HARVEST.md (hours; local only)

python3 -I tests/test_fcarchive.py     # unit tests incl. workflow security policy (fast; one fetch of FC main)
scripts/ci/{sandbox,setup,affected,pr,main,bump,comment,ledger-guard}.sh   # CI jobs, runnable locally (docs/GITHUB.md §9)
tests/negative.py                      # negative suite (~12 min); every case rejected bar documented accepts
```

`lake update` is only ever run through `bump-fc`; it rewrites the trusted manifest.

Results: `ok`, `rejected` (never accepted), `stale` (FC's statement or definitions moved away from the
solution), `needs-repair` (statement unchanged, proof broke), `superseded`, `error` (infrastructure;
never a verdict about the proof). Generated configs may change in a PR only if they equal regeneration.
In CI the *base* revision's code judges the PR tree (`FCARCHIVE_ROOT=<tree>`); a PR's own code runs
outside the sandbox only for allowlisted maintainers on same-repo branches (their unit tests).
Credentials appear only in final push steps, never while untrusted Lean runs. GitHub settings: `docs/GITHUB.md`.
PR workflows run from the PR's own workflow files, so `gate`/`verify` are advisory against malice; the
unforgeable checks are `trusted-paths` (pull_request_target, main's code, API data, posted by the App)
and the ledger (main only). Never let `pull_request_target` check out or run PR code (unit-tested).

## Tool pins

- Lean `v4.33.1` (= FC's `lean-toolchain`). Mathlib via FC's manifest (`v4.33.1`, `0df444a3…`).
- FC `7bdc4a42f24c0316f81c73b26121794b2bed96a3` (main, 2026-11-02).
- Comparator route A, pinned in `tools/versions.env`: `leanprover/comparator` `v4.33.0` and
  `leanprover/lean4export` `v4.33.0` (both rebuilt on 4.33.1), `Zouuup/landrun` `ec104f6e`,
  Go `1.27.3` (sha256-checked), nanoda `8de7e0c4` (master; v0.3.2 cannot parse export format 3.1.0).
- `scripts/comparator` fails closed: Landlock ABI ≥ 3 (filesystem writes + truncation; rationale in
  the script), a live sandbox probe (write outside the allowed path must fail), and systemd-run with
  `RestrictAddressFamilies=~AF_UNIX AF_INET AF_INET6` (covers every socket path Landlock may not).
  It requires `packagesDir` outside `.lake` and deletes `.lake` around every run.
  `COMPARATOR_SYSTEMD=user` locally, `system` in CI (`sudo -n systemd-run --uid=…`, PrivateNetwork=yes).
- Actions pinned by SHA in `.github/workflows/` (checkout v7.0.1, cache v6.1.0, upload-artifact v7.0.2,
  download-artifact v8.0.2, create-github-app-token v3.3.0); elan v4.2.4 sha256-pinned in `tools/versions.env`.
- **Never pass `--inadvisably-no-sandbox`** (lake comparator) or a fake landrun outside local trusted
  development, and never in CI.

## Working rules

- Don't invent CLI flags or APIs: check `--help` or the source, and record versions here or in `docs/`.
- Never build untrusted code (solutions, lemmas) outside comparator's sandbox in a `.lake` that is
  later used to build or export a challenge. Every verification starts from a trusted `.lake`.
- Dependencies live in `.deps/` (`packagesDir`), not `.lake/packages`: comparator lets solution builds
  write all of `.lake`, which `scripts/comparator` therefore deletes before and after every run.
  Never move them back (checked by `check-pin` and the wrapper; see docs/DESIGN.md).
- Small commits with clear messages.
