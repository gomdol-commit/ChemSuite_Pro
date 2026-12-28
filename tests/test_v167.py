"""v1.67: group the six calculation tabs into a "计算任务" dropdown.

Covers:
  - parent button has no data-page; six nav-child buttons keep their pages
  - dropdown container has all six children in the original order
  - go() active toggle and click binding use .nav-tab[data-page]
  - v1.62 double-bind fix still intact ([data-page]:not(.nav-tab))
  - dropdown toggle: open/close, outside click, Escape, close-after-choice
  - fixed positioning computed from parent rect (avoids overflow clipping)
  - CSS for .nav-dropdown / .nav-group.open present
  - step-card homepage shortcuts still bound (7)
  - version bumped to 1.67 with NavCalcDropdown tag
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
CSS = (ROOT / "web" / "css" / "styles.css").read_text(encoding="utf-8")
API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")

PAGES = ["molgen", "s1opt", "socopt", "t1opt", "forceopt", "freqopt"]


class DropdownStructureTests(unittest.TestCase):
    def test_parent_has_no_data_page(self):
        pos = HTML.index('id="navCalcParent"')
        tag = HTML[HTML.rfind('<button', 0, pos):HTML.index('>', pos)]
        self.assertNotIn("data-page", tag)
        self.assertIn("nav-parent", tag)
        self.assertIn("aria-expanded", tag)

    def test_six_children_in_order(self):
        start = HTML.index('id="navCalcDropdown"')
        dd = HTML[start:HTML.index('</div>', start)]
        found = re.findall(r'nav-child" data-page="([^"]+)"', dd)
        self.assertEqual(found, PAGES)

    def test_all_six_pages_still_in_dom(self):
        for page in PAGES:
            self.assertIn('id="page-%s"' % page, HTML)
            self.assertIn('data-page="%s"' % page, HTML)

    def test_unique_ids(self):
        for ident in ("navCalcGroup", "navCalcParent", "navCalcDropdown"):
            self.assertEqual(HTML.count('id="%s"' % ident), 1, ident)

    def test_step_cards_intact(self):
        self.assertEqual(HTML.count('class="step-card" data-page='), 7)


class DropdownWiringTests(unittest.TestCase):
    def test_go_uses_data_page_filter(self):
        go_fn = re.search(r"function go\(page\) \{(.*?)\n  \}", JS, re.S).group(1)
        self.assertIn("querySelectorAll('.nav-tab[data-page]')", go_fn)

    def test_binding_uses_data_page_filter(self):
        self.assertIn("querySelectorAll('.nav-tab[data-page]')", JS)

    def test_double_bind_fix_intact(self):
        # v1.62: generic binding must still exclude .nav-tab
        self.assertIn("querySelectorAll('[data-page]:not(.nav-tab)')", JS)
        self.assertNotIn("querySelectorAll('[data-page]')", JS)

    def test_close_after_choice(self):
        bind = JS[JS.index("querySelectorAll('.nav-tab[data-page]')"):
                  JS.index("// v1.62:", JS.index("querySelectorAll('.nav-tab[data-page]')"))]
        self.assertIn("closeCalcDropdown()", bind)

    def test_toggle_and_outside_escape(self):
        init = JS[JS.index("function initCalcDropdown"):]
        self.assertIn("classList.toggle('open')", init)
        self.assertIn("aria-expanded", init)
        self.assertIn("contains(e.target)", init)     # outside click
        self.assertIn("e.key === 'Escape'", init)     # Escape

    def test_fixed_position_from_parent_rect(self):
        init = JS[JS.index("function initCalcDropdown"):]
        self.assertIn("getBoundingClientRect()", init)
        self.assertIn("menu.style.top", init)
        self.assertIn("menu.style.left", init)


class CssTests(unittest.TestCase):
    def test_dropdown_styles(self):
        for token in (".nav-group", ".nav-dropdown", ".nav-group.open .nav-dropdown",
                      "position: fixed", "z-index: 1000"):
            self.assertIn(token, CSS)


class VersionTests(unittest.TestCase):
    def test_version(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("NavCalcDropdown", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
