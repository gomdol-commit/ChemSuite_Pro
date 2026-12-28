# ChemSuite Pro — User Manual

> Version: v1.84 (2026-12-22) · Platform: Windows 10/11 x64 · Desktop UI in Chinese, manual in English

## 1. What this is

ChemSuite Pro is a local desktop workbench for running ORCA quantum-chemistry jobs on many molecules at once. It generates `.inp` files for a folder tree of molecules, runs an externally installed ORCA, tracks the jobs, parses `.out` files (including nine spectrum types) and plots the results.

The app is a pywebview window (1400×900, Edge WebView2) hosting a local web UI. If pywebview is not installed it falls back to a browser at `http://127.0.0.1:5000`. No network access is required.

Home screen workflow strip: 配置 ORCA → 一键流水 → Multiwfn 分析 → VMD 可视化 → 静电势分析 → 吸附能计算 → 结果汇总 (plus 光谱计算).

## 2. Requirements

- Windows 10 / 11 64-bit
- Python 3.10+ (developed and tested on Python 3.12) — only when running from source
- ORCA installed separately (5.x / 6.x / 7.x); set its path in **设置与说明**
- Optional: Multiwfn 3.8 and VMD 1.9.3 (Multiwfn/FCH conversion, VMD visualisation); they are **not** shipped with the repo
- Python packages: see `requirements.txt` (pywebview, Flask, rdkit, numpy, Pillow, openpyxl)

## 3. Running

**Prebuilt exe**

```
ChemSuite_Pro.exe
```

The exe is stored in the repository root through Git LFS (~102 MB):

- GitHub web: open `ChemSuite_Pro.exe` → Download.
- CLI: `git lfs install` then `git clone`.

**From source**

```bat
pip install -r requirements.txt
python main.py
```

**Self-test**

```bat
ChemSuite_Pro.exe --selftest
```

It prints a JSON line (`ok`, `rdkit` version, a generated molecule) without opening the UI.

**Where data lives**

`%APPDATA%\ChemSuite_Pro` holds `config.json`, `logs\`, `pipeline_state.json` and other state. Older versions' files next to the exe are migrated once; failed files are moved to the Windows Recycle Bin (recoverable).

## 4. Settings (设置与说明)

- **ORCA program path** — type the full path to `orca.exe` (or browse) and click **重新识别**; the app detects the ORCA version (shown as “unknown / 6.1 / 7.0”) and fills the method/version fields accordingly.
- **Extra arguments** — optional extra command-line arguments appended to every ORCA call.
- **Concurrency slots** — how many ORCA jobs may run at the same time (default 1).
- **Notifications / test notification** — optional Windows notifications when a run finishes.
- **Open data folder** — opens `%APPDATA%\ChemSuite_Pro`.
- Path tip: keep the project and work folders on an English path; VMD may fail to load `vmdinit.tcl` under a Chinese path.

## 5. Pages

### 5.1 首页 (Home)

Workflow cards (click to jump to a page) and a live status strip: idle/running state, current input, running count. Resource tiles show CPU / memory / GPU.

### 5.2 一键流水 (One-click pipeline)

The six-stage batch pipeline:

```
优化基态 (base) → S1优化 (s1) → SOC计算 (soc) → T1优化 (t1) → 力计算 (force) → 振动 (freq)
```

- Pick the ground-state root and the target root; each molecule folder contributes an `.xyz`/input.
- Per-stage parameters and the method line are editable; stage parameters are remembered.
- A stage whose output already exists for a molecule is skipped (**阶段续跑**); you can also stop and resume.
- Failed files are reported and isolated; live log and monitor are shown in the page.

### 5.3 Single-stage pages

| Page | What it does |
|---|---|
| 分子生成（优化基态） | Generate random molecules with RDKit and their initial `.inp` batch |
| S1优化 | Batch `.inp` from the ground-state geometry → RKS/TD-DFT S1 optimisation |
| SOC计算 | Batch `.inp` from S1-optimised geometry → SOC / phosphorescence-related inputs |
| T1优化 | Batch `.inp` from S1-optimised geometry → T1 optimisation |
| 力计算 | Batch `.inp` → force (EnGrad) calculation |
| 振动 | Batch `.inp` → frequency calculation |
| Multiwfn 分析 | `.gbw` → Molden → FCH conversion; hole-electron / NTO / orbital analysis (Multiwfn) |
| VMD 可视化 | Open hole/electron cubes etc. in VMD |
| 静电势分析 | ESP analysis from FCH with VMD rendering |
| 吸附能计算 | Three-system adsorption-energy workflow (optimised + single-point + plot) |

Each single-stage page follows the same shape: choose source and target roots, optionally adjust the method line / parameter block / resources (Maxcore, nprocs, charge, multiplicity), then **生成 .inp** and run.

### 5.4 光谱计算 (Spectra calculation)

Nine spectra, in two groups:

- **Single-point class** (geometry fixed, from the optimised ground state): `UVVIS`, `ECD`, `NMR`, `FLUOR`, `XPS`, `XAS`
- **Frequency class** (frequency job on the optimised structure, no re-Opt): `IR`, `RAMAN`, `VCD`

For each spectrum:

1. Source root = optimised ground-state tree (`<mol>/<mol>.xyz`); target root = where `<mol>/<mol>.inp` is written.
2. **ORCA 版本** dropdown: `自动（版本无关）` (default), `5.0.3`, `6.1`, `7.0`. The generated `.inp` is version-agnostic; mode `7.0` switches Raman to `! Raman` and removes `%elprop`.
3. Under **高级** there is a **方法预设** dropdown (functional/basis preset, see §6), an editable method line, an editable parameter block and resource fields (Maxcore, nprocs, charge, multiplicity).
4. Click **生成 .inp** — one input per molecule folder; existing `*.inp` is overwritten.

**Batch plotting (批量出图)**

Pick a finished-`.out` root per spectrum (only for the spectra you want), one save root, and click **批量出图**. For each molecule a folder `<molecule>\` is created with:

| File | Content |
|---|---|
| `*.png` / `*.svg` | broadened spectrum plot |
| `峰数据.csv` | peak list (x, y, …) |
| `完整解析.json` | full parsed fields from `.out` |

Molecules whose output has no data for that spectrum are skipped (never fabricated).

### 5.5 结果汇总 (Result summary)

- Choose the results root and run the scan; the table lists per molecule: 能量 (hartree), 优化收敛, 激发态数, 最强波长 (nm), 振子强度, plus extra molecular-level columns.
- Filters: search by molecule name, 只看未完成 / 只看未收敛 / 只看有激发态.
- **导出 CSV（仅成功）** — rows for successful molecules only.
- **导出全部特征 CSV** — deep-parses each `.out` and writes 25 columns: molecule, energy_hartree, opt_converged, scf_converged, state_count, peak_wavelength_nm, peak_osc, charge_max/min/mean, spin_max, homo_eh, lumo_eh, gap_ev, orbital_count, dipole_debye, bond_order_max, …
- **光谱分析 · 深度解析** panel:
  1. choose one `.out` (browse or type) → **解析并列出光谱**
  2. the nine spectrum tabs are always visible; tabs without data are dimmed and show “该文件无 XX 数据”
  3. plot: SVG with axes; **展宽 FWHM** and **线型** (洛伦兹/高斯) are adjustable; **重绘** redraws
  4. hover the curve to read (x, y); **加入对比** overlays several molecules; **导出 PNG / 导出 SVG** saves the plot
  5. clicking the curve of an electronic spectrum (UVVIS / ECD / FLUOR) shows the transition table

Sample `.out` files for trying the viewer are in `Sample/` (see §8).

### 5.6 设置与说明 (Settings)

See §4.

## 6. Spectra reference

Default method line and parameter block for each spectrum (ORCA 5.x/6.x compatible; `auto`).

| Kind | Group | Default method line | Default block |
|---|---|---|---|
| UVVIS | single | `! CAM-B3LYP def2-TZVP def2/J def2-TZVPP/C RIJCOSX tightSCF noautostart miniprint nopop` | `%tddft nroots 20 TDA false end` |
| ECD | single | same as UVVIS | same as UVVIS |
| NMR | single | `! BP86 def2-TZVP def2/J RIJCOSX TightSCF NMR noautostart miniprint` | `%EPRNMR NUCLEI = ALL H {SHIFT}; NUCLEI = ALL C {SHIFT}` |
| FLUOR | single | `! CAM-B3LYP def2-TZVP def2/J def2-TZVPP/C RIJCOSX TightSCF ESD(FLUOR) noautostart` | `%tddft nroots 5 iroot 1` + `%esd` (needs GSHessian/ESHessian) |
| XPS | single | `! BP86 def2-TZVP def2/J RIJCOSX TightSCF noautostart miniprint` | `%tddft nroots 20` (core-hole block must be adapted) |
| XAS | single | `! BP86 def2-TZVP def2/J RIJCOSX TightSCF noautostart miniprint` | `%tddft nroots 25 OrbWin[0]=0,0,-1,-1 DoHigherMoments true DoFullSemiclassical true` |
| IR | freq | `! B3LYP def2-SVP def2/J RIJCOSX Freq TightSCF noautostart` | — |
| RAMAN | freq | same as IR (7.0: `! B3LYP def2-SVP def2/J RIJCOSX Raman TightSCF noautostart`) | `%elprop Polar 1 end` (7.0: none) |
| VCD | freq | same as IR | `%freq doVCD true end` |

**Method presets** (functional/basis, replace the core of the method line; the task keywords are appended):

| Preset id | Preset |
|---|---|
| `b3lyp_svp` | B3LYP/def2-SVP |
| `b3lyp_tzvp` | B3LYP/def2-TZVP |
| `cam_tzvp` | CAM-B3LYP/def2-TZVP |
| `pbe0_tzvp` | PBE0/def2-TZVP |
| `wb97x_tzvp` | wB97X-D4/def2-TZVP |
| `bp86_tzvp` | BP86/def2-TZVP |

**Things you must review before running**

- `FLUOR` (ESD) needs pre-computed ground- and excited-state Hessians (`GSHessian` / `ESHessian` in `%esd`); the template cannot run standalone.
- `XPS` core-hole / binding-energy setup is version- and system-dependent — check the ORCA manual for your version.
- `XAS` `OrbWin[0]` requires the core-orbital indices for your element/system.
- `VCD` must use analytic frequencies (`Freq`), never `NumFreq`.
- ORCA 7.0 Raman uses the native `! Raman` keyword (ORCA 6.1.1 stops on it); 6.1 and earlier use `%elprop Polar 1 end`.
- These `.inp` templates were generated from manual references, not executed end-to-end against a real ORCA installation in this repository.

## 7. Tests and build

**Tests**

```bat
python -m unittest discover -s tests
```

About 850 unit tests; no ORCA needed. Some sample-based tests read `Sample/`.

**Build (one-file)**

```bat
pip install pyinstaller
pyinstaller build.spec --noconfirm
```

Output: `dist\ChemSuite_Pro.exe`. `build.spec` bundles `web\` and `resources\`, plus `Multiwfn_3.8_dev_bin_Win64\` and `VMD\` from the parent folder when present (the build still succeeds without them).

**Build (one-dir, alternative)**

```bat
pyinstaller build_onedir.spec --noconfirm
```

Output is a folder `dist\ChemSuite_Pro\` (exe + `_internal\`); faster startup than the one-file build.

## 8. Sample data

`Sample/` contains three real ORCA outputs for trying the spectra viewer:

| File | ORCA | What it contains |
|---|---|---|
| `IR_h2o_freq.out` | 6.1.1 | frequencies (IR), geometry, orbitals |
| `SP_orca504.out` | 5.0.4 | UVVIS + ECD tables |
| `PHOSP_so2.out` | 6.1.1 | UVVIS + ECD, phosphorescence rate, SOC, charges, orbitals |

Each `.out` comes with a parsed `.json` (`Sample/*.json`) and, where available, the original `.inp`. `Sample/README.md` lists coverage and the missing spectra.

## 9. Known limitations

- ORCA is external — this project generates inputs, runs the executable and parses outputs; it does not include ORCA.
- `FLUOR`, `XPS`, `XAS` templates need per-system manual review (see §6).
- VMD may fail to load under a Chinese path; keep paths English.
- The 3D vibration animation was removed in v1.83; IR peaks are not clickable into a 3D view.
- Batch plotting covers the spectra the parser can extract; unsupported spectra are skipped and reported.

## 10. License and third-party

- This project is MIT-licensed — see [LICENSE](../LICENSE).
- `core/orca_parse/` is derived from [OrcaView](https://github.com/supereigen/OrcaView) (MIT) — see [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
- ORCA is not part of this project and follows its own license.
