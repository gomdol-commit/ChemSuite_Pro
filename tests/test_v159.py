"""v1.59: rename oxygen adsorption page display text and wrap two fold blocks.

Covers:
  - four display-text renames (nav tab, home card, page H2, mutex message)
  - underlying page id / API names unchanged
  - two details blocks inside page-adsorption (first open, second closed)
  - generic placeholder has no buttons / inputs / API hooks
  - existing adsorption IDs intact and unique
  - details count synced to 19
  - version bumped to 1.59
"""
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


class TestV159Rename(unittest.TestCase):
    def test_nav_tab_renamed(self):
        self.assertIn('data-page="adsorption"', HTML)
        self.assertIn('>吸附能计算</button>', HTML)
        self.assertNotIn('>氧吸附计算</button>', HTML)

    def test_home_card_renamed(self):
        self.assertIn('<div class="step-name">吸附能计算</div>', HTML)
        self.assertNotIn('<div class="step-name">氧吸附计算</div>', HTML)

    def test_page_h2_renamed(self):
        self.assertIn('<span>吸附能计算</span>', HTML)
        self.assertNotIn('<span>氧吸附计算</span>', HTML)

    def test_mutex_message_renamed(self):
        self.assertIn('return "吸附能计算正在运行"', API_SRC)
        self.assertNotIn('return "氧吸附计算正在运行"', API_SRC)

    def test_page_id_and_api_unchanged(self):
        self.assertIn('id="page-adsorption"', HTML)
        for name in ("adsorption_config", "adsorption_start", "adsorption_status",
                     "adsorption_scan", "adsorption_open_excel"):
            self.assertIn(name, API_SRC)


class TestV159FoldBlocks(unittest.TestCase):
    def _page(self):
        start = HTML.index('id="page-adsorption"')
        # v1.83: the spectrum-calculation page was inserted between
        # adsorption and results, so bound the adsorption slice there.
        end = HTML.index("<!-- SPECTRUM CALCULATION", start)
        return HTML[start:end]

    def test_details_balanced_global(self):
        self.assertEqual(HTML.count("<details"), HTML.count("</details>"))
        self.assertEqual(HTML.count("<details"), 23)

    def test_two_fold_blocks_in_page(self):
        page = self._page()
        self.assertEqual(page.count("<details"), 2)
        self.assertEqual(page.count("</details>"), 2)
        self.assertIn("<summary>氧吸附计算（固定三体系）</summary>", page)
        self.assertIn("<summary>通用吸附能计算</summary>", page)

    def test_first_block_open_second_closed(self):
        page = self._page()
        first = page.index("<summary>氧吸附计算（固定三体系）</summary>")
        second = page.index("<summary>通用吸附能计算</summary>")
        self.assertIn('class="info-card" style="margin-top:12px" open',
                      page[max(0, first - 90):first])
        head = page[second - 90:second]
        self.assertIn('class="info-card" style="margin-top:12px">', head)
        self.assertNotIn("open", head)

    def test_generic_block_is_placeholder_only(self):
        page = self._page()
        generic = page[page.index("<summary>通用吸附能计算</summary>"):]
        self.assertIn("即将支持", generic)
        self.assertNotIn("<button", generic)
        self.assertNotIn("<input", generic)
        self.assertNotIn("adsorption_", generic)

    def test_original_oxygen_ids_intact(self):
        page = self._page()
        for ident in ("adsRoot", "btnAdsPickRoot", "btnAdsSaveConfig", "btnAdsScan",
                      "adsStatus", "adsScanSummary", "adsOverwrite", "btnAdsStart",
                      "btnAdsStop", "btnAdsOpenExcel", "btnAdsOpenRoot", "adsProgress",
                      "adsProgressBar", "adsCurrent", "adsResultBody", "adsEnergyBody",
                      "adsEadsStatus"):
            self.assertEqual(page.count('id="%s"' % ident), 1, ident)

    def test_oxygen_content_still_inside_first_block(self):
        page = self._page()
        first_start = page.index('class="info-card" style="margin-top:12px" open')
        first_end = page.index("</details>", first_start)
        first = page[first_start:first_end]
        self.assertIn('id="adsRoot"', first)
        self.assertIn('id="adsResultBody"', first)
        self.assertIn('id="adsEnergyBody"', first)


class TestV159JsAndVersion(unittest.TestCase):
    def test_js_unchanged_hooks(self):
        self.assertIn("function initAdsorption", JS)
        self.assertIn("adsorption_status", JS)

    def test_version_bumped(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertTrue(OrcaAppAPI(td).get_app_info()["version"].startswith("1.84"))
        self.assertIn('"version": "1.84', API_SRC)
        self.assertIn("AdsorptionRenameAndFold", API_SRC)


if __name__ == "__main__":
    unittest.main()
