"""v1.30 regression tests: pre-run six/five stage mode for the one-click pipeline.

Contract confirmed with the user:
  1. The mode is selected BEFORE a run; five means base -> force, no freq.
  2. Five-stage completion / resume / failure cleanup never touch freq folders.
  3. Progress, ETA, timeline, step count and UI labels follow the chosen count.
  4. The choice is persisted and defaults to six for legacy callers/states.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend.api import OrcaAppAPI
from core.batch import FIVE_STAGE_ORDER, STAGE_ORDER, normalize_stages, stage_mode
from core.batch.pipeline import PipelineRunner, default_targets
from test_pipeline import FakeJob, make_source


class TestStageModeResolution(unittest.TestCase):
    def test_defaults_and_named_modes(self):
        self.assertEqual(normalize_stages(None), STAGE_ORDER)
        self.assertEqual(normalize_stages("six"), STAGE_ORDER)
        self.assertEqual(normalize_stages("five"), FIVE_STAGE_ORDER)
        self.assertEqual(normalize_stages({"mode": "five"}), FIVE_STAGE_ORDER)

    def test_explicit_list_is_canonicalised_and_unknown_falls_back(self):
        self.assertEqual(
            normalize_stages(["force", "base", "s1", "t1", "soc"]), FIVE_STAGE_ORDER,
        )
        self.assertEqual(normalize_stages(["freq"]), STAGE_ORDER)
        self.assertEqual(normalize_stages("bogus"), STAGE_ORDER)
        self.assertEqual(stage_mode("five"), "five")
        self.assertEqual(stage_mode(None), "six")


class TestFiveStagePipeline(unittest.TestCase):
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

    @staticmethod
    def factory(*args, **kwargs):
        return FakeJob(*args, **kwargs)

    @staticmethod
    def wait(runner, timeout=8):
        end = time.time() + timeout
        while time.time() < end:
            st = runner.status()
            if not st["running"]:
                return st
            time.sleep(0.02)
        return runner.status()

    def test_five_stage_run_skips_freq_completely(self):
        runner = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        started = runner.start(
            source_root=str(self.base), targets=default_targets(self.base),
            orca_path=str(self.dummy_orca), concurrency=2, active_stages="five",
        )
        self.assertTrue(started["success"], started)
        st = self.wait(runner)
        self.assertEqual(st["done"], 2, st)
        self.assertEqual(st["active_stages"], list(FIVE_STAGE_ORDER))
        self.assertEqual(st["stage_mode"], "five")
        self.assertEqual(st["progress"], 100.0, st)
        self.assertEqual(len(FakeJob.instances), 10)  # 2 molecules x 5 stages
        self.assertFalse(any("振动计算" in job.inp_path for job in FakeJob.instances))
        self.assertFalse((Path(default_targets(self.base)["freq"]) / "mol_a").exists())

    def test_failure_cleanup_leaves_freq_folder_untouched(self):
        FakeJob.fail_on.add("mol_a")
        targets = default_targets(self.base)
        freq_folder = Path(targets["freq"]) / "mol_a"
        freq_folder.mkdir(parents=True)
        sentinel = freq_folder / "mol_a.out"
        sentinel.write_text("ORCA TERMINATED NORMALLY\n", encoding="utf-8")

        runner = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        with mock.patch("core.batch.pipeline.move_to_recycle_bin",
                        side_effect=lambda p: (True, "")) as mover:
            runner.start(
                source_root=str(self.base), targets=targets,
                orca_path=str(self.dummy_orca), concurrency=1,
                active_stages="five",
            )
            st = self.wait(runner)
        self.assertEqual(st["failed"], 1, st)
        self.assertEqual(st["done"], 1, st)
        cleaned = [str(c.args[0]) for c in mover.call_args_list]
        self.assertEqual(len(cleaned), 5, cleaned)
        self.assertFalse(any("振动计算" in p for p in cleaned), cleaned)
        self.assertTrue(sentinel.is_file(), "five-stage cleanup must never touch freq")

    def test_state_persists_active_stages_and_legacy_state_defaults_to_six(self):
        runner = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        runner.start(
            source_root=str(self.base), targets=default_targets(self.base),
            orca_path=str(self.dummy_orca), concurrency=1, active_stages="five",
        )
        self.wait(runner)
        saved = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["active_stages"], list(FIVE_STAGE_ORDER))

        legacy = {"version": 1, "source_root": str(self.base), "molecules": {}}
        self.state_file.write_text(json.dumps(legacy), encoding="utf-8")
        legacy_runner = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        self.assertEqual(legacy_runner.status()["active_stages"], list(STAGE_ORDER))
        self.assertEqual(legacy_runner.status()["stage_mode"], "six")

    def test_preview_only_reports_selected_stages(self):
        runner = PipelineRunner(job_factory=self.factory)
        result = runner.preview(str(self.base), active_stages="five")
        self.assertEqual(result["stage_mode"], "five")
        self.assertEqual(set(result["stages"]["mol_a"]), set(FIVE_STAGE_ORDER))
        self.assertNotIn("freq", result["stages"]["mol_a"])

    def test_progress_uses_five_stage_denominator(self):
        runner = PipelineRunner(state_path=self.state_file, job_factory=self.factory)
        runner.start(
            source_root=str(self.base), targets=default_targets(self.base),
            orca_path=str(self.dummy_orca), concurrency=2, active_stages="six",
        )
        self.wait(runner)
        # After a six-stage run, a five-stage mode treats the 5 done stages as 100%.
        snap = runner.status()
        snap["active_stages"] = list(FIVE_STAGE_ORDER)
        summary = PipelineRunner._progress_summary(snap)
        self.assertEqual(summary["progress"], 100.0)


class TestFiveStageAPI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = OrcaAppAPI(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_save_mode_persists_to_config(self):
        result = self.api.save_pipeline_mode("five")
        self.assertTrue(result["success"])
        self.assertEqual(result["mode"], "five")
        cfg = self.api.pipeline_config()
        self.assertEqual(cfg["mode"], "five")
        self.assertEqual(cfg["active_stages"], list(FIVE_STAGE_ORDER))
        on_disk = json.loads((Path(self.tmp.name) / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["pipeline_mode"], "five")

    def test_start_passes_active_stages_and_remembers_mode(self):
        with mock.patch.object(self.api.pipeline, "start",
                               return_value={"success": True, "queued": 1, "slots": 1}) as started:
            result = self.api.pipeline_start("D:/mol", {}, 3, {}, True, "five")
        self.assertTrue(result["success"])
        self.assertEqual(started.call_args.kwargs["active_stages"], FIVE_STAGE_ORDER)
        self.assertEqual(started.call_args.kwargs["concurrency"], 3)
        self.assertEqual(self.api.pipeline_config()["mode"], "five")

    def test_legacy_start_defaults_to_six(self):
        with mock.patch.object(self.api.pipeline, "start",
                               return_value={"success": True}) as started:
            self.api.pipeline_start("D:/mol", {}, 1, {}, True)
        self.assertEqual(started.call_args.kwargs["active_stages"], STAGE_ORDER)
        self.assertEqual(self.api.pipeline_config()["mode"], "six")

    def test_preview_uses_saved_mode(self):
        self.api.save_pipeline_mode("five")
        with mock.patch.object(self.api.pipeline, "preview",
                               return_value={"success": True}) as preview:
            self.api.pipeline_preview("D:/mol", {})
        self.assertEqual(preview.call_args.args[2], "five")

    def test_home_label_shows_selected_mode(self):
        with mock.patch.object(self.api.pipeline, "status",
                               return_value={"running": True, "stage_mode": "five",
                                             "done": 1, "total": 4, "failed": 0}):
            home = self.api.home_status()
        self.assertIn("前五阶段", home["pages"][0]["label"])


class TestStageModeFrontend(unittest.TestCase):
    def setUp(self):
        web = ROOT / "web"
        self.html = (web / "index.html").read_text(encoding="utf-8")
        self.js = (web / "js" / "app.js").read_text(encoding="utf-8")

    def test_mode_radios_and_dynamic_labels_exist(self):
        for marker in ('id="pipeModeSix"', 'id="pipeModeFive"', 'id="pipeModeTitle"',
                       'id="pipeModeSub"', 'id="pipeStageSummary"', 'id="pipeHomeStepDesc"'):
            self.assertIn(marker, self.html, marker)

    def test_js_helpers_wired(self):
        for token in ("function pipeMode(", "function activeStages(",
                      "function applyPipeModeUI(", "function setPipeMode(",
                      "save_pipeline_mode", "data-stage="):
            self.assertIn(token, self.js, token)
        self.assertIn("PIPE_ORDER.slice(0, 5)", self.js)
        self.assertIn("mode: pipeMode()", self.js)

    def test_pipeline_start_opt_key_order_matches_backend_signature(self):
        # pywebview passes opts positionally in Object.keys() order.
        block = self.js.split("var r = await api('pipeline_start', {", 1)[1].split("});", 1)[0]
        keys = [line.strip().split(":", 1)[0] for line in block.strip().splitlines() if ":" in line]
        self.assertEqual(
            keys, ["source_root", "targets", "concurrency", "stages", "resume", "mode"],
        )

    def test_confirm_and_step_count_are_dynamic(self):
        self.assertIn("keys.length + ' 个阶段文件夹直接移入回收站", self.js)
        self.assertIn("' / ' + keys.length + ' 步'", self.js)
        self.assertNotIn("STAGE_KEYS", self.js)


if __name__ == "__main__":
    unittest.main()
