"""v1.32 regression tests: optional molecular-level features in result summary.

Contract confirmed with the user:
  1. Two molecular-level groups are parsed from .out text only: TDDFT
     photophysics (from 计算.ipynb) and global descriptors (from 全局特征.py).
     Atomic features (torch/model) are NOT included.
  2. Four source roots are optional; an empty root skips that group entirely.
  3. Molecules are matched by the same folder name as the primary scan root;
     missing values stay None (UI shows a dash), never guessed.
  4. No pandas / torch dependency; CSV export covers the new columns.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI
from core.batch.photo_features import (
    GLOBAL_COLS, PHOTO_COLS, enrich_rows, extract_dipole, extract_homo_lumo,
    extract_rotational, global_descriptors, parse_emission_energy_and_oscillator,
    parse_soc_pair, photophysics,
)

S1_OUT = """ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS
   State    Energy  Wavelength   fosc        T2         TX        TY        TZ
              (cm-1)    (nm)
   ----------------------------------------------------------------------------
      1     25000.0     400.0   0.100000  1.000000   0.100000  0.200000  0.300000

CALCULATED SOCME BETWEEN TRIPLETS AND SINGLETS
  T  S        Re          Im          Re          Im          Re          Im
  ----------------------------------------------------------------------------
   1  1 (   0.100000,   0.000000) (   0.200000,   0.000000) (  -0.300000,   0.000000)
   1  0 (   0.020000,   0.000000) (   0.030000,   0.000000) (   0.040000,   0.000000)
"""

T1_OUT = """ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS
   State    Energy  Wavelength   fosc        T2         TX        TY        TZ
      1     20000.0     500.0   0.050000   1.000000   0.1  0.2  0.3
"""

GLOBAL_OUT = """ORBITAL ENERGIES
 NO   OCC          E(Eh)            E(eV)
  0  2.000000     -10.000000       -272.114000
  1  2.000000      -5.000000       -136.057000
  2  0.000000       1.000000         27.211400
  3  0.000000       2.000000         54.422800

DIPOLE MOMENT
Magnitude (Debye) :       2.500000
Total Dipole Moment :      1.000000   2.000000   1.500000

Rotational constants in cm-1:   1.234567   0.234567   0.123456
"""


def write_out(root, name, text):
    folder = Path(root) / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.out").write_text(text, encoding="utf-8")
    return folder


class ParseTests(unittest.TestCase):
    def test_parse_emission_energy_oscillator_and_mu(self):
        energy, fosc, mu = parse_emission_energy_and_oscillator(S1_OUT)
        self.assertAlmostEqual(energy, 25000 * 0.000123984, places=6)
        self.assertAlmostEqual(fosc, 0.1)
        self.assertAlmostEqual(mu, (0.1 ** 2 + 0.2 ** 2 + 0.3 ** 2) ** 0.5)

    def test_parse_soc_10_and_11_distinct(self):
        self.assertAlmostEqual(parse_soc_pair(S1_OUT, 1, 0),
                               (0.02 ** 2 + 0.03 ** 2 + 0.04 ** 2) ** 0.5)
        self.assertAlmostEqual(parse_soc_pair(S1_OUT, 1, 1),
                               (0.1 ** 2 + 0.2 ** 2 + 0.3 ** 2) ** 0.5)

    def test_parse_missing_tables_return_none(self):
        self.assertEqual(parse_emission_energy_and_oscillator("no table here"), (None, None, None))
        self.assertIsNone(parse_soc_pair("no table", 1, 0))

    def test_extract_homo_lumo_uses_last_section(self):
        homo, lumo = extract_homo_lumo("ORBITAL ENERGIES\nNO OCC E(Eh) E(eV)\n0 2.0 -1.0 -27.2\n1 0.0 1.0 27.2\n\n" + GLOBAL_OUT)
        self.assertAlmostEqual(homo, -136.057, places=3)
        self.assertAlmostEqual(lumo, 27.2114, places=3)

    def test_extract_dipole_and_rotational(self):
        dipole, comps = extract_dipole(GLOBAL_OUT)
        self.assertAlmostEqual(dipole, 2.5)
        self.assertEqual(comps, {"x": 1.0, "y": 2.0, "z": 1.5})
        self.assertEqual(tuple(round(v, 6) for v in extract_rotational(GLOBAL_OUT)),
                         (1.234567, 0.234567, 0.123456))

    def test_missing_global_tables_return_none(self):
        self.assertEqual(extract_homo_lumo("nothing"), (None, None))
        self.assertEqual(extract_dipole("nothing"), (None, None))
        self.assertEqual(extract_rotational("nothing"), (None, None, None))


class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.s1 = self.base / "S1优化"
        self.t1 = self.base / "T1优化"
        self.soc = self.base / "SOC计算"
        self.glb = self.base / "优化基态"
        for root in (self.s1, self.t1, self.soc, self.glb):
            root.mkdir()
        write_out(self.s1, "mol_a", S1_OUT)
        write_out(self.t1, "mol_a", T1_OUT)
        write_out(self.soc, "mol_a", S1_OUT)
        write_out(self.glb, "mol_a", GLOBAL_OUT)

    def tearDown(self):
        self.tmp.cleanup()

    def test_photophysics_all_fields(self):
        row = photophysics("mol_a", str(self.s1), str(self.t1), str(self.soc))
        for key, _ in PHOTO_COLS:
            self.assertIsNotNone(row.get(key), key)
        self.assertAlmostEqual(row["p_lambda_s1_nm"], 1239.841984 / (25000 * 0.000123984), places=3)
        self.assertAlmostEqual(row["p_lambda_t1_nm"], 1239.841984 / (20000 * 0.000123984), places=3)
        self.assertAlmostEqual(row["p_soc_cm"], (0.02 ** 2 + 0.03 ** 2 + 0.04 ** 2) ** 0.5)
        self.assertAlmostEqual(row["p_kp_us"], 10e-6)
        self.assertGreater(row["p_tau_p_ms"], 0)

    def test_global_descriptors_all_fields(self):
        row = global_descriptors("mol_a", str(self.glb))
        for key, _ in GLOBAL_COLS:
            self.assertIsNotNone(row.get(key), key)
        self.assertAlmostEqual(row["g_gap_ev"], 27.2114 - (-136.057), places=3)

    def test_empty_roots_skip_both_groups(self):
        meta = enrich_rows([{"molecule": "mol_a"}], "", "", "", "")
        self.assertFalse(meta["active"]["photo"])
        self.assertFalse(meta["active"]["global"])
        self.assertEqual(meta["columns"]["photo"], [])
        self.assertEqual(meta["columns"]["global"], [])

    def test_partial_roots_skip_missing_group(self):
        rows = [{"molecule": "mol_a"}, {"molecule": "not_found"}]
        meta = enrich_rows(rows, str(self.s1), "", "", str(self.glb))
        self.assertTrue(meta["active"]["photo"])
        self.assertTrue(meta["active"]["global"])
        self.assertEqual(len(meta["columns"]["photo"]), 10)
        self.assertEqual(len(meta["columns"]["global"]), 10)
        # matched molecule has values
        self.assertIsNotNone(rows[0]["p_lambda_s1_nm"])
        self.assertIsNotNone(rows[0]["g_homo_ev"])
        # unmatched molecule stays None for all fields, no exception
        for key, _ in PHOTO_COLS + GLOBAL_COLS:
            self.assertIsNone(rows[1].get(key), key)

    def test_primary_root_defines_molecule_list(self):
        primary = self.base / "primary"
        write_out(primary, "mol_a", S1_OUT)
        write_out(primary, "mol_z", S1_OUT)
        from core.batch.result_scan import scan_results
        scanned = scan_results(str(primary))
        self.assertEqual(scanned["count"], 2)
        enrich_rows(scanned["rows"], str(self.s1), str(self.t1), str(self.soc), str(self.glb))
        by_name = {r["molecule"]: r for r in scanned["rows"]}
        self.assertIsNotNone(by_name["mol_a"]["p_lambda_s1_nm"])
        self.assertIsNone(by_name["mol_z"]["p_lambda_s1_nm"])

    def test_api_backward_compatible_and_new_params(self):
        api = OrcaAppAPI(str(self.base / "cfg"))
        primary = self.base / "primary2"
        write_out(primary, "mol_a", S1_OUT)
        old = api.results_scan(str(primary))
        self.assertTrue(old["success"])
        self.assertEqual(old["columns"]["photo"], [])
        new = api.results_scan(str(primary), str(self.s1), str(self.t1), str(self.soc), str(self.glb))
        self.assertTrue(new["success"])
        self.assertEqual(len(new["columns"]["photo"]), 10)
        self.assertEqual(len(new["columns"]["global"]), 10)
        self.assertIsNotNone(new["rows"][0]["p_lambda_s1_nm"])


class FrontendTests(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")

    def test_html_has_optional_roots_and_collapsed_area(self):
        for marker in ("resS1Root", "resT1Root", "resSocRoot", "resGlobalRoot",
                       "resExtraResult", "resPhotoTable", "resGlobalTable", "data-res-pick"):
            self.assertIn(marker, self.html)

    def test_collapsed_area_is_hidden_by_default(self):
        self.assertIn('id="resExtraResult" style="margin-top:10px" hidden', self.html)

    def test_param_order_matches_backend_signature(self):
        segment = self.js.split("var params = {", 1)[1].split("};", 1)[0]
        keys = [line.strip().split(":")[0] for line in segment.splitlines() if ":" in line]
        self.assertEqual(keys, ["root", "s1_root", "t1_root", "soc_root", "global_root"])

    def test_csv_exports_new_columns(self):
        self.assertIn("(resState.columns.photo || []).forEach(function (c) { cols.push(c[0]); })", self.js)
        self.assertIn("(resState.columns.global || []).forEach(function (c) { cols.push(c[0]); })", self.js)

    def test_missing_values_show_dash(self):
        self.assertIn("? '—' : resFmt(v, 6)", self.js)

    def test_version_bumped(self):
        info = OrcaAppAPI(str(Path(tempfile.mkdtemp()) / "cfg")).get_app_info()
        self.assertIn("1.84", info["version"])
        self.assertIn("DirectoryAlignment", info["version"])


if __name__ == "__main__":
    unittest.main()
