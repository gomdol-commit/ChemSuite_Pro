# orca_parse —— ORCA .out 解析层（自 OrcaView 迁移）

> 迁移来源：github.com/supereigen/OrcaView（MIT License），2026-12-21。
> 本目录是自包含解析层，只依赖标准库 + numpy + PIL（后者已在 ChemSuite_Pro.exe 内）。
> 不 import 任何 UI 模块（PySide6/VisPy），不改现有 core/batch/。

## 目录
```
orca_parse/
  parsing/     解析器（orca_out / orca_extras / orca_states / thermochemistry / formats / ...）
  core/        解析器依赖的纯计算子集（cancellation / elements / textio / optimization / sniff）
  adapter.py   对外统一入口：parse_out(path) -> dict，spectrum(out, kind, fwhm, shape) -> {xs,ys}
  spectrum.py  光谱展宽算法（源自 spectrum_viewer/plot.py，纯 numpy）
  vibration.py 振动模式算法（源自 vibration_viewer/model.py，纯 numpy）
```

## 迁移状态
（见 PROGRESS 或本文件末尾更新）
