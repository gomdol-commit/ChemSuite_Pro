"""v1.65: fix ESP custom colour repainting the background instead of the surface.

Root cause: v1.63 overwrote ColorID 8/15, but ColorID 8 is VMD's white
background, so a custom negative colour recoloured the *background* while
the BWR isosurface stayed stock.  Correct API: redefine built-in colour
names ``blue``/``red`` via ``color change rgb`` then apply them with
``color scale colors BWR blue white red``.

Covers:
  - ESP Tcl never touches ColorID 8/15; background white stays first
  - custom colours redefine blue/red names and set the BWR scale
  - one-sided colour only redefines that one endpoint
  - blank/invalid colours emit no scale command (stock BWR)
  - no duplicate lines; ASCII only
  - other renderers (hole/electron, orbital) still use ColorID overrides
  - version bumped to 1.65 with EspColorScaleFix tag
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI  # noqa: E402
from core.batch import (  # noqa: E402
    esp_build_render_tcl, he_bmp_build_tcl_script,
    vmd_render_build_tcl_script,
)
API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")


class EspColorFixTests(unittest.TestCase):
    def test_no_colorid_overrides_and_background_white(self):
        script = esp_build_render_tcl("90", "0", pos_color="#FF0000",
                                      neg_color="#00FFFF")
        self.assertNotIn("color change rgb 8 ", script)
        self.assertNotIn("color change rgb 15 ", script)
        self.assertIn("color Display Background white", script)
        # background must come before the colour-scale commands
        self.assertLess(script.index("color Display Background white"),
                        script.index("color scale colors"))

    def test_both_endpoints_redefined(self):
        script = esp_build_render_tcl("90", "0", pos_color="#FF00FF",
                                      neg_color="#00FFFF")
        self.assertIn("color change rgb blue 0.000000 1.000000 1.000000", script)
        self.assertIn("color change rgb red 1.000000 0.000000 1.000000", script)
        self.assertIn("color scale colors BWR blue white red", script)
        # the middle stays literal white; background never recoloured
        self.assertIn("white", script)
        self.assertTrue(script.isascii())

    def test_one_sided_only_redefines_that_endpoint(self):
        neg_only = esp_build_render_tcl("90", "0", neg_color="#00FFFF")
        self.assertIn("color change rgb blue ", neg_only)
        self.assertNotIn("color change rgb red ", neg_only)
        self.assertIn("color scale colors BWR blue white red", neg_only)
        pos_only = esp_build_render_tcl("90", "0", pos_color="#FF00FF")
        self.assertNotIn("color change rgb blue ", pos_only)
        self.assertIn("color change rgb red ", pos_only)

    def test_blank_and_invalid_keep_stock(self):
        for kw in ({}, {"neg_color": ""}, {"pos_color": "bad"},
                   {"neg_color": "#gggggg"}):
            script = esp_build_render_tcl("90", "0", **kw)
            self.assertNotIn("color scale colors", script, kw)
            self.assertNotIn("color change rgb blue ", script, kw)
            self.assertNotIn("color change rgb red ", script, kw)
            self.assertIn("color scale method BWR", script, kw)

    def test_no_duplicate_lines(self):
        script = esp_build_render_tcl("90", "0", pos_color="#FF0000",
                                      neg_color="#00FFFF")
        self.assertEqual(script.count("display projection Orthographic"), 1)
        self.assertEqual(script.count("color scale colors"), 1)

    def test_other_renderers_unchanged(self):
        # hole/electron still use ColorID 3/23 (they were never broken)
        he = he_bmp_build_tcl_script(hole_color="#FF8000",
                                     electron_color="#0080FF")
        self.assertIn("color change rgb 3 ", he)
        self.assertIn("color change rgb 23 ", he)
        # orbital still uses ColorID 12/22
        orb = vmd_render_build_tcl_script(42, homo_color="#00FF00",
                                          lumo_color="#FF00FF")
        self.assertIn("color change rgb 12 ", orb)
        self.assertIn("color change rgb 22 ", orb)


class VersionTests(unittest.TestCase):
    def test_version_bumped(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("EspColorScaleFix", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
