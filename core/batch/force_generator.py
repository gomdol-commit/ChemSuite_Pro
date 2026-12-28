"""Batch generation of ORCA gradient (force) inputs from ground-state geometries.

The source is the directory tree produced by the ground-state stage:
<source_root>/<molecule>/*.xyz. One EnGrad input is written per molecule into
a parallel tree:

    <target_root>/<molecule>/<molecule>.inp

The template is the user's force version of C9H9BNO2.inp:

    ! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX tightSCF EnGrad noautostart miniprint nopop
    %maxcore 3000
    %pal nprocs 8 
    end
    *xyz 0 1
    ... coordinates verbatim ...
    *

Notes:
- ``EnGrad`` requests analytic gradients; there is no ``Opt`` keyword and no
  ``%tddft`` block in the template, so neither is generated.
- The two-line ``%pal`` layout (with a trailing space after the number) is
  preserved verbatim; ``apply_run_params`` keeps this layout when nprocs is
  changed before a run.
- No ``%moinp`` block. Coordinates are copied verbatim from the .xyz file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .s1_generator import read_xyz_coordinates
from .xyz_selection import candidate_xyz_files

# v1.68: COSX26 = free ORCA 7 COSX speedup (same approximation/basis).
# Program auto-falls back to standard COSX for the analytic gradient.
FORCE_DEFAULT_METHOD_LINE = (
    "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX "
    "tightSCF EnGrad noautostart miniprint nopop"
)


def build_force_inp_text(
    coordinates: list[str],
    method_line: str,
    maxcore_mb: int,
    nprocs: int,
    charge: int,
    multiplicity: int,
) -> str:
    """Assemble one force .inp in the layout of the user's C9H9BNO2.inp template."""
    line = (method_line or FORCE_DEFAULT_METHOD_LINE).strip()
    if not line.startswith("!"):
        line = "! " + line
    parts = [
        line,
        f"%maxcore {int(maxcore_mb)}",
        # Two-line %pal, byte-for-byte with the user's template (trailing space).
        f"%pal nprocs {int(nprocs)} ",
        "end",
        f"*xyz {int(charge)} {int(multiplicity)}",
        *coordinates,
        "*",
    ]
    return "\n".join(parts) + "\n"


def generate_force_batch(
    source_root: str | Path,
    target_root: str | Path,
    method_line: str = FORCE_DEFAULT_METHOD_LINE,
    maxcore_mb: int = 3000,
    nprocs: int = 8,
    charge: int = 0,
    multiplicity: int = 1,
) -> dict[str, Any]:
    """Generate one force .inp per molecule folder that contains a usable .xyz.

    Missing / unreadable geometries are skipped and reported; they never abort
    the whole batch. Existing .inp files are overwritten by design.
    """
    src = Path(source_root)
    dst = Path(target_root)
    if not str(source_root).strip() or not src.is_dir():
        return {"success": False, "error": "优化基态根目录不存在，请先选择有效目录"}
    if not str(target_root).strip():
        return {"success": False, "error": "请选择 力计算 输出根目录"}

    try:
        dst.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"success": False, "error": f"无法创建 力计算 根目录: {exc}"}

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
        content = build_force_inp_text(
            coords, method_line, maxcore_mb, nprocs, charge, multiplicity,
        )
        mol_dir = dst / name
        inp_path = mol_dir / f"{name}.inp"
        try:
            mol_dir.mkdir(parents=True, exist_ok=True)
            inp_path.write_text(content, encoding="utf-8")
        except OSError as exc:
            skipped.append({"name": name, "reason": f"写入 .inp 失败: {exc}"})
            continue
        written.append({
            "name": name,
            "path": str(inp_path),
            "xyz": str(xyz_path),
            "n_atoms": n_atoms,
        })

    return {
        "success": True,
        "source_root": str(src),
        "target_root": str(dst),
        "scanned": len(folders),
        "written": written,
        "skipped": skipped,
        "method_line": (method_line or FORCE_DEFAULT_METHOD_LINE).strip(),
    }
