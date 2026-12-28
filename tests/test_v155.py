"""v1.55: fold the VMD hole/electron section and rename the BMP header.

The hole/electron area becomes a default-open collapsible block; the BMP
fold header is renamed to "自然轨道跃迁的BMP图片" and stays collapsed.
Pure HTML structure: JS binding and VMD backend stay untouched.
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


class VmdFoldTests(unittest.TestCase):
    def setUp(self):
        start = HTML.index('id="page-vmd"')
        end = HTML.index("<!-- RESULTS (v1.28) -->")
        self.page = HTML[start:end]
        self.he_summary = "<summary>空穴电子分析（内置 VMD，S1 与 T1）</summary>"
        self.bmp_summary = "<summary>自然轨道跃迁的BMP图片</summary>"
        self.he_idx = self.page.index(self.he_summary)
        self.he_open = self.page.rfind("<details", 0, self.he_idx)
        self.he_close = self.page.index("</details>", self.he_idx)
        self.bmp_idx = self.page.index(self.bmp_summary)
        self.bmp_open = self.page.rfind("<details", 0, self.bmp_idx)

    def test_he_fold_header_present_once(self):
        self.assertEqual(self.page.count(self.he_summary), 1)

    def test_he_fold_default_open(self):
        self.assertIn("open", self.page[self.he_open:self.he_idx])

    def test_he_content_inside_fold(self):
        fold = self.page[self.he_open:self.he_close]
        for element_id in (
            "vmdHeRoot", "btnVmdPickRoot", "btnVmdSaveRoot", "btnVmdSaveCfg",
            "vmdIsoval", "btnVmdScan", "btnVmdOpen", "vmdStatus", "vmdResultBody",
        ):
            self.assertIn('id="%s"' % element_id, fold, element_id)

    def test_bmp_header_renamed(self):
        self.assertEqual(self.page.count(self.bmp_summary), 1)
        self.assertNotIn("生成轨道 BMP 图片", HTML)

    def test_bmp_fold_stays_collapsed(self):
        self.assertNotIn("open", self.page[self.bmp_open:self.bmp_idx])

    def test_bmp_is_sibling_after_he(self):
        self.assertGreater(self.bmp_open, self.he_close)
        self.assertNotIn(self.bmp_summary, self.page[self.he_open:self.he_close])

    def test_details_balanced(self):
        self.assertEqual(HTML.count("<details"), HTML.count("</details>"))
        self.assertEqual(HTML.count("<details"), 23)

    def test_vmd_ids_unique(self):
        ids = (
            "vmdHeRoot", "btnVmdPickRoot", "btnVmdSaveRoot", "btnVmdSaveCfg",
            "vmdIsoval", "btnVmdScan", "btnVmdOpen", "vmdStatus", "vmdResultBody",
            "vrRoot", "btnVrPickRoot", "vrResultBody", "vrStatus",
        )
        for element_id in ids:
            self.assertEqual(HTML.count('id="%s"' % element_id), 1, element_id)

    def test_js_binding_untouched(self):
        self.assertIn("vmdResultBody", JS)
        self.assertIn("function initVmd", JS)


class ApiAndVersionTests(unittest.TestCase):
    def setUp(self):
        self.api = OrcaAppAPI(tempfile.mkdtemp(prefix="cs_v155_"))

    def test_vmd_backend_unchanged(self):
        for name in ("vmd_config", "vmd_scan", "vmd_open", "vmd_last"):
            self.assertTrue(callable(getattr(self.api, name)), name)

    def test_render_backend_unchanged(self):
        for name in ("vmd_render_config", "vmd_render_scan", "vmd_render_convert"):
            self.assertTrue(callable(getattr(self.api, name)), name)

    def test_version(self):
        version = self.api.get_app_info()["version"]
        self.assertTrue(version.startswith("1.84"), version)
        self.assertIn("VmdHoleFoldAndBmpTitle", version)


if __name__ == "__main__":
    unittest.main(verbosity=2)
