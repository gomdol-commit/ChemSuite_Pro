"""v1.54: inline the GBW "conversion result" block into the GBW fold.

The result table loses its own details/summary header and becomes a plain
section at the end of the GBW fold.  Pure HTML structure: JS binding and
the conversion backend stay untouched.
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


class ResultInlineTests(unittest.TestCase):
    def setUp(self):
        start = HTML.index('id="page-gbw"')
        end = HTML.index('id="page-vmd"')
        self.page = HTML[start:end]
        self.fold_summary = self.page.index("<summary>GBW → Molden 批量转换")
        self.fold_open = self.page.rfind("<details", 0, self.fold_summary)
        self.fold_close = self.page.index("</details>", self.fold_summary)
        self.fold = self.page[self.fold_open:self.fold_close]

    def test_result_header_is_plain_heading(self):
        self.assertEqual(self.page.count("<span>转换结果</span>"), 1)
        self.assertIn(
            '<h3 class="section-heading" style="font-size:13px;margin-top:14px">'
            '<span>转换结果</span></h3>',
            self.fold,
        )

    def test_standalone_result_details_removed(self):
        self.assertNotIn("<summary>转换结果</summary>", HTML)
        self.assertNotIn("<summary>转换结果</summary>", self.page)

    def test_result_table_inside_gbw_fold(self):
        heading = self.fold.index("<span>转换结果</span>")
        body = self.fold.index('id="gbwResultBody"')
        self.assertGreater(heading, 0)
        self.assertGreater(body, heading)

    def test_status_precedes_result(self):
        status = self.fold.index('id="gbwConvertStatus"')
        heading = self.fold.index("<span>转换结果</span>")
        self.assertLess(status, heading)

    def test_fold_still_default_open(self):
        self.assertIn("open", self.page[self.fold_open:self.fold_summary])

    def test_result_table_shape_unchanged(self):
        self.assertIn(
            "<thead><tr><th>阶段</th><th>分子名</th><th>状态</th>"
            "<th>输出文件</th><th>说明</th></tr></thead>",
            self.fold,
        )
        self.assertIn('colspan="5"', self.fold)

    def test_next_sibling_is_fch_fold(self):
        after = self.page[self.fold_close:]
        self.assertIn("<summary>Molden → FCH 批量转换", after)
        self.assertNotIn('id="gbwResultBody"', after)

    def test_details_balanced(self):
        self.assertEqual(HTML.count("<details"), HTML.count("</details>"))
        # v1.54 reduced the count to 16; v1.55 adds the VMD hole/electron fold.
        self.assertEqual(HTML.count("<details"), 23)

    def test_gbw_ids_unique(self):
        ids = (
            "gbwSourceRoot", "btnGbwPickSource", "gbwTargetRoot",
            "gbwConverterOverride", "btnGbwPickConverter", "gbwConcurrency",
            "gbwOverwrite", "gbwTimeout", "btnGbwSavePaths", "btnGbwScan",
            "btnGbwConvert", "btnGbwOpenTarget", "gbwScanSummary",
            "gbwConvertStatus", "gbwResultBody",
        )
        for element_id in ids:
            self.assertEqual(HTML.count('id="%s"' % element_id), 1, element_id)

    def test_js_binding_untouched(self):
        self.assertIn("gbwResultBody", JS)
        self.assertIn("function initGbw", JS)


class ApiAndVersionTests(unittest.TestCase):
    def setUp(self):
        self.api = OrcaAppAPI(tempfile.mkdtemp(prefix="cs_v154_"))

    def test_gbw_backend_unchanged(self):
        for name in ("gbw_scan", "gbw_convert", "gbw_last"):
            self.assertTrue(callable(getattr(self.api, name)), name)

    def test_version(self):
        version = self.api.get_app_info()["version"]
        self.assertTrue(version.startswith("1.84"), version)
        self.assertIn("ResultInlineInGbwBlock", version)
        self.assertIn("GbwFoldableBlock", version)


if __name__ == "__main__":
    unittest.main(verbosity=2)
