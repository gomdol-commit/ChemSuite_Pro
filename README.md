# ChemSuite Pro

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-lightgrey)
![Python](https://img.shields.io/badge/python-3.12-blue)

ORCA quantum-chemistry desktop workbench for Windows — batch `.inp` generation, one-click pipelines, result summary, spectrum calculation and plotting.

ChemSuite Pro drives an external ORCA installation through a six-stage batch workflow (ground-state optimisation → S1 opt → SOC → T1 opt → force → frequency), with a dedicated page for every single stage plus Multiwfn / VMD / ESP / adsorption-energy tooling. It also batches nine kinds of spectrum inputs (UVVIS, ECD, NMR, FLUOR, XPS, XAS, IR, RAMAN, VCD), parses ORCA `.out` files with a layer ported from OrcaView, and plots the spectra as SVG.

![ChemSuite Pro overview](docs/screenshots/overview.png)

## Features

- **Six-stage pipeline** — `优化基态 → S1优化 → SOC计算 → T1优化 → 力计算 → 振动`: per-stage parameters and method lines are editable, stages are resumable, failures are isolated, and progress is shown live in the UI.
- **Single-stage pages** — molecule generation (RDKit), S1 optimisation, SOC, T1 optimisation, force, frequency, Multiwfn conversion, VMD visualisation, electrostatic-potential analysis, adsorption-energy calculation. Each page can generate its `.inp` batch and run it on its own.
- **Spectra input generator (nine spectra)** — single-point class: `UVVIS / ECD / NMR / FLUOR / XPS / XAS`; frequency class: `IR / RAMAN / VCD`. Version-agnostic: `auto` (default), `5.0.3`, `6.1`, `7.0` — on 7.0 Raman switches to `! Raman` and drops `%elprop`. Six cross-version functional/basis presets per spectrum (B3LYP, CAM-B3LYP, PBE0, wB97X-D4, BP86 …), method line still editable.
- **Batch plotting** — for each spectrum, scan a finished `.out` tree and write per-molecule `PNG / SVG / CSV (peaks) / JSON (full parse)` into a save root.
- **Result summary & spectra viewer** — batch results table, one-click features CSV (25 columns: charge stats, HOMO/LUMO, bond orders, peak counts …), nine spectrum tabs always visible, SVG plots with adjustable FWHM + Lorentzian/Gaussian broadening, hover read-out, overlay comparison, PNG/SVG export.
- **ORCA `.out` parsing layer** — ported from OrcaView (MIT): energies, geometry, orbitals, charges, bond orders, UVVIS/ECD tables, phosphorescence and SOC data.
- **Local data home** — config, logs and state live in `%APPDATA%\ChemSuite_Pro`; failed output folders go to the Windows Recycle Bin. No network calls.
- **External ORCA** — ORCA itself is not bundled; point the app at your own ORCA (5.x / 6.x / 7.x) in **设置与说明**.

> The desktop UI is in Chinese; code, docs and screenshot filenames are in English (same convention as CellCutter).

## Screenshots

| Overview | Spectra calculation (nine spectra) |
|---|---|
| ![overview](docs/screenshots/overview.png) | ![speccalc](docs/screenshots/speccalc.png) |

| Result summary & spectra viewer | Settings |
|---|---|
| ![results](docs/screenshots/results.png) | ![settings](docs/screenshots/settings.png) |

## Repository layout

```
main.py                Desktop entry (pywebview window; Flask fallback on :5000)
backend/api.py         Every API method the front-end calls
core/                  Calculation kernel: runners, preflight, notifications, runtime data
  batch/               Batch kernel + generators (S1 / SOC / T1 / force / freq / spectra …)
  orca_parse/          ORCA .out parsing layer (ported from OrcaView, MIT)
web/                   Front-end (index.html, js/, css/, resources/)
Sample/                Three real ORCA .out files + parsed JSON (spectra viewer fixtures)
tests/                 ~850 unit tests (no ORCA required)
docs/                  User manual + screenshots
build.spec             PyInstaller one-file build config
build_onedir.spec      PyInstaller one-dir build config (alternative)
requirements.txt       Python dependencies
ChemSuite_Pro.exe      Prebuilt Windows executable (Git LFS, ~102 MB)
```

## Quick start

**Prebuilt EXE (no Python needed)** — `ChemSuite_Pro.exe` in the repo root (Git LFS, ~102 MB):

- Release: [Download v1.84](https://github.com/HuiyongWang789/ChemSuite_Pro/releases/tag/v1.84) (attached `ChemSuite_Pro.exe`).
- Web: open `ChemSuite_Pro.exe` in the GitHub file list → Download.
- CLI: `git lfs install` then `git clone`; the exe is checked out automatically.

SHA256: `dd8a37830ec8030accfdc4d8d9ce1584b21a97e33d25824879f3ac0715c35c7b`

Then in **设置与说明** set the ORCA program path (`orca.exe`) and click **重新识别**.

**From source** (Windows 10/11 x64, Python 3.12):

```bat
pip install -r requirements.txt
python main.py
```

With pywebview installed this opens a 1400×900 desktop window (Edge WebView2). Without pywebview it falls back to a browser at `http://127.0.0.1:5000`.

**Rebuild the exe**:

```bat
pip install pyinstaller
pyinstaller build.spec --noconfirm
```

The build picks up `Multiwfn_3.8_dev_bin_Win64\` and `VMD\` from the parent directory if present; it still builds without them (the bundled tools are then just absent).

**Tests**:

```bat
python -m unittest discover -s tests
```

~850 unit tests, no ORCA installation needed.

## Data convention

```
<optimised ground-state root>\
  <molecule>\
    <molecule>.xyz        optimised geometry (input for stage / spectrum generators)
    <molecule>.inp        generated ORCA input
    <molecule>.out        ORCA output (parsed by results / spectra pages)

<spectra target root>\
  <molecule>\
    <molecule>.inp        generated spectra input (UVVIS / ECD / NMR / … / VCD)

<batch-plot save root>\
  <molecule>\
    *.png  *.svg  峰数据.csv  完整解析.json
```

User settings and logs live in `%APPDATA%\ChemSuite_Pro`.

## Documentation

- **[docs/MANUAL.md](docs/MANUAL.md)** — user manual: pages, the six-stage pipeline, the nine spectra and their ORCA keywords, batch plotting, spectra viewer, tests and build.

## Contributors

- **HuiyongWang789** — author & maintainer

See [CONTRIBUTORS.md](CONTRIBUTORS.md) for details.

## Third-party

- **OrcaView** (MIT) — `core/orca_parse/` is derived from [OrcaView](https://github.com/supereigen/OrcaView). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- **RDKit** — molecule generation (BSD-3-Clause).
- **pywebview**, **Flask**, **NumPy**, **Pillow**, **openpyxl** — runtime dependencies, each under its own license.
- **ORCA** — not part of this project; obtain it separately and follow its license.

## License

MIT — see [LICENSE](LICENSE).
