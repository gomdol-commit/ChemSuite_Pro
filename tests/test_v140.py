"""v1.40: automatic Molden output root derivation and directory creation.

All facts are verified against the source, not against a running ORCA: the
derivation and state machine are pure filesystem/API logic.
"""

from __future__ import annotations

import inspect
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest import TestCase, mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI
from core.batch import MOLDEN_DIR_NAME, derive_molden_root, ensure_molden_root


class DerivationTests(TestCase):
    def test_sibling_directory_name(self):
        self.assertEqual(
            derive_molden_root(r"D:\ORCA_Work\优化基态"),
            r"D:\ORCA_Work\Multiwfn转换",
        )
        self.assertEqual(MOLDEN_DIR_NAME, "Multiwfn转换")

    def test_empty_source_returns_empty(self):
        self.assertEqual(derive_molden_root(""), "")
        self.assertEqual(derive_molden_root("   "), "")

    def test_trailing_separator_is_normalized(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "优化基态"
            self.assertEqual(
                derive_molden_root(str(src) + os.sep),
                str(src.parent / MOLDEN_DIR_NAME),
            )

    def test_ensure_creates_then_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / MOLDEN_DIR_NAME
            created, error = ensure_molden_root(target)
            self.assertTrue(created)
            self.assertEqual(error, "")
            self.assertTrue(target.is_dir())
            created, error = ensure_molden_root(target)
            self.assertFalse(created)
            self.assertEqual(error, "")

    def test_ensure_reports_failure_without_raising(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "blocked"
            with mock.patch.object(Path, "mkdir", side_effect=PermissionError("denied")):
                created, error = ensure_molden_root(target)
            self.assertFalse(created)
            self.assertIn("denied", error)


class ApiStateMachineTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        data = self.root / "data"
        data.mkdir()
        self.api = OrcaAppAPI(str(data))
        self.source_a = self.root / "优化基态"
        self.source_b = self.root / "别的基态"
        self.source_a.mkdir()
        self.source_b.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_first_derivation_creates_directory(self):
        r = self.api.gbw_sync_target(str(self.source_a), "")
        self.assertTrue(r["success"])
        self.assertTrue(r["changed"])
        self.assertTrue(r["created"])
        self.assertEqual(r["target_root"], str(self.root / MOLDEN_DIR_NAME))
        self.assertTrue(Path(r["target_root"]).is_dir())

    def test_second_call_without_save_keeps_target(self):
        first = self.api.gbw_sync_target(str(self.source_a), "")
        second = self.api.gbw_sync_target(str(self.source_a), first["target_root"])
        self.assertFalse(second["changed"])
        self.assertEqual(second["target_root"], first["target_root"])

    def test_changed_source_rederives(self):
        first = self.api.gbw_sync_target(str(self.source_a), "")
        second = self.api.gbw_sync_target(str(self.source_b), first["target_root"])
        self.assertTrue(second["changed"])
        self.assertEqual(second["target_root"], str(self.root / MOLDEN_DIR_NAME))

    def test_saved_custom_target_survives(self):
        custom = str(self.source_a / "custom_output")
        self.api.cfg["gbw_source_root"] = str(self.source_a)
        self.api.cfg["gbw_target_root"] = custom
        r = self.api.gbw_sync_target(str(self.source_a), "")
        self.assertFalse(r["changed"])
        self.assertEqual(r["target_root"], custom)

    def test_switch_back_restores_saved_target(self):
        custom = str(self.source_a / "saved_molden")
        self.api.cfg["gbw_source_root"] = str(self.source_a)
        self.api.cfg["gbw_target_root"] = custom
        self.api.gbw_sync_target(str(self.source_b), "")
        r = self.api.gbw_sync_target(str(self.source_a), "")
        self.assertEqual(r["target_root"], custom)

    def test_empty_source_does_not_create_anything(self):
        r = self.api.gbw_sync_target("", "")
        self.assertTrue(r["success"])
        self.assertFalse(r["changed"])
        self.assertFalse(r["created"])
        self.assertEqual(r["target_root"], "")

    def test_creation_failure_warns_but_fills_path(self):
        with mock.patch("backend.api.ensure_molden_root",
                        return_value=(False, "permission denied")):
            r = self.api.gbw_sync_target(str(self.source_a), "")
        self.assertTrue(r["success"])
        self.assertTrue(r["changed"])
        self.assertEqual(r["target_root"], str(self.root / MOLDEN_DIR_NAME))
        self.assertIn("警告", r["warning"])
        self.assertIn("permission denied", r["warning"])

    def test_sync_does_not_persist_config(self):
        self.api.gbw_sync_target(str(self.source_a), "")
        self.assertEqual(self.api.cfg.get("gbw_source_root", ""), "")
        self.assertEqual(self.api.cfg.get("gbw_target_root", ""), "")


class ContractTests(TestCase):
    def test_api_key_order_matches_backend_signature(self):
        sig = inspect.signature(OrcaAppAPI.gbw_sync_target)
        params = [p for p in sig.parameters if p != "self"]
        self.assertEqual(params, ["source_root", "target_root"])
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        m = re.search(r"api\('gbw_sync_target',\s*\{(.*?)\}\)", js, re.S)
        self.assertIsNotNone(m)
        keys = re.findall(r"(\w+)\s*:", m.group(1))
        self.assertEqual(keys, params)

    def test_flask_route_exists(self):
        main = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('@app.route("/api/gbw_sync_target"', main)

    def test_target_field_is_readonly_without_browse_button(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        field = re.search(r'<input[^>]*id="gbwTargetRoot"[^>]*>', html).group(0)
        self.assertIn("readonly", field)
        self.assertNotIn("btnGbwPickTarget", html)
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("btnGbwPickTarget", js)

    def test_source_field_triggers_sync_on_change(self):
        js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("addEventListener('change', syncGbwTarget)", js)
        self.assertIn("await syncGbwTarget();", js)  # before saving paths

    def test_help_text_describes_auto_derivation(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("自动在其同级生成", html)

    def test_version_is_140(self):
        src = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
        self.assertIn('"version": "1.84', src)
        self.assertIn("AutoMoldenRoot", src)
