"""v1.72: method line is the single source of truth (remove helper widgets).

Root cause found on the user's new PC: the one-click pipeline panel rebuilt the
method line from functional/basis/auxiliary dropdowns. COSX26 lives in the
`flags` preset field, NOT in `auxiliaries`, so any helper change silently
produced the old pre-COSX26 line. Also, the saved old line was in
`pipeline_stages`, which the v1.68/1.69 migration never touched.

Covers:
  - pipeline panel has no functional/basis/aux/preset helper controls
  - helper-rebuild functions removed from JS
  - single pages: mg helper widgets and all five xxxMethodPreset removed
  - summary text no longer mentions 泛函/基组/关键词
  - migration upgrades old default lines in BOTH stage_params and
    pipeline_stages; custom lines untouched
  - version bumped to 1.72 with MethodLineOnly tag
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI  # noqa: E402
from core.batch import BASE_DEFAULT_METHOD_LINE, FREQ_DEFAULT_METHOD_LINE  # noqa: E402

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")

OLD_BASE = "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX tightSCF opt noautostart miniprint nopop"
OLD_FREQ = "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX tightSCF freq noautostart miniprint nopop"


class PipelinePanelTests(unittest.TestCase):
    def test_no_helper_controls_in_pipeline_panel(self):
        for token in ('data-pipe-helper="functional"', 'data-pipe-helper="basis"',
                      'data-pipe-helper="aux"', 'data-pipe-helper="preset"',
                      'pipe-aux', 'pipeMethodFromHelpers', 'bindPipeEditorEvents',
                      'pipeOptList'):
            self.assertNotIn(token, JS, token)

    def test_method_line_input_still_present(self):
        self.assertIn('data-pipe-field="method_line"', JS)
        self.assertIn('pipeStageFields', JS)


class SinglePageTests(unittest.TestCase):
    def test_mg_helper_widgets_removed(self):
        for ident in ("mgFunctional", "mgBasis", "mgAux", "mgMethodPreset"):
            self.assertNotIn('id="' + ident + '"', HTML)
        self.assertIn('id="mgMethodLine"', HTML)
        self.assertNotIn("mgMethodFromSelection", JS)

    def test_five_method_presets_removed(self):
        for ident in ("s1", "soc", "t1", "force", "freq"):
            self.assertNotIn(ident + "MethodPreset", HTML)
            self.assertNotIn(ident + "MethodPreset", JS)
        for ident in ("s1", "soc", "t1", "force", "freq"):
            self.assertIn('id="' + ident + "MethodLine\"", HTML)

    def test_summary_text_clean(self):
        self.assertIn("展开编辑六阶段参数（方法行 / 电荷 / 自旋 / maxcore / nprocs / TDDFT）", HTML)
        self.assertNotIn("展开编辑六阶段参数（泛函", HTML)


class MigrationTests(unittest.TestCase):
    def test_pipeline_stages_old_lines_upgraded(self):
        cfg = {"pipeline_stages": {
            "base": {"method_line": OLD_BASE},
            "freq": {"method_line": OLD_FREQ},
            "soc": {"method_line": "! BP86 def2-SVP  # mine"},
        }}
        OrcaAppAPI._upgrade_default_method_lines(cfg)
        p = cfg["pipeline_stages"]
        self.assertEqual(p["base"]["method_line"], BASE_DEFAULT_METHOD_LINE)
        self.assertEqual(p["freq"]["method_line"], FREQ_DEFAULT_METHOD_LINE)
        self.assertEqual(p["soc"]["method_line"], "! BP86 def2-SVP  # mine")

    def test_stage_params_still_upgraded(self):
        cfg = {"stage_params": {"molgen": {"method_line": OLD_BASE}}}
        OrcaAppAPI._upgrade_default_method_lines(cfg)
        self.assertEqual(cfg["stage_params"]["molgen"]["method_line"],
                         BASE_DEFAULT_METHOD_LINE)


class VersionTests(unittest.TestCase):
    def test_version(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("MethodLineOnly", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
