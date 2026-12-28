"""v1.76: rename all in-app display text "振动计算" -> "振动".

User asked to change every UI occurrence (pipeline six/five stages, audit
labels, standalone page, toasts, errors) to "振动". Real directory name and
disk path stay "振动计算" (DEFAULT_DIR_NAMES and the input value path).

Covers:
  - no display "振动计算" remains in HTML/JS/api/freq_generator/STAGE_LABELS
  - real directory name DEFAULT_DIR_NAMES['freq'] still '振动计算'
  - real disk path in index.html input value still contains '振动计算'
  - STAGE_LABELS['freq'] == '振动' but dir name decoupled (audit still works)
  - version bumped to 1.76 with LabelRename tag
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI  # noqa: E402
from core.batch.pipeline import STAGE_LABELS, DEFAULT_DIR_NAMES  # noqa: E402

HTML = (ROOT / "web/index.html").read_text(encoding="utf-8")
JS = (ROOT / "web/js/app.js").read_text(encoding="utf-8")
API_SRC = (ROOT / "backend/api.py").read_text(encoding="utf-8")
FREQ_SRC = (ROOT / "core/batch/freq_generator.py").read_text(encoding="utf-8")
PIPE_SRC = (ROOT / "core/batch/pipeline.py").read_text(encoding="utf-8")


class RenameTests(unittest.TestCase):
    def test_no_display_text_left(self):
        self.assertNotIn("振动计算", JS)
        self.assertNotIn("振动计算", FREQ_SRC)
        # v1.77: real dir name also renamed -> no old name in pipeline at all
        self.assertNotIn("振动计算", PIPE_SRC)

    def test_html_no_old_path(self):
        # v1.77: even the real path value now ends with 振动
        self.assertNotIn("振动计算", HTML)
        self.assertIn('id="freqTargetRoot"', HTML)
        self.assertIn('value="D:\\ORCA_Work\\振动"', HTML)
        self.assertIn('placeholder="选择 振动 输出根目录"', HTML)

    def test_display_label_renamed(self):
        self.assertEqual(STAGE_LABELS["freq"], "振动")
        self.assertIn("freq: '振动'", JS)  # PIPE_LABELS

    def test_real_dir_name_renamed(self):
        # v1.77: real dir name changed too (user renames folder on disk)
        self.assertEqual(DEFAULT_DIR_NAMES["freq"], "振动")


class VersionTests(unittest.TestCase):
    def test_version(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("LabelRename", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
