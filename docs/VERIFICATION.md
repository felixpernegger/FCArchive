# Verification: backend, empirical findings, negative suite (M2)

Recorded 2026-11-02 on Ubuntu 24.04.3, kernel 7.0.0-38, Lean `v4.33.1`, FC `7bdc4a42`.

## Backend (route A)

| Tool | Pin | Notes |
|---|---|---|
| comparator | `3927ad38` (tag `v4.33.0`) | rebuilt on Lean `v4.33.1`; config needs `enable_nanoda` (no default in this version) |
| lean4export | `15f6055e` (tag `v4.33.0`) | pinned by comparator's manifest; writes export format `3.1.0` |
| landrun | `ec104f6e` (main) | built with Go `1.27.3` (sha256-checked) |
| nanoda | `8de7e0c4` (master) | v0.3.2 fails on format 3.1.0 (`invalid digit found in string`); master and the `nanoda_bin` bundled with Lean 4.35.0 both accept it |

`tools/install.sh` builds everything into `.tools/` (gitignored). `scripts/comparator` is the only
entry point. Its exit codes mirror `lake comparator`: 0 accept, 1 reject, 2 cannot run. Any failure
from comparator itself is reported as 1, so infrastructure errors can't come out as "accepted".
`--paranoid` enables nanoda; on this backend that is the only external kernel available.

### Sandbox analysis
- comparator v4.33.0 always calls landrun with `--best-effort`. This landrun asks for Landlock ABI
  v10; the kernel has **v8**, so best-effort silently drops:
  - `AccessFSResolveUnix` (ABI 9): connecting to pathname UNIX sockets, e.g. the systemd or docker
    sockets. This is the escape the comparator README guards against with `systemd-run`
    ("fixed in Linux 7.1").
  - UDP bind/send (ABI 10).
- The wrapper therefore runs comparator under `systemd-run --user` with
  `RestrictAddressFamilies=~AF_UNIX AF_INET AF_INET6` (seccomp), plus `RuntimeMaxSec`.
- Before every run, the wrapper checks three things and exits 2 if any fails: Landlock ABI ≥ 8; a
  live probe through the same `systemd-run → landrun --best-effort` stack, where a write outside
  the allowed directory must fail and an allowed write must succeed; and that UNIX, IPv4 and IPv6
  sockets cannot be created. Checked: a pass-through fake landrun (`tests/fixtures/fake-landrun.sh`)
  and a weakened socket filter are both refused.
- Without `--best-effort`, landrun refuses to start on ABI 8, so we cannot simply drop the flag.
- Not covered: landrun leaves `/` readable inside the sandbox, so untrusted code can *read* files,
  for example under `$HOME`. It has no network to send them anywhere. In CI the runner holds no
  secrets during verification (M4).

## Challenge and solution module forms
All were tested with `CarmichaelTotient.carmichealTotientFor_odd` (accepted in every variant):

| Experiment | Challenge | Solution | Result |
|---|---|---|---|
| E1 | thin non-module `import FC` | non-module | accepted |
| E2 | **FC module directly** | non-module | accepted |
| E3 | thin `module` + `public import FC` | non-module | accepted |
| E3b | thin `module` + plain `import FC` | non-module | accepted |
| E4 | thin non-module | **`module` + `@[expose] public section`** | accepted |
| E5 | thin non-module | non-module, `--paranoid` | accepted (after the nanoda repin) |

Decisions:
- **`challenge_module` is the FC module itself.** A thin wrapper adds a trusted file without adding
  a guarantee: the export contains the full import closure either way. Comparator finds the imported
  theorems in all variants.
- **Solutions use FC's own header style** (`module`, `public import`, `@[expose] public section`), so
  that a verbatim copy elaborates the way the FC file does.
- **Known limitation:** `private` FC declarations have module-specific names
  (`_private.<module>.0.…`) and cannot be reproduced in a solution. There are 5 FC files with
  `private` definitions or instances. An entry whose statement depends on one is unprovable here.

## What "same statement" means in practice
Comparator compares constants with Lean's `BEq Expr`, which is `Expr.eqv`. According to Lean's
source, `eqv` is "alpha equivalent. Binder annotations are ignored." So comparator checks:
- the same kernel type for each target theorem, up to binder names and binder annotations
  (implicit, explicit, instance-implicit, strict-implicit);
- the same `ConstantInfo` (type, value, reducibility hints, safety) for every constant reachable
  from the statement, compared the same way.

**Decision (2026-11-02): accepted.** `binder_annotation_changed` (`{n}` → `(n)`) passes comparator
with both kernels. The exports show the two types differ *only* in `binderInfo` (`implicit` vs
`default` on `n`): structurally equal when `binderInfo` is ignored, unequal otherwise. The kernel
proposition is identical, so "same statement" is defined as equality up to binder names and
annotations (see `CLAUDE.md`, invariant 5). The case stays in the suite as a *documented accept*,
so that a behaviour change, e.g. after switching to `lake comparator`, gets noticed.

## Defense in depth: what each layer catches
- **`fc_check`** (trusted Lean exe, imports only FC): the declaration exists, is declared in exactly
  the entry's FC module, and is a theorem; no `sorryAx`, `answer` annotation, or FC-local
  `axiom`/`opaque` is reachable from the statement; and it is not a `question` still tagged
  `research open`.
- **Source scan:** the deprecated `answer(`. In `alwaysTrue` mode, `answer(sorry) : Prop` elaborates
  to `True` and is invisible to `fc_check`; the fixture confirms this.
- **Import check:** a static, transitive walk over solution, lemma and FC sources. It catches a
  solution that imports its own FC module, directly or through a helper. **Comparator alone accepts
  that case** when FC proves the theorem itself (`comparator_only_exit = 0`).
- **comparator:** statement and definition mismatches, axioms (including `native_decide`'s
  per-computation axiom and `sorryAx`), and missing targets.

## Negative suite (`tests/negative.py`)
All cases go through `fcarchive.verify` with `--paranoid`. A rejection only counts when it happens
at the expected stage *and* with the expected message, so a build failure doesn't count.
The full run takes about 11.5 minutes.

| Case | Stage | Rejected with |
|---|---|---|
| control: real entry | — | **accepted** (Lean kernel + nanoda) |
| control: fixture value question, answer fixed | — | **accepted** |
| statement_weakened (extra hypothesis) | comparator | theorem statement do not match |
| binder_annotation_changed `{n}`→`(n)` | comparator | *documented accept* (Lean kernel + nanoda) |
| shadowed_name (equivalent local `Odd`) | comparator | theorem statement do not match |
| definition_changed | comparator | Const does not match … `CarmichaelTotientFor` |
| definition_abbrev (`def` → `abbrev`) | comparator | Const does not match … `CarmichaelTotientFor` |
| extra_axiom | comparator | Illegal axiom detected: `CarmichaelTotient.cheat` |
| axiom_via_lemma | comparator | Illegal axiom detected: `ArchiveTestSupport.totient_two_mul` |
| native_decide | comparator | Illegal axiom detected: `…_native.native_decide.ax_1_1` |
| sorry_proof | comparator | Illegal axiom detected: `sorryAx` |
| sandbox_writes (build writes `.deps` and `.lake`) | comparator | `sorryAx`; and afterwards neither probe file exists |
| renamed | comparator | lean4export: constant … not found in environment |
| imports_fc_module | validate | imports the entry's own FC module (comparator alone: accepted) |
| imports_fc_via_helper | validate | helper imports the entry's own FC module |
| nonexistent_decl | validate | does not exist in the pinned FC |
| foreign_decl (Mathlib theorem) | validate | declared in Mathlib…, not the FC module |
| definition_as_target | validate | is a def, not a theorem |
| nonexistent_fc_file | validate | no FC file … in the pinned FC |
| bad_metadata | validate | schema errors |
| answer_placeholder_fixture | validate | sorryAx reachable via `placeholder_q.answer` |
| transitive_sorry_fixture | validate | sorryAx reachable via `threshold → hidden` |
| opaque_answer_fixture | validate | FC-local axiom/opaque `opaque_q.answer` |
| legacy_answer_postpone_fixture | validate | answer( ) source scan + answer annotation |
| legacy_answer_always_true_fixture | validate | answer( ) source scan (`fc_check` alone accepts) |
| answer_placeholder_real_fc (Erdős 975 variant) | validate | sorryAx via `erdos_975.variants.quadratic.answer` |
| open_question_real_fc (Erdős 125 variant) | validate | question (yes_no) still `research open` |
