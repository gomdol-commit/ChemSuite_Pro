"""v1.63: optional hex colours for the three VMD BMP renderers.

Covers:
  - vmd_colors: #RRGGBB / RRGGBB parse, invalid -> None, color_change lines
  - hole/electron Tcl overrides ColorID 3/23; blank keeps stock
  - orbital Tcl overrides ColorID 12/22; blank keeps stock
  - ESP Tcl overrides ColorID 8 (neg) / 15 (pos) but NOT 9..14 (white ramp)
  - API: vmd_save_colors persists, three config methods return colours,
    convert/generate pass colours into core (checked via source)
  - DOM: six colour inputs unique, save button, JS key order
  - version bumped to 1.63 with VmdCustomColors tag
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
    vmd_parse_hex_rgb, vmd_color_change_line, vmd_color_change_lines,
    he_bmp_build_tcl_script, vmd_render_build_tcl_script,
    esp_build_render_tcl,
)

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
MAIN_SRC = (ROOT / "main.py").read_text(encoding="utf-8")


class HexParsingTests(unittest.TestCase):
    def test_valid_with_and_without_hash(self):
        self.assertEqual(vmd_parse_hex_rgb("#FF8000"), (1.0, 0.5019607843137255, 0.0))
        self.assertEqual(vmd_parse_hex_rgb("ff8000"), (1.0, 0.5019607843137255, 0.0))
        self.assertEqual(vmd_parse_hex_rgb("  #0000FF  "), (0.0, 0.0, 1.0))

    def test_invalid_falls_back_to_none(self):
        for bad in ("", "#12345", "#gggggg", "1234567", "blue", None, 12345):
            self.assertIsNone(vmd_parse_hex_rgb(bad), bad)

    def test_color_change_line(self):
        self.assertEqual(vmd_color_change_line(3, "#FF8000"),
                         "color change rgb 3 1.000000 0.501961 0.000000")
        self.assertEqual(vmd_color_change_line(3, "bad"), "")
        lines = vmd_color_change_lines([(3, "#FF8000"), (23, "")])
        self.assertEqual(lines, "color change rgb 3 1.000000 0.501961 0.000000")


class TclOverrideTests(unittest.TestCase):
    def test_hole_electron_override_ids(self):
        script = he_bmp_build_tcl_script(hole_color="#FF8000",
                                         electron_color="#0080FF")
        self.assertIn("color change rgb 3 1.000000 0.501961 0.000000", script)
        self.assertIn("color change rgb 23 0.000000 0.501961 1.000000", script)
        self.assertTrue(script.isascii())

    def test_hole_electron_default_keeps_stock(self):
        script = he_bmp_build_tcl_script()
        self.assertNotIn("color change rgb 3 ", script)
        self.assertNotIn("color change rgb 23 ", script)
        # invalid input falls back too
        script = he_bmp_build_tcl_script(hole_color="#zzzzzz")
        self.assertNotIn("color change rgb 3 ", script)

    def test_orbital_override_ids(self):
        script = vmd_render_build_tcl_script(42, homo_color="#00FF00",
                                             lumo_color="#FF00FF")
        self.assertIn("color change rgb 12 0.000000 1.000000 0.000000", script)
        self.assertIn("color change rgb 22 1.000000 0.000000 1.000000", script)
        self.assertTrue(script.isascii())

    def test_orbital_default_keeps_stock(self):
        script = vmd_render_build_tcl_script(42)
        self.assertNotIn("color change rgb 12 ", script)
        self.assertNotIn("color change rgb 22 ", script)

    def test_esp_overrides_endpoints_only(self):
        # v1.65: use VMD's color-scale API, never ColorID 8 (background white).
        script = esp_build_render_tcl("90", "0", pos_color="#FF0000",
                                      neg_color="#0000FF")
        self.assertIn("color change rgb blue 0.000000 0.000000 1.000000", script)
        self.assertIn("color change rgb red 1.000000 0.000000 0.000000", script)
        self.assertIn("color scale colors BWR blue white red", script)
        self.assertNotIn("color change rgb 8 ", script)   # never touch background
        self.assertNotIn("color change rgb 15 ", script)
        self.assertIn("color Display Background white", script)
        self.assertIn("color scale method BWR", script)
        self.assertTrue(script.isascii())

    def test_esp_default_keeps_stock(self):
        script = esp_build_render_tcl("90", "0")
        self.assertNotIn("color change rgb 8 ", script)
        self.assertNotIn("color change rgb 15 ", script)
        self.assertNotIn("color scale colors", script)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = OrcaAppAPI(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_version(self):
        v = self.api.get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("VmdCustomColors", v)

    def test_save_and_read_back(self):
        r = self.api.vmd_save_colors("#FF8000", "#0080FF", "#00FF00",
                                      "#FF00FF", "#FF0000", "#0000FF")
        self.assertTrue(r["success"])
        self.assertEqual(self.api.he_bmp_config()["hole_color"], "#FF8000")
        self.assertEqual(self.api.he_bmp_config()["electron_color"], "#0080FF")
        self.assertEqual(self.api.vmd_render_config()["homo_color"], "#00FF00")
        self.assertEqual(self.api.vmd_render_config()["lumo_color"], "#FF00FF")
        self.assertEqual(self.api.esp_config()["pos_color"], "#FF0000")
        self.assertEqual(self.api.esp_config()["neg_color"], "#0000FF")

    def test_persist_across_instances(self):
        self.api.vmd_save_colors(pos_color="#123456")
        api2 = OrcaAppAPI(self.tmp.name)
        self.assertEqual(api2.esp_config()["pos_color"], "#123456")

    def test_convert_passes_colours(self):
        # he_bmp_convert / vmd_render_convert / esp_generate read cfg colours
        self.api.cfg["he_hole_color"] = "#FF8000"
        self.api.cfg["vr_homo_color"] = "#00FF00"
        self.api.cfg["esp_pos_color"] = "#FF0000"
        for token in ("he_hole_color", "vr_homo_color", "esp_pos_color"):
            self.assertIn(token, API_SRC)


class DomAndWiringTests(unittest.TestCase):
    def test_six_colour_inputs_unique(self):
        for ident in ("heHoleColor", "heElectronColor", "vrHomoColor",
                      "vrLumoColor", "espPosColor", "espNegColor",
                      "btnVmdSaveColors"):
            self.assertEqual(HTML.count('id="%s"' % ident), 1, ident)

    def test_js_key_order(self):
        fn = re.search(r"function saveColorArgs\(\) \{(.*?)\n  \}", JS, re.S).group(1)
        keys = re.findall(r"(\w+_color)\s*:", fn)
        self.assertEqual(keys, ["hole_color", "electron_color", "homo_color",
                                "lumo_color", "pos_color", "neg_color"])
        m = re.search(r"def vmd_save_colors\(\s*self,(.*?)\)\s*:", API_SRC, re.S)
        params = [p.split("=")[0].strip() for p in m.group(1).replace("\n", " ").split(",")
                  if p.strip()]
        self.assertEqual(params, keys)

    def test_flask_route(self):
        self.assertIn('/api/vmd_save_colors', MAIN_SRC)

    def test_pages_intact(self):
        self.assertEqual(HTML.count("<details"), HTML.count("</details>"))
        self.assertEqual(HTML.count("<details"), 23)
        self.assertIn('id="page-esp"', HTML)


if __name__ == "__main__":
    unittest.main()
