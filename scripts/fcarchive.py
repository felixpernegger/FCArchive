#!/usr/bin/env python3
"""fcarchive: tooling for the FC archive (Python 3 stdlib only; Lean only via `fc_check`).

Commands:
  scaffold DECL           create entry + solution skeleton (verbatim FC copy) for an FC theorem
  generate [--check]      regenerate comparator configs from entries (idempotent)
  validate [ENTRY...]     entry checks; with --base REF also trusted paths, ledger, generated files
  changed --base REF      entries affected by changes relative to REF
  verify [ENTRY...]       validate, then comparator; structured JSON results (--out FILE)
  ledger-record FILE      append ledger records for `verify --out` results
  ledger-mark ENTRY       append a manual status record (stale / needs-repair / superseded)
  check-pin [--rev REV]   FC pin: official URL, reachable from FC main, manifest and toolchain match
  bump-fc COMMIT          move the FC pin, re-verify affected entries, classify ok/stale/needs-repair
  config ENTRY            print the comparator config generated for an entry
  ci-gate ...             PR gate: trusted paths (maintainer allowlist read from base), schema, consistency
  ledger-check --base R   the ledger branch only gained well-formed records since R
  ledger-history          the whole ledger branch is linear, append-only and well-formed
  comment-body DIR        PR comment markdown from a (untrusted) results artifact
  bump-pr-body REPORT     PR description for a bump-fc report
  trusted-paths ...       unforgeable trusted-paths verdict from the GitHub API file list

Environment: FCARCHIVE_ROOT=<tree> judges that tree with this file's code (CI: base code, PR tree).

ENTRY is a path `entries/<fc path>.toml`.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

# CODE_ROOT holds the code that runs (scripts/, tools/, .tools/); ROOT is the tree being judged.
# They coincide locally. In CI the *base* revision's code judges the PR tree: FCARCHIVE_ROOT=<PR tree>.
CODE_ROOT = Path(__file__).resolve().parent.parent
ROOT = Path(os.environ.get("FCARCHIVE_ROOT") or CODE_ROOT).resolve()
ENTRIES = ROOT / "entries"
SOLUTIONS = ROOT / "FCArchive" / "Solutions"
LEMMAS = ROOT / "FCArchive" / "Lemmas"
COMPARATOR_CONFIGS = ROOT / "comparator"
# Dependencies live outside `.lake` (lakefile `packagesDir`): sandboxed builds may write all of `.lake`,
# and scripts/comparator deletes it around every run.
PACKAGES_DIR = ".deps"
FC_PKG = ROOT / PACKAGES_DIR / "formal_conjectures"
FC_PROBLEMS = FC_PKG / "FormalConjectures"
FC_CHECK = ROOT / ".lake" / "build" / "bin" / "fc_check"
COMPARATOR = CODE_ROOT / "scripts" / "comparator"
# The ledger lives on its own branch `ledger`, checked out (worktree) at ledger/, gitignored on main.
LEDGER_REPO = ROOT / "ledger"
LEDGER = LEDGER_REPO / "records"
LAKEFILE = ROOT / "lakefile.toml"
MANIFEST = ROOT / "lake-manifest.json"
TOOLCHAIN = ROOT / "lean-toolchain"
VERSIONS = CODE_ROOT / "tools" / "versions.env"
FC_MIRROR = ROOT / ".cache" / "fc-mirror.git"

FC_URL = "https://github.com/google-deepmind/formal-conjectures.git"
FC_PKG_NAME = "formal_conjectures"

PERMITTED_AXIOMS = ["propext", "Quot.sound", "Classical.choice"]
FC_ROOT = "FormalConjectures"
# Import roots a solution or lemma module may use besides FC problem modules and archive lemmas.
ALLOWED_IMPORT_ROOTS = {
    "Init", "Std", "Lean", "Lake", "Mathlib", "Batteries", "Aesop", "Qq", "Plausible",
    "ProofWidgets", "ImportGraph", "LeanSearchClient",
    "FormalConjecturesUtil", "FormalConjecturesForMathlib",
}
# "unknown": the author did not say (e.g. an entry ported from someone else's repository).
AI_ASSISTANCE = {"none", "assisted", "generated", "unknown"}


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
    # fc_check imports the FC module, so its .olean must exist. Both are trusted (pinned FC, or a test
    # fixture), so building them outside the sandbox is fine; solutions are never built here. fc_check
    # is rebuilt here because scripts/comparator deletes `.lake` after every run.
    b = subprocess.run(["lake", "build", "fc_check", t.fc_module], cwd=ROOT, capture_output=True, text=True)
    if b.returncode != 0:
        errs = [l for l in (b.stdout + b.stderr).splitlines() if "error" in l.lower()][:10]
        r.fail(f"cannot build {t.fc_module}: {errs}")
        r.data["infrastructure"] = True
        return
    cmd = ["lake", "env", str(FC_CHECK), "--problem-root", t.problem_root, t.fc_module, *theorems]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if p.returncode == 2 or not p.stdout.strip():
        r.fail(f"fc_check could not run: {p.stderr.strip()}")
        r.data["infrastructure"] = True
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


def render_json(obj) -> str:
    """The one serialization used for every generated or recorded JSON file."""
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def verify(t: Target, paranoid: bool, config_path: Path | None = None) -> Report:
    r, meta = validate(t)
    r.data["stage"] = "validate"
    if not r.ok:
        return r
    cfg = render_json(make_config(t, meta["theorems"]))
    if config_path is not None:  # tests: write a throwaway config outside the trusted tree
        path = config_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(cfg)
    else:
        path = t.config
        if not path.exists() or path.read_text() != cfg:
            r.fail(f"{path.relative_to(ROOT)} is missing or differs from the generated config (generate)")
            r.data["infrastructure"] = True
            return r
    r.data["stage"] = "comparator"
    cmd = [str(COMPARATOR), str(path)] + (["--paranoid"] if paranoid else [])
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    r.data["comparator_exit"] = p.returncode
    r.data["comparator_log_tail"] = (p.stdout + p.stderr).splitlines()[-40:]
    if p.returncode != 0:
        r.fail({1: "comparator rejected the solution", 2: "comparator could not run"}
               .get(p.returncode, f"comparator exited {p.returncode}"))
        if p.returncode != 1:
            r.data["infrastructure"] = True
    return r



# ---------------------------------------------------------------------------- git and repo state

class RepoError(Exception):
    pass


def git(*args: str, cwd: Path = ROOT, check: bool = True) -> str:
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RepoError(f"git {' '.join(args)}: {p.stderr.strip()}")
    return p.stdout


def archive_commit() -> tuple[str, bool]:
    """HEAD of the archive and whether the working tree differs from it (ignoring .gitignore)."""
    head = git("rev-parse", "HEAD").strip()
    dirty = bool(git("status", "--porcelain", "--untracked-files=normal").strip())
    return head, dirty


def read_versions() -> dict:
    out = {}
    for line in VERSIONS.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


def all_entries() -> list[Path]:
    return sorted(ENTRIES.rglob("*.toml"))


def entry_rel(entry: Path) -> str:
    return str(entry.resolve().relative_to(ROOT))


def read_entry_meta(entry: Path) -> dict | None:
    try:
        return tomllib.loads(entry.read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return None


# ---------------------------------------------------------------------------- generate

def expected_configs() -> tuple[dict[Path, str], list[str]]:
    """Config path → exact file content for every entry; plus errors for unreadable entries."""
    out, errors = {}, []
    for e in all_entries():
        meta = read_entry_meta(e)
        thms = meta.get("theorems") if meta else None
        if not (isinstance(thms, list) and thms and all(isinstance(x, str) for x in thms)):
            errors.append(f"{entry_rel(e)}: cannot generate a config (unreadable entry or bad theorems)")
            continue
        t = Target.of_entry(e)
        out[t.config] = render_json(make_config(t, thms))
    return out, errors


def generate(check: bool) -> dict:
    """Bring comparator/ in line with entries/. With check, change nothing and report drift."""
    want, errors = expected_configs()
    have = set(COMPARATOR_CONFIGS.rglob("*.json"))
    changes = []
    for path, content in sorted(want.items()):
        if not path.exists():
            changes.append(("create", path))
        elif path.read_text() != content:
            changes.append(("update", path))
    for path in sorted(have - set(want)):
        changes.append(("delete", path))
    if not check:
        for kind, path in changes:
            if kind == "delete":
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(want[path])
        for d in sorted(COMPARATOR_CONFIGS.rglob("*"), reverse=True):
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
    return {"ok": not errors and (not check or not changes), "errors": errors,
            "changes": [{"action": k, "path": str(p.relative_to(ROOT))} for k, p in changes]}


# ---------------------------------------------------------------------------- trusted paths

_SEG = r"[A-Za-z0-9_][A-Za-z0-9_.\-]*"
UNTRUSTED = [re.compile(rf"FCArchive/Solutions/(?:{_SEG}/)*{_SEG}\.lean"),
             re.compile(rf"FCArchive/Lemmas/(?:{_SEG}/)*{_SEG}\.lean"),
             re.compile(rf"entries/(?:{_SEG}/)*{_SEG}\.toml")]
GENERATED = [re.compile(rf"comparator/(?:{_SEG}/)*{_SEG}\.json")]


def path_class(path: str) -> str:
    """untrusted | generated | ledger | trusted. Anything not explicitly listed is trusted."""
    if ".." in path.split("/"):
        return "trusted"
    if any(r.fullmatch(path) for r in UNTRUSTED):
        return "untrusted"
    if any(r.fullmatch(path) for r in GENERATED):
        return "generated"
    if path.startswith("ledger/"):
        return "ledger"
    return "trusted"


@dataclass
class Change:
    status: str        # A, M, D, T (type change)
    path: str
    mode: str          # new git mode ("000000" when deleted)


def changes_since(base: str, repo: Path | None = None) -> list[Change]:
    """Working tree (incl. untracked files) relative to `base`, renames as delete + add."""
    repo = repo or ROOT
    out = []
    raw = git("diff", "--raw", "--no-renames", "-z", base, cwd=repo)
    fields = raw.split("\0")
    i = 0
    while i < len(fields) - 1:
        meta, path = fields[i], fields[i + 1]
        i += 2
        parts = meta.lstrip(":").split()
        out.append(Change(status=parts[4][0], path=path, mode=parts[1]))
    for path in git("ls-files", "--others", "--exclude-standard", "-z", cwd=repo).split("\0"):
        if path:
            full = repo / path
            out.append(Change("A", path, "120000" if full.is_symlink() else "100644"))
    return out


# What the FC-bump bot (maintainer scope "pin") may change.
PIN_FILES = frozenset({"lakefile.toml", "lake-manifest.json", "lean-toolchain"})


def classify_changes(changes: list[Change], allow_trusted: bool | frozenset = False) -> dict:
    """The path rules of invariant 3, shared by the PR gate (git diff) and the unforgeable
    trusted-paths check (GitHub API file list). `mode` may be None when the source cannot tell."""
    def allowed(path: str) -> bool:
        return allow_trusted is True or (isinstance(allow_trusted, frozenset) and path in allow_trusted)

    violations, notes, generated = [], [], []
    for c in changes:
        cls = path_class(c.path)
        if cls == "untrusted":
            if c.status == "D":
                (notes if allow_trusted is True else violations).append(
                    f"{c.path}: deleting entries or solutions is a maintainer action")
            elif c.mode is not None and c.mode not in ("100644", "100755"):
                violations.append(f"{c.path}: must be a regular file (mode {c.mode})")
        elif cls == "generated":
            generated.append(c)
        elif cls == "ledger":
            violations.append(f"{c.path}: ledger records are written only by the main-branch workflow")
        else:
            (notes if allowed(c.path) else violations).append(f"{c.path}: trusted path changed")
    return {"violations": violations, "notes": notes, "generated": generated}


def check_trusted_paths(base: str, allow_trusted: bool | frozenset = False) -> dict:
    """Invariant 3. Contributors may add/modify untrusted files only (regular files, no symlinks).
    Generated files may change only if they equal regeneration; the ledger never changes in a PR.
    `allow_trusted`: True for a full maintainer, a set of paths for a scoped one (the bump bot)."""
    changes = changes_since(base)
    cl = classify_changes(changes, allow_trusted)
    violations, notes = cl["violations"], cl["notes"]
    gen = generate(check=True)
    if not gen["ok"]:
        violations += [f"generated files out of date: {x['action']} {x['path']}" for x in gen["changes"]]
        violations += gen["errors"]
    return {"ok": not violations, "base": base, "violations": violations, "maintainer_notes": notes,
            "generated_changed": bool(cl["generated"]),
            "changed": [{"status": c.status, "path": c.path, "class": path_class(c.path)} for c in changes]}


_RECORD_PATH = re.compile(r"records/\d{4}-\d{2}/[A-Za-z0-9_.-]+\.json")


def check_ledger_append_only(base: str, repo: Path | None = None) -> dict:
    """Invariant 7, on the `ledger` branch (worktree at ledger/): relative to `base`, the branch only
    gains new, well-formed record files under records/<YYYY-MM>/."""
    repo = repo or LEDGER_REPO
    if not (repo / ".git").exists():
        return {"ok": False, "violations": [f"{repo} is not a checkout of the ledger branch"]}
    violations = []
    for c in changes_since(base, repo):
        if c.status != "A":
            violations.append(f"{c.path}: ledger files may only be added (status {c.status})")
        elif not _RECORD_PATH.fullmatch(c.path) or c.mode != "100644":
            violations.append(f"{c.path}: unexpected file in the ledger")
        else:
            try:
                rec = json.loads((repo / c.path).read_text())
                missing = LEDGER_FIELDS - rec.keys()
                if missing:
                    violations.append(f"{c.path}: missing fields {sorted(missing)}")
                elif Path(c.path).stem != rec["id"]:
                    violations.append(f"{c.path}: file name does not match id {rec['id']}")
            except (OSError, json.JSONDecodeError) as e:
                violations.append(f"{c.path}: unreadable record: {e}")
    return {"ok": not violations, "violations": violations}


def check_ledger_history(repo: Path | None = None) -> dict:
    """Invariant 7 over the whole `ledger` branch: linear history; the root commit adds only README.md
    and records; every later commit only adds well-formed record files. Push-triggered workflows are
    read from the pushed branch, which holds no workflows, so this runs from main instead."""
    repo = repo or LEDGER_REPO
    if not (repo / ".git").exists():
        return {"ok": False, "violations": [f"{repo} is not a checkout of the ledger branch"]}
    violations, ids = [], set()

    def check_record(commit: str, path: str) -> None:
        try:
            rec = json.loads(git("show", f"{commit}:{path}", cwd=repo))
        except (RepoError, json.JSONDecodeError) as e:
            violations.append(f"{commit[:12]} {path}: unreadable record: {e}")
            return
        missing = LEDGER_FIELDS - rec.keys()
        if missing:
            violations.append(f"{commit[:12]} {path}: missing fields {sorted(missing)}")
        elif Path(path).stem != rec["id"] or rec["id"] in ids:
            violations.append(f"{commit[:12]} {path}: id {rec['id']!r} mismatched or duplicated")
        else:
            ids.add(rec["id"])

    commits = git("rev-list", "--reverse", "--topo-order", "HEAD", cwd=repo).split()
    for c in commits:
        parents = git("rev-list", "--parents", "-n", "1", c, cwd=repo).split()[1:]
        if len(parents) > 1:
            violations.append(f"{c[:12]}: merge commits are not allowed in the ledger")
            continue
        if not parents:
            for line in git("ls-tree", "-r", c, cwd=repo).splitlines():
                meta, path = line.split("\t", 1)
                mode = meta.split()[0]
                if path == "README.md":
                    continue
                if not _RECORD_PATH.fullmatch(path) or mode != "100644":
                    violations.append(f"{c[:12]} (root): unexpected file {path}")
                else:
                    check_record(c, path)
            continue
        for change in git("diff", "--raw", "--no-renames", parents[0], c, cwd=repo).splitlines():
            meta, path = change.split("\t", 1)
            parts = meta.lstrip(":").split()
            status, mode = parts[4][0], parts[1]
            if status != "A":
                violations.append(f"{c[:12]} {path}: ledger files may only be added (status {status})")
            elif not _RECORD_PATH.fullmatch(path) or mode != "100644":
                violations.append(f"{c[:12]} {path}: unexpected file in the ledger")
            else:
                check_record(c, path)
    return {"ok": not violations, "commits": len(commits), "records": len(ids), "violations": violations}


def check_consistency() -> dict:
    """Every entry has a solution and vice versa."""
    problems = []
    entries = {tuple(fc_rel_of_entry(e)) for e in all_entries()}
    sols = {tuple(p.relative_to(SOLUTIONS).with_suffix("").parts) for p in SOLUTIONS.rglob("*.lean")}
    problems += [f"entry without solution: {'/'.join(x)}" for x in sorted(entries - sols)]
    problems += [f"solution without entry: {'/'.join(x)}" for x in sorted(sols - entries)]
    return {"ok": not problems, "problems": problems}


def archive_closure(t: Target) -> set[str]:
    """Archive modules (solution and lemmas) in the solution's import closure."""
    todo, seen = [t.solution_module], set()
    while todo:
        mod = todo.pop()
        if mod in seen:
            continue
        seen.add(mod)
        src = source_of_module(mod)
        if src and src.exists():
            todo += [i for i in parse_imports(src.read_text()) if i.startswith("FCArchive.")]
    return seen


# Trusted changes that can change any verdict: re-verify everything.
GLOBAL_PATHS = ("lakefile.toml", "lake-manifest.json", "lean-toolchain", "tools/", "scripts/comparator",
                "scripts/fcarchive")


def changed_entries(base: str) -> dict:
    changes = changes_since(base)
    paths = [c.path for c in changes]
    if any(p.startswith(g) for p in paths for g in GLOBAL_PATHS):
        return {"all": True, "entries": [entry_rel(e) for e in all_entries()]}
    hit = set()
    changed_modules = set()
    for p in paths:
        parts = Path(p).with_suffix("").parts
        if p.startswith("entries/") or p.startswith("FCArchive/Solutions/"):
            rel = parts[1:] if p.startswith("entries/") else parts[2:]
            e = ENTRIES.joinpath(*rel).with_suffix(".toml")
            if e.exists():
                hit.add(e)
        elif p.startswith("FCArchive/Lemmas/"):
            changed_modules.add(module_name(list(parts)))
    if changed_modules:
        for e in all_entries():
            if archive_closure(Target.of_entry(e)) & changed_modules:
                hit.add(e)
    return {"all": False, "entries": sorted(entry_rel(e) for e in hit)}


# ---------------------------------------------------------------------------- FC pin

class FCMirror:
    """A blob-less mirror of FC's main branch, fetched from the official URL only."""

    def __init__(self, path: Path = FC_MIRROR):
        self.path = path

    def git(self, *args: str, check: bool = True) -> str:
        return git(*args, cwd=self.path, check=check)

    def fetch(self) -> "FCMirror":
        if not (self.path / "HEAD").exists():
            self.path.mkdir(parents=True, exist_ok=True)
            git("init", "-q", "--bare", str(self.path))
            self.git("remote", "add", "fc", FC_URL)
            self.git("config", "remote.fc.promisor", "true")
            self.git("config", "remote.fc.partialclonefilter", "blob:none")
        if self.git("remote", "get-url", "fc").strip() != FC_URL:
            raise RepoError(f"{self.path}: remote is not {FC_URL}")
        self.git("fetch", "-q", "--filter=blob:none", "--no-tags", "fc", "+refs/heads/main:refs/remotes/fc/main")
        return self

    def main_head(self) -> str:
        return self.git("rev-parse", "refs/remotes/fc/main").strip()

    def on_main(self, rev: str) -> bool:
        """`rev` is a commit and an ancestor of (or equal to) FC's main."""
        def ok(*args: str) -> bool:
            return subprocess.run(["git", *args], cwd=self.path, capture_output=True).returncode == 0
        return (bool(re.fullmatch(r"[0-9a-f]{40}", rev)) and ok("cat-file", "-e", f"{rev}^{{commit}}")
                and ok("merge-base", "--is-ancestor", rev, "refs/remotes/fc/main"))

    def show(self, rev: str, path: str) -> str:
        return self.git("show", f"{rev}:{path}")

    def changed_files(self, old: str, new: str) -> list[str]:
        return [x for x in self.git("diff", "--name-only", "--no-renames", old, new).splitlines() if x]


def read_pin() -> dict:
    lf = tomllib.loads(LAKEFILE.read_text())
    man = json.loads(MANIFEST.read_text())
    return {"lakefile_requires": lf.get("require", []), "packages_dir": lf.get("packagesDir"), "manifest": man,
            "toolchain": TOOLCHAIN.read_text().strip()}


def pinned_rev() -> str:
    reqs = read_pin()["lakefile_requires"]
    return reqs[0]["rev"] if reqs else ""


def check_pin(mirror: FCMirror | None = None, rev: str | None = None) -> dict:
    """Invariant 2, checked against the official repository (network)."""
    problems = []
    pin = read_pin()
    reqs = pin["lakefile_requires"]
    if len(reqs) != 1 or reqs[0].get("name") != FC_PKG_NAME:
        problems.append(f"lakefile.toml must require exactly one package, {FC_PKG_NAME}")
        return {"ok": False, "problems": problems}
    req = reqs[0]
    rev = rev or req.get("rev", "")
    if set(req) != {"name", "git", "rev"}:
        problems.append(f"lakefile require has unexpected keys {sorted(set(req) - {'name', 'git', 'rev'})}")
    if req.get("git") != FC_URL:
        problems.append(f"lakefile git URL is {req.get('git')!r}, must be {FC_URL!r}")
    if not re.fullmatch(r"[0-9a-f]{40}", req.get("rev", "")):
        problems.append("lakefile rev must be a full 40-hex commit")
    if pin["packages_dir"] != PACKAGES_DIR or pin["manifest"].get("packagesDir") != PACKAGES_DIR:
        problems.append(f"packagesDir must be {PACKAGES_DIR!r} in lakefile.toml and lake-manifest.json "
                        f"(outside .lake, which sandboxed builds may write)")
    pkgs = {p["name"]: p for p in pin["manifest"].get("packages", [])}
    fcp = pkgs.get(FC_PKG_NAME)
    if not fcp or fcp.get("type") != "git" or fcp.get("url") != FC_URL or fcp.get("rev") != req.get("rev"):
        problems.append("lake-manifest.json entry for formal_conjectures does not match the lakefile pin")
    mirror = mirror or FCMirror().fetch()
    if not mirror.on_main(rev):
        problems.append(f"{rev} is not reachable from main of {FC_URL}")
        return {"ok": False, "rev": rev, "problems": problems}
    fc_toolchain = mirror.show(rev, "lean-toolchain").strip()
    if pin["toolchain"] != fc_toolchain:
        problems.append(f"lean-toolchain is {pin['toolchain']!r}, FC has {fc_toolchain!r}")
    fc_pkgs = {p["name"]: p for p in json.loads(mirror.show(rev, "lake-manifest.json"))["packages"]}
    for name, p in fc_pkgs.items():
        ours = pkgs.get(name)
        if not ours or ours.get("url") != p.get("url") or ours.get("rev") != p.get("rev"):
            problems.append(f"manifest package {name} differs from FC's manifest at {rev[:12]}")
    for name in set(pkgs) - set(fc_pkgs) - {FC_PKG_NAME}:
        problems.append(f"manifest has package {name} that FC's manifest does not")
    checkout = FC_PKG / ".git"
    if checkout.exists():
        head = git("rev-parse", "HEAD", cwd=FC_PKG).strip()
        if head != req.get("rev"):
            problems.append(f"{PACKAGES_DIR} checkout of FC is at {head[:12]}, not the pin (run lake update/build)")
    return {"ok": not problems, "rev": rev, "fc_main": mirror.main_head(), "problems": problems}


# ---------------------------------------------------------------------------- results and ledger

LEDGER_FIELDS = {"schema", "id", "entry", "fc_module", "declarations", "fc_commit", "archive_commit",
                 "archive_dirty", "lean_toolchain", "kernels", "backend", "result", "reasons", "timestamp",
                 "statement_fingerprint", "supersedes"}
RESULTS = ("ok", "rejected", "stale", "needs-repair", "superseded", "error")

# Comparator / fc_check messages meaning "FC's statement is no longer the one this solution proves".
STALE_MARKERS = ("theorem statement do not match", "Const does not match between challenge",
                 "Const not found in challenge", "constant kind don't match",
                 "does not exist in the pinned FC", "answer not fixed", "still categorised `research open`",
                 "no FC file for", "not a theorem", ": declared in ", "deprecated answer")


def classify(r: Report, previously_ok: bool) -> str:
    if r.ok:
        return "ok"
    if r.data.get("infrastructure"):
        return "error"
    if not previously_ok:
        return "rejected"
    text = r.reasons + r.data.get("comparator_log_tail", [])
    return "stale" if any(m in x for m in STALE_MARKERS for x in text) else "needs-repair"


def fingerprint(t: Target) -> dict:
    """Placeholder: hashes the FC source file, not the elaborated statement."""
    h = hashlib.sha256(t.fc_source.read_bytes()).hexdigest() if t.fc_source.exists() else None
    return {"method": "placeholder:fc-source-sha256", "value": h}


def kernels(paranoid: bool, versions: dict) -> list[dict]:
    ks = [{"name": "lean", "version": TOOLCHAIN.read_text().strip()}]
    if paranoid:
        ks.append({"name": "nanoda", "version": versions.get("NANODA_REV")})
    return ks


def ledger_records() -> list[dict]:
    recs = []
    for p in LEDGER.rglob("*.json"):
        try:
            recs.append(json.loads(p.read_text()))
        except (OSError, json.JSONDecodeError):
            continue
    return sorted(recs, key=lambda r: (r.get("timestamp", ""), r.get("id", "")))


def latest_record(entry: str) -> dict | None:
    """Head of the entry's `supersedes` chain: the record no other record supersedes. Timestamps are
    verification times and need not follow append order, so they only break ties."""
    recs = [r for r in ledger_records() if r.get("entry") == entry]
    superseded = {r.get("supersedes") for r in recs}
    heads = [r for r in recs if r.get("id") not in superseded]
    return heads[-1] if heads else (recs[-1] if recs else None)


def previously_ok(entry: str) -> bool:
    """Was the latest *verdict* `ok`? `error` records (infrastructure) say nothing about the proof,
    so they are skipped when walking back along the supersedes chain."""
    by_id = {r.get("id"): r for r in ledger_records() if r.get("entry") == entry}
    rec = latest_record(entry)
    while rec and rec.get("result") == "error":
        rec = by_id.get(rec.get("supersedes"))
    return bool(rec and rec.get("result") == "ok")


def verify_result(t: Target, paranoid: bool, prior_ok: bool | None = None) -> dict:
    """Run verify and package everything a ledger record needs."""
    rel = entry_rel(t.entry)
    r = verify(t, paranoid)
    meta = read_entry_meta(t.entry) or {}
    versions = read_versions()
    head, dirty = archive_commit()
    prior = previously_ok(rel) if prior_ok is None else prior_ok
    return {
        "entry": rel, "fc_module": t.fc_module, "declarations": meta.get("theorems"),
        "result": classify(r, prior), "ok": r.ok, "previously_ok": prior,
        "stage": r.data.get("stage"), "reasons": r.reasons,
        "comparator_exit": r.data.get("comparator_exit"),
        "comparator_log_tail": r.data.get("comparator_log_tail", []),
        "fc_commit": pinned_rev(), "archive_commit": head, "archive_dirty": dirty,
        "lean_toolchain": TOOLCHAIN.read_text().strip(),
        "kernels": kernels(paranoid, versions) if r.data.get("stage") == "comparator" else [],
        "backend": {"kind": "standalone-comparator", "comparator": versions.get("COMPARATOR_REV"),
                    "lean4export": versions.get("LEAN4EXPORT_REV"), "landrun": versions.get("LANDRUN_REV")},
        "timestamp": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "statement_fingerprint": fingerprint(t),
    }


def _slug(entry: str) -> str:
    rel = Path(entry).relative_to("entries").with_suffix("")
    return re.sub(r"[^A-Za-z0-9_.-]", "_", "__".join(rel.parts))


def write_record(res: dict, result: str | None = None, note: str | None = None,
                 superseded_by: str | None = None) -> Path:
    """Append one record. Never overwrites: the file is created exclusively."""
    if not LEDGER_REPO.is_dir():
        raise RepoError(f"{LEDGER_REPO} missing: check out the ledger branch there "
                        "(git worktree add ledger ledger)")
    prev = latest_record(res["entry"])
    ts = res["timestamp"]
    base_id = f"{ts.replace('-', '').replace(':', '')}-{_slug(res['entry'])}-{res['archive_commit'][:7]}"
    rec = {
        "schema": 1, "id": base_id, "entry": res["entry"], "fc_module": res["fc_module"],
        "declarations": res["declarations"], "fc_commit": res["fc_commit"],
        "archive_commit": res["archive_commit"], "archive_dirty": res["archive_dirty"],
        "lean_toolchain": res["lean_toolchain"], "kernels": res["kernels"], "backend": res["backend"],
        "result": result or res["result"], "reasons": res["reasons"], "timestamp": ts,
        "statement_fingerprint": res["statement_fingerprint"],
        "supersedes": prev["id"] if prev else None,
    }
    if note:
        rec["note"] = note
    if superseded_by:
        rec["superseded_by"] = superseded_by
    assert rec["result"] in RESULTS
    month = LEDGER / ts[:7]
    month.mkdir(parents=True, exist_ok=True)
    for n in range(100):
        rid = base_id if n == 0 else f"{base_id}-{n}"
        path = month / f"{rid}.json"
        try:
            with open(path, "x") as f:
                rec["id"] = rid
                f.write(render_json(rec))
            return path
        except FileExistsError:
            continue
    raise RepoError(f"cannot allocate a ledger id for {base_id}")


def removed_entry_records(head: str, dirty: bool) -> list[Path]:
    """Entries that have ledger history but no entry file any more become `superseded`, never vanish."""
    written = []
    latest: dict[str, dict] = {}
    for r in ledger_records():
        latest[r["entry"]] = r
    for entry, rec in sorted(latest.items()):
        if not (ROOT / entry).exists() and rec.get("result") != "superseded":
            res = {k: rec.get(k) for k in LEDGER_FIELDS}
            res.update(archive_commit=head, archive_dirty=dirty, reasons=["entry file removed"], kernels=[],
                       timestamp=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
            written.append(write_record(res, result="superseded", note="entry removed from the archive"))
    return written


# ---------------------------------------------------------------------------- scaffold

def find_fc_files_declaring(decl: str) -> list[Path]:
    """Text search narrowing; `fc_check` confirms. A declaration `A.B.c` may be written as any suffix
    (`c`, `B.c`, …) inside matching namespaces. A suffix that drops `…B.` only counts in a file that
    opens a namespace ending in `B`; otherwise a bare `conjecture` would match hundreds of files."""
    parts = split_module(decl)
    pats = []
    for k in range(len(parts)):
        s = ".".join(quote_component(x) for x in parts[k:])
        ns = None if k == 0 else re.compile(rf"\bnamespace\s+(?:\S+\.)?{re.escape(quote_component(parts[k - 1]))}(?=\s)")
        pats.append((re.compile(rf"\b(?:theorem|lemma)\s+{re.escape(s)}(?=[\s:({{\[⦃])"), ns))
    hits = []
    for p in sorted(FC_PROBLEMS.rglob("*.lean")):
        text = p.read_text()
        if any(pt.search(text) and (ns is None or ns.search(text)) for pt, ns in pats):
            hits.append(p)
    return hits


def fc_module_of_path(p: Path) -> str:
    return module_name([FC_ROOT] + list(p.relative_to(FC_PROBLEMS).with_suffix("").parts))


def scaffold(decl: str, author: str, github: str | None, ai: str, source: str | None) -> dict:
    candidates = find_fc_files_declaring(decl)
    found = []
    for p in candidates:
        mod = fc_module_of_path(p)
        subprocess.run(["lake", "build", "fc_check", mod], cwd=ROOT, capture_output=True, text=True)
        out = subprocess.run(["lake", "env", str(FC_CHECK), mod, decl], cwd=ROOT, capture_output=True, text=True)
        if out.returncode == 2 or not out.stdout.strip():
            continue
        d = json.loads(out.stdout)["declarations"][0]
        if d.get("module") == mod:
            found.append((p, mod, d))
    if len(found) != 1:
        return {"ok": False, "reasons": [f"{decl}: found in {len(found)} FC files at the pin "
                                         f"(text candidates: {[str(c.relative_to(FC_PKG)) for c in candidates]})"]}
    p, mod, d = found[0]
    if not d["ok"]:
        return {"ok": False, "reasons": [f"{decl}: not eligible: {x}" for x in d["reasons"]]}
    rel = list(p.relative_to(FC_PROBLEMS).with_suffix("").parts)
    entry = ENTRIES.joinpath(*rel).with_suffix(".toml")
    actions = []
    if entry.exists():
        meta = read_entry_meta(entry) or {}
        thms = meta.get("theorems", [])
        if decl in thms:
            actions.append(f"{entry_rel(entry)}: already lists {decl}")
        else:
            # Append to the theorems array without reformatting the rest of the file.
            text = entry.read_text()
            new = re.sub(r"(?m)^theorems\s*=\s*\[(.*?)\]",
                         lambda m: f"theorems = [{m.group(1).rstrip(', ')}, {json.dumps(decl, ensure_ascii=False)}]",
                         text, count=1, flags=re.S)
            entry.write_text(new)
            actions.append(f"{entry_rel(entry)}: added {decl}")
    else:
        entry.parent.mkdir(parents=True, exist_ok=True)
        q = lambda s: json.dumps(s, ensure_ascii=False)  # TOML basic strings share JSON escapes here
        src = source or f"https://github.com/google-deepmind/formal-conjectures/blob/{pinned_rev()}/" \
                        f"{p.relative_to(FC_PKG)}"
        lines = [f"fc_module = {q(mod)}", f"theorems = [{q(decl)}]", f"source = {q(src)}", "",
                 "[[authors]]", f"name = {q(author)}"]
        if github:
            lines.append(f"github = {q(github)}")
        lines += ["", "[provenance]", f"ai_assistance = {q(ai)}", "ai_tools = []", 'notes = ""', ""]
        entry.write_text("\n".join(lines))
        actions.append(f"created {entry_rel(entry)}")
    t = Target.of_entry(entry)
    if t.solution.exists():
        actions.append(f"{t.solution.relative_to(ROOT)} exists; left untouched")
    else:
        t.solution.parent.mkdir(parents=True, exist_ok=True)
        t.solution.write_bytes(p.read_bytes())  # verbatim copy; target proofs are FC's (`sorry` if open)
        actions.append(f"created {t.solution.relative_to(ROOT)} (verbatim copy of {p.relative_to(FC_PKG)})")
    gen = generate(check=False)
    actions += [f"{c['action']} {c['path']}" for c in gen["changes"]]
    return {"ok": True, "fc_module": mod, "actions": actions}


# ---------------------------------------------------------------------------- bump-fc

# FC paths whose change can affect every statement or proof.
FC_GLOBAL = ("lean-toolchain", "lake-manifest.json", "lakefile.toml", "lakefile.lean",
             "FormalConjecturesUtil", "FormalConjecturesForMathlib")


def affected_by_fc_change(changed: list[str]) -> tuple[bool, list[Path]]:
    if any(c == g or c.startswith(g + "/") or c.startswith(g + ".") for c in changed for g in FC_GLOBAL):
        return True, all_entries()
    changed_set = set(changed)
    hit = []
    for e in all_entries():
        t = Target.of_entry(e)
        files = {str(source_of_module(m).relative_to(FC_PKG)) for m in fc_imports_closure(t.fc_module)
                 if source_of_module(m)}
        if files & changed_set:
            hit.append(e)
    return False, hit


def bump_fc(new: str, paranoid: bool, dry_run: bool, allow_toolchain_change: bool) -> dict:
    old = pinned_rev()
    mirror = FCMirror().fetch()
    if not re.fullmatch(r"[0-9a-f]{40}", new):
        new = mirror.git("rev-parse", f"{new}^{{commit}}").strip()
    if not mirror.on_main(new):
        return {"ok": False, "reasons": [f"{new} is not reachable from main of {FC_URL}"]}
    if new == old:
        return {"ok": True, "old": old, "new": new, "reasons": ["already pinned"], "entries": []}
    changed = mirror.changed_files(old, new)
    everything, affected = affected_by_fc_change(changed)
    new_toolchain = mirror.show(new, "lean-toolchain").strip()
    toolchain_changed = new_toolchain != TOOLCHAIN.read_text().strip()
    report = {"old": old, "new": new, "fc_files_changed": len(changed), "all_affected": everything,
              "toolchain_changed": toolchain_changed, "new_toolchain": new_toolchain,
              "affected": [entry_rel(e) for e in affected]}
    if dry_run:
        return {"ok": True, **report}
    if toolchain_changed and not allow_toolchain_change:
        return {"ok": False, **report, "reasons": [
            "toolchain changes: update tools/versions.env (comparator/lean4export for the new Lean, or switch "
            "scripts/comparator to `lake comparator` for Lean >= 4.35), then rerun with --allow-toolchain-change"]}
    text = LAKEFILE.read_text()
    if text.count(old) != 1:
        return {"ok": False, **report, "reasons": ["cannot locate the pinned rev in lakefile.toml"]}
    LAKEFILE.write_text(text.replace(old, new))
    TOOLCHAIN.write_text(new_toolchain + "\n")
    steps = [(["lake", "update", FC_PKG_NAME], "lake update failed"),
             (["lake", "build", "fc_check"],
              "the trusted checker tools/FCCheck.lean no longer builds against the new FC "
              "(FC's attribute API changed?); update it before bumping")]
    for cmd, why in steps:
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if p.returncode != 0:
            errs = [l for l in (p.stdout + p.stderr).splitlines() if "error" in l.lower()][:20]
            return {"ok": False, **report, "reasons": [why], "errors": errs,
                    "note": "lakefile.toml, lean-toolchain and lake-manifest.json are left modified; "
                            "`git checkout` them to abandon the bump"}
    pin = check_pin(mirror)
    report["pin_check"] = pin
    if not pin["ok"]:
        return {"ok": False, **report, "reasons": ["pin check failed after update"]}
    results = [verify_result(Target.of_entry(e), paranoid, prior_ok=True) for e in affected]
    report["results"] = results
    report["classification"] = {r["entry"]: r["result"] for r in results}
    return {"ok": all(r["result"] == "ok" for r in results), **report}


# ---------------------------------------------------------------------------- CI helpers

def maintainers_at(base: str) -> list[dict]:
    """The maintainer allowlist as of `base` (never the PR's copy)."""
    try:
        data = json.loads(git("show", f"{base}:.github/maintainers.json"))
    except (RepoError, json.JSONDecodeError):
        return []
    return [m for m in data.get("maintainers", [])
            if isinstance(m.get("id"), int) and m.get("scope") in ("all", "pin")]


def ci_gate(base: str, author_id: int, head_repo: str, base_repo: str) -> dict:
    """PR gate: everything that needs no untrusted code built. Trusted changes are allowed only for
    an allowlisted author (by numeric id, list read from `base`) on a branch of this repository."""
    who = next((m for m in maintainers_at(base) if m["id"] == author_id), None)
    same_repo = head_repo == base_repo
    allow: bool | frozenset = False
    if who and same_repo:
        allow = True if who["scope"] == "all" else PIN_FILES
    trusted = check_trusted_paths(base, allow)
    changed = changed_entries(base)
    schema = []
    for e in changed["entries"]:
        t = Target.of_entry(ROOT / e)
        r = Report(entry=e)
        load_entry(t, r)
        schema.append(r.__dict__)
    consistency = check_consistency()
    ok = trusted["ok"] and consistency["ok"] and all(x["ok"] for x in schema)
    return {"ok": ok, "base": base, "author_id": author_id, "maintainer": who["login"] if who else None,
            "maintainer_scope": who["scope"] if who else None, "same_repo": same_repo,
            "trusted_paths": trusted, "consistency": consistency, "entry_schema": schema,
            "changed_entries": changed}


_SAFE_ENTRY = re.compile(r"entries/[A-Za-z0-9_./-]{1,200}\.toml")


def _fence(text: str, limit: int = 4000) -> str:
    """Untrusted text, shown inert: in a fenced block, markdown and @-mentions are not rendered."""
    text = str(text).replace("~~~", "~ ~ ~")[:limit]
    return f"~~~text\n{text}\n~~~"


def comment_body(gate: dict | None, verify: dict | None, selftest: dict | None = None) -> str:
    """Markdown for the PR comment. Everything in the artifact is untrusted data: only enum values
    and pattern-checked entry paths are rendered as markdown, everything else goes in fences."""
    lines = ["<!-- fcarchive-results -->", "## FC archive verification", ""]
    if not isinstance(gate, dict):
        lines.append("Gate: **no result** (job failed before producing one).")
    else:
        lines.append(f"Gate: **{'passed' if gate.get('ok') is True else 'FAILED'}**")
        problems = []
        for k in ("trusted_paths", "consistency"):
            v = gate.get(k) if isinstance(gate.get(k), dict) else {}
            problems += [x for x in v.get("violations", []) + v.get("problems", []) if isinstance(x, str)]
        for r in gate.get("entry_schema", []) if isinstance(gate.get("entry_schema"), list) else []:
            if isinstance(r, dict):
                problems += [f"{r.get('entry')}: {x}" for x in r.get("reasons", []) if isinstance(x, str)]
        if problems:
            lines.append(_fence("\n".join(problems[:50])))
    if isinstance(selftest, dict):
        lines.append(f"Maintainer self-tests: **{'passed' if selftest.get('ok') is True else 'FAILED'}**")
        if selftest.get("ok") is not True:
            lines.append(_fence("\n".join(x for x in selftest.get("tail", []) if isinstance(x, str))))
    lines.append("")
    results = verify.get("results") if isinstance(verify, dict) else None
    if not isinstance(results, list):
        lines.append("Verify: **no result**.")
    elif not results:
        lines.append("Verify: no entries affected.")
    else:
        lines += ["| entry | result | kernels |", "|---|---|---|"]
        details = []
        for r in results[:100]:
            if not isinstance(r, dict):
                continue
            entry = r.get("entry") if isinstance(r.get("entry"), str) and _SAFE_ENTRY.fullmatch(r["entry"]) \
                else "(invalid entry name)"
            result = r.get("result") if r.get("result") in RESULTS else "invalid"
            ks = r.get("kernels") if isinstance(r.get("kernels"), list) else []
            kn = ", ".join(k["name"] for k in ks if isinstance(k, dict) and k.get("name") in ("lean", "nanoda"))
            lines.append(f"| `{entry}` | **{result}** | {kn or '-'} |")
            if result != "ok":
                reasons = [x for x in r.get("reasons", []) if isinstance(x, str)]
                log = [x for x in r.get("comparator_log_tail", []) if isinstance(x, str)][-15:]
                details.append(f"<details><summary><code>{entry}</code></summary>\n\n"
                               + _fence("\n".join(reasons + ["--- comparator log (tail) ---"] + log))
                               + "\n\n</details>")
        lines += [""] + details
    lines += ["", "_Rendered from the PR's results artifact; values are data, not instructions._"]
    return "\n".join(lines)[:60000]


def bump_pr_body(report: dict) -> str:
    """PR description for the scheduled FC bump (report is produced by trusted code on main)."""
    lines = ["<!-- fcarchive-bump -->",
             f"Bump Formal Conjectures `{report.get('old', '')[:12]}` → `{report.get('new', '')[:12]}`.", "",
             f"- FC files changed: {report.get('fc_files_changed')}",
             f"- all entries re-verified: {report.get('all_affected')}",
             f"- toolchain changed: {report.get('toolchain_changed')}", ""]
    cls = report.get("classification") or {}
    if cls:
        lines += ["| entry | result |", "|---|---|"]
        lines += [f"| `{e}` | **{c}** |" for e, c in sorted(cls.items())]
    else:
        lines.append("No entries affected.")
    if report.get("reasons"):
        lines += ["", _fence("\n".join(map(str, report["reasons"])))]
    lines += ["", "Opened by the scheduled `bump` workflow. `stale` / `needs-repair` entries get ledger "
              "records when this merges."]
    return "\n".join(lines)


# ---------------------------------------------------------------------------- unforgeable trusted-paths check

_API_STATUS = {"added": "A", "removed": "D", "modified": "M", "changed": "M", "copied": "A"}


def api_changes(files: list[dict]) -> list[Change]:
    """GitHub's `pulls/N/files` entries as Changes. A rename is a delete plus an add."""
    out = []
    for f in files:
        name, status = f.get("filename"), f.get("status")
        if not isinstance(name, str):
            raise RepoError(f"bad file entry {f!r}")
        if status == "renamed":
            out += [Change("D", str(f.get("previous_filename")), None), Change("A", name, None)]
        elif status in _API_STATUS:
            out.append(Change(_API_STATUS[status], name, None))
        elif status != "unchanged":
            raise RepoError(f"unknown file status {status!r} for {name}")
    return out


def trusted_paths_from_api(files: list[dict], changed_files: int, author_id: int, head_repo: str,
                           base_repo: str, contents: Path) -> dict:
    """Runs in `pull_request_target` with *main's* code and never checks out the PR. The file list
    comes from the GitHub API; `contents` holds, at the PR head, every changed comparator config and
    its entry (fetched by the caller as data). Allowlist: main's .github/maintainers.json."""
    data = json.loads((ROOT / ".github" / "maintainers.json").read_text())
    who = next((m for m in data.get("maintainers", []) if m.get("id") == author_id
                and m.get("scope") in ("all", "pin")), None)
    allow: bool | frozenset = False
    if who and head_repo == base_repo:
        allow = True if who["scope"] == "all" else PIN_FILES
    violations = []
    if changed_files != len(files):
        violations.append(f"GitHub listed {len(files)} of {changed_files} changed files; refusing to judge")
    changes = api_changes(files)
    cl = classify_changes(changes, allow)
    violations += cl["violations"]
    # Generated configs must equal what the PR's own entries generate (the gate checks this too, but
    # the gate runs from the PR's workflow file and can be faked).
    for c in cl["generated"]:
        cfg = contents / c.path
        rel = Path(c.path).relative_to("comparator").with_suffix("")
        entry = contents / "entries" / rel.with_suffix(".toml")
        if c.status == "D":
            if entry.exists():
                violations.append(f"{c.path}: deleted although its entry still exists")
            continue
        meta = read_entry_meta(entry) if entry.exists() else None
        thms = meta.get("theorems") if meta else None
        if not (isinstance(thms, list) and thms and all(isinstance(x, str) for x in thms)):
            violations.append(f"{c.path}: no readable entry entries/{rel}.toml to generate it from")
            continue
        parts = list(rel.parts)
        t = Target(entry=ENTRIES.joinpath(*parts).with_suffix(".toml"), fc_rel=parts,
                   fc_module=module_name([FC_ROOT] + parts), fc_source=FC_PROBLEMS.joinpath(*parts).with_suffix(".lean"),
                   solution=SOLUTIONS.joinpath(*parts).with_suffix(".lean"),
                   solution_module=module_name(["FCArchive", "Solutions"] + parts), config=ROOT / c.path)
        if not cfg.exists() or cfg.read_text() != render_json(make_config(t, thms)):
            violations.append(f"{c.path}: differs from the config generated from its entry")
    # An entry change must come with its regenerated config (or the config is unchanged and still right).
    changed_cfgs = {c.path for c in cl["generated"]}
    for c in changes:
        if c.status != "D" and path_class(c.path) == "untrusted" and c.path.startswith("entries/"):
            cfg_path = "comparator/" + str(Path(c.path).relative_to("entries").with_suffix(".json"))
            if cfg_path not in changed_cfgs:
                violations.append(f"{c.path}: changed without regenerating {cfg_path}")
    return {"ok": not violations, "maintainer": who["login"] if who else None,
            "same_repo": head_repo == base_repo, "violations": violations, "maintainer_notes": cl["notes"],
            "files": len(files)}


# ---------------------------------------------------------------------------- CLI

def entry_paths(args: list[str]) -> list[Path]:
    return [Path(a) for a in args] if args else all_entries()


def emit(obj, out: Path | None = None) -> None:
    text = render_json(obj)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
    sys.stdout.write(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fcarchive", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scaffold", help="entry + solution skeleton for an FC theorem")
    s.add_argument("decl")
    s.add_argument("--author", required=True)
    s.add_argument("--github")
    s.add_argument("--ai", choices=sorted(AI_ASSISTANCE), default="none")
    s.add_argument("--source")
    g = sub.add_parser("generate", help="regenerate comparator configs")
    g.add_argument("--check", action="store_true", help="report drift, change nothing")
    v = sub.add_parser("validate", help="entry checks (+ repo checks with --base)")
    v.add_argument("entries", nargs="*")
    v.add_argument("--base", help="git ref: also check trusted paths, ledger, generated files, consistency")
    v.add_argument("--allow-trusted", action="store_true", help="maintainer change: trusted paths allowed")
    c = sub.add_parser("changed", help="entries affected by changes relative to a ref")
    c.add_argument("--base", required=True)
    vf = sub.add_parser("verify", help="validate + comparator; structured JSON")
    vf.add_argument("entries", nargs="*")
    vf.add_argument("--paranoid", action="store_true")
    vf.add_argument("--out", type=Path)
    lr = sub.add_parser("ledger-record", help="append records for verify results")
    lr.add_argument("results", type=Path)
    lr.add_argument("--allow-dirty", action="store_true", help="local only: record a dirty working tree")
    lm = sub.add_parser("ledger-mark", help="append a manual status record")
    lm.add_argument("entry")
    lm.add_argument("--status", required=True, choices=["stale", "needs-repair", "superseded"])
    lm.add_argument("--note", required=True)
    lm.add_argument("--by", help="superseding entry (for superseded)")
    lm.add_argument("--allow-dirty", action="store_true")
    cp = sub.add_parser("check-pin", help="validate the FC pin against the official repository")
    cp.add_argument("--rev")
    b = sub.add_parser("bump-fc", help="move the FC pin and re-verify affected entries")
    b.add_argument("commit")
    b.add_argument("--paranoid", action="store_true")
    b.add_argument("--dry-run", action="store_true")
    b.add_argument("--allow-toolchain-change", action="store_true")
    b.add_argument("--out", type=Path)
    cf = sub.add_parser("config", help="print the generated comparator config for an entry")
    cf.add_argument("entry")
    gt = sub.add_parser("ci-gate", help="PR gate (no untrusted code is built)")
    gt.add_argument("--base", required=True)
    gt.add_argument("--author-id", type=int, required=True)
    gt.add_argument("--head-repo", required=True)
    gt.add_argument("--base-repo", required=True)
    gt.add_argument("--out", type=Path)
    lc = sub.add_parser("ledger-check", help="ledger branch (at ledger/) only gained records since REF")
    lc.add_argument("--base", required=True)
    sub.add_parser("ledger-history", help="whole ledger branch history is append-only and well-formed")
    cb = sub.add_parser("comment-body", help="render the PR comment from a results artifact directory")
    cb.add_argument("dir", type=Path)
    bb = sub.add_parser("bump-pr-body", help="render the bump PR description from a bump-fc report")
    bb.add_argument("report", type=Path)
    tp = sub.add_parser("trusted-paths", help="unforgeable check from the GitHub API file list (main's code)")
    tp.add_argument("--files", type=Path, required=True, help="JSON list from pulls/N/files")
    tp.add_argument("--changed-files", type=int, required=True, help="pull.changed_files")
    tp.add_argument("--contents", type=Path, required=True, help="dir with PR-head copies of changed configs+entries")
    tp.add_argument("--author-id", type=int, required=True)
    tp.add_argument("--head-repo", required=True)
    tp.add_argument("--base-repo", required=True)
    a = ap.parse_args(argv)

    try:
        return run(a)
    except RepoError as e:
        print(f"fcarchive: {e}", file=sys.stderr)
        return 2


def run(a) -> int:
    if a.cmd == "scaffold":
        res = scaffold(a.decl, a.author, a.github, a.ai, a.source)
        emit(res)
        return 0 if res["ok"] else 1
    if a.cmd == "generate":
        res = generate(a.check)
        emit(res)
        return 0 if res["ok"] else 1
    if a.cmd == "config":
        t = Target.of_entry(Path(a.entry))
        r, meta = validate(t)
        if not r.ok:
            print(render_json(r.__dict__), file=sys.stderr)
            return 1
        sys.stdout.write(render_json(make_config(t, meta["theorems"])))
        return 0
    if a.cmd == "validate":
        reports = [validate(Target.of_entry(e))[0].__dict__ for e in entry_paths(a.entries)]
        out = {"entries": reports}
        ok = all(r["ok"] for r in reports)
        if a.base:
            repo = {"trusted_paths": check_trusted_paths(a.base, a.allow_trusted),
                    "consistency": check_consistency()}
            out["repo"] = repo
            ok = ok and all(x["ok"] for x in repo.values())
        out["ok"] = ok
        emit(out)
        return 0 if ok else 1
    if a.cmd == "changed":
        emit(changed_entries(a.base))
        return 0
    if a.cmd == "verify":
        results = [verify_result(Target.of_entry(e), a.paranoid) for e in entry_paths(a.entries)]
        ok = all(r["ok"] for r in results)
        emit({"ok": ok, "paranoid": a.paranoid, "results": results}, a.out)
        return 0 if ok else 1
    if a.cmd == "ledger-record":
        head, dirty = archive_commit()
        if dirty and not a.allow_dirty:
            print("fcarchive: refusing to record from a dirty working tree", file=sys.stderr)
            return 2
        data = json.loads(a.results.read_text())
        written = []
        for res in data["results"]:
            if res["archive_commit"] != head:
                print(f"fcarchive: result for {res['entry']} is from {res['archive_commit'][:12]}, "
                      f"not HEAD", file=sys.stderr)
                return 2
            written.append(write_record(res))
        written += removed_entry_records(head, dirty)
        emit({"ok": True, "written": [str(p.relative_to(ROOT)) for p in written]})
        return 0
    if a.cmd == "ledger-mark":
        head, dirty = archive_commit()
        if dirty and not a.allow_dirty:
            print("fcarchive: refusing to record from a dirty working tree", file=sys.stderr)
            return 2
        entry = entry_rel(Path(a.entry)) if Path(a.entry).exists() else a.entry
        prev = latest_record(entry)
        if prev is None:
            print(f"fcarchive: no ledger history for {entry}", file=sys.stderr)
            return 1
        res = {k: prev.get(k) for k in LEDGER_FIELDS}
        res.update(archive_commit=head, archive_dirty=dirty, reasons=[a.note], kernels=[],
                   timestamp=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        p = write_record(res, result=a.status, note=a.note, superseded_by=a.by)
        emit({"ok": True, "written": [str(p.relative_to(ROOT))]})
        return 0
    if a.cmd == "check-pin":
        res = check_pin(rev=a.rev)
        emit(res)
        return 0 if res["ok"] else 1
    if a.cmd == "ci-gate":
        res = ci_gate(a.base, a.author_id, a.head_repo, a.base_repo)
        emit(res, a.out)
        return 0 if res["ok"] else 1
    if a.cmd == "ledger-check":
        res = check_ledger_append_only(a.base)
        emit(res)
        return 0 if res["ok"] else 1
    if a.cmd == "ledger-history":
        res = check_ledger_history()
        emit(res)
        return 0 if res["ok"] else 1
    if a.cmd == "comment-body":
        def load_json(name):
            try:
                return json.loads((a.dir / name).read_text())
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                return None
        sys.stdout.write(comment_body(load_json("gate.json"), load_json("verify.json"),
                                      load_json("selftest.json")) + "\n")
        return 0
    if a.cmd == "bump-pr-body":
        sys.stdout.write(bump_pr_body(json.loads(a.report.read_text())) + "\n")
        return 0
    if a.cmd == "trusted-paths":
        res = trusted_paths_from_api(json.loads(a.files.read_text()), a.changed_files, a.author_id,
                                     a.head_repo, a.base_repo, a.contents)
        emit(res)
        return 0 if res["ok"] else 1
    if a.cmd == "bump-fc":
        res = bump_fc(a.commit, a.paranoid, a.dry_run, a.allow_toolchain_change)
        emit(res, a.out)
        return 0 if res["ok"] else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
