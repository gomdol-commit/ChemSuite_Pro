"""v1.34 regression tests: failure-record feature removed by user request.

Contract confirmed with the user (game-interrogation consensus):
  1. Failure record file is NO LONGER WRITTEN by either the one-click pipeline
     or the six single-stage cleanup runners.
  2. Failed molecule folders are STILL moved to the Windows recycle bin.
  3. Throttled failure notifications are STILL emitted (on_fail callback).
  4. Existing historical pipeline_failures.jsonl is left untouched (not deleted).
  5. Failure-record UI page + nav entry + read/clear APIs are removed; the
     generic open-output backend (open_failure_out) stays for the results page.
  6. All user-facing copy no longer mentions pipeline_failures.jsonl.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI
from core.batch.pipeline import PipelineRunner
from core.batch.cleanup_runner import CleanupRunner


class FailureRecordRemovalTests(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        self.main = (ROOT / "main.py").read_text(encoding="utf-8")

    # ---- 1. no record file written ----
    def test_pipeline_failure_does_not_write_record_file(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "pipeline_failures.jsonl"
            runner = PipelineRunner(state_path=Path(d) / "state.json")
            runner._record_failure("mol_a", "base", "some error")
            self.assertFalse(log.exists(), "v1.34 must not create a failure record file")

    def test_cleanup_failure_does_not_write_record_file(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "failures.jsonl"
            runner = CleanupRunner(stage="s1opt")
            runner._record_failure("mol_a", "some error")
            self.assertFalse(log.exists(), "v1.34 must not create a failure record file")

    def test_pipeline_write_method_no_longer_references_record(self):
        src = (ROOT / "core" / "batch" / "pipeline.py").read_text(encoding="utf-8")
        start = src.index("    def _record_failure(")
        end = src.index("    def ", start + 8)
        body = src[start:end]
        self.assertNotIn("failure_log_path.open", body)
        self.assertNotIn("json.dumps", body)

    def test_cleanup_write_method_no_longer_references_record(self):
        src = (ROOT / "core" / "batch" / "cleanup_runner.py").read_text(encoding="utf-8")
        start = src.index("    def _record_failure(")
        end = src.index("    def ", start + 8)
        body = src[start:end]
        self.assertNotIn("failure_log_path.open", body)
        self.assertNotIn("json.dumps", body)

    # ---- 2 & 3. cleanup + notification retained ----
    def test_pipeline_failure_still_notifies(self):
        seen = []
        with tempfile.TemporaryDirectory() as d:
            runner = PipelineRunner(
                state_path=Path(d) / "state.json",
                on_fail=lambda name, stage, reason: seen.append((name, stage, reason)),
            )
            runner._record_failure("mol_a", "soc", "SCF not converged")
        self.assertEqual(seen, [("mol_a", "soc", "SCF not converged")])

    def test_cleanup_failure_still_notifies(self):
        seen = []
        with tempfile.TemporaryDirectory() as d:
            runner = CleanupRunner(
                stage="molgen",
                on_fail=lambda name, stage, reason: seen.append((name, stage, reason)),
            )
            runner._record_failure("mol_a", "bad inp")
        self.assertEqual(seen, [("mol_a", "molgen", "bad inp")])

    def test_cleanup_still_recycles_failed_folder(self):
        """End-to-end: a failed single-stage molecule is still recycled."""
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "mol").mkdir()
            moved = []
            runner = CleanupRunner(stage="molgen")
            with mock.patch("core.batch.cleanup_runner.OrcaJob") as job_cls, \
                 mock.patch("core.batch.cleanup_runner.move_to_recycle_bin",
                            side_effect=lambda p: (moved.append(str(p)), (True, ""))[1]), \
                 mock.patch("core.batch.cleanup_runner.apply_run_params", return_value=False):
                inst = mock.MagicMock()
                inst.state = "error"
                inst._thread = None
                inst.status.return_value = {
                    "state": "error", "normal_end": False,
                    "optimization_converged": None, "returncode": 1,
                }
                job_cls.return_value = inst
                inp = base / "mol" / "mol.inp"
                inp.write_text("! test\n", encoding="utf-8")
                runner._loop([("mol", inp)], "fake-orca", "", 1000, 1)
            self.assertEqual(len(moved), 1, "failed folder must still be recycled")

    # ---- 4. existing history file untouched ----
    def test_existing_history_file_not_deleted_by_api(self):
        with tempfile.TemporaryDirectory() as d:
            api = OrcaAppAPI(d)
            self.assertFalse(hasattr(api, "pipeline_failure_path"))
            hist = Path(d) / "pipeline_failures.jsonl"
            hist.write_text('{"molecule":"old"}\n', encoding="utf-8")
            # constructing the API and reading status must not remove it
            api.pipeline_status()
            self.assertTrue(hist.is_file(), "historical record file must be left alone")

    # ---- 5. UI + API removal, open-output retained ----
    def test_failure_page_and_nav_removed(self):
        for token in ('data-page="failures"', 'id="page-failures"',
                      'id="btnFailuresClear"', 'id="btnFailuresRefresh"',
                      'failuresBody', 'failuresCount'):
            self.assertNotIn(token, self.html, f"UI token should be gone: {token}")
        for token in ('loadFailures', "api('clear_failures'", "api('pipeline_failures'"):
            self.assertNotIn(token, self.js, f"JS token should be gone: {token}")

    def test_failure_read_clear_apis_removed(self):
        with tempfile.TemporaryDirectory() as d:
            api = OrcaAppAPI(d)
            self.assertFalse(hasattr(api, "pipeline_failures"))
            self.assertFalse(hasattr(api, "clear_failures"))
        for token in ('/api/pipeline_failures', '/api/clear_failures',
                      'r_pipeline_failures', 'r_clear_failures'):
            self.assertNotIn(token, self.main, f"route should be gone: {token}")

    def test_open_output_backend_retained_for_results_page(self):
        with tempfile.TemporaryDirectory() as d:
            api = OrcaAppAPI(d)
            out = Path(d) / "mol.out"
            out.write_text("ORCA TERMINATED NORMALLY\n", encoding="utf-8")
            with mock.patch("os.startfile") as starter:
                r = api.open_failure_out(str(out))
            self.assertTrue(r["success"])
            starter.assert_called_once_with(str(out))
        self.assertIn("api('open_failure_out'", self.js)
        self.assertIn("/api/open_failure_out", self.main)

    def test_status_no_longer_exposes_failure_log_path(self):
        with tempfile.TemporaryDirectory() as d:
            runner = PipelineRunner(state_path=Path(d) / "state.json")
            self.assertNotIn("failure_log", runner.status())

    # ---- 6. copy + version ----
    def test_no_user_copy_mentions_record_file(self):
        for token in ('pipeline_failures.jsonl', '失败记录', '失败先写入'):
            self.assertNotIn(token, self.html, f"stale copy in HTML: {token}")
            self.assertNotIn(token, self.js, f"stale copy in JS: {token}")

    def test_version_bumped_to_134(self):
        with tempfile.TemporaryDirectory() as d:
            info = OrcaAppAPI(d).get_app_info()
        self.assertIn("1.84", info["version"])
        self.assertIn("FailureLogRemoved", info["version"])

    def test_notification_still_wired_through_api(self):
        with tempfile.TemporaryDirectory() as d:
            api = OrcaAppAPI(d)
            api.cfg["notifications_enabled"] = True
            with mock.patch("core.notifications.notify", return_value={"success": True}):
                r = api._fail_notifier("mol_a", "s1", "bad")
            self.assertTrue(r["success"])


if __name__ == "__main__":
    unittest.main()
