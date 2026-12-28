"""v1.41: Molden -> FCH core tests, including a real Multiwfn conversion."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.batch import (
    fch_path_for, scan_molden, fch_convert_one, fch_convert_batch, resolve_multiwfn,
)

MOLDEN_SOURCE = (
    ROOT.parent / "Multiwfn_3.8_dev_bin_Win64" / "examples"
    / "CDA" / "COBH3_ORCA" / "BH3.molden"
)


def fake_runner(cmd, stdin_bytes, cwd, timeout):
    """Write the .fch requested on the last stdin line, like Multiwfn does."""
    lines = stdin_bytes.decode("gbk").splitlines()
    assert tuple(lines[:3]) == ("100", "2", "7"), lines
    output = Path(lines[3])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("FAKE FCH\n", encoding="utf-8")
    return {"ok": True, "returncode": 24, "stdout": "forrtl: severe (59)", "stderr": ""}


class PathTests(unittest.TestCase):
    def test_fch_name_for_both_molden_variants(self):
        self.assertEqual(fch_path_for("mol.molden.input").name, "mol.fch")
        self.assertEqual(fch_path_for("mol.molden").name, "mol.fch")

    def test_scan_is_recursive_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "mol_a").mkdir()
            (root / "mol_a" / "mol_a.molden.input").write_text("M")
            (root / "mol_a" / "mol_a.molden").write_text("M")
            (root / "mol_b").mkdir()
            (root / "mol_b" / "mol_b.molden.input").write_text("M")
            scan = scan_molden(root, "")
            self.assertEqual(scan["count"], 2)
            self.assertEqual(scan["existing"], 0)
            self.assertTrue(
                all(m["path"].endswith(".molden.input") for m in scan["molecules"])
            )

    def test_scan_marks_existing_fch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "m.molden.input").write_text("M")
            (root / "m.fch").write_text("F")
            scan = scan_molden(root)
            self.assertEqual(scan["existing"], 1)
            self.assertTrue(scan["molecules"][0]["exists"])

    def test_scan_without_root_fails_cleanly(self):
        self.assertFalse(scan_molden("", "")["success"])


class ConversionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.molden = self.root / "mol.molden.input"
        self.molden.write_text("M")
        self.item = {
            "name": "mol", "path": str(self.molden),
            "fch": str(self.root / "mol.fch"), "exists": False,
        }
        self.fake_exe = self.root / "Multiwfn.exe"
        self.fake_exe.write_text("fake")

    def tearDown(self):
        self.tmp.cleanup()

    def test_convert_one_uses_gbk_menu_sequence(self):
        record = fch_convert_one(self.item, str(self.fake_exe), runner=fake_runner)
        self.assertEqual(record["status"], "done")
        self.assertEqual(record["size_mb"], 0.0)
        self.assertTrue((self.root / "mol.fch").exists())

    def test_existing_output_is_skipped(self):
        (self.root / "mol.fch").write_text("old")
        record = fch_convert_one(self.item, str(self.fake_exe), runner=fake_runner)
        self.assertEqual(record["status"], "skipped")
        self.assertEqual((self.root / "mol.fch").read_text(), "old")

    def test_overwrite_regenerates(self):
        (self.root / "mol.fch").write_text("old")
        record = fch_convert_one(
            self.item, str(self.fake_exe), overwrite=True, runner=fake_runner
        )
        self.assertEqual(record["status"], "done")
        self.assertIn("FAKE", (self.root / "mol.fch").read_text())

    def test_nonzero_return_code_is_not_failure(self):
        # fake_runner returns 24 (the real EOF error); file existence wins.
        record = fch_convert_one(self.item, str(self.fake_exe), runner=fake_runner)
        self.assertEqual(record["status"], "done")

    def test_runner_failure_is_reported(self):
        def bad(cmd, payload, cwd, timeout):
            return {"ok": False, "error": "timeout"}
        record = fch_convert_one(self.item, str(self.fake_exe), runner=bad)
        self.assertEqual(record["status"], "failed")
        self.assertIn("timeout", record["reason"])

    def test_missing_output_is_failure(self):
        def noop(cmd, payload, cwd, timeout):
            return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}
        record = fch_convert_one(self.item, str(self.fake_exe), runner=noop)
        self.assertEqual(record["status"], "failed")
        self.assertIn("未生成", record["reason"])

    def test_batch_isolates_failures(self):
        bad = {"name": "bad", "path": str(self.root / "missing.molden.input"),
               "fch": str(self.root / "bad.fch"), "exists": False}
        r = fch_convert_batch(
            [self.item, bad], str(self.fake_exe), concurrency=2, runner=fake_runner
        )
        self.assertEqual(r["done"], 1)
        self.assertEqual(r["failed"], 1)
        self.assertEqual(len(r["results"]), 2)

    def test_batch_without_multiwfn_fails_cleanly(self):
        r = fch_convert_batch([self.item], str(self.root / "absent.exe"))
        self.assertFalse(r["success"])


@unittest.skipUnless(resolve_multiwfn(), "Multiwfn not installed on this machine")
class RealMultiwfnTests(unittest.TestCase):
    """Real conversion with the bundled/dev Multiwfn, not a mock."""

    def test_real_molden_to_fch(self):
        if not MOLDEN_SOURCE.is_file():
            self.skipTest("Multiwfn example file not found")
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "中文分子目录"
            folder.mkdir()
            molden = folder / "BH3.molden.input"
            shutil.copyfile(MOLDEN_SOURCE, molden)
            scan = scan_molden(td)
            self.assertEqual(scan["count"], 1)
            r = fch_convert_batch(
                scan["molecules"], resolve_multiwfn(), concurrency=1, timeout=90
            )
            self.assertTrue(r["success"], r)
            self.assertEqual(r["done"], 1, r)
            fch = folder / "BH3.fch"
            self.assertTrue(fch.is_file())
            self.assertGreater(fch.stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
