"""v1.46: bundled Multiwfn always wins over a stale override.

Two things are locked down here:

1. Unit level - resolve_multiwfn() prefers the copy bundled inside the exe
   (sys._MEIPASS) over any override left in config.json, so an old absolute
   path can never drag the app back to an external installation.
2. Fresh-machine simulation - extract Multiwfn straight out of the shipped
   onefile exe into a brand-new isolated directory, point sys._MEIPASS at it,
   hand resolve_multiwfn() a dead override, and run a REAL conversion. This
   proves the bundled copy alone is sufficient on a PC with no Multiwfn
   installed, rather than just checking that the files exist in the archive.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.batch import (
    bundled_multiwfn, resolve_multiwfn, scan_molden, fch_convert_batch,
)
from backend.api import OrcaAppAPI

EXE = ROOT.parent / "ChemSuite_Pro.exe"
MOLDEN_SOURCE = (
    ROOT.parent / "Multiwfn_3.8_dev_bin_Win64" / "examples"
    / "CDA" / "COBH3_ORCA" / "BH3.molden"
)
BUNDLED_FILES = (
    "multiwfn\\Multiwfn.exe",
    "multiwfn\\libiomp5md.dll",
    "multiwfn\\settings.ini",
)


class PriorityTests(unittest.TestCase):
    """Unit-level checks; no exe or external Multiwfn required."""

    def test_bundled_beats_stale_override(self):
        with tempfile.TemporaryDirectory() as td:
            meipass = Path(td) / "_MEI123"
            bundle = meipass / "multiwfn"
            bundle.mkdir(parents=True)
            bundled_exe = bundle / "Multiwfn.exe"
            bundled_exe.write_text("bundled")
            stale = Path(td) / "stale.exe"
            stale.write_text("dead path")
            with mock.patch.object(sys, "_MEIPASS", str(meipass), create=True):
                self.assertEqual(resolve_multiwfn(str(stale)), str(bundled_exe))
                self.assertEqual(bundled_multiwfn(), str(bundled_exe))

    def test_override_is_fallback_when_no_bundle(self):
        with tempfile.TemporaryDirectory() as td:
            external = Path(td) / "external.exe"
            external.write_text("external")
            with mock.patch.object(sys, "_MEIPASS", "", create=True):
                self.assertEqual(resolve_multiwfn(str(external)), str(external))

    def test_config_reports_bundled_source(self):
        with tempfile.TemporaryDirectory() as td:
            meipass = Path(td) / "_MEI456"
            bundle = meipass / "multiwfn"
            bundle.mkdir(parents=True)
            (bundle / "Multiwfn.exe").write_text("bundled")
            data = Path(td) / "data"
            data.mkdir()
            api = OrcaAppAPI(str(data))
            with mock.patch.object(sys, "_MEIPASS", str(meipass), create=True):
                cfg = api.fch_converter_config()
                self.assertTrue(cfg["available"])
                self.assertTrue(cfg["bundled"])
                # A stale override must not flip bundled -> False.
                api.cfg["multiwfn_override"] = str(Path(td) / "stale.exe")
                cfg2 = api.fch_converter_config()
                self.assertTrue(cfg2["bundled"])

    def test_version_is_142(self):
        src = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
        self.assertIn('"version": "1.84', src)


@unittest.skipUnless(EXE.is_file(), "shipped exe not found")
@unittest.skipUnless(MOLDEN_SOURCE.is_file(), "Multiwfn example file not found")
class FreshMachineTests(unittest.TestCase):
    """Real conversion using ONLY Multiwfn extracted from the packed exe."""

    def test_extracted_bundle_converts_with_dead_override(self):
        from PyInstaller.archive.readers import CArchiveReader

        arc = CArchiveReader(str(EXE))
        for name in BUNDLED_FILES:
            self.assertIn(name, arc.toc, "packed exe is missing " + name)

        with tempfile.TemporaryDirectory() as td:
            # Simulated fresh machine: only this isolated _MEIPASS dir exists.
            meipass = Path(td) / "_MEI_FRESH"
            bundle = meipass / "multiwfn"
            bundle.mkdir(parents=True)
            for name in BUNDLED_FILES:
                (bundle / Path(name).name).write_bytes(arc.extract(name))

            # A stale config.json override that points nowhere on this machine.
            dead_override = str(Path(td) / "C" / "OldMultiwfn" / "Multiwfn.exe")

            with mock.patch.object(sys, "_MEIPASS", str(meipass), create=True):
                resolved = resolve_multiwfn(dead_override)
                self.assertEqual(resolved, str(bundle / "Multiwfn.exe"))

                work = Path(td) / "中文分子目录"
                work.mkdir()
                molden = work / "BH3.molden.input"
                shutil.copyfile(MOLDEN_SOURCE, molden)
                scan = scan_molden(str(work), "")
                self.assertEqual(scan["count"], 1)

                result = fch_convert_batch(
                    scan["molecules"], resolved, concurrency=1, timeout=90
                )
                self.assertTrue(result["success"], result)
                self.assertEqual(result["done"], 1, result)
                fch = work / "BH3.fch"
                self.assertTrue(fch.is_file())
                self.assertGreater(fch.stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
