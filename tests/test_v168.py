"""v1.68: ORCA 7 free acceleration (COSX26) + new-PC concurrency fix.

Facts verified from ORCA 7.0 official manual (§2.26 GPU, §2.10 RI):
  - GPU acceleration is Linux-only, RIJK only; range-separated hybrids wrong.
  - COSX26 is optional COSX speedup, same approximation/basis; gradients and
    Hessians auto-fall back to standard COSX.
  - RITrafo needs a /JK auxiliary basis -> NOT added (would change the basis).

Covers:
  - all six stage default method lines gained COSX26, keep RIJCOSX
  - functionals/basis sets unchanged (wB97X-D3 def2-TZVPP, PBE0 def2-TZVP)
  - no RITrafo / no GPU keyword inserted
  - saved old-default method lines upgraded in memory; custom lines untouched;
    disk not rewritten until explicit save
  - Windows + GPU + ORCA7 no longer caps slots at 2 (new 112-thread PC)
  - method_presets gpu_note states the Linux-only truth
  - version bumped to 1.68 with Orca7Cosx26 tag
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI  # noqa: E402
from core.batch import (  # noqa: E402
    BASE_DEFAULT_METHOD_LINE, S1_DEFAULT_METHOD_LINE, SOC_DEFAULT_METHOD_LINE,
    T1_DEFAULT_METHOD_LINE, FORCE_DEFAULT_METHOD_LINE, FREQ_DEFAULT_METHOD_LINE,
    DEFAULT_METHOD_LINE, presets_for_version, BUILTIN_TABLES,
)
import core.batch.hardware as hw  # noqa: E402

API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
HW_SRC = (ROOT / "core" / "batch" / "hardware.py").read_text(encoding="utf-8")

# v1.69: freq moved to RIJK Hessian, so it is excluded here (covered by v169).
LINES = {
    "base": BASE_DEFAULT_METHOD_LINE, "s1": S1_DEFAULT_METHOD_LINE,
    "soc": SOC_DEFAULT_METHOD_LINE, "t1": T1_DEFAULT_METHOD_LINE,
    "force": FORCE_DEFAULT_METHOD_LINE,
    "preset": DEFAULT_METHOD_LINE,
}


class MethodLineTests(unittest.TestCase):
    def test_all_six_have_cosx26_and_rijcosx(self):
        # v1.73: user rolled back to ORCA 5.0.3 style. All six stage lines
        # are plain RIJCOSX with no COSX26 (the v1.68/1.69 acceleration was
        # reverted because ORCA 7 MPI could not launch on the new machine).
        for name, line in LINES.items():
            self.assertIn("RIJCOSX", line, name)
            self.assertNotIn("COSX26", line, name)

    def test_functionals_and_basis_unchanged(self):
        self.assertIn("wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C",
                      BASE_DEFAULT_METHOD_LINE)
        self.assertIn("wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C",
                      S1_DEFAULT_METHOD_LINE)
        self.assertIn("PBE0 def2-TZVP def2/J def2-TZVP/C",
                      SOC_DEFAULT_METHOD_LINE)
        self.assertIn("wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C",
                      T1_DEFAULT_METHOD_LINE)

    def test_no_ritrafo_no_gpu_keyword(self):
        joined = " ".join(LINES.values())
        self.assertNotIn("RITrafo", joined)
        self.assertNotIn("UseGPU", joined)
        self.assertNotIn("def2/JK", joined)

    def test_cosx26_only_once(self):
        # v1.73 rollback: COSX26 removed from all six lines.
        for name, line in LINES.items():
            self.assertEqual(line.count("COSX26"), 0, name)


class MigrationTests(unittest.TestCase):
    def test_old_default_upgraded_custom_untouched_disk_clean(self):
        old = S1_DEFAULT_METHOD_LINE.replace("COSX26 ", "")
        custom = "! PBE0 def2-SVP def2/J RIJCOSX Opt  # my own"
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "config.json")
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump({"stage_params": {
                    "s1opt": {"method_line": old},
                    "socopt": {"method_line": custom},
                    "t1opt": {"method_line": "! something else"},
                }}, f)
            api = OrcaAppAPI(td)
            sp = api.cfg["stage_params"]
            self.assertEqual(sp["s1opt"]["method_line"], S1_DEFAULT_METHOD_LINE)
            self.assertEqual(sp["socopt"]["method_line"], custom)
            self.assertEqual(sp["t1opt"]["method_line"], "! something else")
            # disk untouched until explicit save
            with open(cfg_path, encoding="utf-8") as f:
                disk = json.load(f)
            self.assertEqual(disk["stage_params"]["s1opt"]["method_line"], old)

    def test_empty_stage_params_no_crash(self):
        with tempfile.TemporaryDirectory() as td:
            api = OrcaAppAPI(td)
            self.assertIn("stage_params", api.cfg)


class ConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.saved = (hw.os, hw.total_ram_gb, hw.detect_orca_version,
                      hw.detect_gpu, hw.sys.platform)

    def tearDown(self):
        (hw.os, hw.total_ram_gb, hw.detect_orca_version,
         hw.detect_gpu, hw.sys.platform) = self.saved

    def _setup_new_pc(self, platform):
        hw.os = type("O", (), {"cpu_count": staticmethod(lambda: 112)})()
        hw.total_ram_gb = lambda: 64.0
        hw.detect_orca_version = lambda e: {"version": "7.0.0"}
        hw.detect_gpu = lambda: {"detected": True, "name": "RTX A5000"}
        hw.sys.platform = platform

    def test_windows_gpu_does_not_cap_slots(self):
        self._setup_new_pc("win32")
        r = hw.recommend_concurrency("x")
        self.assertEqual(r["recommended"], 3)  # 112 cores + 64 GB -> 3, not 2
        self.assertIn("Linux-only", r["reason"])

    def test_linux_gpu_caps_slots(self):
        self._setup_new_pc("linux")
        r = hw.recommend_concurrency("x")
        self.assertEqual(r["recommended"], 2)

    def test_source_contains_platform_guard(self):
        self.assertIn('sys.platform.startswith("linux")', HW_SRC)


class PresetTests(unittest.TestCase):
    def test_gpu_note_states_linux_only(self):
        p = presets_for_version(BUILTIN_TABLES, "7.0.0")
        note = p.get("gpu_note", "")
        self.assertIn("Linux-only", note)
        self.assertIn("RIJK", note)
        self.assertIn("Range-separated", note)
        self.assertIn("COSX26", p.get("flags", []))


class VersionTests(unittest.TestCase):
    def test_version(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("Orca7Cosx26", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
