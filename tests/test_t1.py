"""Tests for T1 optimisation batch .inp generation (v1.8)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.api import OrcaAppAPI
from core.batch.t1_generator import (
    T1_DEFAULT_METHOD_LINE, build_t1_inp_text, generate_t1_batch,
)


XYZ_TEXT = """4
Coordinates from S1 optimisation mol_32224
  B   2.80993934519501      0.33691078589604      0.15439844032666
  C   1.29044769337845      0.14213062106107      0.23271653382027
  N  -2.87915700486576     -0.41957124102784      0.18071700752224
  H   3.24458271474472      0.17361958873194      2.07574527449297
"""


class TestT1Generator(unittest.TestCase):
    def test_default_method_line_matches_template(self):
        self.assertEqual(
            T1_DEFAULT_METHOD_LINE,
            "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX Opt TightSCF",
        )

    def test_build_t1_inp_text_verbatim_comments(self):
        text = build_t1_inp_text(
            ["  B   2.80993934519501 0.33691078589604 0.15439844032666"],
            T1_DEFAULT_METHOD_LINE, 3000, 16, 5, 1, "triplet", 0, 1,
        )
        self.assertIn("! wB97X-D3 def2-TZVPP", text)
        self.assertIn(" Opt TightSCF", text)
        self.assertIn("%maxcore 3000", text)
        self.assertIn("%pal nprocs 16 end", text)
        self.assertIn("%tddft", text)
        # Verbatim template lines, including the exact comment spacing.
        self.assertIn("   nroots 5\n", text)
        self.assertIn("   iroot 1          # 第1个激发态\n", text)
        self.assertIn("   irootmult triplet # 指定三重态\n", text)
        self.assertIn("*xyz 0 1", text)
        self.assertNotIn("%moinp", text)
        self.assertNotIn("dosoc", text)
        self.assertTrue(text.rstrip().endswith("*"))

    def test_comment_stays_fixed_when_iroot_changes(self):
        text = build_t1_inp_text(
            ["C 0 0 0"], T1_DEFAULT_METHOD_LINE, 1000, 1, 7, 2, "singlet", 0, 1,
        )
        self.assertIn("   iroot 2          # 第1个激发态\n", text)
        self.assertIn("   irootmult singlet # 指定三重态\n", text)

    def test_generate_t1_batch(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "s1"
            dst = Path(d) / "t1"
            (src / "mol_32224").mkdir(parents=True)
            (src / "mol_32224" / "mol_32224.xyz").write_text(XYZ_TEXT, encoding="utf-8")
            (src / "no_xyz").mkdir()
            result = generate_t1_batch(src, dst)
            self.assertTrue(result["success"])
            self.assertEqual(result["scanned"], 2)
            self.assertEqual(len(result["written"]), 1)
            self.assertEqual(result["skipped"][0]["name"], "no_xyz")
            inp = dst / "mol_32224" / "mol_32224.inp"
            self.assertTrue(inp.is_file())
            body = inp.read_text(encoding="utf-8")
            self.assertIn("B   2.80993934519501", body)
            self.assertIn("   irootmult triplet # 指定三重态", body)
            self.assertIn(" Opt TightSCF", body)

    def test_generate_t1_missing_source(self):
        with tempfile.TemporaryDirectory() as d:
            result = generate_t1_batch(Path(d) / "nope", Path(d) / "t1")
            self.assertFalse(result["success"])
            self.assertIn("S1优化", result["error"])

    def test_generate_t1_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "s1"
            dst = Path(d) / "t1"
            (src / "mol_a").mkdir(parents=True)
            (src / "mol_a" / "x.xyz").write_text(XYZ_TEXT, encoding="utf-8")
            inp_dir = dst / "mol_a"
            inp_dir.mkdir(parents=True)
            inp = inp_dir / "mol_a.inp"
            inp.write_text("old", encoding="utf-8")
            generate_t1_batch(src, dst)
            self.assertNotEqual(inp.read_text(encoding="utf-8"), "old")


class TestT1Api(unittest.TestCase):
    def test_t1_api_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            api = OrcaAppAPI(d)
            src = Path(d) / "s1"
            dst = Path(d) / "t1"
            (src / "mol_a").mkdir(parents=True)
            (src / "mol_a" / "mol_a.xyz").write_text(XYZ_TEXT, encoding="utf-8")
            pv = api.t1_preview(str(src))
            self.assertTrue(pv["success"])
            self.assertEqual(pv["count"], 1)
            gen = api.t1_generate(str(src), str(dst))
            self.assertTrue(gen["success"])
            self.assertEqual(len(gen["written"]), 1)
            last = api.t1_last()
            self.assertEqual(len(last["written"]), 1)
            self.assertIn("1.84", api.get_app_info()["version"])

    def test_t1_cleanup_target_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            api = OrcaAppAPI(d)
            root = Path(d) / "t1"
            (root / "mol_a").mkdir(parents=True)
            (root / "mol_a" / "mol_a.inp").write_text("! test", encoding="utf-8")
            pv = api.cleanup_preview("t1opt", str(root))
            self.assertTrue(pv["success"])
            self.assertEqual(pv["count"], 1)


if __name__ == "__main__":
    unittest.main()
