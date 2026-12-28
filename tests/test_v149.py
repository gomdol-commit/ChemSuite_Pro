"""v1.50: natural transition orbital (NTO) batch generation.

Covers the user-agreed layout/naming, the adaptive 18->6 keystrokes,
skip/overwrite behaviour, spin validation, the v1.48 truncated-pair retry,
batch summaries, and the API/config wiring.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI
from core.batch import (
    NTO_DIR_NAME, NTO_SUFFIX,
    derive_nto_root, nto_filename, nto_out_roots, scan_nto,
    nto_build_payload, nto_payload_for_out, nto_convert_one, nto_convert_batch,
)

SINGLET = "TD-DFT/TDA EXCITED STATES (SINGLETS)"
TRIPLET = "TD-DFT/TDA EXCITED STATES (TRIPLETS)"


def write_out(path: Path, stages=("s", "t"), states: int = 2, printed: int = 3) -> None:
    """Write a minimal ORCA-like .out that inspect_excitation/patch understand."""
    chunks = ["ORCA"]
    rows = "".join(
        f"    {40 + i}a ->  {46 + i}a  :  0.9 (c= 0.9)\r\n" for i in range(printed)
    )
    for tag in stages:
        chunks.append(SINGLET if tag == "s" else TRIPLET)
        for i in range(states):
            chunks.append(f"STATE  {i + 1}: E= 2.8 eV\r\n")
            if i == 0:
                chunks.append(rows)
        chunks.append("")
    path.write_bytes("\r\n".join(chunks).encode("gbk"))


class PathAndScanTests(unittest.TestCase):
    def test_derive_root_and_suffix(self):
        self.assertEqual(derive_nto_root(r"D:\calc\优化基态"), r"D:\calc\自然轨道跃迁")
        self.assertEqual(derive_nto_root(""), "")
        self.assertEqual(nto_filename("s1", "mol"), "molS1NTOs.fch")
        self.assertEqual(nto_filename("t1", "mol"), "molT1NTOs.fch")
        self.assertEqual(NTO_DIR_NAME, "自然轨道跃迁")
        self.assertEqual(NTO_SUFFIX["t1"], "T1NTOs.fch")

    def test_out_roots_follow_source_parent(self):
        roots = nto_out_roots(r"D:\calc\优化基态")
        self.assertEqual(roots["s1"], r"D:\calc\S1优化")
        self.assertEqual(roots["t1"], r"D:\calc\T1优化")

    def test_scan_finds_both_stages_and_skips_missing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fch_root = root / "Multiwfn转换"
            src_root = root / "优化基态"
            for stage, label in (("s1", "S1优化"), ("t1", "T1优化")):
                for name in ("molA", "molB"):
                    fd = fch_root / label / name
                    fd.mkdir(parents=True)
                    (fd / f"{name}.fch").write_bytes(b"fch")
                    od = src_root.parent / label / name
                    od.mkdir(parents=True)
                    write_out(od / f"{name}.out")
            # One molecule lacks its .out and must be reported as skipped.
            (fch_root / "S1优化" / "molA" / "molA.fch").write_bytes(b"fch")
            (src_root.parent / "S1优化" / "molA" / "molA.out").unlink()
            result = scan_nto(fch_root, src_root, ["s1", "t1"])
            self.assertTrue(result["success"])
            self.assertEqual(result["count"], 3)
            self.assertEqual(result["existing"], 0)
            self.assertEqual(len(result["skipped"]), 1)
            self.assertIn("缺少 .out", result["skipped"][0]["reason"])
            self.assertEqual(result["output_root"], str(root / NTO_DIR_NAME))
            rec = result["molecules"][0]
            self.assertTrue(rec["nto"].endswith("S1NTOs.fch"))

    def test_scan_requires_roots(self):
        result = scan_nto("", r"D:\calc\优化基态", ["s1"])
        self.assertFalse(result["success"])
        self.assertIn("请选择", result["error"])


class PayloadTests(unittest.TestCase):
    def test_s1_sequence_with_multiple_states(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "mol.out"
            write_out(out, stages=("s",), states=2)
            payload, info = nto_payload_for_out(out, "s1", "target.fch", 1)
            self.assertEqual(payload.decode("gbk").splitlines(),
                             ["18", "6", str(out), "1", "2", "target.fch", "0", "q"])
            self.assertFalse(info["spin_prompt"])
            self.assertTrue(info["state_prompt"])

    def test_t1_sequence_with_spin_and_state(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "mol.out"
            write_out(out, stages=("s", "t"), states=2)
            payload, info = nto_payload_for_out(out, "t1", "target.fch", 1)
            self.assertEqual(payload.decode("gbk").splitlines(),
                             ["18", "6", str(out), "3", "1", "2", "target.fch", "0", "q"])
            self.assertTrue(info["spin_prompt"])
            self.assertTrue(info["state_prompt"])

    def test_single_state_skips_state_answer(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "mol.out"
            write_out(out, stages=("s", "t"), states=1)
            payload, info = nto_payload_for_out(out, "t1", "target.fch", 2)
            lines = payload.decode("gbk").splitlines()
            self.assertEqual(lines, ["18", "6", str(out), "3", "2", "target.fch", "0", "q"])
            self.assertFalse(info["state_prompt"])

    def test_build_payload_without_optional_answers(self):
        payload = nto_build_payload("out", "target", 1, spin=None, state_prompt=False)
        self.assertEqual(payload.decode("gbk").splitlines(),
                         ["18", "6", "out", "2", "target", "0", "q"])


class ConvertOneTests(unittest.TestCase):
    @staticmethod
    def item(root: Path, stage: str) -> dict:
        label = "S1优化" if stage == "s1" else "T1优化"
        work = root / "自然轨道跃迁" / label / "mol"
        return {
            "name": "mol", "stage": stage, "stage_label": label,
            "fch": str(root / f"{stage}.fch"),
            "out": str(root / f"{stage}.out"),
            "work_dir": str(work),
            "nto": str(work / nto_filename(stage, "mol")),
        }

    def _prepare(self, root: Path, stage: str, states: int = 2, printed: int = 3):
        item = self.item(root, stage)
        Path(item["fch"]).write_bytes(b"fch")
        write_out(Path(item["out"]), stages=("s", "t") if stage == "t1" else ("s",),
                  states=states, printed=printed)
        return item

    def test_existing_result_is_skipped_without_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self._prepare(root, "s1")
            Path(item["nto"]).parent.mkdir(parents=True)
            Path(item["nto"]).write_bytes(b"old" * 1000)
            calls = []

            def fake(cmd, payload, cwd, timeout):
                calls.append(1)
                return {"ok": True, "stdout": ""}

            rec = nto_convert_one(item, "dummy.exe", runner=fake)
            self.assertEqual(rec["status"], "skipped")
            self.assertEqual(calls, [])

    def test_overwrite_regenerates(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self._prepare(root, "s1")
            Path(item["nto"]).parent.mkdir(parents=True)
            Path(item["nto"]).write_bytes(b"old")

            def fake(cmd, payload, cwd, timeout):
                Path(item["nto"]).write_bytes(b"new" * 1000)
                return {"ok": True, "stdout": "Multiplicity: 1", "diagnostics": []}

            rec = nto_convert_one(item, "dummy.exe", overwrite=True, runner=fake)
            self.assertEqual(rec["status"], "done")
            self.assertEqual(rec["multiplicity"], 1)
            self.assertEqual(Path(item["nto"]).read_bytes(), b"new" * 1000)

    def test_wrong_multiplicity_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self._prepare(root, "t1")

            def fake(cmd, payload, cwd, timeout):
                Path(item["nto"]).write_bytes(b"fch" * 100)
                return {"ok": True, "stdout": "Multiplicity: 1", "diagnostics": []}

            rec = nto_convert_one(item, "dummy.exe", runner=fake)
            self.assertEqual(rec["status"], "failed")
            self.assertIn("自旋不符", rec["reason"])
            self.assertEqual(rec["multiplicity"], 1)

    def test_truncated_t1_retries_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self._prepare(root, "t1", states=1, printed=2)
            before = Path(item["out"]).read_bytes()
            calls = []

            def fake(cmd, payload, cwd, timeout):
                text = payload.decode("gbk")
                calls.append(text)
                if "_nto_patched_excitation.out" in text:
                    Path(item["nto"]).write_bytes(b"f" * 2048)
                    return {"ok": True, "stdout": "Multiplicity: 3",
                            "mo_pairs": 3, "diagnostics": []}
                return {"ok": True,
                        "stdout": "MO pairs: 3\nforrtl: severe (24): end-of-file during read",
                        "mo_pairs": 3,
                        "diagnostics": ["forrtl: severe (24): end-of-file during read"]}

            rec = nto_convert_one(item, "dummy.exe", runner=fake)
            self.assertEqual(rec["status"], "done")
            self.assertEqual(rec["multiplicity"], 3)
            self.assertEqual(len(calls), 2)
            self.assertIn("补齐 1 行", rec["patch_info"])
            self.assertEqual(Path(item["out"]).read_bytes(), before)
            self.assertFalse((Path(item["work_dir"]) / "_nto_patched_excitation.out").exists())

    def test_non_eof_failure_is_not_retried(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            item = self._prepare(root, "t1")

            def fake(cmd, payload, cwd, timeout):
                return {"ok": True, "stdout": "Load which kind of excited states",
                        "mo_pairs": 3, "diagnostics": []}

            rec = nto_convert_one(item, "dummy.exe", runner=fake)
            self.assertEqual(rec["status"], "failed")
            self.assertIn("未生成", rec["reason"])


class BatchAndApiTests(unittest.TestCase):
    def test_batch_summary(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            items = []
            for stage in ("s1", "t1"):
                item = self.__class__._item(root, stage)
                Path(item["fch"]).write_bytes(b"fch")
                write_out(Path(item["out"]), stages=("s", "t") if stage == "t1" else ("s",))
                items.append(item)

            def fake(cmd, payload, cwd, timeout):
                text = payload.decode("gbk")
                target = [line for line in text.splitlines() if line.endswith(".fch")][-1]
                Path(target).write_bytes(b"f" * 1024)
                return {"ok": True, "stdout": "Multiplicity: 3" if "t1.out" in text else "Multiplicity: 1",
                        "diagnostics": []}

            dummy = root / "dummy.exe"
            dummy.write_bytes(b"stub")
            summary = nto_convert_batch(items, str(dummy), runner=fake, concurrency=2)
            self.assertEqual(summary["done"], 2)
            self.assertEqual(summary["failed"], 0)
            self.assertEqual(set(summary["stages"]), {"s1", "t1"})

    @staticmethod
    def _item(root: Path, stage: str) -> dict:
        label = "S1优化" if stage == "s1" else "T1优化"
        work = root / "自然轨道跃迁" / label / "mol"
        return {
            "name": "mol", "stage": stage, "stage_label": label,
            "fch": str(root / f"{stage}.fch"), "out": str(root / f"{stage}.out"),
            "work_dir": str(work), "nto": str(work / nto_filename(stage, "mol")),
        }

    def test_api_config_save_and_version(self):
        with tempfile.TemporaryDirectory() as td:
            api = OrcaAppAPI(td)
            cfg = api.nto_converter_config()
            self.assertTrue(cfg["success"])
            self.assertEqual(cfg["output_dir_name"], NTO_DIR_NAME)
            self.assertEqual(cfg["stages"], ["s1", "t1"])
            self.assertEqual(cfg["excited_state"], 1)
            saved = api.nto_save_config(r"D:\calc\Multiwfn转换", r"D:\calc\优化基态",
                                        ["t1"], 2, 3, True, 900)
            self.assertTrue(saved["success"])
            again = api.nto_converter_config()
            self.assertEqual(again["fch_root"], r"D:\calc\Multiwfn转换")
            self.assertEqual(again["output_root"], r"D:\calc\自然轨道跃迁")
            self.assertEqual(again["stages"], ["t1"])
            self.assertEqual(again["excited_state"], 2)
            self.assertEqual(again["concurrency"], 3)
            self.assertTrue(again["overwrite"])
            self.assertEqual(again["timeout"], 900)
            self.assertTrue(api.get_app_info()["version"].startswith("1.84"))


if __name__ == "__main__":
    unittest.main()
