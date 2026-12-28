# ChemSuite Pro

面向 ORCA 量子化学计算的 Windows 桌面工作台：批量生成输入文件、一键运行、结果汇总、光谱分析与作图。

技术栈：pywebview 桌面窗口 + Web 前端 + Flask 回退 + PyInstaller 单文件打包。当前版本 **v1.84**。

## 功能

**一键流水线（六阶段）**
`优化基态 → S1 优化 → SOC 计算 → T1 优化 → 力计算 → 振动`，支持阶段可调、断点续跑、失败隔离，界面带实时监控。

**单阶段页面**（可单独批量跑）
- 分子生成（RDKit）
- S1 优化 / SOC 计算 / T1 优化 / 力计算 / 振动
- Multiwfn 分析 / VMD 可视化 / 静电势分析 / 吸附能计算

**光谱计算（九种谱批量生成 `.inp`）**
- 单点类：`UVVIS` / `ECD` / `NMR` / `FLUOR` / `XPS` / `XAS`
- 频率类：`IR` / `RAMAN` / `VCD`
- 版本无关：默认 `auto`，可选 ORCA `5.0.3 / 6.1 / 7.0`（Raman 在 7.0 自动切换 `! Raman` 语法）
- 每个谱可选跨版本泛函/基组预设（B3LYP、CAM-B3LYP、PBE0、wB97X-D4、BP86 等），方法行可手动编辑

**批量出图**
对九种谱各自扫描已算完的 `.out` 根目录，按分子名输出 `PNG / SVG / CSV（峰数据） / JSON（完整解析）` 四件套。

**结果汇总与光谱分析**
- 批量结果表，一键导出全部特征 CSV（电荷统计、HOMO/LUMO 能级、键级、谱峰数等）
- 光谱分析面板：九种谱标签、SVG 绘图、可调展宽（FWHM + 洛伦兹/高斯）、悬停读数、单分子/批量叠加、导出 PNG/SVG

**其他**
- 配置、日志与状态保存在 `%APPDATA%\ChemSuite_Pro`（升级/重装不丢）
- 失败文件移入 Windows 回收站
- 可选内置 Multiwfn / VMD 联动（不自带，需本机自备）

## 环境要求

- Windows 10 / 11 64 位
- Python 3.10+（开发/测试环境 Python 3.12）
- ORCA（外接，自备并自行授权；在界面里指定 ORCA 目录）

## 快速开始

```bash
pip install -r requirements.txt
python main.py
```

- 安装了 pywebview 时打开桌面窗口（1400×900，Edge WebView2）。
- 未安装 pywebview 时自动回退浏览器模式：`http://127.0.0.1:5000`。

## 预编译 EXE（免安装 Python）

仓库根目录附带 v1.84 的 Windows 预编译版 `ChemSuite_Pro.exe`（约 102 MB，通过 Git LFS 存储）：

- 网页端：在仓库里打开 `ChemSuite_Pro.exe` → 点 Download。
- 命令行：先 `git lfs install` 再 `git clone`，exe 会自动落到本地。

SHA256：`dd8a37830ec8030accfdc4d8d9ce1584b21a97e33d25824879f3ac0715c35c7b`

## 数据与配置

- 设置、日志保存在 `%APPDATA%\ChemSuite_Pro`。
- 输入/输出目录在界面中选择；默认路径为示例占位（`D:\ORCA_Work\...`），首次使用请改成自己的目录。

## 从源码打包 exe

```bash
pip install pyinstaller
pyinstaller build.spec --noconfirm
# 产物：dist\ChemSuite_Pro.exe（单文件）
```

- 可选 `pyinstaller build_onedir.spec --noconfirm` 生成文件夹版（启动更快）。
- `build.spec` 会自动收集上一级目录里的 `Multiwfn_3.8_dev_bin_Win64` 与 `VMD`；没有也能打包，只是不内置这两个工具。

## 测试

```bash
python -m unittest discover -s tests
```

约 850 项单元测试，不需要安装 ORCA。

## 目录结构

```
main.py                桌面入口（pywebview；失败回退 Flask）
backend/api.py         前端调用的后端接口
core/                  计算内核（批量、运行器、预检、通知、解析等）
core/orca_parse/       ORCA .out 解析层（源自 OrcaView，MIT）
core/batch/            批量内核、各类生成器（S1/SOC/T1/力/振动/光谱等）
web/                   前端（index.html / js / css / resources）
Sample/                3 个真实 ORCA 输出样本 + 解析结果 JSON
tests/                 单元测试
build.spec             单文件打包配置
build_onedir.spec      文件夹版打包配置
requirements.txt       运行依赖
```

## 示例数据

`Sample/` 里放了 3 个真实 ORCA 输出（IR、UVVIS/ECD、磷光/SOC），可在「结果汇总 → 光谱分析」里直接打开，或参考 `Sample/README.md`。

## 已知限制

- ORCA 需自备；本项目只负责生成输入、调度运行和结果解析，不包含 ORCA 本体。
- `FLUOR` / `XPS` / `XAS` 的输入模板需按具体体系与 ORCA 版本核对官方手册后再运行。
- 解压/项目路径建议使用英文路径（VMD 在中文路径下可能无法加载 `vmdinit.tcl`）。

## 许可与致谢

- 本项目采用 MIT 许可证，见 [LICENSE](LICENSE)。
- `core/orca_parse/` 迁移自 [OrcaView](https://github.com/supereigen/OrcaView)（MIT License），署名见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- ORCA 不属于本项目，请另行从官方获取并遵守其许可协议。
