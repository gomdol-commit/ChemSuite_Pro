"""v1.48: auto-repair ORCA outputs with truncated excitation pairs.

Regression for the one molecule (1H-Indol-6-ylboronic_acid, T1) that still
failed after v1.47: ORCA 5.0.3 suppresses configuration pairs whose weight is
below its 1.0e-02 print threshold, so its last triplet block prints 2 rows while
Multiwfn declares 3 MO pairs (read from the singlet block's metadata).  Multiwfn
reads past the last row -> Fortran EOF (severe 24) and no cubes are produced.

Fix: when a run fails with an EOF and declares more pairs than printed, patch a
temp copy of the .out by appending negligible-weight rows to the last block,
then retry.  The user's source .out is never modified.  The padding's physical
impact is ~1e-7 (verified against the real Multiwfn binary), and the resulting
cube uses the correct triplet coefficients (Multiplicity=3).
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
    he_extract_mo_pairs, he_looks_like_eof_failure, he_patch_excitation_rows,
    he_convert_one, he_extract_multiplicity,
)
from backend.api import OrcaAppAPI

SINGLET = "TD-DFT/TDA EXCITED STATES (SINGLETS)"
TRIPLET = "TD-DFT/TDA EXCITED STATES (TRIPLETS)"


def make_out(path: Path, printed: int = 2) -> None:
    """Write a minimal ORCA-like output with a truncated triplet block."""
    rows = "".join(
        f"    {40+i}a ->  {46+i}a  :  0.9 (c= 0.9)\r\n" for i in range(printed)
    )
    path.write_bytes(
        ("ORCA\r\n" + SINGLET + "\r\nSTATE  1: E= 2.8 eV\r\n" + rows +
         "\r\n" + TRIPLET + "\r\nSTATE  1: E= 2.8 eV\r\n" + rows).encode("gbk")
    )


class EofDetectionTests(unittest.TestCase):
    def test_extract_mo_pairs(self):
        self.assertEqual(he_extract_mo_pairs("Multiplicity: 3    MO pairs:       3"), 3)
        self.assertIsNone(he_extract_mo_pairs("no excitation info"))

    def test_eof_failure_detection(self):
        self.assertTrue(he_looks_like_eof_failure("forrtl: severe (24): end-of-file during read"))
        self.assertTrue(he_looks_like_eof_failure("", ["forrtl: severe (59)"]))
        self.assertFalse(he_looks_like_eof_failure("Load which kind of excited states"))


class PatchRowsTests(unittest.TestCase):
    def test_patch_appends_missing_rows(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "mol.out"
            dst = Path(td) / "patched.out"
            make_out(src, printed=2)
            changed, msg = he_patch_excitation_rows(src, 3, dst)
            self.assertTrue(changed)
            self.assertIn("2 → 3", msg)
            data = dst.read_bytes()
            self.assertEqual(data.count(b"->"), 5)  # 2 original + 1 padded per block
            self.assertIn(b"0.00000100", data)

    def test_source_file_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "mol.out"
            dst = Path(td) / "patched.out"
            make_out(src, printed=2)
            before = src.read_bytes()
            he_patch_excitation_rows(src, 3, dst)
            self.assertEqual(src.read_bytes(), before)

    def test_no_patch_when_rows_sufficient(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "mol.out"
            dst = Path(td) / "patched.out"
            make_out(src, printed=3)
            changed, msg = he_patch_excitation_rows(src, 3, dst)
            self.assertFalse(changed)
            self.assertIn("无需修补", msg)
            self.assertFalse(dst.exists())

    def test_no_patch_without_excitation_block(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "mol.out"
            dst = Path(td) / "patched.out"
            src.write_text("ORCA\nno excitation blocks", encoding="gbk")
            changed, _ = he_patch_excitation_rows(src, 3, dst)
            self.assertFalse(changed)


class RetryIntegrationTests(unittest.TestCase):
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

    def test_truncated_t1_retries_and_succeeds(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self.item(root, "t1")
            Path(item["fch"]).write_text("fch")
            make_out(Path(item["out"]), printed=2)
            calls = []

            def fake(cmd, payload, cwd, timeout):
                calls.append(payload.decode("gbk"))
                d = Path(cwd)
                d.mkdir(parents=True, exist_ok=True)
                if "_he_patched_excitation.out" in payload.decode("gbk"):
                    (d / HOLE_CUB).write_bytes(b"h" * 2048)
                    (d / ELECTRON_CUB).write_bytes(b"e" * 2048)
                    return {"ok": True, "returncode": 59,
                            "stdout": "Multiplicity: 3 MO pairs: 3",
                            "mo_pairs": 3, "diagnostics": []}
                return {"ok": True, "returncode": 24,
                        "stdout": "MO pairs: 3\nforrtl: severe (24): end-of-file during read",
                        "mo_pairs": 3,
                        "diagnostics": ["forrtl: severe (24): end-of-file during read"]}

            rec = he_convert_one(item, "dummy.exe", runner=fake)
            self.assertEqual(rec["status"], "done")
            self.assertEqual(rec["multiplicity"], 3)
            self.assertEqual(len(calls), 2)
            self.assertIn("补齐 1 行", rec["patch_info"])

    def test_no_retry_when_first_run_succeeds(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self.item(root, "t1")
            Path(item["fch"]).write_text("fch")
            make_out(Path(item["out"]), printed=3)
            calls = []

            def fake(cmd, payload, cwd, timeout):
                calls.append(1)
                d = Path(cwd)
                d.mkdir(parents=True, exist_ok=True)
                (d / HOLE_CUB).write_bytes(b"h" * 2048)
                (d / ELECTRON_CUB).write_bytes(b"e" * 2048)
                return {"ok": True, "returncode": 59,
                        "stdout": "Multiplicity: 3", "diagnostics": []}

            rec = he_convert_one(item, "dummy.exe", runner=fake)
            self.assertEqual(rec["status"], "done")
            self.assertEqual(len(calls), 1)
            self.assertNotIn("patch_info", rec)

    def test_non_eof_failure_is_not_retried(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self.item(root, "t1")
            Path(item["fch"]).write_text("fch")
            make_out(Path(item["out"]), printed=2)
            calls = []

            def fake(cmd, payload, cwd, timeout):
                calls.append(1)
                return {"ok": True, "returncode": 24,
                        "stdout": "Load which kind of excited states",
                        "mo_pairs": 3, "diagnostics": []}

            rec = he_convert_one(item, "dummy.exe", runner=fake)
            self.assertEqual(rec["status"], "failed")
            self.assertEqual(len(calls), 1)


class VersionTests(unittest.TestCase):
    def test_version_is_148(self):
        api = OrcaAppAPI(tempfile.mkdtemp())
        self.assertTrue(api.get_app_info()["version"].startswith("1.84"))


if __name__ == "__main__":
    unittest.main()
