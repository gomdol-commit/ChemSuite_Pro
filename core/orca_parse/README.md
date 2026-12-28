# orca_parse — ORCA .out parsing layer (ported from OrcaView)

> Source: github.com/supereigen/OrcaView (MIT License), 2026-12-21.
> This directory is a self-contained parsing layer: standard library + numpy + PIL only (PIL is already inside ChemSuite_Pro.exe).
> It imports no UI modules (PySide6/VisPy) and does not modify core/batch/.

## Layout
```
orca_parse/
  parsing/     parsers (orca_out / orca_extras / orca_states / thermochemistry / formats / ...)
  core/        pure-computation subset the parsers depend on (cancellation / elements / textio / optimization / sniff)
  adapter.py   public entry point: parse_out(path) -> dict, spectrum(out, kind, fwhm, shape) -> {xs,ys}
  spectrum.py  spectral broadening (from spectrum_viewer/plot.py, pure numpy)
  vibration.py vibrational modes (from vibration_viewer/model.py, pure numpy)
```

## Migration status
Integrated since v1.78; the public API is exposed through `backend/api.py`
(`parse_out` / `spectrum` / `spectrum_available` / `spectrum_batch_plot` / `vibration_modes` / `vibration_frames`).
