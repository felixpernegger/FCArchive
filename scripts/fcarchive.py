#!/usr/bin/env python3
"""fcarchive: entry validation and verification for the FC archive (Python 3 stdlib only).

Commands (M2 core; extended in M3):
  validate [ENTRY...]   static and Lean-level checks for entries (default: all)
  verify [ENTRY...]     validate, then run comparator; prints a JSON result per entry
  config ENTRY          print the comparator config generated for an entry

ENTRY is a path `entries/<fc path>.toml`.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENTRIES = ROOT / "entries"
SOLUTIONS = ROOT / "FCArchive" / "Solutions"
LEMMAS = ROOT / "FCArchive" / "Lemmas"
COMPARATOR_CONFIGS = ROOT / "comparator"
FC_PKG = ROOT / ".lake" / "packages" / "formal_conjectures"
FC_PROBLEMS = FC_PKG / "FormalConjectures"
FC_CHECK = ROOT / ".lake" / "build" / "bin" / "fc_check"
COMPARATOR = ROOT / "scripts" / "comparator"

PERMITTED_AXIOMS = ["propext", "Quot.sound", "Classical.choice"]
FC_ROOT = "FormalConjectures"
# Import roots a solution or lemma module may use besides FC problem modules and archive lemmas.
ALLOWED_IMPORT_ROOTS = {
    "Init", "Std", "Lean", "Lake", "Mathlib", "Batteries", "Aesop", "Qq", "Plausible",
    "ProofWidgets", "ImportGraph", "LeanSearchClient",
    "FormalConjecturesUtil", "FormalConjecturesForMathlib",
}
AI_ASSISTANCE = {"none", "assisted", "generated"}


# ---------------------------------------------------------------------------- names and paths

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_']*")


def quote_component(c: str) -> str:
    return c if _IDENT.fullmatch(c) else f"«{c}»"


def module_name(parts: list[str]) -> str:
    return ".".join(quote_component(p) for p in parts)


def split_module(name: str) -> list[str]:
    """Inverse of `module_name`: split at dots outside «…»."""
    parts, cur, depth = [], "", 0
    for ch in name:
        if ch == "«":
            depth += 1
        elif ch == "»":
            depth -= 1
        elif ch == "." and depth == 0:
            parts.append(cur)
            cur = ""
            continue
        else:
            cur += ch
    parts.append(cur)
    return parts


def fc_rel_of_entry(entry: Path) -> list[str]:
    rel = entry.resolve().relative_to(ENTRIES)
    if rel.suffix != ".toml":
        raise ValueError(f"{entry}: entries must be .toml files")
    return list(rel.with_suffix("").parts)


@dataclass
class Target:
    """Where everything for one entry lives. Tests override fields to point at fixtures."""
    entry: Path
    fc_rel: list[str]
    fc_module: str
    fc_source: Path
    solution: Path
    solution_module: str
    config: Path
    problem_root: str = FC_ROOT
    # Extra module roots whose sources the import check follows like FCArchive.Lemmas (tests only).
    helper_roots: tuple[str, ...] = ()

    @classmethod
    def of_entry(cls, entry: Path) -> "Target":
        rel = fc_rel_of_entry(entry)
        return cls(
            entry=entry.resolve(),
            fc_rel=rel,
            fc_module=module_name([FC_ROOT] + rel),
            fc_source=FC_PROBLEMS.joinpath(*rel).with_suffix(".lean"),
            solution=SOLUTIONS.joinpath(*rel).with_suffix(".lean"),
            solution_module=module_name(["FCArchive", "Solutions"] + rel),
            config=COMPARATOR_CONFIGS.joinpath(*rel).with_suffix(".json"),
        )


def source_of_module(module: str) -> Path | None:
    """Source file of an archive, test or FC module, or None for library modules."""
    parts = split_module(module)
    if parts[0] == "FCArchive":
        base = ROOT
    elif parts[0] == "FCArchiveTest":
        base = ROOT / "tests"
    elif parts[0] == FC_ROOT:
        base = FC_PKG
    else:
        return None
    return base.joinpath(*parts).with_suffix(".lean")


# ---------------------------------------------------------------------------- Lean header parsing

def _strip_comments(src: str) -> str:
    out, i, depth, n = [], 0, 0, len(src)
    while i < n:
        if src.startswith("/-", i):
            depth += 1
            i += 2
        elif depth and src.startswith("-/", i):
            depth -= 1
            i += 2
            out.append(" ")
        elif depth:
            i += 1
        elif src.startswith("--", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        else:
            out.append(src[i])
            i += 1
    return "".join(out)


_SEG = r"(?:«[^»]*»|[^\s.«]+)"
_TOKEN = re.compile(rf"{_SEG}(?:\.{_SEG})*|\S")


def parse_imports(src: str) -> list[str]:
    """Module names imported by a Lean file header (`module`, `[public] [meta] import [all] M`)."""
    toks = _TOKEN.findall(_strip_comments(src))
    imports, i = [], 0
    if i < len(toks) and toks[i] in ("module", "prelude"):
        i += 1
    while i < len(toks):
        j = i
        while j < len(toks) and toks[j] in ("public", "meta", "private"):
            j += 1
        if j >= len(toks) or toks[j] != "import":
            break
        j += 1
        if j < len(toks) and toks[j] in ("all", "runtime"):
            j += 1
        if j >= len(toks):
            break
        imports.append(toks[j])
        i = j + 1
    return imports


# ---------------------------------------------------------------------------- checks

@dataclass
class Report:
    entry: str
    ok: bool = True
    reasons: list[str] = field(default_factory=list)
    data: dict = field(default_factory=dict)

    def fail(self, msg: str) -> None:
        self.ok = False
        self.reasons.append(msg)


def load_entry(t: Target, r: Report) -> dict | None:
    try:
        meta = tomllib.loads(t.entry.read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        r.fail(f"cannot read entry: {e}")
        return None
    allowed = {"fc_module", "theorems", "source", "authors", "provenance"}
    for k in meta.keys() - allowed:
        r.fail(f"unknown key {k!r}")
    if meta.get("fc_module") != t.fc_module:
        r.fail(f"fc_module must be {t.fc_module!r} (derived from the entry path), got {meta.get('fc_module')!r}")
    thms = meta.get("theorems")
    if not (isinstance(thms, list) and thms and all(isinstance(x, str) and x for x in thms)):
        r.fail("theorems must be a non-empty list of fully qualified names")
    elif len(set(thms)) != len(thms):
        r.fail("theorems contains duplicates")
    authors = meta.get("authors")
    if not (isinstance(authors, list) and authors and all(isinstance(a, dict) and a.get("name") for a in authors)):
        r.fail("authors must be a non-empty list of tables with a name")
    prov = meta.get("provenance")
    if not isinstance(prov, dict) or prov.get("ai_assistance") not in AI_ASSISTANCE:
        r.fail(f"provenance.ai_assistance must be one of {sorted(AI_ASSISTANCE)}")
    if "source" in meta and not str(meta["source"]).startswith(("https://", "http://")):
        r.fail("source must be a URL")
    return meta


def fc_imports_closure(module: str, seen: set[str] | None = None) -> set[str]:
    """FC problem modules transitively imported by an FC problem module (inclusive)."""
    seen = set() if seen is None else seen
    if module in seen:
        return seen
    seen.add(module)
    src = source_of_module(module)
    if src and src.exists():
        for imp in parse_imports(src.read_text()):
            if split_module(imp)[0] == FC_ROOT:
                fc_imports_closure(imp, seen)
    return seen


def check_imports(t: Target, r: Report) -> None:
    """Invariant 4: no import, direct or through lemma/FC modules, of the entry's own FC module;
    FC problem modules only if the FC file itself imports them; nothing outside the allowlist."""
    fc_allowed = fc_imports_closure(t.fc_module) - {t.fc_module}
    todo, seen = [(t.solution_module, t.solution)], set()
    while todo:
        mod, path = todo.pop()
        if mod in seen:
            continue
        seen.add(mod)
        for imp in parse_imports(path.read_text()):
            root = split_module(imp)[0]
            if imp == t.fc_module:
                r.fail(f"{mod} imports the entry's own FC module {imp}")
            elif root == FC_ROOT:
                if imp not in fc_allowed:
                    r.fail(f"{mod} imports FC module {imp}, which {t.fc_module} does not import")
                elif t.fc_module in fc_imports_closure(imp):
                    r.fail(f"{mod} imports {imp}, which imports {t.fc_module}")
            elif imp.startswith("FCArchive.Lemmas.") or root in t.helper_roots:
                src = source_of_module(imp)
                if src is None or not src.exists():
                    r.fail(f"{mod} imports {imp}, which has no source file")
                else:
                    todo.append((imp, src))
            elif root not in ALLOWED_IMPORT_ROOTS:
                r.fail(f"{mod} imports {imp}, which is not an allowed import")


def check_fc_source(t: Target, r: Report) -> None:
    """Deprecated `answer(` leaves no trace in Prop statements (alwaysTrue mode); reject by source."""
    if re.search(r"\banswer\s*\(", _strip_comments(t.fc_source.read_text())):
        r.fail(f"{t.fc_module} uses the deprecated answer( ) syntax")


def run_fc_check(t: Target, theorems: list[str], r: Report) -> None:
    if not FC_CHECK.exists():
        r.fail("fc_check not built (lake build fc_check)")
        return
    cmd = ["lake", "env", str(FC_CHECK), "--problem-root", t.problem_root, t.fc_module, *theorems]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if p.returncode == 2 or not p.stdout.strip():
        r.fail(f"fc_check could not run: {p.stderr.strip()}")
        return
    out = json.loads(p.stdout)
    r.data["fc_check"] = out
    for d in out["declarations"]:
        for reason in d["reasons"]:
            r.fail(f"{d['name']}: {reason}")


def validate(t: Target) -> tuple[Report, dict | None]:
    r = Report(entry=str(t.entry.relative_to(ROOT)) if t.entry.is_relative_to(ROOT) else str(t.entry))
    meta = load_entry(t, r)
    if not t.fc_source.exists():
        r.fail(f"no FC file for {t.fc_module} in the pinned FC ({t.fc_source.relative_to(ROOT)})")
        return r, meta
    check_fc_source(t, r)
    if meta and isinstance(meta.get("theorems"), list):
        run_fc_check(t, meta["theorems"], r)
    if not t.solution.exists():
        r.fail(f"missing solution {t.solution.relative_to(ROOT)}")
    else:
        check_imports(t, r)
    return r, meta


def make_config(t: Target, theorems: list[str]) -> dict:
    return {
        "challenge_module": t.fc_module,
        "solution_module": t.solution_module,
        "theorem_names": theorems,
        "permitted_axioms": PERMITTED_AXIOMS,
        "enable_nanoda": False,
    }


def verify(t: Target, paranoid: bool, config_path: Path | None = None) -> Report:
    r, meta = validate(t)
    r.data["stage"] = "validate"
    if not r.ok:
        return r
    cfg = make_config(t, meta["theorems"])
    if config_path is not None:  # tests: write a throwaway config outside the trusted tree
        path = config_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    else:
        path = t.config
        if not path.exists() or json.loads(path.read_text()) != cfg:
            r.fail(f"{path.relative_to(ROOT)} is missing or differs from the generated config")
            return r
    r.data["stage"] = "comparator"
    cmd = [str(COMPARATOR), str(path)] + (["--paranoid"] if paranoid else [])
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    r.data["comparator_exit"] = p.returncode
    r.data["comparator_log_tail"] = (p.stdout + p.stderr).splitlines()[-40:]
    if p.returncode != 0:
        r.fail({1: "comparator rejected the solution", 2: "comparator could not run"}
               .get(p.returncode, f"comparator exited {p.returncode}"))
    return r


# ---------------------------------------------------------------------------- CLI

def entry_paths(args: list[str]) -> list[Path]:
    return [Path(a) for a in args] if args else sorted(ENTRIES.rglob("*.toml"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fcarchive", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate").add_argument("entries", nargs="*")
    v = sub.add_parser("verify")
    v.add_argument("entries", nargs="*")
    v.add_argument("--paranoid", action="store_true")
    sub.add_parser("config").add_argument("entry")
    a = ap.parse_args(argv)

    if a.cmd == "config":
        t = Target.of_entry(Path(a.entry))
        r, meta = validate(t)
        if not r.ok:
            print(json.dumps(r.__dict__, indent=2, ensure_ascii=False), file=sys.stderr)
            return 1
        print(json.dumps(make_config(t, meta["theorems"]), indent=2, ensure_ascii=False))
        return 0
    reports = []
    for e in entry_paths(a.entries):
        t = Target.of_entry(e)
        reports.append(validate(t)[0] if a.cmd == "validate" else verify(t, a.paranoid))
    print(json.dumps([r.__dict__ for r in reports], indent=2, ensure_ascii=False))
    return 0 if all(r.ok for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
