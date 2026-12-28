"""v1.56: batch-render hole/electron cub pairs into one BMP per molecule.

Covers the fixed VMD/Tachyon script (Licorice + two isosurfaces, upright
view), scan/skip/overwrite, BMP signature check, temp ASCII isolation,
batch summaries, API/config wiring, UI placement inside the hole/electron
fold (reusing its root and stage boxes), and the version string.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI
from core.batch import (
    HE_BMP_ISOVAL, HE_BMP_SCALE, HE_BMP_CONCURRENCY,
    he_bmp_build_tcl_script, he_bmp_scan, he_bmp_render_one,
    he_bmp_render_batch,
)

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
MAIN = (ROOT / "main.py").read_text(encoding="utf-8")


def make_tree(root: Path, stages=("S1优化", "T1优化")):
    for stage in stages:
        for name in ("molA", "molB"):
            folder = root / stage / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "hole.cub").write_bytes(b"CUB" + bytes(100))
            (folder / "electron.cub").write_bytes(b"CUB" + bytes(100))


class ScriptTests(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(HE_BMP_ISOVAL, "0.002")
        self.assertEqual(HE_BMP_SCALE, "1.3")
        self.assertEqual(HE_BMP_CONCURRENCY, 2)

    def test_script_is_ascii_and_complete(self):
        script = he_bmp_build_tcl_script()
        self.assertTrue(script.isascii())
        self.assertIn("mol new electron.cub", script)
        self.assertIn("mol new hole.cub", script)
        self.assertIn("Mol".lower(), script.lower())
        self.assertIn("mol modstyle 0 top Licorice 0.100000", script)
        self.assertIn("mol modcolor 0 top Name", script)
        self.assertIn("mol modstyle 1 top Isosurface 0.002 0 0 0 1 1", script)
        self.assertIn("mol modcolor 1 top ColorID 23", script)
        self.assertIn("mol modcolor 1 top ColorID 3", script)
        self.assertIn("mol modmaterial 1 top Translucent", script)
        self.assertIn("color Display Background white", script)
        self.assertIn("display projection Orthographic", script)
        self.assertIn("display depthcue off", script)
        self.assertIn("display rendermode GLSL", script)
        self.assertIn("axes location Off", script)
        self.assertIn("display resetview", script)
        self.assertIn("rotate x by 90", script)
        self.assertIn("scale by 1.3", script)
        self.assertIn("render Tachyon vmdscene.dat", script)
        self.assertIn("quit", script)

    def test_script_fixed_view_sanitized(self):
        script = he_bmp_build_tcl_script(isoval="bad", rotate_x="junk", scale="")
        self.assertIn("Isosurface 0.002", script)
        self.assertIn("rotate x by 90", script)
        self.assertIn("scale by 1.3", script)


class ScanAndRenderTests(unittest.TestCase):
    @staticmethod
    def fake_runner(cmd, cwd, timeout=180):
        work = Path(cwd)
        if cmd[0].endswith("vmd.exe"):
            (work / "vmdscene.dat").write_bytes(b"SCENE" + bytes(100))
        elif cmd[0].endswith("tachyon_WIN32.exe"):
            (work / "vmdscene.bmp").write_bytes(b"BM" + bytes(5000))
        return {"ok": True, "returncode": 0, "stdout": "", "stderr": "", "error": ""}

    def test_scan_tree(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root)
            result = he_bmp_scan(root)
            self.assertTrue(result["success"])
            self.assertEqual(result["count"], 4)
            self.assertEqual(result["existing"], 0)
            item = result["molecules"][0]
            self.assertEqual(Path(item["bmp"]).name, "molA.bmp")
            self.assertFalse(item["bmp_exists"])

    def test_scan_existing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root, stages=("S1优化",))
            (root / "S1优化" / "molA" / "molA.bmp").write_bytes(b"BM" + bytes(50))
            result = he_bmp_scan(root, ["s1"])
            self.assertEqual(result["existing"], 1)
            by_name = {m["name"]: m for m in result["molecules"]}
            self.assertTrue(by_name["molA"]["bmp_exists"])
            self.assertFalse(by_name["molB"]["bmp_exists"])

    def test_scan_missing_root(self):
        result = he_bmp_scan("")
        self.assertFalse(result["success"])
        self.assertIn("不存在", result["error"])

    def test_render_one_success(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root, stages=("S1优化",))
            item = he_bmp_scan(root, ["s1"])["molecules"][0]
            tools = {"vmd": "fake\\vmd.exe", "tachyon": "fake\\tachyon_WIN32.exe"}
            result = he_bmp_render_one(item, tools, runner=self.fake_runner)
            self.assertEqual(result["status"], "done")
            target = Path(item["bmp"])
            self.assertTrue(target.is_file())
            with target.open("rb") as handle:
                self.assertEqual(handle.read(2), b"BM")

    def test_skip_and_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root, stages=("S1优化",))
            item = he_bmp_scan(root, ["s1"])["molecules"][0]
            Path(item["bmp"]).write_bytes(b"BM" + bytes(100))
            tools = {"vmd": "fake\\vmd.exe", "tachyon": "fake\\tachyon_WIN32.exe"}
            self.assertEqual(he_bmp_render_one(item, tools, runner=self.fake_runner)["status"], "skipped")
            self.assertEqual(he_bmp_render_one(item, tools, overwrite=True,
                                               runner=self.fake_runner)["status"], "done")

    def test_invalid_bmp_rejected(self):
        def bad_runner(cmd, cwd, timeout=180):
            work = Path(cwd)
            if cmd[0].endswith("vmd.exe"):
                (work / "vmdscene.dat").write_bytes(b"SCENE")
            else:
                (work / "vmdscene.bmp").write_bytes(b"NOPE" + bytes(100))
            return {"ok": True, "stdout": ""}

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root, stages=("S1优化",))
            item = he_bmp_scan(root, ["s1"])["molecules"][0]
            tools = {"vmd": "fake\\vmd.exe", "tachyon": "fake\\tachyon_WIN32.exe"}
            result = he_bmp_render_one(item, tools, runner=bad_runner)
            self.assertEqual(result["status"], "failed")
            self.assertIn("BMP", result["reason"])

    def test_temp_workdir_cleaned(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root, stages=("S1优化",))
            item = he_bmp_scan(root, ["s1"])["molecules"][0]
            tools = {"vmd": "fake\\vmd.exe", "tachyon": "fake\\tachyon_WIN32.exe"}
            he_bmp_render_one(item, tools, runner=self.fake_runner)
        self.assertFalse(list(Path(tempfile.gettempdir()).glob("cs_hebrender_*")))

    def test_batch_summary(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root)
            scanned = he_bmp_scan(root)
            tools = {"vmd": "fake\\vmd.exe", "tachyon": "fake\\tachyon_WIN32.exe"}
            summary = he_bmp_render_batch(scanned, tools, runner=self.fake_runner)
            self.assertEqual(summary["total"], 4)
            self.assertEqual(summary["done"], 4)
            self.assertEqual(summary["failed"], 0)


class ApiAndUiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = OrcaAppAPI(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_api_config(self):
        config = self.api.he_bmp_config()
        self.assertTrue(config["success"])
        self.assertEqual(config["isoval"], "0.002")
        self.assertEqual(config["concurrency"], 2)
        self.assertFalse(config["overwrite"])

    def test_api_scan_and_last(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root, stages=("S1优化",))
            scanned = self.api.he_bmp_scan(str(root), ["s1"])
            self.assertEqual(scanned["count"], 2)
            self.assertTrue(self.api.he_bmp_last()["success"])

    def test_api_convert_reports_scan(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root, stages=("S1优化",))
            result = self.api.he_bmp_convert(str(root), ["s1"])
            # no VMD tools in source tree -> explicit failure, not a crash
            self.assertFalse(result["success"])
            self.assertIn("VMD", result["error"])

    def test_ui_inside_he_fold(self):
        start = HTML.index('id="page-vmd"')
        end = HTML.index("<!-- RESULTS (v1.28) -->")
        page = HTML[start:end]
        summary = "<summary>空穴电子分析（内置 VMD，S1 与 T1）</summary>"
        fold = page[page.index(summary):page.index("</details>", page.index(summary))]
        heading = "<span>批量生成空穴电子 BMP</span>"
        self.assertEqual(page.count(heading), 1)
        self.assertIn(heading, fold)
        self.assertLess(fold.index('id="vmdResultBody"'), fold.index(heading))
        for element_id in (
            "heBmpStatus", "heBmpOverwrite", "btnHeBmpScan", "btnHeBmpConvert",
            "btnHeBmpOpenOutput", "heBmpScanSummary", "heBmpConvertStatus",
            "heBmpResultBody",
        ):
            self.assertEqual(HTML.count('id="%s"' % element_id), 1, element_id)
            self.assertIn('id="%s"' % element_id, fold, element_id)
        # no new path or stage controls: only the existing ones are reused
        self.assertNotIn("id=\"heBmpRoot\"", HTML)
        self.assertNotIn("he-bmp-stage", HTML)

    def test_js_binding(self):
        self.assertIn("function loadHeBmpConfig", JS)
        self.assertIn("function refreshHeBmpLast", JS)
        self.assertIn("he_bmp_convert", JS)
        self.assertIn("btnHeBmpConvert", JS)

    def test_flask_routes(self):
        for name in ("he_bmp_config", "he_bmp_scan", "he_bmp_convert", "he_bmp_last"):
            self.assertIn('/api/' + name, MAIN)

    def test_version(self):
        version = self.api.get_app_info()["version"]
        self.assertTrue(version.startswith("1.84"), version)
        self.assertIn("HoleElectronBmpRendering", version)


if __name__ == "__main__":
    unittest.main(verbosity=2)
