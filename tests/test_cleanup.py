"""Tests for serial run + failed-folder cleanup (v1.6)."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.batch.cleanup_runner import (
    CleanupRunner, apply_run_params, move_to_recycle_bin,
    permanently_delete_folder,
)


INP = """! wB97X-D3 def2-TZVPP Opt

%maxcore 1000
%pal nprocs 4 end

%tddft
   nroots 5
end

*xyz 0 1
  C   0.0 0.0 0.0
*
"""


def fake_orca_script(path: Path, fail_names):
    """Write a .cmd that emits a normal ORCA terminator for passing jobs."""
    path.write_text(
        "@echo off\n"
        "echo ORCA TERMINATED NORMALLY\n"
        "exit /b 0\n",
        encoding="utf-8",
    )


class TestCleanupHelpers(unittest.TestCase):
    def test_find_molecule_inputs(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "mol_b").mkdir()
            (base / "mol_b" / "mol_b.inp").write_text(INP, encoding="utf-8")
            (base / "mol_a").mkdir()
            (base / "mol_a" / "other.inp").write_text(INP, encoding="utf-8")
            (base / "empty").mkdir()
            items = CleanupRunner.find_molecule_inputs(base)
            self.assertEqual([n for n, _ in items], ["mol_a", "mol_b"])
            self.assertEqual(items[1][1].name, "mol_b.inp")

    def test_apply_run_params(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.inp"
            p.write_text(INP, encoding="utf-8")
            changed = apply_run_params(p, 3000, 16)
            self.assertTrue(changed)
            text = p.read_text(encoding="utf-8")
            self.assertIn("%maxcore 3000", text)
            self.assertIn("%pal nprocs 16 end", text)
            self.assertIn("nroots 5", text)
            self.assertIn("C   0.0 0.0 0.0", text)
            self.assertFalse(apply_run_params(p, 3000, 16))

    def test_move_to_recycle_bin_missing(self):
        ok, err = move_to_recycle_bin(Path(tempfile.gettempdir()) / "no-such-dir-xyz")
        self.assertTrue(ok)
        self.assertEqual(err, "")

    def test_move_to_recycle_bin_calls_shell(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "mol_x"
            folder.mkdir()
            if os.name == "nt":
                with mock.patch("ctypes.windll.shell32.SHFileOperationW", return_value=0):
                    ok, err = move_to_recycle_bin(folder)
                self.assertTrue(ok)
                self.assertEqual(err, "")
            else:
                ok, err = move_to_recycle_bin(folder)
                self.assertFalse(ok)
                self.assertIn("Windows", err)

    def test_runner_rejects_missing_orca(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "mol").mkdir()
            (Path(d) / "mol" / "mol.inp").write_text(INP, encoding="utf-8")
            r = CleanupRunner()
            out = r.start(d, str(Path(d) / "missing.exe"))
            self.assertFalse(out["success"])

    def test_molecule_done_file_truth(self):
        """v1.23: normal ending + (for Opt) convergence + readable .xyz."""
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            (folder / "mol.inp").write_text(INP, encoding="utf-8")
            self.assertFalse(CleanupRunner.molecule_done(folder, "mol", "base")[0])
            (folder / "mol.out").write_text("ORCA TERMINATED NORMALLY\n", encoding="utf-8")
            self.assertFalse(CleanupRunner.molecule_done(folder, "mol", "base")[0])
            self.assertTrue(CleanupRunner.molecule_done(folder, "mol", "soc")[0])
            (folder / "mol.out").write_text(
                "THE OPTIMIZATION HAS CONVERGED\nORCA TERMINATED NORMALLY\n",
                encoding="utf-8",
            )
            self.assertFalse(CleanupRunner.molecule_done(folder, "mol", "base")[0])
            (folder / "mol.xyz").write_text(
                "2\ncomment\nC 0 0 0\nH 1 0 0\n", encoding="utf-8"
            )
            self.assertTrue(CleanupRunner.molecule_done(folder, "mol", "base")[0])


class TestCleanupRunnerFlow(unittest.TestCase):
    def test_failed_folder_removed_and_next_continues(self):
        """Simulate the worker loop with a fake job to avoid real ORCA."""
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            for name in ("mol_a", "mol_b", "mol_c"):
                (base / name).mkdir()
                (base / name / f"{name}.inp").write_text(INP, encoding="utf-8")
            items = CleanupRunner.find_molecule_inputs(base)
            runner = CleanupRunner()
            runner._set(running=True, total=3)

            outcomes = {"mol_a": "failed", "mol_b": "done", "mol_c": "done"}
            removed = []

            def fake_move(path):
                removed.append(Path(path).name)
                return True, ""

            with mock.patch("core.batch.cleanup_runner.OrcaJob") as job_cls, \
                 mock.patch("core.batch.cleanup_runner.move_to_recycle_bin", side_effect=fake_move), \
                 mock.patch("core.batch.cleanup_runner.apply_run_params", return_value=False):
                def make_job(*args, **kwargs):
                    name = Path(args[1]).parent.name
                    inst = mock.MagicMock()
                    inst.state = "finished" if outcomes[name] == "done" else "error"
                    inst._thread = None
                    inst.status.return_value = {
                        "state": inst.state, "normal_end": True,
                        "optimization_converged": True, "returncode": 0,
                    }
                    return inst
                job_cls.side_effect = make_job
                runner._loop(items, "fake-orca.exe", "", 1000, 1)

            self.assertEqual(removed, ["mol_a"])
            st = runner.status()
            self.assertFalse(st["running"])
            self.assertEqual(st["done"], 2)
            self.assertEqual(st["failed"], 1)
            self.assertEqual(st["total"], 3)
            levels = [x["level"] for x in st["logs"]]
            self.assertIn("run", levels)
            self.assertIn("fail", levels)

    def test_resume_skips_completed_and_tracks_status(self):
        """v1.23: already-finished molecules are skipped before the loop."""
        import json
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            orca = base / "orca.exe"
            orca.write_text("stub", encoding="utf-8")
            for name in ("mol_a", "mol_b"):
                (base / name).mkdir()
                (base / name / f"{name}.inp").write_text(INP, encoding="utf-8")
            # mol_a is a completed SOC single point.
            (base / "mol_a" / "mol_a.out").write_text(
                "ORCA TERMINATED NORMALLY\n", encoding="utf-8"
            )
            log = base / "failures.jsonl"
            runner = CleanupRunner(stage="socopt")
            with mock.patch("core.batch.cleanup_runner.OrcaJob") as job_cls, \
                 mock.patch("core.batch.cleanup_runner.apply_run_params", return_value=False):
                inst = mock.MagicMock()
                inst.state = "finished"
                inst._thread = None
                inst.status.return_value = {
                    "state": "finished", "normal_end": True,
                    "optimization_converged": None, "returncode": 0,
                }
                job_cls.return_value = inst
                out = runner.start(str(base), str(orca), resume=True)
                runner._thread.join(timeout=5)
            self.assertTrue(out["success"])
            self.assertEqual(out["queued"], 1)
            self.assertEqual(out["skipped"], 1)
            st = runner.status()
            self.assertEqual(st["molecules"]["mol_a"]["status"], "done")
            self.assertEqual(st["molecules"]["mol_b"]["status"], "done")
            self.assertIn("SKIP mol_a", " ".join(x["text"] for x in st["logs"]))
            self.assertGreaterEqual(st["progress"], 0)

    def test_failure_recycled_without_record(self):
        """v1.34: failed folder is recycled; no jsonl record is written."""
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "mol").mkdir()
            (base / "mol" / "mol.inp").write_text(INP, encoding="utf-8")
            (base / "mol" / "mol.out").write_text(
                "ERROR: SCF NOT CONVERGED\n", encoding="utf-8"
            )
            log = base / "failures.jsonl"
            runner = CleanupRunner(stage="molgen")
            seen = []

            def inspect(_path):
                seen.append(str(_path))
                return True, ""

            with mock.patch("core.batch.cleanup_runner.OrcaJob") as job_cls, \
                 mock.patch("core.batch.cleanup_runner.move_to_recycle_bin", side_effect=inspect), \
                 mock.patch("core.batch.cleanup_runner.apply_run_params", return_value=False):
                inst = mock.MagicMock()
                inst.state = "error"
                inst._thread = None
                inst.status.return_value = {
                    "state": "error", "normal_end": False,
                    "optimization_converged": None, "returncode": 1,
                }
                job_cls.return_value = inst
                runner._loop([("mol", base / "mol" / "mol.inp")], "x", "", 1000, 1)

            self.assertEqual(len(seen), 1)  # folder still recycled
            self.assertFalse(log.exists(), "v1.34 must not write a failure record file")


class TestExistingMoleculePrecheck(unittest.TestCase):
    """v1.24: molecule-generation page can run existing folders directly."""

    @staticmethod
    def _done_out():
        return "THE OPTIMIZATION HAS CONVERGED\nORCA TERMINATED NORMALLY\n"

    def test_precheck_classifies_all_four_states(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            # done: .inp + converged .out + readable .xyz
            (base / "m_done").mkdir()
            (base / "m_done" / "m_done.inp").write_text(INP, encoding="utf-8")
            (base / "m_done" / "m_done.out").write_text(self._done_out(), encoding="utf-8")
            (base / "m_done" / "m_done.xyz").write_text(
                "1\ncomment\nC 0 0 0\n", encoding="utf-8"
            )
            # pending: .inp only
            (base / "m_pending").mkdir()
            (base / "m_pending" / "m_pending.inp").write_text(INP, encoding="utf-8")
            # need_inp: .xyz only
            (base / "m_xyz").mkdir()
            (base / "m_xyz" / "m_xyz.xyz").write_text(
                "2\ncomment\nC 0 0 0\nH 1 0 0\n", encoding="utf-8"
            )
            # unusable: neither
            (base / "m_empty").mkdir()

            pc = CleanupRunner.precheck(base, "base", True)
            self.assertTrue(pc["success"])
            self.assertEqual(pc["done"], 1)
            self.assertEqual(pc["pending"], 1)
            self.assertEqual(pc["need_inp"], 1)
            self.assertEqual(pc["unusable"], 1)
            self.assertEqual(pc["molecules"]["m_done"]["status"], "done")
            self.assertEqual(pc["molecules"]["m_pending"]["status"], "pending")
            self.assertEqual(pc["molecules"]["m_xyz"]["status"], "need_inp")
            self.assertEqual(pc["molecules"]["m_empty"]["status"], "unusable")
            self.assertIn("m_empty", pc["unusable_names"])

    def test_make_inp_from_xyz_uses_page_params(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "mol_x"
            folder.mkdir()
            (folder / "mol_x.xyz").write_text(
                "2\ncomment\nC 0 0 0\nH 0 0 1.1\n", encoding="utf-8"
            )
            inp = CleanupRunner.make_inp_from_xyz(
                folder, "mol_x", "! B3LYP def2-SVP Opt", 3000, 8, 0, 1
            )
            text = inp.read_text(encoding="utf-8")
            self.assertEqual(inp.name, "mol_x.inp")
            self.assertIn("! B3LYP def2-SVP Opt", text)
            self.assertIn("%maxcore 3000", text)
            self.assertIn("%pal nprocs 8", text)
            self.assertIn("*xyz 0 1", text)
            self.assertIn("H 0 0 1.1", text)

    def test_permanently_delete_guards(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "root"
            base.mkdir()
            child = base / "mol"
            child.mkdir()
            # refuses the root itself
            ok, err = permanently_delete_folder(base, base)
            self.assertFalse(ok)
            self.assertIn("直接子目录", err)
            # refuses nested paths (not a direct child)
            nested = child / "sub"
            nested.mkdir()
            ok, err = permanently_delete_folder(nested, base)
            self.assertFalse(ok)
            # deletes a direct child (mock rmtree, never really delete)
            with mock.patch("core.batch.cleanup_runner.shutil.rmtree") as rmtree:
                ok, err = permanently_delete_folder(child, base)
            self.assertTrue(ok)
            self.assertEqual(err, "")
            rmtree.assert_called_once_with(child)

    def test_start_deletes_unusable_only_after_confirm(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "mol").mkdir()
            (base / "mol" / "mol.inp").write_text(INP, encoding="utf-8")
            (base / "junk").mkdir()  # unusable
            orca = base / "orca.exe"
            orca.write_text("x", encoding="utf-8")

            # Without confirm: junk kept.
            runner = CleanupRunner(stage="molgen")
            with mock.patch("core.batch.cleanup_runner.threading.Thread"), \
                 mock.patch("core.batch.cleanup_runner.OrcaJob"):
                r1 = runner.start(
                    str(base), str(orca), delete_unusable=False, create_inp=False,
                )
            self.assertTrue(r1["success"])
            self.assertTrue((base / "junk").is_dir())

            # With confirm: junk deleted (mock deleter, never touch disk).
            runner2 = CleanupRunner(stage="molgen")
            with mock.patch("core.batch.cleanup_runner.permanently_delete_folder",
                            side_effect=lambda p, root: (True, "")) as deleter, \
                 mock.patch("core.batch.cleanup_runner.threading.Thread"), \
                 mock.patch("core.batch.cleanup_runner.OrcaJob"):
                r2 = runner2.start(
                    str(base), str(orca), delete_unusable=True, create_inp=False,
                )
            self.assertTrue(r2["success"])
            self.assertIn("junk", r2["deleted"])
            deleter.assert_called_once()

    def test_start_builds_inp_from_xyz_when_allowed(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "m_xyz").mkdir()
            (base / "m_xyz" / "m_xyz.xyz").write_text(
                "1\ncomment\nC 0 0 0\n", encoding="utf-8"
            )
            orca = base / "orca.exe"
            orca.write_text("x", encoding="utf-8")
            runner = CleanupRunner(stage="molgen")
            with mock.patch("core.batch.cleanup_runner.threading.Thread"), \
                 mock.patch("core.batch.cleanup_runner.OrcaJob"):
                r = runner.start(
                    str(base), str(orca), create_inp=True, delete_unusable=False,
                    method_line="! B3LYP def2-SVP Opt", charge=0, multiplicity=1,
                )
            self.assertTrue(r["success"])
            self.assertTrue((base / "m_xyz" / "m_xyz.inp").is_file())
            self.assertIn("B3LYP", (base / "m_xyz" / "m_xyz.inp").read_text(encoding="utf-8"))


class TestConcurrentSlots(unittest.TestCase):
    """v1.29: single-stage pages run several molecules at the same time."""

    @staticmethod
    def _items(base, names):
        items = []
        for name in names:
            folder = base / name
            folder.mkdir(exist_ok=True)
            inp = folder / f"{name}.inp"
            inp.write_text(INP, encoding="utf-8")
            items.append((name, inp))
        return items

    def test_two_slots_start_simultaneously_and_log_slot_tags(self):
        import threading
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            items = self._items(base, ["m1", "m2", "m3", "m4"])
            runner = CleanupRunner()
            runner._set(running=True, total=len(items))
            both_started = threading.Event()
            seen = []

            def make_job(*args, **kwargs):
                name = Path(args[1]).parent.name
                inst = mock.MagicMock()
                inst.state = "finished"
                inst._thread = None
                inst.status.return_value = {
                    "state": "finished", "normal_end": True,
                    "optimization_converged": True, "returncode": 0,
                }

                def on_start():
                    seen.append(name)
                    if len(seen) >= 2:
                        both_started.set()
                    else:
                        # Slot 1 waits for slot 2: proves real parallelism.
                        self.assertTrue(both_started.wait(3), "second slot never started")
                inst.start.side_effect = on_start
                return inst

            with mock.patch("core.batch.cleanup_runner.OrcaJob", side_effect=make_job), \
                 mock.patch("core.batch.cleanup_runner.apply_run_params", return_value=False):
                runner._loop(items, "x", "", 1000, 1, 2)

            st = runner.status()
            self.assertEqual(st["done"], 4)
            self.assertEqual(st["failed"], 0)
            self.assertEqual(st["concurrency"], 2)
            self.assertEqual(len(st["slots"]), 2)
            self.assertTrue(all(s["status"] == "idle" for s in st["slots"]))
            texts = " ".join(x["text"] for x in st["logs"])
            self.assertIn("[槽1]", texts)
            self.assertIn("[槽2]", texts)
            self.assertLessEqual(len(seen), 4)

    def test_stop_lets_running_job_finish_and_skips_rest(self):
        import threading
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            items = self._items(base, ["m1", "m2"])
            runner = CleanupRunner()
            # start() normally seeds this table; _loop is called directly here.
            runner._set(running=True, total=len(items), molecules={
                name: {"status": "pending", "elapsed": 0, "reason": ""}
                for name, _ in items
            })

            class SlowJob:
                def __init__(self, *args, **kwargs):
                    self.release = threading.Event()
                    self.stop_called = False
                    self._thread = None
                    self.started = threading.Event()

                @property
                def state(self):
                    return "finished" if self.release.is_set() else "running"

                def start(self):
                    self.started.set()

                def stop(self):
                    self.stop_called = True

                def status(self):
                    return {"state": "finished", "normal_end": True,
                            "optimization_converged": True, "returncode": 0}

            created = []

            def make_job(*args, **kwargs):
                job = SlowJob(*args, **kwargs)
                created.append(job)
                return job

            with mock.patch("core.batch.cleanup_runner.OrcaJob", side_effect=make_job), \
                 mock.patch("core.batch.cleanup_runner.apply_run_params", return_value=False):
                coordinator = threading.Thread(
                    target=runner._loop, args=(items, "x", "", 1000, 1, 1), daemon=True,
                )
                coordinator.start()
                # Wait for the first job to actually start.
                deadline = time.time() + 3
                while not created and time.time() < deadline:
                    time.sleep(0.01)
                self.assertTrue(created, "job never started")
                self.assertTrue(created[0].started.wait(3))
                runner.stop()
                created[0].release.set()
                coordinator.join(timeout=5)

            self.assertFalse(coordinator.is_alive())
            self.assertFalse(created[0].stop_called, "stop() must not kill a running job")
            st = runner.status()
            self.assertEqual(st["done"], 1)
            self.assertEqual(st["skipped"], 1)
            self.assertEqual(st["molecules"]["m2"]["status"], "skipped")
            self.assertFalse(st["running"])

    def test_concurrent_failures_do_not_write_record(self):
        """v1.34: even with many concurrent failures, no record file appears."""
        import threading
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "failures.jsonl"
            seen = []
            runner = CleanupRunner(
                stage="s1opt",
                on_fail=lambda name, stage, reason: seen.append(name),
            )

            def append(i):
                runner._record_failure(f"mol{i}", "error")

            threads = [threading.Thread(target=append, args=(i,)) for i in range(12)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)
            self.assertFalse(log.exists(), "v1.34 must not write a failure record file")
            self.assertEqual(len(seen), 12)  # notifications still all emitted


if __name__ == "__main__":
    unittest.main()
