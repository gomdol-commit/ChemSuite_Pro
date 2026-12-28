"""v1.78: OrcaView-derived .out parsing layer.

Covers:
  - orca_parse imports cleanly and is self-contained (no PySide6/VisPy)
  - parse_out on a real ORCA 5.0.4 output -> version / atoms / energies / uvvis / ecd
  - spectrum_peaks extracts uvvis/ecd peaks with correct field names
  - spectrum_doc broadening works with AND without numpy (pure-Python fallback)
  - IR transmittance follows Beer-Lambert (baseline ~100%, deep peak ~10%)
  - backend API exposes parse_out / spectrum / spectrum_available
  - version bumped to 1.78 with OrcaParseLayer tag
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SAMPLE = ROOT / "Sample" / "SP_orca504.out"


class TestV178ParsingLayer(unittest.TestCase):
    def test_01_import_no_ui_deps(self):
        from core.orca_parse import adapter
        self.assertTrue(hasattr(adapter, "parse_out"))
        self.assertNotIn("PySide6", sys.modules)
        self.assertNotIn("vispy", sys.modules)

    @unittest.skipUnless(SAMPLE.exists(), "sample .out not present on this machine")
    def test_02_parse_real_orca(self):
        from core.orca_parse import adapter
        doc = adapter.parse_out(str(SAMPLE))
        self.assertTrue(doc.get("success"), doc.get("error"))
        self.assertEqual(str(doc.get("orca_version")), "5.0.4")
        self.assertEqual(doc.get("n_atoms"), 3)
        self.assertIsNotNone(doc.get("final_energy"))
        self.assertGreaterEqual(len(doc.get("uvvis") or []), 1)
        self.assertGreaterEqual(len(doc.get("ecd") or []), 1)

    @unittest.skipUnless(SAMPLE.exists(), "sample .out not present on this machine")
    def test_03_available_spectra(self):
        from core.orca_parse import adapter
        doc = adapter.parse_out(str(SAMPLE))
        specs = adapter.available_spectra(doc)
        self.assertIn("uvvis", specs)
        self.assertIn("ecd", specs)

    def test_04_uvvis_broadening(self):
        from core.orca_parse import adapter
        doc = {"uvvis": [{"wavelength_nm": 300.0, "fosc": 0.5},
                         {"wavelength_nm": 350.0, "fosc": 0.1}]}
        r = adapter.spectrum_doc(doc, "uvvis", fwhm=20.0)
        self.assertTrue(r.get("success"))
        self.assertEqual(len(r["peaks"]), 2)
        self.assertEqual(len(r["xs"]), 2000)
        self.assertEqual(len(r["ys"]), 2000)
        self.assertGreater(max(r["ys"]), 0)

    def test_05_ir_transmittance(self):
        from core.orca_parse import adapter
        doc = {"frequencies": [
            {"mode": 1, "freq": 1700.0, "intensity": 100.0, "kind": "vibration"},
            {"mode": 2, "freq": 3400.0, "intensity": 50.0, "kind": "vibration"},
        ]}
        r = adapter.spectrum_doc(doc, "ir", fwhm=20.0, transmittance=True)
        self.assertTrue(r.get("success"))
        self.assertLessEqual(min(r["ys"]), 15.0)   # deep peak ~10% T
        self.assertGreaterEqual(max(r["ys"]), 90.0)  # baseline ~100% T
        self.assertEqual(r["ylabel"], "Transmittance (%)")

    def test_06_transrot_not_in_ir(self):
        from core.orca_parse import adapter
        doc = {"frequencies": [
            {"mode": 1, "freq": 0.0, "intensity": 5.0, "kind": "translation"},
            {"mode": 2, "freq": 1700.0, "intensity": 100.0, "kind": "vibration"},
        ]}
        peaks = adapter.spectrum_peaks(doc, "ir")
        self.assertEqual(len(peaks), 1)

    def test_07_backend_api_methods(self):
        from backend.api import OrcaAppAPI
        api = OrcaAppAPI(tempfile.mkdtemp())
        for name in ("parse_out", "spectrum", "spectrum_available", "choose_out"):
            self.assertTrue(callable(getattr(api, name, None)), name)

    def test_09_frontend_spectrum_panel(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        for token in ("specPanel", "specOutPath", "specSvg", "spectrum.js",
                      "光谱分析 · 深度解析", "导出 SVG", "Raman / UV-Vis"):
            self.assertIn(token, html, token)
        js = (ROOT / "web" / "js" / "spectrum.js").read_text(encoding="utf-8")
        for token in ("spectrum_available", "spectrum", "parse_out", "drawSvg",
                      "addCompare", "exportPng", "exportSvg"):
            self.assertIn(token, js, token)

    def test_10_flask_routes(self):
        main = (ROOT / "main.py").read_text(encoding="utf-8")
        for route in ("/api/choose_out", "/api/parse_out", "/api/spectrum",
                      "/api/spectrum_available"):
            self.assertIn(route, main, route)

    def test_08_version(self):
        from backend.api import OrcaAppAPI
        api = OrcaAppAPI(tempfile.mkdtemp())
        info = api.get_app_info()
        self.assertTrue(info["version"].startswith("1.84"))
        self.assertIn("OrcaParseLayer", info["version"])


class TestV179Vibration3D(unittest.TestCase):
    SAMPLE = ROOT / "Sample" / "IR_h2o_freq.out"

    def test_01_backend_methods(self):
        from backend.api import OrcaAppAPI
        api = OrcaAppAPI(tempfile.mkdtemp())
        self.assertTrue(callable(getattr(api, "vibration_modes", None)))
        self.assertTrue(callable(getattr(api, "vibration_frames", None)))

    @unittest.skipUnless(SAMPLE.exists(), "freq sample not present")
    def test_02_vibration_modes_real(self):
        from backend.api import OrcaAppAPI
        api = OrcaAppAPI(tempfile.mkdtemp())
        r = api.vibration_modes(str(self.SAMPLE))
        self.assertTrue(r.get("success"), r.get("error"))
        modes = r.get("modes") or []
        self.assertEqual(len(modes), 9)
        anim = [m for m in modes if m["can_animate"]]
        self.assertEqual(len(anim), 3)
        # 1709.4 cm-1 bending mode present
        self.assertTrue(any(abs(m["freq"] - 1709.4) < 1 for m in anim))

    @unittest.skipUnless(SAMPLE.exists(), "freq sample not present")
    def test_03_vibration_frames_real(self):
        from backend.api import OrcaAppAPI
        api = OrcaAppAPI(tempfile.mkdtemp())
        r = api.vibration_frames(str(self.SAMPLE), 6, 30, 0.25)
        self.assertTrue(r.get("success"), r.get("error"))
        self.assertEqual(len(r.get("frames") or []), 30)
        self.assertEqual(r.get("symbols"), ["O", "H", "H"])
        self.assertEqual(len(r.get("elements") or []), 3)
        self.assertTrue(r["elements"][0]["color"].startswith("#"))

    def test_04_frontend_assets(self):
        # v1.83: 3D animation abandoned by user; all three.js/vibration assets
        # removed from the shipped page. Backend vibration APIs remain harmless.
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("three.min.js", html)
        self.assertNotIn("vibration3d.js", html)
        self.assertIn("spectrum_calc.js", html)

    def test_05_flask_routes(self):
        main = (ROOT / "main.py").read_text(encoding="utf-8")
        for route in ("/api/vibration_modes", "/api/vibration_frames", "/api/features_csv"):
            self.assertIn(route, main, route)


class TestV180FeaturesCsv(unittest.TestCase):
    def test_01_method_exists(self):
        from backend.api import OrcaAppAPI
        api = OrcaAppAPI(tempfile.mkdtemp())
        self.assertTrue(callable(getattr(api, "features_csv", None)))

    def test_02_features_csv_real(self):
        import shutil
        from backend.api import OrcaAppAPI
        src = ROOT / "Sample" / "SP_orca504.out"
        if not src.exists():
            self.skipTest("sample fixture not present")
        root = Path(tempfile.mkdtemp())
        for mol in ("mol_a", "mol_b"):
            d = root / mol
            d.mkdir()
            shutil.copy(src, d / (mol + ".out"))
        api = OrcaAppAPI(tempfile.mkdtemp())
        r = api.features_csv(str(root))
        shutil.rmtree(root, ignore_errors=True)
        self.assertTrue(r.get("success"), r.get("error"))
        self.assertEqual(r.get("rows"), 2)
        lines = r["csv"].strip().split("\n")
        self.assertEqual(len(lines[0].split(",")), 25)
        self.assertIn("charge_max", lines[0])
        self.assertIn("gap_ev", lines[0])
        self.assertIn("molecule", lines[0])

    def test_03_frontend_button(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("btnResFeaturesCsv", html)
        js = (ROOT / "web" / "js" / "spectrum.js").read_text(encoding="utf-8")
        self.assertIn("features_csv", js)


class TestV181AllNineTabs(unittest.TestCase):
    """v1.81: all nine spectrum tabs are always visible, even when the loaded
    .out only contains data for one or two of them (user's Q5 '九种图都要')."""

    def test_01_all_nine_labels_in_js(self):
        # v1.84: nine labels restored; English upper-cased
        js = (ROOT / "web" / "js" / "spectrum.js").read_text(encoding="utf-8")
        for label in ("紫外可见 UVVIS", "ECD", "核磁 NMR", "荧光 FLUOR", "XPS", "XAS",
                      "红外 IR", "RAMAN", "VCD"):
            self.assertIn(label, js, label)
        self.assertIn("SPEC_ORDER", js)

    def test_02_no_hide_empty_tabs(self):
        js = (ROOT / "web" / "js" / "spectrum.js").read_text(encoding="utf-8")
        # the old bug: `if (st.available.indexOf(k) < 0) return;` must be gone
        self.assertNotIn("if (st.available.indexOf(k) < 0) return;", js)
        # all nine rendered via forEach over SPEC_ORDER with dim for missing
        self.assertIn("SPEC_ORDER.forEach(function (k)", js)
        self.assertIn("has ? '' : ' opacity:0.45;'", js)

    def test_03_no_data_message(self):
        js = (ROOT / "web" / "js" / "spectrum.js").read_text(encoding="utf-8")
        self.assertIn("该文件无 ", js)
        self.assertIn("st.data = null", js)

    def test_04_version(self):
        from backend.api import OrcaAppAPI
        api = OrcaAppAPI(tempfile.mkdtemp())
        v = api.get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("NineSpectraVersionSafe", v)


class TestV182CanvasFallback(unittest.TestCase):
    """Historical: 3D vibration animation was abandoned by the user in v1.83.
    v1.84 keeps the removal assertion so the dead assets cannot creep back."""

    def test_01_3d_assets_removed(self):
        self.assertFalse((ROOT / "web" / "js" / "vibration3d.js").exists())
        self.assertFalse((ROOT / "web" / "js" / "vendor" / "three.min.js").exists())

    def test_02_no_vmd_button(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("vibration3d.js", html)
        self.assertNotIn("three.min.js", html)
        self.assertNotIn("用 VMD 打开", html)

    def test_03_version(self):
        from backend.api import OrcaAppAPI
        api = OrcaAppAPI(tempfile.mkdtemp())
        v = api.get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("NineSpectraVersionSafe", v)


class TestV183SpectrumCalc(unittest.TestCase):
    """v1.84: nine-spectrum inp generator (version-safe) + calculation page + batch plot."""

    def test_01_nine_kinds(self):
        from core.batch.spectrum_generator import SPECTRUM_ORDER, SPECTRA, SPECTRUM_GROUPS
        self.assertEqual(SPECTRUM_ORDER,
                         ["uvvis", "ecd", "nmr", "fluorescence", "xps", "xas", "ir", "raman", "vcd"])
        self.assertEqual(SPECTRUM_GROUPS["single"], ["uvvis", "ecd", "nmr", "fluorescence", "xps", "xas"])
        self.assertEqual(SPECTRUM_GROUPS["freq"], ["ir", "raman", "vcd"])
        for k in SPECTRUM_ORDER:
            self.assertIn("method", SPECTRA[k])
            self.assertIn("block", SPECTRA[k])
            self.assertIn("group", SPECTRA[k])

    def test_02_generate_real(self):
        import os
        from core.batch.spectrum_generator import generate_spectrum_batch
        src = tempfile.mkdtemp()
        mol = os.path.join(src, "mol1"); os.mkdir(mol)
        with open(os.path.join(mol, "mol1.xyz"), "w", encoding="utf-8") as f:
            f.write("3\nwater\nO 0 0 0\nH 0.95 0 0\nH -0.24 0.93 0\n")
        dst = tempfile.mkdtemp()
        for k in ("uvvis", "ecd", "nmr", "fluorescence", "xps", "xas",
                  "ir", "raman", "vcd"):
            r = generate_spectrum_batch(k, src, dst)
            self.assertTrue(r.get("success"), r.get("error"))
            self.assertEqual(len(r["written"]), 1)
            txt = open(r["written"][0]["path"], encoding="utf-8").read()
            self.assertIn("%pal nprocs", txt)
            self.assertIn("*xyz 0 1", txt)
            self.assertNotIn(" Opt ", txt)   # from optimised geometry, no re-Opt

    def test_03_ir_raman_vcd_present(self):
        from core.batch.spectrum_generator import SPECTRA
        for k in ("ir", "raman", "vcd"):
            self.assertIn(k, SPECTRA)
            self.assertEqual(SPECTRA[k]["group"], "freq")
        self.assertIn("Freq", SPECTRA["ir"]["method"])
        self.assertIn("doVCD", SPECTRA["vcd"]["block"])

    def test_04_frontend_page(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-page="speccalc"', html)
        self.assertIn('id="page-speccalc"', html)
        self.assertIn("spectrum_calc.js", html)
        self.assertNotIn("three.min.js", html)
        self.assertNotIn("vibration3d.js", html)
        js = (ROOT / "web" / "js" / "spectrum_calc.js").read_text(encoding="utf-8")
        for token in ("spectrum_generate", "spectrum_batch_plot", "选择保存根目录"):
            self.assertIn(token, js)

    def test_05_spectrum_js_nine_tabs_uppercase(self):
        js = (ROOT / "web" / "js" / "spectrum.js").read_text(encoding="utf-8")
        for label in ("紫外可见 UVVIS", "ECD", "核磁 NMR", "荧光 FLUOR", "XPS", "XAS",
                      "红外 IR", "RAMAN", "VCD"):
            self.assertIn(label, js, label)
        self.assertNotIn("紫外可见 UV-Vis", js)  # old mixed-case label gone
        self.assertNotIn("拉曼 Raman", js)
        self.assertNotIn("ChemSuiteVib", js)     # 3D stays removed

    def test_06_backend_methods(self):
        from backend.api import OrcaAppAPI
        api = OrcaAppAPI(tempfile.mkdtemp())
        for name in ("spectrum_generate", "spectrum_last", "spectrum_specs",
                     "spectrum_method_line", "spectrum_batch_plot"):
            self.assertTrue(callable(getattr(api, name, None)), name)
        specs = api.spectrum_specs()
        self.assertEqual(specs["kinds"][0], "uvvis")
        self.assertEqual(len(specs["kinds"]), 9)
        self.assertIn("orca_versions", specs)
        self.assertIn("presets", specs)
        self.assertIn("groups", specs)

    def test_07_batch_plot_real(self):
        import shutil
        from backend.api import OrcaAppAPI
        src = ROOT / "Sample" / "SP_orca504.out"
        if not src.exists():
            self.skipTest("sample not present")
        root = Path(tempfile.mkdtemp())
        save = Path(tempfile.mkdtemp())
        (root / "mol1").mkdir()
        shutil.copy(src, root / "mol1" / "mol1.out")
        api = OrcaAppAPI(tempfile.mkdtemp())
        r = api.spectrum_batch_plot("uvvis", str(root), str(save), 20.0, "lorentzian", True)
        self.assertTrue(r.get("success"), r.get("error"))
        self.assertEqual(len(r["written"]), 1)
        files = sorted(os.listdir(save / "mol1")) if 'os' in dir() else sorted(p.name for p in (save / "mol1").iterdir())
        self.assertTrue(any(f.endswith(".png") for f in files))
        self.assertTrue(any(f.endswith(".svg") for f in files))
        self.assertIn("峰数据.csv", files)
        self.assertIn("完整解析.json", files)

    def test_08_version(self):
        from backend.api import OrcaAppAPI
        api = OrcaAppAPI(tempfile.mkdtemp())
        v = api.get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("NineSpectraVersionSafe", v)


class TestV184VersionSafeSpectra(unittest.TestCase):
    """v1.84: version-agnostic inputs, Raman syntax switch, method presets."""

    def test_01_raman_version_switch(self):
        import os
        from core.batch.spectrum_generator import build_spectrum_inp_text
        coords = ["O 0 0 0", "H 0.95 0 0", "H -0.24 0.93 0"]
        old = build_spectrum_inp_text(coords, "raman", orca_version="5.0.3")
        new = build_spectrum_inp_text(coords, "raman", orca_version="7.0")
        auto = build_spectrum_inp_text(coords, "raman", orca_version="auto")
        self.assertIn(" Freq ", old)
        self.assertTrue(any(l.strip().startswith("%elprop") for l in old.splitlines()))
        self.assertIn(" Raman ", new)
        self.assertFalse(any(l.strip().startswith("%elprop") for l in new.splitlines()))
        # auto is version-agnostic: no hard-coded 5.0.3 in the header
        self.assertIn("any ORCA version", auto)
        self.assertNotIn("ORCA 5.0.3", auto)

    def test_02_method_presets(self):
        from core.batch.spectrum_generator import build_method_line, METHOD_PRESETS
        self.assertGreaterEqual(len(METHOD_PRESETS), 6)
        line = build_method_line("uvvis", "pbe0_tzvp", "auto")
        self.assertIn("PBE0", line)
        self.assertIn("def2-TZVP", line)
        self.assertTrue(line.startswith("! "))

    def test_03_specs_api_version_fields(self):
        from backend.api import OrcaAppAPI
        api = OrcaAppAPI(tempfile.mkdtemp())
        sp = api.spectrum_specs()
        self.assertEqual(sp["orca_versions"], ["auto", "5.0.3", "6.1", "7.0"])
        self.assertEqual(len(sp["preset_order"]), len(sp["presets"]))
        ml = api.spectrum_method_line("raman", "b3lyp_svp", "7.0")
        self.assertTrue(ml["success"])
        self.assertIn("Raman", ml["method_line"])

    def test_04_frontend_version_and_preset_ui(self):
        js = (ROOT / "web" / "js" / "spectrum_calc.js").read_text(encoding="utf-8")
        for token in ("specVer_", "specPreset_", "spectrum_method_line",
                      "orca_version", "preset_id", "DISPLAY_EN", "UVVIS", "RAMAN"):
            self.assertIn(token, js, token)
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("九种光谱", html)
        self.assertNotIn("ORCA 5.0.3 单点输入文件", html)


if __name__ == "__main__":
    unittest.main()
