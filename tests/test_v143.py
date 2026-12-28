"""v1.46: one common root drives three optimisation stages.

Consensus locked down in the grill session:
  Q1  one source path; sibling S1优化/T1优化 derived automatically
  Q2  output -> <Molden root>/<stage>/<molecule>/<molecule>.molden.input
  Q3  stage checkboxes, default all three
  Q4  FCH follows the same stage folders, result tables gain a stage column
  Q5  legacy flat outputs are neither migrated nor recognised
  Q6  source label unchanged, grey hint added
  Q7  a missing/empty stage is skipped, never aborts the other stages
  Q8  SOC/force/freq are NOT included
  Q9  one shared stage selection + one shared parameter set
  Q10 stage column on BOTH result tables
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.batch import (
    CONV_STAGE_LABELS, CONV_STAGE_DIRS, MOLDEN_SUFFIX,
    normalize_conv_stages, conv_stage_roots, scan_gbw_stages,
    scan_molden_stages, convert_batch as gbw_convert_batch,
    fch_convert_batch,
)
from backend.api import OrcaAppAPI


class StageUtilsTests(unittest.TestCase):
    def test_default_stages_are_all_three(self):
        self.assertEqual(normalize_conv_stages(None), ["base", "s1", "t1"])
        self.assertEqual(normalize_conv_stages([]), ["base", "s1", "t1"])

    def test_normalize_keeps_order_and_drops_invalid(self):
        self.assertEqual(
            normalize_conv_stages(["t1", "bogus", "base", "t1"]),
            ["t1", "base"],
        )
        self.assertEqual(normalize_conv_stages("s1,base"), ["s1", "base"])
        self.assertEqual(normalize_conv_stages(["bogus"]), ["base", "s1", "t1"])

    def test_stage_roots_are_siblings_of_source(self):
        roots = conv_stage_roots(r"D:\计算\优化基态")
        self.assertEqual(roots["base"], str(Path(r"D:\计算\优化基态")))
        self.assertEqual(roots["s1"], str(Path(r"D:\计算\S1优化")))
        self.assertEqual(roots["t1"], str(Path(r"D:\计算\T1优化")))
        self.assertEqual(conv_stage_roots(""), {})

    def test_labels_match_real_folder_names(self):
        self.assertEqual(CONV_STAGE_LABELS, {
            "base": "优化基态", "s1": "S1优化", "t1": "T1优化",
        })
        self.assertEqual(CONV_STAGE_DIRS, (
            ("base", "优化基态"), ("s1", "S1优化"), ("t1", "T1优化"),
        ))


class GbwStageScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = self.root / "优化基态"
        self.s1 = self.root / "S1优化"
        self.t1 = self.root / "T1优化"
        self.target = self.root / "Multiwfn转换"
        for stage in (self.base, self.s1, self.t1):
            stage.mkdir()
            for mol in ("mol_a", "mol_b"):
                folder = stage / mol
                folder.mkdir()
                (folder / (mol + ".gbw")).write_bytes(b"gbw")

    def tearDown(self):
        self.tmp.cleanup()

    def test_scan_all_three_stages_with_stage_output_paths(self):
        scan = scan_gbw_stages(str(self.base), str(self.target))
        self.assertTrue(scan["success"])
        self.assertEqual(scan["count"], 6)
        self.assertEqual(scan["stages"], ["base", "s1", "t1"])
        self.assertTrue(all(m["stage"] and m["stage_label"] for m in scan["molecules"]))
        out = Path(scan["molecules"][0]["output"])
        self.assertEqual(out.parent.parent.parent, self.target)
        self.assertIn(out.parent.parent.name, CONV_STAGE_LABELS.values())
        self.assertTrue(out.name.endswith(MOLDEN_SUFFIX))

    def test_scan_selected_stages_only(self):
        scan = scan_gbw_stages(str(self.base), str(self.target), ["s1"])
        self.assertEqual(scan["count"], 2)
        self.assertEqual(scan["stages"], ["s1"])
        self.assertTrue(all(m["stage"] == "s1" for m in scan["molecules"]))

    def test_missing_stage_is_skipped_not_fatal(self):
        import shutil
        shutil.rmtree(self.t1)
        scan = scan_gbw_stages(str(self.base), str(self.target))
        self.assertTrue(scan["success"])
        self.assertEqual(scan["count"], 4)
        t1_status = next(s for s in scan["stage_status"] if s["stage"] == "t1")
        self.assertFalse(t1_status["exists"])
        self.assertIn("跳过", t1_status["note"])

    def test_empty_stage_is_reported_but_others_continue(self):
        self.base.unlink() if self.base.is_file() else None
        for gbw in self.base.rglob("*.gbw"):
            gbw.unlink()
        scan = scan_gbw_stages(str(self.base), str(self.target))
        self.assertTrue(scan["success"])
        self.assertEqual(scan["count"], 4)  # s1 + t1 still scanned
        base_status = next(s for s in scan["stage_status"] if s["stage"] == "base")
        self.assertEqual(base_status["count"], 0)

    def test_existing_output_is_flagged(self):
        target_file = self.target / "优化基态" / "mol_a" / ("mol_a" + MOLDEN_SUFFIX)
        target_file.parent.mkdir(parents=True)
        target_file.write_text("M")
        scan = scan_gbw_stages(str(self.base), str(self.target))
        self.assertEqual(scan["existing"], 1)
        hit = next(m for m in scan["molecules"] if m["stage"] == "base" and m["name"] == "mol_a")
        self.assertTrue(hit["exists"])


class ResultStageColumnTests(unittest.TestCase):
    """convert_batch records must carry stage info for the result table."""

    def test_fake_runner_records_stage(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            converter = root / "orca_2mkl.exe"
            converter.write_text("")
            gbw_dir = root / "优化基态" / "mol"
            gbw_dir.mkdir(parents=True)
            (gbw_dir / "mol.gbw").write_bytes(b"gbw")
            out = root / "Multiwfn转换" / "优化基态" / "mol" / ("mol" + MOLDEN_SUFFIX)

            def fake_runner(cmd, cwd, timeout):
                # orca_2mkl writes next to the .gbw; convert_one moves it.
                (Path(cwd) / ("mol" + MOLDEN_SUFFIX)).write_text("M")
                return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}

            items = [{
                "name": "mol", "stage": "base", "stage_label": "优化基态",
                "gbw": str(gbw_dir / "mol.gbw"), "basename": "mol",
                "output": str(out),
            }]
            result = gbw_convert_batch(items, str(converter), runner=fake_runner)
            self.assertEqual(result["done"], 1)
            self.assertEqual(result["stages"], ["base"])
            self.assertEqual(result["results"][0]["stage_label"], "优化基态")

    def test_fch_records_stage(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            multiwfn = root / "Multiwfn.exe"
            multiwfn.write_text("")
            molden = root / "molden.input"
            molden.write_text("M")
            fch = root / "m.fch"

            def fake_runner(cmd, payload, cwd, timeout):
                fch.write_text("F")
                return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}

            items = [{"name": "m", "stage": "s1", "stage_label": "S1优化",
                      "path": str(molden), "fch": str(fch)}]
            result = fch_convert_batch(items, str(multiwfn), runner=fake_runner)
            self.assertEqual(result["done"], 1)
            self.assertEqual(result["stages"], ["s1"])
            self.assertEqual(result["results"][0]["stage"], "s1")


class FchStageScanTests(unittest.TestCase):
    def test_scans_only_selected_stage_folders(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for label, mol in (("优化基态", "a"), ("S1优化", "b"), ("T1优化", "c")):
                folder = root / label / mol
                folder.mkdir(parents=True)
                (folder / (mol + ".molden.input")).write_text("M")
            scan = scan_molden_stages(str(root), "", ["s1"])
            self.assertEqual(scan["count"], 1)
            self.assertEqual(scan["molecules"][0]["stage"], "s1")
            self.assertEqual(scan["molecules"][0]["stage_label"], "S1优化")

    def test_legacy_flat_layout_still_works(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "mol").mkdir()
            (root / "mol" / "mol.molden.input").write_text("M")
            scan = scan_molden_stages(str(root), "")
            self.assertEqual(scan["count"], 1)
            self.assertEqual(scan["molecules"][0]["stage"], "")

    def test_source_root_molden_still_included(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            molden_root = root / "Multiwfn转换"
            source = root / "优化基态"
            molden_root.mkdir(); source.mkdir()
            (source / "manual.molden.input").write_text("M")
            scan = scan_molden_stages(str(molden_root), str(source))
            self.assertEqual(scan["count"], 1)
            self.assertEqual(scan["molecules"][0]["name"], "manual")


class ApiStageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.api = OrcaAppAPI(str(self.root / "data"))
        (self.root / "data").mkdir()
        self.base = self.root / "优化基态"
        self.s1 = self.root / "S1优化"
        self.target = self.root / "Multiwfn转换"
        for stage in (self.base, self.s1):
            stage.mkdir()
            folder = stage / "mol"
            folder.mkdir()
            (folder / "mol.gbw").write_bytes(b"gbw")

    def tearDown(self):
        self.tmp.cleanup()

    def test_config_exposes_stage_selection(self):
        cfg = self.api.gbw_converter_config()
        self.assertEqual(cfg["stages"], ["base", "s1", "t1"])
        self.assertEqual(cfg["stage_labels"]["s1"], "S1优化")

    def test_save_stages_persists(self):
        with mock.patch.object(self.api, "_save_config", return_value=True):
            r = self.api.conv_save_stages(["base", "t1"])
        self.assertTrue(r["success"])
        self.assertEqual(self.api.cfg["conv_stages"], ["base", "t1"])
        self.assertEqual(self.api.gbw_converter_config()["stages"], ["base", "t1"])

    def test_gbw_scan_uses_stages_and_reports_status(self):
        scan = self.api.gbw_scan(str(self.base), str(self.target))
        # Source is a real stage root -> multi-stage path. base + s1 each hold
        # one molecule; t1 is missing and skipped.
        self.assertTrue(scan["success"])
        self.assertEqual(scan["count"], 2)
        self.assertEqual([m["stage"] for m in scan["molecules"]], ["base", "s1"])
        self.assertTrue(any(s["stage"] == "t1" and not s["exists"]
                            for s in scan["stage_status"]))

    def test_gbw_scan_legacy_root_falls_back(self):
        legacy = self.root / "opt"
        legacy.mkdir()
        (legacy / "mol").mkdir()
        (legacy / "mol" / "mol.gbw").write_bytes(b"gbw")
        scan = self.api.gbw_scan(str(legacy), str(self.target))
        self.assertEqual(scan["count"], 1)
        self.assertTrue(all("stage" not in m for m in scan["molecules"]))

    def test_fch_scan_filters_by_stage(self):
        folder = self.target / "S1优化" / "mol"
        folder.mkdir(parents=True)
        (folder / "mol.molden.input").write_text("M")
        scan = self.api.fch_scan(str(self.target), str(self.base), ["s1"])
        self.assertEqual(scan["count"], 1)
        self.assertEqual(scan["molecules"][0]["stage"], "s1")

    def test_version_is_143(self):
        src = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
        self.assertIn('"version": "1.84', src)


class WiringTests(unittest.TestCase):
    """HTML/JS/Flask wiring for the new stage control."""

    def test_html_has_stage_checkboxes_and_hint(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('class="conv-stage" value="base" checked', html)
        self.assertIn('class="conv-stage" value="s1" checked', html)
        self.assertIn('class="conv-stage" value="t1" checked', html)
        self.assertIn('自动识别同级 S1优化、T1优化', html)
        self.assertIn('btnConvSaveStages', html)

    def test_both_result_tables_have_stage_column(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('<th>阶段</th><th>分子名</th><th>状态</th>', html)
        # v1.46: the hole/electron section adds a third stage-tagged table;
        # v1.50 adds a fourth for NTO; v1.51 a sixth for BMP rendering.
        # v1.52 only relocates that table to the VMD page (count unchanged).
        self.assertEqual(html.count('<th>阶段</th><th>分子名</th>'), 7)  # v1.59 adds hole/electron BMP result table
        self.assertIn('id="gbwResultBody"><tr><td colspan="5"', html)
        self.assertIn('id="fchResultBody"><tr><td colspan="5"', html)

    def test_js_passes_stages_to_all_four_calls(self):
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        for api_name in ("gbw_scan", "gbw_convert", "fch_scan", "fch_convert"):
            self.assertIn("api('" + api_name + "'", js)
        self.assertIn("stages: readConvStages()", js)
        self.assertIn("function readConvStages()", js)
        self.assertIn("m.stage_label", js)
        self.assertIn("api('conv_save_stages'", js)

    def test_flask_routes_registered(self):
        main = (ROOT / "main.py").read_text(encoding="utf-8")
        for route in ("conv_save_stages", "gbw_scan", "gbw_convert",
                      "fch_scan", "fch_convert"):
            self.assertIn('/api/' + route, main)
        self.assertIn('d.get("stages", None)', main)


if __name__ == "__main__":
    unittest.main()
