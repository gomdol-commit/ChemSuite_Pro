"""v1.52: relocate the "generate orbital BMP" block from the NTO card to
the VMD visualisation page, with its own root input.

Covers HTML placement (block inside page-vmd, gone from the NTO card),
no duplicate element ids, the standalone root input + browse button,
JS vrRoot() auto-fill from the NTO section and four call sites, the new
error wording, and the version string.  Pure UI relocation: the render
backend must stay untouched.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")


class HtmlPlacementTests(unittest.TestCase):
    def test_bmp_block_exists_once(self):
        self.assertEqual(HTML.count("自然轨道跃迁的BMP图片"), 1)

    def test_bmp_block_inside_vmd_page(self):
        start = HTML.index('id="page-vmd"')
        end = HTML.index("<!-- RESULTS (v1.28) -->")
        self.assertIn("自然轨道跃迁的BMP图片", HTML[start:end])

    def test_bmp_block_removed_from_nto_card(self):
        nto_start = HTML.index('id="page-gbw"')
        nto_end = HTML.index('id="page-vmd"')
        self.assertNotIn("自然轨道跃迁的BMP图片", HTML[nto_start:nto_end])

    def test_standalone_root_input_and_browse_button(self):
        vmd = HTML[HTML.index('id="page-vmd"'):HTML.index("<!-- RESULTS (v1.28) -->")]
        self.assertIn('id="vrRoot"', vmd)
        self.assertIn('id="btnVrPickRoot"', vmd)
        self.assertIn("自然轨道跃迁根目录", vmd)

    def test_no_duplicate_bmp_ids(self):
        ids = [
            "vrRoot", "btnVrPickRoot", "vrStatus", "vrIsoval", "vrRes", "vrAa",
            "vrRotX", "vrRotY", "vrScale", "vrConcurrency", "vrOverwrite",
            "vrTimeout", "btnVrSaveConfig", "btnVrScan", "btnVrConvert",
            "btnVrOpenOutput", "vrScanSummary", "vrConvertStatus",
            "vrResultBody", "vrOutputRootHint",
        ]
        for element_id in ids:
            self.assertEqual(
                HTML.count('id="%s"' % element_id), 1,
                "id %s must appear exactly once" % element_id,
            )

    def test_old_caption_removed_from_bmp_block(self):
        vmd = HTML[HTML.index('id="page-vmd"'):HTML.index("<!-- RESULTS (v1.28) -->")]
        self.assertNotIn("与上方 NTO 相同", vmd)


class JavaScriptTests(unittest.TestCase):
    def test_vr_root_helper_defined(self):
        self.assertIn("function vrRoot()", JS)

    def test_vr_root_autofills_from_nto(self):
        self.assertIn("var derived = orbOutputRoot();", JS)
        self.assertIn("if (derived) box.value = derived;", JS)

    def test_vr_root_reads_standalone_input(self):
        self.assertIn("$('vrRoot')", JS)

    def test_browse_button_wired(self):
        self.assertIn("btnVrPickRoot", JS)
        self.assertIn("choose_folder", JS)

    def test_new_error_wording(self):
        start = JS.index("function initVmdRender()")
        end = JS.index("// ---------- SOC single-point batch", start)
        block = JS[start:end]
        self.assertIn("请先设置自然轨道跃迁根目录", block)
        self.assertNotIn("请先在上方 NTO 区块设置优化基态根目录", block)
        # The NTO-page cub block still correctly refers to "above NTO".
        self.assertIn("请先在上方 NTO 区块设置优化基态根目录", JS[:start])

    def test_no_stale_orb_root_calls_in_render_block(self):
        start = JS.index("function initVmdRender()")
        end = JS.index("// ---------- SOC single-point batch", start)
        block = JS[start:end]
        self.assertNotIn("orbOutputRoot()", block)
        self.assertEqual(block.count("vrRoot()"), 4)


class ApiAndVersionTests(unittest.TestCase):
    def setUp(self):
        self.api = OrcaAppAPI(tempfile.mkdtemp(prefix="cs_v152_"))

    def test_render_backend_unchanged(self):
        for name in (
            "vmd_render_config", "vmd_render_scan", "vmd_render_convert",
            "vmd_render_last",
        ):
            self.assertTrue(callable(getattr(self.api, name)), name)

    def test_version(self):
        version = self.api.get_app_info()["version"]
        self.assertTrue(version.startswith("1.84"), version)
        self.assertIn("VmdPageRelocation", version)


if __name__ == "__main__":
    unittest.main(verbosity=2)
