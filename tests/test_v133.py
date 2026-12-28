"""v1.33 regression tests: CSV export only contains successful molecules.

Contract confirmed with the user:
  1. "Success" == finished === 'done' (ORCA TERMINATED NORMALLY) only.
  2. Table display is untouched; filtering happens at export time only.
  3. Export stays within the current filtered set, then drops failed rows.
  4. Toast reports exported count and skipped count; no file when zero success.
  5. CSV column structure and UTF-8 BOM are unchanged.
"""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI


class CsvExportTests(unittest.TestCase):
    def setUp(self):
        self.js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        self.html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    def csv_block(self):
        start = self.js.index("if ($('btnResCsv'))")
        return self.js[start:self.js.index("// ---------- Polling", start)]

    def test_filter_uses_finished_done(self):
        block = self.csv_block()
        self.assertIn("filtered.filter(function (r) { return r.finished === 'done'; })", block)

    def test_filtered_set_is_source_not_all_rows(self):
        block = self.csv_block()
        self.assertIn("var filtered = resFiltered();", block)
        self.assertIn("var skipped = filtered.length - rows.length;", block)

    def test_table_render_untouched(self):
        # The success filter must appear only in the CSV block, not in resRender.
        render_start = self.js.index("function resRender()")
        render_end = self.js.index("if ($('btnResScan'))", render_start)
        self.assertNotIn("finished === 'done'", self.js[render_start:render_end])

    def test_no_file_when_all_failed(self):
        block = self.csv_block()
        self.assertIn("if (!rows.length) {", block)
        self.assertIn("没有成功的分子可导出", block)
        # The return must come before the blob/download creation.
        guard = block.index("if (!rows.length)")
        blob = block.index("new Blob(")
        self.assertLess(guard, blob)

    def test_toast_reports_counts(self):
        block = self.csv_block()
        self.assertIn("toast('已导出 ' + rows.length + ' 行'", block)
        self.assertIn("跳过 ' + skipped + ' 个失败分子'", block)

    def test_columns_and_bom_unchanged(self):
        block = self.csv_block()
        for col in ("molecule", "energy_hartree", "opt_converged", "scf_converged",
                    "state_count", "peak_wavelength_nm", "peak_osc", "finished", "out_path"):
            self.assertIn("'" + col + "'", block)
        self.assertIn("resState.columns.photo", block)
        self.assertIn("resState.columns.global", block)
        self.assertIn(r"\ufeff", block)

    def test_button_label_hints_success_only(self):
        self.assertIn("导出 CSV（仅成功）", self.html)
        self.assertIn("只导出计算成功的分子", self.html)

    def test_version_bumped(self):
        info = OrcaAppAPI(str(Path(tempfile.mkdtemp()) / "cfg")).get_app_info()
        self.assertIn("1.84", info["version"])
        self.assertIn("SuccessOnlyCsv", info["version"])

    def test_old_version_markers_absent(self):
        info = OrcaAppAPI(str(Path(tempfile.mkdtemp()) / "cfg")).get_app_info()
        self.assertNotIn("1.32 (", info["version"])


if __name__ == "__main__":
    unittest.main()
