"""v1.38 regression tests: pywebview positional-arg bugs, Win32 pointer
returns, spec text sync and cleanup.

v1.35 locked the order of the three excited-state APIs, but two other
front-end calls still broke under pywebview's Object.keys positional bridge:
save_stage_params (target appended last) and molgen_save_presets (whole JSON
object flattened into multiple args). Both worked in the Flask fallback, so
the browser smoke tests never caught them. These tests simulate the real
pywebview call shape.
"""

from __future__ import annotations

import ast
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI


def _js_object_keys(js: str, marker: str) -> list[str]:
    """Return the top-level keys of the object literal following `marker`."""
    idx = js.index(marker) + len(marker)
    brace = js.index("{", idx)
    depth = 0
    for i in range(brace, len(js)):
        if js[i] == "{":
            depth += 1
        elif js[i] == "}":
            depth -= 1
            if depth == 0:
                body = js[brace + 1:i]
                break
    keys = []
    level = 0
    for line in body.splitlines():
        stripped = line.strip()
        if level == 0 and ":" in stripped:
            key = stripped.split(":", 1)[0].strip().strip("'\"")
            if key.isidentifier():
                keys.append(key)
        level += line.count("{") - line.count("}")
    return keys


class PositionalBridgeTests(unittest.TestCase):
    def test_save_stage_params_frontend_target_is_first_key(self):
        """Front-end must put `target` first: backend signature starts with it."""
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        marker = "api('save_stage_params', Object.assign({ target: target }, p))"
        self.assertIn(marker, js)

    def test_save_stage_params_positional_call_succeeds(self):
        sig_src = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
        tree = ast.parse(sig_src)
        params = None
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "save_stage_params":
                params = [a.arg for a in node.args.args if a.arg != "self"]
        self.assertEqual(params[0], "target")

        with tempfile.TemporaryDirectory() as td:
            api = OrcaAppAPI(td)
            # Exact Object.keys order produced by Object.assign({target}, readStageParams())
            payload = {
                "target": "s1opt", "root": "D:/mols", "maxcore_mb": 2500,
                "nprocs": 4, "concurrency": 3, "method_line": "PBE0",
                "charge": 0, "multiplicity": 1, "nroots": 5, "iroot": 1,
                "irootmult": "singlet", "dosoc": True, "tda": False,
                "printlevel": 3,
            }
            result = api.save_stage_params(*[payload[k] for k in params])
            self.assertTrue(result["success"], result)
            self.assertEqual(api.cfg["stage_params"]["s1opt"]["root"], "D:/mols")

    def test_molgen_save_presets_frontend_wraps_data(self):
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("api('molgen_save_presets', { data: data })", js)

    def test_molgen_save_presets_positional_call_succeeds(self):
        with tempfile.TemporaryDirectory() as td:
            api = OrcaAppAPI(td)
            data = {"6": {"functionals": ["PBE0"]}, "7": {"functionals": ["wB97X"]},
                    "method_line": "PBE0 def2-SVP"}
            result = api.molgen_save_presets(data)
            self.assertTrue(result["success"], result)
            self.assertIn("PBE0", api.method_presets["6"]["functionals"])

    def test_flask_route_unwraps_presets_data(self):
        main = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('d.get("data", d)', main)

    def test_pipeline_api_params_renamed_to_mode(self):
        sig_src = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
        tree = ast.parse(sig_src)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in (
                "pipeline_preview", "pipeline_start"
            ):
                names = [a.arg for a in node.args.args]
                self.assertIn("mode", names, node.name)
                self.assertNotIn("active_stages", names, node.name)


class Win32PointerTests(unittest.TestCase):
    def test_browse_for_folder_declares_pointer_return(self):
        src = (ROOT / "core" / "native_dialog.py").read_text(encoding="utf-8")
        self.assertIn("shell.SHBrowseForFolderW.restype = c_void_p", src)
        self.assertIn("shell.SHBrowseForFolderW.argtypes = [c_void_p]", src)

    def test_open_process_declares_handle_return(self):
        src = (ROOT / "core" / "runner.py").read_text(encoding="utf-8")
        self.assertIn("k32.OpenProcess.restype = wintypes.HANDLE", src)
        self.assertIn("k32.OpenProcess.argtypes =", src)


class SpecTextTests(unittest.TestCase):
    def test_help_text_points_to_appdata_not_exe_folder(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("%APPDATA%\\ChemSuite_Pro", html)
        self.assertNotIn("都在 exe 同目录", html)
        self.assertNotIn("程序目录的", html)

    def test_audit_title_is_dynamic(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("最终检验 · 目录一致性预览", html)
        self.assertNotIn("六目录一致性预览", html)
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("最终检验 · ' + (fiveMode ? '五' : '六') + '目录一致性预览", js)
        self.assertIn("fiveMode ? '五' : '六", js)  # confirm dialog follows mode

    def test_home_desc_syncs_at_startup(self):
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function setHomeStageDesc(five)", js)
        self.assertIn("api('pipeline_config').then(function (r)", js)


class CleanupTests(unittest.TestCase):
    def test_legacy_smoke_and_selftest_json_removed(self):
        self.assertFalse((ROOT / "smoke_v132.py").exists())
        self.assertEqual(list(ROOT.glob("selftest*.json")), [])
        # build/ is a PyInstaller intermediate that is recreated on every
        # packaging run; it is not a permanent artifact to assert against.

    def test_css_dead_rule_removed(self):
        css = (ROOT / "web" / "css" / "styles.css").read_text(encoding="utf-8")
        self.assertNotIn(".res-link", css)


class VersionTests(unittest.TestCase):
    def test_version_is_138(self):
        src = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
        self.assertIn('"version": "1.84', src)
        self.assertIn("PositionalBridgeFix", src)


if __name__ == "__main__":
    unittest.main()
