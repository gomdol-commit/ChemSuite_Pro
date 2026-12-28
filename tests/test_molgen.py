"""Tests for the molecule-generation feature (v1.4)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.api import OrcaAppAPI
from core.batch import (
    DEFAULT_METHOD_LINE, GenerationConstraints, RDKIT_AVAILABLE,
    generate_molecules, hill_formula, parse_inp_coordinates,
    presets_for_version, load_preset_tables, save_preset_tables,
    scan_directory, write_generated_batch, build_inp_text,
)


@unittest.skipUnless(RDKIT_AVAILABLE, "RDKit not installed")
class TestMolGen(unittest.TestCase):

    def test_hill_formula_matches_user_file(self):
        self.assertEqual(
            hill_formula(["C", "H", "H", "H", "F", "O", "P", "P", "Si"]),
            "C1H3FOP2Si",
        )
        self.assertEqual(hill_formula(["C", "C", "C", "O", "O"]), "C3O2")
        self.assertEqual(hill_formula(["H", "H", "O"]), "H2O")
        self.assertEqual(hill_formula(["N", "H", "H", "H"]), "H3N")

    def test_constraints_validation(self):
        self.assertTrue(GenerationConstraints().validate()[0])
        self.assertFalse(GenerationConstraints(elements=[]).validate()[0])
        self.assertFalse(GenerationConstraints(atom_min=10, atom_max=5).validate()[0])
        self.assertFalse(
            GenerationConstraints(elements=["N", "O"], ring_min=1, ring_max=1).validate()[0]
        )
        self.assertFalse(GenerationConstraints(elements=["Xx"]).validate()[0])

    def test_generation_satisfies_hard_constraints(self):
        c = GenerationConstraints(
            elements=["C", "N", "O"], atom_min=6, atom_max=10,
            ring_min=1, ring_max=1, count=5, seed=3,
        )
        mols, problems = generate_molecules(c)
        self.assertEqual(len(mols), 5, problems)
        for m in mols:
            self.assertGreaterEqual(m.n_atoms, 6)
            self.assertLessEqual(m.n_atoms, 10)
            self.assertEqual(m.n_rings, 1)
            self.assertTrue(m.smiles)
            self.assertTrue(m.coordinates.strip())

    def test_duplicate_filter_against_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = GenerationConstraints(
                elements=["C", "O"], atom_min=6, atom_max=8,
                ring_min=1, ring_max=1, count=2, seed=9,
            )
            first, _ = generate_molecules(c)
            r = write_generated_batch(
                Path(tmp) / "mols", first, "! B3LYP def2-SVP opt", c
            )
            existing = scan_directory(Path(tmp) / "mols", with_smiles=True)
            self.assertEqual(len(existing), 2)
            second, _ = generate_molecules(c, existing)
            first_smiles = {m.smiles for m in first}
            self.assertFalse(any(m.smiles in first_smiles for m in second))

    def test_parse_inp_coordinates(self):
        text = (
            "! B3LYP def2-SVP opt\n%maxcore 2000\n* xyz 0 1\n"
            " C  0.00000000  0.00000000  0.00000000\n"
            " O  1.20000000  0.00000000  0.00000000\n*\n"
        )
        symbols, coords, charge, mult = parse_inp_coordinates(text)
        self.assertEqual(symbols, ("C", "O"))
        self.assertEqual((charge, mult), (0, 1))
        self.assertAlmostEqual(coords[1][0], 1.2)

    def test_write_batch_layout_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = GenerationConstraints(
                elements=["C"], atom_min=6, atom_max=8,
                ring_min=1, ring_max=1, count=2, seed=5,
            )
            mols, _ = generate_molecules(c)
            root = Path(tmp) / "out"
            r = write_generated_batch(root, mols, "! B3LYP def2-SVP opt", c)
            self.assertTrue(r["success"])
            self.assertEqual(len(r["written"]), 2)
            for item in r["written"]:
                p = Path(item["path"])
                self.assertEqual(p.parent.name, item["name"])
                self.assertEqual(p.name, f"{item['name']}.inp")
                text = p.read_text(encoding="utf-8")
                self.assertIn("! B3LYP def2-SVP opt", text)
                self.assertIn("* xyz 0 1", text)
            manifest = json.loads(Path(r["manifest"]).read_text(encoding="utf-8"))
            self.assertEqual(manifest["constraints"]["seed"], 5)
            self.assertEqual(len(manifest["molecules"]), 2)

    def test_no_overwrite_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = GenerationConstraints(elements=["C"], atom_min=6, atom_max=6,
                                      ring_min=1, ring_max=1, count=1, seed=1)
            mols, _ = generate_molecules(c)
            root = Path(tmp) / "out"
            write_generated_batch(root, mols, "! B3LYP", c)
            r = write_generated_batch(root, mols, "! B3LYP", c)
            # All files already exist: write is refused (success=False by design),
            # and every molecule is reported as skipped.
            self.assertFalse(r["success"])
            self.assertEqual(len(r["written"]), 0)
            self.assertEqual(len(r["skipped"]), 1)

    def test_build_inp_text_layout(self):
        mols, _ = generate_molecules(
            GenerationConstraints(elements=["C"], atom_min=6, atom_max=6,
                                  ring_min=1, ring_max=1, count=1, seed=1)
        )
        text = build_inp_text(mols[0], DEFAULT_METHOD_LINE, 3000, 4)
        self.assertTrue(text.startswith("! "))
        self.assertIn("%maxcore 3000", text)
        self.assertIn("nprocs 4", text)
        self.assertIn("* xyz 0 1", text)
        self.assertTrue(text.rstrip().endswith("*"))

    def test_presets_version_aware(self):
        tables = load_preset_tables()
        six = presets_for_version(tables, "6.0.1")
        seven = presets_for_version(tables, "7.0")
        unknown = presets_for_version(tables, "unknown")
        self.assertEqual(six["version"], "6")
        self.assertEqual(seven["version"], "7")
        self.assertEqual(unknown["version"], "")
        self.assertIn("wB97X-D3", six["functionals"])
        self.assertIn("def2-TZVPP", seven["basis_sets"])
        self.assertGreaterEqual(len(unknown["functionals"]), len(six["functionals"]))

    def test_preset_tables_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "presets.json"
            tables = load_preset_tables()
            tables["6"]["functionals"] = ["B3LYP", "TEST-FUNC"]
            ok, err = save_preset_tables(path, tables)
            self.assertTrue(ok, err)
            loaded = load_preset_tables(path)
            self.assertIn("TEST-FUNC", loaded["6"]["functionals"])


class TestMolGenAPI(unittest.TestCase):

    def test_api_status_and_presets(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            st = api.molgen_status()
            self.assertTrue(st["success"])
            self.assertEqual(st["rdkit_available"], RDKIT_AVAILABLE)
            p = api.molgen_presets("6.0.1")
            self.assertTrue(p["success"])
            self.assertEqual(p["version"], "6")
            self.assertIn("method_line", p)

    @unittest.skipUnless(RDKIT_AVAILABLE, "RDKit not installed")
    def test_api_generate_write_and_add_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "mols"
            api = OrcaAppAPI(tmp)
            r = api.molgen_generate(
                str(root), ["C", "N", "O"], 6, 10, 1, 1, 3, seed=17,
                method_line="! B3LYP def2-SVP opt",
            )
            self.assertTrue(r["success"], r.get("error"))
            self.assertEqual(r["generated"], 3)
            self.assertTrue(Path(r["manifest"]).is_file())
            add = api.molgen_add_to_pipeline()
            self.assertTrue(add["success"], add.get("error"))
            self.assertEqual(add["molecules"], 3)
            self.assertEqual(add["root"], str(root))
            self.assertIn("确认参数后再启动", add["hint"])

    def test_api_generate_rejects_bad_constraints(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            r = api.molgen_generate(str(Path(tmp) / "x"), [], 6, 10, 0, 1, 3)
            self.assertFalse(r["success"])
            self.assertIn("error", r)


if __name__ == "__main__":
    unittest.main()
