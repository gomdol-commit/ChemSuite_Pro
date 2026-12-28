"""v1.29 regression tests: method-passing, TDDFT inp, results, notifications."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.api import OrcaAppAPI
from core.batch.cleanup_runner import CleanupRunner
from core.batch.result_scan import FIELDS, rows_to_csv, scan_results, summarise_molecule


OUT_SAMPLE = """\
FINAL SINGLE POINT ENERGY     -123.4567890123
THE OPTIMIZATION HAS CONVERGED
SCF CONVERGED AFTER 12 CYCLES
ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS
State    Energy (cm-1)   Wavelength (nm)   Osc. Strength
   1      25000.000         400.00          0.1234
   2      30000.000         333.33          0.5000
"""


class TestMethodPassing(unittest.TestCase):
    def test_api_forwards_all_parameters_to_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            exe = Path(tmp) / "orca.exe"
            exe.write_text("stub", encoding="utf-8")
            api.cfg["orca_path"] = str(exe)
            payload = {
                "root": tmp, "maxcore_mb": 3000, "nprocs": 16,
                "method_line": "! PBE0 def2-TZVP", "charge": 1, "multiplicity": 2,
                "nroots": 9, "iroot": 3, "irootmult": "triplet",
                "dosoc": True, "tda": True, "printlevel": 4,
            }
            with mock.patch("backend.api.CleanupRunner.start",
                            return_value={"success": True}) as start:
                result = OrcaAppAPI.cleanup_start(
                    api, "s1opt", tmp, 3000, 16, True,
                    payload["method_line"], 1, 2, False, False, 2,
                    9, 3, "triplet", True, True, 4,
                )
            self.assertTrue(result["success"])
            kwargs = start.call_args.kwargs
            self.assertEqual(kwargs["method_line"], "! PBE0 def2-TZVP")
            self.assertEqual(kwargs["charge"], 1)
            self.assertEqual(kwargs["multiplicity"], 2)
            self.assertEqual(kwargs["nroots"], 9)
            self.assertEqual(kwargs["irootmult"], "triplet")
            self.assertTrue(kwargs["tda"])
            self.assertEqual(kwargs["printlevel"], 4)


class TestStageInpGeneration(unittest.TestCase):
    def _folder(self, tmp, name):
        folder = Path(tmp) / name
        folder.mkdir()
        (folder / f"{name}.xyz").write_text(
            "2\ncomment\nC 0 0 0\nH 0 0 1\n", encoding="utf-8")
        return folder

    def test_s1_inp_has_tddft_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(tmp, "m1")
            inp = CleanupRunner.make_inp_from_xyz(
                folder, "m1", "! wB97X-D3 def2-SVP", 2000, 8, 0, 1,
                stage="s1", nroots=7, iroot=2, irootmult="singlet",
            )
            text = inp.read_text(encoding="utf-8")
            self.assertIn("%tddft", text)
            self.assertIn("nroots 7", text)
            self.assertIn("iroot 2", text)
            self.assertIn("irootmult singlet", text)

    def test_t1_inp_has_triplet_tddft(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(tmp, "m1")
            inp = CleanupRunner.make_inp_from_xyz(
                folder, "m1", "! PBE0 def2-SVP", 2000, 8, 0, 1,
                stage="t1", nroots=5, iroot=1, irootmult="triplet",
            )
            text = inp.read_text(encoding="utf-8")
            self.assertIn("%tddft", text)
            self.assertIn("irootmult triplet", text)

    def test_soc_inp_has_soc_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(tmp, "m1")
            inp = CleanupRunner.make_inp_from_xyz(
                folder, "m1", "! PBE0 def2-TZVP", 2000, 8, 0, 1,
                stage="soc", nroots=6, dosoc=True, tda=True, printlevel=4,
            )
            text = inp.read_text(encoding="utf-8")
            self.assertIn("%tddft", text)
            self.assertIn("dosoc true", text)
            self.assertIn("TDA true", text)
            self.assertIn("printlevel 4", text)

    def test_base_inp_has_no_tddft(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(tmp, "m1")
            inp = CleanupRunner.make_inp_from_xyz(
                folder, "m1", "! B3LYP def2-SVP Opt", 2000, 8, 0, 1, stage="base",
            )
            text = inp.read_text(encoding="utf-8")
            self.assertNotIn("%tddft", text)
            self.assertIn("*xyz 0 1", text)


class TestResultScan(unittest.TestCase):
    def test_summarise_molecule_parses_real_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "m1"
            folder.mkdir()
            (folder / "m1.out").write_text(OUT_SAMPLE, encoding="utf-8")
            row = summarise_molecule(folder)
            self.assertAlmostEqual(row["energy_hartree"], -123.4567890123)
            self.assertTrue(row["scf_converged"])
            self.assertTrue(row["opt_converged"])
            self.assertEqual(row["state_count"], 2)
            # Strongest = highest oscillator strength (0.5 -> 333.33 nm).
            self.assertEqual(row["peak_wavelength_nm"], 333.33)
            self.assertAlmostEqual(row["peak_osc"], 0.5)

    def test_scan_results_skips_folders_without_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "m1").mkdir()
            folder = Path(tmp) / "m2"
            folder.mkdir()
            (folder / "m2.out").write_text(OUT_SAMPLE, encoding="utf-8")
            r = scan_results(tmp)
            self.assertTrue(r["success"])
            self.assertEqual(r["count"], 1)
            self.assertEqual(r["rows"][0]["molecule"], "m2")

    def test_rows_to_csv_has_bom_compatible_fields(self):
        csv_text = rows_to_csv([{
            "molecule": "m1", "energy_hartree": -1.0, "opt_converged": True,
        }])
        self.assertIn("molecule", csv_text)
        self.assertIn("peak_wavelength_nm", csv_text)
        self.assertIn("m1", csv_text)

    def test_api_results_scan_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "m1"
            folder.mkdir()
            (folder / "m1.out").write_text(OUT_SAMPLE, encoding="utf-8")
            r = OrcaAppAPI(tmp).results_scan(tmp)
            self.assertTrue(r["success"])
            self.assertEqual(r["rows"][0]["state_count"], 2)


class TestHomeAggregate(unittest.TestCase):
    def test_home_status_empty_when_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = OrcaAppAPI(tmp).home_status()
            self.assertTrue(r["success"])
            self.assertFalse(r["running"])
            self.assertEqual(r["pages"], [])

    def test_home_status_reflects_running_single_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            api.cleanup_runners["s1opt"]._state["running"] = True
            api.cleanup_runners["s1opt"]._state["done"] = 3
            api.cleanup_runners["s1opt"]._state["total"] = 10
            r = api.home_status()
            self.assertTrue(r["running"])
            self.assertEqual(r["pages"][0]["label"], "S1优化")
            self.assertEqual(r["pages"][0]["done"], 3)


class TestFailureNotification(unittest.TestCase):
    def test_throttling_allows_only_two_per_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            api.cfg["notifications_enabled"] = True
            api._fail_notify_count = 0
            with mock.patch("core.notifications.notify", return_value=True) as notify:
                for _ in range(5):
                    api._fail_notifier("m1", "s1", "SCF failed")
            self.assertEqual(notify.call_count, 2)

    def test_disabled_flag_skips_notification(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            api.cfg["notifications_enabled"] = False
            api._fail_notify_count = 0
            with mock.patch("core.notifications.notify", return_value=True) as notify:
                api._fail_notifier("m1", "s1", "SCF failed")
            notify.assert_not_called()


class TestStageParamsExtended(unittest.TestCase):
    def test_all_fields_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = OrcaAppAPI(tmp)
            r = api.save_stage_params(
                "s1opt", "/tmp/s1", 3000, 16, 3,
                "! PBE0 def2-TZVP", 1, 2, 9, 3, "triplet",
            )
            self.assertTrue(r["success"])
            saved = json.loads((Path(tmp) / "config.json").read_text(encoding="utf-8"))
            p = saved["stage_params"]["s1opt"]
            self.assertEqual(p["method_line"], "! PBE0 def2-TZVP")
            self.assertEqual(p["charge"], 1)
            self.assertEqual(p["multiplicity"], 2)
            self.assertEqual(p["nroots"], 9)
            self.assertEqual(p["irootmult"], "triplet")


if __name__ == "__main__":
    unittest.main()
