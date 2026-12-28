"""v1.48: adaptive Multiwfn excitation prompts and spin validation.

Regression for the CT1/TT1 batch where 4 of 10 molecules failed with a
Fortran EOF.  Root cause: T1 .out files print both singlet and triplet
excitation blocks, so Multiwfn inserts a "Load which kind" prompt that the
old fixed 12-key sequence never answered.  When a T1 file had only one
triplet state the batch happened to succeed, but it analysed the singlet.

Consensus Q1-Q5:
  Q1  answer spin prompt per stage (S1=1, T1=3) and adapt to both state
      prompt layouts
  Q2  validate Multiwfn's reported multiplicity against the stage
  Q3  report the key prompt / Fortran line instead of the ntdll.dll tail
  Q4  do not auto-delete or overwrite existing cubes (user reruns manually)
  Q5  verify against the real molecules before rebuilding the exe
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.batch import (
    HOLE_CUB, ELECTRON_CUB,
    he_build_payload, he_payload_for_out, he_inspect_excitation,
    he_extract_multiplicity, he_diagnostic_lines,
    he_convert_one, he_convert_batch, he_default_runner,
)
from backend.api import OrcaAppAPI


SINGLET = "TD-DFT/TDA EXCITED STATES (SINGLETS)"
TRIPLET = "TD-DFT/TDA EXCITED STATES (TRIPLETS)"


def make_out(path: Path, kind: str = "t1", states: int = 5) -> None:
    """Write a minimal ORCA-like output with the final excitation blocks."""
    chunks = []
    if kind == "t1":
        chunks.append(
            SINGLET + "\nSTATE  1:  E= 0.1 au   2.000 eV\n"
            "    1a ->  2a  :  0.9 (c= 0.9)\n"
        )
    header = SINGLET if kind == "s1" else TRIPLET
    body = [header + "\n"]
    for idx in range(1, states + 1):
        body.append(f"STATE {idx:2d}:  E= 0.1 au   2.000 eV\n")
        body.append("    1a ->  2a  :  0.9 (c= 0.9)\n")
    chunks.append("".join(body))
    path.write_text("ORCA\n" + "".join(chunks), encoding="gbk")


class AdaptivePromptTests(unittest.TestCase):
    def test_inspect_s1_single_spin_no_spin_prompt(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "mol.out"
            make_out(out, "s1", 5)
            info = he_inspect_excitation(out, "s1")
            self.assertFalse(info["spin_prompt"])
            self.assertTrue(info["state_prompt"])
            self.assertEqual(info["states"], 5)

    def test_inspect_t1_both_spins_spin_prompt(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "mol.out"
            make_out(out, "t1", 5)
            info = he_inspect_excitation(out, "t1")
            self.assertTrue(info["spin_prompt"])
            self.assertTrue(info["state_prompt"])
            self.assertEqual(info["states"], 5)

    def test_inspect_single_state_skips_state_prompt(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "mol.out"
            make_out(out, "t1", 1)
            info = he_inspect_excitation(out, "t1")
            self.assertTrue(info["spin_prompt"])
            self.assertFalse(info["state_prompt"])
            self.assertEqual(info["states"], 1)

    def test_payload_s1_keeps_historical_sequence(self):
        payload = he_build_payload(r"D:\calc\mol.out", 2, "2")
        self.assertEqual(payload.decode("gbk").strip().split("\n"), [
            "18", "1", r"D:\calc\mol.out", "2", "1", "2",
            "10", "1", "11", "1", "0", "q",
        ])

    def test_payload_t1_multi_state_inserts_spin(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "mol.out"
            make_out(out, "t1", 5)
            payload, info = he_payload_for_out(out, "t1", 1, "2")
            lines = payload.decode("gbk").strip().split("\n")
            self.assertTrue(info["spin_prompt"])
            self.assertEqual(lines[:7], ["18", "1", str(out), "3", "1", "1", "2"])
            self.assertEqual(lines[7:], ["10", "1", "11", "1", "0", "q"])

    def test_payload_t1_single_state_omits_state_index(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "mol.out"
            make_out(out, "t1", 1)
            payload, _ = he_payload_for_out(out, "t1", 7, "2")
            lines = payload.decode("gbk").strip().split("\n")
            self.assertEqual(lines, ["18", "1", str(out), "3", "1", "2",
                                     "10", "1", "11", "1", "0", "q"])

    def test_payload_s1_multi_state_has_no_spin_answer(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "mol.out"
            make_out(out, "s1", 5)
            payload, _ = he_payload_for_out(out, "s1", 4, "2")
            lines = payload.decode("gbk").strip().split("\n")
            self.assertEqual(lines[:5], ["18", "1", str(out), "4", "1"])

    def test_unreadable_out_falls_back_to_legacy(self):
        info = he_inspect_excitation(r"D:\nonexistent\mol.out", "t1")
        self.assertTrue(info["state_prompt"])
        self.assertFalse(info["spin_prompt"])


class SpinValidationTests(unittest.TestCase):
    @staticmethod
    def item(root: Path, stage: str) -> dict:
        work = root / "空穴电子分析" / ("S1优化" if stage == "s1" else "T1优化") / "mol"
        fch = root / (stage + ".fch")
        out = root / (stage + ".out")
        return {
            "name": "mol", "stage": stage,
            "stage_label": "S1优化" if stage == "s1" else "T1优化",
            "fch": str(fch), "out": str(out), "work_dir": str(work),
            "hole": str(work / HOLE_CUB), "electron": str(work / ELECTRON_CUB),
        }

    def test_multiplicity_parsed_from_both_formats(self):
        self.assertEqual(he_extract_multiplicity("Excitation Energy: 2.8 Multiplicity: 3 MO pairs"), 3)
        self.assertEqual(he_extract_multiplicity("State: 1 Multi.: 1 MO pairs"), 1)
        self.assertIsNone(he_extract_multiplicity("no excitation info"))

    def test_diagnostic_lines_pick_prompts_not_stack_tail(self):
        text = (
            "Load which kind of excited states?\n"
            "forrtl: severe (24): end-of-file during read\n"
            "Multiwfn.exe 00007FF7 Unknown Unknown Unknown\n"
            "ntdll.dll 00007FFB Unknown Unknown Unknown\n"
        )
        lines = he_diagnostic_lines(text)
        self.assertTrue(any("Load which kind" in line for line in lines))
        self.assertTrue(any("severe (24)" in line for line in lines))
        self.assertFalse(any("ntdll.dll" in line for line in lines))

    def test_t1_wrong_spin_is_rejected_even_with_cubes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self.item(root, "t1")
            Path(item["fch"]).write_text("fch")
            Path(item["out"]).write_text("out")
            Path(item["hole"]).parent.mkdir(parents=True)

            def fake(cmd, payload, cwd, timeout):
                d = Path(cwd)
                (d / HOLE_CUB).write_bytes(b"h" * 2048)
                (d / ELECTRON_CUB).write_bytes(b"e" * 2048)
                return {"ok": True, "returncode": 59,
                        "stdout": "Multiplicity: 1", "stderr": ""}

            rec = he_convert_one(item, "dummy.exe", runner=fake)
            self.assertEqual(rec["status"], "failed")
            self.assertIn("自旋不符", rec["reason"])
            self.assertIn("3", rec["reason"])

    def test_t1_correct_spin_succeeds(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self.item(root, "t1")
            Path(item["fch"]).write_text("fch")
            Path(item["out"]).write_text("out")

            def fake(cmd, payload, cwd, timeout):
                d = Path(cwd)
                d.mkdir(parents=True, exist_ok=True)
                (d / HOLE_CUB).write_bytes(b"h" * 2048)
                (d / ELECTRON_CUB).write_bytes(b"e" * 2048)
                return {"ok": True, "returncode": 59,
                        "stdout": "Multiplicity: 3", "stderr": ""}

            rec = he_convert_one(item, "dummy.exe", runner=fake)
            self.assertEqual(rec["status"], "done")
            self.assertEqual(rec["multiplicity"], 3)

    def test_s1_wrong_triplet_spin_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self.item(root, "s1")
            Path(item["fch"]).write_text("fch")
            Path(item["out"]).write_text("out")

            def fake(cmd, payload, cwd, timeout):
                d = Path(cwd)
                d.mkdir(parents=True, exist_ok=True)
                (d / HOLE_CUB).write_bytes(b"h" * 2048)
                (d / ELECTRON_CUB).write_bytes(b"e" * 2048)
                return {"ok": True, "returncode": 59,
                        "stdout": "Multiplicity: 3", "stderr": ""}

            rec = he_convert_one(item, "dummy.exe", runner=fake)
            self.assertEqual(rec["status"], "failed")
            self.assertIn("自旋不符", rec["reason"])

    def test_missing_multiplicity_does_not_block_legacy_fakes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self.item(root, "t1")
            Path(item["fch"]).write_text("fch")
            Path(item["out"]).write_text("out")

            def fake(cmd, payload, cwd, timeout):
                d = Path(cwd)
                d.mkdir(parents=True, exist_ok=True)
                (d / HOLE_CUB).write_bytes(b"h" * 2048)
                (d / ELECTRON_CUB).write_bytes(b"e" * 2048)
                return {"ok": True, "returncode": 59, "stdout": "", "stderr": ""}

            rec = he_convert_one(item, "dummy.exe", runner=fake)
            self.assertEqual(rec["status"], "done")

    def test_failure_reason_uses_key_prompt(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self.item(root, "t1")
            Path(item["fch"]).write_text("fch")
            Path(item["out"]).write_text("out")

            def fake(cmd, payload, cwd, timeout):
                return {"ok": True, "returncode": 24, "stdout": (
                    "Load which kind of excited states?\n"
                    "forrtl: severe (24): end-of-file during read\n"
                    "ntdll.dll Unknown Unknown Unknown\n"), "stderr": ""}

            rec = he_convert_one(item, "dummy.exe", runner=fake)
            self.assertEqual(rec["status"], "failed")
            self.assertIn("Load which kind", rec["reason"])
            self.assertNotIn("ntdll.dll", rec["reason"])

    def test_default_runner_preserves_multiplicity_before_truncation(self):
        # The summary is printed thousands of characters before the 4K tail.
        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "fake_multiwfn.py"
            script.write_text(
                "import sys\n"
                "sys.stdout.write('x' * 9000)\n"
                "sys.stdout.write('Multiplicity: 3\\n')\n"
                "sys.stdout.write('y' * 9000)\n",
                encoding="utf-8",
            )
            run = he_default_runner([sys.executable, str(script)], b"", str(td), 60)
            self.assertTrue(run["ok"])
            self.assertEqual(run["multiplicity"], 3)
            self.assertNotIn("Multiplicity", run["stdout"])


class VersionTests(unittest.TestCase):
    def test_version_is_147(self):
        api = OrcaAppAPI(tempfile.mkdtemp())
        self.assertTrue(api.get_app_info()["version"].startswith("1.84"))

    def test_batch_records_spin_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mw = root / "Multiwfn.exe"
            mw.write_bytes(b"exe")
            items = []
            for stage in ("s1", "t1"):
                item = self.item_for(root, stage)
                Path(item["fch"]).parent.mkdir(parents=True, exist_ok=True)
                Path(item["fch"]).write_text("f")
                Path(item["out"]).write_text("o")
                items.append(item)

            def fake(cmd, payload, cwd, timeout):
                d = Path(cwd)
                d.mkdir(parents=True, exist_ok=True)
                (d / HOLE_CUB).write_bytes(b"h" * 1024)
                (d / ELECTRON_CUB).write_bytes(b"e" * 1024)
                return {"ok": True, "returncode": 59, "stdout": "", "stderr": ""}

            result = he_convert_batch(items, str(mw), runner=fake)
            self.assertEqual(result["done"], 2)
            self.assertTrue(all("multiplicity" in rec for rec in result["results"]))

    @staticmethod
    def item_for(root: Path, stage: str) -> dict:
        work = root / "空穴电子分析" / ("S1优化" if stage == "s1" else "T1优化") / "mol"
        fch = root / (stage + ".fch")
        out = root / (stage + ".out")
        return {
            "name": "mol", "stage": stage,
            "stage_label": "S1优化" if stage == "s1" else "T1优化",
            "fch": str(fch), "out": str(out), "work_dir": str(work),
            "hole": str(work / HOLE_CUB), "electron": str(work / ELECTRON_CUB),
        }


if __name__ == "__main__":
    unittest.main()
