"""Tests for the retained ORCA version/hardware detection helpers.

v1.14: the early batch engine (results/sweep/search/config/archive) was
removed together with its UI, so those tests were removed as well.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.api import OrcaAppAPI
from core.batch import (
    hardware_profile, parse_orca_version_text, version_from_path,
    recommend_concurrency, reset_hardware_cache, detect_orca_version,
)


class ExtensionTests(unittest.TestCase):
    def test_hardware_profile(self):
        result = hardware_profile("")
        self.assertIn("gpu", result)
        self.assertIn("platform", result)
        self.assertIn("cpu", result)
        self.assertIn("concurrency", result)

    def test_parse_orca_banner_versions(self):
        samples = [
            ("   *  ORCA version 6.0.1  *\nCannot open input file: --version", "6.0.1"),
            ("Program Version 5.0.4\nORCA TERMINATED NORMALLY", "5.0.4"),
            ("|  ORCA 7.0  |\nerror", "7.0"),
            ("no version here", None),
        ]
        for text, expected in samples:
            self.assertEqual(parse_orca_version_text(text), expected, text)

    def test_version_from_install_path(self):
        self.assertEqual(version_from_path(r"D:\ORCA_6_0\orca.exe"), "6.0")
        self.assertEqual(version_from_path("/opt/orca-6.0.1/orca"), "6.0.1")
        self.assertEqual(version_from_path(r"C:\tools\orca.exe"), None)

    def test_detect_version_falls_back_to_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "orca_6_1"
            folder.mkdir()
            fake = folder / "orca.exe"
            fake.write_text("not a real binary", encoding="utf-8")
            reset_hardware_cache()
            result = detect_orca_version(str(fake))
            self.assertTrue(result["success"])
            self.assertEqual(result["version"], "6.1")
            self.assertTrue(result["from_path"])

    def test_detect_orca_profile_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "orca_7_0"
            folder.mkdir()
            fake = folder / "orca.exe"
            fake.write_text("stub", encoding="utf-8")
            reset_hardware_cache()
            api = OrcaAppAPI(tmp)
            result = api.detect_orca_profile(str(fake))
            self.assertTrue(result["success"])
            self.assertEqual(result["version"], "7.0")
            self.assertGreaterEqual(result["concurrency"], 1)
            self.assertIn("concurrency_reason", result)
            self.assertIn("cpu", result)
            self.assertIn("gpu", result)

    def test_recommend_concurrency_is_bounded(self):
        result = recommend_concurrency("")
        self.assertTrue(1 <= result["recommended"] <= 8)
        self.assertIsInstance(result["cores"], int)

    def test_api_version_and_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            self.assertIn("1.84", api.get_app_info()["version"])
            self.assertTrue(api.pipeline_config()["success"])
            self.assertTrue(api.molgen_presets()["success"])

    def test_no_output_folder_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            self.assertFalse((Path(tmp) / "output").exists())
            self.assertEqual(api.pipeline_state_path,
                             os.path.join(tmp, "pipeline_state.json"))

    def test_v136_cleanup_runners_have_no_failure_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            self.assertFalse(hasattr(api, "pipeline_failure_path"))
            for runner in api.cleanup_runners.values():
                self.assertFalse(hasattr(runner, "failure_log_path"))
                self.assertIn(runner.stage, ("molgen", "s1opt", "socopt",
                                             "t1opt", "forceopt", "freqopt"))

    def test_v123_global_mutex_between_pipeline_and_single_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            api.cleanup_runners["s1opt"]._set(running=True)
            blocked = api.pipeline_start(source_root=tmp)
            self.assertFalse(blocked["success"])
            self.assertIn("正在运行", blocked["error"])
            api.pipeline._set(running=True)
            blocked2 = api.cleanup_start("s1opt", tmp)
            self.assertFalse(blocked2["success"])
            self.assertIn("正在运行", blocked2["error"])

    def test_legacy_state_is_migrated(self):
        # v1.37: migration now runs in main.py before the API is constructed,
        # so it is tested at the runtime_data layer instead.
        from core.runtime_data import migrate_legacy_data

        with tempfile.TemporaryDirectory() as tmp:
            legacy = Path(tmp) / "exe"
            legacy_dir = legacy / "output"
            legacy_dir.mkdir(parents=True)
            (legacy_dir / "pipeline_state.json").write_text("{}", encoding="utf-8")
            data = Path(tmp) / "data"
            with mock.patch(
                "core.batch.cleanup_runner.move_to_recycle_bin", return_value=(True, "")
            ) as recycle:
                migrate_legacy_data(legacy, data)
            self.assertTrue((data / "pipeline_state.json").exists())
            recycle.assert_called_once_with(legacy_dir / "pipeline_state.json")

    def test_v124_cleanup_precheck_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            root = Path(tmp) / "mols"
            root.mkdir()
            (root / "only_xyz").mkdir()
            (root / "only_xyz" / "only_xyz.xyz").write_text(
                "1\ncomment\nC 0 0 0\n", encoding="utf-8"
            )
            r = api.cleanup_precheck("molgen", str(root), True)
            self.assertTrue(r["success"])
            self.assertEqual(r["stage"], "base")
            self.assertEqual(r["need_inp"], 1)
            self.assertEqual(r["molecules"]["only_xyz"]["status"], "need_inp")
            bad = api.cleanup_precheck("nope", str(root), True)
            self.assertFalse(bad["success"])


class TestDialogFallback(unittest.TestCase):
    def test_choose_folder_falls_back_on_pywebview_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            bad_window = mock.MagicMock()
            bad_window.create_file_dialog.side_effect = RuntimeError("WebView2 missing")
            api.set_window(bad_window)
            # tkinter is not bundled in this build; ensure the native fallback is used
            with mock.patch("backend.api.native_dialog.open_folder", return_value=tmp) as nat:
                result = api.choose_folder()
            self.assertTrue(result["success"])
            self.assertEqual(result["path"], tmp)
            nat.assert_called_once()

    def test_choose_orca_falls_back_on_pywebview_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            fake_exe = Path(tmp) / "orca.exe"
            fake_exe.write_text("stub", encoding="utf-8")
            bad_window = mock.MagicMock()
            bad_window.create_file_dialog.side_effect = RuntimeError("WebView2 missing")
            api.set_window(bad_window)
            with mock.patch("backend.api.native_dialog.open_file", return_value=str(fake_exe)):
                result = api.choose_orca()
            self.assertTrue(result["success"])


class TestArgOrderRegression(unittest.TestCase):
    """v1.29: pywebview passes params by Object.keys order as POSITIONAL args.

    v1.24 appended create_inp/delete_unusable before method_line/charge/
    multiplicity in the frontend opts, so the method-line string landed in
    ``multiplicity`` and int() raised ValueError -> "接口不可用".
    """

    FRONTEND_KEYS = [
        "target", "root", "maxcore_mb", "nprocs", "resume",
        "method_line", "charge", "multiplicity", "create_inp", "delete_unusable",
        "concurrency", "nroots", "iroot", "irootmult", "dosoc", "tda", "printlevel",
    ]

    def test_frontend_opts_key_order_matches_backend_signature(self):
        import inspect
        import re
        js = (Path(__file__).resolve().parents[1] / "web" / "js" / "app.js").read_text(
            encoding="utf-8")
        # Anchor on the v1.29 comment immediately above the cleanup_start opts.
        marker = "var opts = {\n        target: target,"
        pos = js.find(marker)
        self.assertGreaterEqual(pos, 0, "cleanup_start opts object not found")
        block = js[pos:js.find("};", pos)]
        keys = re.findall(r"^\s*(\w+)\s*:", block, re.M)
        self.assertEqual(keys, self.FRONTEND_KEYS, "frontend opts order drifted")

        sig = inspect.signature(OrcaAppAPI.cleanup_start)
        backend_keys = [k for k in sig.parameters if k != "self"]
        self.assertEqual(backend_keys, self.FRONTEND_KEYS,
                         "backend cleanup_start signature drifted")

    def test_positional_call_no_longer_raises_valueerror(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            exe = Path(tmp) / "orca.exe"
            exe.write_text("stub", encoding="utf-8")
            api.cfg["orca_path"] = str(exe)
            args = [api, "molgen", tmp, 2000, 1, True,
                    "! B3LYP def2-SVP Opt", 0, 1, False, False, 3]
            # Correct order: method_line is 6th (str), charge/multiplicity ints.
            with mock.patch("backend.api.CleanupRunner.start",
                            return_value={"success": True, "queued": 0}) as start:
                result = OrcaAppAPI.cleanup_start(*args)
            self.assertTrue(result["success"])
            # The critical assertion: no ValueError from int(method_line).
            # Values must land in their named slots, not shifted.
            self.assertEqual(start.call_args.kwargs["method_line"], "! B3LYP def2-SVP Opt")
            self.assertEqual(start.call_args.kwargs["charge"], 0)
            self.assertEqual(start.call_args.kwargs["multiplicity"], 1)
            self.assertFalse(start.call_args.kwargs["create_inp"])
            self.assertFalse(start.call_args.kwargs["delete_unusable"])
            self.assertEqual(start.call_args.kwargs["concurrency"], 3)

    def test_six_pages_expose_concurrency_slot_input(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "web" / "index.html").read_text(encoding="utf-8")
        js = (root / "web" / "js" / "app.js").read_text(encoding="utf-8")
        for prefix in ("mg", "s1", "soc", "t1", "force", "freq"):
            self.assertIn(f'id="{prefix}Concurrency"', html, prefix)
            self.assertIn(f"'{prefix}Concurrency'", js, prefix)
        self.assertIn("concurrency: slotsVal", js)
        self.assertIn("MonSlots", js)
        self.assertIn("slot-head", js)

    def test_detected_version_is_exposed_in_presets(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            api.cfg["detected_hardware"] = {"version": "5.0.3"}
            result = api.molgen_presets()
            self.assertEqual(result["detected_version"], "5.0.3")
            self.assertEqual(result["version"], "")  # no 5.x preset table


if __name__ == "__main__":
    unittest.main()
