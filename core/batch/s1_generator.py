"""Batch generation of S1-optimisation ORCA inputs from optimised geometries.

The source is a directory of molecule folders produced by the ground-state
stage, each containing at least one standard .xyz file. One S1 input is
written per molecule into a parallel directory tree:

    <target_root>/<molecule>/<molecule>.inp

No RDKit is required here: coordinates are copied verbatim from the .xyz
file, and the method line / TDDTFT block are supplied by the caller.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .xyz_selection import candidate_xyz_files

# v1.68: COSX26 = free ORCA 7 COSX speedup (same approximation/basis).
S1_DEFAULT_METHOD_LINE = (
    "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX Opt TightSCF"
)


def read_xyz_coordinates(path: str | Path) -> tuple[list[str], int]:
    """Return (coordinate_lines, atom_count) from a standard XYZ file.

    The first two lines (atom count + comment) are skipped; every remaining
    non-empty line must contain an element symbol and three floats. Lines are
    returned verbatim (trailing whitespace removed) so the numeric precision
    written by ORCA is preserved exactly.
    """
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) < 3:
        raise ValueError("XYZ 文件行数不足（至少需要原子数、注释、一行坐标）")
    try:
        declared = int(lines[0].strip())
    except ValueError as exc:
        raise ValueError("XYZ 文件首行不是合法原子数") from exc
    coords: list[str] = []
    for raw in lines[2:]:
        if not raw.strip():
            continue
        parts = raw.split()
        if len(parts) < 4:
            raise ValueError(f"XYZ 坐标行列数不足: {raw.strip()!r}")
        try:
            float(parts[1]), float(parts[2]), float(parts[3])
        except ValueError as exc:
            raise ValueError(f"XYZ 坐标不是合法数字: {raw.strip()!r}") from exc
        coords.append(raw.rstrip())
    if declared != len(coords):
        raise ValueError(f"XYZ 原子数不匹配：声明 {declared} 行，实际 {len(coords)} 行")
    if not coords:
        raise ValueError("XYZ 文件没有坐标行")
    return coords, declared


def build_s1_inp_text(
    coordinates: list[str],
    method_line: str,
    maxcore_mb: int,
    nprocs: int,
    nroots: int,
    iroot: int,
    irootmult: str,
    charge: int,
    multiplicity: int,
) -> str:
    """Assemble one S1 .inp in the layout of the user's C9H9BNO2.inp template."""
    line = (method_line or S1_DEFAULT_METHOD_LINE).strip()
    if not line.startswith("!"):
        line = "! " + line
    parts = [
        line,
        "",
        f"%maxcore {int(maxcore_mb)}",
        f"%pal nprocs {int(nprocs)} end",
        "",
        "%tddft",
        f"   nroots {int(nroots)}",
        f"   iroot {int(iroot)}",
        f"   irootmult {str(irootmult).strip()}",
        "end",
        "",
        f"*xyz {int(charge)} {int(multiplicity)}",
        *coordinates,
        "*",
    ]
    return "\n".join(parts) + "\n"


def generate_s1_batch(
    source_root: str | Path,
    target_root: str | Path,
    method_line: str = S1_DEFAULT_METHOD_LINE,
    maxcore_mb: int = 3000,
    nprocs: int = 16,
    nroots: int = 5,
    iroot: int = 1,
    irootmult: str = "singlet",
    charge: int = 0,
    multiplicity: int = 1,
) -> dict[str, Any]:
    """Generate one S1 .inp per molecule folder that contains a .xyz file.

    Missing / unreadable geometries are skipped and reported; they never abort
    the whole batch. Existing .inp files are overwritten by design (Q9).
    """
    src = Path(source_root)
    dst = Path(target_root)
    if not str(source_root).strip() or not src.is_dir():
        return {"success": False, "error": "优化基态根目录不存在，请先选择有效目录"}
    if not str(target_root).strip():
        return {"success": False, "error": "请选择 S1优化 输出根目录"}

    try:
        dst.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"success": False, "error": f"无法创建 S1优化 根目录: {exc}"}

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
        content = build_s1_inp_text(
            coords, method_line, maxcore_mb, nprocs,
            nroots, iroot, irootmult, charge, multiplicity,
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
        "method_line": (method_line or S1_DEFAULT_METHOD_LINE).strip(),
    }
