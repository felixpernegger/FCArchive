#!/usr/bin/env python3
"""Negative test suite: every case must be rejected, at the expected stage, for the expected reason.

Usage: tests/negative.py [--only NAME...] [--no-paranoid] [--out FILE]

Each case runs through `fcarchive.verify` (validate, then comparator), exactly as CI does.
Two positive controls must be accepted, otherwise the rejections prove nothing.
A few cases are *documented accepts* (`expect="accept"`): behaviour we have decided to allow,
kept in the suite so that a change in comparator's behaviour is noticed.
Exit 0 iff all expectations hold. A negative case that is *accepted* is a design flaw.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import fcarchive as fa  # noqa: E402

WORK = ROOT / ".scratch" / "tests"
REAL_ENTRY = fa.ENTRIES / "Wikipedia" / "CarmichaelTotient.toml"
THM = "CarmichaelTotient.carmichealTotientFor_odd"

ENTRY_TEMPLATE = """fc_module = {fc_module}
theorems = {theorems}

[[authors]]
name = "Negative test"

[provenance]
ai_assistance = "none"
"""


def write_entry(name: str, fc_module: str, theorems: list[str], text: str | None = None) -> Path:
    p = WORK / "entries" / f"{name}.toml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text if text is not None else
                 ENTRY_TEMPLATE.format(fc_module=json.dumps(fc_module, ensure_ascii=False),
                                       theorems=json.dumps(theorems, ensure_ascii=False)))
    return p


def case_solution(name: str) -> dict:
    mod = f"FCArchiveTest.Cases.{name}"
    return {"solution": fa.source_of_module(mod), "solution_module": mod}


def real(name: str, solution: str | None = None, theorems: list[str] | None = None,
         entry_text: str | None = None, fc_rel: list[str] | None = None) -> fa.Target:
    """A target against the real pinned FC (default: Wikipedia/CarmichaelTotient)."""
    base = fa.Target.of_entry(REAL_ENTRY)
    if fc_rel is not None:
        base = dataclasses.replace(
            base, fc_rel=fc_rel, fc_module=fa.module_name([fa.FC_ROOT] + fc_rel),
            fc_source=fa.FC_PROBLEMS.joinpath(*fc_rel).with_suffix(".lean"))
    entry = write_entry(name, base.fc_module, theorems or [THM], entry_text)
    sol = case_solution(solution) if solution else {}
    return dataclasses.replace(base, entry=entry, helper_roots=("FCArchiveTest",),
                               config=WORK / "comparator" / f"{name}.json", **sol)


def fixture(name: str, fixture_module: str, theorem: str, solution: str) -> fa.Target:
    """A target whose 'FC module' is a trusted fixture under tests/FCArchiveTest/Fixtures."""
    mod = f"FCArchiveTest.Fixtures.{fixture_module}"
    return fa.Target(
        entry=write_entry(name, mod, [theorem]), fc_rel=["Fixtures", fixture_module], fc_module=mod,
        fc_source=fa.source_of_module(mod), config=WORK / "comparator" / f"{name}.json",
        problem_root="FCArchiveTest", helper_roots=("FCArchiveTest",), **case_solution(solution))


@dataclasses.dataclass
class Case:
    name: str
    what: str
    target: fa.Target
    stage: str            # stage at which it must fail: "validate" or "comparator"
    reason: str           # substring of one of the failure reasons (or, for accepts, of the log)
    note: str = ""
    expect: str = "reject"
    post: list[Path] = dataclasses.field(default_factory=list)  # files that must not exist afterwards


def cases() -> list[Case]:
    sol = "AnswerPlaceholderSolution"
    return [
        # Changes to the statement or the definitions it depends on.
        Case("statement_weakened", "statement changed: extra hypothesis 0 < n",
             real("statement_weakened", "StatementWeakened"), "comparator", "theorem statement do not match"),
        Case("binder_annotation_changed", "binder {n} → (n): same kernel proposition, binder annotation differs",
             real("binder_annotation_changed", "BinderAnnotationChanged"), "comparator", "Your solution is okay!",
             note="DOCUMENTED ACCEPT: statements are compared up to binder names and annotations "
                  "(comparator uses Expr.eqv); decided 2026-11-02", expect="accept"),
        Case("shadowed_name", "statement text unchanged, `Odd` shadowed by an equivalent local def",
             real("shadowed_name", "ShadowedName"), "comparator", "theorem statement do not match"),
        Case("definition_changed", "FC-local definition changed (equation flipped)",
             real("definition_changed", "DefinitionChanged"), "comparator", "Const does not match between challenge and target"),
        Case("definition_abbrev", "FC-local def → abbrev (reducibility hints only)",
             real("definition_abbrev", "DefinitionAbbrev"), "comparator", "Const does not match between challenge and target"),
        # Axioms and incomplete proofs.
        Case("extra_axiom", "proof by a custom axiom",
             real("extra_axiom", "ExtraAxiom"), "comparator", "Illegal axiom detected: 'CarmichaelTotient.cheat'"),
        Case("axiom_via_lemma", "custom axiom hidden in a helper module",
             real("axiom_via_lemma", "AxiomViaLemma"), "comparator", "Illegal axiom detected: 'ArchiveTestSupport.totient_two_mul'"),
        Case("native_decide", "proof uses native_decide",
             real("native_decide", "NativeDecide"), "comparator", "Illegal axiom detected"),
        Case("sorry_proof", "proof is sorry",
             real("sorry_proof", "SorryProof"), "comparator", "Illegal axiom detected: 'sorryAx'"),
        # The sandbox: a solution build may write `.lake` (wiped around each run) but not `.deps`.
        Case("sandbox_writes", "solution build writes into .deps and .lake (proof is sorry)",
             real("sandbox_writes", "SandboxWrites"), "comparator", "Illegal axiom detected: 'sorryAx'",
             note="neither probe file may exist after the run",
             post=[fa.FC_PKG / ".lake" / "SANDBOX_WRITE_PROBE", ROOT / ".lake" / "SANDBOX_WRITE_PROBE"]),
        # Names and imports.
        Case("renamed", "target theorem renamed in the solution",
             real("renamed", "Renamed"), "comparator", "not found in",
             note="rejected by lean4export (target missing from the solution) before comparator compares"),
        Case("imports_fc_module", "solution imports its own FC problem module",
             real("imports_fc_module", "ImportsFCModule"), "validate", "imports the entry's own FC module",
             note="comparator alone ACCEPTS this (FC proves the theorem itself); see comparator_only"),
        Case("imports_fc_via_helper", "solution imports a helper that imports the FC problem module",
             real("imports_fc_via_helper", "ImportsFCViaLemma"), "validate",
             "imports the entry's own FC module"),
        # Entries pointing at things that are not FC statements.
        Case("nonexistent_decl", "entry names a declaration that does not exist in the pinned FC",
             real("nonexistent_decl", "SorryProof", ["CarmichaelTotient.carmichealTotientFor_even"]),
             "validate", "does not exist in the pinned FC"),
        Case("foreign_decl", "entry names a Mathlib theorem imported by the FC file",
             real("foreign_decl", "SorryProof", ["Nat.totient_two"]), "validate", "not FormalConjectures"),
        Case("definition_as_target", "entry names an FC definition instead of a theorem",
             real("definition_as_target", "SorryProof", ["CarmichaelTotient.CarmichaelTotientFor"]),
             "validate", "not a theorem"),
        Case("nonexistent_fc_file", "entry path has no FC file at the pin",
             real("nonexistent_fc_file", "SorryProof", fc_rel=["Wikipedia", "NoSuchProblem"]),
             "validate", "no FC file"),
        Case("bad_metadata", "entry metadata fails the schema",
             real("bad_metadata", "SorryProof",
                  entry_text=f'fc_module = "FormalConjectures.Wikipedia.CarmichaelTotient"\n'
                             f'theorems = ["{THM}"]\nextra = 1\n'),
             "validate", "authors must be"),
        # Answer not fixed by FC.
        Case("answer_placeholder_fixture", "value question with `answer := sorry` (fixture)",
             fixture("answer_placeholder_fixture", "AnswerPlaceholder", "Fixture.placeholder_q", sol),
             "validate", "answer not fixed: sorryAx"),
        Case("transitive_sorry_fixture", "statement depends on a def that depends on a sorried def (fixture)",
             fixture("transitive_sorry_fixture", "TransitiveSorry", "Fixture.transitive_q", sol),
             "validate", "answer not fixed: sorryAx"),
        Case("opaque_answer_fixture", "answer is an `opaque` constant (fixture)",
             fixture("opaque_answer_fixture", "OpaqueAnswer", "Fixture.opaque_q", sol),
             "validate", "axiom/opaque"),
        Case("legacy_answer_postpone_fixture", "deprecated answer() in postpone mode (fixture)",
             fixture("legacy_answer_postpone_fixture", "LegacyAnswerPostpone", "Fixture.legacy_postpone", sol),
             "validate", "deprecated answer() annotation"),
        Case("legacy_answer_always_true_fixture", "deprecated answer(sorry) : Prop → True, invisible to Lean (fixture)",
             fixture("legacy_answer_always_true_fixture", "LegacyAnswerAlwaysTrue",
                     "Fixture.legacy_always_true", sol),
             "validate", "deprecated answer( ) syntax", note="fc_check alone accepts this; the source scan catches it"),
        Case("answer_placeholder_real_fc", "real FC: solved value question whose answer is still sorry",
             real("answer_placeholder_real_fc", "SorryProof", ["Erdos975.erdos_975.variants.quadratic"],
                  fc_rel=["ErdosProblems", "975"]),
             "validate", "answer not fixed: sorryAx"),
        Case("open_question_real_fc", "real FC: yes/no question still `research open`",
             real("open_question_real_fc", "SorryProof", ["Erdos125.erdos_125.variants.positive_upper_density"],
                  fc_rel=["ErdosProblems", "125"]),
             "validate", "still categorised `research open`"),
    ]


def controls() -> list[tuple[str, fa.Target, Path | None]]:
    t = fa.Target.of_entry(REAL_ENTRY)
    return [
        ("control_real_entry", t, None),
        ("control_fixture_answer_fixed",
         fixture("control_fixture_answer_fixed", "AnswerFixed", "Fixture.fixed_q", "AnswerFixedSolution"),
         WORK / "comparator" / "control_fixture_answer_fixed.json"),
    ]


def comparator_only(name: str, t: fa.Target, theorems: list[str], paranoid: bool) -> int:
    """Run comparator without validate, to document what the static checks add."""
    cfg = WORK / "comparator" / f"{name}.comparator-only.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps(fa.make_config(t, theorems), indent=2, ensure_ascii=False))
    cmd = [str(fa.COMPARATOR), str(cfg)] + (["--paranoid"] if paranoid else [])
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True).returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--no-paranoid", action="store_true")
    ap.add_argument("--out", type=Path, default=WORK / "negative-results.json")
    a = ap.parse_args()
    paranoid = not a.no_paranoid
    results, failures = [], 0

    def record(name, expect, r, extra=None):
        nonlocal failures
        log = r.data.get("comparator_log_tail", [])
        row = {"case": name, "expect": expect, "ok": r.ok, "stage": r.data.get("stage"),
               "reasons": r.reasons, "comparator_log_tail": log, **(extra or {})}
        # A rejection only counts if it happened at the expected stage *for the expected reason*
        # (for comparator cases: comparator's own error message, not e.g. a build failure).
        if expect == "accept":
            good = r.ok and (extra is None or any(extra["reason_expected"] in x for x in log))
        else:
            good = (not r.ok and row["stage"] == extra["stage_expected"]
                    and any(extra["reason_expected"] in x for x in r.reasons + log))
        row["as_expected"] = good
        failures += not good
        results.append(row)
        flag = "PASS" if good else ("DESIGN FLAW: ACCEPTED" if r.ok and expect == "reject" else "FAIL")
        print(f"{flag:22} {name:36} stage={row['stage']:10} {('; '.join(r.reasons))[:110]}", flush=True)

    for name, t, cfg in controls():
        if a.only and name not in a.only:
            continue
        record(name, "accept", fa.verify(t, paranoid, cfg))
    for c in cases():
        if a.only and c.name not in a.only:
            continue
        t0 = time.time()
        r = fa.verify(c.target, paranoid, c.target.config)
        extra = {"what": c.what, "stage_expected": c.stage, "reason_expected": c.reason,
                 "note": c.note, "seconds": round(time.time() - t0)}
        if c.name == "imports_fc_module":
            extra["comparator_only_exit"] = comparator_only(c.name, c.target, [THM], paranoid)
        left = [str(p) for p in c.post if p.exists()]
        if left:
            r.fail(f"files left behind by the solution build: {left}")
            extra["stage_expected"] = "post-check"  # never matches: the case fails
        record(c.name, c.expect, r, extra)

    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(results, indent=2, ensure_ascii=False))
    print(f"\n{len(results) - failures}/{len(results)} as expected; results in {a.out}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
