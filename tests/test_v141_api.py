"""v1.41: FCH API layer, Flask routes and UI contract tests."""

from __future__ import annotations

import inspect
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI

EXAMPLE_MOLDEN = (
    ROOT.parent / "Multiwfn_3.8_dev_bin_Win64" / "examples"
    / "CDA" / "COBH3_ORCA" / "BH3.molden"
)


class FchApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        data = self.root / "data"
        data.mkdir()
        self.api = OrcaAppAPI(str(data))
        self.molden_root = self.root / "Multiwfn转换"
        self.source_root = self.root / "优化基态"
        self.molden_root.mkdir()
        self.source_root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_config_reports_bundled_or_dev_multiwfn(self):
        r = self.api.fch_converter_config()
        self.assertTrue(r["success"])
        self.assertTrue(r["available"])
        self.assertTrue(r["multiwfn"].lower().endswith("multiwfn.exe"))

    def test_scan_uses_saved_roots_when_not_passed(self):
        (self.molden_root / "mol").mkdir()
        (self.molden_root / "mol" / "mol.molden.input").write_text("M")
        self.api.cfg["gbw_target_root"] = str(self.molden_root)
        self.api.cfg["gbw_source_root"] = str(self.source_root)
        r = self.api.fch_scan()
        self.assertEqual(r["count"], 1)

    def test_scan_includes_source_root_molden(self):
        (self.source_root / "manual.molden.input").write_text("M")
        r = self.api.fch_scan(str(self.molden_root), str(self.source_root))
        self.assertEqual(r["count"], 1)
        self.assertEqual(r["molecules"][0]["name"], "manual")

    def test_convert_without_multiwfn_reports_error(self):
        with mock.patch("backend.api.resolve_multiwfn", return_value=""):
            r = self.api.fch_convert(str(self.molden_root), str(self.source_root))
        self.assertFalse(r["success"])
        self.assertIn("Multiwfn", r["error"])

    def test_convert_end_to_end_with_real_molden(self):
        if not EXAMPLE_MOLDEN.is_file():
            self.skipTest("example not present")
        folder = self.molden_root / "BH3"
        folder.mkdir()
        shutil.copyfile(EXAMPLE_MOLDEN, folder / "BH3.molden.input")
        r = self.api.fch_convert(
            str(self.molden_root), str(self.source_root), concurrency=1, timeout=90
        )
        self.assertTrue(r["success"], r)
        self.assertEqual(r["done"], 1, r)
        self.assertTrue((folder / "BH3.fch").is_file())
        self.assertEqual(self.api.fch_last()["done"], 1)

    def test_convert_skips_existing_fch(self):
        folder = self.molden_root / "BH3"
        folder.mkdir()
        shutil.copyfile(EXAMPLE_MOLDEN, folder / "BH3.molden.input")
        (folder / "BH3.fch").write_text("existing")
        r = self.api.fch_convert(
            str(self.molden_root), str(self.source_root), concurrency=1, timeout=90
        )
        self.assertEqual(r["skipped"], 1, r)
        self.assertEqual((folder / "BH3.fch").read_text(), "existing")


class ContractTests(unittest.TestCase):
    def test_four_new_routes_exist(self):
        main = (ROOT / "main.py").read_text(encoding="utf-8")
        for name in ("fch_converter_config", "fch_save_override", "fch_scan",
                     "fch_convert", "fch_last"):
            self.assertIn('@app.route("/api/' + name + '"', main)

    def test_key_order_matches_backend(self):
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        for name in ("fch_scan", "fch_convert"):
            params = [p for p in inspect.signature(getattr(OrcaAppAPI, name)).parameters
                      if p != "self"]
            m = re.search(r"api\('" + name + r"',\s*\{(.*?)\}\)", js, re.S)
            self.assertIsNotNone(m)
            keys = re.findall(r"(\w+)\s*:", m.group(1))
            self.assertEqual(keys[:len(params)], params)

    def test_ui_has_fch_section_and_citation(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Molden → FCH 批量转换", html)
        self.assertIn("J. Comput. Chem.", html)
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("btnFchConvert", js)

    def test_build_spec_bundles_multiwfn(self):
        spec = (ROOT / "build.spec").read_text(encoding="utf-8")
        self.assertIn("Multiwfn.exe", spec)
        self.assertIn("libiomp5md.dll", spec)
        self.assertIn("'multiwfn'", spec)

    def test_version_is_141(self):
        src = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
        self.assertIn('"version": "1.84', src)
        self.assertIn("MultiwfnBundled", src)


if __name__ == "__main__":
    unittest.main()
