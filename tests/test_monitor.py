"""v1.19: stage timing / ETA aggregation and real-time system metrics."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.api import OrcaAppAPI
from core import system_metrics
from core.batch.pipeline import PipelineRunner, STAGE_ORDER


class TestProgressSummary(unittest.TestCase):
    def _snap(self, **overrides):
        base = {
            "running": True, "total": 2, "done": 1, "failed": 0, "skipped": 0,
            "concurrency": 2, "started_at": 1000.0, "finished_at": None,
            "slots": [
                {"slot": 1, "molecule": "mol_a", "stage": "SOC计算", "status": "running"},
                {"slot": 2, "molecule": "", "stage": "", "status": "idle"},
            ],
            "molecules": {
                "mol_a": {
                    "status": "pending",
                    "stages": {"base": "done", "s1": "done"},
                    "times": {"base": 60.0, "s1": 120.0},
                },
                "mol_b": {
                    "status": "done",
                    "stages": {s: "done" for s in STAGE_ORDER},
                    "times": {s: 90.0 for s in STAGE_ORDER},
                },
            },
        }
        base.update(overrides)
        return base

    def test_focus_from_running_slot(self):
        s = PipelineRunner._progress_summary(self._snap())
        self.assertEqual(s["focus_molecule"], "mol_a")
        self.assertEqual(s["focus_stage"], "SOC计算")

    def test_stage_times_exposed_for_focus(self):
        s = PipelineRunner._progress_summary(self._snap())
        self.assertEqual(s["stage_times"], {"base": 60.0, "s1": 120.0})
        self.assertEqual(s["stage_states"], {"base": "done", "s1": "done"})

    def test_progress_includes_partial_credit(self):
        s = PipelineRunner._progress_summary(self._snap())
        # 1 complete molecule + 2/6 of the in-flight one, out of 2 total
        self.assertAlmostEqual(s["progress"], 100.0 * (1 + 2 / 6) / 2, places=1)

    def test_eta_uses_recorded_stage_average(self):
        s = PipelineRunner._progress_summary(self._snap())
        # avg stage = (60+120+6*90)/8 = 90 s; remaining = 4 stages; /2 slots = 180 s
        self.assertEqual(s["eta_seconds"], 180)

    def test_eta_none_when_no_timing_data(self):
        snap = self._snap(molecules={"mol_a": {"status": "pending", "stages": {}, "times": {}}})
        s = PipelineRunner._progress_summary(snap)
        self.assertIsNone(s["eta_seconds"])

    def test_elapsed_seconds(self):
        with mock.patch("core.batch.pipeline.time.time", return_value=1030.0):
            s = PipelineRunner._progress_summary(self._snap())
        self.assertEqual(s["elapsed_seconds"], 30)

    def test_status_merges_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = PipelineRunner()
            snap = runner.status()
            self.assertIn("progress", snap)
            self.assertIn("eta_seconds", snap)
            self.assertIn("stage_times", snap)


class TestSystemMetrics(unittest.TestCase):
    def test_sample_all_shape(self):
        m = system_metrics.sample_all()
        self.assertTrue(m["success"])
        for key in ("cpu", "memory", "gpu", "time"):
            self.assertIn(key, m)
        for key in ("percent", "cores"):
            self.assertIn(key, m["cpu"])
        for key in ("percent", "used_gb", "total_gb"):
            self.assertIn(key, m["memory"])
        for key in ("available", "percent"):
            self.assertIn(key, m["gpu"])

    def test_cpu_percent_range(self):
        cpu = system_metrics.sample_cpu(interval=0.05)
        p = cpu["percent"]
        self.assertTrue(p is None or 0.0 <= p <= 100.0)

    def test_gpu_unavailable_is_explicit(self):
        with mock.patch("core.system_metrics.subprocess.run", side_effect=OSError("no smi")):
            gpu = system_metrics.sample_gpu()
        self.assertFalse(gpu["available"])
        self.assertIsNone(gpu["percent"])

    def test_api_exposes_system_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            r = api.system_metrics()
            self.assertTrue(r["success"])
            self.assertIn("cpu", r)


if __name__ == "__main__":
    unittest.main()
