"""Tests for S1 optimisation batch .inp generation."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.batch.s1_generator import (
    S1_DEFAULT_METHOD_LINE, build_s1_inp_text, generate_s1_batch,
    read_xyz_coordinates,
)


XYZ_TEXT = """5
Coordinates from ORCA-job mol_32224
  Si  -3.13110832553442      0.68827400951498     -0.46174209354254
  Si  -1.21652439603230     -0.09187518597293      0.24216617222026
  N   0.11102034779492     -0.74041581214405      0.83647154490664
  S   1.65383676058616     -0.81098689517752      1.09328138876832
  Br  2.58277661318563      0.95500488377952      0.11275598764731
"""


class TestS1Generator(unittest.TestCase):
    def test_read_xyz_coordinates(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "mol.xyz"
            p.write_text(XYZ_TEXT, encoding="utf-8")
            coords, n = read_xyz_coordinates(p)
            self.assertEqual(n, 5)
            self.assertEqual(len(coords), 5)
            self.assertIn("Si", coords[0])
            self.assertIn("-3.13110832553442", coords[0])

    def test_read_xyz_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.xyz"
            p.write_text("7\ncomment\nC 0 0 0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_xyz_coordinates(p)

    def test_build_s1_inp_text(self):
        text = build_s1_inp_text(
            ["  C   0.0 0.0 0.0"], S1_DEFAULT_METHOD_LINE,
            3000, 16, 5, 1, "singlet", 0, 1,
        )
        self.assertIn("! wB97X-D3 def2-TZVPP", text)
        self.assertIn("%maxcore 3000", text)
        self.assertIn("%pal nprocs 16 end", text)
        self.assertIn("%tddft", text)
        self.assertIn("nroots 5", text)
        self.assertIn("iroot 1", text)
        self.assertIn("irootmult singlet", text)
        self.assertIn("*xyz 0 1", text)
        self.assertIn("C   0.0 0.0 0.0", text)
        self.assertNotIn("%moinp", text)
        self.assertTrue(text.rstrip().endswith("*"))

    def test_generate_s1_batch(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "ground"
            dst = Path(d) / "s1"
            (src / "mol_32224").mkdir(parents=True)
            (src / "mol_32224" / "mol_32224.xyz").write_text(XYZ_TEXT, encoding="utf-8")
            (src / "no_xyz").mkdir()
            result = generate_s1_batch(src, dst)
            self.assertTrue(result["success"])
            self.assertEqual(result["scanned"], 2)
            self.assertEqual(len(result["written"]), 1)
            self.assertEqual(result["skipped"][0]["name"], "no_xyz")
            inp = dst / "mol_32224" / "mol_32224.inp"
            self.assertTrue(inp.is_file())
            body = inp.read_text(encoding="utf-8")
            self.assertIn("Br  2.58277661318563", body)

    def test_generate_s1_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "ground"
            dst = Path(d) / "s1"
            (src / "mol_a").mkdir(parents=True)
            (src / "mol_a" / "x.xyz").write_text(XYZ_TEXT, encoding="utf-8")
            inp_dir = dst / "mol_a"
            inp_dir.mkdir(parents=True)
            inp = inp_dir / "mol_a.inp"
            inp.write_text("old", encoding="utf-8")
            generate_s1_batch(src, dst)
            self.assertNotEqual(inp.read_text(encoding="utf-8"), "old")


if __name__ == "__main__":
    unittest.main()
