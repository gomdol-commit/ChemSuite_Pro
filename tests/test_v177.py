"""v1.77: rename the REAL freq directory "振动计算" -> "振动" everywhere.

User will rename the folder on disk too; the app must be fully in sync:
  - DEFAULT_DIR_NAMES['freq'] == '振动' (default generated path uses it)
  - hardcoded freqTargetRoot value path ends with '振动'
  - no '振动计算' remains anywhere in the shipped source
  - saved config paths ending in '振动计算' auto-migrate to '振动'
    (pipeline_targets, stage_params roots, top-level freq_target_root);
    mid-path components and other paths untouched; idempotent; no disk write.
  - version bumped to 1.77 with RealDirRename tag
"""
import copy
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI  # noqa: E402
from core.batch.pipeline import DEFAULT_DIR_NAMES, STAGE_LABELS  # noqa: E402

HTML = (ROOT / "web/index.html").read_text(encoding="utf-8")
SRC_FILES = ["web/index.html", "web/js/app.js",
             "core/batch/pipeline.py", "core/batch/freq_generator.py",
             "core/batch/directory_audit.py"]
API_SRC = (ROOT / "backend/api.py").read_text(encoding="utf-8")


class DirRenameTests(unittest.TestCase):
    def test_no_old_name_anywhere(self):
        for rel in SRC_FILES:
            self.assertNotIn("振动计算", (ROOT / rel).read_text(encoding="utf-8"), rel)
        # api.py: the old name may only appear within +/-6 lines of the
        # migration helper (its comment and the match constant). Nowhere else.
        lines = API_SRC.splitlines()
        hits = [i for i, ln in enumerate(lines) if "振动计算" in ln]
        def_line = next(i for i, ln in enumerate(lines)
                        if "def _migrate_vib_dir_name" in ln)
        self.assertTrue(hits, "migration match constant must exist")
        for i in hits:
            self.assertLessEqual(abs(i - def_line), 6,
                                 "old name outside migration helper at line " + str(i + 1))

    def test_default_dir_name_changed(self):
        self.assertEqual(DEFAULT_DIR_NAMES["freq"], "振动")
        self.assertEqual(STAGE_LABELS["freq"], "振动")

    def test_hardcoded_path_ends_vibration(self):
        self.assertIn(r'value="D:\ORCA_Work\振动"', HTML)


class MigrationTests(unittest.TestCase):
    def test_saved_paths_migrated(self):
        cfg = {
            "pipeline_targets": {"freq": r"C:\DELL\ORCA计算\振动计算",
                                 "base": r"C:\DELL\ORCA计算\优化基态"},
            "stage_params": {
                "freqopt": {"root": r"D:\data\振动计算",
                            "target_root": r"D:\other\振动计算\sub"},
                "molgen": {"root": r"C:\some\振动计算"},
            },
            "freq_target_root": r"E:\振动计算",
        }
        OrcaAppAPI._migrate_vib_dir_name(cfg)
        self.assertEqual(cfg["pipeline_targets"]["freq"], r"C:\DELL\ORCA计算\振动")
        self.assertEqual(cfg["pipeline_targets"]["base"], r"C:\DELL\ORCA计算\优化基态")
        self.assertEqual(cfg["stage_params"]["freqopt"]["root"], r"D:\data\振动")
        # mid-path component left alone
        self.assertEqual(cfg["stage_params"]["freqopt"]["target_root"],
                         r"D:\other\振动计算\sub")
        self.assertEqual(cfg["stage_params"]["molgen"]["root"], r"C:\some\振动")
        self.assertEqual(cfg["freq_target_root"], r"E:\振动")

    def test_idempotent(self):
        cfg = {"pipeline_targets": {"freq": r"C:\x\振动计算"}}
        OrcaAppAPI._migrate_vib_dir_name(cfg)
        before = copy.deepcopy(cfg)
        OrcaAppAPI._migrate_vib_dir_name(cfg)
        self.assertEqual(cfg, before)


class VersionTests(unittest.TestCase):
    def test_version(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("RealDirRename", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
