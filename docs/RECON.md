# M0 Recon

Date: 2026-11-02. Everything below was observed directly (shell output, source, `--help`)
unless marked *unverified*. FC was cloned read-only into `.scratch/fc` (gitignored).

## 1. Host

| Item | Value |
|---|---|
| OS | Ubuntu 24.04.3 LTS, kernel 7.0.0-38-generic, x86_64, 14 cores, 15 GB RAM, ~74 GB free disk |
| LSMs | `lockdown,capability,landlock,yama,apparmor,ima,evm` (Landlock available) |
| bubblewrap | 0.9.0, `/usr/bin/bwrap`, **not** setuid |
| userns | `kernel.apparmor_restrict_unprivileged_userns = 1`, `unprivileged_userns_clone = 1` |
| elan | 4.1.2; toolchains installed incl. `v4.33.1`, `v4.35.0`, `v4.36.0-rc2` |
| Other | git 2.43.0, gh 2.82.1, Python 3.12.3, cargo 1.99.0, systemd-run present; **Go not installed** |

**Sandbox test.** `bwrap --ro-bind / / --dev /dev --proc /proc --unshare-all … echo` succeeds here,
including `--uid 0 --cap-add ALL`. **Caveat:** this agent runs under the VS Code snap's AppArmor profile
`snap.code.code (complain)`, so AppArmor restrictions are logged, not enforced. The result does **not**
prove that bwrap works from an ordinary terminal under Ubuntu 24.04's userns restriction (there is no
`bwrap` profile in `/etc/apparmor.d/`; only `unprivileged_userns`). To re-test from a normal shell:
`bwrap --ro-bind / / --dev /dev --proc /proc --unshare-all --die-with-parent true; echo $?`.
On CI (ubuntu-24.04 runners) the same restriction applies. Fix options: an AppArmor profile for
`/usr/bin/bwrap` granting `userns`, or `sysctl kernel.apparmor_restrict_unprivileged_userns=0` on the
ephemeral runner. The `lake comparator` help also accepts a setuid bwrap.

## 2. Formal Conjectures at the time of recon

| Item | Value |
|---|---|
| main HEAD | `7bdc4a42f24c0316f81c73b26121794b2bed96a3` (2026-11-02) |
| `lean-toolchain` | `leanprover/lean4:v4.33.1` |
| Mathlib | `rev = "v4.33.1"` in lakefile → manifest `0df444a360eaa60ab8c11dca51a86af692955474` |
| Other deps (manifest) | plausible, LeanSearchClient, importGraph, proofwidgets, aesop, Qq, batteries, Cli `v4.33.0` |
| Recent tags | `… v4.32.0 v4.32.2 v4.33.0 v4.33.1`; `v4.33.1` → `fd5c0ab5…` (2026-08-23) |
| Toolchain bump branches | `v4.34` → `12eb5ac3…` (2026-09-19, "bump to v4.34.0", toolchain `v4.34.0-rc2`), not merged |
| Libraries | `FormalConjectures` (globs `FormalConjectures.+`), `FormalConjecturesUtil`, `FormalConjecturesForMathlib`, `FormalConjecturesTest` |
| Problem files | 1717 `.lean` under `FormalConjectures/` (1001 in `ErdosProblems/`) |

Belief "FC follows Mathlib's monthly tags and auto-tags toolchain bumps as `v4.X.Y`": **partly true**.
Tags do mirror Lean/Mathlib versions, but FC is currently **two stable releases behind**. Lean and
Mathlib both have `v4.34.0`, `v4.34.1` and `v4.35.0`, and FC has not bumped since 2026-08-23. A
`gh pr list --search` for bump PRs returned results that clearly aren't FC's (PR numbers 2–763,
unrelated Rust/TS titles). I discarded them and relied only on `git ls-remote`.

### Lean module system
Every FC file is a `module`: `module` / `public import FormalConjecturesUtil` / `@[expose] public section`.
`FormalConjecturesUtil` does `public import Mathlib`, so every challenge transitively imports all of Mathlib.
Consequences we must test in M2: how comparator and the exporter see `@[expose]` definition bodies and
(private) theorem bodies, and whether a solution must itself be a `module`.

### Module names
Path → module: `/` → `.`, drop `.lean`, and quote any component that isn't an identifier with `«…»`:
- `FormalConjectures/ErdosProblems/125.lean` → `FormalConjectures.ErdosProblems.«125»` (seen in imports)
- **37 directories contain dots**, e.g. `FormalConjectures/Arxiv/1609.08688/sIncreasingrTuples.lean` →
  `FormalConjectures.Arxiv.«1609.08688».sIncreasingrTuples` (form seen in `scripts/test_check_category_warnings.py`).
  The mirrored solution path keeps the dotted directory: `Archive/Solutions/Arxiv/1609.08688/sIncreasingrTuples.lean`.
- No file *stem* contains a dot.

**59 problem files `public import` other problem modules** (e.g. `FormalConjectures.ErdosProblems.«36»`).
A solution for such a file has to import those other FC problem modules. That is consistent with
invariant 4, which forbids importing only *its own* FC module, but CLAUDE.md must state it explicitly.

### `category` attribute (`FormalConjecturesUtil/Attributes/Basic.lean`)
`syntax "category" (textbook | research (open|solved) | test | API) : attr`, stored in the persistent
env extension `ProblemAttributes.categoryExt` (`CategoryTag {declName, category, informal}`), applied
`.afterTypeChecking`. Counts (regex over sources): research solved 2937, research open 1649, test 2282,
API 684, textbook 245.

### `formal_proof` attribute (same file)
```
syntax (&"conditional ")? "formal_proof" &"using" (formal_conjectures | lean4 | other_system)
       &"at" str (&"assuming" ident+)? : attr
```
Stored in `formalProofExt` (`FormalProofTag {declName, proofKind, proofLink, conditions}`).
`formal_conjectures` means the statement *exactly as in FC* has a proof (the link may be empty).
`lean4` means a proof exists in Lean 4 elsewhere, **"perhaps as an equivalent statement"**. On
`research solved`, the link must be a Palomar URL (`https://palomar-registry.org/entry.html?id=…`)
unless `linter.style.formal_proof_palomar` is set to false; FC sets it to false locally in many files.

Counts over all 1717 files (multi-line regex; 750 files carry at least one):

| kind | unconditional | conditional |
|---|---|---|
| `lean4` | 971 | 2 |
| `formal_conjectures` | 174 | 0 |
| `other_system` | 2 | 0 |

Top link hosts: `plby/lean-proofs` 429, `mo271/formal-conjectures` (fork, `formal_conjectures` kind) 85,
`linrock/math-proofs` 49, `openai/math` 38, … Only 18 `formal_conjectures` links point at
`google-deepmind/formal-conjectures`; most point at **forks**. 14 Palomar links in total. (Input for M5.)

### Answer mechanism: `answer(…)` is **deprecated**
`FormalConjecturesUtil/Deprecated/Answer.lean`: `deprecated_module … (since := "2026-10-15")`,
"no problem file uses `answer( )` any more", and it is not imported by `FormalConjecturesUtil`.
Zero occurrences of `answer(` at HEAD. The current mechanism is the `question` attribute:

- `@[question]` marks a **yes/no question**. The statement is the proposition asked about. Once it is
  answered, the statement is the one that holds: unchanged for yes, negated with `¬` for no.
  **There is no placeholder at all.**
- `@[question value]` marks a **value question**. The unknown is a definition `<thm>.answer`, declared
  *before* the theorem with `sorry` while unknown, and the statement refers to it by name. The attribute
  checks this (`hasValueAnswer decl type := type.getUsedConstants.contains (decl ++ `answer)`).
  Stored in `questionExt` (`HashMap Name QuestionKind`).
- Counts: about 1785 `question` attributes, 246 of them `question value`. Single-line
  `def <x>.answer … :=` bodies: 217 `sorry`, 29 filled (e.g. `erdos_348.answer`,
  `erdos_440.parts.ii.answer : ℝ := 1`).

Implications for invariant 5:
1. "Answer placeholder" now means **a `sorryAx` reachable from the statement's type through FC-local
   definitions**, typically `<thm>.answer := sorry`. The Lean-level check: for each target theorem,
   walk the constants in its type transitively (stopping at Mathlib and FC Util/ForMathlib) and reject if
   any body or type mentions `sorryAx`. This also catches any other sorried FC-local definition.
2. The legacy `answer(sorry)` had a nasty default (`google.answer = alwaysTrue`): for a `Prop` it
   elaborates to plain `True` **with no annotation left in the term**, so no Lean-level check can see it.
   It is unused at HEAD. As a guard for old pins, `validate` will also reject any FC file containing
   `answer(` and any `answer` mdata annotation.
3. **Open design question:** a `@[question]` yes/no statement tagged `research open` has no placeholder.
   A proof of it simply answers "yes". Does "FC has fixed the answer" admit these? See §5.

## 3. Comparator

### `lake comparator` (verified with `lake +leanprover/lean4:v4.35.0 help comparator`; Lake 5.0.0-src+eb6cafb)
Your beliefs, checked:

| Belief | Verdict |
|---|---|
| Ships with Lean ≥ 4.35.0 | ✅ Present in 4.35.0; release notes say it was added in 4.35.0 |
| Reads `comparator.json` by default, `--config` otherwise | ✅ `--config=<file>` (default `comparator.json` in cwd) |
| `--paranoid` | ✅ Runs `leanchecker-paranoid`, `lean4lean`, `nanoda`, `con-leche`, `con-ron` (all present in the 4.35.0 toolchain `bin/`) |
| `--challenge-from-export` / `--solution-from-export` | ✅ Take `leanexport` NDJSON; no check that the export matches the project |
| bubblewrap, Linux only | ✅ Needs unprivileged userns **or** setuid bwrap; `COMPARATOR_BWRAP` overrides the binary |
| Expert no-sandbox flag | ✅ **`--inadvisably-no-sandbox`** |
| Config keys | ✅ Required: `challenge_module`, `solution_module`, `theorem_names`, `permitted_axioms`. Optional: `definition_names`, `external_kernels`, `enable_nanoda` |

Additional facts:
- Exit codes: 0 accepted; 1 rejected (mismatch, axiom, kernel, **or build failure**); 2 could not start
  (no bwrap, no manifest, bad config). Our wrapper must map 2 to "error", never to "rejected".
- The project must carry a `lake-manifest.json`. Dependency resolution runs inside the sandbox *with*
  network; build, export and external kernels run without network. `/` is read-only, home directories
  are hidden, and only `.lake` is writable.
- "The project is untrusted input: its configuration is evaluated … inside a `bwrap` sandbox". Because the
  challenge is built from the same project, **trust in the challenge rests entirely on invariant 3**
  (trusted-paths check). Comparator's own trust model assumes the challenge's import closure and the
  lakefile are trusted.
- The exporter is always the toolchain's own `leanexport` ("the export format has to match the compiler").
- Sibling command `lake check [--from-export] [--paranoid] [--inadvisably-no-sandbox]`: builds default
  targets and replays them through the kernel(s), rejecting non-standard axioms.

### Lean reference, "Validating a Lean Proof"
(https://lean-lang.org/doc/reference/latest/ValidatingProofs/) Escalation: blue check marks → `#print axioms` →
`lean4checker --fresh` → **gold standard: `lake comparator` with external checkers**. It does not
protect against misleading challenge statements ("custom notation and type classes" need review),
sandbox escapes, or bugs common to all checkers. `Lean.trustCompiler` was removed in 4.35.0. Since
4.29.0, `decide +native` and `bv_decide` introduce one dedicated axiom per native computation, so
`permitted_axioms = [propext, Quot.sound, Classical.choice]` rejects them, as intended.

### The problem: FC is on 4.33.1, and `lake comparator` needs ≥ 4.35.0
The archive must use FC's exact toolchain (Mathlib `v4.33.1` .oleans are tied to it), so
`lake comparator` is **not available** to us today. Standalone options I found:

- `leanprover/comparator`. Its README says it is **deprecated**: "merged into core as of v4.35.0 … the
  only ones guaranteed to receive further security and performance improvements". Tags include
  `v4.33.0` (`3927ad38…`, toolchain `v4.33.0`); **there is no `v4.33.1` tag**.
  At `v4.33.0` it supports only `enable_nanoda` (no `external_kernels` map, no `--paranoid`).
  Env overrides: `COMPARATOR_LANDRUN`, `COMPARATOR_LEAN4EXPORT`, `COMPARATOR_NANODA`.
  It runs landrun with **`--best-effort`**, which silently degrades if Landlock is missing. Our wrapper
  must fail closed by checking Landlock support itself first.
  The README requires `systemd-run --property=RestrictAddressFamilies=~AF_UNIX --user …` to guard a
  landrun vulnerability "that will be fixed in Linux 7.1". **This host runs 7.0**, so the guard applies.
- `leanprover/lean4export`: tag `v4.33.0` (`15f6055e…`, toolchain `v4.33.0`); no `v4.33.1` tag.
- `Zouuup/landrun`: Go program, build from `main` (`ec104f6e…`, 2026-10-16; latest tag `v0.1.17`).
  It needs Go, which is not installed.
- nanoda: optional, Rust (cargo present).

Whether the `v4.33.0` builds of comparator and lean4export work unchanged against a 4.33.1 toolchain is
*unverified*. It is likely for a patch release, but I'd confirm it in M2 by building both on 4.33.1.

## 4. Other notes for later milestones
- FC-local "definitions" include `local notation` (e.g. `Erdos125`'s `A`, `B`) and `set_option` lines.
  The verbatim copy has to include these, not just `def`s.
- FC already anticipated comparator: the deprecated `answer` code builds a "canonical sorry" so that the
  type "is identical regardless of whether the file is compiled as `Challenge` or `Solution`". Hygiene and
  module names can leak into terms, so M2 must test that verbatim-copied definitions really compare equal.
- `conditional formal_proof` (2 instances) is irrelevant to us: we only accept unconditional proofs of the
  exact statement.

## 5. Decisions (answered 2026-11-02)
1. **Comparator route: A.** Standalone comparator + lean4export (`v4.33.0` tags rebuilt on 4.33.1),
   landrun, behind `scripts/comparator`.
2. **`research open` + `@[question]`: rejected.** It becomes eligible automatically if FC re-tags it
   `research solved` at a later pin.
3. **bwrap from a normal terminal (GNOME Terminal, not the snap): fails.** It prints
   `bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted` and exits 1. In the VS Code (snap,
   AppArmor complain mode) terminal it exits 0. So Ubuntu 24.04's userns restriction is in force on
   this host. Route A uses landrun (Landlock), not bwrap, so this is not blocking now. It will be when
   switching to `lake comparator` (needs an AppArmor profile for bwrap, the sysctl, or a setuid bwrap).

### Original questions
1. **Comparator route.** Options:
   - **A (recommended):** the standalone stack on 4.33.1: comparator `v4.33.0` + lean4export `v4.33.0`
     rebuilt on 4.33.1, landrun pinned to a commit (requires installing Go), the `systemd-run` guard, and
     optionally nanoda. All of it sits behind `scripts/comparator`, so switching to `lake comparator`
     after FC bumps to ≥ 4.35 is a one-line change. Cost: no `--paranoid` (only Lean's kernel plus
     optionally nanoda), and it uses a deprecated tool.
   - **B:** export with 4.33.1 and judge with 4.35's `lake comparator --challenge-from-export
     --solution-from-export`. I don't recommend it: the help says the export format must match the
     compiler, so cross-version compatibility is unsupported.
   - **C:** wait for FC to reach 4.35. It is two releases behind, and the only bump branch is a stale
     `v4.34.0-rc2` from September.
2. **Yes/no questions tagged `research open`.** These have no answer placeholder. Should the archive
   accept proofs of them? My suggestion: accept only `category research solved | textbook` **or**
   no `question` attribute, so that `research open` + `@[question]` is rejected under invariant 5. The
   alternative is to accept them and flag the entry.
3. **bwrap outside the snap.** Please run the one-liner in §1 from a normal terminal. If it fails, we
   need an AppArmor profile or the sysctl locally too.
