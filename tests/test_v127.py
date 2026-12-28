"""v1.29 regression tests: failure UI, notifications, stage params, run logs, cap 7."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.api import OrcaAppAPI
from core.batch.cleanup_runner import CleanupRunner
from core.batch.pipeline import PipelineRunner
from core.batch.hardware import recommend_concurrency
from core.notifications import batch_finish_message
from core.run_log import append as append_run_log


class V127Tests(unittest.TestCase):
    def test_failure_clear_and_open(self):
        # v1.34: failure record read/clear APIs removed; open-output kept.
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            self.assertFalse(hasattr(api, "pipeline_failures"))
            self.assertFalse(hasattr(api, "clear_failures"))
            self.assertFalse(api.open_failure_out(str(Path(tmp) / "missing.out"))["success"])

    def test_stage_params_roundtrip_and_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            r = api.save_stage_params("s1opt", "D:/mol", 2500, 12, 9)
            self.assertTrue(r["success"])
            self.assertEqual(r["params"]["concurrency"], 7)  # capped at 7
            self.assertEqual(api.get_settings()["settings"]["stage_params"]["s1opt"]["root"], "D:/mol")
            self.assertFalse(api.save_stage_params("bad", "" )["success"])
            self.assertTrue((Path(tmp) / "config.json").is_file())

    def test_notification_flag_and_message(self):
        self.assertEqual(batch_finish_message({"done": 2, "failed": 1, "skipped": 3}),
                         "成功 2 / 失败 1 / 跳过 3")
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            self.assertTrue(api._on_batch_finish({})["skipped"])  # disabled by default
            api.cfg["notifications_enabled"] = True
            with mock.patch("core.notifications.notify", return_value=True):
                self.assertTrue(api._on_batch_finish({"done": 1})["success"])

    def test_run_log_rolls_by_date_and_never_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            append_run_log(tmp, "run", "hello", "s1opt")
            append_run_log(tmp, "warn", "world", "")
            files = list(Path(tmp).glob("run_*.log"))
            self.assertEqual(len(files), 1)
            text = files[0].read_text(encoding="utf-8")
            self.assertIn("[RUN]", text)
            self.assertIn("[s1opt] hello", text)
            self.assertIn("world", text)
            append_run_log(None, "info", "ignored")

    def test_runners_accept_log_dir_and_finish_callback(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            cr = CleanupRunner(log_dir=tmp, on_finish=calls.append)
            cr._log("info", "line")
            self.assertTrue(list(Path(tmp).glob("run_*.log")))
            pr = PipelineRunner(log_dir=tmp, on_finish=calls.append)
            pr._log("info", "line2")
            self.assertIn("line2", list(Path(tmp).glob("run_*.log"))[0].read_text(encoding="utf-8"))

    def test_all_concurrency_caps_are_seven(self):
        # hardware recommendation never exceeds 7
        with mock.patch("core.batch.hardware.detect_gpu", return_value={"detected": False}), \
             mock.patch("core.batch.hardware.detect_orca_version", return_value={}):
            rec = recommend_concurrency("")
            self.assertLessEqual(rec["recommended"], 7)
        # pipeline / cleanup cap in source
        root = Path(__file__).resolve().parents[1]
        pipe = (root / "core" / "batch" / "pipeline.py").read_text(encoding="utf-8")
        clean = (root / "core" / "batch" / "cleanup_runner.py").read_text(encoding="utf-8")
        self.assertIn("min(7, int(concurrency))", pipe)
        self.assertIn("min(7, int(concurrency or 1))", clean)
        self.assertNotIn("min(6", pipe)
        self.assertNotIn("min(6", clean)
        # HTML inputs
        html = (root / "web" / "index.html").read_text(encoding="utf-8")
        # v1.46: the hole/electron section adds one more concurrency input;
        # v1.50 adds one for NTO generation; v1.51 one for BMP rendering.
        # v1.52 only relocates the BMP block to the VMD page (no new input).
        self.assertEqual(html.count('max="7"'), 14)
        self.assertNotIn('max="6"', html)
        self.assertNotIn('max="8"', html)
        js = (root / "web" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("Math.min(7, isNaN(n) ? 1 : n)", js)

    def test_failure_ui_wired(self):
        # v1.34: failure-record UI/API gone; notification + open-output remain.
        root = Path(__file__).resolve().parents[1]
        html = (root / "web" / "index.html").read_text(encoding="utf-8")
        js = (root / "web" / "js" / "app.js").read_text(encoding="utf-8")
        main = (root / "main.py").read_text(encoding="utf-8")
        self.assertIn('id="btnTestNotification"', html)
        for token in ('data-page="failures"', 'id="page-failures"',
                      'id="btnFailuresClear"'):
            self.assertNotIn(token, html, token)
        for token in ("api('open_failure_out'", "api('test_notification'",
                      'save_stage_params'):
            self.assertIn(token, js, token)
        for token in ('loadFailures', "api('clear_failures'", "api('pipeline_failures'"):
            self.assertNotIn(token, js, token)
        for token in ('/api/open_failure_out', '/api/test_notification',
                      '/api/save_stage_params'):
            self.assertIn(token, main, token)
        for token in ('/api/pipeline_failures', '/api/clear_failures'):
            self.assertNotIn(token, main, token)

    def test_no_preview_residue(self):
        web = Path(__file__).resolve().parents[1] / "web"
        self.assertEqual(list(web.glob("_preview_*.html")), [])


if __name__ == "__main__":
    unittest.main()
