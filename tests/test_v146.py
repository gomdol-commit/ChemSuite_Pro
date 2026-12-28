"""v1.46 regression: ChemSuite Pro rename, APPDATA rename migration and homepage refresh."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.runtime_data import (
    MARKER_NAME, NEW_HOME_NAME, NEW_MARKER_NAME, OLD_HOME_NAME,
    default_data_home, legacy_appdata_home, migrate_legacy_data,
)

MAIN = (ROOT / "main.py").read_text(encoding="utf-8")
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "web" / "css" / "styles.css").read_text(encoding="utf-8")
SPEC = (ROOT / "build.spec").read_text(encoding="utf-8")


class RenameTests(unittest.TestCase):
    def test_window_title_is_chemsuite(self):
        self.assertIn('title="ChemSuite Pro"', MAIN)
        self.assertIn('enable_dark_titlebar("ChemSuite Pro")', MAIN)
        self.assertNotIn('title="ORCA 一键运行器 Pro"', MAIN)

    def test_browser_mode_uses_new_name(self):
        self.assertIn('ChemSuite Pro (浏览器回退模式)', MAIN)

    def test_app_user_model_id_updated(self):
        self.assertIn('chemsuite.pro.1.0.0', MAIN)
        self.assertNotIn('orca.runner.pro.1.0.0', MAIN)

    def test_html_title_and_hero_title(self):
        self.assertIn("<title>ChemSuite Pro</title>", HTML)
        self.assertIn('<h1 class="hero-title">ChemSuite Pro</h1>', HTML)
        self.assertNotIn("ORCA 一键运行器", HTML)

    def test_exe_name_in_build_spec(self):
        self.assertIn("name='ChemSuite_Pro'", SPEC)
        self.assertNotIn("name='ORCA_Runner_Pro'", SPEC)

    def test_helper_page_shows_new_data_home(self):
        self.assertIn(r"%APPDATA%\ChemSuite_Pro", HTML)
        self.assertNotIn(r"%APPDATA%\ORCA_Runner_Pro", HTML)

    def test_version_bumped(self):
        from backend.api import OrcaAppAPI
        with tempfile.TemporaryDirectory() as td:
            api = OrcaAppAPI(td)
            self.assertTrue(api.get_app_info()["version"].startswith("1.84"))


class RuntimeDataHomeTests(unittest.TestCase):
    def test_new_home_uses_appdata(self):
        with mock.patch.dict(
            os.environ, {"APPDATA": os.path.join("C:", "Users", "u", "AppData", "Roaming")}
        ):
            self.assertEqual(
                default_data_home(),
                os.path.join("C:", "Users", "u", "AppData", "Roaming", "ChemSuite_Pro"),
            )

    def test_legacy_home_points_to_old_name(self):
        with mock.patch.dict(
            os.environ, {"APPDATA": os.path.join("C:", "Users", "u", "AppData", "Roaming")}
        ):
            self.assertEqual(
                legacy_appdata_home(),
                os.path.join("C:", "Users", "u", "AppData", "Roaming", "ORCA_Runner_Pro"),
            )

    def test_markers_are_distinct(self):
        self.assertNotEqual(MARKER_NAME, NEW_MARKER_NAME)
        self.assertEqual(NEW_HOME_NAME, "ChemSuite_Pro")
        self.assertEqual(OLD_HOME_NAME, "ORCA_Runner_Pro")

    def test_main_runs_both_migrations(self):
        self.assertIn("migrate_legacy_data(APP_HOME, DATA_HOME)", MAIN)
        self.assertIn(
            "migrate_legacy_data(legacy_appdata_home(), DATA_HOME, marker_name=NEW_MARKER_NAME)",
            MAIN,
        )


class RenameMigrationTests(unittest.TestCase):
    """The real copy-verify-recycle path, exercised on a temp APPDATA tree."""

    def _tree(self, root: Path):
        old = root / OLD_HOME_NAME
        new = root / NEW_HOME_NAME
        old.mkdir()
        config = {"gbw_source_root": "D:\\test", "conv_stages": ["base", "s1"]}
        (old / "config.json").write_text(json.dumps(config), encoding="utf-8")
        (old / "logs").mkdir()
        (old / "logs" / "run.log").write_text("hello\n", encoding="utf-8")
        (old / MARKER_NAME).write_text("v1.37", encoding="utf-8")
        return old, new, config

    def test_config_and_logs_move_to_new_home(self):
        with tempfile.TemporaryDirectory() as td:
            old, new, config = self._tree(Path(td))
            with mock.patch(
                "core.batch.cleanup_runner.move_to_recycle_bin", return_value=(True, "")
            ) as recycle:
                report = migrate_legacy_data(old, new, marker_name=NEW_MARKER_NAME)
            self.assertIn("config.json", report["copied"])
            self.assertIn("logs", report["copied"])
            self.assertEqual(json.loads((new / "config.json").read_text(encoding="utf-8")), config)
            self.assertEqual((new / "logs" / "run.log").read_text(encoding="utf-8"), "hello\n")
            self.assertTrue((new / NEW_MARKER_NAME).exists())
            self.assertEqual(recycle.call_count, 2)

    def test_migration_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            old, new, _ = self._tree(Path(td))
            new.mkdir(exist_ok=True)
            (new / NEW_MARKER_NAME).write_text("done", encoding="utf-8")
            report = migrate_legacy_data(old, new, marker_name=NEW_MARKER_NAME)
            self.assertIn("already migrated", report["skipped"])
            self.assertEqual(report["copied"], [])

    def test_legacy_v137_marker_does_not_block_rename_migration(self):
        """Old home has .migrated_v137; that must not skip the v1.46 move."""
        with tempfile.TemporaryDirectory() as td:
            old, new, _ = self._tree(Path(td))
            self.assertTrue((old / MARKER_NAME).exists())
            report = migrate_legacy_data(old, new, marker_name=NEW_MARKER_NAME)
            self.assertIn("config.json", report["copied"])

    def test_rename_migration_does_not_overwrite_newer_config(self):
        with tempfile.TemporaryDirectory() as td:
            old, new, _ = self._tree(Path(td))
            new.mkdir()
            (new / "config.json").write_text('{"gbw_source_root": "NEW"}', encoding="utf-8")
            with mock.patch(
                "core.batch.cleanup_runner.move_to_recycle_bin", return_value=(True, "")
            ) as recycle:
                report = migrate_legacy_data(old, new, marker_name=NEW_MARKER_NAME)
            self.assertEqual(
                json.loads((new / "config.json").read_text(encoding="utf-8"))["gbw_source_root"],
                "NEW",
            )
            recycle.assert_not_called()
            self.assertTrue(report["errors"])


class HomepageTests(unittest.TestCase):
    def test_hero_copies(self):
        self.assertIn("ORCA · Multiwfn · VMD — One Workflow", HTML)
        self.assertIn("从 ORCA 量子化学计算，到 Multiwfn 波函数分析，再到 VMD 三维可视化", HTML)

    def test_three_capability_chips(self):
        self.assertIn("hero-chips", HTML)
        for chip in ("ORCA 计算", "Multiwfn 分析", "VMD 可视化"):
            self.assertIn('class="hero-chip">' + chip + "</span>", HTML)
        self.assertIn(".hero-chip", CSS)

    def test_five_workflow_steps(self):
        for name in ("配置 ORCA", "一键流水", "Multiwfn 分析", "VMD 可视化", "结果汇总"):
            self.assertIn("<div class=\"step-name\">" + name + "</div>", HTML)

    def test_step_pages_are_right(self):
        self.assertIn('<div class="step-card" data-page="gbw">', HTML)
        self.assertIn('<div class="step-card" data-page="vmd">', HTML)
        self.assertIn('<div class="step-card" data-page="results">', HTML)

    def test_old_step_removed(self):
        self.assertNotIn('<div class="step-name">设置基态目录</div>', HTML)

    def test_new_banner_referenced(self):
        self.assertIn('src="resources/hero-banner.png"', HTML)
        banner = ROOT / "web" / "resources" / "hero-banner.png"
        self.assertTrue(banner.is_file())
        self.assertGreater(banner.stat().st_size, 100_000)


if __name__ == "__main__":
    unittest.main()
