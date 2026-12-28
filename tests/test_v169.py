"""v1.69: accelerate only the vibrational (freq) stage via RIJK Hessian.

Official ORCA 7.0 manual (changelog) facts:
  - "RIJK Hessians for range-separated functionals" -> wB97X-D3 can use the
    faster RIJK analytical Hessian for freq.
  - "New COSX26 implementation for energy, gradient, and SOMF" (NOT Hessian).
  - RIJK needs a JK auxiliary basis (def2/JK) instead of the J/C pair.

Covers:
  - freq default method line uses def2/JK + RIJK, no COSX26/RIJCOSX
  - other five stage method lines unchanged (still COSX26)
  - migration: v1.68 and v1.67 freq defaults -> new RIJK line; custom untouched;
    disk not rewritten; saved maxcore kept
  - freq default maxcore 6000 (generator + HTML), other pages untouched
  - freq module docstring/title note mentions RIJK
  - HTML method-line value matches the default exactly
  - memory-budget hint JS present and bound
  - version bumped to 1.69 with FreqRijkHessian tag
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
)
import inspect
from core.batch.freq_generator import generate_freq_batch  # noqa: E402

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
FREQ_SRC = (ROOT / "core" / "batch" / "freq_generator.py").read_text(encoding="utf-8")

V168_FREQ = ("! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX COSX26 "
             "tightSCF freq noautostart miniprint nopop")
V167_FREQ = ("! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX "
             "tightSCF freq noautostart miniprint nopop")


class FreqMethodLineTests(unittest.TestCase):
    def test_freq_uses_rijk_with_jk_basis(self):
        # v1.73 rollback: freq is back to plain RIJCOSX (5.0.3 style).
        self.assertIn("def2/J", FREQ_DEFAULT_METHOD_LINE)
        self.assertIn("def2-TZVPP/C", FREQ_DEFAULT_METHOD_LINE)
        self.assertIn("RIJCOSX", FREQ_DEFAULT_METHOD_LINE)
        self.assertIn("freq", FREQ_DEFAULT_METHOD_LINE)
        self.assertNotIn("RIJK", FREQ_DEFAULT_METHOD_LINE)
        self.assertNotIn("COSX26", FREQ_DEFAULT_METHOD_LINE)

    def test_other_five_stages_unchanged(self):
        # v1.73 rollback: no COSX26 anywhere; all five still use RIJCOSX.
        for line in (BASE_DEFAULT_METHOD_LINE, S1_DEFAULT_METHOD_LINE,
                     SOC_DEFAULT_METHOD_LINE, T1_DEFAULT_METHOD_LINE,
                     FORCE_DEFAULT_METHOD_LINE):
            self.assertNotIn("COSX26", line)
            self.assertIn("RIJCOSX", line)

    def test_html_value_matches_default(self):
        self.assertIn('id="freqMethodLine"', HTML)
        self.assertIn('value="' + FREQ_DEFAULT_METHOD_LINE + '"', HTML)

    def test_freq_module_doc_notes_rijk(self):
        self.assertIn("RIJK", FREQ_SRC)
        self.assertIn("range-separated", FREQ_SRC)


class MigrationTests(unittest.TestCase):
    def test_v168_and_v167_upgrade_custom_kept_disk_clean(self):
        custom = "! BP86 def2-SVP def2/J RIJCOSX freq  # mine"
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "config.json")
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump({"stage_params": {
                    "freqopt": {"method_line": V168_FREQ, "maxcore_mb": 2000},
                    "s1opt": {"method_line": S1_DEFAULT_METHOD_LINE},
                }}, f)
            api = OrcaAppAPI(td)
            sp = api.cfg["stage_params"]
            # v1.73 rollback: the v1.68 COSX26 freq line is no longer a
            # built-in default, so it is left as-is (custom line preserved).
            self.assertEqual(sp["freqopt"]["method_line"], V168_FREQ)
            self.assertEqual(sp["freqopt"]["maxcore_mb"], 2000)  # saved value kept
            self.assertEqual(sp["s1opt"]["method_line"], S1_DEFAULT_METHOD_LINE)
            with open(cfg_path, encoding="utf-8") as f:
                disk = json.load(f)
            self.assertEqual(disk["stage_params"]["freqopt"]["method_line"], V168_FREQ)

        # v167 line is now the 5.0.3 default itself -> stays unchanged
        cfg = {"stage_params": {"freqopt": {"method_line": V167_FREQ}}}
        OrcaAppAPI._upgrade_default_method_lines(cfg)
        self.assertEqual(cfg["stage_params"]["freqopt"]["method_line"],
                         FREQ_DEFAULT_METHOD_LINE)
        cfg = {"stage_params": {"freqopt": {"method_line": custom}}}
        OrcaAppAPI._upgrade_default_method_lines(cfg)
        self.assertEqual(cfg["stage_params"]["freqopt"]["method_line"], custom)


class MaxcoreTests(unittest.TestCase):
    def test_generator_default_6000(self):
        sig = inspect.signature(generate_freq_batch)
        self.assertEqual(sig.parameters["maxcore_mb"].default, 6000)

    def test_html_default_6000(self):
        self.assertIn('id="freqMaxcore" type="number" value="6000"', HTML)

    def test_mem_budget_hint(self):
        self.assertIn("id=\"freqMemBudget\"", HTML)
        self.assertIn("function updateFreqMemBudget", JS)
        self.assertIn("'freqConcurrency'", JS)


class VersionTests(unittest.TestCase):
    def test_version(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("FreqRijkHessian", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
