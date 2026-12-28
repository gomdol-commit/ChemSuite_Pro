# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onefile config for ORCA Runner Pro.

This is the default build so the root-level exe stays a single portable file.
A onedir alternative is kept in build_onedir.spec (faster startup, folder
delivery) for users who prefer it.
"""

import os

# RDKit ships native DLLs in a sibling folder (rdkit.libs on recent wheels,
# rdkit_pypi.libs on older ones). PyInstaller does not always auto-collect
# them, so include whichever exists when rdkit is installed on the build host.
rdkit_binaries = []
rdkit_hidden = []
try:
    import glob
    import rdkit as _rdkit
    _rdkit_root = os.path.dirname(_rdkit.__file__)
    for _folder in ('rdkit.libs', 'rdkit_pypi.libs'):
        _libs = os.path.normpath(os.path.join(_rdkit_root, '..', _folder))
        if os.path.isdir(_libs):
            for _dll in glob.glob(os.path.join(_libs, '*.dll')):
                rdkit_binaries.append((_dll, '.'))
            break
    rdkit_hidden = ['rdkit', 'rdkit.Chem', 'rdkit.Chem.AllChem',
                    'rdkit.Chem.rdDetermineBonds', 'rdkit.Chem.rdMolDescriptors',
                    'rdkit.Chem.rdDistGeom', 'rdkit.Chem.ForceField',
                    'numpy', 'PIL']
except ImportError:
    pass

# v1.41: bundle Multiwfn's two required files (verified: exe + DLL alone
# export .fch correctly; settings.ini is included for stable defaults).
# Multiwfn's license explicitly allows free distribution and embedding.
multiwfn_datas = []
# PyInstaller executes spec files without __file__; builds run from project root.
_multiwfn_dir = os.path.normpath(
    os.path.join(os.getcwd(), '..', 'Multiwfn_3.8_dev_bin_Win64')
)
for _name in ('Multiwfn.exe', 'libiomp5md.dll', 'settings.ini'):
    _path = os.path.join(_multiwfn_dir, _name)
    if os.path.isfile(_path):
        multiwfn_datas.append((_path, 'multiwfn'))

# v1.45: bundle VMD 1.9.3's runtime into vmd/. Only the files VMD needs to
# initialise and load cube files are included; the user's test artefacts
# (density1.cub, orb*.cub, *.pdb, vmdscene.dat, ...) are deliberately excluded.
# Verified: these files run VMD correctly from an English _MEI path, whereas
# leaving VMD under the Chinese install path breaks vmdinit.tcl loading.
vmd_datas = []
# v1.51: the user moved VMD to the Desktop; accept both locations so the
# bundle keeps working regardless of where the runtime folder now lives.
_vmd_candidates = [
    os.path.join(os.environ.get('USERPROFILE', ''), 'Desktop', 'VMD'),
    os.path.normpath(os.path.join(os.getcwd(), '..', 'VMD')),
]
_vmd_dir = next((p for p in _vmd_candidates if p and os.path.isdir(p)), '')
if _vmd_dir:
    # Whole runtime directories (plugins contain the molfile/cube loader).
    for _folder in ('scripts', 'plugins', 'proteins', 'shaders'):
        _path = os.path.join(_vmd_dir, _folder)
        if os.path.isdir(_path):
            vmd_datas.append((_path, 'vmd/' + _folder))
    # Explicit top-level files: executable, Tcl/Tk runtime, config and helpers.
    for _name in (
        'vmd.exe', 'vmd.rc', 'tcl85.dll', 'tk85.dll',
        'tcldde13.dll', 'tclpip85.dll', 'tclreg12.dll', 'cudart32_40_17.dll',
        'color', 'material', 'rotate', 'showcub.vmd',
        'stride_WIN32.exe', 'surf_WIN32.exe', 'tachyon_WIN32.exe',
    ):
        _path = os.path.join(_vmd_dir, _name)
        if os.path.isfile(_path):
            vmd_datas.append((_path, 'vmd'))

a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=rdkit_binaries,
    datas=[('web', 'web'), ('resources', 'resources')] + multiwfn_datas + vmd_datas,
    hiddenimports=[
        'webview', 'webview.platforms.edgechromium', 'webview.platforms.winforms',
        'webview.util', 'pythonnet', 'clr_loader',
        'flask', 'werkzeug', 'jinja2', 'itsdangerous', 'click', 'blinker', 'markupsafe',
        # v1.58: adsorption summary uses openpyxl lazily; bundle it explicitly
        # because static analysis cannot see the function-local import.
        'openpyxl', 'openpyxl.styles', 'openpyxl.utils', 'openpyxl.cell',
        'openpyxl.workbook', 'openpyxl.worksheet', 'et_xmlfile',
        # v1.60: electrostatic-potential workflow module.
        'core.batch.esp_analysis',
        # v1.66: tkinter modal password dialog for exit guard.
        'tkinter', 'tkinter.simpledialog',
        # v1.78: ORCA deep parsing layer (function-local imports; static analysis
        # cannot see them). numpy is already in rdkit_hidden above.
        'core.orca_parse', 'core.orca_parse.adapter',
        'core.orca_parse.spectrum', 'core.orca_parse.vibration',
        'core.orca_parse.parsing', 'core.orca_parse.parsing.orca_out',
        'core.orca_parse.parsing.orca_extras', 'core.orca_parse.parsing.orca_states',
        'core.orca_parse.parsing.formats', 'core.orca_parse.parsing.thermochemistry',
        'core.orca_parse.parsing.versions',
        'core.orca_parse.core', 'core.orca_parse.core.cancellation',
        'core.orca_parse.core.elements', 'core.orca_parse.core.textio',
        'core.orca_parse.core.optimization', 'core.orca_parse.core.i18n',
    ] + rdkit_hidden,
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=['matplotlib', 'scipy', 'pandas', 'IPython'],
    noarchive=False, optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name='ChemSuite_Pro',
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    upx_exclude=[], runtime_tmpdir=None, console=False,
    disable_windowed_traceback=False, argv_emulation=False, target_arch=None,
    codesign_identity=None, entitlements_file=None,
    icon='resources/app-icon.ico',
)
