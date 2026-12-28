"""Tests for force (EnGrad) batch .inp generation (v1.9)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.api import OrcaAppAPI
from core.batch.cleanup_runner import apply_run_params
from core.batch.force_generator import (
    FORCE_DEFAULT_METHOD_LINE, build_force_inp_text, generate_force_batch,
)


XYZ_TEXT = """4
Coordinates from ground state mol_32224
  B   2.79293750784530      0.35702531550449      0.14790063921609
  C   1.24596048732701      0.14393205980256      0.24355440603789
  N  -2.84437567782895     -0.39653093451083      0.18860422981295
  H   3.24279377343006     -0.10180166364709      2.00786434597388
"""


class TestForceGenerator(unittest.TestCase):
    def test_default_method_line_matches_template(self):
        self.assertEqual(
            FORCE_DEFAULT_METHOD_LINE,
            "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX "
            "tightSCF EnGrad noautostart miniprint nopop",
        )

    def test_build_force_inp_text_matches_template_layout(self):
        text = build_force_inp_text(
            ["  B   2.79293750784530 0.35702531550449 0.14790063921609"],
            FORCE_DEFAULT_METHOD_LINE, 3000, 8, 0, 1,
        )
        lines = text.splitlines()
        self.assertEqual(lines[0], FORCE_DEFAULT_METHOD_LINE)
        self.assertEqual(lines[1], "%maxcore 3000")
        self.assertEqual(lines[2], "%pal nprocs 8 ")
        self.assertEqual(lines[3], "end")
        self.assertEqual(lines[4], "*xyz 0 1")
        self.assertTrue(lines[5].startswith("  B   2.79293750784530"))
        self.assertEqual(lines[-1], "*")
        self.assertNotIn("%tddft", text)
        self.assertNotIn("Opt", text)
        self.assertNotIn("%moinp", text)

    def test_apply_run_params_preserves_two_line_pal(self):
        with tempfile.TemporaryDirectory() as d:
            inp = Path(d) / "x.inp"
            inp.write_text(build_force_inp_text(
                ["C 0 0 0"], FORCE_DEFAULT_METHOD_LINE, 3000, 8, 0, 1,
            ), encoding="utf-8")
            self.assertTrue(apply_run_params(inp, 2000, 16))
            body = inp.read_text(encoding="utf-8")
            self.assertIn("%maxcore 2000", body)
            self.assertIn("%pal nprocs 16 \nend", body)
            self.assertNotIn("%pal nprocs 16 end", body)

    def test_apply_run_params_still_preserves_single_line_pal(self):
        with tempfile.TemporaryDirectory() as d:
            inp = Path(d) / "y.inp"
            inp.write_text("%maxcore 3000\n%pal nprocs 16 end\n", encoding="utf-8")
            self.assertTrue(apply_run_params(inp, 1000, 4))
            self.assertEqual(
                inp.read_text(encoding="utf-8"),
                "%maxcore 1000\n%pal nprocs 4 end\n",
            )

    def test_generate_force_batch(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "ground"
            dst = Path(d) / "force"
            (src / "mol_32224").mkdir(parents=True)
            (src / "mol_32224" / "mol_32224.xyz").write_text(XYZ_TEXT, encoding="utf-8")
            (src / "no_xyz").mkdir()
            result = generate_force_batch(src, dst)
            self.assertTrue(result["success"])
            self.assertEqual(result["scanned"], 2)
            self.assertEqual(len(result["written"]), 1)
            self.assertEqual(result["skipped"][0]["name"], "no_xyz")
            inp = dst / "mol_32224" / "mol_32224.inp"
            self.assertTrue(inp.is_file())
            body = inp.read_text(encoding="utf-8")
            self.assertIn("EnGrad", body)
            self.assertIn("%pal nprocs 8 \nend", body)
            self.assertIn("B   2.79293750784530", body)

    def test_generate_force_missing_source(self):
        with tempfile.TemporaryDirectory() as d:
            result = generate_force_batch(Path(d) / "nope", Path(d) / "force")
            self.assertFalse(result["success"])
            self.assertIn("优化基态", result["error"])

    def test_generate_force_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "ground"
            dst = Path(d) / "force"
            (src / "mol_a").mkdir(parents=True)
            (src / "mol_a" / "x.xyz").write_text(XYZ_TEXT, encoding="utf-8")
            inp_dir = dst / "mol_a"
            inp_dir.mkdir(parents=True)
            inp = inp_dir / "mol_a.inp"
            inp.write_text("old", encoding="utf-8")
            generate_force_batch(src, dst)
            self.assertNotEqual(inp.read_text(encoding="utf-8"), "old")


class TestForceApi(unittest.TestCase):
    def test_force_api_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            api = OrcaAppAPI(d)
            src = Path(d) / "ground"
            dst = Path(d) / "force"
            (src / "mol_a").mkdir(parents=True)
            (src / "mol_a" / "mol_a.xyz").write_text(XYZ_TEXT, encoding="utf-8")
            pv = api.force_preview(str(src))
            self.assertTrue(pv["success"])
            self.assertEqual(pv["count"], 1)
            gen = api.force_generate(str(src), str(dst))
            self.assertTrue(gen["success"])
            self.assertEqual(len(gen["written"]), 1)
            last = api.force_last()
            self.assertEqual(len(last["written"]), 1)
            self.assertIn("1.84", api.get_app_info()["version"])

    def test_force_cleanup_target_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            api = OrcaAppAPI(d)
            root = Path(d) / "force"
            (root / "mol_a").mkdir(parents=True)
            (root / "mol_a" / "mol_a.inp").write_text("! test", encoding="utf-8")
            pv = api.cleanup_preview("forceopt", str(root))
            self.assertTrue(pv["success"])
            self.assertEqual(pv["count"], 1)


if __name__ == "__main__":
    unittest.main()
