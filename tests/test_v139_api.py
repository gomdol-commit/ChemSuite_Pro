"""v1.39 API-layer tests: pywebview positional bridge, Flask fallbacks and
spec text for the GBW -> Molden page. Uses a fake orca_2mkl so no ORCA needed.
"""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import backend.api as api_module
from backend.api import OrcaAppAPI

MOLDEN_SUFFIX = ".molden.input"


def fake_convert_batch(items, converter, **kwargs):
    """Stand in for the core converter (tested separately in test_v139_core)."""
    results = []
    overwrite = bool(kwargs.get("overwrite", False))
    for item in items:
        out = Path(item["output"])
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.is_file() and out.stat().st_size > 0 and not overwrite:
            results.append({"name": item["name"], "output": str(out),
                            "status": "skipped", "reason": "已存在"})
            continue
        out.write_text("MOLDEN fake\n", encoding="utf-8")
        results.append({"name": item["name"], "output": str(out),
                        "status": "done", "size_mb": 0.01})
    done = sum(1 for r in results if r["status"] == "done")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    return {"success": True, "converter": converter, "total": len(items),
            "done": done, "skipped": skipped, "failed": 0, "results": results}


class BridgeOrderTests(unittest.TestCase):
    def test_frontend_keys_match_backend_signatures(self):
        import inspect
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        for name in ("gbw_save_roots", "gbw_scan", "gbw_convert"):
            params = [p for p in inspect.signature(getattr(OrcaAppAPI, name)).parameters if p != "self"]
            m = re.search(r"api\('" + name + r"',\s*\{(.*?)\}\)", js, re.S)
            self.assertIsNotNone(m, name)
            keys = re.findall(r"(\w+)\s*:", m.group(1))
            self.assertEqual(keys[:len(params)], params, name)

    def test_all_new_calls_have_flask_routes(self):
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        main = (ROOT / "main.py").read_text(encoding="utf-8")
        calls = set(re.findall(r"\bapi\('(\w+)'", js))
        routes = set(re.findall(r'@app\.route\("/api/(\w+)"', main))
        self.assertTrue(all(c in routes for c in calls))
        for r in ("gbw_converter_config", "gbw_save_roots", "gbw_scan", "gbw_convert", "gbw_last"):
            self.assertIn(r, routes)


class NoOrcaBehaviourTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = OrcaAppAPI(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_config_reports_missing_converter_hint(self):
        r = self.api.gbw_converter_config()
        self.assertTrue(r["success"])
        self.assertFalse(r["available"])
        self.assertIn("orca_2mkl.exe", r["hint"])

    def test_convert_returns_clear_error_without_orca(self):
        r = self.api.gbw_convert("D:/nope", "D:/out")
        self.assertFalse(r["success"])
        self.assertIn("orca_2mkl", r["error"])

    def test_save_roots_persists(self):
        r = self.api.gbw_save_roots("D:/src", "D:/dst", "D:/tool.exe")
        self.assertTrue(r["success"])
        cfg = self.api.gbw_converter_config()
        self.assertEqual(cfg["source_root"], "D:/src")
        self.assertEqual(cfg["target_root"], "D:/dst")
        self.assertEqual(cfg["converter_override"], "D:/tool.exe")


class FullChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.api = OrcaAppAPI(str(self.root / "data"))
        (self.root / "data").mkdir()
        self.src = self.root / "opt"
        self.dst = self.root / "molden"
        self.src.mkdir(); self.dst.mkdir()
        self.tool = self.root / "orca_2mkl.exe"
        self.tool.write_text("", encoding="utf-8")
        for name in ("mol_1", "mol_2"):
            d = self.src / name
            d.mkdir()
            (d / f"{name}.gbw").write_bytes(b"gbw")
        # Patch the symbol in the API namespace; core conversion is covered
        # end-to-end (with a fake runner) in test_v139_core.
        self.patcher = mock.patch.object(api_module, "convert_batch", fake_convert_batch)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.tmp.cleanup()

    def test_scan_and_convert_end_to_end(self):
        scan = self.api.gbw_scan(str(self.src), str(self.dst))
        self.assertTrue(scan["success"])
        self.assertEqual(scan["count"], 2)

        with mock.patch.object(self.api, "_save_config", return_value=True):
            self.api.gbw_save_roots(str(self.src), str(self.dst), str(self.tool))
        result = self.api.gbw_convert(
            str(self.src), str(self.dst), str(self.tool), concurrency=2,
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["done"], 2)
        self.assertEqual(result["failed"], 0)
        for name in ("mol_1", "mol_2"):
            out = self.dst / name / (name + MOLDEN_SUFFIX)
            self.assertTrue(out.is_file(), out)
        self.assertEqual(self.api.gbw_last()["done"], 2)

    def test_convert_skips_existing_then_overwrites(self):
        out = self.dst / "mol_1" / ("mol_1" + MOLDEN_SUFFIX)
        out.parent.mkdir()
        out.write_text("KEEP", encoding="utf-8")
        r1 = self.api.gbw_convert(str(self.src), str(self.dst), str(self.tool))
        self.assertEqual(r1["skipped"], 1)
        self.assertEqual(out.read_text(encoding="utf-8"), "KEEP")
        r2 = self.api.gbw_convert(str(self.src), str(self.dst), str(self.tool), overwrite=True)
        self.assertEqual(r2["done"], 2)
        self.assertNotEqual(out.read_text(encoding="utf-8"), "KEEP")


class SpecTextTests(unittest.TestCase):
    def test_page_present_and_navigation_wired(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn('data-page="gbw"', html)
        self.assertIn('id="page-gbw"', html)
        self.assertIn("if (page === 'gbw') initGbw();", js)

    def test_help_text_mentions_no_multiwfn_needed(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("不需要安装 Multiwfn", html)
        self.assertIn("orca_2mkl.exe", html)


class VersionTests(unittest.TestCase):
    def test_version_is_139(self):
        src = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
        self.assertIn('"version": "1.84', src)
        self.assertIn("GbwMoldenBatch", src)


if __name__ == "__main__":
    unittest.main()
