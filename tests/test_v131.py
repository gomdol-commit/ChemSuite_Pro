"""v1.31 regression tests: final six-directory molecule alignment.

Contract confirmed with the user:
  1. Manual only; the preview is read-only and shows all affected folders.
  2. The common molecule set (intersection of six directories) is kept; any
     molecule missing from at least one stage is removed from ALL six.
  3. Removal moves the whole folder to the recycle bin (recoverable), with a
     log entry; a stale token / missing confirm refuses to act.
  4. An empty intersection (missing directory) is refused to avoid a wipe.
  5. Five-stage mode does not restrict the check but adds a preview warning.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend.api import OrcaAppAPI
from core.batch import STAGE_ORDER, STAGE_LABELS, apply_alignment, audit_directories
from core.batch.directory_audit import resolve_stage_roots


class AlignmentFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.parent = Path(self.tmp.name) / "batch"
        self.parent.mkdir()
        self.roots = resolve_stage_roots(self.parent / "优化基态")
        self.base = self.roots["base"]

    def tearDown(self):
        self.tmp.cleanup()

    def seed(self, mapping):
        """Create molecule folders: {stage: [name, ...]}."""
        for stage, names in mapping.items():
            root = Path(self.roots[stage])
            root.mkdir(parents=True, exist_ok=True)
            for name in names:
                (root / name).mkdir(parents=True, exist_ok=True)

    def seed_all(self, names):
        self.seed({stage: list(names) for stage in STAGE_ORDER})


class TestAuditPreview(AlignmentFixture):
    def test_empty_root_is_rejected(self):
        r = audit_directories("")
        self.assertFalse(r["success"])
        self.assertIn("根目录", r["error"])

    def test_aligned_directories_report_no_removals(self):
        self.seed_all(["mol_a", "mol_b"])
        r = audit_directories(self.base)
        self.assertTrue(r["success"])
        self.assertTrue(r["aligned"])
        self.assertEqual(r["common_count"], 2)
        self.assertEqual(r["remove_count"], 0)
        self.assertTrue(r["safe"])
        self.assertTrue(r["token"])

    def test_intersection_based_removal_lists_all_six_directories(self):
        self.seed({
            "base": ["mol_a", "mol_b", "mol_c"],
            "s1": ["mol_a", "mol_b"],
            "soc": ["mol_a", "mol_b", "mol_c"],
            "t1": ["mol_a", "mol_b", "mol_c"],
            "force": ["mol_a", "mol_b", "mol_c"],
            "freq": ["mol_a", "mol_b", "mol_c"],
        })
        r = audit_directories(self.base)
        self.assertEqual(r["common_count"], 2)
        self.assertEqual(r["remove_count"], 1)
        self.assertEqual(r["remove"][0]["name"], "mol_c")
        self.assertEqual(
            r["remove"][0]["stages"], ["base", "soc", "t1", "force", "freq"],
        )
        self.assertEqual(len(r["remove"][0]["folders"]), 5)
        self.assertFalse(r["aligned"])
        self.assertTrue(r["safe"])

    def test_preview_is_read_only(self):
        self.seed_all(["mol_a"])
        (Path(self.roots["s1"]) / "mol_b").mkdir()
        with mock.patch("core.batch.directory_audit.move_to_recycle_bin") as mover:
            r = audit_directories(self.base)
        self.assertTrue(r["success"])
        mover.assert_not_called()
        self.assertTrue((Path(self.roots["s1"]) / "mol_b").is_dir())
        self.assertTrue(r["remove_count"] > 0)

    def test_empty_intersection_is_flagged_unsafe(self):
        self.seed_all(["mol_a"])
        shutil.rmtree(Path(self.roots["freq"]) / "mol_a")  # freq exists but is empty
        r = audit_directories(self.base)
        self.assertTrue(r["empty_common"])
        self.assertFalse(r["safe"])
        self.assertIn("交集为空", r["reason"])

    def test_missing_directory_is_reported(self):
        self.seed_all(["mol_a"])
        shutil.rmtree(self.roots["freq"])
        r = audit_directories(self.base)
        self.assertIn("振动", r["missing_dirs"])
        self.assertFalse(r["safe"])

    def test_saved_target_override_is_honoured(self):
        self.seed_all(["mol_a"])
        alt = self.parent / "自定义振动"
        alt.mkdir()
        (alt / "mol_a").mkdir()
        r = audit_directories(self.base, {"freq": str(alt)})
        self.assertTrue(r["safe"])
        self.assertEqual(r["dirs"][5]["path"], str(alt))


class TestApplyAlignment(AlignmentFixture):
    def _recycle_side_effect(self, recycle):
        def _move(path):
            src = Path(path)
            dst = recycle / (src.parent.name + "__" + src.name)
            shutil.move(str(src), str(dst))
            return True, ""
        return _move

    def test_confirm_required(self):
        self.seed_all(["mol_a"])
        r = audit_directories(self.base)
        with mock.patch("core.batch.directory_audit.move_to_recycle_bin") as mover:
            out = apply_alignment(self.base, confirm=False, token=r["token"])
        self.assertFalse(out["success"])
        mover.assert_not_called()

    def test_stale_token_is_refused(self):
        self.seed_all(["mol_a"])
        r = audit_directories(self.base)
        (Path(self.roots["base"]) / "mol_b").mkdir()  # change after preview
        with mock.patch("core.batch.directory_audit.move_to_recycle_bin") as mover:
            out = apply_alignment(self.base, confirm=True, token=r["token"])
        self.assertFalse(out["success"])
        self.assertIn("重新执行", out["error"])
        mover.assert_not_called()

    def test_empty_intersection_refuses_execution(self):
        self.seed_all(["mol_a"])
        shutil.rmtree(Path(self.roots["freq"]) / "mol_a")
        r = audit_directories(self.base)
        with mock.patch("core.batch.directory_audit.move_to_recycle_bin") as mover:
            out = apply_alignment(self.base, confirm=True, token=r["token"])
        self.assertFalse(out["success"])
        mover.assert_not_called()

    def test_removes_whole_folders_from_all_six_and_ends_aligned(self):
        self.seed_all(["mol_a", "mol_b"])
        (Path(self.roots["base"]) / "mol_c").mkdir()
        (Path(self.roots["freq"]) / "mol_c").mkdir()
        (Path(self.roots["freq"]) / "mol_c" / "mol_c.out").write_text(
            "ORCA TERMINATED NORMALLY\n", encoding="utf-8"
        )
        r = audit_directories(self.base)
        recycle = self.parent / "recycle"
        recycle.mkdir()
        with mock.patch("core.batch.directory_audit.move_to_recycle_bin",
                        side_effect=self._recycle_side_effect(recycle)) as mover:
            out = apply_alignment(
                self.base, confirm=True, token=r["token"], log_dir=str(self.tmp.name)
            )
        self.assertTrue(out["success"], out)
        self.assertEqual(out["moved_count"], 2)
        self.assertEqual(out["failed_count"], 0)
        moved_paths = [str(c.args[0]) for c in mover.call_args_list]
        self.assertTrue(any(str(Path(self.roots["base"]) / "mol_c") == p for p in moved_paths))
        self.assertTrue(any(str(Path(self.roots["freq"]) / "mol_c") == p for p in moved_paths))
        # The .out file went with the folder, not left behind.
        self.assertFalse((Path(self.roots["freq"]) / "mol_c").exists())
        after = audit_directories(self.base)
        self.assertTrue(after["aligned"])
        self.assertEqual(after["remove_count"], 0)
        for stage in STAGE_ORDER:
            self.assertEqual(after["dirs"][STAGE_ORDER.index(stage)]["count"], 2)
        log_text = "\n".join(
            p.read_text(encoding="utf-8") for p in Path(self.tmp.name).glob("run_*.log")
        )
        self.assertIn("最终检验", log_text)

    def test_aligned_batch_needs_no_moves(self):
        self.seed_all(["mol_a"])
        r = audit_directories(self.base)
        with mock.patch("core.batch.directory_audit.move_to_recycle_bin") as mover:
            out = apply_alignment(self.base, confirm=True, token=r["token"])
        self.assertTrue(out["success"])
        self.assertEqual(out["moved_count"], 0)
        mover.assert_not_called()

    def test_failed_mover_is_reported(self):
        self.seed_all(["mol_a"])
        (Path(self.roots["s1"]) / "mol_b").mkdir()
        r = audit_directories(self.base)
        with mock.patch("core.batch.directory_audit.move_to_recycle_bin",
                        return_value=(False, "拒绝访问")):
            out = apply_alignment(self.base, confirm=True, token=r["token"])
        self.assertFalse(out["success"])
        self.assertEqual(out["failed_count"], 1)
        self.assertIn("拒绝访问", out["failed"][0]["error"])


class TestAlignmentAPI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = OrcaAppAPI(self.tmp.name)
        self.parent = Path(self.tmp.name) / "batch"
        self.parent.mkdir()
        self.roots = resolve_stage_roots(self.parent / "优化基态")

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self):
        for stage in STAGE_ORDER:
            root = Path(self.roots[stage]); root.mkdir(parents=True, exist_ok=True)
            (root / "mol_a").mkdir(exist_ok=True)

    def test_preview_uses_saved_root_and_five_mode_warning(self):
        self._seed()
        self.api.cfg["pipeline_source_root"] = self.roots["base"]
        six = self.api.directory_audit()
        self.assertTrue(six["success"])
        self.assertEqual(six["mode"], "six")
        self.assertEqual(six["mode_warning"], "")
        five = self.api.directory_audit(mode="five")
        self.assertEqual(five["mode"], "five")
        self.assertIn("前五阶段", five["mode_warning"])

    def test_apply_blocks_while_batch_running(self):
        self._seed()
        with mock.patch.object(self.api, "_any_batch_running",
                               return_value="一键流水"):
            out = self.api.directory_audit_apply(confirm=True, token="x")
        self.assertFalse(out["success"])
        self.assertIn("一键流水", out["error"])

    def test_apply_passes_confirm_token_and_log_dir(self):
        self._seed()
        r = self.api.directory_audit(self.roots["base"])
        with mock.patch("backend.api.apply_alignment",
                        return_value={"success": True, "moved": [], "failed": []}) as applied:
            out = self.api.directory_audit_apply(
                self.roots["base"], confirm=True, token=r["token"]
            )
        self.assertTrue(out["success"])
        kw = applied.call_args.kwargs
        self.assertTrue(kw["confirm"])
        self.assertEqual(kw["token"], r["token"])
        self.assertEqual(kw["log_dir"], self.api.log_dir)

    def test_version_bumped(self):
        self.assertIn("1.84", self.api.get_app_info()["version"])


class TestAlignmentFrontend(unittest.TestCase):
    def setUp(self):
        web = ROOT / "web"
        self.html = (web / "index.html").read_text(encoding="utf-8")
        self.js = (web / "js" / "app.js").read_text(encoding="utf-8")
        self.css = (web / "css" / "styles.css").read_text(encoding="utf-8")

    def test_button_and_modal_markup_exist(self):
        for marker in ('id="btnPipeAudit"', 'id="auditModal"', 'id="auditModalBody"',
                       'id="auditBtnApply"', 'id="auditBtnCancel"'):
            self.assertIn(marker, self.html, marker)
        self.assertIn(".modal-backdrop", self.css)

    def test_preview_then_confirm_flow(self):
        for token in ("function openAuditPreview(", "function renderAuditPreview(",
                      "function confirmAuditApply(", "function closeAuditModal(",
                      "directory_audit", "directory_audit_apply",
                      "auditBtnApply').disabled = !canApply"):
            self.assertIn(token, self.js, token)
        self.assertIn("confirm: true", self.js)

    def test_opt_key_order_matches_backend_signatures(self):
        preview = self.js.split("api('directory_audit', {", 1)[1].split("});", 1)[0]
        keys = [line.strip().split(":", 1)[0] for line in preview.strip().splitlines() if ":" in line]
        self.assertEqual(keys, ["source_root", "targets", "mode"])
        apply = self.js.split("api('directory_audit_apply', {", 1)[1].split("});", 1)[0]
        keys = [line.strip().split(":", 1)[0] for line in apply.strip().splitlines() if ":" in line]
        self.assertEqual(keys, ["source_root", "targets", "confirm", "token", "mode"])

    def test_help_text_mentions_recycle_bin_and_safety(self):
        self.assertIn("最终检验并对齐目录", self.html)
        self.assertIn("回收站", self.html)
        self.assertIn("交集为空", self.html)


if __name__ == "__main__":
    unittest.main()
