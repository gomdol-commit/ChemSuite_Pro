# ChemSuite spectra sample library

> Created: 2026-12-21. Purpose: open these `.out` files in ChemSuite → 结果汇总 → 光谱分析 · 深度解析 to verify the nine-spectrum parsing and plotting.
> Each sample ships with up to three file types:
> - `.out` — real ORCA output (ground truth)
> - `.json` — parsed result from the ChemSuite parsing layer (check fields without opening the app)
> - `.inp` — included only when the original input is available; never fabricated (see notes below)

## Real samples included (3 files, covering 4 spectra)

| File | Source | ORCA | Spectra parsed | Other fields |
|---|---|---|---|---|
| `IR_h2o_freq.out` / `.json` / `.inp` | OrcaView official test data | 6.1.1 | **IR** (9 frequencies, 3 animatable vibrational modes) | energy, geometry, orbitals |
| `SP_orca504.out` / `.json` | OrcaView official test data | 5.0.4 | **UV-Vis** (5) + **ECD** (5) | energy, geometry, orbitals |
| `PHOSP_so2.out` / `.json` / `.inp` | OrcaView official test data | 6.1.1 | **UV-Vis** (10) + **ECD** (10) | phosphorescence rate, SOC, charges, dipole, orbital energies |

### How to use
1. Open ChemSuite Pro → 结果汇总 → expand 光谱分析 · 深度解析
2. Click 浏览 to pick a `.out` (or paste its path into the box) → click 解析并列出光谱
3. The panel lists the spectra the file actually contains; click a tab to view the curve
4. Hover the curve to read values; all nine tabs are always shown (tabs without data are dimmed and report “该文件无 XX 数据”)
5. UV-Vis / ECD / fluorescence samples: click the curve to show transition details

### Sample notes
- `IR_h2o_freq.out`: water, B3LYP/6-31G* opt+freq; broadened IR peaks form a standard transmittance spectrum (%T).
- `SP_orca504.out`: single-point TD-DFT output with both UV-Vis and ECD peak tables.
- `PHOSP_so2.out`: SO₂ ESD(PHOSP) phosphorescence — the richest file: UV-Vis, ECD, SOC-corrected spectrum, phosphorescence rate constants, Mulliken/Löwdin charges, Mayer bond orders, dipole, rotational constants. Its `.inp` depends on external `so2_gs.hess`/`so2_ts.hess`, so it cannot run standalone; included for reference only.
- `SP_orca504.inp` is not provided: the official sample only ships the `.out`; inputs are never fabricated.

## Coverage of the nine spectra

| Spectrum | Sample available? | Note |
|---|---|---|
| IR | ✅ | `IR_h2o_freq.out` |
| Raman | ⚠️ pending | official sample is a Git LFS pointer; not downloadable here |
| UV-Vis | ✅ | `SP_orca504.out`, `PHOSP_so2.out` |
| ECD | ✅ | same two files |
| VCD | ❌ none | requires a dedicated Freq+VCD run; no official sample |
| NMR | ⚠️ pending | official sample is a Git LFS pointer; not downloadable here |
| Fluorescence / phosphorescence | ✅ | `PHOSP_so2.out` (ESD phosphorescence) |
| XPS | ❌ none | requires core-excitation / binding-energy calculation; no official sample |
| XAS | ❌ none | requires X-ray absorption (core excitation) calculation; no official sample |

## Starting templates for the missing spectra (`.inp`)

These are **starting points, not verified inputs** — check the functional/basis/keywords against the official manual for your system and ORCA version before running. Replace the placeholder coordinates with your molecule.

### Raman (official basis: Freq + `%elprop Polar 1`)
```
! B3LYP def2-TZVP TightSCF Opt NumFreq

%elprop
  Polar 1
end

* xyz 0 1
# put your molecule coordinates here
*
```

### NMR (official basis: FACCTs ORCA 6.0 tutorial)
```
! BP86 def2-TZVP TightSCF NMR

%EPRNMR
  NUCLEI = ALL H {SHIFT}
  NUCLEI = ALL C {SHIFT}
end

* xyz 0 1
# put your molecule coordinates here
*
```
Note: use `SSALL` for J-couplings (replace or append to `{SHIFT}`); chemical shifts need a separate TMS reference (δ = σ_ref − σ).

### VCD / XAS / XPS (no reliable sample; check the manual)
These need dedicated setup and the keywords differ between ORCA versions (VCD involves chiral response; XAS/XPS involve core excitation and orbital windows). **No possibly-misleading keyword template is provided here.** Check the official manual for your ORCA version:
- VCD: ORCA Manual → "IR/Raman Spectra, Vibrational Modes" and the VCD / rotational strength sections
- XAS/XPS: ORCA Manual → "X-ray spectroscopy" / core excitation sections

After running, put the `.out` into this folder and verify with 解析并列出光谱.

## Compliance
Samples come from the github.com/supereigen/OrcaView test data (MIT License). OrcaView does not bundle ORCA; these `.out` files are its public regression outputs, for functional verification only. Publish your own calculations for papers.
