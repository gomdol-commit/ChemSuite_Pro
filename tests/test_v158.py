"""v1.58: fixed three-system oxygen adsorption workflow.

Covers path/geometry preparation, true ORCA marker checks, energy formula,
Excel content, the serial runner with fake ORCA jobs, skip behaviour, API
methods, Flask routes, the new page/nav placement, and the version string.
"""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import core.batch.adsorption as ads_module
from backend.api import OrcaAppAPI
from core.batch import (
    ADSORPTION_DEFAULT_ROOT, ADSORPTION_EXCEL_NAME, ADSORPTION_SYSTEMS,
    ADSORPTION_OPT_METHOD, ADSORPTION_SP_METHOD,
    AdsorptionRunner, adsorption_energy, adsorption_ensure_stage_inp,
    adsorption_parse_energy, adsorption_valid_bmp, adsorption_valid_gbw,
    adsorption_valid_out, render_structure_bmp, scan_adsorption,
    write_adsorption_excel,
)

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
MAIN = (ROOT / "main.py").read_text(encoding="utf-8")


def write_inp(path: Path, coords=(("C", 0, 0, 0), ("O", 1, 0, 0),
                                  ("H", 0, 1, 0))) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["! test", "%maxcore 100", "%pal nprocs 1 end",
             "* xyz 0 1"]
    for element, x, y, z in coords:
        lines.append(f"  {element}  {x}.000000  {y}.000000  {z}.000000")
    lines.append("*")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_opt_out(path: Path) -> None:
    path.write_text(
        "CARTESIAN COORDINATES (ANGSTROEM)\n"
        "  C 0.000000 0.000000 0.000000\n"
        "  O 1.000000 0.000000 0.000000\n"
        "  H 0.000000 1.000000 0.000000\n\n"
        "THE OPTIMIZATION HAS CONVERGED\n"
        "ORCA TERMINATED NORMALLY\n",
        encoding="utf-8",
    )


def write_sp_out(path: Path, energy: float = -100.5) -> None:
    path.write_text(
        f"FINAL SINGLE POINT ENERGY {energy:.9f}\n"
        "ORCA TERMINATED NORMALLY\n",
        encoding="utf-8",
    )


def write_fch(path: Path, homo: int = 3) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "Fake Gaussian fch\n"
        f" Number of alpha electrons    I  {homo}\n",
        encoding="gbk",
    )


def build_minimal_root(root: Path, precomplete: bool = True) -> None:
    """Create the three-system tree; precomplete means valid ORCA products."""
    for name in ADSORPTION_SYSTEMS:
        paths = ads_module.system_paths(root, name)
        opt, sp = Path(paths["opt"]), Path(paths["sp"])
        opt.mkdir(parents=True, exist_ok=True)
        sp.mkdir(parents=True, exist_ok=True)
        write_inp(opt / f"{name}.inp")
        if name == "CDs@尿素":
            write_inp(root / name / "CDs+尿素.inp")
        if precomplete:
            write_opt_out(opt / f"{name}.out")
            (opt / f"{name}.gbw").write_bytes(b"GBW" + bytes(20))
            (opt / f"{name}.xyz").write_text(
                "3\nfinal\nC 0.0 0.0 0.0\nO 1.0 0.0 0.0\nH 0.0 1.0 0.0\n",
                encoding="utf-8",
            )
            write_sp_out(sp / f"{name}.out", -100.0 - len(name))
            (sp / f"{name}.gbw").write_bytes(b"GBW" + bytes(20))


class FakeJob:
    def __init__(self, factory, orca_path, inp_path, out_path, extra_args, cwd):
        self.inp = Path(inp_path)
        self.out = Path(out_path)
        self.cwd = Path(cwd)
        self.state = "idle"
        self.factory = factory

    def start(self):
        self.out.parent.mkdir(parents=True, exist_ok=True)
        stage = "opt" if self.out.parent.name == "优化基态" else "sp"
        if stage == "opt":
            write_opt_out(self.out)
            self.out.with_suffix(".xyz").write_text(
                "3\nfinal\nC 0.0 0.0 0.0\nO 1.0 0.0 0.0\nH 0.0 1.0 0.0\n",
                encoding="utf-8",
            )
        else:
            # Choose energies so the formula result is exactly zero:
            # complex = base + oxygen = (-101) + (-102) = -203.
            energies = {
                "CDs@尿素": -101.0,
                "CDs@尿素+氧气": -203.0,
                "氧气": -102.0,
            }
            write_sp_out(self.out, energies[self.out.parent.parent.name])
        self.out.with_suffix(".gbw").write_bytes(b"GBW" + bytes(10))
        self.state = "finished"
        self.factory.jobs.append((stage, str(self.inp)))

    def stop(self):
        return False

    def status(self):
        return {
            "state": self.state, "normal_end": True,
            "optimization_converged": True if self.out.parent.name == "优化基态" else None,
        }


class FakeFactory:
    def __init__(self):
        self.jobs: list[tuple[str, str]] = []

    def __call__(self, *args, **kwargs):
        return FakeJob(self, *args, **kwargs)


class ConstantAndStatusTests(unittest.TestCase):
    def test_fixed_constants(self):
        self.assertEqual(ADSORPTION_DEFAULT_ROOT, r"D:\ORCA_Work\计算\氧吸附")
        self.assertEqual(ADSORPTION_SYSTEMS,
                         ("CDs@尿素", "CDs@尿素+氧气", "氧气"))
        self.assertEqual(ADSORPTION_EXCEL_NAME, "吸附能汇总.xlsx")
        self.assertIn("B3LYP", ADSORPTION_OPT_METHOD)
        self.assertIn("PBE0", ADSORPTION_SP_METHOD)
        self.assertIn("cpcm(water)", ADSORPTION_SP_METHOD)

    def test_valid_out_requires_markers(self):
        with tempfile.TemporaryDirectory() as td:
            opt = Path(td) / "opt.out"
            sp = Path(td) / "sp.out"
            opt.write_text("THE OPTIMIZATION HAS CONVERGED\n", encoding="utf-8")
            self.assertFalse(adsorption_valid_out(opt, "opt"))
            opt.write_text("THE OPTIMIZATION HAS CONVERGED\nORCA TERMINATED NORMALLY\n",
                           encoding="utf-8")
            self.assertTrue(adsorption_valid_out(opt, "opt"))
            sp.write_text("ORCA TERMINATED NORMALLY\n", encoding="utf-8")
            self.assertFalse(adsorption_valid_out(sp, "sp"))
            write_sp_out(sp)
            self.assertTrue(adsorption_valid_out(sp, "sp"))

    def test_valid_gbw_and_bmp(self):
        with tempfile.TemporaryDirectory() as td:
            gbw = Path(td) / "x.gbw"
            bmp = Path(td) / "x.bmp"
            self.assertFalse(adsorption_valid_gbw(gbw))
            gbw.write_bytes(b"GBW")
            self.assertTrue(adsorption_valid_gbw(gbw))
            self.assertFalse(adsorption_valid_bmp(bmp))
            bmp.write_bytes(b"BM" + bytes(20))
            self.assertTrue(adsorption_valid_bmp(bmp))

    def test_energy_parse_and_formula(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "a.out"
            out.write_text("FINAL SINGLE POINT ENERGY -1.0\n"
                           "FINAL SINGLE POINT ENERGY -2.5\n", encoding="utf-8")
            self.assertEqual(adsorption_parse_energy(out), -2.5)
        energies = {
            "CDs@尿素": -1883.061961310203,
            "CDs@尿素+氧气": -2033.234757009270,
            "氧气": -150.171256615200,
        }
        eads = adsorption_energy(energies)
        self.assertAlmostEqual(eads["hartree"], -0.0015390838669, places=10)
        self.assertAlmostEqual(eads["ev"], -0.0418806055672, places=8)
        self.assertAlmostEqual(eads["kcal"], -0.9657897078587, places=8)
        self.assertIsNone(adsorption_energy({**energies, "氧气": None})["hartree"])

    def test_scan_adsorption(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_minimal_root(root)
            scan = scan_adsorption(str(root))
            self.assertTrue(scan["success"])
            self.assertEqual(scan["count"], 3)
            self.assertTrue(all(m["opt_done"] and m["sp_done"] for m in scan["systems"]))
            self.assertEqual(scan["systems"][1]["name"], "CDs@尿素+氧气")
            self.assertIsNotNone(scan["systems"][0]["energy"])

    def test_scan_missing_root(self):
        result = scan_adsorption(r"D:\不存在的氧吸附目录")
        self.assertFalse(result["success"])
        self.assertIn("不存在", result["error"])


class InputPreparationTests(unittest.TestCase):
    def test_generate_opt_inp_from_root_without_touching_existing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            name = "CDs@尿素"
            source = root / name / "CDs+尿素.inp"
            write_inp(source)
            before = source.read_text(encoding="utf-8")
            result = adsorption_ensure_stage_inp(root, name, "opt", 8, 3000)
            self.assertTrue(result["generated"])
            target = Path(result["inp"])
            self.assertEqual(target.name, f"{name}.inp")
            text = target.read_text(encoding="utf-8")
            self.assertIn("B3LYP", text)
            self.assertIn("%maxcore 3000", text)
            self.assertIn("nprocs 8", text)
            self.assertIn("*xyz 0 1", text)
            self.assertEqual(source.read_text(encoding="utf-8"), before)

    def test_existing_stage_inp_never_overwritten(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            name = "氧气"
            existing = root / name / "优化基态" / "custom.inp"
            write_inp(existing)
            existing.write_text("CUSTOM\n", encoding="utf-8")
            result = adsorption_ensure_stage_inp(root, name, "opt", 4, 1000)
            self.assertFalse(result["generated"])
            self.assertEqual(result["inp"], str(existing))
            self.assertEqual(existing.read_text(encoding="utf-8"), "CUSTOM\n")

    def test_sp_uses_optimised_xyz(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            name = "CDs@尿素"
            opt = root / name / "优化基态"
            opt.mkdir(parents=True)
            write_inp(root / name / "starting.inp")
            write_inp(opt / f"{name}.inp")
            (opt / f"{name}.xyz").write_text(
                "2\nfinal\nO 9.000000 8.000000 7.000000\n"
                "H 9.500000 8.000000 7.000000\n",
                encoding="utf-8",
            )
            result = adsorption_ensure_stage_inp(root, name, "sp", 8, 2000)
            text = Path(result["inp"]).read_text(encoding="utf-8")
            self.assertIn("PBE0", text)
            self.assertIn("9.000000", text)
            self.assertIn("8.000000", text)
            self.assertIn("7.000000", text)


class ExcelTests(unittest.TestCase):
    def test_workbook_content(self):
        try:
            from openpyxl import load_workbook
        except ImportError:  # pragma: no cover - full build env has openpyxl
            self.skipTest("openpyxl not installed")
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / ADSORPTION_EXCEL_NAME
            energies = {
                "CDs@尿素": -1883.061961310203,
                "CDs@尿素+氧气": -2033.234757009270,
                "氧气": -150.171256615200,
            }
            result = write_adsorption_excel(td, energies)
            self.assertTrue(result["success"], result.get("error"))
            wb = load_workbook(str(target), data_only=True)
            ws = wb["吸附能汇总"]
            self.assertEqual([c.value for c in ws[1]], [
                "体系", "单点能(Hartree)", "Eads(Hartree)",
                "Eads(eV)", "Eads(kcal/mol)",
            ])
            self.assertEqual(ws.cell(row=2, column=1).value, "CDs@尿素")
            self.assertEqual(ws.cell(row=5, column=1).value, "吸附能")
            self.assertAlmostEqual(ws.cell(row=5, column=3).value,
                                   result["eads"]["hartree"], places=9)
            self.assertIsInstance(ws.cell(row=5, column=4).value, float)

    def test_workbook_missing_energy_shows_dash(self):
        try:
            from openpyxl import load_workbook
        except ImportError:  # pragma: no cover
            self.skipTest("openpyxl not installed")
        with tempfile.TemporaryDirectory() as td:
            result = write_adsorption_excel(td, {"CDs@尿素": -1.0})
            self.assertTrue(result["success"], result.get("error"))
            ws = load_workbook(result["path"], data_only=True)["吸附能汇总"]
            self.assertEqual(ws.cell(row=5, column=3).value, "—")


class RenderScriptTests(unittest.TestCase):
    def test_tcl_is_ascii_structure_only(self):
        script = ads_module.build_tcl_script("structure.cub", "90", "0", "1.3")
        self.assertTrue(script.isascii())
        self.assertIn("mol new structure.cub", script)
        self.assertIn("mol modstyle 0 top CPK", script)
        self.assertIn("color Name C tan", script)
        self.assertIn("display projection Orthographic", script)
        self.assertIn("rotate x by 90", script)
        self.assertNotIn("Isosurface", script)

    def test_render_skip_and_fake_runner(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            cub = work / "orb000003.cub"
            cub.write_bytes(b"CUB" + bytes(50))
            target = work / "mol.bmp"
            calls = []

            def fake_runner(cmd, cwd, timeout=180):
                calls.append((cmd, cwd))
                folder = Path(cwd)
                if cmd[1] == "-e":
                    (folder / "vmdscene.dat").write_bytes(b"SCENE")
                else:
                    (folder / "vmdscene.bmp").write_bytes(b"BM" + bytes(50))
                return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}

            tools = {"vmd": "vmd.exe", "tachyon": "tachyon.exe"}
            result = render_structure_bmp(cub, target, tools, runner=fake_runner)
            self.assertEqual(result["status"], "done")
            self.assertEqual(len(calls), 2)
            skipped = render_structure_bmp(cub, target, tools, runner=fake_runner)
            self.assertEqual(skipped["status"], "skipped")
            self.assertEqual(len(calls), 2)


class RunnerTests(unittest.TestCase):
    def test_serial_runner_completes_all_three(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            build_minimal_root(root, precomplete=False)
            orca = Path(td) / "orca.exe"
            orca.write_bytes(b"ORCA")
            factory = FakeFactory()
            runner = AdsorptionRunner(job_factory=factory)

            def fake_gbw(item, converter, **kwargs):
                out = Path(item["output"])
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text("MOLDEN\n", encoding="utf-8")
                return {"status": "done", "reason": ""}

            def fake_fch(item, multiwfn, **kwargs):
                write_fch(Path(item["fch"]))
                return {"status": "done", "reason": ""}

            def fake_orb(item, multiwfn, **kwargs):
                work = Path(item["work_dir"])
                for h in range(item["homo"], item["homo"] + 2):
                    (work / f"orb{h:06d}.cub").write_bytes(b"CUB" + bytes(20))
                return {"status": "done", "reason": ""}

            def fake_render(cub, target, tools, **kwargs):
                Path(target).write_bytes(b"BM" + bytes(50))
                return {"status": "done", "reason": ""}

            with mock.patch.object(ads_module, "gbw_convert_one", fake_gbw), \
                 mock.patch.object(ads_module, "fch_convert_one", fake_fch), \
                 mock.patch.object(ads_module, "orb_convert_one", fake_orb), \
                 mock.patch.object(ads_module, "render_structure_bmp", fake_render), \
                 mock.patch.object(ads_module, "resolve_converter", lambda *a: "orca_2mkl"), \
                 mock.patch.object(ads_module, "resolve_multiwfn", lambda *a: "Multiwfn.exe"), \
                 mock.patch.object(ads_module, "resolve_render_tools",
                                   lambda *a: {"vmd": "vmd.exe", "tachyon": "tachyon.exe"}):
                started = runner.start(
                    root=str(root), overwrite=False, orca_path=str(orca),
                    extra_args="", nprocs=1, maxcore=100,
                )
                self.assertTrue(started["success"], started)
                deadline = time.time() + 10
                while runner.status()["running"] and time.time() < deadline:
                    time.sleep(0.05)
            status = runner.status()
            self.assertFalse(status["running"])
            self.assertEqual(status["done"], 3, status["systems"])
            self.assertEqual(status["failed"], 0)
            self.assertEqual(len(factory.jobs), 6)
            self.assertEqual(status["excel_status"], "done")
            self.assertAlmostEqual(status["eads"]["hartree"], 0.0, places=6)
            for name in ADSORPTION_SYSTEMS:
                bmp = Path(ads_module.system_paths(root, name)["draw"]) / f"{name}.bmp"
                self.assertTrue(bmp.is_file())

    def test_precomplete_run_skips_orca(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            build_minimal_root(root, precomplete=True)
            orca = Path(td) / "orca.exe"
            orca.write_bytes(b"ORCA")
            factory = FakeFactory()
            runner = AdsorptionRunner(job_factory=factory)
            with mock.patch.object(ads_module, "gbw_convert_one",
                                   lambda *a, **k: {"status": "skipped", "reason": ""}), \
                 mock.patch.object(ads_module, "fch_convert_one",
                                   lambda *a, **k: {"status": "skipped", "reason": ""}), \
                 mock.patch.object(ads_module, "orb_convert_one",
                                   lambda *a, **k: {"status": "skipped", "reason": ""}), \
                 mock.patch.object(ads_module, "render_structure_bmp",
                                   lambda *a, **k: {"status": "skipped", "reason": ""}), \
                 mock.patch.object(ads_module, "resolve_converter", lambda *a: "x"), \
                 mock.patch.object(ads_module, "resolve_multiwfn", lambda *a: "x"), \
                 mock.patch.object(ads_module, "resolve_render_tools",
                                   lambda *a: {"vmd": "x", "tachyon": "x"}):
                for name in ADSORPTION_SYSTEMS:
                    paths = ads_module.system_paths(root, name)
                    write_fch(Path(paths["opt"]) / f"{name}.fch")
                    cub = Path(paths["cub"])
                    cub.mkdir(parents=True, exist_ok=True)
                    for h in (3, 4):
                        (cub / f"orb{h:06d}.cub").write_bytes(b"CUB" + bytes(20))
                runner.start(root=str(root), orca_path=str(orca))
                deadline = time.time() + 10
                while runner.status()["running"] and time.time() < deadline:
                    time.sleep(0.05)
            self.assertEqual(len(factory.jobs), 0)
            self.assertEqual(runner.status()["done"], 3)


class ApiAndUiTests(unittest.TestCase):
    def test_api_methods_and_config(self):
        with tempfile.TemporaryDirectory() as td:
            api = OrcaAppAPI(td)
            root = Path(td) / "ads"
            build_minimal_root(root)
            config = api.adsorption_config(str(root))
            self.assertTrue(config["success"])
            self.assertEqual(config["systems"], list(ADSORPTION_SYSTEMS))
            self.assertEqual(config["nprocs"], 8)
            self.assertEqual(config["maxcore"], 3000)
            saved = api.adsorption_save_config(str(root), True)
            self.assertTrue(saved["success"])
            self.assertTrue(api.cfg["adsorption_overwrite"])
            scan = api.adsorption_scan(str(root))
            self.assertEqual(scan["count"], 3)
            self.assertTrue(api.adsorption_status()["success"])

    def test_api_mutex_includes_adsorption(self):
        with tempfile.TemporaryDirectory() as td:
            api = OrcaAppAPI(td)
            api.adsorption._state["running"] = True
            self.assertIn("吸附能", api._any_batch_running())  # v1.59 rename display text

    def test_bridge_argument_order(self):
        import inspect
        import re
        for name, expected in (
            ("adsorption_config", ["root"]),
            ("adsorption_save_config", ["root", "overwrite"]),
            ("adsorption_scan", ["root"]),
            ("adsorption_start", ["root", "overwrite"]),
        ):
            params = [p for p in inspect.signature(getattr(OrcaAppAPI, name)).parameters
                      if p != "self"]
            self.assertEqual(params, expected, name)
            match = re.search(r"api\('" + name + r"',\s*\{(.*?)\}\)", JS, re.S)
            self.assertIsNotNone(match, name)
            keys = re.findall(r"(\w+)\s*:", match.group(1))
            self.assertEqual(keys[:len(params)], params, name)

    def test_flask_routes_exist(self):
        import re
        routes = set(re.findall(r'@app\.route\("/api/(\w+)"', MAIN))
        calls = set(re.findall(r"\bapi\('(\w+)'", JS))
        for name in ("adsorption_config", "adsorption_save_config",
                     "adsorption_scan", "adsorption_start", "adsorption_status",
                     "adsorption_stop", "adsorption_open_excel"):
            self.assertIn(name, routes)
            self.assertIn(name, calls)

    def test_page_and_nav_placement(self):
        self.assertIn('data-page="adsorption"', HTML)
        self.assertIn('id="page-adsorption"', HTML)
        vmd = HTML.index('id="page-vmd"')
        ads = HTML.index('id="page-adsorption"')
        results = HTML.index('id="page-results"')
        self.assertLess(vmd, ads)
        self.assertLess(ads, results)
        for element_id in (
            "adsRoot", "btnAdsPickRoot", "btnAdsSaveConfig", "btnAdsScan",
            "adsOverwrite", "btnAdsStart", "btnAdsStop", "btnAdsOpenExcel",
            "adsStatus", "adsProgress", "adsResultBody", "adsEnergyBody",
        ):
            self.assertEqual(HTML.count('id="%s"' % element_id), 1, element_id)

    def test_no_new_details_and_workflow_card(self):
        self.assertEqual(HTML.count("<details"), HTML.count("</details>"))
        self.assertEqual(HTML.count("<details"), 23)
        self.assertIn('<div class="step-card" data-page="adsorption">', HTML)
        self.assertIn('<div class="step-name">吸附能计算</div>', HTML)

    def test_version_string(self):
        self.assertIn('"version": "1.84', (ROOT / "backend" / "api.py").read_text(
            encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
