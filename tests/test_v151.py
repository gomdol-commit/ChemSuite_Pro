"""v1.51: orbital cube -> BMP batch rendering (bundled VMD + Tachyon).

Covers ASCII Tcl script generation (inlined showorb.vmd + VMDrender.txt +
fixed viewpoint), scanning orb*.cub under NTO stages, tachyon CLI args,
skip/overwrite, success decided by a genuine BMP signature, temp-ASCII
workdir isolation, batch summaries, tool resolution, API/config wiring,
and the version string.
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
    vmd_render_normalize_stages, vmd_render_scan,
    vmd_render_build_tcl_script, vmd_render_tachyon_command,
    vmd_render_resolve_tools, vmd_render_one, vmd_render_batch,
    VMD_RENDER_DIR_NAME, VMD_RENDER_ISOVAL, VMD_RENDER_RES,
    VMD_RENDER_AASAMPLES,
)


def make_tree(root: Path, stages=("S1优化", "T1优化")):
    """Create two molecules per stage with one HOMO/LUMO pair each."""
    for stage in stages:
        for name, numbers in (("molA", (42, 43)), ("molB", (33, 34))):
            folder = root / stage / name
            folder.mkdir(parents=True, exist_ok=True)
            for n in numbers:
                (folder / f"orb{n:06d}.cub").write_bytes(b"CUB" + bytes(20))


class StageAndScanTests(unittest.TestCase):
    def test_normalize_stages(self):
        self.assertEqual(vmd_render_normalize_stages(None), ["s1", "t1"])
        self.assertEqual(vmd_render_normalize_stages("t1"), ["t1"])
        self.assertEqual(vmd_render_normalize_stages(["bad", "s1", "s1"]), ["s1"])

    def test_constants(self):
        self.assertEqual(VMD_RENDER_DIR_NAME, "轨道BMP渲染")
        self.assertEqual(VMD_RENDER_ISOVAL, "0.05")
        self.assertEqual(VMD_RENDER_RES, "2048 1536")
        self.assertEqual(VMD_RENDER_AASAMPLES, "24")

    def test_scan_tree(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root)
            result = vmd_render_scan(root)
            self.assertTrue(result["success"])
            self.assertEqual(result["count"], 4)
            total = sum(len(m["cubes"]) for m in result["molecules"])
            self.assertEqual(total, 8)
            first = result["molecules"][0]
            self.assertEqual(first["stage"], "s1")
            self.assertEqual([c["number"] for c in first["cubes"]], [42, 43])
            self.assertFalse(first["cubes"][0]["bmp_exists"])

    def test_scan_existing_bmp(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root, stages=("S1优化",))
            bmp = root / "S1优化" / "molA" / "orb000042.bmp"
            bmp.write_bytes(b"BM" + bytes(50))
            result = vmd_render_scan(root, ["s1"])
            cubes = result["molecules"][0]["cubes"]
            self.assertTrue(cubes[0]["bmp_exists"])
            self.assertFalse(cubes[1]["bmp_exists"])

    def test_scan_missing_root(self):
        result = vmd_render_scan("")
        self.assertFalse(result["success"])
        self.assertIn("不存在", result["error"])

    def test_scan_stage_status(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "T1优化").mkdir()
            result = vmd_render_scan(root)
            status = {s["stage"]: s for s in result["stage_status"]}
            self.assertFalse(status["s1"]["exists"])
            self.assertTrue(status["t1"]["exists"])
            self.assertEqual(status["t1"]["count"], 0)


class ScriptTests(unittest.TestCase):
    def test_script_is_ascii_and_complete(self):
        script = vmd_render_build_tcl_script(42)
        self.assertTrue(script.isascii())
        self.assertIn("mol new orb000042.cub", script)
        self.assertIn("Isosurface $isoval", script)
        self.assertIn("Isosurface -$isoval", script)
        self.assertIn("mol modcolor 1 top ColorID 12", script)
        self.assertIn("mol modcolor 2 top ColorID 22", script)
        self.assertIn("render Tachyon vmdscene.dat", script)
        self.assertIn("quit", script)

    def test_script_fixed_viewpoint(self):
        script = vmd_render_build_tcl_script(42, rotate_x="30", rotate_y="-15",
                                             scale="1.5")
        self.assertIn("rotate x by 30", script)
        self.assertIn("rotate y by -15", script)
        self.assertIn("scale by 1.5", script)

    def test_script_sanitizes_bad_numbers(self):
        script = vmd_render_build_tcl_script(42, isoval="bad", rotate_x="",
                                             scale="junk")
        self.assertIn("set isoval 0.05", script)
        self.assertIn("rotate x by 20", script)
        self.assertIn("scale by 1.3", script)

    def test_tachyon_command(self):
        cmd = vmd_render_tachyon_command("tachyon_WIN32.exe")
        self.assertEqual(cmd[0], "tachyon_WIN32.exe")
        self.assertEqual(cmd[1], "vmdscene.dat")
        self.assertIn("-aasamples", cmd)
        self.assertIn("24", cmd)
        self.assertIn("-res", cmd)
        self.assertIn("2048", cmd)
        self.assertIn("1536", cmd)
        self.assertIn("-format", cmd)
        self.assertIn("BMP", cmd)
        self.assertIn("vmdscene.bmp", cmd)


class ToolResolutionTests(unittest.TestCase):
    def test_missing_tools(self):
        tools = vmd_render_resolve_tools("")
        self.assertEqual(tools["vmd"], "")
        self.assertEqual(tools["tachyon"], "")

    def test_override_directory(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "vmd.exe").write_bytes(b"x")
            (Path(td) / "tachyon_WIN32.exe").write_bytes(b"x")
            tools = vmd_render_resolve_tools(td)
            self.assertEqual(tools["source"], "override")
            self.assertEqual(tools["vmd"], str(Path(td) / "vmd.exe"))


class RunnerAndConversionTests(unittest.TestCase):
    @staticmethod
    def fake_runner(cmd, cwd, timeout=180):
        """Simulate VMD writing scene.dat then Tachyon writing a BMP."""
        work = Path(cwd)
        if cmd[0].endswith("vmd.exe"):
            (work / "vmdscene.dat").write_bytes(b"SCENE" + bytes(100))
        elif cmd[0].endswith("tachyon_WIN32.exe"):
            (work / "vmdscene.bmp").write_bytes(b"BM" + bytes(5000))
        return {"ok": True, "returncode": 0, "stdout": "", "stderr": "", "error": ""}

    def make_cube(self, root: Path, number=42):
        folder = root / "S1优化" / "molA"
        folder.mkdir(parents=True, exist_ok=True)
        cub = folder / f"orb{number:06d}.cub"
        cub.write_bytes(b"CUB" + bytes(100))
        return {"number": number, "cub": str(cub),
                "bmp": str(folder / f"orb{number:06d}.bmp")}

    def test_render_one_success(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cube = self.make_cube(root)
            tools = {"vmd": "fake\\vmd.exe", "tachyon": "fake\\tachyon_WIN32.exe"}
            result = vmd_render_one(cube, tools, runner=self.fake_runner)
            self.assertEqual(result["status"], "done")
            self.assertGreater(result["size"], 0)
            target = Path(cube["bmp"])
            self.assertTrue(target.is_file())
            with target.open("rb") as handle:
                self.assertEqual(handle.read(2), b"BM")

    def test_skip_existing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cube = self.make_cube(root)
            Path(cube["bmp"]).write_bytes(b"BM" + bytes(100))
            tools = {"vmd": "fake\\vmd.exe", "tachyon": "fake\\tachyon_WIN32.exe"}
            result = vmd_render_one(cube, tools, runner=self.fake_runner)
            self.assertEqual(result["status"], "skipped")

    def test_overwrite_existing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cube = self.make_cube(root)
            Path(cube["bmp"]).write_bytes(b"BM" + bytes(100))
            tools = {"vmd": "fake\\vmd.exe", "tachyon": "fake\\tachyon_WIN32.exe"}
            result = vmd_render_one(cube, tools, overwrite=True,
                                    runner=self.fake_runner)
            self.assertEqual(result["status"], "done")

    def test_temp_workdir_cleaned(self):
        import core.batch.vmd_renderer as module
        before = set(Path(tempfile.gettempdir()).glob("cs_vmdrender_*"))
        with tempfile.TemporaryDirectory() as td:
            cube = self.make_cube(Path(td))
            tools = {"vmd": "fake\\vmd.exe", "tachyon": "fake\\tachyon_WIN32.exe"}
            vmd_render_one(cube, tools, runner=self.fake_runner)
        after = set(Path(tempfile.gettempdir()).glob("cs_vmdrender_*"))
        self.assertEqual(before, after)

    def test_no_tools_fails(self):
        with tempfile.TemporaryDirectory() as td:
            cube = self.make_cube(Path(td))
            result = vmd_render_one(cube, {"vmd": "", "tachyon": ""},
                                    runner=self.fake_runner)
            self.assertEqual(result["status"], "failed")
            self.assertIn("VMD", result["reason"])

    def test_invalid_bmp_fails(self):
        def bad_runner(cmd, cwd, timeout=180):
            work = Path(cwd)
            if cmd[0].endswith("vmd.exe"):
                (work / "vmdscene.dat").write_bytes(b"SCENE")
            else:
                (work / "vmdscene.bmp").write_bytes(b"NOTABMP" + bytes(100))
            return {"ok": True, "returncode": 0, "stdout": ""}

        with tempfile.TemporaryDirectory() as td:
            cube = self.make_cube(Path(td))
            tools = {"vmd": "fake\\vmd.exe", "tachyon": "fake\\tachyon_WIN32.exe"}
            result = vmd_render_one(cube, tools, runner=bad_runner)
            self.assertEqual(result["status"], "failed")
            self.assertIn("BMP", result["reason"])

    def test_batch_summary(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root, stages=("S1优化", "T1优化"))
            scanned = vmd_render_scan(root)
            tools = {"vmd": "fake\\vmd.exe", "tachyon": "fake\\tachyon_WIN32.exe"}
            summary = vmd_render_batch(scanned, tools, concurrency=2,
                                       runner=self.fake_runner)
            self.assertEqual(summary["total"], 8)
            self.assertEqual(summary["done"], 8)
            self.assertEqual(summary["failed"], 0)
            self.assertEqual(len(summary["results"]), 8)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = OrcaAppAPI(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_config(self):
        config = self.api.vmd_render_config()
        self.assertTrue(config["success"])
        self.assertEqual(config["stages"], ["s1", "t1"])
        self.assertEqual(config["res"], VMD_RENDER_RES)
        self.assertEqual(config["concurrency"], 2)
        self.assertFalse(config["overwrite"])

    def test_save_config(self):
        result = self.api.vmd_render_save_config(
            stages=["s1"], isoval="0.04", concurrency=5,
            overwrite=True, timeout=240,
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["stages"], ["s1"])
        config = self.api.vmd_render_config()
        self.assertEqual(config["isoval"], "0.04")
        self.assertEqual(config["concurrency"], 5)
        self.assertTrue(config["overwrite"])
        self.assertEqual(config["timeout"], 240)

    def test_scan_uses_nto_root(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_tree(root, stages=("S1优化",))
            result = self.api.vmd_render_scan(str(root), ["s1"])
            self.assertEqual(result["count"], 2)

    def test_last(self):
        result = self.api.vmd_render_last()
        self.assertTrue(result["success"])
        self.assertEqual(result["total"], 0)

    def test_version(self):
        version = self.api.get_app_info()["version"]
        self.assertTrue(version.startswith("1.84"))
        self.assertIn("VmdBmpRendering", version)


if __name__ == "__main__":
    unittest.main()
