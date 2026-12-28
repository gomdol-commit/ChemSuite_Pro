"""v1.29 regression tests: native-dialog-first fallback chain.

Bug: the settings page "Browse" button did nothing. Root cause was
pywebview 6.x create_file_dialog being called from a js_api worker thread,
with every exception silently swallowed -> the frontend await hung forever.

v1.29 contract:
  1. Win32 native dialog is tried FIRST; pywebview is only a fallback.
  2. Result distinguishes success / user-cancel / hard-failure.
  3. Every tier's outcome is written to the daily run log.
  4. native_dialog initialises COM and sets an owner hwnd for the dialog.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.api import OrcaAppAPI
from core import native_dialog


class TestNativeFirst(unittest.TestCase):
    def test_choose_orca_uses_native_before_pywebview(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            fake_exe = Path(tmp) / "orca.exe"
            fake_exe.write_text("stub", encoding="utf-8")
            window = mock.MagicMock()
            api.set_window(window)
            with mock.patch("backend.api.native_dialog.open_file",
                            return_value=str(fake_exe)) as nat:
                result = api.choose_orca()
            self.assertTrue(result["success"])
            self.assertEqual(result["path"], str(fake_exe))
            nat.assert_called_once()
            # pywebview must NOT be touched when native succeeds.
            window.create_file_dialog.assert_not_called()

    def test_choose_folder_uses_native_before_pywebview(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            window = mock.MagicMock()
            api.set_window(window)
            with mock.patch("backend.api.native_dialog.open_folder",
                            return_value=tmp) as nat:
                result = api.choose_folder()
            self.assertTrue(result["success"])
            self.assertEqual(result["path"], tmp)
            nat.assert_called_once()
            window.create_file_dialog.assert_not_called()

    def test_pywebview_used_only_when_native_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            fake_exe = Path(tmp) / "orca.exe"
            fake_exe.write_text("stub", encoding="utf-8")
            window = mock.MagicMock()
            window.create_file_dialog.return_value = (str(fake_exe),)
            api.set_window(window)
            with mock.patch("backend.api.native_dialog.open_file",
                            side_effect=RuntimeError("COM fail")):
                # tkinter is not bundled -> patched to fail too
                with mock.patch.dict(sys.modules, {"tkinter": None}):
                    result = api.choose_orca()
            self.assertTrue(result["success"])
            window.create_file_dialog.assert_called_once()

    def test_cancel_is_silent_distinct_from_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            api.set_window(None)
            with mock.patch("backend.api.native_dialog.open_file", return_value=None):
                with mock.patch.dict(sys.modules, {"tkinter": None}):
                    cancelled = api.choose_orca()
            self.assertFalse(cancelled["success"])
            self.assertTrue(cancelled.get("cancelled"))
            self.assertNotIn("error", cancelled)

    def test_hard_failure_returns_actionable_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            api.set_window(None)
            with mock.patch("backend.api.native_dialog.open_file",
                            side_effect=RuntimeError("boom")):
                with mock.patch.dict(sys.modules, {"tkinter": None}):
                    failed = api.choose_orca()
            self.assertFalse(failed["success"])
            self.assertFalse(failed.get("cancelled"))
            self.assertIn("手动粘贴", failed["error"])

    def test_each_tier_written_to_run_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            fake_exe = Path(tmp) / "orca.exe"
            fake_exe.write_text("stub", encoding="utf-8")
            api.set_window(None)
            with mock.patch("backend.api.native_dialog.open_file",
                            return_value=str(fake_exe)):
                api.choose_orca()
            logdir = Path(tmp) / "logs"
            logs = list(logdir.glob("run_*.log"))
            self.assertTrue(logs, "dialog outcome must be logged")
            text = logs[0].read_text(encoding="utf-8")
            self.assertIn("native dialog", text)
            self.assertIn("[dialog]", text)

    def test_file_types_have_wildcards(self):
        """The old 'ORCA 程序 (orca.exe)' lacked '*' and broke pywebview 6.x."""
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            fake_exe = Path(tmp) / "orca.exe"
            fake_exe.write_text("stub", encoding="utf-8")
            window = mock.MagicMock()
            window.create_file_dialog.return_value = (str(fake_exe),)
            api.set_window(window)
            with mock.patch("backend.api.native_dialog.open_file",
                            side_effect=RuntimeError("no native")):
                with mock.patch.dict(sys.modules, {"tkinter": None}):
                    api.choose_orca()
            call = window.create_file_dialog.call_args
            file_types = call.kwargs.get("file_types") or ()
            self.assertTrue(any("*.exe" in str(ft) for ft in file_types), file_types)


class TestNativeDialogInternals(unittest.TestCase):
    def test_open_file_sets_owner_and_releases_com(self):
        with mock.patch.object(native_dialog, "_is_windows", return_value=True), \
             mock.patch.object(native_dialog, "_ensure_com", return_value=True), \
             mock.patch.object(native_dialog, "_release_com") as release, \
             mock.patch.object(native_dialog.windll.user32, "GetForegroundWindow",
                               return_value=12345), \
             mock.patch.object(native_dialog.windll.comdlg32, "GetOpenFileNameW",
                               return_value=0):
            result = native_dialog.open_file("t", file_types=[("x", "*.exe")])
            self.assertIsNone(result)
            release.assert_called_once_with(True)

    def test_com_release_on_exception(self):
        with mock.patch.object(native_dialog, "_is_windows", return_value=True), \
             mock.patch.object(native_dialog, "_ensure_com", return_value=True), \
             mock.patch.object(native_dialog, "_release_com") as release, \
             mock.patch.object(native_dialog.windll.comdlg32, "GetOpenFileNameW",
                               side_effect=RuntimeError("boom")):
            # v1.37: real failures must surface to the fallback chain instead
            # of masquerading as a user cancellation.
            with self.assertRaises(native_dialog.NativeDialogError):
                native_dialog.open_file("t")
            release.assert_called_once_with(True)


class TestFrontendFeedback(unittest.TestCase):
    def test_test_browse_button_wired(self):
        root = Path(__file__).resolve().parents[1] / "web"
        html = (root / "index.html").read_text(encoding="utf-8")
        js = (root / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="btnTestBrowse"', html)
        self.assertIn("btnTestBrowse", js)
        self.assertIn("function pickFailed", js)
        self.assertIn("function showPickError", js)
        jscall = js.count("else showPickError(r);")
        self.assertGreaterEqual(jscall, 13, "all 13 choose_folder sites must report failure")


if __name__ == "__main__":
    unittest.main()
