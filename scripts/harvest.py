#!/usr/bin/env python3
"""harvest: classify every `formal_proof` link in the pinned FC (M5 report). Local maintainer tool.

Usage: scripts/harvest.py scan|reach|port|report|all [--only FC_DECL...] [--fresh]

  scan    list the links in the pinned FC sources                          -> .scratch/harvest/links.json
  reach   reachability of `lean4` / `other_system` links (network, GET)    -> reach.json
  port    `formal_conjectures` links: fetch, port, comparator               -> port.json (resumable)
  report  docs/HARVEST.md and docs/harvest/<fc commit>.json from the three files above

Verdicts for ported links (Lean kernel only, not --paranoid):
  exact            comparator accepts the port against FC's statement at the pin
  equivalent-only  the port builds, but its theorem's type, or a definition it depends on, differs
                   from FC's at the pin (comparator: statement / constant mismatch). Whether the two
                   are equivalent is not checked; FC's attribute only claims it.
  broken           the port does not build on the pinned toolchain, Mathlib and FC, the target is
                   missing, or the proof uses sorry or another non-standard axiom
  unreachable      the link cannot be fetched, or there is no theorem at the linked line
Other kinds are only checked for reachability (decided 2026-11-03).

Fetched files are untrusted data: they are only ever built inside comparator's sandbox, from a
temporary solution module under FCArchive/Solutions/Harvest/ that is deleted after each run.
Nothing here writes to FC or any other remote; the only network access is read-only HTTP GET.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fcarchive as fa  # noqa: E402

ROOT = fa.ROOT
STATE = ROOT / ".scratch" / "harvest"
FETCHED = STATE / "fetched"
CONFIGS = STATE / "configs"
PORTED = STATE / "ported"  # copies of every ported module, for inspection
SOLUTIONS = ROOT / "FCArchive" / "Solutions" / "Harvest"
DOCS = ROOT / "docs"
UA = {"User-Agent": "fcarchive-harvest (read-only)"}
TIMEOUT = 1800  # seconds per comparator run

ATTR = re.compile(r'(conditional\s+)?formal_proof\s+using\s+(\w+)\s+at\s+"([^"]*)"', re.S)
DECL = re.compile(r"^[ \t]*(?:(?:private|protected|noncomputable|nonrec|unsafe|partial)\s+)*"
                  r"(theorem|lemma)\s+([^\s:({\[⦃]+)", re.M)
SCOPE = re.compile(r"^[ \t]*(?:@\[expose\]\s+)?(?:public\s+)?(?:noncomputable\s+)?(namespace|section|end)\b"
                   r"[ \t]*([^\s\-]*)", re.M)
BLOB = re.compile(r"https://github\.com/([^/]+)/([^/]+)/blob/([^#?]+?)(?:[?#].*)?$")
ANCHOR = re.compile(r"#L(\d+)")


# ---------------------------------------------------------------------------- Lean source helpers

def _blank(src: str) -> str:
    """Blank out comments, keeping offsets and line numbers."""
    out, i, n, depth = [], 0, len(src), 0
    while i < n:
        if depth == 0 and src.startswith("--", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i)); i = j
        elif src.startswith("/-", i):
            depth += 1; out.append("  "); i += 2
        elif depth and src.startswith("-/", i):
            depth -= 1; out.append("  "); i += 2
        elif depth:
            out.append("\n" if src[i] == "\n" else " "); i += 1
        else:
            out.append(src[i]); i += 1
    return "".join(out)


def namespace_at(code: str, pos: int) -> list[str]:
    """Namespace components open at `pos` (comment-free source)."""
    stack: list[tuple[str, list[str]]] = []
    for m in SCOPE.finditer(code, 0, pos):
        kind, name = m.group(1), m.group(2)
        parts = [p for p in name.split(".") if p] if name else []
        if kind == "end":
            # `end A.B` closes one scope whose name is A.B; a bare `end` closes the innermost.
            if stack:
                stack.pop()
        else:
            stack.append((kind, parts if kind == "namespace" else []))
    return [p for kind, parts in stack for p in parts]


def qualify(code: str, pos: int, name: str) -> str:
    if name.startswith("_root_."):
        return name[len("_root_."):]
    return ".".join(namespace_at(code, pos) + [name])


# ---------------------------------------------------------------------------- scan

def scan() -> list[dict]:
    links = []
    for f in sorted(fa.FC_PROBLEMS.rglob("*.lean")):
        src = f.read_text()
        code = _blank(src)
        rel = f.relative_to(fa.FC_PKG)
        for m in ATTR.finditer(src):
            if code[m.start()] == " ":  # inside a comment
                continue
            d = DECL.search(code, m.end())
            links.append({
                "fc_file": str(rel), "fc_module": fa.fc_module_of_path(f),
                "line": src.count("\n", 0, m.start()) + 1,
                "kind": m.group(2), "conditional": bool(m.group(1)), "link": m.group(3),
                "decl": qualify(code, d.start(), d.group(2)) if d else None,
            })
    return links


# ---------------------------------------------------------------------------- network (read-only GET)

def raw_url(link: str) -> str | None:
    m = BLOB.match(link)
    return f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}" if m else None


def get(url: str, limit: int | None = None) -> tuple[str, bytes | None]:
    headers = dict(UA)
    if limit:
        headers["Range"] = f"bytes=0-{limit - 1}"
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                return "ok", r.read() if limit is None else r.read(limit)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(5 * 2 ** attempt)
                continue
            return f"http {e.code}", None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt < 3:
                time.sleep(3)
                continue
            return f"error {type(e).__name__}: {getattr(e, 'reason', e)}", None
    return "error retries exhausted", None


def fetch(url: str) -> tuple[str, Path | None]:
    FETCHED.mkdir(parents=True, exist_ok=True)
    p = FETCHED / hashlib.sha256(url.encode()).hexdigest()[:20]
    if p.exists():
        return "ok", p
    status, body = get(url)
    if body is None:
        return status, None
    p.write_bytes(body)
    return status, p


def reach(links: list[dict]) -> dict[str, str]:
    urls = sorted({l["link"] for l in links if l["kind"] != "formal_conjectures"})

    def one(u: str) -> tuple[str, str]:
        if not u.startswith(("https://", "http://")):
            return u, "not a URL"
        return u, get(raw_url(u) or u, limit=1024)[0]

    with cf.ThreadPoolExecutor(6) as ex:
        return dict(ex.map(one, urls))


# ---------------------------------------------------------------------------- porting

def fc_header(fc_src: str) -> tuple[str, str]:
    """The pinned FC file's `module` + import block, and the rest of its preamble rule."""
    lines = fc_src.splitlines()
    imports = [l for l in lines if re.match(r"\s*(public\s+)?(meta\s+)?import\s", l)]
    return "module\n\n" + "\n".join(imports) + "\n", "@[expose] public section\n"


def port_source(linked: str, fc_src: str, aliases: dict[str, str]) -> str:
    """The linked file with the pinned FC file's header, plus `alias` for renamed targets."""
    code = _blank(linked)
    lines, code_lines = linked.splitlines(), code.splitlines()
    body_start = 0
    for i, cl in enumerate(code_lines):  # drop `module` and imports (they precede all commands)
        s = cl.strip()
        if not s:
            continue
        if s == "module" or re.match(r"(public\s+)?(meta\s+)?import\s", s):
            body_start = i + 1
            continue
        break
    body = "\n".join(lines[body_start:])
    header, section = fc_header(fc_src)
    if "@[expose] public section" not in code:
        # After the module docstring if there is one, as in FC files.
        m = re.match(r"(\s*/-!.*?-/\n)", body, re.S)
        cut = m.end() if m else 0
        body = body[:cut] + "\n" + section + "\n" + body[cut:]
    tail = "".join(f"\nalias _root_.{new} := _root_.{old}\n" for new, old in sorted(aliases.items()))
    return header + "\n" + body.rstrip() + "\n" + tail


def locate(linked: str, link: str, fc_decl: str) -> str | None:
    """Fully qualified name of the theorem the link points at."""
    code = _blank(linked)
    m = ANCHOR.search(link)
    if m:
        line = int(m.group(1))
        offsets = [0] + [i + 1 for i, c in enumerate(code) if c == "\n"]
        start = offsets[min(max(line - 3, 0), len(offsets) - 1)]
        d = DECL.search(code, start)
        if d and code.count("\n", 0, d.start()) + 1 <= line + 40:
            return qualify(code, d.start(), d.group(2))
    local = fc_decl.split(".")
    for d in DECL.finditer(code):
        q = qualify(code, d.start(), d.group(2))
        if q == fc_decl or q.split(".")[-len(local):] == local:
            return q
    return None


def solution_module(fc_rel: list[str]) -> str:
    return fa.module_name(["FCArchive", "Solutions", "Harvest"] + fc_rel)


def eligibility(module: str, decls: list[str]) -> dict[str, list[str]]:
    b = subprocess.run(["lake", "build", "fc_check", module], cwd=ROOT, capture_output=True, text=True)
    if b.returncode != 0:
        errs = [l for l in (b.stdout + b.stderr).splitlines() if "error" in l.lower()][:5]
        return {d: [f"cannot build {module}: {errs}"] for d in decls}
    p = subprocess.run(["lake", "env", str(fa.FC_CHECK), module, *decls], cwd=ROOT,
                       capture_output=True, text=True)
    if not p.stdout.strip():
        return {d: [f"fc_check could not run: {p.stderr.strip()[:300]}"] for d in decls}
    return {d["name"]: d["reasons"] for d in json.loads(p.stdout)["declarations"]}


def classify_log(rc: int, log: str) -> tuple[str, str]:
    def first(pat):
        m = re.search(pat, log, re.M)
        return m.group(0).strip()[:300] if m else ""
    if rc == 0:
        return "exact", ""
    if rc == 2 or "Building " not in log:
        return "error", first(r"^comparator: .*$") or "\n".join(log.strip().splitlines()[-1:])[:300]
    mismatch = first(r"^.*(theorem statement do not match|Const does not match|Const not found in challenge"
                     r"|constant kind don't match).*$")
    if mismatch:
        return "equivalent-only", mismatch
    axiom = first(r"^.*Illegal axiom detected.*$")
    if axiom:
        return "broken", axiom
    err = first(r"^error: (?!build failed|Lean exited).*$") or first(r"^.*not found in.*$") \
        or first(r"^uncaught exception.*$")
    return "broken", err or "comparator rejected (see log)"


def run_group(key: str, items: list[dict], fc_src: str, linked_path: Path) -> list[dict]:
    linked = linked_path.read_text(errors="replace")
    aliases, results = {}, []
    for it in items:
        found = locate(linked, it["link"], it["decl"])
        if found is None:
            results.append({**it, "verdict": "unreachable", "reason": "no theorem at the linked line"})
        else:
            it["linked_decl"] = found
            if found != it["decl"]:
                aliases[it["decl"]] = found
    targets = [it for it in items if "linked_decl" in it]
    if not targets:
        return results
    if re.search(r"\banswer\s*\(", _blank(linked)):
        note = "linked file uses the deprecated answer( ) syntax, which the pinned FC no longer provides"
    else:
        note = ""
    fc_rel = list(Path(items[0]["fc_file"]).relative_to(fa.FC_ROOT).with_suffix("").parts)
    sol_mod = solution_module(fc_rel)
    sol = SOLUTIONS.joinpath(*fc_rel).with_suffix(".lean")
    text = port_source(linked, fc_src, aliases)
    PORTED.joinpath(*fc_rel).parent.mkdir(parents=True, exist_ok=True)
    PORTED.joinpath(*fc_rel).with_suffix(f".{key}.lean").write_text(text)
    sol.parent.mkdir(parents=True, exist_ok=True)

    def compare(names: list[str]) -> tuple[int, str, float]:
        cfg = CONFIGS / f"{key}-{hashlib.sha256(' '.join(names).encode()).hexdigest()[:8]}.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"challenge_module": items[0]["fc_module"], "solution_module": sol_mod,
                                   "theorem_names": names, "permitted_axioms": fa.PERMITTED_AXIOMS,
                                   "enable_nanoda": False}))
        sol.write_text(text)
        t0 = time.time()
        try:
            p = subprocess.run([str(fa.COMPARATOR), str(cfg), "--timeout", str(TIMEOUT)], cwd=ROOT,
                               capture_output=True, text=True, timeout=TIMEOUT + 300)
            rc, log = p.returncode, p.stdout + p.stderr
        except subprocess.TimeoutExpired:
            rc, log = 2, "comparator: harvest timeout"
        finally:
            sol.unlink(missing_ok=True)
        return rc, log, time.time() - t0

    names = [it["decl"] for it in targets]
    rc, log, secs = compare(names)
    per = {n: (rc, log, secs) for n in names}
    if rc != 0 and len(names) > 1:  # one bad target hides the others: retry them one by one
        per = {n: compare([n]) for n in names}
    for it in targets:
        rc, log, secs = per[it["decl"]]
        verdict, reason = classify_log(rc, log)
        if note and verdict == "broken" and not reason.startswith("Illegal axiom"):
            reason = f"{note}; {reason}"
        results.append({**it, "verdict": verdict, "reason": reason, "seconds": round(secs),
                        "log_tail": log.splitlines()[-25:]})
    return results


def port(links: list[dict], only: list[str] | None, fresh: bool) -> list[dict]:
    out_path = STATE / "port.json"
    done = {} if fresh or not out_path.exists() else \
        {(r["decl"], r["link"]): r for r in json.loads(out_path.read_text()) if r["verdict"] != "error"}
    todo = [l for l in links if l["kind"] == "formal_conjectures" and (not only or l["decl"] in only)]
    results = [done[(l["decl"], l["link"])] for l in todo if (l["decl"], l["link"]) in done]
    todo = [l for l in todo if (l["decl"], l["link"]) not in done]

    def save():
        out_path.write_text(json.dumps(sorted(results, key=lambda r: (r["fc_file"], r["line"])), indent=1,
                                       ensure_ascii=False))

    # Eligibility of the FC targets (trusted: pinned FC only), one fc_check call per module.
    by_module: dict[str, list[dict]] = {}
    for l in todo:
        by_module.setdefault(l["fc_module"], []).append(l)
    for i, (mod, items) in enumerate(sorted(by_module.items()), 1):
        print(f"[eligibility {i}/{len(by_module)}] {mod}", flush=True)
        reasons = eligibility(mod, [l["decl"] for l in items if l["decl"]])
        for l in items:
            l["ineligible"] = reasons.get(l["decl"], ["declaration not found by the scan"])

    groups: dict[tuple[str, str], list[dict]] = {}
    for l in todo:
        url = raw_url(l["link"])
        if url is None:
            results.append({**l, "verdict": "unreachable", "reason": "not a GitHub file link"})
            continue
        status, path = fetch(url)
        if path is None:
            results.append({**l, "verdict": "unreachable", "reason": f"fetch {url}: {status}"})
            continue
        l["fetched"] = str(path.relative_to(ROOT))
        groups.setdefault((l["fc_file"], url), []).append(l)
    save()
    for i, ((fc_file, url), items) in enumerate(sorted(groups.items()), 1):
        key = hashlib.sha256(f"{fc_file} {url}".encode()).hexdigest()[:10]
        print(f"[port {i}/{len(groups)}] {fc_file} <- {url}", flush=True)
        fc_src = (fa.FC_PKG / fc_file).read_text()
        for r in run_group(key, items, fc_src, ROOT / items[0]["fetched"]):
            results.append(r)
            print(f"    {r['verdict']:16} {r['decl']}  {r.get('reason', '')[:120]}", flush=True)
        save()
    shutil.rmtree(SOLUTIONS, ignore_errors=True)
    save()
    return results


# ---------------------------------------------------------------------------- report

def short(link: str) -> str:
    m = BLOB.match(link)
    if m:
        anchor = ANCHOR.search(link)
        rev = m.group(3).split("/", 1)
        return f"{m.group(1)}/{m.group(2)}@{rev[0][:8]}:{rev[1] if len(rev) > 1 else ''}" \
               + (f"#L{anchor.group(1)}" if anchor else "")
    return link


def md_cell(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ").replace("`", "'")


IMPORT = re.compile(r"^(?:public\s+)?(?:meta\s+)?import\s+(?:all\s+)?(\S+)", re.M)
CAUSES = {
    "axiom": "`sorry` or a non-standard axiom",
    "imports": "imports modules that are not in the pinned FC or its dependencies",
    "answer": "uses the deprecated `answer( )` syntax",
    "metadata": "FC attribute syntax or `formal_proof` linter rejects the linked file's annotations",
    "build": "proof does not build on the pinned Lean/Mathlib/FC",
}


def missing_imports(linked: str) -> list[str]:
    """Imports of the linked file that the port loses: modules other than Lean, Mathlib and FC's
    infrastructure (which the pinned FC header replaces) that resolve to nothing in the pinned
    dependencies, i.e. helper files that exist only in the linked repository."""
    pkgs = [p for p in (ROOT / fa.PACKAGES_DIR).iterdir() if p.is_dir()]
    out = []
    for mod in IMPORT.findall(_blank(linked)):
        parts = [c.strip("«»") for c in re.findall(r"«[^»]*»|[^.«]+", mod)]
        if parts[0] in ("Init", "Std", "Lean", "Lake", "Mathlib", "FormalConjecturesUtil",
                        "FormalConjecturesForMathlib") or parts[:2] == ["FormalConjectures", "Util"]:
            continue
        if not any(p.joinpath(*parts).with_suffix(".lean").is_file() for p in pkgs):
            out.append(mod)
    return out


def broken_cause(r: dict) -> str:
    reason = r.get("reason", "")
    if reason.startswith("Illegal axiom"):
        return "axiom"
    if r.get("fetched") and missing_imports((ROOT / r["fetched"]).read_text(errors="replace")):
        return "imports"
    if reason.startswith("linked file uses the deprecated answer"):
        return "answer"
    if "formal_proof` annotation" in reason or "expected 'API', 'research'" in reason:
        return "metadata"
    return "build"


def report(links: list[dict], reached: dict[str, str], ported: list[dict]) -> str:
    rev = fa.pinned_rev()
    kinds = Counter((l["kind"], l["conditional"]) for l in links)
    verdicts = Counter(r["verdict"] for r in ported)
    other = [l for l in links if l["kind"] != "formal_conjectures"]
    reach_counts = Counter("reachable" if reached.get(l["link"]) == "ok" else "unreachable" for l in other)
    lines = [
        "# Harvest report: `formal_proof` links in Formal Conjectures",
        "",
        f"FC commit `{rev}` (the archive's pin). Generated by `scripts/harvest.py all` on "
        f"{time.strftime('%Y-%m-%d')}. Report only: nothing here was sent upstream, and no archive entry "
        f"was created. Full data: [`docs/harvest/{rev[:12]}.json`](harvest/{rev[:12]}.json).",
        "",
        "## Links by kind",
        "",
        "| kind | unconditional | conditional |",
        "|---|---|---|",
    ]
    for k in ("formal_conjectures", "lean4", "other_system"):
        lines.append(f"| `{k}` | {kinds[(k, False)]} | {kinds[(k, True)]} |")
    lines += [
        "",
        f"Total: {len(links)} links on {len({(l['fc_file'], l['decl']) for l in links})} declarations "
        f"in {len({l['fc_file'] for l in links})} files.",
        "",
        "## `formal_conjectures` links: ported and checked with comparator",
        "",
        "Each linked file was fetched at the linked commit, given the pinned FC file's header (`module`, "
        "its imports, `@[expose] public section`), and, if the linked theorem has a different name, "
        "followed by `alias <FC name> := <linked name>`. Comparator then checked it against the FC "
        "module at the pin (Lean kernel; permitted axioms `propext`, `Quot.sound`, `Classical.choice`).",
        "",
        "| verdict | links | meaning |",
        "|---|---|---|",
        f"| exact | {verdicts['exact']} | comparator accepts the port against FC's statement at the pin |",
        f"| equivalent-only | {verdicts['equivalent-only']} | builds, but the statement or a definition it "
        "uses differs from FC's at the pin; equivalence not checked |",
        f"| broken | {verdicts['broken']} | does not build on the pinned versions, target missing, or "
        "`sorry` / non-standard axiom |",
        f"| unreachable | {verdicts['unreachable']} | link not fetchable, or no theorem at the linked line |",
    ]
    if verdicts["error"]:
        lines.append(f"| (error) | {verdicts['error']} | infrastructure failure; no verdict |")
    causes = Counter(broken_cause(r) for r in ported if r["verdict"] == "broken")
    lines += ["", "Why the *broken* ones are broken (first matching cause):", "",
              "| cause | meaning | links |", "|---|---|---|"]
    lines += [f"| `{c}` | {CAUSES[c]} | {causes[c]} |" for c in CAUSES]
    inel = [r for r in ported if r.get("ineligible")]
    lines += [
        "",
        f"{len(inel)} of these FC declarations would not be accepted as archive entries regardless "
        "(column *eligible*), e.g. a `@[question]` still `research open`.",
        "",
        "| FC declaration | file | link | verdict | eligible | reason |",
        "|---|---|---|---|---|---|",
    ]
    for r in sorted(ported, key=lambda r: (["exact", "equivalent-only", "broken", "unreachable", "error"]
                                           .index(r["verdict"]), r["fc_file"], r["line"])):
        elig = "yes" if not r.get("ineligible") else "no: " + md_cell("; ".join(r["ineligible"]))[:120]
        reason = r.get("reason", "")
        if r["verdict"] == "broken":
            cause = broken_cause(r)
            if cause == "imports":
                reason = "missing " + ", ".join(missing_imports((ROOT / r["fetched"]).read_text(errors="replace")))
            elif cause == "answer":
                reason = reason.split("; ", 1)[-1]
            reason = f"[{cause}] {reason}"
        lines.append(f"| `{r['decl']}` | {r['fc_file'].removeprefix('FormalConjectures/')} | "
                     f"[{md_cell(short(r['link']))}]({r['link']}) | **{r['verdict']}** | {elig} | "
                     f"{md_cell(reason)[:200]} |")
    lines += [
        "",
        "## `lean4` and `other_system` links: reachability only",
        "",
        "Not ported (decided 2026-11-03). A link counts as reachable if an HTTP GET of it (raw file for "
        "GitHub blobs) succeeds.",
        "",
        f"Reachable: {reach_counts['reachable']}. Unreachable: {reach_counts['unreachable']}.",
        "",
        "Top hosts:",
        "",
        "| host | links | unreachable |",
        "|---|---|---|",
    ]
    def host(u):
        p = urllib.parse.urlparse(u)
        return "github.com/" + "/".join(p.path.split("/")[1:3]) if p.netloc == "github.com" else (p.netloc or u)
    hosts = Counter(host(l["link"]) for l in other)
    bad_hosts = Counter(host(l["link"]) for l in other if reached.get(l["link"]) != "ok")
    for h, n in hosts.most_common(15):
        lines.append(f"| {md_cell(h)} | {n} | {bad_hosts[h]} |")
    lines += ["", "Unreachable links:", "", "| FC declaration | kind | link | status |", "|---|---|---|---|"]
    for l in sorted(other, key=lambda l: (l["fc_file"], l["line"])):
        if reached.get(l["link"]) != "ok":
            lines.append(f"| `{l['decl']}` | {l['kind']} | {md_cell(l['link'])} | "
                         f"{md_cell(reached.get(l['link'], 'not checked'))} |")
    lines += [
        "",
        "## Method and limits",
        "",
        "- The scan reads FC's sources (regex over `formal_proof using <kind> at \"<link>\"`, the next "
        "`theorem`/`lemma`, namespaces tracked); `fc_check` confirms each ported target exists in the pinned "
        "FC module.",
        "- Porting is mechanical: no proof repair, no fetching of other files the linked file imports. "
        "Linked files that import fork-only modules, or use syntax the pinned FC removed (`answer( )`), "
        "come out *broken* even if the mathematics is fine.",
        "- *equivalent-only* is the comparator's verdict \"not the same statement\"; it does not mean an "
        "equivalence was proved.",
        "- Comparator ran without nanoda (`enable_nanoda: false`), so *exact* rests on the Lean kernel "
        "alone; archive entries are re-checked with the full configuration.",
        "- The *broken* cause is a heuristic over the build log and the linked file's imports.",
        "- Ported code ran only inside comparator's sandbox, with `.lake` deleted around each run.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["scan", "reach", "port", "report", "all"])
    ap.add_argument("--only", nargs="*", help="port only these FC declarations")
    ap.add_argument("--fresh", action="store_true", help="discard earlier port results")
    a = ap.parse_args()
    STATE.mkdir(parents=True, exist_ok=True)
    lp, rp, pp = STATE / "links.json", STATE / "reach.json", STATE / "port.json"
    if a.cmd in ("scan", "all"):
        links = scan()
        lp.write_text(json.dumps(links, indent=1, ensure_ascii=False))
        print(Counter((l["kind"], l["conditional"]) for l in links), len(links))
    links = json.loads(lp.read_text())
    if a.cmd in ("reach", "all"):
        r = reach(links)
        rp.write_text(json.dumps(r, indent=1, ensure_ascii=False))
        print(Counter("ok" if v == "ok" else v.split(":")[0] for v in r.values()))
    if a.cmd in ("port", "all"):
        res = port(links, a.only, a.fresh)
        print(Counter(r["verdict"] for r in res))
    if a.cmd in ("report", "all"):
        reached, ported = json.loads(rp.read_text()), json.loads(pp.read_text())
        rev = fa.pinned_rev()
        (DOCS / "harvest").mkdir(parents=True, exist_ok=True)
        data = {"fc_commit": rev, "links": links, "reachability": reached,
                "ported": [{k: v for k, v in r.items() if k != "log_tail"} for r in ported]}
        (DOCS / "harvest" / f"{rev[:12]}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
        (DOCS / "HARVEST.md").write_text(report(links, reached, ported))
        print(f"wrote docs/HARVEST.md and docs/harvest/{rev[:12]}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
