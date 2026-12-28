"""v1.71: sync one-click pipeline defaults with the six single-stage pages.

Finding: pipeline.py DEFAULT_STAGE_CONFIG method lines already reference the
six new constants (COSX26 for five stages, RIJK for freq), but:
  - its freq maxcore_mb was still 2000 while the freq page uses 6000;
  - five frontend fallback constants (used when a "default" preset is chosen)
    were stale pre-COSX26 strings and could reset a page to the old method.
Covers:
  - pipeline defaults method lines == the six generator constants
  - pipeline freq maxcore 6000
  - frontend five fallback constants == backend defaults (char for char)
  - no stale pre-COSX26 method line remains in the frontend
  - version bumped to 1.71 with PipelineDefaultsSync tag
"""
import re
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
from core.batch.pipeline import DEFAULT_STAGE_CONFIG  # noqa: E402

JS = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")

STAGES = {
    "base": BASE_DEFAULT_METHOD_LINE, "s1": S1_DEFAULT_METHOD_LINE,
    "soc": SOC_DEFAULT_METHOD_LINE, "t1": T1_DEFAULT_METHOD_LINE,
    "force": FORCE_DEFAULT_METHOD_LINE, "freq": FREQ_DEFAULT_METHOD_LINE,
}


class PipelineDefaultsTests(unittest.TestCase):
    def test_pipeline_method_lines_match_generators(self):
        for key, line in STAGES.items():
            self.assertEqual(DEFAULT_STAGE_CONFIG[key]["method_line"], line, key)

    def test_pipeline_freq_maxcore_6000(self):
        self.assertEqual(DEFAULT_STAGE_CONFIG["freq"]["maxcore_mb"], 6000)

    def test_frontend_fallbacks_match_backend(self):
        for name, line in (("S1", S1_DEFAULT_METHOD_LINE),
                           ("SOC", SOC_DEFAULT_METHOD_LINE),
                           ("T1", T1_DEFAULT_METHOD_LINE),
                           ("FORCE", FORCE_DEFAULT_METHOD_LINE),
                           ("FREQ", FREQ_DEFAULT_METHOD_LINE)):
            m = re.search(r"var " + name + r"_DEFAULT_METHOD_LINE = '([^']+)';", JS)
            self.assertIsNotNone(m, name)
            self.assertEqual(m.group(1), line, name)

    def test_no_stale_pre_cosx26_lines(self):
        # v1.73 rollback: the 5.0.3 plain-RIJCOSX lines are now the intended
        # defaults, so COSX26 must be absent from every actual method-line
        # string (comments may still mention it historically).
        for m in re.finditer(r"var \w+_DEFAULT_METHOD_LINE = '([^']+)';", JS):
            self.assertNotIn("COSX26", m.group(1))
        self.assertIn("RIJCOSX Opt TightSCF", JS)


class VersionTests(unittest.TestCase):
    def test_version(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("PipelineDefaultsSync", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
