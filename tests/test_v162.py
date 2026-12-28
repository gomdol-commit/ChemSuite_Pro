"""v1.62: fix double-bound navigation causing two identical file dialogs.

Root cause: every .nav-tab button also carries data-page, and app.js bound
click handlers to both '.nav-tab' and '[data-page]', so one nav click called
go() twice.  initEsp() only guarded its config load, not its addEventListener
calls, so the ESP page's "browse" button stacked two handlers and opened two
identical file dialogs.

Covers:
  - nav binding excludes .nav-tab; homepage step-cards still bound
  - initEsp has an overall early-return guard before any addEventListener
  - no duplicate binding selector remains
  - version bumped to 1.62 with DoubleBindFix tag
  - full-suite structure (details / page-esp) still intact
"""
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI  # noqa: E402

JS = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")


class DoubleBindFixTests(unittest.TestCase):
    def test_nav_binding_excludes_nav_tab(self):
        # The generic [data-page] binding must skip .nav-tab, which is
        # already bound by the dedicated .nav-tab loop.
        # v1.67: the dedicated loop is now .nav-tab[data-page] (dropdown
        # parent has no data-page). The anti-double-bind rule is unchanged.
        self.assertIn("querySelectorAll('.nav-tab[data-page]')", JS)
        self.assertIn("querySelectorAll('[data-page]:not(.nav-tab)')", JS)
        self.assertNotIn("querySelectorAll('[data-page]')", JS)

    def test_homepage_cards_still_bound(self):
        # The non-nav selector still binds the 7 homepage step-cards.
        cards = re.findall(r'class="step-card" data-page=', HTML)
        self.assertEqual(len(cards), 7)
        self.assertIn("[data-page]:not(.nav-tab)", JS)

    def test_initesp_early_return(self):
        fn = re.search(r"function initEsp\(\) \{(.*?)\n  \}", JS, re.S).group(1)
        # Guard must appear before the first addEventListener in the function.
        guard = fn.index("if (espState.initialized) return;")
        first_bind = fn.index("addEventListener")
        self.assertLess(guard, first_bind)
        self.assertIn("espState.initialized = true;", fn)

    def test_no_navtab_data_page_double_count(self):
        # Sanity: every nav tab has data-page, so excluding them is necessary.
        navtabs = re.findall(r'class="nav-tab[^"]*"[^>]*?data-page="([^"]+)"', HTML)
        self.assertEqual(len(navtabs), 15)   # v1.83: + 光谱计算
        self.assertEqual(len(set(navtabs)), 15)

    def test_page_esp_intact(self):
        self.assertIn('id="page-esp"', HTML)
        self.assertEqual(HTML.count("<details"), HTML.count("</details>"))
        self.assertEqual(HTML.count("<details"), 23)


class VersionTests(unittest.TestCase):
    def test_version_bumped(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("DoubleBindFix", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
