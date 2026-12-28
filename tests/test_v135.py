"""v1.35 regression tests: safety + real-output parsing fixes.

Contract confirmed with the user after the v1.34 code audit:
  1. Final alignment honours the selected stage mode: five-stage mode never
     lets the (unrun) freq directory authorise removal from the five active
     directories. A preview token is bound to the mode as well as the tree.
  2. s1/soc/t1 generate calls from the frontend use the backend's positional
     argument order (pywebview calls api methods positionally).
  3. Excited-state parsing accepts genuine ORCA 8-column absorption tables and
     ignores the VELOCITY DIPOLE duplicate; SOCME parsing accepts the space
     before the closing parenthesis in real ORCA output.
  4. The spin-mixing gap uses the S1-T1 gap, not the absolute T1 energy.
"""

from __future__ import annotations

import ast
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI
from core.batch import (
    STAGE_ORDER, apply_alignment, audit_directories, normalize_stages,
)
from core.batch.directory_audit import resolve_stage_roots
from core.batch.output_parser import parse_excited_states
from core.batch.photo_features import _mueff, parse_soc_pair, photophysics

# Verbatim table shapes from a genuine ORCA .out (v1.35 audit).
REAL_ABSORPTION = """ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS
------------------------------------------------------------------------------
State   Energy    Wavelength  fosc         T2        TX        TY        TZ
        (cm-1)      (nm)                 (au**2)    (au)      (au)      (au)
------------------------------------------------------------------------------
   1   26303.9    380.2   0.072681968   0.90967   0.07789  -0.92666   0.21189
   2   28657.1    349.0   0.081284948   0.93380   0.52643   0.80060   0.12536

ABSORPTION SPECTRUM VIA TRANSITION VELOCITY DIPOLE MOMENTS
   1   26303.9    380.2   0.071910652   0.01293  -0.01014   0.11034  -0.02550
"""

REAL_SOCME = """CALCULATED SOCME BETWEEN TRIPLETS AND SINGLETS
      --------------------------------------------------------------------------------
           Root                          <T|HSO|S>  (Re, Im) cm-1
         T      S           Z                     X                     Y
      --------------------------------------------------------------------------------
         1      0    (   0.00 ,   -0.38 )    (   0.00 ,    0.53 )    (  -0.00 ,   -1.12 )
         1      1    (   0.00 ,   -0.38 )    (   0.00 ,    0.32 )    (  -0.00 ,   -0.58 )

next section
"""


class ScopeSafeAudit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.parent = Path(self.tmp.name) / "batch"
        self.parent.mkdir()
        self.roots = resolve_stage_roots(self.parent / "优化基态")
        for stage in STAGE_ORDER:
            Path(self.roots[stage]).mkdir(parents=True, exist_ok=True)
        for i in range(5):
            for stage in STAGE_ORDER:
                (Path(self.roots[stage]) / f"mol{i}").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_five_mode_ignores_stale_freq_subset(self):
        # Five-stage run leaves only the first molecule in the freq folder.
        for i in range(1, 5):
            shutil.rmtree(Path(self.roots["freq"]) / f"mol{i}")
        six = audit_directories(self.roots["base"], mode="six")
        five = audit_directories(self.roots["base"], mode="five")
        self.assertEqual(six["common_count"], 1)
        self.assertEqual(six["remove_count"], 4)
        self.assertEqual(five["common_count"], 5)
        self.assertEqual(five["remove_count"], 0)
        self.assertEqual(five["scope_count"], 5)
        self.assertEqual(five["stage_mode"], "five")
        freq = next(d for d in five["dirs"] if d["stage"] == "freq")
        self.assertFalse(freq["in_scope"])

    def test_five_mode_freq_absence_does_not_block(self):
        shutil.rmtree(self.roots["freq"])
        r = audit_directories(self.roots["base"], mode="five")
        self.assertTrue(r["safe"])
        self.assertNotIn("振动", r["missing_dirs"])
        six = audit_directories(self.roots["base"], mode="six")
        self.assertFalse(six["safe"])
        self.assertIn("振动", six["missing_dirs"])

    def test_token_is_bound_to_mode(self):
        for i in range(1, 5):
            shutil.rmtree(Path(self.roots["freq"]) / f"mol{i}")
        six = audit_directories(self.roots["base"], mode="six")
        five = audit_directories(self.roots["base"], mode="five")
        self.assertNotEqual(six["token"], five["token"])
        with mock.patch("core.batch.directory_audit.move_to_recycle_bin") as mover:
            out = apply_alignment(
                self.roots["base"], confirm=True, token=six["token"], mode="five",
            )
        self.assertFalse(out["success"])
        mover.assert_not_called()

    def test_five_mode_never_recycles_freq_folders(self):
        # mol5 exists only in the active five - freq stays untouched.
        for stage in STAGE_ORDER[:-1]:
            (Path(self.roots[stage]) / "mol5").mkdir()
        r = audit_directories(self.roots["base"], mode="five")
        self.assertEqual(r["remove_count"], 0)
        with mock.patch("core.batch.directory_audit.move_to_recycle_bin") as mover:
            out = apply_alignment(
                self.roots["base"], confirm=True, token=r["token"], mode="five",
            )
        self.assertTrue(out["success"])
        mover.assert_not_called()
        self.assertTrue((Path(self.roots["freq"]) / "mol0").is_dir())

    def test_api_forwards_mode_to_preview_and_apply(self):
        api = OrcaAppAPI(self.tmp.name)
        preview = api.directory_audit(self.roots["base"], mode="five")
        self.assertEqual(preview["mode"], "five")
        self.assertIn("不参与", preview["mode_warning"])
        with mock.patch("backend.api.apply_alignment") as applied:
            api.directory_audit_apply(
                self.roots["base"], confirm=True, token="t", mode="five",
            )
        self.assertEqual(applied.call_args.kwargs["mode"], "five")


class RealOutParsing(unittest.TestCase):
    def test_eight_column_absorption_table(self):
        states = parse_excited_states(REAL_ABSORPTION)
        self.assertEqual(len(states), 2)  # velocity table excluded
        self.assertEqual(states[0]["state"], 1)
        self.assertAlmostEqual(states[0]["value_1"], 26303.9)
        self.assertAlmostEqual(states[0]["value_2"], 380.2)
        self.assertAlmostEqual(states[0]["osc_strength"], 0.072681968)

    def test_real_socme_spacing(self):
        expected = (0.38 ** 2 + 0.53 ** 2 + 1.12 ** 2) ** 0.5
        self.assertAlmostEqual(parse_soc_pair(REAL_SOCME, 1, 0), expected, places=6)
        self.assertAlmostEqual(
            parse_soc_pair(REAL_SOCME, 1, 1),
            (0.38 ** 2 + 0.32 ** 2 + 0.58 ** 2) ** 0.5, places=6,
        )

    def test_legacy_four_column_still_parses(self):
        legacy = """ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS
State    Energy (cm-1)   Wavelength (nm)   Osc. Strength
   1      25000.000         400.00          0.1234
"""
        states = parse_excited_states(legacy)
        self.assertEqual(len(states), 1)
        self.assertAlmostEqual(states[0]["osc_strength"], 0.1234)

    def test_spin_mixing_uses_s1_t1_gap(self):
        self.assertIsNotNone(_mueff(1.0, 1.0, 0.5))  # gap present
        self.assertIsNone(_mueff(1.0, 1.0, None))    # gap missing

    def test_photophysics_gap_value_used(self):
        # SOC=1 cm-1, mu=1 Debye, delta=0.5 eV: expected value from the gap.
        soc_cm = parse_soc_pair(REAL_SOCME, 1, 0)
        expected = _mueff(soc_cm, 1.0, 0.5)
        with mock.patch("core.batch.photo_features.read_out_text",
                        return_value=REAL_SOCME), \
             mock.patch("core.batch.photo_features.molecule_out",
                        return_value=Path("dummy.out")), \
             mock.patch("core.batch.photo_features.parse_emission_energy_and_oscillator",
                        side_effect=[(2.5, 0.1, 1.0), (2.0, 0.1, 1.0)]):
            row = photophysics("m", s1_root="s1", t1_root="t1", soc_root="soc")
        self.assertAlmostEqual(row["p_delta_est"], 0.5)
        self.assertIsNotNone(row["p_mueff_debye"])
        self.assertAlmostEqual(
            row["p_mueff_debye"], expected * 2.541746, places=6,
        )


class FrontendArgOrder(unittest.TestCase):
    def setUp(self):
        self.js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        self.api_src = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
        tree = ast.parse(self.api_src)
        cls = next(
            n for n in tree.body
            if isinstance(n, ast.ClassDef) and n.name == "OrcaAppAPI"
        )
        self.sig = {
            n.name: [a.arg for a in n.args.args][1:]
            for n in cls.body if isinstance(n, ast.FunctionDef)
        }

    def _js_keys(self, name):
        m = re.search(r"api\(\s*'" + re.escape(name) + r"'\s*,\s*\{", self.js)
        self.assertIsNotNone(m, name)
        i = m.end() - 1
        depth = 0
        while i < len(self.js):
            if self.js[i] == "{":
                depth += 1
            elif self.js[i] == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        return [k.group(1) for k in re.finditer(
            r"([A-Za-z_]\w*)\s*:", self.js[m.end():i]
        )]

    def test_generate_calls_match_backend_positional_order(self):
        for name in ("s1_generate", "soc_generate", "t1_generate",
                     "force_generate", "freq_generate"):
            keys = self._js_keys(name)
            self.assertEqual(self.sig[name][:len(keys)], keys, name)

    def test_audit_apply_includes_mode(self):
        keys = self._js_keys("directory_audit_apply")
        self.assertEqual(keys, ["source_root", "targets", "confirm", "token", "mode"])
        self.assertEqual(
            self.sig["directory_audit_apply"][:len(keys)], list(keys),
        )


class MiscFixes(unittest.TestCase):
    def test_version_bumped(self):
        api = OrcaAppAPI(tempfile.mkdtemp())
        info = api.get_app_info()
        self.assertIn("1.84", info["version"])
        self.assertIn("RealOutParsing", info["version"])

    def test_flask_route_exists(self):
        main = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('@app.route("/api/system_metrics")', main)

    def test_failure_label_map(self):
        api = OrcaAppAPI(tempfile.mkdtemp())
        api.cfg["notifications_enabled"] = False
        self.assertTrue(api._fail_notifier("m", "pipeline", "x")["skipped"])
        api.cfg["notifications_enabled"] = True
        with mock.patch("core.notifications.notify") as notify:
            api._fail_notifier("m", "pipeline", "x")
        self.assertIn("一键流水", notify.call_args.args[1])

    def test_any_imported(self):
        tree = ast.parse((ROOT / "backend" / "api.py").read_text(encoding="utf-8"))
        names = set()
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module == "typing":
                names.update(a.name for a in node.names)
        self.assertIn("Any", names)


if __name__ == "__main__":
    unittest.main()
