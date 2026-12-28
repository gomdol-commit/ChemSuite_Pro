"""v1.37 regression tests: Win32 dialog layout, APPDATA home, failure fallback.

Earlier tests mocked the native dialog entirely, so a wrong ctypes field
width and an illegal byref assignment went unnoticed. These tests exercise
the real struct layout and the real pointer assignments.
"""

from __future__ import annotations

import ctypes
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI
from core import native_dialog as nd
from core.runtime_data import MARKER_NAME, default_data_home, migrate_legacy_data


class Win32LayoutTests(unittest.TestCase):
    def test_openfilename_has_win32_layout(self):
        cls = nd._OPENFILENAMEW
        self.assertEqual(ctypes.sizeof(cls), 152)
        self.assertEqual(cls.nFileOffset.offset, 100)
        self.assertEqual(cls.nFileExtension.offset, 102)
        self.assertEqual(cls.lpstrDefExt.offset, 104)
        fields = dict(cls._fields_)
        self.assertEqual(ctypes.sizeof(fields["nFileOffset"]), 2)
        self.assertEqual(ctypes.sizeof(fields["nFileExtension"]), 2)

    def test_no_byref_assigned_directly_to_void_p(self):
        src = (ROOT / "core" / "native_dialog.py").read_text(encoding="utf-8")
        for field in ("lpstrFile", "lpstrFileTitle", "pszDisplayName"):
            self.assertNotIn(f"{field} = byref(", src, field)
            self.assertIn(f"{field} = cast(byref(", src, field)

    def test_successful_dialog_writes_path_into_buffer(self):
        def fake_get_open(ofn):
            struct = ctypes.cast(ofn, ctypes.POINTER(nd._OPENFILENAMEW)).contents
            buf = ctypes.cast(
                struct.lpstrFile, ctypes.POINTER(ctypes.c_wchar * 32768)
            ).contents
            path = os.path.join("D:", "apps", "orca.exe")
            for i, ch in enumerate(path):
                buf[i] = ch
            return 1

        with mock.patch.object(nd, "windll") as w:
            w.user32.GetForegroundWindow.return_value = 0
            w.comdlg32.GetOpenFileNameW.side_effect = fake_get_open
            result = nd.open_file("test", file_types=[("ORCA", "*.exe")])
        self.assertEqual(result, os.path.join("D:", "apps", "orca.exe"))

    def test_real_failure_raises_instead_of_cancelling(self):
        with mock.patch.object(nd, "windll") as w, \
             mock.patch.object(nd, "_comm_dlg_error", return_value=12345):
            w.user32.GetForegroundWindow.return_value = 0
            w.comdlg32.GetOpenFileNameW.return_value = 0
            with self.assertRaises(nd.NativeDialogError):
                nd.open_file("test")

    def test_true_cancel_stays_silent(self):
        with mock.patch.object(nd, "windll") as w, \
             mock.patch.object(nd, "_comm_dlg_error", return_value=0):
            w.user32.GetForegroundWindow.return_value = 0
            w.comdlg32.GetOpenFileNameW.return_value = 0
            self.assertIsNone(nd.open_file("test"))


class RuntimeDataTests(unittest.TestCase):
    def test_default_home_uses_appdata(self):
        with mock.patch.dict(
            os.environ, {"APPDATA": os.path.join("C:", "Users", "u", "AppData", "Roaming")}
        ):
            home = default_data_home()
        self.assertEqual(
            home, os.path.join("C:", "Users", "u", "AppData", "Roaming", "ChemSuite_Pro")
        )

    def test_migration_copies_then_recycles_originals(self):
        with tempfile.TemporaryDirectory() as d:
            legacy = Path(d) / "exe"
            target = Path(d) / "data"
            (legacy / "logs").mkdir(parents=True)
            (legacy / "config.json").write_text('{"pipeline_mode": "five"}', encoding="utf-8")
            (legacy / "logs" / "run.log").write_text("hello\n", encoding="utf-8")
            with mock.patch(
                "core.batch.cleanup_runner.move_to_recycle_bin", return_value=(True, "")
            ) as recycle:
                report = migrate_legacy_data(legacy, target)
            self.assertIn("config.json", report["copied"])
            self.assertIn("logs", report["copied"])
            self.assertEqual(recycle.call_count, 2)
            self.assertEqual(
                (target / "config.json").read_text(encoding="utf-8"),
                '{"pipeline_mode": "five"}',
            )
            self.assertEqual((target / "logs" / "run.log").read_text(encoding="utf-8"), "hello\n")
            self.assertTrue((target / MARKER_NAME).exists())

    def test_migration_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            legacy, target = Path(d) / "exe", Path(d) / "data"
            legacy.mkdir()
            target.mkdir()
            (target / MARKER_NAME).write_text("done", encoding="utf-8")
            report = migrate_legacy_data(legacy, target)
            self.assertIn("already migrated", report["skipped"])
            self.assertEqual(report["copied"], [])

    def test_migration_never_overwrites_existing_data(self):
        with tempfile.TemporaryDirectory() as d:
            legacy, target = Path(d) / "exe", Path(d) / "data"
            legacy.mkdir()
            target.mkdir()
            (legacy / "config.json").write_text("legacy-long", encoding="utf-8")
            (target / "config.json").write_text("new", encoding="utf-8")
            with mock.patch(
                "core.batch.cleanup_runner.move_to_recycle_bin",
                return_value=(False, "not recycling in test"),
            ) as recycle:
                report = migrate_legacy_data(legacy, target)
            self.assertEqual((target / "config.json").read_text(encoding="utf-8"), "new")
            recycle.assert_not_called()
            self.assertTrue(report["errors"])

    def test_main_routes_runtime_data_to_data_home(self):
        src = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn("DATA_HOME = default_data_home()", src)
        self.assertIn("migrate_legacy_data(APP_HOME, DATA_HOME)", src)
        self.assertIn("OrcaAppAPI(DATA_HOME)", src)
        self.assertNotIn("OrcaAppAPI(APP_HOME)", src)


class FallbackTests(unittest.TestCase):
    def test_native_failure_falls_back_to_tkinter(self):
        api = OrcaAppAPI(tempfile.mkdtemp())
        fake_tk = mock.MagicMock()
        fake_tk.filedialog.askopenfilename.return_value = os.path.join("D:", "orca.exe")
        with mock.patch.object(nd, "open_file", side_effect=nd.NativeDialogError("boom")), \
             mock.patch.object(api, "_dialog_log"), \
             mock.patch.object(api, "_window", None), \
             mock.patch.dict(sys.modules, {"tkinter": fake_tk, "tkinter.filedialog": fake_tk.filedialog}):
            paths, cancelled = api._pick_file("test", [("ORCA", "*.exe")])
        self.assertEqual(paths, [os.path.join("D:", "orca.exe")])
        self.assertFalse(cancelled)

    def test_no_backend_available_returns_hard_failure(self):
        api = OrcaAppAPI(tempfile.mkdtemp())
        with mock.patch.object(nd, "open_file", side_effect=nd.NativeDialogError("boom")), \
             mock.patch.object(api, "_dialog_log"), \
             mock.patch.object(api, "_window", None), \
             mock.patch.dict(sys.modules, {"tkinter": None}):
            result = api.choose_orca()
        self.assertFalse(result["success"])
        self.assertIn("手动粘贴", result["error"])


class VersionTests(unittest.TestCase):
    def test_version_bumped_to_137(self):
        with tempfile.TemporaryDirectory() as d:
            version = OrcaAppAPI(d).get_app_info()["version"]
        self.assertIn("1.84", version)
        self.assertIn("Win32LayoutFix", version)
        self.assertIn("AppDataHome", version)


if __name__ == "__main__":
    unittest.main()
