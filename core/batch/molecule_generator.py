"""De novo molecule generation with hard constraints, powered by RDKit.

Pipeline: rule-based SMILES/graph assembly -> RDKit sanitisation ->
ETKDG 3D embedding -> MMFF94/UFF relaxation -> Hill-formula naming ->
duplicate filtering -> ORCA .inp generation.

No external model download and no FLAME dependency (agreed in Q7/Q14).
"""

from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

try:
    from rdkit import Chem
    from rdkit.Chem import AllChem
    RDKIT_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only when RDKit missing
    Chem = None  # type: ignore[assignment]
    AllChem = None  # type: ignore[assignment]
    RDKIT_AVAILABLE = False

# Supported valence caps for graph assembly. Elements outside this map fall
# back to 4; exotic elements are still rejected by RDKit sanitisation.
_VALENCE = {
    5: 3, 6: 4, 7: 3, 8: 2, 9: 1,
    14: 4, 15: 3, 16: 2, 17: 1, 35: 1, 53: 1,
}
_ALLOWED_ELEMENTS = ["C", "N", "O", "F", "P", "S", "Si", "B", "Cl", "Br", "I", "H"]
_AROMATIC_ELEMENT = "C"


@dataclass
class GenerationConstraints:
    """Hard constraints supplied by the UI."""

    elements: list[str] = field(default_factory=lambda: ["C", "N", "O"])
    atom_min: int = 5
    atom_max: int = 20
    ring_min: int = 0
    ring_max: int = 1
    count: int = 10
    seed: int = 42
    max_attempts: int = 400

    def validate(self) -> tuple[bool, str]:
        if not self.elements:
            return False, "请至少选择一种元素"
        bad = [e for e in self.elements if e not in _ALLOWED_ELEMENTS]
        if bad:
            return False, f"不支持的元素：{', '.join(bad)}"
        if self.atom_min < 1 or self.atom_max < self.atom_min:
            return False, "原子数范围无效"
        if self.ring_min < 0 or self.ring_max < self.ring_min:
            return False, "苯环数范围无效"
        if 6 * self.ring_min > self.atom_max:
            return False, "苯环过多：6×环数 超过原子数上限"
        if self.count < 1 or self.count > 500:
            return False, "生成数量需在 1–500 之间"
        if self.ring_max > 0 and _AROMATIC_ELEMENT not in self.elements:
            return False, "生成苯环需要元素池中包含 C"
        return True, ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "elements": list(self.elements),
            "atom_min": self.atom_min,
            "atom_max": self.atom_max,
            "ring_min": self.ring_min,
            "ring_max": self.ring_max,
            "count": self.count,
            "seed": self.seed,
        }


@dataclass
class GeneratedMolecule:
    """One accepted molecule with its 3D geometry."""

    name: str
    smiles: str
    formula: str
    n_atoms: int
    n_rings: int
    seed: int
    coordinates: str
    charge: int = 0
    multiplicity: int = 1

    def fingerprint(self) -> Any:
        """Create a fingerprint compatible with molecule_scan.is_duplicate."""
        from .molecule_scan import MoleculeFingerprint

        elements, coords = [], []
        for line in self.coordinates.splitlines():
            parts = line.split()
            if len(parts) >= 4:
                elements.append(parts[0])
                coords.append((float(parts[1]), float(parts[2]), float(parts[3])))
        return MoleculeFingerprint(
            source=self.name, name=self.name,
            elements=tuple(elements), coordinates=tuple(coords),
            smiles=self.smiles, charge=self.charge, multiplicity=self.multiplicity,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "smiles": self.smiles, "formula": self.formula,
            "n_atoms": self.n_atoms, "n_rings": self.n_rings, "seed": self.seed,
            "charge": self.charge, "multiplicity": self.multiplicity,
        }


def hill_formula(elements: Iterable[str]) -> str:
    """Hill notation matching the user's C1H3FOP2Si.inp naming.

    C first, H second (when C present), remaining elements alphabetically.
    C and H always carry their count (even 1); other elements omit the count
    when it is 1. E.g. C1 H3 F O P2 Si -> "C1H3FOP2Si".
    """
    counts: dict[str, int] = {}
    for symbol in elements:
        counts[symbol] = counts.get(symbol, 0) + 1
    parts: list[str] = []

    def fmt(symbol: str, count: int, always_show: bool = False) -> str:
        if always_show or count > 1:
            return f"{symbol}{count}"
        return symbol

    if "C" in counts:
        parts.append(fmt("C", counts.pop("C"), always_show=True))
        if "H" in counts:
            parts.append(fmt("H", counts.pop("H"), always_show=True))
    for symbol in sorted(counts):
        parts.append(fmt(symbol, counts[symbol]))
    return "".join(parts)


def _remaining_valence(atom: Any) -> float:
    cap = float(_VALENCE.get(atom.GetAtomicNum(), 4))
    used = 0.0
    for bond in atom.GetBonds():
        if bond.GetBondType() == Chem.BondType.AROMATIC:
            used += 1.5
        else:
            used += bond.GetBondTypeAsDouble()
    return cap - used


def _assemble_graph(constraints: GenerationConstraints, rng: random.Random) -> Any:
    """Grow a molecule graph: insert benzene rings, then attach atoms."""
    n_atoms = rng.randint(constraints.atom_min, constraints.atom_max)
    max_rings = min(constraints.ring_max, n_atoms // 6)
    n_rings = rng.randint(constraints.ring_min, max_rings)

    rw = Chem.RWMol()
    # Insert isolated benzene rings (6 aromatic carbons each).
    for _ in range(n_rings):
        indices = [rw.AddAtom(Chem.Atom(6)) for _ in range(6)]
        for i in range(6):
            rw.AddBond(indices[i], indices[(i + 1) % 6], Chem.BondType.AROMATIC)

    elements_pool = [e for e in constraints.elements if e != "H"]
    remaining = n_atoms - 6 * n_rings
    for _ in range(remaining):
        hosts = [
            atom.GetIdx() for atom in rw.GetAtoms()
            if _remaining_valence(atom) >= 1.0
        ]
        if not hosts:
            break
        host = rng.choice(hosts)
        symbol = rng.choice(elements_pool)
        new_idx = rw.AddAtom(Chem.Atom(symbol))
        rw.AddBond(host, new_idx, Chem.BondType.SINGLE)

    mol = rw.GetMol()
    Chem.SanitizeMol(mol)
    return mol, n_rings


def _aromatic_ring_count(mol: Any) -> int:
    count = 0
    for ring in mol.GetRingInfo().AtomRings():
        if len(ring) == 6 and all(mol.GetAtomWithIdx(i).GetIsAromatic() for i in ring):
            count += 1
    return count


def _embed_3d(mol: Any, seed: int) -> str | None:
    """ETKDG embed + force-field relaxation; return formatted coordinates."""
    try:
        mol_h = Chem.AddHs(mol)
        params = AllChem.ETKDGv3()
        params.randomSeed = seed
        if AllChem.EmbedMolecule(mol_h, params) != 0:
            return None
        try:
            AllChem.MMFFOptimizeMolecule(mol_h, maxIters=200)
        except Exception:
            try:
                AllChem.UFFOptimizeMolecule(mol_h, maxIters=200)
            except Exception:
                pass
        conf = mol_h.GetConformer()
        lines: list[str] = []
        for atom in mol_h.GetAtoms():
            pos = conf.GetAtomPosition(atom.GetIdx())
            lines.append(
                f"{atom.GetSymbol():>2s} {pos.x:>14.8f} {pos.y:>14.8f} {pos.z:>14.8f}"
            )
        return "\n".join(lines)
    except Exception:
        return None


def _canonical(mol: Any) -> str:
    try:
        return Chem.MolToSmiles(mol)
    except Exception:
        return ""


def generate_molecules(
    constraints: GenerationConstraints,
    existing: list[Any] | None = None,
    charge: int = 0,
    multiplicity: int = 1,
) -> tuple[list[GeneratedMolecule], list[str]]:
    """Generate molecules satisfying all hard constraints.

    Returns (molecules, problems). Duplicate filtering uses canonical SMILES
    first and the element+coordinate 0.01 A rule as a fallback.
    """
    if not RDKIT_AVAILABLE:
        return [], ["RDKit 未安装：分子生成功能不可用"]
    ok, error = constraints.validate()
    if not ok:
        return [], [error]

    from .molecule_scan import is_duplicate

    existing = existing or []
    rng = random.Random(constraints.seed)
    results: list[GeneratedMolecule] = []
    seen_smiles: set[str] = set()
    used_names: set[str] = set()
    problems: list[str] = []
    attempts = 0

    while len(results) < constraints.count and attempts < constraints.max_attempts:
        attempts += 1
        try:
            mol, n_rings = _assemble_graph(constraints, rng)
        except Exception:
            continue

        n_atoms = mol.GetNumAtoms()
        if not (constraints.atom_min <= n_atoms <= constraints.atom_max):
            continue
        if not (constraints.ring_min <= n_rings <= constraints.ring_max):
            continue
        symbols = {atom.GetSymbol() for atom in mol.GetAtoms()}
        if not symbols.issubset(set(constraints.elements)):
            continue

        smiles = _canonical(mol)
        if not smiles or smiles in seen_smiles:
            continue

        coords = _embed_3d(mol, constraints.seed + attempts)
        if not coords:
            continue

        base = hill_formula(atom.GetSymbol() for atom in mol.GetAtoms())
        name = base
        suffix = 1
        while name in used_names:
            name = f"{base}_{suffix}"
            suffix += 1

        candidate = GeneratedMolecule(
            name=name, smiles=smiles, formula=base,
            n_atoms=n_atoms, n_rings=n_rings,
            seed=constraints.seed + attempts, coordinates=coords,
            charge=charge, multiplicity=multiplicity,
        )
        duplicate, reason = is_duplicate(candidate.fingerprint(), existing)
        if duplicate:
            problems.append(f"跳过重复分子 {base}: {reason}")
            continue

        seen_smiles.add(smiles)
        used_names.add(name)
        existing.append(candidate.fingerprint())
        results.append(candidate)

    if len(results) < constraints.count:
        problems.append(
            f"尝试 {attempts} 次后仅生成 {len(results)}/{constraints.count} 个分子，"
            "可放宽原子数/苯环数范围或增加元素池"
        )
    return results, problems


def build_inp_text(
    mol: GeneratedMolecule,
    method_line: str,
    maxcore_mb: int = 2000,
    nprocs: int = 1,
) -> str:
    """Build an ORCA .inp matching the user's Desktop/优化基态.inp layout."""
    lines = [method_line.strip()]
    if maxcore_mb > 0:
        lines.append(f"%maxcore {int(maxcore_mb)}")
    if nprocs > 1:
        lines.append(f"%pal\n  nprocs {int(nprocs)}\nend")
    lines.append(f"* xyz {mol.charge} {mol.multiplicity}")
    lines.append(mol.coordinates.strip("\n"))
    lines.append("*")
    return "\n".join(lines) + "\n"


def write_generated_batch(
    root: str | Path,
    molecules: list[GeneratedMolecule],
    method_line: str,
    constraints: GenerationConstraints,
    maxcore_mb: int = 2000,
    nprocs: int = 1,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Write <root>/<name>/<name>.inp for each molecule plus a manifest JSON."""
    base = Path(root)
    written: list[dict[str, Any]] = []
    skipped: list[str] = []
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"success": False, "error": str(e), "written": [], "skipped": []}

    for mol in molecules:
        target = base / mol.name / f"{mol.name}.inp"
        if target.exists() and not overwrite:
            skipped.append(f"{mol.name}: 文件已存在，跳过")
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                build_inp_text(mol, method_line, maxcore_mb, nprocs), encoding="utf-8"
            )
            written.append({
                "name": mol.name, "path": str(target),
                "smiles": mol.smiles, "formula": mol.formula,
                "n_atoms": mol.n_atoms, "n_rings": mol.n_rings,
            })
        except OSError as e:
            skipped.append(f"{mol.name}: {e}")

    manifest = {
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "generator": "RDKit rule assembly (ETKDGv3 + MMFF94)",
        "rdkit_version": __import__("rdkit").__version__ if RDKIT_AVAILABLE else "not installed",
        "method_line": method_line,
        "maxcore_mb": maxcore_mb,
        "nprocs": nprocs,
        "constraints": constraints.to_dict(),
        "molecules": written,
    }
    manifest_path = base / "generated_molecules.json"
    try:
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        manifest_path = None

    return {
        "success": bool(written) or not molecules,
        "root": str(base),
        "written": written,
        "skipped": skipped,
        "manifest": str(manifest_path) if manifest_path else "",
    }


def topology_summary(count: int, rings: int) -> dict[str, Any]:
    """Small helper used by the UI status line."""
    return {"generated": count, "benzene_rings": rings}
