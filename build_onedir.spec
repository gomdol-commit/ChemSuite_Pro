# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir config for ORCA Runner Pro.

Changed from onefile in v1.2: onefile extracts to a temp folder on every
launch (slow). onedir starts immediately; the deliverable is the folder
dist/ORCA_Runner_Pro/ containing ORCA_Runner_Pro.exe.
"""

a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=[],
    datas=[('web', 'web'), ('resources', 'resources')],
    hiddenimports=[
        'webview', 'webview.platforms.edgechromium', 'webview.platforms.winforms',
        'webview.util', 'pythonnet', 'clr_loader',
        'flask', 'werkzeug', 'jinja2', 'itsdangerous', 'click', 'blinker', 'markupsafe',
    ],
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=['matplotlib', 'scipy', 'pandas', 'IPython'],
    noarchive=False, optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='ORCA_Runner_Pro',
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    upx_exclude=[], runtime_tmpdir=None, console=False,
    disable_windowed_traceback=False, argv_emulation=False, target_arch=None,
    codesign_identity=None, entitlements_file=None,
    icon='resources/app-icon.ico',
)
coll = COLLECT(
    exe, a.binaries, a.datas,
    strip=False, upx=False, upx_exclude=[],
    name='ORCA_Runner_Pro',
)
