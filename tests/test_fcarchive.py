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
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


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


class Repo(unittest.TestCase):
    """Each test gets a fresh clone (scripts from the working tree, committed as the base)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fcarchive-test-", dir=REPO / ".scratch"))
        self.root = self.tmp / "repo"
        sh("git", "clone", "-q", "--local", str(REPO), str(self.root), cwd=REPO)
        for rel in ("scripts/fcarchive.py", "scripts/comparator", ".gitignore"):
            shutil.copy2(REPO / rel, self.root / rel)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "test base", "--allow-empty",
           cwd=self.root)
        self.base = sh("git", "rev-parse", "HEAD", cwd=self.root).strip()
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

    def test_ledger_untouchable_in_pr_and_append_only(self):
        self.write("ledger/records/2026-11/r1.json", "{}")
        self.assertTrue(any("ledger records are written only" in v for v in self.trusted()["violations"]))
        # Append-only: a well-formed added record is fine; modifying or deleting one is not.
        res = self._fake_result()
        path = self.fa.write_record(res)
        (self.root / "ledger/records/2026-11/r1.json").unlink()
        self.assertTrue(self.fa.check_ledger_append_only(self.base)["ok"])
        self.commit()
        base2 = sh("git", "rev-parse", "HEAD", cwd=self.root).strip()
        path.write_text(path.read_text().replace('"ok"', '"stale"'))
        r = self.fa.check_ledger_append_only(base2)
        self.assertFalse(r["ok"])
        path.unlink()
        self.assertFalse(self.fa.check_ledger_append_only(base2)["ok"])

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


class Pin(unittest.TestCase):
    """Static parts of the pin check, on copies of lakefile/manifest; one fetch of FC main."""

    @classmethod
    def setUpClass(cls):
        cls.mirror = fa.FCMirror().fetch()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fcarchive-pin-", dir=REPO / ".scratch"))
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


class Scaffold(unittest.TestCase):
    def test_find_declaring_file(self):
        hits = fa.find_fc_files_declaring("CarmichaelTotient.carmichealTotientFor_odd")
        self.assertIn(fa.FC_PROBLEMS / "Wikipedia" / "CarmichaelTotient.lean", hits)


if __name__ == "__main__":
    unittest.main()
