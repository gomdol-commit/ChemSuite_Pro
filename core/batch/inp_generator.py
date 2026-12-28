"""ORCA input generation and geometry hand-off between stages."""

from __future__ import annotations

from pathlib import Path

from .models import StageSpec

_ANGSTROEM_MARKER = "CARTESIAN COORDINATES (ANGSTROEM)"


def extract_final_xyz(out_text: str) -> str | None:
    """Extract the last Cartesian-coordinate block from an ORCA .out file.

    ORCA prints this block several times during an optimisation. The last
    occurrence is the final geometry, which is what the next stage needs.
    Returns None when no valid block is found.
    """
    lines = out_text.splitlines()
    blocks: list[str] = []
    i = 0

    while i < len(lines):
        if _ANGSTROEM_MARKER not in lines[i]:
            i += 1
            continue

        j = i + 1
        while j < len(lines) and (not lines[j].strip() or set(lines[j].strip()) <= set("-=")):
            j += 1

        coords: list[str] = []
        while j < len(lines) and lines[j].strip():
            parts = lines[j].split()
            if len(parts) < 4:
                break
            try:
                x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
            except ValueError:
                break
            coords.append(f"{parts[0]:>2s} {x:>14.8f} {y:>14.8f} {z:>14.8f}")
            j += 1

        if coords:
            blocks.append("\n".join(coords))
        i = max(j, i + 1)

    return blocks[-1] if blocks else None


def build_inp(
    geometry_xyz: str,
    stage: StageSpec,
    guess_gbw: str | None = None,
    maxcore_mb: int = 2000,
    nprocs: int = 1,
) -> str:
    """Build one ORCA input file from a geometry and a stage template."""
    if not geometry_xyz.strip():
        raise ValueError("Empty geometry supplied to build_inp.")

    parts: list[str] = []
    if stage.keywords:
        parts.append("! " + " ".join(stage.keywords))
    if maxcore_mb > 0:
        parts.append(f"%maxcore {int(maxcore_mb)}")
    if nprocs > 1:
        parts.append(f"%pal\n  nprocs {int(nprocs)}\nend")
    if guess_gbw:
        parts.append(f'%moinp "{guess_gbw}"')
    parts.extend(stage.blocks)
    parts.append(f"* xyz {stage.charge} {stage.multiplicity}")
    parts.append(geometry_xyz.strip("\n"))
    parts.append("*")
    return "\n".join(parts) + "\n"


def write_inp(path: str | Path, content: str, overwrite: bool = False) -> Path:
    """Write an input file without silently clobbering an existing one."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not overwrite:
        raise FileExistsError(f"Refusing to overwrite existing input: {target}")
    target.write_text(content, encoding="utf-8")
    return target


def stage_workdir(batch_root: str, molecule_id: str, stage_key: str) -> Path:
    """Deterministic directory layout: <batch root>/<molecule>/<stage>/."""
    return Path(batch_root) / molecule_id / stage_key


def prepare_stage_input(
    batch_root: str,
    molecule_id: str,
    initial_xyz: str,
    stage: StageSpec,
    upstream_out_text: str | None = None,
    upstream_gbw: str | None = None,
    maxcore_mb: int = 2000,
    nprocs: int = 1,
    overwrite: bool = False,
) -> tuple[Path, str]:
    """Prepare one full stage: resolve geometry, guess, then write .inp.

    Returns (inp_path, geometry_used). The caller records both on the Job.
    """
    geometry = initial_xyz
    if stage.geometry_from is not None:
        if upstream_out_text is None:
            raise ValueError(
                f"Stage '{stage.key}' needs geometry from '{stage.geometry_from}', "
                "but no upstream output was supplied."
            )
        extracted = extract_final_xyz(upstream_out_text)
        if extracted is None:
            raise ValueError(
                f"No Cartesian coordinates found in upstream output for stage '{stage.key}'."
            )
        geometry = extracted

    guess = upstream_gbw if stage.guess_from else None
    if stage.guess_from and not guess:
        raise ValueError(
            f"Stage '{stage.key}' needs a .gbw guess from '{stage.guess_from}'."
        )

    workdir = stage_workdir(batch_root, molecule_id, stage.key)
    inp_path = workdir / f"{molecule_id}_{stage.key}.inp"
    content = build_inp(geometry, stage, guess, maxcore_mb, nprocs)
    write_inp(inp_path, content, overwrite)
    return inp_path, geometry
