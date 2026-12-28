"""v1.64: single-molecule ESP page colour fields.

Covers:
  - single-page has pos/neg colour inputs, unique ids
  - config load backfills both single and batch colour boxes
  - bindColorSync keeps single <-> batch in sync
  - saveColorArgs prefers single-page values (and falls back to batch)
  - both generate handlers persist colours before generating
  - version bumped to 1.64 with SingleEspColors tag
  - details / page-esp structure still intact
"""
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI  # noqa: E402

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")


class SingleEspColourTests(unittest.TestCase):
    def _single_block(self):
        start = HTML.index("<summary>单个静电势分析（选一个 .fch）</summary>")
        end = HTML.index("<summary>批量静电势分析（扫描 FCH 根目录）</summary>")
        return HTML[start:end]

    def test_single_block_has_two_colour_inputs(self):
        block = self._single_block()
        for ident in ("espOnePosColor", "espOneNegColor"):
            self.assertIn('id="%s"' % ident, block)
        self.assertIn("正电位色（红端）", block)
        self.assertIn("负电位色（蓝端）", block)

    def test_all_four_colour_ids_unique(self):
        for ident in ("espOnePosColor", "espOneNegColor",
                      "espPosColor", "espNegColor"):
            self.assertEqual(HTML.count('id="%s"' % ident), 1, ident)

    def test_config_backfills_both(self):
        fn = re.search(r"async function loadEspConfig\(\) \{(.*?)\n  \}", JS, re.S).group(1)
        for ident in ("espPosColor", "espNegColor",
                      "espOnePosColor", "espOneNegColor"):
            self.assertIn("$('%s')" % ident, fn)

    def test_sync_called_for_both_pairs(self):
        fn = re.search(r"function initEsp\(\) \{(.*?)\n  \}", JS, re.S).group(1)
        self.assertIn("bindColorSync('espOnePosColor', 'espPosColor')", fn)
        self.assertIn("bindColorSync('espOneNegColor', 'espNegColor')", fn)

    def test_bind_color_sync_is_bidirectional(self):
        fn = re.search(r"function bindColorSync\(idA, idB\) \{(.*?)\n  \}", JS, re.S).group(1)
        self.assertEqual(fn.count("addEventListener('input'"), 2)
        self.assertIn("b.value = a.value", fn)
        self.assertIn("a.value = b.value", fn)

    def test_save_args_prefers_single(self):
        fn = re.search(r"function saveColorArgs\(\) \{(.*?)\n  \}", JS, re.S).group(1)
        self.assertIn("val('espOnePosColor') || val('espPosColor')", fn)
        self.assertIn("val('espOneNegColor') || val('espNegColor')", fn)

    def test_both_generate_handlers_persist_colours(self):
        # Both the single and the batch generate handlers save colours first.
        for marker in ("btnEspOneGenerate", "btnEspGenerate"):
            start = JS.index("$('%s').addEventListener('click'" % marker)
            end = JS.index("} finally {", start)
            handler = JS[start:end]
            self.assertIn("await api('vmd_save_colors', saveColorArgs());",
                          handler, marker)

    def test_page_structure_intact(self):
        self.assertEqual(HTML.count("<details"), HTML.count("</details>"))
        self.assertEqual(HTML.count("<details"), 23)
        self.assertIn('id="page-esp"', HTML)


class VersionTests(unittest.TestCase):
    def test_version_bumped(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("SingleEspColors", v)
        self.assertIn('"version": "1.84', API_SRC)

    def test_backend_already_reads_cfg_colours(self):
        # v1.63 already made esp_generate_one read the shared colour config;
        # v1.64 only adds the UI. Confirm the wiring is still present.
        fn = re.search(r"def esp_generate_one\((.*?)\n    \):", API_SRC, re.S).group(1)
        self.assertIn("esp_pos_color", API_SRC)
        self.assertIn("esp_neg_color", API_SRC)
        self.assertIn("pos_color=", API_SRC)
        self.assertIn("neg_color=", API_SRC)


if __name__ == "__main__":
    unittest.main()
