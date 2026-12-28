"""Batch generation of ORCA spectrum single-point / frequency inputs.

The user's ORCA is external and the version is NOT fixed (5.0.3 today, 6.1 / 7.0
later).  Therefore inp files are version-agnostic by default; only Raman has a
confirmed syntax fork, which is switched by the ``orca_version`` argument:

  * 5.0.3 / 6.1 / auto  ->  ``Freq`` + ``%elprop Polar 1 end``
  * 7.0                 ->  ``Raman`` on the ! line (ORCA 7.0 native keyword)

Source: the user's ground-state optimisation tree  <source_root>/<molecule>/*.xyz
Target: a per-spectrum tree                        <target_root>/<molecule>/<molecule>.inp

Nine spectra, split into two groups:
  single point (from an optimised geometry):
    uvvis, ecd, nmr, fluorescence, xps, xas
  frequency job (from an optimised geometry, no re-optimisation):
    ir, raman, vcd

Verified against the ORCA manual / FACCTs tutorials (MPI Muelheim, 2026-12-22):
- UV-Vis / ECD: TD-DFT prints both the absorption and CD tables.
- Raman: ORCA 7.0 adds ``! Raman``; 6.1.1 stops on it, so 6.1 and earlier use
  ``%elprop Polar 1 end``. auto keeps the widest-compatible form.
- VCD: uses analytic frequencies (``Freq``), never NumFreq.
- XAS/XPS: core-orbital selection is system-dependent and stays editable.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .s1_generator import read_xyz_coordinates
from .xyz_selection import candidate_xyz_files

# Cross-version method presets (functional / basis).  Auxiliary RI helpers are
# appended by build_method_line() together with each spectrum's task keywords.
METHOD_PRESETS: dict[str, dict[str, str]] = {
    "b3lyp_svp":  {"label": "B3LYP/def2-SVP",      "core": "B3LYP def2-SVP",      "aux": "def2/J RIJCOSX"},
    "b3lyp_tzvp": {"label": "B3LYP/def2-TZVP",     "core": "B3LYP def2-TZVP",     "aux": "def2/J RIJCOSX"},
    "cam_tzvp":   {"label": "CAM-B3LYP/def2-TZVP", "core": "CAM-B3LYP def2-TZVP", "aux": "def2/J def2-TZVPP/C RIJCOSX"},
    "pbe0_tzvp":  {"label": "PBE0/def2-TZVP",      "core": "PBE0 def2-TZVP",      "aux": "def2/J RIJCOSX"},
    "wb97x_tzvp": {"label": "wB97X-D4/def2-TZVP",  "core": "wB97X-D4 def2-TZVP",  "aux": "def2/J RIJCOSX"},
    "bp86_tzvp":  {"label": "BP86/def2-TZVP",      "core": "BP86 def2-TZVP",      "aux": "def2/J RIJCOSX"},
}
METHOD_PRESET_ORDER = list(METHOD_PRESETS)

# Spectrum definitions.  "task" holds the version-agnostic keywords appended
# after the preset core/aux; "block" is the default parameter block.
SPECTRA: dict[str, dict[str, Any]] = {
    "uvvis": {
        "label": "紫外可见 UVVIS", "group": "single",
        "method": "! CAM-B3LYP def2-TZVP def2/J def2-TZVPP/C RIJCOSX tightSCF noautostart miniprint nopop",
        "task": "tightSCF noautostart miniprint nopop", "preset": "cam_tzvp",
        "block": "%tddft\n  nroots 20\n  TDA false\nend",
        "note": "TD-DFT 单点；从 ABSORPTION SPECTRUM 表取波长与振子强度",
        "maxcore": 3000, "nprocs": 16,
    },
    "ecd": {
        "label": "电子圆二色 ECD", "group": "single",
        "method": "! CAM-B3LYP def2-TZVP def2/J def2-TZVPP/C RIJCOSX tightSCF noautostart miniprint nopop",
        "task": "tightSCF noautostart miniprint nopop", "preset": "cam_tzvp",
        "block": "%tddft\n  nroots 20\n  TDA false\nend",
        "note": "TD-DFT 单点；从 CD SPECTRUM 表取旋转强度（与 UVVIS 同一任务可同时输出）",
        "maxcore": 3000, "nprocs": 16,
    },
    "nmr": {
        "label": "核磁 NMR", "group": "single",
        "method": "! BP86 def2-TZVP def2/J RIJCOSX TightSCF NMR noautostart miniprint",
        "task": "NMR TightSCF noautostart miniprint", "preset": "bp86_tzvp",
        "block": "%EPRNMR\n  NUCLEI = ALL H {SHIFT}\n  NUCLEI = ALL C {SHIFT}\nend",
        "note": "NMR 屏蔽张量；J 耦合需把 SHIFT 改为 SHIFT, SSALL；化学位移需另算 TMS 作参照",
        "maxcore": 3000, "nprocs": 16,
    },
    "fluorescence": {
        "label": "荧光 FLUOR", "group": "single",
        "method": "! CAM-B3LYP def2-TZVP def2/J def2-TZVPP/C RIJCOSX TightSCF ESD(FLUOR) noautostart",
        "task": "TightSCF ESD(FLUOR) noautostart", "preset": "cam_tzvp",
        "block": "%tddft\n  nroots 5\n  iroot 1\nend\n\n%esd\n  # 需先算基态与激发态 Hessian 并在此指定 GSHessian / TSHessian\nend",
        "note": "ESD(FLUOR) 需预先准备基态/激发态 .hess，本 .inp 为起点，不能单独跑完",
        "maxcore": 5000, "nprocs": 16,
    },
    "xps": {
        "label": "X 射线光电子 XPS", "group": "single",
        "method": "! BP86 def2-TZVP def2/J RIJCOSX TightSCF noautostart miniprint",
        "task": "TightSCF noautostart miniprint", "preset": "bp86_tzvp",
        "block": "%tddft\n  nroots 20\n  # XPS 需核心空穴/结合能计算；请按外接 ORCA 版本核对官方手册\nend",
        "note": "核心能级结合能；核心空穴设置随版本不同，本模板需按体系与手册调整后再跑",
        "maxcore": 3000, "nprocs": 16,
    },
    "xas": {
        "label": "X 射线吸收 XAS", "group": "single",
        "method": "! BP86 def2-TZVP def2/J RIJCOSX TightSCF noautostart miniprint",
        "task": "TightSCF noautostart miniprint", "preset": "bp86_tzvp",
        "block": "%tddft\n  nroots 25\n  OrbWin[0] = 0, 0, -1, -1\n  DoHigherMoments true\n  DoFullSemiclassical true\nend",
        "note": "K-edge XAS：OrbWin[0] 的前两个数=核心轨道索引，需按体系修改（0=第1个轨道）",
        "maxcore": 3000, "nprocs": 16,
    },
    "ir": {
        "label": "红外 IR", "group": "freq",
        "method": "! B3LYP def2-SVP def2/J RIJCOSX Freq TightSCF noautostart",
        "task": "Freq TightSCF noautostart", "preset": "b3lyp_svp",
        "block": "",
        "note": "频率任务（基于优化结构，不再 Opt）；从 VIBRATIONAL FREQUENCIES 表取峰位与强度",
        "maxcore": 3000, "nprocs": 16,
    },
    "raman": {
        "label": "拉曼 RAMAN", "group": "freq",
        "method": "! B3LYP def2-SVP def2/J RIJCOSX Freq TightSCF noautostart",
        "task": "Freq TightSCF noautostart", "preset": "b3lyp_svp",
        "block": "%elprop\n  Polar 1\nend",
        "note": "频率任务；5.x/6.x 用 %elprop Polar 1 end，7.0 用 ! Raman（由版本下拉自动切换）",
        "maxcore": 3000, "nprocs": 16,
    },
    "vcd": {
        "label": "振动圆二色 VCD", "group": "freq",
        "method": "! B3LYP def2-SVP def2/J RIJCOSX Freq TightSCF noautostart",
        "task": "Freq TightSCF noautostart", "preset": "b3lyp_svp",
        "block": "%freq\n  doVCD true\nend",
        "note": "频率任务；VCD 必须用解析频率（Freq），不能用 NumFreq",
        "maxcore": 3000, "nprocs": 16,
    },
}

SPECTRUM_ORDER = ["uvvis", "ecd", "nmr", "fluorescence", "xps", "xas",
                  "ir", "raman", "vcd"]
SPECTRUM_GROUPS = {
    "single": ["uvvis", "ecd", "nmr", "fluorescence", "xps", "xas"],
    "freq": ["ir", "raman", "vcd"],
}
GROUP_LABELS = {"single": "单点类 · 基于优化结构单点能", "freq": "频率类 · 基于优化结构跑频率"}
ORCA_VERSIONS = ["auto", "5.0.3", "6.1", "7.0"]


def build_method_line(kind: str, preset_id: str = "", version: str = "auto") -> str:
    """Compose a version-agnostic ! line from a functional/basis preset."""
    cfg = SPECTRA[kind]
    p = METHOD_PRESETS.get(preset_id or cfg.get("preset", ""))
    core = p["core"] if p else cfg["method"].lstrip("! ")
    aux = p["aux"] if p else "def2/J RIJCOSX"
    task = cfg["task"]
    # Raman on ORCA 7.0: native ! Raman replaces Freq + %elprop.
    if kind == "raman" and str(version).strip() == "7.0":
        task = "Raman TightSCF noautostart"
    return "! " + " ".join(x for x in (core, aux, task) if x).strip()


def effective_block(kind: str, block: str = "", version: str = "auto") -> str:
    """Return the parameter block; ORCA 7.0 Raman drops %elprop."""
    blk = (block or SPECTRA[kind]["block"]).strip()
    if kind == "raman" and str(version).strip() == "7.0" and "elprop" in blk:
        return ""
    return blk


def build_spectrum_inp_text(
    coordinates: list[str],
    kind: str,
    method_line: str = "",
    block: str = "",
    maxcore_mb: int = 0,
    nprocs: int = 0,
    charge: int = 0,
    multiplicity: int = 1,
    orca_version: str = "auto",
) -> str:
    """Assemble one spectrum .inp in the app's standard two-line %pal layout."""
    cfg = SPECTRA[kind]
    ver = (orca_version or "auto").strip()
    line = (method_line or cfg["method"]).strip()
    # ORCA 7.0 Raman: native ! Raman.  Replace the task keyword on whatever
    # method line was supplied (default or preset-built), keeping func/basis.
    if kind == "raman" and ver == "7.0" and " Freq " in line:
        line = line.replace(" Freq ", " Raman ", 1)
    if not line.startswith("!"):
        line = "! " + line
    blk = effective_block(kind, block, ver)
    version_note = "any ORCA version" if ver in ("", "auto") else "ORCA " + ver
    parts = [
        "# %s - spectrum input from optimised geometry (%s)" % (cfg["label"], version_note),
        "# " + cfg["note"],
        line,
        f"%maxcore {int(maxcore_mb or cfg['maxcore'])}",
        f"%pal nprocs {int(nprocs or cfg['nprocs'])}",
        "end",
    ]
    if blk:
        parts.append(blk)
    parts += [f"*xyz {int(charge)} {int(multiplicity)}", *coordinates, "*"]
    return "\n".join(parts) + "\n"


def generate_spectrum_batch(
    kind: str,
    source_root: str | Path,
    target_root: str | Path,
    method_line: str = "",
    block: str = "",
    maxcore_mb: int = 0,
    nprocs: int = 0,
    charge: int = 0,
    multiplicity: int = 1,
    orca_version: str = "auto",
) -> dict[str, Any]:
    """Generate one spectrum .inp per molecule folder containing a usable .xyz."""
    if kind not in SPECTRA:
        return {"success": False, "error": f"未知谱种类: {kind}"}
    src = Path(source_root)
    dst = Path(target_root)
    if not str(source_root).strip() or not src.is_dir():
        return {"success": False, "error": "优化基态根目录不存在，请先选择有效目录"}
    if not str(target_root).strip():
        return {"success": False, "error": f"请选择 {SPECTRA[kind]['label']} 输出根目录"}

    try:
        dst.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"success": False, "error": f"无法创建输出根目录: {exc}"}

    written: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    folders = sorted((p for p in src.iterdir() if p.is_dir()), key=lambda p: p.name)
    for folder in folders:
        name = folder.name
        xyz_files = candidate_xyz_files(folder, name)
        if not xyz_files:
            skipped.append({"name": name, "reason": "未找到 .xyz 文件"})
            continue
        xyz_path = xyz_files[0]
        try:
            coords, n_atoms = read_xyz_coordinates(xyz_path)
        except (OSError, ValueError) as exc:
            skipped.append({"name": name, "reason": str(exc)})
            continue
        content = build_spectrum_inp_text(
            coords, kind, method_line, block, maxcore_mb, nprocs, charge, multiplicity,
            orca_version=orca_version,
        )
        mol_dir = dst / name
        inp_path = mol_dir / f"{name}.inp"
        try:
            mol_dir.mkdir(parents=True, exist_ok=True)
            inp_path.write_text(content, encoding="utf-8")
        except OSError as exc:
            skipped.append({"name": name, "reason": f"写入 .inp 失败: {exc}"})
            continue
        written.append({"name": name, "path": str(inp_path),
                        "xyz": str(xyz_path), "n_atoms": n_atoms})

    return {
        "success": True, "kind": kind, "label": SPECTRA[kind]["label"],
        "group": SPECTRA[kind]["group"],
        "source_root": str(src), "target_root": str(dst),
        "orca_version": (orca_version or "auto").strip(),
        "scanned": len(folders), "written": written, "skipped": skipped,
        "method_line": (method_line or SPECTRA[kind]["method"]).strip(),
        "note": SPECTRA[kind]["note"],
    }
