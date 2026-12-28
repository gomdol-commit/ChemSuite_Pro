"""v1.70: fix ORCA 7 version detection (non-UTF-8 banner bytes).

Real finding on this host: E:\\orca.exe (ORCA 7.0.0) prints a banner containing
byte 0xb4. The old detect_orca_version used subprocess(text=True), whose reader
thread raised UnicodeDecodeError and silently yielded an empty result, so the
app could not recognise ORCA 7.

Covers:
  - detect_orca_version decodes non-UTF-8 output tolerantly and finds 7.0.0
  - source no longer uses text=True for the ORCA probe (bytes + decode)
  - version bumped to 1.70 with Orca7VersionFix tag
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI  # noqa: E402
import core.batch.hardware as hw  # noqa: E402

HW_SRC = (ROOT / "core" / "batch" / "hardware.py").read_text(encoding="utf-8")
API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")


class VersionDetectTests(unittest.TestCase):
    def test_non_utf8_banner_decoded_tolerantly(self):
        # ORCA 7 banner with an invalid UTF-8 byte (0xb4) before the version.
        banner = (b"\xc2\xb4 ORCA\r\n"
                  b"                        Program Version 7.0.0  -  RELEASE  -\r\n")
        completed = mock.Mock()
        completed.stdout = banner
        completed.stderr = b""
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "orca.exe"
            fake.write_bytes(b"stub")
            hw.reset_hardware_cache()
            with mock.patch.object(hw.subprocess, "run", return_value=completed):
                result = hw.detect_orca_version(str(fake))
        self.assertTrue(result["success"], result)
        self.assertEqual(result["version"], "7.0.0")
        self.assertIn("7.0.0", result["raw"])

    def test_probe_uses_bytes_not_text(self):
        # The detect function must not request text=True (which decodes as
        # UTF-8 in the reader thread and crashes on ORCA's banner bytes).
        fn = HW_SRC[HW_SRC.index("def detect_orca_version"):]
        fn = fn[:fn.index("\ndef ")] if "\ndef " in fn else fn
        # Only the actual subprocess call matters (comments mentioning the old
        # text=True behaviour are fine and should not fail this test).
        self.assertIn("capture_output=True, text=False, timeout=5", fn)
        self.assertIn('errors="replace"', fn)

    def test_real_orca7_detected_if_present(self):
        # Optional live check: only runs when E:\\orca.exe exists on this host.
        exe = r"E:\orca.exe"
        if not os.path.isfile(exe):
            self.skipTest("ORCA 7 not installed at E:\\orca.exe")
        hw.reset_hardware_cache()
        result = hw.detect_orca_version(exe)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["version"], "7.0.0")


class VersionTests(unittest.TestCase):
    def test_version(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("Orca7VersionFix", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
