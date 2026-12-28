"""Scan existing .inp files and build a duplicate-detection fingerprint set.

Only .inp files are read (never .xyz), matching the agreed scope. Each
fingerprint stores the canonical SMILES, element sequence and Cartesian
coordinates so callers can apply either the primary (SMILES) or secondary
(element sequence + 0.01 A coordinate match) duplicate rule.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

COORD_TOL = 0.01  # Angstrom, agreed in Q5/Q8


@dataclass
class MoleculeFingerprint:
    """One existing molecule parsed from a .inp file."""

    source: str
    name: str
    elements: tuple[str, ...]
    coordinates: tuple[tuple[float, float, float], ...]
    smiles: str = ""
    charge: int = 0
    multiplicity: int = 1
    problems: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "name": self.name,
            "formula": "".join(self.elements),
            "n_atoms": len(self.elements),
            "smiles": self.smiles,
            "charge": self.charge,
            "multiplicity": self.multiplicity,
            "problems": list(self.problems),
        }


_XYZ_HEADER = re.compile(r"^\s*\*\s*xyz\s+(-?\d+)\s+(\d+)\s*$", re.I)


def parse_inp_coordinates(text: str) -> tuple[tuple[str, ...], tuple[tuple[float, float, float], ...], int, int]:
    """Parse the last *xyz block from ORCA input text.

    Returns (elements, coordinates, charge, multiplicity). Raises ValueError
    when no valid block exists.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    start = -1
    charge, mult = 0, 1
    for i, line in enumerate(lines):
        match = _XYZ_HEADER.match(line)
        if match:
            start = i + 1
            charge, mult = int(match.group(1)), int(match.group(2))

    if start < 0:
        raise ValueError("no *xyz block")

    elements: list[str] = []
    coords: list[tuple[float, float, float]] = []
    for line in lines[start:]:
        stripped = line.strip()
        if not stripped or stripped.startswith("*"):
            if elements:
                break
            continue
        parts = stripped.split()
        if len(parts) < 4:
            continue
        try:
            xyz = (float(parts[1]), float(parts[2]), float(parts[3]))
        except ValueError:
            continue
        elements.append(parts[0])
        coords.append(xyz)

    if not elements or len(elements) != len(coords):
        raise ValueError("empty or malformed *xyz block")
    return tuple(elements), tuple(coords), charge, mult


def _smiles_from_geometry(
    elements: tuple[str, ...],
    coordinates: tuple[tuple[float, float, float], ...],
    charge: int,
) -> str:
    """Best-effort canonical SMILES from 3D coordinates via RDKit bond perception.

    Returns an empty string when RDKit cannot perceive bonds (e.g. unusual
    elements), in which case callers fall back to the coordinate rule.
    """
    try:
        from rdkit import Chem
        from rdkit.Chem import rdDetermineBonds

        mol = Chem.RWMol()
        for symbol in elements:
            mol.AddAtom(Chem.Atom(symbol))
        conf = Chem.Conformer(len(coordinates))
        for idx, (x, y, z) in enumerate(coordinates):
            conf.SetAtomPosition(idx, (x, y, z))
        mol.AddConformer(conf, assignId=True)
        rdDetermineBonds.DetermineBonds(mol, charge=charge)
        out = mol.GetMol()
        Chem.SanitizeMol(out)
        # Strip explicit hydrogens so the SMILES matches the generator's
        # implicit-H canonical form (candidate SMILES has no explicit [H]).
        out = Chem.RemoveHs(out)
        return Chem.MolToSmiles(out)
    except Exception:
        return ""


def fingerprint_from_inp(path: str | Path, with_smiles: bool = True) -> MoleculeFingerprint:
    """Build one fingerprint from an .inp file."""
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="replace")
    try:
        elements, coords, charge, mult = parse_inp_coordinates(text)
    except ValueError as e:
        return MoleculeFingerprint(
            source=str(p), name=p.stem, elements=(), coordinates=(),
            problems=[str(e)],
        )
    smiles = _smiles_from_geometry(elements, coords, charge) if with_smiles else ""
    return MoleculeFingerprint(
        source=str(p), name=p.stem, elements=elements, coordinates=coords,
        smiles=smiles, charge=charge, multiplicity=mult,
    )


def scan_directory(root: str | Path, with_smiles: bool = True) -> list[MoleculeFingerprint]:
    """Recursively scan a directory for .inp files (case-insensitive suffix)."""
    base = Path(root)
    if not base.is_dir():
        return []
    result: list[MoleculeFingerprint] = []
    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.suffix.lower() != ".inp":
            continue
        try:
            result.append(fingerprint_from_inp(path, with_smiles=with_smiles))
        except OSError:
            continue
    return result


def _coords_match(
    a: tuple[tuple[float, float, float], ...],
    b: tuple[tuple[float, float, float], ...],
    tol: float = COORD_TOL,
) -> bool:
    """Element-sequence + per-atom coordinate match (no atom reordering)."""
    if len(a) != len(b):
        return False
    return all(
        abs(x1 - x2) <= tol and abs(y1 - y2) <= tol and abs(z1 - z2) <= tol
        for (x1, y1, z1), (x2, y2, z2) in zip(a, b)
    )


def is_duplicate(
    candidate: MoleculeFingerprint,
    existing: list[MoleculeFingerprint],
    tol: float = COORD_TOL,
) -> tuple[bool, str]:
    """Check a candidate against existing fingerprints.

    Primary rule: canonical SMILES equality (when both are available).
    Secondary rule: same element sequence and coordinates within tol.
    Returns (is_duplicate, matched_source_or_reason).
    """
    for item in existing:
        if candidate.smiles and item.smiles and candidate.smiles == item.smiles:
            return True, f"SMILES={candidate.smiles} (exists: {item.source})"
        if candidate.elements == item.elements and _coords_match(
            candidate.coordinates, item.coordinates, tol
        ):
            return True, f"coordinates within {tol} A (exists: {item.source})"
    return False, ""
