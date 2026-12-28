"""v1.74: transparent app icon (white margin removed).

The old 256px icon had near-white (253,253,253) pixels filling the area
outside its rounded corners, with NO alpha channel, so Windows showed a white
square/margin around it. Fixed by flood-filling border-connected near-white
pixels to transparent and rebuilding the ICO with RGBA at 32/64/256.

Covers:
  - all three icon files exist and carry alpha (RGBA)
  - corner pixels transparent, centre opaque, for PNG and each ICO size
  - white artwork details (whale belly / ORCA text) preserved: some opaque
    near-white pixels remain INSIDE the icon
  - build.spec still points at resources/app-icon.ico
  - version bumped to 1.74 with TransparentIcon tag
"""
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI  # noqa: E402

API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
SPEC_SRC = (ROOT / "build.spec").read_text(encoding="utf-8")


class IconTests(unittest.TestCase):
    def test_files_rgba(self):
        for rel in ("resources/app-icon.png", "web/resources/app-icon.png",
                    "resources/app-icon.ico"):
            p = ROOT / rel
            self.assertTrue(p.is_file(), rel)
            with Image.open(p) as im:
                self.assertEqual(im.mode, "RGBA", rel + " mode")

    def test_png_corners_transparent_centre_opaque(self):
        with Image.open(ROOT / "resources/app-icon.png") as src:
            im = src.convert("RGBA")
        w, h = im.size
        for xy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
            self.assertEqual(im.getpixel(xy)[3], 0, "corner " + str(xy))
        self.assertEqual(im.getpixel((w // 2, h // 2))[3], 255)

    def test_ico_sizes_transparent(self):
        with Image.open(ROOT / "resources/app-icon.ico") as im:
            for sz in ((32, 32), (64, 64), (256, 256)):
                im.size = sz
                probe = im.convert("RGBA")
                self.assertEqual(probe.getpixel((0, 0))[3], 0, str(sz))
                self.assertEqual(probe.getpixel((sz[0] // 2, sz[1] // 2))[3], 255, str(sz))

    def test_inner_white_details_preserved(self):
        # Flood fill must not erase white artwork inside the rounded square.
        with Image.open(ROOT / "resources/app-icon.png") as src:
            im = src.convert("RGBA")
        w, h = im.size
        inner_white = 0
        for y in range(h // 4, 3 * h // 4):
            for x in range(w // 4, 3 * w // 4):
                r, g, b, a = im.getpixel((x, y))
                if a == 255 and r > 230 and g > 230 and b > 230:
                    inner_white += 1
        self.assertGreater(inner_white, 100, "white artwork details lost")

    def test_build_spec_points_to_new_ico(self):
        self.assertIn("icon='resources/app-icon.ico'", SPEC_SRC)


class VersionTests(unittest.TestCase):
    def test_version(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("TransparentIcon", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
