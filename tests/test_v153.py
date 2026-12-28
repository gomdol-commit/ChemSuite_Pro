"""v1.53: wrap the GBW -> Molden main area in a collapsible details block.

Covers the new fold header (title, default-open), correct nesting inside
page-gbw, the "conversion result" inlined into the fold in v1.54, all GBW
element ids staying unique, and the version string.  Pure HTML structure:
JS and conversion backend must stay untouched.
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


class GbwFoldTests(unittest.TestCase):
    def setUp(self):
        start = HTML.index('id="page-gbw"')
        end = HTML.index('id="page-vmd"')
        self.page = HTML[start:end]

    def test_fold_header_present(self):
        self.assertIn(
            "<summary>GBW → Molden 批量转换（orca_2mkl，无需 Multiwfn）</summary>",
            self.page,
        )
        self.assertEqual(self.page.count("GBW → Molden 批量转换"), 1)

    def test_fold_is_default_open(self):
        idx = self.page.index("<summary>GBW → Molden 批量转换")
        opening = self.page.rfind("<details", 0, idx)
        self.assertIn("open", self.page[opening:idx])

    def test_path_area_inside_fold(self):
        fold_start = self.page.index("<summary>GBW → Molden 批量转换")
        fold_end = self.page.index("</details>", fold_start)
        fold = self.page[fold_start:fold_end]
        for element_id in (
            "gbwSourceRoot", "gbwTargetRoot", "gbwConverterOverride",
            "gbwConcurrency", "gbwOverwrite", "gbwTimeout",
            "btnGbwScan", "btnGbwConvert", "gbwConvertStatus",
        ):
            self.assertIn('id="%s"' % element_id, fold, element_id)

    def test_result_is_inside_fold_and_flattened(self):
        fold_summary = self.page.index("<summary>GBW → Molden 批量转换")
        fold_open = self.page.rfind("<details", 0, fold_summary)
        fold_close = self.page.index("</details>", fold_summary)
        result = self.page.index("<span>转换结果</span>")
        body = self.page.index('id="gbwResultBody"')
        # v1.54: the result table lives inside the GBW fold and has no
        # independent details/summary header of its own.
        self.assertGreater(result, fold_open)
        self.assertLess(result, fold_close)
        self.assertGreater(body, result)
        self.assertLess(body, fold_close)
        self.assertNotIn("<summary>转换结果</summary>", self.page)

    def test_downstream_folds_still_present(self):
        self.assertIn("Molden → FCH 批量转换", self.page)
        self.assertIn("空穴 / 电子分布分析", self.page)
        self.assertIn("自然轨道跃迁 NTO", self.page)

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

    def test_details_balanced(self):
        self.assertEqual(HTML.count("<details"), HTML.count("</details>"))


class ApiAndVersionTests(unittest.TestCase):
    def setUp(self):
        self.api = OrcaAppAPI(tempfile.mkdtemp(prefix="cs_v153_"))

    def test_gbw_backend_unchanged(self):
        for name in ("gbw_scan", "gbw_convert", "gbw_last"):
            self.assertTrue(callable(getattr(self.api, name)), name)

    def test_version(self):
        version = self.api.get_app_info()["version"]
        self.assertTrue(version.startswith("1.84"), version)
        self.assertIn("GbwFoldableBlock", version)


if __name__ == "__main__":
    unittest.main(verbosity=2)
