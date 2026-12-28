"""v1.73: roll the six stage method lines back to ORCA 5.0.3 style.

User asked to revert after ORCA 7 parallel (MPI) failed to launch on the new
machine. Rollback:
  - five stages: drop COSX26 (back to plain RIJCOSX lines)
  - freq: def2/JK RIJK -> def2/J + def2-TZVPP/C RIJCOSX again
  - migration REVERSED: saved v1.68-1.72 COSX26/RIJK defaults are mapped back
    to 5.0.3 lines (both stage_params and pipeline_stages); custom lines stay.
  - nprocs untouched (still 8/16); ORCA path is set by user in the UI.

Covers:
  - all six backend default lines are 5.0.3 style (no COSX26, no RIJK)
  - frontend five JS default constants match backend
  - HTML six method-line inputs match backend
  - reversed migration: COSX26/RIJK -> 5.0.3, custom kept, idempotent
  - version bumped to 1.73 with ORCA503Rollback tag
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

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")

DEFAULTS = {
    "base": BASE_DEFAULT_METHOD_LINE, "s1": S1_DEFAULT_METHOD_LINE,
    "soc": SOC_DEFAULT_METHOD_LINE, "t1": T1_DEFAULT_METHOD_LINE,
    "force": FORCE_DEFAULT_METHOD_LINE, "freq": FREQ_DEFAULT_METHOD_LINE,
}

COSX_BASE = "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX COSX26 tightSCF opt noautostart miniprint nopop"
COSX_S1 = "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX COSX26 Opt TightSCF"
COSX_SOC = "! PBE0 def2-TZVP def2/J def2-TZVP/C RIJCOSX COSX26 tightSCF noautostart miniprint nopop"
COSX_FORCE = "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX COSX26 tightSCF EnGrad noautostart miniprint nopop"
RIJK_FREQ = "! wB97X-D3 def2-TZVPP def2/JK RIJK tightSCF freq noautostart miniprint nopop"


class DefaultLineTests(unittest.TestCase):
    def test_six_lines_are_503_style(self):
        for key, line in DEFAULTS.items():
            self.assertNotIn("COSX26", line, key)
            self.assertNotIn("RIJK", line, key)
            self.assertIn("RIJCOSX", line, key)
        self.assertIn("def2/J def2-TZVPP/C", FREQ_DEFAULT_METHOD_LINE)

    def test_frontend_js_constants_match(self):
        for name, line in (("S1", S1_DEFAULT_METHOD_LINE),
                           ("SOC", SOC_DEFAULT_METHOD_LINE),
                           ("T1", T1_DEFAULT_METHOD_LINE),
                           ("FORCE", FORCE_DEFAULT_METHOD_LINE),
                           ("FREQ", FREQ_DEFAULT_METHOD_LINE)):
            m = re.search(r"var " + name + r"_DEFAULT_METHOD_LINE = '([^']+)';", JS)
            self.assertIsNotNone(m, name)
            self.assertEqual(m.group(1), line, name)

    def test_html_inputs_match(self):
        ids = {"mg": BASE_DEFAULT_METHOD_LINE, "s1": S1_DEFAULT_METHOD_LINE,
               "soc": SOC_DEFAULT_METHOD_LINE, "t1": T1_DEFAULT_METHOD_LINE,
               "force": FORCE_DEFAULT_METHOD_LINE, "freq": FREQ_DEFAULT_METHOD_LINE}
        for key, line in ids.items():
            self.assertIn('id="' + key + 'MethodLine"', HTML)
            attr = "placeholder" if key == "mg" else "value"
            self.assertIn(attr + '="' + line + '"', HTML, key)


class ReverseMigrationTests(unittest.TestCase):
    def test_cosx26_rijk_lines_rolled_back_in_both_buckets(self):
        custom = "! wB97X-D3 def2-SVP  # my own"
        cfg = {
            "stage_params": {"molgen": {"method_line": COSX_BASE},
                             "s1opt": {"method_line": COSX_S1},
                             "freqopt": {"method_line": RIJK_FREQ}},
            "pipeline_stages": {"base": {"method_line": COSX_BASE},
                                "soc": {"method_line": COSX_SOC},
                                "force": {"method_line": COSX_FORCE},
                                "freq": {"method_line": RIJK_FREQ},
                                "custom": {"method_line": custom}},
        }
        OrcaAppAPI._upgrade_default_method_lines(cfg)
        sp, pl = cfg["stage_params"], cfg["pipeline_stages"]
        self.assertEqual(sp["molgen"]["method_line"], BASE_DEFAULT_METHOD_LINE)
        self.assertEqual(sp["s1opt"]["method_line"], S1_DEFAULT_METHOD_LINE)
        self.assertEqual(sp["freqopt"]["method_line"], FREQ_DEFAULT_METHOD_LINE)
        self.assertEqual(pl["base"]["method_line"], BASE_DEFAULT_METHOD_LINE)
        self.assertEqual(pl["soc"]["method_line"], SOC_DEFAULT_METHOD_LINE)
        self.assertEqual(pl["force"]["method_line"], FORCE_DEFAULT_METHOD_LINE)
        self.assertEqual(pl["freq"]["method_line"], FREQ_DEFAULT_METHOD_LINE)
        self.assertEqual(pl["custom"]["method_line"], custom)

    def test_503_lines_unchanged_and_idempotent(self):
        cfg = {"pipeline_stages": {"base": {"method_line": BASE_DEFAULT_METHOD_LINE},
                                   "freq": {"method_line": FREQ_DEFAULT_METHOD_LINE}}}
        OrcaAppAPI._upgrade_default_method_lines(cfg)
        self.assertEqual(cfg["pipeline_stages"]["base"]["method_line"],
                         BASE_DEFAULT_METHOD_LINE)
        self.assertEqual(cfg["pipeline_stages"]["freq"]["method_line"],
                         FREQ_DEFAULT_METHOD_LINE)

    def test_no_cosx26_left_in_migration_source(self):
        fn = API_SRC[API_SRC.index("def _upgrade_default_method_lines"):]
        fn = fn[:fn.index("\n    def ")]
        self.assertNotIn("COSX26 ", fn.split("new_to_503 = {")[0])  # no upgrade map


class VersionTests(unittest.TestCase):
    def test_version(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("ORCA503Rollback", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
