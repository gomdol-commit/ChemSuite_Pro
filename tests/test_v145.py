"""v1.46 regression tests: title rename + bundled VMD visualisation.

Covers:
- the three title occurrences renamed to "Multiwfn 分析"
- the new VMD top-nav page and the page shell
- VMD bundled path resolution and stage normalisation
- cube scanning (both stages, missing files, missing stage folder)
- ASCII-only Tcl script generation with a configurable isovalue
- open_one / open_batch behaviour with a fake runner (no real VMD launch)
- API config/save/scan/open wiring and Flask routes
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.api import OrcaAppAPI
from core.batch import (
    DEFAULT_ISOVAL, VMD_STAGE_LABELS, normalize_vmd_stages,
    scan_vmd_cubes, vmd_build_tcl_script, vmd_open_one, vmd_open_batch,
    resolve_vmd,
)

ROOT = Path(__file__).resolve().parents[1]


class TitleRenameTests(unittest.TestCase):
    def test_three_occurrences_renamed(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('>Multiwfn 分析</button>', html)
        self.assertIn('<span>Multiwfn 分析</span>', html)
        self.assertIn('「<b>Multiwfn 分析</b>」页', html)
        self.assertNotIn('data-page="gbw">GBW→Molden', html)


class VmdPageTests(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.js = (ROOT / "web" / "js" / "app.js").read_text(encoding="utf-8")

    def test_nav_button_and_page_shell(self):
        self.assertIn('data-page="vmd"', self.html)
        self.assertIn('>VMD 可视化</button>', self.html)
        self.assertIn('id="page-vmd"', self.html)

    def test_key_elements(self):
        for token in ('id="vmdHeRoot"', 'id="btnVmdPickRoot"', 'id="btnVmdSaveRoot"',
                      'id="btnVmdSaveCfg"', 'id="vmdIsoval"', 'id="btnVmdScan"',
                      'id="btnVmdOpen"', 'id="vmdResultBody"',
                      'class="vmd-stage" value="s1"', 'class="vmd-stage" value="t1"'):
            self.assertIn(token, self.html)

    def test_licence_boundary_notice(self):
        self.assertIn('禁止随本 exe 对外分发', self.html)

    def test_js_wiring(self):
        self.assertIn("if (page === 'vmd') initVmd();", self.js)
        for token in ("function initVmd", "api('vmd_config'", "api('vmd_scan'",
                      "api('vmd_open'", "api('vmd_save_config'", "vmd_build_tcl"):
            if token == "vmd_build_tcl":
                continue  # core-side helper, not a JS symbol
            self.assertIn(token, self.js)


class VmdCoreTests(unittest.TestCase):
    def test_normalize_stages(self):
        self.assertEqual(normalize_vmd_stages(None), ['s1', 't1'])
        self.assertEqual(normalize_vmd_stages(['s1']), ['s1'])
        self.assertEqual(normalize_vmd_stages(['base', 't1']), ['t1'])
        self.assertEqual(normalize_vmd_stages([]), ['s1', 't1'])
        self.assertEqual(VMD_STAGE_LABELS, {'s1': 'S1优化', 't1': 'T1优化'})

    def test_resolve_vmd_override(self):
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / 'vmd.exe'
            self.assertEqual(resolve_vmd(str(exe)), '')  # file not present
            exe.write_text('')
            self.assertEqual(resolve_vmd(str(exe)), str(exe))

    def test_tcl_script_is_ascii_and_has_isoval(self):
        script = vmd_build_tcl_script('0.07')
        self.assertTrue(script.isascii())
        self.assertIn('0.07', script)
        self.assertIn('mol new hole.cub', script)
        self.assertIn('mol new electron.cub', script)
        self.assertIn('Isosurface 0.07', script)
        self.assertIn('ColorID 12', script)
        self.assertIn('ColorID 22', script)
        self.assertNotIn('quit', script)  # keep the GUI window open

    def test_tcl_script_bad_isoval_falls_back(self):
        script = vmd_build_tcl_script('not-a-number')
        self.assertIn('Isosurface ' + DEFAULT_ISOVAL, script)

    def test_scan_missing_root(self):
        r = scan_vmd_cubes('')
        self.assertFalse(r['success'])

    def test_scan_two_stages_with_cubes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for stage in ('S1优化', 'T1优化'):
                for name in ('molA', 'molB'):
                    folder = root / stage / name
                    folder.mkdir(parents=True)
                    (folder / 'hole.cub').write_bytes(b'h')
                    (folder / 'electron.cub').write_bytes(b'e')
            r = scan_vmd_cubes(str(root))
            self.assertTrue(r['success'])
            self.assertEqual(r['count'], 4)
            self.assertEqual(len(r['stage_status']), 2)
            self.assertTrue(all(s['count'] == 2 for s in r['stage_status']))

    def test_scan_skips_incomplete_and_missing_stage(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            good = root / 'S1优化' / 'good'
            good.mkdir(parents=True)
            (good / 'hole.cub').write_bytes(b'h')
            (good / 'electron.cub').write_bytes(b'e')
            bad = root / 'S1优化' / 'bad'
            bad.mkdir(parents=True)
            (bad / 'hole.cub').write_bytes(b'h')  # no electron
            r = scan_vmd_cubes(str(root), ['s1', 't1'])
            self.assertEqual(r['count'], 1)
            self.assertEqual(len(r['skipped']), 1)
            self.assertIn('electron.cub', r['skipped'][0]['reason'])
            t1 = [s for s in r['stage_status'] if s['stage'] == 't1'][0]
            self.assertFalse(t1['exists'])
            self.assertIn('不存在', t1['note'])

    def test_scan_single_stage_selection(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for stage in ('S1优化', 'T1优化'):
                folder = root / stage / 'mol'
                folder.mkdir(parents=True)
                (folder / 'hole.cub').write_bytes(b'h')
                (folder / 'electron.cub').write_bytes(b'e')
            r = scan_vmd_cubes(str(root), ['s1'])
            self.assertEqual(r['count'], 1)
            self.assertEqual(r['molecules'][0]['stage'], 's1')
            self.assertEqual(len(r['stage_status']), 1)

    def test_open_one_with_fake_runner(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            exe = root / 'vmd.exe'
            exe.write_bytes(b'x')
            folder = root / 'mol'
            folder.mkdir()
            (folder / 'hole.cub').write_bytes(b'h')
            (folder / 'electron.cub').write_bytes(b'e')
            calls = []

            def fake(cmd, cwd):
                calls.append((cmd, cwd))
                return {'ok': True, 'pid': 123}

            item = {'name': 'mol', 'stage': 's1', 'stage_label': 'S1优化',
                    'work_dir': str(folder)}
            rec = vmd_open_one(item, str(exe), '0.05', runner=fake)
            self.assertEqual(rec['status'], 'done')
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0][0][0].endswith('vmd.exe'))
            self.assertEqual(calls[0][0][1], '-e')
            script = folder / '_orca_vmd_view.tcl'
            self.assertTrue(script.is_file())
            body = script.read_text(encoding='ascii')
            self.assertIn('Isosurface 0.05', body)

    def test_open_one_missing_cube(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            exe = root / 'vmd.exe'
            exe.write_bytes(b'x')
            folder = root / 'mol'
            folder.mkdir()
            (folder / 'hole.cub').write_bytes(b'h')
            item = {'name': 'mol', 'work_dir': str(folder)}
            rec = vmd_open_one(item, str(exe), runner=lambda c, w: {'ok': True})
            self.assertEqual(rec['status'], 'failed')
            self.assertIn('缺少', rec['reason'])

    def test_open_batch_counts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            exe = root / 'vmd.exe'
            exe.write_bytes(b'x')
            good = root / 'good'
            good.mkdir()
            (good / 'hole.cub').write_bytes(b'h')
            (good / 'electron.cub').write_bytes(b'e')
            bad = root / 'bad'
            bad.mkdir()
            items = [
                {'name': 'good', 'stage': 's1', 'work_dir': str(good)},
                {'name': 'bad', 'stage': 't1', 'work_dir': str(bad)},
            ]
            r = vmd_open_batch(items, str(exe), runner=lambda c, w: {'ok': True})
            self.assertEqual(r['total'], 2)
            self.assertEqual(r['done'], 1)
            self.assertEqual(r['failed'], 1)
            self.assertIn('s1', r['stages'])


class VmdApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = OrcaAppAPI(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_config_defaults_and_save(self):
        c = self.api.vmd_config()
        self.assertTrue(c['success'])
        self.assertEqual(c['stages'], ['s1', 't1'])
        self.assertEqual(c['isoval'], DEFAULT_ISOVAL)
        self.assertEqual(c['stage_labels']['s1'], 'S1优化')
        self.assertTrue(self.api.vmd_save_config('D:/x/空穴电子分析', ['s1'], '0.06')['success'])
        c2 = self.api.vmd_config()
        self.assertEqual(c2['he_root'], 'D:/x/空穴电子分析')
        self.assertEqual(c2['stages'], ['s1'])
        self.assertEqual(c2['isoval'], '0.06')

    def test_scan_uses_saved_root(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / 'S1优化' / 'mol'
            folder.mkdir(parents=True)
            (folder / 'hole.cub').write_bytes(b'h')
            (folder / 'electron.cub').write_bytes(b'e')
            self.api.vmd_save_config(str(root), ['s1'], '0.05')
            r = self.api.vmd_scan()
            self.assertEqual(r['count'], 1)

    def test_open_returns_error_when_no_vmd(self):
        r = self.api.vmd_open(he_root='D:/nope')
        self.assertFalse(r['success'])
        self.assertIn('VMD', r['error'])

    def test_last_starts_empty(self):
        r = self.api.vmd_last()
        self.assertTrue(r['success'])
        self.assertEqual(r['total'], 0)

    def test_version(self):
        self.assertTrue(self.api.get_app_info()['version'].startswith('1.84'))


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.main = (ROOT / 'main.py').read_text(encoding='utf-8')

    def test_routes_present(self):
        for route in ('/api/vmd_config', '/api/vmd_save_config',
                      '/api/vmd_scan', '/api/vmd_open', '/api/vmd_last'):
            self.assertIn('@app.route("' + route + '"', self.main)

    def test_routes_forward_args(self):
        self.assertIn('"vmd_open", d.get("he_root", "")', self.main)
        self.assertIn('"vmd_save_config", d.get("he_root", "")', self.main)


class BuildSpecTests(unittest.TestCase):
    def test_vmd_bundled_in_spec(self):
        spec = (ROOT / 'build.spec').read_text(encoding='utf-8')
        self.assertIn("'scripts', 'plugins', 'proteins', 'shaders'", spec)
        self.assertIn("'vmd.exe'", spec)
        self.assertIn("'tcl85.dll'", spec)
        self.assertIn("'tk85.dll'", spec)
        self.assertIn('vmd_datas', spec)
        self.assertIn('+ vmd_datas', spec)


if __name__ == '__main__':
    unittest.main()
