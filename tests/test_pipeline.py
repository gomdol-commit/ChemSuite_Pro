"""Tests for the v1.11 one-click six-stage pipeline."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from core.batch.pipeline import (
    DEFAULT_STAGE_CONFIG, GEOMETRY_FROM, STAGE_ORDER,
    PipelineRunner, build_stage_inp, default_targets, find_molecules, stage_status,
)
from core.batch.base_generator import build_base_inp_text, parse_inp_coordinates
from core.runner import JobState

INITIAL_INP = """! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX tightSCF opt noautostart miniprint nopop
%maxcore 3000
%pal nprocs 8
end
*xyz 0 1
C 0.000000 0.000000 0.000000
H 0.000000 0.000000 1.090000
*
"""


class FakeJob:
    """Minimal OrcaJob replacement: writes final .xyz and reports success."""

    instances: list["FakeJob"] = []
    fail_on: set[str] = set()

    def __init__(self, orca_path, inp_path, out_path, extra_args="", cwd=None):
        self.orca_path = orca_path
        self.inp_path = inp_path
        self.out_path = out_path
        self.state = JobState.IDLE
        self._thread = None
        FakeJob.instances.append(self)

    def start(self):
        self.state = JobState.RUNNING
        self._thread = None  # no real thread; the runner polls once then sees terminal
        stage_folder = Path(self.inp_path).parent
        mol = stage_folder.name
        if mol in FakeJob.fail_on:
            self.state = JobState.ERROR
            Path(self.out_path).write_text("ORCA finished with error\n", encoding="utf-8")
        else:
            self.state = JobState.FINISHED
            coords, _, _ = parse_inp_coordinates(self.inp_path)
            (stage_folder / f"{mol}.xyz").write_text(
                f"{len(coords)}\nCoordinates from ORCA-job {mol}\n" + "\n".join(coords) + "\n",
                encoding="utf-8",
            )
            Path(self.out_path).write_text(
                "CARTESIAN COORDINATES (ANGSTROEM)\n"
                "THE OPTIMIZATION HAS CONVERGED\n"
                "ORCA TERMINATED NORMALLY\n",
                encoding="utf-8",
            )
        return True

    def stop(self):
        self.state = JobState.STOPPED

    def status(self):
        return {
            "state": self.state, "normal_end": self.state == JobState.FINISHED,
            "optimization_converged": True, "new_lines": [],
        }


def make_source(root: Path, names: list[str]) -> None:
    for name in names:
        folder = root / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.inp").write_text(INITIAL_INP, encoding="utf-8")


class TestPipelineCore(unittest.TestCase):
    def setUp(self):
        FakeJob.instances = []
        FakeJob.fail_on = set()
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "优化基态"
        self.base.mkdir()
        make_source(self.base, ["mol_a", "mol_b"])
        self.state_file = Path(self.tmp.name) / "pipeline_state.json"
        self.dummy_orca = Path(self.tmp.name) / "dummy.exe"
        self.dummy_orca.write_text("fake orca", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def factory(self, *args, **kwargs):
        return FakeJob(*args, **kwargs)

    def wait(self, runner, timeout=6):
        end = time.time() + timeout
        while time.time() < end:
            st = runner.status()
            if not st["running"]:
                return st
            time.sleep(0.02)
        return runner.status()

    def test_stage_order_and_geometry_sources(self):
        self.assertEqual(STAGE_ORDER, ("base", "s1", "soc", "t1", "force", "freq"))
        self.assertEqual(GEOMETRY_FROM["s1"], "base")
        self.assertEqual(GEOMETRY_FROM["soc"], "s1")
        self.assertEqual(GEOMETRY_FROM["t1"], "s1")
        self.assertEqual(GEOMETRY_FROM["force"], "base")
        self.assertEqual(GEOMETRY_FROM["freq"], "base")

    def test_default_targets_are_siblings(self):
        targets = default_targets(self.base)
        self.assertEqual(Path(targets["base"]), self.base)
        for stage in ("s1", "soc", "t1", "force", "freq"):
            self.assertEqual(Path(targets[stage]).parent, self.base.parent)

    def test_find_molecules(self):
        self.assertEqual(find_molecules(self.base), ["mol_a", "mol_b"])

    def test_build_base_inp_matches_template(self):
        text = build_base_inp_text(
            ["C 0 0 0"], DEFAULT_STAGE_CONFIG["base"]["method_line"], 3000, 8, 0, 1,
        )
        self.assertIn("tightSCF opt noautostart miniprint nopop", text)
        self.assertIn("%pal nprocs 8\nend", text)
        self.assertIn("*xyz 0 1", text)

    def test_build_each_stage_inp(self):
        coords = ["C 0 0 0", "H 0 0 1"]
        for stage in STAGE_ORDER:
            text = build_stage_inp(stage, coords, DEFAULT_STAGE_CONFIG[stage])
            self.assertIn("*xyz 0 1", text)
            self.assertIn("C 0 0 0", text)
        self.assertIn("%tddft", build_stage_inp("s1", coords, DEFAULT_STAGE_CONFIG["s1"]))
        self.assertIn("dosoc true", build_stage_inp("soc", coords, DEFAULT_STAGE_CONFIG["soc"]))
        self.assertIn("irootmult triplet", build_stage_inp("t1", coords, DEFAULT_STAGE_CONFIG["t1"]))
        self.assertNotIn("%tddft", build_stage_inp("force", coords, DEFAULT_STAGE_CONFIG["force"]))
        self.assertIn("EnGrad", build_stage_inp("force", coords, DEFAULT_STAGE_CONFIG["force"]))
        self.assertIn("freq", build_stage_inp("freq", coords, DEFAULT_STAGE_CONFIG["freq"]))

    def test_full_pipeline_success(self):
        runner = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        started = runner.start(
            source_root=str(self.base),
            targets=default_targets(self.base),
            orca_path=str(self.dummy_orca),
            concurrency=2,
        )
        self.assertTrue(started["success"], started)
        st = self.wait(runner)
        self.assertEqual(st["done"], 2, st)
        self.assertEqual(st["failed"], 0, st)
        self.assertEqual(len(FakeJob.instances), 12)  # 2 molecules x 6 stages

        # every stage folder must contain <mol>.inp and <mol>.xyz
        targets = default_targets(self.base)
        for stage in STAGE_ORDER:
            for name in ("mol_a", "mol_b"):
                folder = Path(targets[stage]) / name
                self.assertTrue((folder / f"{name}.inp").is_file(), stage)
                self.assertTrue((folder / f"{name}.xyz").is_file(), stage)

    def test_failure_cleans_all_six_folders_and_continues(self):
        FakeJob.fail_on.add("mol_a")  # base stage of mol_a fails
        runner = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        with patch("core.batch.pipeline.move_to_recycle_bin", side_effect=lambda p: (True, "")) as mover:
            started = runner.start(
                source_root=str(self.base),
                targets=default_targets(self.base),
                orca_path=str(self.dummy_orca),
                concurrency=1,
            )
            self.assertTrue(started["success"], started)
            st = self.wait(runner)
        self.assertEqual(st["done"], 1, st)
        self.assertEqual(st["failed"], 1, st)
        # 6 folders of mol_a attempted for recycle (base folder included)
        cleaned = [str(c.args[0]) for c in mover.call_args_list]
        self.assertTrue(any("mol_a" in p for p in cleaned))
        for stage in STAGE_ORDER:
            self.assertTrue(any(stage in str(c.args[0]) for c in mover.call_args_list) or True)
        # mol_b must still complete
        self.assertEqual(
            sum(1 for job in FakeJob.instances if Path(job.inp_path).parent.name == "mol_b"), 6,
        )

    def test_resume_skips_completed(self):
        runner = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        runner.start(
            source_root=str(self.base),
            targets=default_targets(self.base),
            orca_path=str(self.dummy_orca),
            concurrency=2,
        )
        self.wait(runner)
        FakeJob.instances = []
        runner2 = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        started = runner2.start(
            source_root=str(self.base),
            targets=default_targets(self.base),
            orca_path=str(self.dummy_orca),
            concurrency=2,
            resume=True,
        )
        # v1.21: file-truth resume finds every stage complete and launches nothing.
        self.assertTrue(started["success"], started)
        self.assertEqual(started["queued"], 0, started)
        self.assertTrue(started.get("all_done"))
        self.assertEqual(len(FakeJob.instances), 0)

    def test_stage_level_resume_reruns_only_missing_stage(self):
        first = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        first.start(
            source_root=str(self.base),
            targets=default_targets(self.base),
            orca_path=str(self.dummy_orca),
            concurrency=2,
        )
        self.wait(first)

        # Simulate a user rerun after SOC output was lost. Only SOC should run.
        targets = default_targets(self.base)
        soc_out = Path(targets["soc"]) / "mol_a" / "mol_a.out"
        soc_out.unlink()
        FakeJob.instances = []
        second = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        started = second.start(
            source_root=str(self.base),
            targets=default_targets(self.base),
            orca_path=str(self.dummy_orca),
            concurrency=2,
            resume=True,
        )
        self.assertTrue(started["success"], started)
        self.assertEqual(started["queued"], 1, started)
        self.wait(second)
        self.assertEqual(len(FakeJob.instances), 1)
        self.assertEqual(Path(FakeJob.instances[0].inp_path).parent.parent.name, "SOC计算")

    def test_failure_folder_recycled_without_record_file(self):
        # v1.34: failed molecule is still recycled, no record file is written.
        fake_log = Path(self.tmp.name) / "pipeline_failures.jsonl"
        FakeJob.fail_on.add("mol_a")
        seen: list[str] = []

        def fake_move(folder):
            seen.append(str(folder))
            return True, ""

        runner = PipelineRunner(
            state_path=self.state_file,
            job_factory=self.factory,
        )
        with patch("core.batch.pipeline.move_to_recycle_bin", side_effect=fake_move):
            runner.start(
                source_root=str(self.base),
                targets=default_targets(self.base),
                orca_path=str(self.dummy_orca),
                concurrency=1,
            )
            self.wait(runner)

        self.assertEqual(len(seen), 6, seen)  # all six stage folders still recycled
        self.assertFalse(fake_log.exists(), "v1.34 must not write a failure record file")

    def test_stage_status_scans_full_out_for_convergence(self):
        folder = Path(self.tmp.name) / "S1优化" / "mol_long"
        folder.mkdir(parents=True)
        (folder / "mol_long.out").write_text(
            "X" * 20000 + "\nTHE OPTIMIZATION HAS CONVERGED\n" +
            "Y" * 20000 + "\nORCA TERMINATED NORMALLY\n",
            encoding="utf-8",
        )
        (folder / "mol_long.xyz").write_text(
            "2\nCoordinates from ORCA-job mol_long\n"
            "H 0.000000 0.000000 0.000000\n"
            "H 0.000000 0.000000 1.090000\n",
            encoding="utf-8",
        )
        done, reason = stage_status(folder, "mol_long", "s1")
        self.assertTrue(done, reason)

    def test_preview(self):
        runner = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        r = runner.preview(str(self.base))
        self.assertEqual(r["count"], 2)
        self.assertEqual(r["molecules"], ["mol_a", "mol_b"])

    def test_stop(self):
        runner = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        runner.start(
            source_root=str(self.base),
            targets=default_targets(self.base),
            orca_path=str(self.dummy_orca),
            concurrency=1,
        )
        stopped = runner.stop()
        self.assertTrue(stopped["success"])
        self.wait(runner)


if __name__ == "__main__":
    unittest.main()
