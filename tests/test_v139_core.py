"""v1.39 core tests for the GBW -> Molden converter.

No ORCA installation needed: every subprocess call is replaced by a mock
runner that emulates orca_2mkl writing <basename>.molden.input in cwd.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.batch.gbw_converter import (
    MOLDEN_SUFFIX, convert_batch, convert_one, resolve_converter, scan_gbw,
)


def make_fake_runner(fail_names=()):
    """Return a runner that writes the Molden product like orca_2mkl does."""
    def runner(cmd, cwd, timeout):
        basename = cmd[1]
        args = list(cmd[2:])
        assert args == ["-molden"], args
        if basename in fail_names:
            return {"ok": False, "returncode": 1, "stdout": "", "stderr": "fake failure"}
        product = Path(cwd) / (basename + MOLDEN_SUFFIX)
        product.write_text("MOLDEN\n[Pseudo]\nfake\n", encoding="utf-8")
        return {"ok": True, "returncode": 0, "stdout": "ok", "stderr": ""}
    return runner


class ResolveConverterTests(unittest.TestCase):
    def test_derives_from_orca_path(self):
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "orca.exe"
            exe.write_text("", encoding="utf-8")
            tool = Path(td) / "orca_2mkl.exe"
            tool.write_text("", encoding="utf-8")
            self.assertEqual(resolve_converter(str(exe)), str(tool))

    def test_override_takes_priority(self):
        with tempfile.TemporaryDirectory() as td:
            d1, d2 = Path(td) / "a", Path(td) / "b"
            d1.mkdir(); d2.mkdir()
            (d1 / "orca.exe").write_text("", encoding="utf-8")
            (d1 / "orca_2mkl.exe").write_text("", encoding="utf-8")
            tool2 = d2 / "orca_2mkl.exe"
            tool2.write_text("", encoding="utf-8")
            self.assertEqual(resolve_converter(str(d1 / "orca.exe"), str(tool2)), str(tool2))

    def test_returns_empty_when_missing(self):
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "orca.exe"
            exe.write_text("", encoding="utf-8")
            self.assertEqual(resolve_converter(str(exe)), "")
            self.assertEqual(resolve_converter(""), "")


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.target = self.root / "Multiwfn转换"
        self.target.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _mol(self, name, gbw=True):
        d = self.root / name
        d.mkdir(exist_ok=True)
        if gbw:
            (d / f"{name}.gbw").write_bytes(b"fake gbw")
        return d

    def test_scan_finds_molecules_and_marks_existing(self):
        self._mol("mol_1")
        self._mol("mol_2")
        self._mol("no_gbw", gbw=False)
        out = self.target / "mol_1" / ("mol_1" + MOLDEN_SUFFIX)
        out.parent.mkdir()
        out.write_text("existing", encoding="utf-8")
        r = scan_gbw(self.root, self.target)
        self.assertTrue(r["success"])
        self.assertEqual(r["count"], 2)
        self.assertEqual(r["existing"], 1)
        by_name = {m["name"]: m for m in r["molecules"]}
        self.assertTrue(by_name["mol_1"]["exists"])
        self.assertFalse(by_name["mol_2"]["exists"])
        self.assertEqual(len(r["skipped"]), 1)

    def test_scan_skips_trajectory_gbw(self):
        d = self._mol("mol_3", gbw=False)
        (d / "mol_3_trj.gbw").write_bytes(b"traj")
        r = scan_gbw(self.root, self.target)
        self.assertEqual(r["count"], 0)
        self.assertEqual(len(r["skipped"]), 1)

    def test_scan_missing_root_fails_cleanly(self):
        r = scan_gbw(self.root / "nope", self.target)
        self.assertFalse(r["success"])
        self.assertIn("不存在", r["error"])


class ConvertTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.target = self.root / "out"
        self.target.mkdir()
        self.converter = self.root / "orca_2mkl.exe"
        self.converter.write_text("", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _item(self, name):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        gbw = folder / f"{name}.gbw"
        gbw.write_bytes(b"fake")
        return {
            "name": name, "gbw": str(gbw), "basename": name,
            "output": str(self.target / name / (name + MOLDEN_SUFFIX)),
        }

    def test_convert_one_writes_molden_into_molecule_folder(self):
        item = self._item("mol_1")
        rec = convert_one(item, str(self.converter), runner=make_fake_runner())
        self.assertEqual(rec["status"], "done")
        out = Path(rec["output"])
        self.assertTrue(out.is_file())
        self.assertIn("MOLDEN", out.read_text(encoding="utf-8"))
        self.assertFalse((self.root / "mol_1" / ("mol_1" + MOLDEN_SUFFIX)).exists())

    def test_convert_one_skips_existing(self):
        item = self._item("mol_1")
        out = Path(item["output"])
        out.parent.mkdir()
        out.write_text("old", encoding="utf-8")
        rec = convert_one(item, str(self.converter), runner=make_fake_runner())
        self.assertEqual(rec["status"], "skipped")
        self.assertEqual(out.read_text(encoding="utf-8"), "old")

    def test_convert_one_overwrites_when_asked(self):
        item = self._item("mol_1")
        out = Path(item["output"])
        out.parent.mkdir()
        out.write_text("old", encoding="utf-8")
        rec = convert_one(item, str(self.converter), overwrite=True, runner=make_fake_runner())
        self.assertEqual(rec["status"], "done")
        self.assertIn("MOLDEN", out.read_text(encoding="utf-8"))

    def test_convert_one_failure_keeps_source(self):
        item = self._item("mol_2")
        rec = convert_one(item, str(self.converter), runner=make_fake_runner(fail_names={"mol_2"}))
        self.assertEqual(rec["status"], "failed")
        self.assertIn("fake failure", rec["reason"])
        self.assertTrue(Path(item["gbw"]).is_file())

    def test_convert_one_missing_converter_reports_clearly(self):
        item = self._item("mol_3")
        rec = convert_one(item, str(self.root / "missing.exe"), runner=make_fake_runner())
        self.assertEqual(rec["status"], "failed")
        self.assertIn("orca_2mkl.exe", rec["reason"])

    def test_convert_batch_concurrent_and_ordered(self):
        items = [self._item(f"mol_{i}") for i in range(5)]
        summary = convert_batch(items, str(self.converter), concurrency=3,
                                runner=make_fake_runner(fail_names={"mol_2"}))
        self.assertEqual(summary["total"], 5)
        self.assertEqual(summary["done"], 4)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual([r["name"] for r in summary["results"]],
                         [f"mol_{i}" for i in range(5)])

    def test_convert_batch_empty(self):
        summary = convert_batch([], str(self.converter))
        self.assertEqual(summary["total"], 0)
        self.assertEqual(summary["results"], [])

    def test_convert_batch_missing_converter(self):
        summary = convert_batch([self._item("mol_1")], str(self.root / "nope.exe"))
        self.assertFalse(summary["success"])
        self.assertIn("orca_2mkl", summary["error"])


if __name__ == "__main__":
    unittest.main()
