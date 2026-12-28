"""v1.46: batch hole/electron distribution analysis via bundled Multiwfn.

Consensus locked down in the two grill rounds:
  Q1  third collapsible section on the GBW->Molden page
  Q2  output -> <calc root>/空穴电子分析/<stage>/<mol>/{hole,electron}.cub
  Q3  excited state default 1 and editable; grid fixed to Medium (2)
  Q4  only S1/T1, independent checkboxes, default both
  Q5  fch root = remembered Molden root (browsable); out root + output
      root auto-derived from the one source path
  Q6  independent params: concurrency 1, timeout 600, skip existing
  Q7  missing .fch or .out is skipped with a reason, never aborts the batch
  Q8  result table: stage / molecule / status / hole.cub / electron.cub / note
  Q9  molecule folder is the plain molecule name (no extra suffix)
  Q10 no excited-state precheck; success by output files + timeout fallback
  Q11 scan button + persisted stage checkboxes
  Q12 Multiwfn citations on both the section and the help page
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.batch import (
    HE_DIR_NAME, HE_STAGES, HE_STAGE_LABELS, HOLE_CUB, ELECTRON_CUB,
    DEFAULT_GRID, DEFAULT_STATE,
    normalize_he_stages, derive_he_root, he_out_roots,
    scan_hole_electron, he_build_payload, he_convert_batch,
)
from backend.api import OrcaAppAPI


class HeUtilsTests(unittest.TestCase):
    def test_default_stages_are_only_s1_t1(self):
        self.assertEqual(normalize_he_stages(None), ["s1", "t1"])
        self.assertEqual(normalize_he_stages([]), ["s1", "t1"])

    def test_normalize_drops_base_and_invalid(self):
        self.assertEqual(normalize_he_stages(["t1", "base", "bogus", "s1"]), ["t1", "s1"])
        self.assertEqual(normalize_he_stages("s1,t1"), ["s1", "t1"])
        self.assertEqual(normalize_he_stages(["base"]), ["s1", "t1"])

    def test_stage_labels_and_dir_name(self):
        self.assertEqual(HE_STAGES, (("s1", "S1优化"), ("t1", "T1优化")))
        self.assertEqual(HE_STAGE_LABELS, {"s1": "S1优化", "t1": "T1优化"})
        self.assertEqual(HE_DIR_NAME, "空穴电子分析")
        self.assertEqual(HOLE_CUB, "hole.cub")
        self.assertEqual(ELECTRON_CUB, "electron.cub")

    def test_roots_derive_from_source_parent(self):
        base = r"D:\计算\优化基态"
        self.assertEqual(derive_he_root(base), str(Path(r"D:\计算") / HE_DIR_NAME))
        self.assertEqual(he_out_roots(base), {
            "s1": str(Path(r"D:\计算\S1优化")),
            "t1": str(Path(r"D:\计算\T1优化")),
        })
        self.assertEqual(derive_he_root(""), "")

    def test_payload_menu_positions_and_gbk(self):
        payload = he_build_payload(r"D:\计算\S1优化\mol\mol.out", 3, "2")
        self.assertIsInstance(payload, bytes)
        lines = payload.decode("gbk").strip().split("\n")
        self.assertEqual(lines, [
            "18", "1", r"D:\计算\S1优化\mol\mol.out", "3", "1",
            "2", "10", "1", "11", "1", "0", "q",
        ])
        # step 4 = excited state (Q3/Q10), step 6 = grid.
        self.assertEqual(lines[3], "3")
        self.assertEqual(lines[5], "2")
        self.assertEqual(lines[6], "10")   # export hole
        self.assertEqual(lines[8], "11")   # export electron

    def test_defaults(self):
        self.assertEqual(DEFAULT_STATE, 1)
        self.assertEqual(DEFAULT_GRID, "2")


class HeScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = self.root / "优化基态"
        self.s1 = self.root / "S1优化"
        self.t1 = self.root / "T1优化"
        self.fch_root = self.root / "Multiwfn转换"
        for stage, fch_stage in ((self.s1, "S1优化"), (self.t1, "T1优化")):
            stage.mkdir()
            (self.fch_root / fch_stage).mkdir(parents=True)
            for mol in ("mol_a", "mol_b"):
                (stage / mol).mkdir()
                (stage / mol / (mol + ".out")).write_text("TDDFT", encoding="utf-8")
                d = self.fch_root / fch_stage / mol
                d.mkdir()
                (d / (mol + ".fch")).write_text("fch", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_scan_finds_all_molecules_with_stage_tags(self):
        r = scan_hole_electron(str(self.fch_root), str(self.base))
        self.assertTrue(r["success"])
        self.assertEqual(r["count"], 4)
        self.assertEqual(sorted(m["stage"] for m in r["molecules"]), ["s1", "s1", "t1", "t1"])
        self.assertEqual(r["output_root"], str(self.root / HE_DIR_NAME))

    def test_scan_output_paths_use_plain_molecule_name(self):
        r = scan_hole_electron(str(self.fch_root), str(self.base))
        m = next(m for m in r["molecules"] if m["stage"] == "s1" and m["name"] == "mol_a")
        expected = self.root / HE_DIR_NAME / "S1优化" / "mol_a"
        self.assertEqual(m["work_dir"], str(expected))
        self.assertEqual(m["hole"], str(expected / HOLE_CUB))
        self.assertEqual(m["electron"], str(expected / ELECTRON_CUB))

    def test_scan_stage_selection(self):
        r = scan_hole_electron(str(self.fch_root), str(self.base), ["s1"])
        self.assertEqual(r["count"], 2)
        self.assertEqual([m["stage"] for m in r["molecules"]], ["s1", "s1"])

    def test_missing_out_is_skipped_not_aborted(self):
        (self.s1 / "mol_a" / "mol_a.out").unlink()
        r = scan_hole_electron(str(self.fch_root), str(self.base))
        self.assertTrue(r["success"])
        self.assertEqual(r["count"], 3)
        self.assertEqual(len(r["skipped"]), 1)
        self.assertIn("缺少 .out", r["skipped"][0]["reason"])

    def test_missing_fch_is_skipped(self):
        (self.fch_root / "T1优化" / "mol_b" / "mol_b.fch").unlink()
        r = scan_hole_electron(str(self.fch_root), str(self.base))
        self.assertEqual(r["count"], 3)
        self.assertTrue(any("缺少 .fch" in s["reason"] for s in r["skipped"]))

    def test_missing_stage_folder_reported_not_fatal(self):
        import shutil
        shutil.rmtree(self.fch_root / "T1优化")
        r = scan_hole_electron(str(self.fch_root), str(self.base))
        self.assertTrue(r["success"])
        self.assertEqual(r["count"], 2)
        status = next(s for s in r["stage_status"] if s["stage"] == "t1")
        self.assertFalse(status["exists"])
        self.assertIn("不存在", status["note"])

    def test_existing_cubes_marked_existing(self):
        d = self.root / HE_DIR_NAME / "S1优化" / "mol_a"
        d.mkdir(parents=True)
        (d / HOLE_CUB).write_bytes(b"x" * 100)
        (d / ELECTRON_CUB).write_bytes(b"y" * 100)
        r = scan_hole_electron(str(self.fch_root), str(self.base))
        self.assertEqual(r["existing"], 1)

    def test_missing_roots_return_error(self):
        r = scan_hole_electron("", str(self.base))
        self.assertFalse(r["success"])
        r = scan_hole_electron(str(self.root / "nope"), str(self.base))
        self.assertFalse(r["success"])


class HeConvertTests(unittest.TestCase):
    def test_convert_one_writes_cubes_into_work_dir(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fch = root / "mol.fch"
            fch.write_text("fch")
            out = root / "mol.out"
            out.write_text("out")
            work = root / "空穴电子分析" / "S1优化" / "mol"
            item = {
                "name": "mol", "stage": "s1", "stage_label": "S1优化",
                "fch": str(fch), "out": str(out), "work_dir": str(work),
                "hole": str(work / HOLE_CUB), "electron": str(work / ELECTRON_CUB),
            }
            seen = {}

            def fake(cmd, payload, cwd, timeout):
                seen["cwd"] = cwd
                seen["payload"] = payload.decode("gbk")
                d = Path(cwd)
                d.mkdir(parents=True, exist_ok=True)
                (d / HOLE_CUB).write_bytes(b"h" * 2048)
                (d / ELECTRON_CUB).write_bytes(b"e" * 2048)
                return {"ok": True, "returncode": 59, "stdout": "", "stderr": ""}

            from core.batch.hole_electron_converter import convert_one
            rec = convert_one(item, "dummy.exe", excited_state=2, runner=fake)
            self.assertEqual(rec["status"], "done")
            self.assertEqual(rec["stage"], "s1")
            self.assertGreater(rec["hole_mb"], 0)
            self.assertEqual(seen["cwd"], str(work))
            lines = seen["payload"].strip().split("\n")
            self.assertEqual(lines[3], "2")   # excited state reaches the pipe

    def test_convert_one_skips_existing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fch = root / "mol.fch"
            fch.write_text("fch")
            out = root / "mol.out"
            out.write_text("out")
            work = root / "work"
            work.mkdir()
            (work / HOLE_CUB).write_bytes(b"h" * 2048)
            (work / ELECTRON_CUB).write_bytes(b"e" * 2048)
            item = {"name": "mol", "fch": str(fch), "out": str(out), "work_dir": str(work),
                    "hole": str(work / HOLE_CUB), "electron": str(work / ELECTRON_CUB)}
            from core.batch.hole_electron_converter import convert_one
            rec = convert_one(item, "dummy.exe", runner=lambda *a: self.fail("should not run"))
            self.assertEqual(rec["status"], "skipped")

    def test_convert_one_skips_missing_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = {"name": "mol", "fch": str(root / "no.fch"), "out": str(root / "no.out"),
                    "work_dir": str(root / "w")}
            from core.batch.hole_electron_converter import convert_one
            rec = convert_one(item, "dummy.exe")
            self.assertEqual(rec["status"], "failed")
            self.assertIn("缺少 .fch", rec["reason"])

    def test_convert_one_failure_by_missing_cube(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fch = root / "mol.fch"
            fch.write_text("fch")
            out = root / "mol.out"
            out.write_text("out")
            item = {"name": "mol", "fch": str(fch), "out": str(out),
                    "work_dir": str(root / "w"), "hole": str(root / "w" / HOLE_CUB),
                    "electron": str(root / "w" / ELECTRON_CUB)}
            from core.batch.hole_electron_converter import convert_one
            rec = convert_one(item, "dummy.exe", runner=lambda cmd, p, cwd, t: {
                "ok": True, "returncode": 59, "stdout": "EOF", "stderr": ""})
            self.assertEqual(rec["status"], "failed")
            self.assertIn("hole.cub", rec["reason"])

    def test_batch_records_stage_and_counts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mw = root / "Multiwfn.exe"
            mw.write_bytes(b"exe")
            items = []
            for idx, stage in enumerate(("s1", "t1")):
                work = root / "w" / stage / "mol"
                fch = work / "mol.fch"
                fch.parent.mkdir(parents=True)
                fch.write_text("f")
                out = work / "mol.out"
                out.write_text("o")
                items.append({"name": "mol", "stage": stage, "stage_label": stage,
                              "fch": str(fch), "out": str(out), "work_dir": str(work),
                              "hole": str(work / HOLE_CUB), "electron": str(work / ELECTRON_CUB)})

            def fake(cmd, payload, cwd, timeout):
                d = Path(cwd)
                d.mkdir(parents=True, exist_ok=True)
                (d / HOLE_CUB).write_bytes(b"h" * 1024)
                (d / ELECTRON_CUB).write_bytes(b"e" * 1024)
                return {"ok": True, "returncode": 59}

            r = he_convert_batch(items, str(mw), concurrency=1, runner=fake)
            self.assertTrue(r["success"])
            self.assertEqual(r["done"], 2)
            self.assertEqual(sorted(r["stages"]), ["s1", "t1"])
            self.assertTrue(all(m["status"] == "done" for m in r["results"]))


class HeApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = OrcaAppAPI(self.tmp.name)
        self.root = Path(self.tmp.name)
        self.base = self.root / "优化基态"
        self.s1 = self.root / "S1优化"
        self.t1 = self.root / "T1优化"
        self.fch_root = self.root / "Multiwfn转换"
        for stage, fch_stage in ((self.s1, "S1优化"), (self.t1, "T1优化")):
            stage.mkdir()
            (self.fch_root / fch_stage).mkdir(parents=True)
            (stage / "mol").mkdir()
            (stage / "mol" / "mol.out").write_text("o")
            (self.fch_root / fch_stage / "mol").mkdir()
            (self.fch_root / fch_stage / "mol" / "mol.fch").write_text("f")

    def tearDown(self):
        self.tmp.cleanup()

    def test_config_defaults(self):
        c = self.api.he_converter_config()
        self.assertTrue(c["success"])
        self.assertEqual(c["stages"], ["s1", "t1"])
        self.assertEqual(c["excited_state"], 1)
        self.assertEqual(c["grid"], "2")
        self.assertEqual(c["concurrency"], 1)
        self.assertEqual(c["timeout"], 600)
        self.assertEqual(c["output_dir_name"], "空穴电子分析")

    def test_save_config_persists(self):
        r = self.api.he_save_config(str(self.fch_root), str(self.base),
                                    ["s1"], 4, "2", 3, True, 900)
        self.assertTrue(r["success"])
        c = self.api.he_converter_config()
        self.assertEqual(c["stages"], ["s1"])
        self.assertEqual(c["excited_state"], 4)
        self.assertEqual(c["concurrency"], 3)
        self.assertTrue(c["overwrite"])
        self.assertEqual(c["timeout"], 900)
        self.assertEqual(c["output_root"], derive_he_root(str(self.base)))

    def test_scan_uses_he_roots(self):
        r = self.api.he_scan(str(self.fch_root), str(self.base))
        self.assertTrue(r["success"])
        self.assertEqual(r["count"], 2)
        self.assertEqual(sorted(m["stage"] for m in r["molecules"]), ["s1", "t1"])

    def test_version_is_144(self):
        self.assertTrue(self.api.get_app_info()["version"].startswith("1.84"))


class HeWiringTests(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        self.api = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
        self.main = (ROOT / "main.py").read_text(encoding="utf-8")

    def test_html_section_and_elements(self):
        for token in ("空穴 / 电子分布分析（内置 Multiwfn", "heFchRoot", "heSourceRoot",
                      "heExcitedState", "heConcurrency", "heOverwrite", "heTimeout",
                      "btnHeScan", "btnHeConvert", "btnHeSaveConfig", "heResultBody",
                      'class="he-stage" value="s1"', 'class="he-stage" value="t1"',
                      "Carbon</i>, 165, 461–467 (2020)"):
            self.assertIn(token, self.html, token)

    def test_result_table_has_six_columns(self):
        self.assertIn("<th>hole.cub</th><th>electron.cub</th>", self.html)
        self.assertIn("colspan=\"6\"", self.html)

    def test_js_calls_and_he_stages(self):
        for token in ("he_converter_config", "he_save_config", "he_scan", "he_convert",
                      "he_last", "readHeStages", "applyHeStages", "initHe()",
                      "heConverterStatus", "heScanSummary"):
            self.assertIn(token, self.js, token)

    def test_key_order_matches_backend_signatures(self):
        # pywebview passes dict values positionally by Object.keys order.
        save_keys = "fch_root: p.fch_root,\n        source_root: p.source_root,\n        stages: readHeStages(),\n        excited_state:"
        self.assertIn(save_keys, self.js)
        scan_keys = "fch_root: p.fch_root, source_root: p.source_root, stages: readHeStages()"
        self.assertIn(scan_keys, self.js)
        conv_keys = "source_root: p.source_root,\n          stages: readHeStages(),\n          excited_state:"
        self.assertIn(conv_keys, self.js)

    def test_api_and_routes_present(self):
        for name in ("he_converter_config", "he_save_config", "he_scan", "he_convert", "he_last"):
            self.assertIn("def " + name + "(", self.api, name)
            self.assertIn('"' + name + '"', self.main, name)

    def test_help_page_mentions_feature(self):
        self.assertIn("空穴 / 电子分布分析", self.html)


if __name__ == "__main__":
    unittest.main()
