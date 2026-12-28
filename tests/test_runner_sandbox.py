"""v1.17: ASCII sandbox for ORCA paths containing spaces or non-ASCII chars."""

import os
import sys
import time
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.runner import (
    OrcaJob, JobState, path_needs_ascii_sandbox, make_ascii_sandbox,
    copy_inputs_to_sandbox, copy_artifacts_from_sandbox,
    kill_process_tree, CREATE_NO_WINDOW, BELOW_NORMAL_PRIORITY_CLASS,
)


class TestPathDetection(unittest.TestCase):
    def test_pure_ascii_no_sandbox(self):
        self.assertFalse(path_needs_ascii_sandbox("C:\\orca\\mol_1"))
        self.assertFalse(path_needs_ascii_sandbox("/tmp/orca/mol_1"))

    def test_space_triggers_sandbox(self):
        self.assertTrue(path_needs_ascii_sandbox("D:\\Wang\\5. MLP\\base"))

    def test_non_ascii_triggers_sandbox(self):
        self.assertTrue(path_needs_ascii_sandbox("D:\\实验\\优化基态"))

    def test_quote_triggers_sandbox(self):
        self.assertTrue(path_needs_ascii_sandbox('C:\\orca\\"mol"'))

    def test_multiple_paths_any_triggers(self):
        self.assertFalse(path_needs_ascii_sandbox("C:\\a", "C:\\b"))
        self.assertTrue(path_needs_ascii_sandbox("C:\\a", "C:\\b c"))


class TestSandboxHelpers(unittest.TestCase):
    def test_make_sandbox_is_ascii(self):
        d = make_ascii_sandbox()
        try:
            self.assertTrue(os.path.isdir(d))
            self.assertTrue(os.fspath(d).isascii())
            self.assertNotIn(" ", os.fspath(d))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_copy_roundtrip(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dst:
            s, d = Path(src), Path(dst)
            (s / "mol.inp").write_text("! test", encoding="utf-8")
            (s / "ref.gbw").write_bytes(b"\x00\x01")
            (s / "old.out").write_text("old", encoding="utf-8")
            exec_inp = copy_inputs_to_sandbox(str(s), str(d), str(s / "mol.inp"))
            self.assertEqual(Path(exec_inp).name, "mol.inp")
            self.assertTrue((d / "mol.inp").exists())
            self.assertTrue((d / "ref.gbw").exists())
            self.assertFalse((d / "old.out").exists())  # outputs are skipped
            # simulate ORCA products
            (d / "mol.gbw").write_bytes(b"new")
            (d / "mol.xyz").write_text("C 0 0 0", encoding="utf-8")
            copied = copy_artifacts_from_sandbox(str(d), str(s), "mol.inp")
            self.assertIn("mol.gbw", copied)
            self.assertTrue((s / "mol.gbw").exists())
            self.assertTrue((s / "mol.xyz").exists())
            self.assertFalse(any("mol.inp" == x for x in copied))  # inp not copied back


class TestOrcaJobSandbox(unittest.TestCase):
    """End-to-end: fake ORCA that writes a .gbw in its cwd."""

    def _fake_popen(self, records):
        def popen(cmd, **kwargs):
            records.append({
                "cmd": cmd, "cwd": kwargs.get("cwd"),
                "creationflags": kwargs.get("creationflags", 0),
            })
            # ORCA writes its product next to the .inp in the working directory
            inp = Path(cmd[1])
            (inp.with_suffix(".gbw")).write_bytes(b"gbw-" + inp.stem.encode())
            return _FakeProc()
        return popen

    def test_sandbox_used_and_artifacts_returned(self):
        with tempfile.TemporaryDirectory() as src:
            mol_dir = Path(src) / "mol 1 中文"
            mol_dir.mkdir()
            inp = mol_dir / "mol_1.inp"
            inp.write_text("! test", encoding="utf-8")
            out = mol_dir / "mol_1.out"
            records = []

            job = OrcaJob("fake-orca.exe", str(inp), str(out), "", cwd=str(mol_dir))
            self.assertTrue(job._sandbox_used)
            self.assertIsNotNone(job._sandbox_dir)
            sandbox = job._sandbox_dir

            with mock.patch("core.runner.subprocess.Popen",
                            side_effect=self._fake_popen(records)), \
                 mock.patch("core.runner.check_output_result",
                            return_value=(True, None)):
                job.start()
                job._thread.join(timeout=5)

            self.assertEqual(job.state, JobState.FINISHED)
            # ORCA ran from an ASCII sandbox, not the original Chinese path
            self.assertTrue(records)
            self.assertTrue(records[0]["cwd"].isascii())
            self.assertNotEqual(records[0]["cwd"], str(mol_dir))
            # product copied back to the original folder
            self.assertTrue((mol_dir / "mol_1.gbw").exists())
            self.assertEqual((mol_dir / "mol_1.gbw").read_bytes(), b"gbw-mol_1")
            # sandbox removed
            self.assertFalse(os.path.exists(sandbox))

    def test_ascii_path_runs_in_place(self):
        with tempfile.TemporaryDirectory() as src:
            mol_dir = Path(src) / "mol_1"
            mol_dir.mkdir()
            inp = mol_dir / "mol_1.inp"
            inp.write_text("! test", encoding="utf-8")
            out = mol_dir / "mol_1.out"
            records = []

            job = OrcaJob("fake-orca.exe", str(inp), str(out), "", cwd=str(mol_dir))
            self.assertFalse(job._sandbox_used)
            self.assertIsNone(job._sandbox_dir)

            with mock.patch("core.runner.subprocess.Popen",
                            side_effect=self._fake_popen(records)), \
                 mock.patch("core.runner.check_output_result",
                            return_value=(True, None)):
                job.start()
                job._thread.join(timeout=5)

            self.assertEqual(records[0]["cwd"], str(mol_dir))

    def test_sandbox_setup_failure_falls_back(self):
        with tempfile.TemporaryDirectory() as src:
            mol_dir = Path(src) / "mol 中文"
            mol_dir.mkdir()
            inp = mol_dir / "mol.inp"
            inp.write_text("! test", encoding="utf-8")
            with mock.patch("core.runner.make_ascii_sandbox",
                            side_effect=OSError("no sandbox")):
                job = OrcaJob("fake-orca.exe", str(inp),
                              str(mol_dir / "mol.out"), "", cwd=str(mol_dir))
            self.assertFalse(job._sandbox_used)
            self.assertEqual(job._exec_cwd, str(mol_dir))


class TestNoConsoleWindow(unittest.TestCase):
    """v1.18: ORCA and taskkill must not pop a black console window on Windows."""

    def test_orca_popen_hides_console_and_keeps_low_priority(self):
        if sys.platform != "win32":
            self.skipTest("Windows-only flag")
        with tempfile.TemporaryDirectory() as src:
            mol_dir = Path(src) / "mol_1"
            mol_dir.mkdir()
            inp = mol_dir / "mol_1.inp"
            inp.write_text("! test", encoding="utf-8")
            out = mol_dir / "mol_1.out"
            records = []
            job = OrcaJob("fake-orca.exe", str(inp), str(out), "", cwd=str(mol_dir))
            with mock.patch("core.runner.subprocess.Popen",
                            side_effect=TestOrcaJobSandbox._fake_popen(None, records)), \
                 mock.patch("core.runner.check_output_result",
                            return_value=(True, None)):
                job.start()
                job._thread.join(timeout=5)
            flags = records[0]["creationflags"]
            self.assertTrue(flags & CREATE_NO_WINDOW,
                            "ORCA must be started with CREATE_NO_WINDOW")
            self.assertTrue(flags & BELOW_NORMAL_PRIORITY_CLASS,
                            "low priority must be preserved")

    def test_taskkill_hides_console(self):
        if sys.platform != "win32":
            self.skipTest("Windows-only flag")
        fake_proc = mock.MagicMock()
        fake_proc.poll.return_value = None
        with mock.patch("core.runner.subprocess.run") as run:
            kill_process_tree(fake_proc, job_object=None)
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs.get("creationflags"), CREATE_NO_WINDOW)


class _FakeStdout:
    def __iter__(self):
        return iter(())

    def close(self):
        pass


class _FakeProc:
    def __init__(self):
        self.pid = 12345
        self.returncode = 0
        self.stdout = _FakeStdout()

    def wait(self):
        return 0


if __name__ == "__main__":
    unittest.main()
