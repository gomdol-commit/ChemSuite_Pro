"""Ground-state optimiser stage generator (v1.11).

The initial molecule folder contains only ``<molecule>.inp`` with the starting
geometry written in its ``*xyz`` block. ORCA writes ``<molecule>.xyz`` (final
geometry) when the optimisation finishes. This module re-generates the ground-
state .inp from the coordinates read out of that initial .inp, following the
user's mol_32224.inp template verbatim:

    ! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX tightSCF opt noautostart miniprint nopop
    %maxcore 3000
    %pal nprocs 8
    end
    *xyz 0 1
    ... coordinates ...
    *
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

# v1.68: COSX26 = ORCA 7's optional faster COSX exchange implementation.
# Same electronic-structure approximation, no auxiliary-basis change; the
# program itself falls back to standard COSX for gradients/Hessians.
BASE_DEFAULT_METHOD_LINE = (
    "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C RIJCOSX "
    "tightSCF opt noautostart miniprint nopop"
)
BASE_DEFAULT_MAXCORE = 3000
BASE_DEFAULT_NPROCS = 8


def parse_inp_coordinates(path: str | Path) -> tuple[list[str], int, int]:
    """Return (coordinate_lines, charge, multiplicity) from an ORCA .inp.

    Reads the ``*xyz charge multiplicity`` block up to the closing ``*``.
    Coordinate lines are returned verbatim (right-trimmed) so numeric
    precision is preserved. Charge/multiplicity default to 0/1 when the
    header line carries no explicit values.
    """
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    start = None
    charge, multiplicity = 0, 1
    for i, raw in enumerate(lines):
        stripped = raw.strip()
        # Real ORCA inputs use both "*xyz" and "* xyz"; accepting the spaced
        # form matters for the v1.58 adsorption workflow, whose starting
        # geometry is read from the user's existing PBE0 input files.
        compact = stripped.replace(" ", "", 1) if stripped.startswith("* ") else stripped
        if compact.lower().startswith("*xyz"):
            parts = stripped.split()
            if len(parts) >= 3:
                try:
                    charge = int(parts[1])
                    multiplicity = int(parts[2])
                except ValueError:
                    pass
            start = i + 1
            break
    if start is None:
        raise ValueError("INP 缺少 *xyz 坐标块")

    coords: list[str] = []
    for raw in lines[start:]:
        if raw.strip() == "*":
            break
        if not raw.strip():
            continue
        parts = raw.split()
        if len(parts) < 4:
            raise ValueError(f"INP 坐标行列数不足: {raw.strip()!r}")
        try:
            float(parts[1]), float(parts[2]), float(parts[3])
        except ValueError as exc:
            raise ValueError(f"INP 坐标不是合法数字: {raw.strip()!r}") from exc
        coords.append(raw.rstrip())
    if not coords:
        raise ValueError("INP 的 *xyz 块内没有坐标行")
    return coords, charge, multiplicity


def build_base_inp_text(
    coordinates: list[str],
    method_line: str,
    maxcore_mb: int,
    nprocs: int,
    charge: int = 0,
    multiplicity: int = 1,
) -> str:
    """Assemble one ground-state .inp in the layout of mol_32224.inp."""
    line = (method_line or BASE_DEFAULT_METHOD_LINE).strip()
    if not line.startswith("!"):
        line = "! " + line
    parts = [
        line,
        f"%maxcore {int(maxcore_mb)}",
        f"%pal nprocs {int(nprocs)}",
        "end",
        f"*xyz {int(charge)} {int(multiplicity)}",
        *coordinates,
        "*",
    ]
    return "\n".join(parts) + "\n"


def generate_base_batch(
    source_root: str | Path,
    target_root: str | Path | None = None,
    method_line: str = BASE_DEFAULT_METHOD_LINE,
    maxcore_mb: int = BASE_DEFAULT_MAXCORE,
    nprocs: int = BASE_DEFAULT_NPROCS,
) -> dict[str, Any]:
    """Re-generate ground-state .inp files from initial .inp coordinates."""
    src = Path(source_root)
    dst = Path(target_root) if target_root else src
    if not src.is_dir():
        return {"success": False, "error": "优化基态根目录不存在"}
    written: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for folder in sorted((p for p in src.iterdir() if p.is_dir()), key=lambda p: p.name):
        preferred = folder / f"{folder.name}.inp"
        candidates = [preferred] if preferred.is_file() else sorted(folder.glob("*.inp"))
        if not candidates:
            skipped.append({"molecule": folder.name, "reason": "无初始 .inp"})
            continue
        try:
            coords, charge, mult = parse_inp_coordinates(candidates[0])
        except (OSError, ValueError) as exc:
            skipped.append({"molecule": folder.name, "reason": str(exc)})
            continue
        target_dir = dst / folder.name
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"{folder.name}.inp"
        target.write_text(
            build_base_inp_text(coords, method_line, maxcore_mb, nprocs, charge, mult),
            encoding="utf-8",
        )
        written.append({"molecule": folder.name, "path": str(target)})
    return {
        "success": True, "written": written, "skipped": skipped,
        "source_root": str(src), "target_root": str(dst),
    }
