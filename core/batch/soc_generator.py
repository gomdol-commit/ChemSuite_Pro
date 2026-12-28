"""Batch generation of SOC ORCA inputs from S1-optimised geometries.

The source is the directory tree produced by the S1-optimisation stage:
<source_root>/<molecule>/<molecule>.xyz (or any first .xyz in that folder).
One SOC single-point input is written per molecule into a parallel tree:

    <target_root>/<molecule>/<molecule>.inp

The template is the user's SOC version of C9H9BNO2.inp:

    ! PBE0 def2-TZVP def2/J def2-TZVP/C RIJCOSX tightSCF noautostart miniprint nopop

    %maxcore 3000
    %pal nprocs 16 end

    %tddft
       nroots 5
       dosoc true
       TDA false
       printlevel 3
    end

    *xyz 0 1
    ... coordinates verbatim ...
    *

There is deliberately no ``Opt`` keyword (SOC is a single point) and no
``%moinp`` block (the template uses ``noautostart``). Coordinates are copied
verbatim from the .xyz file; no RDKit is involved.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .s1_generator import read_xyz_coordinates
from .xyz_selection import candidate_xyz_files

# v1.68: COSX26 = free ORCA 7 COSX speedup (same approximation/basis).
SOC_DEFAULT_METHOD_LINE = (
    "! PBE0 def2-TZVP def2/J def2-TZVP/C RIJCOSX "
    "tightSCF noautostart miniprint nopop"
)


def build_soc_inp_text(
    coordinates: list[str],
    method_line: str,
    maxcore_mb: int,
    nprocs: int,
    nroots: int,
    dosoc: bool | str,
    tda: bool | str,
    printlevel: int,
    charge: int,
    multiplicity: int,
) -> str:
    """Assemble one SOC .inp in the layout of the user's C9H9BNO2.inp template."""
    line = (method_line or SOC_DEFAULT_METHOD_LINE).strip()
    if not line.startswith("!"):
        line = "! " + line

    def _bool(value: bool | str) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        return "true" if str(value).strip().lower() in ("true", "1", "yes", "on") else "false"

    parts = [
        line,
        "",
        f"%maxcore {int(maxcore_mb)}",
        f"%pal nprocs {int(nprocs)} end",
        "",
        "%tddft",
        f"   nroots {int(nroots)}",
        f"   dosoc {_bool(dosoc)}",
        f"   TDA {_bool(tda)}",
        f"   printlevel {int(printlevel)}",
        "end",
        "",
        f"*xyz {int(charge)} {int(multiplicity)}",
        *coordinates,
        "*",
    ]
    return "\n".join(parts) + "\n"


def generate_soc_batch(
    source_root: str | Path,
    target_root: str | Path,
    method_line: str = SOC_DEFAULT_METHOD_LINE,
    maxcore_mb: int = 3000,
    nprocs: int = 16,
    nroots: int = 5,
    dosoc: bool | str = True,
    tda: bool | str = False,
    printlevel: int = 3,
    charge: int = 0,
    multiplicity: int = 1,
) -> dict[str, Any]:
    """Generate one SOC .inp per molecule folder that contains a usable .xyz.

    Missing / unreadable geometries are skipped and reported; they never abort
    the whole batch. Existing .inp files are overwritten by design.
    """
    src = Path(source_root)
    dst = Path(target_root)
    if not str(source_root).strip() or not src.is_dir():
        return {"success": False, "error": "S1优化 根目录不存在，请先选择有效目录"}
    if not str(target_root).strip():
        return {"success": False, "error": "请选择 SOC计算 输出根目录"}

    try:
        dst.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"success": False, "error": f"无法创建 SOC计算 根目录: {exc}"}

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
        content = build_soc_inp_text(
            coords, method_line, maxcore_mb, nprocs,
            nroots, dosoc, tda, printlevel, charge, multiplicity,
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
        "method_line": (method_line or SOC_DEFAULT_METHOD_LINE).strip(),
    }
