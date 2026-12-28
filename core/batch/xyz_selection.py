"""Shared helper for picking a usable coordinate .xyz file.

ORCA writes optimization trajectories as ``*_trj.xyz``. Those files contain
many frames and must never be mistaken for the single-geometry coordinate
file when generating stage inputs or previewing molecule folders.
"""

from __future__ import annotations

from pathlib import Path


def candidate_xyz_files(folder: str | Path, name: str | None = None) -> list[Path]:
    """Return sorted .xyz files with ORCA trajectory files excluded.

    When ``name`` is provided the canonical ``<name>.xyz`` is placed first
    (matching the existing pipeline/cleanup preference) when it exists.
    """
    base = Path(folder)
    preferred = base / f"{name}.xyz" if name else None
    others = sorted(
        p for p in base.glob("*.xyz")
        if "_trj" not in p.stem and (preferred is None or p != preferred)
    )
    if preferred is not None and preferred.is_file():
        return [preferred] + others
    return others


def first_xyz(folder: str | Path, name: str | None = None) -> Path | None:
    """Return the first usable coordinate file, or None."""
    files = candidate_xyz_files(folder, name)
    return files[0] if files else None
