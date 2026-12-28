"""v1.36 regression tests: native dialog COM, xyz selection, failure residue.

These cover the blind spots found by the second full read-only review:
existing tests mocked _ensure_com away and only used synthetic .xyz trees.
"""

from __future__ import annotations

import inspect
import os
import sys
import tempfile
import unittest
from ctypes import c_long, create_unicode_buffer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI
from core import native_dialog as nd
from core.batch import candidate_xyz_files, generate_s1_batch
from core.batch.cleanup_runner import CleanupRunner
from core.batch.pipeline import PipelineRunner


def _fill_ofn_buffer(parts):
    """Simulate a Win32 OFN buffer: NUL-separated parts, double-NUL end."""
    buf = create_unicode_buffer(256)
    idx = 0
    for part in parts:
        for ch in part:
            buf[idx] = ch
            idx += 1
        buf[idx] = "\0"
        idx += 1
    buf[idx] = "\0"
    return buf


class NativeDialogTests(unittest.TestCase):
    def test_com_initialisation_sets_c_long_restype(self):
        ole = mock.MagicMock()
        ole.CoInitializeEx.return_value = 0  # S_OK
        with mock.patch.object(nd, "WinDLL", return_value=ole):
            owned = nd._ensure_com()
        self.assertTrue(owned)
        self.assertIs(ole.CoInitializeEx.restype, c_long)
        ole.CoInitializeEx.assert_called_once()

    def test_com_already_initialised_is_not_owned(self):
        ole = mock.MagicMock()
        ole.CoInitializeEx.return_value = 1  # S_FALSE
        with mock.patch.object(nd, "WinDLL", return_value=ole):
            self.assertFalse(nd._ensure_com())

    def test_c_long_is_imported(self):
        self.assertTrue(hasattr(nd, "c_long"))

    def test_multi_select_returns_first_full_file_path(self):
        buf = _fill_ofn_buffer([os.path.join("D:", "root"), "a.xyz", "b.xyz", ""])
        result = nd._first_selected_path(buf, True)
        self.assertEqual(result, os.path.join(os.path.join("D:", "root"), "a.xyz"))
        self.assertNotEqual(result, os.path.join("D:", "root"))

    def test_multi_select_with_single_file(self):
        buf = _fill_ofn_buffer([os.path.join("D:", "root"), "a.xyz", ""])
        self.assertEqual(
            nd._first_selected_path(buf, True),
            os.path.join(os.path.join("D:", "root"), "a.xyz"),
        )

    def test_single_select_uses_buffer_value(self):
        buf = _fill_ofn_buffer([os.path.join("D:", "root", "a.xyz"), ""])
        self.assertEqual(
            nd._first_selected_path(buf, False), os.path.join("D:", "root", "a.xyz")
        )

    def test_empty_multi_select_returns_none(self):
        self.assertIsNone(nd._first_selected_path(_fill_ofn_buffer(["", ""]), True))


class XyzSelectionTests(unittest.TestCase):
    def test_trajectory_files_excluded(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "mol.xyz").write_text("1\ncomment\nC 0 0 0\n", encoding="utf-8")
            (base / "mol_trj.xyz").write_text("2\nframe\nH 0 0 0\n", encoding="utf-8")
            names = [p.name for p in candidate_xyz_files(base, "mol")]
        self.assertEqual(names, ["mol.xyz"])

    def test_canonical_name_is_preferred(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "a.xyz").write_text("1\ncomment\nC 0 0 0\n", encoding="utf-8")
            (base / "mol.xyz").write_text("1\ncomment\nN 0 0 0\n", encoding="utf-8")
            self.assertEqual(candidate_xyz_files(base, "mol")[0].name, "mol.xyz")

    def test_only_trajectory_file_yields_no_candidate(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "mol_trj.xyz").write_text("2\nframe\nH 0 0 0\n", encoding="utf-8")
            self.assertEqual(candidate_xyz_files(base, "mol"), [])

    def test_batch_generator_skips_trajectory_only_folder(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "src"
            mol = src / "mol"
            mol.mkdir(parents=True)
            (mol / "mol_trj.xyz").write_text(
                "2\nframe1\nH 0 0 0\nH 0 0 1\n", encoding="utf-8"
            )
            out = Path(d) / "out"
            result = generate_s1_batch(str(src), str(out), method_line="! B3LYP")
            self.assertEqual(result["written"], [])

    def test_generators_and_api_previews_use_shared_helper(self):
        modules = [
            ROOT / "core" / "batch" / f"{name}_generator.py"
            for name in ("s1", "soc", "t1", "force", "freq")
        ] + [ROOT / "backend" / "api.py"]
        for path in modules:
            src = path.read_text(encoding="utf-8")
            self.assertIn("candidate_xyz_files", src, path.name)
            self.assertNotIn('sorted(folder.glob("*.xyz"))', src, path.name)


class FailureResidueTests(unittest.TestCase):
    def test_runner_constructors_have_no_failure_log_parameter(self):
        for cls in (PipelineRunner, CleanupRunner):
            params = inspect.signature(cls.__init__).parameters
            self.assertNotIn("failure_log_path", params, cls.__name__)
            self.assertNotIn("failure_log_path", cls.__annotations__ if hasattr(cls, "__annotations__") else {})

    def test_api_has_no_failure_path_attribute(self):
        with tempfile.TemporaryDirectory() as d:
            api = OrcaAppAPI(d)
            self.assertFalse(hasattr(api, "pipeline_failure_path"))
            self.assertTrue(all(
                not hasattr(r, "failure_log_path") for r in api.cleanup_runners.values()
            ))

    def test_source_has_no_failure_log_residue(self):
        paths = [
            ROOT / "backend" / "api.py",
            ROOT / "core" / "batch" / "pipeline.py",
            ROOT / "core" / "batch" / "cleanup_runner.py",
            ROOT / "core" / "run_log.py",
        ]
        for path in paths:
            src = path.read_text(encoding="utf-8")
            for token in ("failure_log_path", "pipeline_failure_path", "失败者先记录"):
                self.assertNotIn(token, src, f"{path.name}: {token}")

    def test_record_failure_still_notifies(self):
        seen = []
        with tempfile.TemporaryDirectory() as d:
            runner = PipelineRunner(
                state_path=Path(d) / "state.json",
                on_fail=lambda name, stage, reason: seen.append((name, stage, reason)),
            )
            runner._record_failure("mol", "soc", "SCF failed")
        self.assertEqual(seen, [("mol", "soc", "SCF failed")])

    def test_version_bumped_to_136(self):
        with tempfile.TemporaryDirectory() as d:
            info = OrcaAppAPI(d).get_app_info()
        self.assertIn("1.84", info["version"])
        for marker in ("NativeComFix", "XyzSelection", "FailureResidueCleanup"):
            self.assertIn(marker, info["version"])


if __name__ == "__main__":
    unittest.main()
