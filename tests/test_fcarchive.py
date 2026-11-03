#!/usr/bin/env python3
"""Unit tests for scripts/fcarchive.py (stdlib unittest; no Lean, one network fetch for the pin).

Usage: python3 -I tests/test_fcarchive.py [-v]

Repository-level checks run against a throwaway clone of this repository whose scripts are the
working-tree versions under test, so git behaviour is real and the real repository is untouched.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
os.environ.pop("FCARCHIVE_ROOT", None)  # each test chooses its own root


def load(root: Path):
    spec = importlib.util.spec_from_file_location(f"fcarchive_{abs(hash(root))}", root / "scripts" / "fcarchive.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look the module up while it executes
    spec.loader.exec_module(mod)
    return mod


fa = load(REPO)


def sh(*args, cwd):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


class Pure(unittest.TestCase):
    def test_module_names(self):
        parts = ["FormalConjectures", "Arxiv", "1609.08688", "sIncreasingrTuples"]
        name = fa.module_name(parts)
        self.assertEqual(name, "FormalConjectures.Arxiv.«1609.08688».sIncreasingrTuples")
        self.assertEqual(fa.split_module(name), parts)
        self.assertEqual(fa.module_name(["FCArchive", "Solutions", "ErdosProblems", "125"]),
                         "FCArchive.Solutions.ErdosProblems.«125»")

    def test_parse_imports(self):
        src = ("/- header /- nested -/ -/\nmodule\n-- c\npublic meta import A.«1.2».b\nimport all B\n"
               "public import\n  FormalConjectures.ErdosProblems.«125»\n/-! doc -/\ndef x := 1\nimport D\n")
        self.assertEqual(fa.parse_imports(src), ["A.«1.2».b", "B", "FormalConjectures.ErdosProblems.«125»"])
        self.assertEqual(fa.parse_imports("theorem t : True := trivial\nimport X\n"), [])

    def test_path_class(self):
        cases = {
            "FCArchive/Solutions/ErdosProblems/125.lean": "untrusted",
            "FCArchive/Solutions/Arxiv/1609.08688/sIncreasingrTuples.lean": "untrusted",
            "FCArchive/Lemmas/Basic.lean": "untrusted",
            "entries/Wikipedia/CarmichaelTotient.toml": "untrusted",
            "comparator/Wikipedia/CarmichaelTotient.json": "generated",
            "ledger/records/2026-11/x.json": "ledger",
            "lakefile.toml": "trusted", "lake-manifest.json": "trusted", "lean-toolchain": "trusted",
            "scripts/fcarchive.py": "trusted", ".github/workflows/pr.yml": "trusted",
            "FCArchive/Solutions/x.olean": "trusted", "FCArchive/Solutions/../../lakefile.lean": "trusted",
            "entries/x.json": "trusted", "FCArchive/Other.lean": "trusted", "tests/negative.py": "trusted",
            "FCArchive/Solutions/.hidden.lean": "trusted",
        }
        for path, cls in cases.items():
            self.assertEqual(fa.path_class(path), cls, path)

    def _report(self, ok=False, reasons=(), log=(), infra=False):
        r = fa.Report(entry="e", ok=ok, reasons=list(reasons))
        r.data["comparator_log_tail"] = list(log)
        if infra:
            r.data["infrastructure"] = True
        return r

    def test_comment_body_is_inert(self):
        evil = {"results": [{"entry": "entries/x](https://evil)@someone.toml", "result": "<script>",
                             "kernels": [{"name": "lean"}, {"name": "@everyone"}],
                             "reasons": ["@felixpernegger ~~~\n# injected"], "comparator_log_tail": ["x"]}]}
        body = fa.comment_body({"ok": "yes", "trusted_paths": {"violations": ["@x see [link](http://y)"]}}, evil)
        self.assertIn("(invalid entry name)", body)
        self.assertIn("**invalid**", body)
        self.assertNotIn("@everyone", body)
        self.assertIn("Gate: **FAILED**", body)  # "yes" is not True
        outside = "\n".join(l for l in body.split("~~~text")[0].splitlines())
        self.assertNotIn("@x", outside)
        for chunk in body.split("~~~text")[1:]:  # every untrusted string sits inside a fence
            self.assertIn("\n~~~", chunk)
        self.assertNotIn("~~~\n# injected", body)

    def tp(self, files, author=4242, head="fork/x", contents=None, changed=None):
        d = Path(tempfile.mkdtemp())
        for path, text in (contents or {}).items():
            (d / path).parent.mkdir(parents=True, exist_ok=True)
            (d / path).write_text(text)
        try:
            return fa.trusted_paths_from_api(files, len(files) if changed is None else changed, author, head,
                                             "me/archive", d)
        finally:
            shutil.rmtree(d)

    def test_trusted_paths_from_api(self):
        me, here = 188575194, "me/archive"
        sol = {"filename": "FCArchive/Solutions/Wikipedia/X.lean", "status": "modified"}
        lake = {"filename": "lakefile.toml", "status": "modified"}
        self.assertTrue(self.tp([sol])["ok"])
        self.assertFalse(self.tp([sol, lake])["ok"])                       # fork touches a trusted path
        self.assertTrue(self.tp([sol, lake], author=me, head=here)["ok"])  # maintainer, same repo
        self.assertFalse(self.tp([sol, lake], author=me)["ok"])            # maintainer id, but a fork
        moved = {"filename": "scripts/x.lean", "previous_filename": "FCArchive/Solutions/A.lean",
                 "status": "renamed"}
        self.assertFalse(self.tp([moved])["ok"])
        self.assertFalse(self.tp([sol], changed=3001)["ok"])                # truncated file list
        entry = 'fc_module = "FormalConjectures.Wikipedia.X"\ntheorems = ["X.t"]\n'
        good = fa.render_json({"challenge_module": "FormalConjectures.Wikipedia.X",
                               "solution_module": "FCArchive.Solutions.Wikipedia.X", "theorems_names": []})
        files = [{"filename": "entries/Wikipedia/X.toml", "status": "added"},
                 {"filename": "comparator/Wikipedia/X.json", "status": "added"}]
        t = fa.Target(entry=Path("e"), fc_rel=["Wikipedia", "X"], fc_module="FormalConjectures.Wikipedia.X",
                      fc_source=Path("s"), solution=Path("s"), solution_module="FCArchive.Solutions.Wikipedia.X",
                      config=Path("c"))
        right = fa.render_json(fa.make_config(t, ["X.t"]))
        ok = self.tp(files, contents={"entries/Wikipedia/X.toml": entry, "comparator/Wikipedia/X.json": right})
        self.assertTrue(ok["ok"], ok)
        bad = self.tp(files, contents={"entries/Wikipedia/X.toml": entry, "comparator/Wikipedia/X.json": good})
        self.assertTrue(any("differs from the config" in v for v in bad["violations"]), bad)
        alone = self.tp(files[:1], contents={"entries/Wikipedia/X.toml": entry})
        self.assertTrue(any("without regenerating" in v for v in alone["violations"]), alone)

    def test_classify(self):
        self.assertEqual(fa.classify(self._report(ok=True), False), "ok")
        self.assertEqual(fa.classify(self._report(infra=True, reasons=["x"]), True), "error")
        self.assertEqual(fa.classify(self._report(reasons=["comparator rejected the solution"]), False), "rejected")
        stale = self._report(reasons=["comparator rejected the solution"],
                             log=["uncaught exception: Challenge and solution theorem statement do not match: 'x'"])
        self.assertEqual(fa.classify(stale, True), "stale")
        gone = self._report(reasons=["x: declaration 'x' does not exist in the pinned FC"])
        self.assertEqual(fa.classify(gone, True), "stale")
        broken = self._report(reasons=["comparator rejected the solution"],
                              log=["error: FCArchive/Solutions/X.lean:3:4: unknown identifier 'foo'"])
        self.assertEqual(fa.classify(broken, True), "needs-repair")

    def test_ai_assistance_values(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "e.toml"
            t = SimpleNamespace(entry=p, fc_module="M")
            for ai, ok in [("none", True), ("generated", True), ("unknown", True), ("maybe", False)]:
                p.write_text(f'fc_module = "M"\ntheorems = ["x"]\n\n[[authors]]\nname = "T"\n\n'
                             f'[provenance]\nai_assistance = "{ai}"\n')
                r = fa.Report("e")
                fa.load_entry(t, r)
                self.assertEqual(r.ok, ok, (ai, r.reasons))


class Repo(unittest.TestCase):
    """Each test gets a fresh clone (scripts from the working tree, committed as the base)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fcarchive-test-"))
        self.root = self.tmp / "repo"
        sh("git", "clone", "-q", "--local", str(REPO), str(self.root), cwd=REPO)
        for rel in ("scripts/fcarchive.py", "scripts/comparator", ".gitignore"):
            shutil.copy2(REPO / rel, self.root / rel)
        sh("git", "rm", "-rq", "--ignore-unmatch", "ledger", cwd=self.root)  # ledger lives on its own branch
        sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "test base", "--allow-empty",
           cwd=self.root)
        self.base = sh("git", "rev-parse", "HEAD", cwd=self.root).strip()
        try:
            sh("git", "worktree", "add", "-q", "-b", "ledger", "ledger", "origin/ledger", cwd=self.root)
        except subprocess.CalledProcessError:
            # Shallow single-branch checkouts (CI) have no ledger branch: start one, as the bootstrap did.
            sh("git", "worktree", "add", "-q", "--orphan", "-b", "ledger", "ledger", cwd=self.root)
            (self.root / "ledger" / "README.md").write_text("test ledger\n")
            sh("git", "add", "README.md", cwd=self.root / "ledger")
            sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "root", cwd=self.root / "ledger")
        self.ledger_base = sh("git", "rev-parse", "HEAD", cwd=self.root / "ledger").strip()
        self.fa = load(self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel: str, text: str):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def trusted(self, allow=False):
        return self.fa.check_trusted_paths(self.base, allow)

    def commit(self, msg="c"):
        sh("git", "add", "-A", cwd=self.root)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg, cwd=self.root)

    def new_entry(self, rel="Wikipedia/BealConjecture", thm="Beal.flt_of_beal_conjecture"):
        self.write(f"entries/{rel}.toml",
                   f'fc_module = "FormalConjectures.{rel.replace("/", ".")}"\ntheorems = ["{thm}"]\n\n'
                   '[[authors]]\nname = "T"\n\n[provenance]\nai_assistance = "none"\n')
        self.write(f"FCArchive/Solutions/{rel}.lean", "module\n\npublic import FormalConjecturesUtil\n")

    def test_clean_tree_ok(self):
        r = self.trusted()
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["changed"], [])

    def test_untrusted_edit_ok(self):
        p = self.root / "FCArchive/Solutions/Wikipedia/CarmichaelTotient.lean"
        p.write_text(p.read_text() + "\n-- tweak\n")
        self.assertTrue(self.trusted()["ok"])

    def test_new_entry_requires_generated_config(self):
        self.new_entry()
        r = self.trusted()
        self.assertFalse(r["ok"])
        self.assertTrue(any("generated files out of date" in v for v in r["violations"]), r)
        g = self.fa.generate(check=False)
        self.assertEqual([c["action"] for c in g["changes"]], ["create"])
        r = self.trusted()
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["generated_changed"])

    def test_generate_idempotent_and_prunes(self):
        self.write("comparator/Stale/Orphan.json", "{}\n")
        g1 = self.fa.generate(check=False)
        self.assertIn({"action": "delete", "path": "comparator/Stale/Orphan.json"}, g1["changes"])
        self.assertFalse((self.root / "comparator/Stale").exists())
        self.assertEqual(self.fa.generate(check=False)["changes"], [])
        self.assertTrue(self.fa.generate(check=True)["ok"])

    def test_hand_edited_config_rejected(self):
        p = self.root / "comparator/Wikipedia/CarmichaelTotient.json"
        cfg = json.loads(p.read_text())
        cfg["permitted_axioms"].append("sorryAx")
        p.write_text(json.dumps(cfg, indent=2) + "\n")
        r = self.trusted()
        self.assertFalse(r["ok"])
        self.assertTrue(any("comparator/Wikipedia/CarmichaelTotient.json" in v for v in r["violations"]))

    def test_trusted_change_rejected_unless_maintainer(self):
        p = self.root / "lakefile.toml"
        p.write_text(p.read_text() + "\n# change\n")
        r = self.trusted()
        self.assertFalse(r["ok"])
        self.assertIn("lakefile.toml: trusted path changed", r["violations"])
        r = self.trusted(allow=True)
        self.assertTrue(r["ok"], r)
        self.assertIn("lakefile.toml: trusted path changed", r["maintainer_notes"])

    def test_new_top_level_file_is_trusted(self):
        self.write("lakefile.lean", "-- sneaky second lakefile\n")
        self.write("FCArchive/Solutions/Wikipedia/notes.txt", "x\n")
        v = self.trusted()["violations"]
        self.assertIn("lakefile.lean: trusted path changed", v)
        self.assertIn("FCArchive/Solutions/Wikipedia/notes.txt: trusted path changed", v)

    def test_symlink_in_untrusted_path_rejected(self):
        os.symlink("../../../lakefile.toml", self.root / "FCArchive/Solutions/Wikipedia/Link.lean")
        r = self.trusted()
        self.assertTrue(any("Link.lean: must be a regular file" in v for v in r["violations"]), r)
        self.commit()  # committed symlink (mode 120000)
        r = self.trusted()
        self.assertTrue(any("Link.lean: must be a regular file" in v for v in r["violations"]), r)

    def test_deleting_entry_is_maintainer_action(self):
        (self.root / "entries/Wikipedia/CarmichaelTotient.toml").unlink()
        r = self.trusted()
        self.assertTrue(any("deleting entries or solutions" in v for v in r["violations"]), r)

    def test_ledger_untouchable_in_pr(self):
        # ledger/ is gitignored on main; a PR would have to force-add it.
        sh("git", "worktree", "remove", "--force", "ledger", cwd=self.root)
        self.write("ledger/records/2026-11/r1.json", "{}")
        sh("git", "add", "-f", "ledger/records/2026-11/r1.json", cwd=self.root)
        self.assertTrue(any("ledger records are written only" in v for v in self.trusted()["violations"]))

    def test_ledger_branch_append_only(self):
        lg = self.root / "ledger"
        ok = lambda base: self.fa.check_ledger_append_only(base)["ok"]
        path = self.fa.write_record(self._fake_result())
        self.assertTrue(ok(self.ledger_base))
        (lg / "notes.txt").write_text("x")
        self.assertFalse(ok(self.ledger_base))  # only records/<YYYY-MM>/<id>.json may appear
        (lg / "notes.txt").unlink()
        sh("git", "add", "-A", cwd=lg)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "r", cwd=lg)
        base2 = sh("git", "rev-parse", "HEAD", cwd=lg).strip()
        path.write_text(path.read_text().replace('"ok"', '"stale"'))
        self.assertFalse(ok(base2))  # modified
        sh("git", "checkout", "--", ".", cwd=lg)
        path.unlink()
        self.assertFalse(ok(base2))  # deleted
        sh("git", "checkout", "--", ".", cwd=lg)
        bad = path.with_name("20991231T000000Z-x-0000000.json")
        bad.write_text(json.dumps({"id": "something-else", **{k: None for k in self.fa.LEDGER_FIELDS - {"id"}}}))
        self.assertFalse(ok(base2))  # file name must equal id

    def test_ledger_history(self):
        lg = self.root / "ledger"
        hist = lambda: self.fa.check_ledger_history()
        commit = lambda msg: (sh("git", "add", "-A", cwd=lg),
                              sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg, cwd=lg))
        self.assertTrue(hist()["ok"], hist())
        path = self.fa.write_record(self._fake_result())
        commit("append")
        self.assertTrue(hist()["ok"], hist())
        good = sh("git", "rev-parse", "HEAD", cwd=lg).strip()
        path.write_text(path.read_text().replace('"ok"', '"stale"'))
        commit("rewrite a record")
        self.assertTrue(any("may only be added" in v for v in hist()["violations"]), hist())
        sh("git", "reset", "-q", "--hard", good, cwd=lg)
        (lg / "notes.txt").write_text("x")
        commit("stray file")
        self.assertTrue(any("unexpected file" in v for v in hist()["violations"]), hist())
        sh("git", "reset", "-q", "--hard", good, cwd=lg)
        sh("git", "switch", "-q", "-c", "side", cwd=lg)
        self.fa.write_record(self._fake_result(ts="2026-11-03T00:00:00Z"))
        commit("side")
        sh("git", "switch", "-q", "ledger", cwd=lg)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "merge", "-q", "--no-ff", "-m", "m", "side", cwd=lg)
        self.assertTrue(any("merge commits" in v for v in hist()["violations"]), hist())

    def _fake_result(self, entry="entries/Wikipedia/CarmichaelTotient.toml", ts="2026-11-02T12:00:00Z"):
        return {"entry": entry, "fc_module": "FormalConjectures.Wikipedia.CarmichaelTotient",
                "declarations": ["CarmichaelTotient.carmichealTotientFor_odd"], "result": "ok", "ok": True,
                "reasons": [], "fc_commit": "7" * 40, "archive_commit": self.base, "archive_dirty": False,
                "lean_toolchain": "leanprover/lean4:v4.33.1", "kernels": [{"name": "lean"}], "backend": {},
                "timestamp": ts, "statement_fingerprint": {"method": "placeholder", "value": None}}

    def test_ledger_records_chain_and_never_overwrite(self):
        before = self.fa.latest_record("entries/Wikipedia/CarmichaelTotient.toml")
        p1 = self.fa.write_record(self._fake_result())
        p2 = self.fa.write_record(self._fake_result())  # same second and commit: new id, not overwrite
        self.assertNotEqual(p1, p2)
        r1, r2 = json.loads(p1.read_text()), json.loads(p2.read_text())
        self.assertEqual(r1["supersedes"], before["id"] if before else None)
        self.assertEqual(r2["supersedes"], r1["id"])
        self.assertEqual(p2.stem, r2["id"])
        self.assertEqual(set(r2) - {"note", "superseded_by"}, self.fa.LEDGER_FIELDS)

    def test_removed_entry_becomes_superseded(self):
        self.fa.write_record(self._fake_result())
        (self.root / "entries/Wikipedia/CarmichaelTotient.toml").unlink()
        written = self.fa.removed_entry_records(self.base, True)
        self.assertEqual(len(written), 1)
        rec = json.loads(written[0].read_text())
        self.assertEqual(rec["result"], "superseded")
        self.assertEqual(self.fa.removed_entry_records(self.base, True), [])  # only once

    def test_affected_script(self):
        def affected():
            out = self.tmp / "gh_output"
            out.write_text("")
            env = {**os.environ, "BASE_SHA": self.base, "GITHUB_OUTPUT": str(out)}
            p = subprocess.run([str(REPO / "scripts/ci/affected.sh"), str(self.root)], env=env,
                               capture_output=True, text=True, check=True)
            return p.stdout, out.read_text()
        self.write("docs/x.md", "docs only\n")
        self.assertEqual(affected(), ("affected entries: 0\n", "none=true\n"))
        p = self.root / "FCArchive/Solutions/Wikipedia/CarmichaelTotient.lean"
        p.write_text(p.read_text() + "\n")
        self.assertEqual(affected(), ("affected entries: 1\n", "none=false\n"))

    def test_changed_entries(self):
        p = self.root / "FCArchive/Solutions/Wikipedia/CarmichaelTotient.lean"
        p.write_text(p.read_text() + "\n")
        self.assertEqual(self.fa.changed_entries(self.base)["entries"], ["entries/Wikipedia/CarmichaelTotient.toml"])
        sh("git", "checkout", "--", ".", cwd=self.root)
        # A lemma change affects exactly the entries whose solution imports it (transitively).
        self.write("FCArchive/Lemmas/Helper.lean", "module\n")
        self.write("FCArchive/Lemmas/Basic.lean", "module\n\npublic import FCArchive.Lemmas.Helper\n")
        text = p.read_text().replace("public import FormalConjecturesUtil",
                                     "public import FormalConjecturesUtil\npublic import FCArchive.Lemmas.Basic")
        p.write_text(text)
        self.commit()
        base2 = sh("git", "rev-parse", "HEAD", cwd=self.root).strip()
        self.write("FCArchive/Lemmas/Helper.lean", "module\n-- changed\n")
        self.assertEqual(self.fa.changed_entries(base2)["entries"], ["entries/Wikipedia/CarmichaelTotient.toml"])
        sh("git", "checkout", "--", ".", cwd=self.root)
        (self.root / "lean-toolchain").write_text("leanprover/lean4:v4.99.0\n")
        self.assertTrue(self.fa.changed_entries(base2)["all"])

    def test_consistency(self):
        self.write("FCArchive/Solutions/Wikipedia/Orphan.lean", "module\n")
        r = self.fa.check_consistency()
        self.assertIn("solution without entry: Wikipedia/Orphan", r["problems"])

    def gate(self, author_id, head_repo="me/archive", base_repo="me/archive"):
        return self.fa.ci_gate(self.base, author_id, head_repo, base_repo)

    def test_gate_maintainer_list_from_base(self):
        me = 188575194
        p = self.root / "lakefile.toml"
        p.write_text(p.read_text() + "\n# maintainer change\n")
        self.assertTrue(self.gate(me)["ok"])
        self.assertFalse(self.gate(me, head_repo="fork/archive")["ok"])  # same id, but from a fork
        self.assertFalse(self.gate(12345)["ok"])
        # A PR cannot add itself to the allowlist: the list is read from the base revision.
        m = json.loads((self.root / ".github/maintainers.json").read_text())
        m["maintainers"].append({"login": "evil", "id": 12345, "scope": "all"})
        (self.root / ".github/maintainers.json").write_text(json.dumps(m))
        self.assertFalse(self.gate(12345)["ok"])

    def test_gate_pin_scope(self):
        m = json.loads((self.root / ".github/maintainers.json").read_text())
        m["maintainers"].append({"login": "bump-bot[bot]", "id": 999, "scope": "pin"})
        (self.root / ".github/maintainers.json").write_text(json.dumps(m))
        self.commit("add bot")
        self.base = sh("git", "rev-parse", "HEAD", cwd=self.root).strip()
        p = self.root / "lean-toolchain"
        p.write_text(p.read_text())
        (self.root / "lake-manifest.json").write_text((self.root / "lake-manifest.json").read_text() + "\n")
        self.assertTrue(self.gate(999)["ok"])
        (self.root / "scripts/comparator").write_text("#!/bin/sh\nexit 0\n")
        r = self.gate(999)
        self.assertFalse(r["ok"])
        self.assertIn("scripts/comparator: trusted path changed", r["trusted_paths"]["violations"])

    def test_gate_schema_of_changed_entries(self):
        self.new_entry()
        self.fa.generate(check=False)
        self.assertTrue(self.gate(1)["ok"])
        self.write("entries/Wikipedia/BealConjecture.toml", 'fc_module = "x"\ntheorems = []\n')
        self.fa.generate(check=False)
        self.assertFalse(self.gate(1)["ok"])

    def test_previously_ok_skips_error_records(self):
        e = "entries/Wikipedia/CarmichaelTotient.toml"
        for r in ("ok", "error", "error"):
            res = self._fake_result()
            res["result"] = r
            self.fa.write_record(res)
        self.assertTrue(self.fa.previously_ok(e))  # errors say nothing about the proof
        res = self._fake_result()
        res["result"] = "rejected"
        self.fa.write_record(res)
        self.assertFalse(self.fa.previously_ok(e))


class Pin(unittest.TestCase):
    """Static parts of the pin check, on copies of lakefile/manifest; one fetch of FC main."""

    @classmethod
    def setUpClass(cls):
        cls.mirror = fa.FCMirror().fetch()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fcarchive-pin-"))
        for name in ("lakefile.toml", "lake-manifest.json", "lean-toolchain"):
            shutil.copy2(REPO / name, self.tmp / name)
        self.saved = (fa.LAKEFILE, fa.MANIFEST, fa.TOOLCHAIN, fa.FC_PKG)
        fa.LAKEFILE, fa.MANIFEST, fa.TOOLCHAIN = (self.tmp / n for n in
                                                  ("lakefile.toml", "lake-manifest.json", "lean-toolchain"))
        fa.FC_PKG = self.tmp / "no-checkout"

    def tearDown(self):
        fa.LAKEFILE, fa.MANIFEST, fa.TOOLCHAIN, fa.FC_PKG = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def edit(self, name, old, new):
        p = self.tmp / name
        text = p.read_text()
        self.assertIn(old, text)
        p.write_text(text.replace(old, new))

    def test_current_pin_ok(self):
        r = fa.check_pin(self.mirror)
        self.assertTrue(r["ok"], r)

    def test_fork_url_rejected(self):
        fork = "https://github.com/someone/formal-conjectures.git"
        self.edit("lakefile.toml", fa.FC_URL, fork)
        self.edit("lake-manifest.json", fa.FC_URL, fork)
        r = fa.check_pin(self.mirror)
        self.assertFalse(r["ok"])
        self.assertTrue(any("git URL" in p for p in r["problems"]), r)

    def test_unreachable_rev_rejected(self):
        rev = fa.pinned_rev()
        bogus = "0" * 40
        self.edit("lakefile.toml", rev, bogus)
        self.edit("lake-manifest.json", rev, bogus)
        r = fa.check_pin(self.mirror)
        self.assertTrue(any("not reachable from main" in p for p in r["problems"]), r)

    def test_manifest_drift_rejected(self):
        m = json.loads((self.tmp / "lake-manifest.json").read_text())
        for p in m["packages"]:
            if p["name"] == "mathlib":
                p["rev"] = "f" * 40
        (self.tmp / "lake-manifest.json").write_text(json.dumps(m))
        r = fa.check_pin(self.mirror)
        self.assertTrue(any("mathlib differs" in p for p in r["problems"]), r)

    def test_extra_require_rejected(self):
        (self.tmp / "lakefile.toml").write_text((self.tmp / "lakefile.toml").read_text() +
                                                '\n[[require]]\nname = "mathlib"\ngit = "https://x/y"\n')
        r = fa.check_pin(self.mirror)
        self.assertFalse(r["ok"])

    def test_toolchain_mismatch_rejected(self):
        (self.tmp / "lean-toolchain").write_text("leanprover/lean4:v4.35.0\n")
        r = fa.check_pin(self.mirror)
        self.assertTrue(any("lean-toolchain" in p for p in r["problems"]), r)

    def test_packages_inside_dot_lake_rejected(self):
        self.edit("lakefile.toml", 'packagesDir = ".deps"', 'packagesDir = ".lake/packages"')
        self.edit("lake-manifest.json", '"packagesDir": ".deps"', '"packagesDir": ".lake/packages"')
        r = fa.check_pin(self.mirror)
        self.assertTrue(any("packagesDir" in p for p in r["problems"]), r)


class Harvest(unittest.TestCase):
    """scripts/harvest.py: the pure parts (scan helpers, locating the linked theorem, the port)."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("harvest", REPO / "scripts" / "harvest.py")
        cls.h = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.h)

    LINKED = """/- Copyright -/
import FormalConjectures.Util.ProblemImports

/-!
# Problem
-/

namespace P1
-- theorem commented_out : True := trivial
/-- doc -/
@[category research solved]
theorem target_theorem_0 : 1 = 1 := by
  rfl

section S
theorem helper : True := trivial
end S
end P1
"""

    def test_namespaces_and_locate(self):
        code = self.h._blank(self.LINKED)
        self.assertEqual(self.h.qualify(code, code.index("theorem helper"), "helper"), "P1.helper")
        self.assertEqual(self.h.qualify(code, 0, "_root_.X.y"), "X.y")
        link = "https://github.com/a/b/blob/0123/F.lean#L11"
        self.assertEqual(self.h.locate(self.LINKED, link, "P1.p1"), "P1.target_theorem_0")
        self.assertEqual(self.h.locate(self.LINKED, "https://github.com/a/b/blob/0123/F.lean", "P1.helper"),
                         "P1.helper")
        self.assertIsNone(self.h.locate(self.LINKED, "https://github.com/a/b/blob/0123/F.lean", "P1.nothing"))

    def test_port_source(self):
        fc = "/- c -/\nmodule\n\npublic import FormalConjecturesUtil\npublic import FormalConjectures.X\n"
        out = self.h.port_source(self.LINKED, fc, {"P1.p1": "P1.target_theorem_0"})
        self.assertTrue(out.startswith("module\n\npublic import FormalConjecturesUtil\n"
                                       "public import FormalConjectures.X\n"))
        self.assertNotIn("ProblemImports", out)
        self.assertLess(out.index("# Problem"), out.index("@[expose] public section"))
        self.assertLess(out.index("@[expose] public section"), out.index("namespace P1"))
        self.assertTrue(out.rstrip().endswith("alias _root_.P1.p1 := _root_.P1.target_theorem_0"))

    def test_classify_log(self):
        start = "Building FormalConjectures.X\n"
        self.assertEqual(self.h.classify_log(0, start)[0], "exact")
        self.assertEqual(self.h.classify_log(1, start + "uncaught exception: theorem statement do not match\n")[0],
                         "equivalent-only")
        self.assertEqual(self.h.classify_log(1, start + "Const does not match between challenge and target\n")[0],
                         "equivalent-only")
        self.assertEqual(self.h.classify_log(1, start + "uncaught exception: Illegal axiom detected: 'sorryAx'\n"),
                         ("broken", "uncaught exception: Illegal axiom detected: 'sorryAx'"))
        self.assertEqual(self.h.classify_log(1, start + "error: F.lean:1:2: unknown identifier\n")[0], "broken")
        self.assertEqual(self.h.classify_log(2, "comparator: cannot run: x\n")[0], "error")

    def test_missing_imports(self):
        linked = ("module\npublic import Mathlib.Gone\nimport FormalConjectures.Util.ProblemImports\n"
                  "import FormalConjectures.ErdosProblems.«1»\nimport Fork.Helper\n-- import Fork.Commented\n")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".deps" / "fc" / "FormalConjectures" / "ErdosProblems").mkdir(parents=True)
            (Path(d) / ".deps" / "fc" / "FormalConjectures" / "ErdosProblems" / "1.lean").write_text("")
            with mock.patch.object(self.h, "ROOT", Path(d)):
                self.assertEqual(self.h.missing_imports(linked), ["Fork.Helper"])


class Scaffold(unittest.TestCase):
    @unittest.skipUnless(fa.FC_PROBLEMS.exists(), "needs the FC package (lake build)")
    def test_find_declaring_file(self):
        hits = fa.find_fc_files_declaring("CarmichaelTotient.carmichealTotientFor_odd")
        self.assertIn(fa.FC_PROBLEMS / "Wikipedia" / "CarmichaelTotient.lean", hits)

    def test_find_declaring_file_needs_namespace(self):
        with tempfile.TemporaryDirectory() as d:
            probs = Path(d)
            (probs / "A.lean").write_text("namespace OeisA1\ntheorem conjecture : True := trivial\nend OeisA1\n")
            (probs / "B.lean").write_text("namespace OeisA2\ntheorem conjecture : True := trivial\nend OeisA2\n")
            (probs / "C.lean").write_text("theorem OeisA1.conjecture : True := trivial\n")
            (probs / "D.lean").write_text("namespace X.OeisA1\n\ntheorem conjecture : True := trivial\n")
            with mock.patch.object(fa, "FC_PROBLEMS", probs):
                hits = fa.find_fc_files_declaring("OeisA1.conjecture")
            self.assertEqual([p.name for p in hits], ["A.lean", "C.lean", "D.lean"])


class Wrapper(unittest.TestCase):
    """scripts/comparator: only a comparator that demonstrably started can reject."""

    def setUp(self):
        from importlib.machinery import SourceFileLoader
        self.w = SourceFileLoader("comparator_wrapper", str(REPO / "scripts" / "comparator")).load_module()
        self.w.preflight = lambda env: None
        self.w.tool = lambda name: f"/abs/{name}"
        self.w.lake_bin = lambda: "/abs/lake"  # the gate job has no Lean installed
        self.w.sandbox_env = lambda: {}
        self.cfg = REPO / "comparator" / "Wikipedia" / "CarmichaelTotient.json"
        # A stand-in workspace: the wrapper deletes ROOT/.lake, so never let it see the real one.
        self.root = Path(tempfile.mkdtemp(prefix="fcarchive-wrapper-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.layout(".deps")
        self.w.ROOT = self.root

    def layout(self, pkgs, manifest=None):
        (self.root / "lakefile.toml").write_text(f'name = "x"\npackagesDir = "{pkgs}"\n')
        (self.root / "lake-manifest.json").write_text(json.dumps({"packagesDir": manifest or pkgs}))
        (self.root / pkgs).mkdir(parents=True, exist_ok=True)
        (self.root / ".lake").mkdir(exist_ok=True)
        (self.root / ".lake" / "left-by-an-earlier-run").write_text("x")

    def run_with(self, rc, out):
        self.w.systemd_run = lambda cmd, env, **kw: subprocess.CompletedProcess(cmd, rc, out, None)
        return self.w.run_standalone(self.cfg, False, 60)

    def test_exit_codes(self):
        start = "Building FormalConjectures.Wikipedia.CarmichaelTotient\n"
        self.assertEqual(self.run_with(0, start + "Your solution is okay!\n"), 0)
        self.assertEqual(self.run_with(1, start + "uncaught exception: Illegal axiom detected: 'x'\n"), 1)
        self.assertEqual(self.run_with(1, "Failed to find executable lake: No such file or directory\n"), 2)

    def test_dot_lake_wiped_before_and_after(self):
        seen = []
        def fake(cmd, env, **kw):
            seen.append(sorted(p.name for p in (self.root / ".lake").glob("*")))
            (self.root / ".lake").mkdir(exist_ok=True)
            (self.root / ".lake" / "written-by-the-solution").write_text("x")
            return subprocess.CompletedProcess(cmd, 0, "", None)
        self.w.systemd_run = fake
        self.w.run_standalone(self.cfg, False, 60)
        self.assertEqual(seen, [[]])
        self.assertFalse((self.root / ".lake").exists())
        self.assertTrue((self.root / ".deps").is_dir())

    def test_packages_must_be_outside_dot_lake(self):
        self.w.systemd_run = lambda cmd, env, **kw: self.fail("must not run")
        for pkgs, manifest in ((".lake/packages", None), (".deps", ".lake/packages")):
            with self.subTest(pkgs=pkgs, manifest=manifest):
                self.layout(pkgs, manifest)
                with self.assertRaises(self.w.CannotRun):
                    self.w.run_standalone(self.cfg, False, 60)
                self.assertTrue((self.root / ".lake" / "left-by-an-earlier-run").exists())

    def test_commands_are_absolute(self):
        seen = []
        def fake(cmd, env, **kw):
            seen.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", None)
        self.w.systemd_run = fake
        self.w.run_standalone(self.cfg, False, 60)
        self.assertTrue(all(os.path.isabs(c[0]) for c in seen), seen)


class Workflows(unittest.TestCase):
    """Security policy for .github/workflows (actionlint is not available offline; this is not a YAML
    validator, only the rules that matter here)."""
    WF = sorted((REPO / ".github" / "workflows").glob("*.yml"))

    def lines(self, p):
        return p.read_text().splitlines()

    def test_actions_pinned_by_sha(self):
        for p in self.WF:
            for line in self.lines(p):
                if "uses:" in line:
                    self.assertRegex(line, r"uses: [\w.-]+/[\w./-]+@[0-9a-f]{40} # v\d", f"{p.name}: {line}")

    def test_no_expressions_in_run(self):
        for p in self.WF:
            for line in self.lines(p):
                if line.strip().startswith("run:"):
                    self.assertNotIn("${{", line, f"{p.name}: pass event data via env, not inline: {line}")
                    self.assertFalse(line.strip().endswith("|"), f"{p.name}: keep logic in scripts/ci")

    def test_triggers_and_permissions(self):
        for p in self.WF:
            text = p.read_text()
            if p.name != "trusted-paths.yml":
                self.assertNotIn("pull_request_target", text, p.name)
            self.assertRegex(text, r"(?m)^permissions:", f"{p.name}: top-level permissions required")
            self.assertNotIn("allow-unsafe-pr-checkout", text, p.name)
            self.assertNotIn("write-all", text, p.name)

    def test_checkouts_do_not_persist_credentials(self):
        for p in self.WF:
            ls = self.lines(p)
            for i, line in enumerate(ls):
                if "actions/checkout@" in line:
                    block = "\n".join(ls[i:i + 8])
                    self.assertIn("persist-credentials: false", block, f"{p.name}: checkout at line {i + 1}")

    def test_pr_workflows_never_save_caches(self):
        for name in ("pr.yml", "pr-results.yml"):
            text = (REPO / ".github" / "workflows" / name).read_text()
            self.assertNotIn("actions/cache/save", text)
            self.assertNotRegex(text, r"actions/cache@", "use cache/restore only")

    def test_pr_permissions_read_only(self):
        text = (REPO / ".github" / "workflows" / "pr.yml").read_text()
        self.assertRegex(text, r"(?ms)^permissions:\n  contents: read\n\n")

    def test_pull_request_target_never_touches_pr_code(self):
        text = (REPO / ".github" / "workflows" / "trusted-paths.yml").read_text()
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
        self.assertIn("pull_request_target", code)
        self.assertNotRegex(code, r"(?m)^\s+ref:", "checkout must use the default branch")
        self.assertNotRegex(code, r"(?m)^\s+repository:", "no checkout of other repositories")
        self.assertNotIn("actions/cache", code)
        self.assertNotIn("upload-artifact", code)
        for word in ("setup.sh", "pr.sh", "lake ", "judge"):
            self.assertNotIn(word, code)
        self.assertEqual(code.count("actions/checkout@"), 1)
        runs = [l.strip() for l in code.splitlines() if l.strip().startswith("run:")]
        self.assertEqual(runs, ["run: code/scripts/ci/trusted-paths.sh out"])

    def test_scripts_referenced_exist(self):
        import re as _re
        for p in self.WF:
            for m in _re.finditer(r"run: (?:base|tree|code)/(scripts/ci/[\w.-]+)", p.read_text()):
                self.assertTrue(os.access(REPO / m.group(1), os.X_OK), f"{p.name}: {m.group(1)}")

    def test_verify_skips_setup_only_without_affected_entries(self):
        """Every step between 'Find affected entries' and the verify step is skipped exactly when
        affected.sh reported none; the verify step itself always runs (and fails without Lean if
        pr.sh disagrees)."""
        import re as _re
        job = (REPO / ".github/workflows/pr.yml").read_text().split("\n  verify:\n", 1)[1]
        steps = _re.split(r"(?m)^      - name: ", job)[1:]
        names = [s.splitlines()[0] for s in steps]
        i, j = names.index("Find affected entries"), names.index("Verify changed entries (comparator, paranoid)")
        for s in steps[i + 1:j]:
            self.assertIn("if: steps.affected.outputs.none != 'true'\n", s, s.splitlines()[0])
        for s in steps[:i] + steps[j:j + 1]:
            self.assertNotIn("steps.affected", s, s.splitlines()[0])
        self.assertIn("run: base/scripts/ci/affected.sh tree", steps[i])


if __name__ == "__main__":
    unittest.main()
