"""Version-aware ORCA method/basis presets and editable JSON tables.

The tables are intentionally conservative: only combinations that are known
to be accepted by both ORCA 6.x and 7.x are listed. Users can edit the JSON
file to match their own installation.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# The user's own ground-state optimisation line (Desktop/优化基态.inp).
# v1.68: COSX26 added (free ORCA 7 COSX speedup; same approximation/basis).
DEFAULT_METHOD_LINE = (
    "! wB97X-D3 def2-TZVPP def2/J def2-TZVPP/C "
    "RIJCOSX tightSCF opt noautostart miniprint nopop"
)

# v1: built-in tables. Version key is matched by major version from detection.
BUILTIN_TABLES: dict[str, dict[str, Any]] = {
    "6": {
        "functionals": [
            "B3LYP", "B3LYP-D3BJ", "PBE0", "wB97X-D3", "M06-2X",
            "PBE", "BP86", "TPSS", "r2SCAN", "wB97X-V", "B97M-V",
            "HF", "MP2", "CCSD", "CCSD(T)",
        ],
        "basis_sets": [
            "def2-SVP", "def2-TZVP", "def2-TZVPP", "def2-QZVP",
            "def2-SV(P)", "def2-TZVPPD", "6-31G(d)", "6-311+G(d,p)",
            "aug-cc-pVDZ", "aug-cc-pVTZ", "cc-pVDZ", "cc-pVTZ",
        ],
        "auxiliaries": ["def2/J", "def2-TZVPP/C", "def2/JK", "RIJCOSX", "RIJ", "def2/J aux"],
        "flags": ["tightSCF", "opt", "freq", "noautostart", "miniprint", "nopop", "UHF", "UKS"],
    },
    "7": {
        "functionals": [
            "B3LYP", "B3LYP-D3BJ", "PBE0", "wB97X-D3", "M06-2X",
            "PBE", "BP86", "TPSS", "r2SCAN", "wB97X-V", "B97M-V",
            "HF", "MP2", "CCSD", "CCSD(T)",
        ],
        "basis_sets": [
            "def2-SVP", "def2-TZVP", "def2-TZVPP", "def2-QZVP",
            "def2-SV(P)", "def2-TZVPPD", "6-31G(d)", "6-311+G(d,p)",
            "aug-cc-pVDZ", "aug-cc-pVTZ", "cc-pVDZ", "cc-pVTZ",
        ],
        "auxiliaries": ["def2/J", "def2-TZVPP/C", "def2/JK", "RIJCOSX", "RIJ", "def2/J aux"],
        # v1.68: COSX26 = optional faster semi-numerical exchange in ORCA 7.
        # Same approximation/basis as standard COSX; gradients/Hessians auto-fall back.
        "flags": ["tightSCF", "opt", "freq", "noautostart", "miniprint", "nopop",
                  "UHF", "UKS", "COSX26"],
        # v1.68: official ORCA 7.0 manual §2.26 verified. GPU acceleration is
        # Linux-only with NVIDIA + cuEST 0.3.0+, and only for RIJK (not RIJCOSX).
        # Range-separated hybrids (wB97X-D3) give WRONG energies with UseGPU true.
        # This app runs on Windows, so no GPU keyword is offered/inserted.
        "gpu_note": (
            "ORCA 7 GPU acceleration is Linux-only (NVIDIA + cuEST), RIJK only; "
            "not available on Windows. Range-separated hybrids give wrong energies "
            "with UseGPU. Calculations here always use CPU."
        ),
    },
}

METHOD_PRESET_FIELDS = ("functionals", "basis_sets", "auxiliaries", "flags")


def _normalise_version(version: str | None) -> str:
    """Return '6' / '7' / '' from a version string such as '6.0.1'."""
    if not version:
        return ""
    text = str(version).strip()
    if text.lower() in ("unknown", "n/a", ""):
        return ""
    for part in text.replace("-", ".").split("."):
        if part.isdigit():
            major = int(part)
            if major in (6, 7):
                return str(major)
            return ""
    return ""


def _all_union() -> dict[str, Any]:
    """Union of all built-in tables, used when version is unknown."""
    merged: dict[str, Any] = {}
    for key in METHOD_PRESET_FIELDS:
        seen: list[str] = []
        for table in BUILTIN_TABLES.values():
            for item in table.get(key, []):
                if item not in seen:
                    seen.append(item)
        merged[key] = seen
    return merged


def load_preset_tables(path: str | Path | None = None) -> dict[str, Any]:
    """Load editable tables from JSON, falling back to built-ins.

    JSON format: {"6": {...}, "7": {...}, "method_line": "..."}
    A partial file is merged over the built-ins so upgrades stay safe.
    """
    tables: dict[str, Any] = {
        "6": dict(BUILTIN_TABLES["6"]),
        "7": dict(BUILTIN_TABLES["7"]),
        "method_line": DEFAULT_METHOD_LINE,
    }
    if path:
        p = Path(path)
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    for key in ("6", "7"):
                        if isinstance(data.get(key), dict):
                            for field in METHOD_PRESET_FIELDS:
                                if isinstance(data[key].get(field), list):
                                    tables[key][field] = list(data[key][field])
                            if "gpu_note" in data[key]:
                                tables[key]["gpu_note"] = data[key]["gpu_note"]
                    if isinstance(data.get("method_line"), str) and data["method_line"].strip():
                        tables["method_line"] = data["method_line"]
            except (OSError, ValueError):
                pass
    return tables


def save_preset_tables(path: str | Path, tables: dict[str, Any]) -> tuple[bool, str]:
    """Persist user-edited tables. Returns (success, error)."""
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(tables, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return True, ""
    except OSError as e:
        return False, str(e)


def presets_for_version(tables: dict[str, Any], version: str | None) -> dict[str, Any]:
    """Return the list table for a version; unknown -> union of all tables."""
    major = _normalise_version(version)
    if major and major in tables:
        result = {field: list(tables[major].get(field, [])) for field in METHOD_PRESET_FIELDS}
        result["version"] = major
        result["gpu_note"] = tables[major].get("gpu_note", "")
        return result
    result = _all_union()
    result["version"] = ""
    result["gpu_note"] = "Version unknown: showing the union of all built-in lists."
    return result


def build_method_line(selection: dict[str, Any]) -> str:
    """Build one ORCA keyword line from structured selections.

    selection keys: functional, basis, auxiliaries (list), flags (list),
    charge (int), multiplicity (int), maxcore (int), nprocs (int).
    The charge/multiplicity/maxcore/nprocs are emitted as separate blocks, not
    part of the keyword line, matching the user's existing .inp layout.
    """
    tokens: list[str] = []
    functional = str(selection.get("functional", "")).strip()
    basis = str(selection.get("basis", "")).strip()
    if functional:
        tokens.append(functional)
    if basis:
        tokens.append(basis)
    for aux in selection.get("auxiliaries", []) or []:
        if str(aux).strip():
            tokens.append(str(aux).strip())
    for flag in selection.get("flags", []) or []:
        if str(flag).strip():
            tokens.append(str(flag).strip())
    return "! " + " ".join(tokens) if tokens else ""
