"""Scan molecule folders for ORCA results (v1.28).

Read-only. Reuses ``output_parser`` so no value is guessed: a field stays
``None`` when the .out does not contain it. Excited-state wavelengths come
from the standard ORCA absorption table; when the parser's second column is
not a plausible nm value we fall back to converting the cm-1 column.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from ..runner import check_output_result
from .output_parser import (
    classify_output,
    parse_excited_states,
    parse_final_energy,
    parse_opt_converged,
    parse_scf_converged,
)

TAIL_BYTES = 512 * 1024  # final energy + absorption table live near the end

FIELDS = (
    "molecule", "energy_hartree", "opt_converged", "scf_converged",
    "state_count", "peak_wavelength_nm", "peak_osc", "out_path",
)


def read_out_tail(path: Path) -> str:
    """Return the tail of a .out without loading a huge file into memory."""
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        handle.seek(max(0, size - TAIL_BYTES))
        return handle.read().decode("utf-8", errors="replace")


def _wavelength_nm(state: dict[str, Any]) -> float | None:
    """Pick a plausible wavelength (nm) from one parsed excited-state row."""
    first, second = state.get("value_1"), state.get("value_2")
    if isinstance(second, (int, float)) and 50.0 <= float(second) <= 2000.0:
        return round(float(second), 2)
    if isinstance(first, (int, float)) and float(first) > 1000.0:
        return round(1.0e7 / float(first), 2)
    return None


def summarise_molecule(folder: Path) -> dict[str, Any]:
    """Build one result row for a molecule folder (never raises on bad data)."""
    name = folder.name
    out = folder / f"{name}.out"
    row: dict[str, Any] = {
        "molecule": name, "energy_hartree": None, "opt_converged": None,
        "scf_converged": None, "state_count": 0,
        "peak_wavelength_nm": None, "peak_osc": None,
        "out_path": str(out), "finished": "missing",
    }
    if not out.is_file() or out.stat().st_size == 0:
        return row

    try:
        text = read_out_tail(out)
    except OSError:
        row["finished"] = "unreadable"
        return row

    normal, converged = check_output_result(str(out))
    row["finished"] = "done" if normal else "failed"
    row["energy_hartree"] = parse_final_energy(text)
    row["scf_converged"] = parse_scf_converged(text)
    row["opt_converged"] = parse_opt_converged(text)
    if converged is not None and row["opt_converged"] is None:
        row["opt_converged"] = bool(converged)

    states = parse_excited_states(text)
    row["state_count"] = len(states)
    if states:
        strongest = max(
            states,
            key=lambda s: float(s.get("osc_strength") or 0.0),
        )
        row["peak_osc"] = strongest.get("osc_strength")
        row["peak_wavelength_nm"] = _wavelength_nm(strongest)
    return row


def scan_results(root: str | Path) -> dict[str, Any]:
    """Scan every direct molecule folder under root for .out results."""
    base = Path(root)
    if not root or not base.is_dir():
        return {"success": False, "error": "结果目录不存在", "rows": []}
    rows = [
        summarise_molecule(folder)
        for folder in sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name)
        if (folder / f"{folder.name}.out").is_file()
    ]
    return {"success": True, "root": str(base), "rows": rows, "count": len(rows)}


def rows_to_csv(rows: list[dict[str, Any]]) -> str:
    """Serialize result rows to CSV text (UTF-8 BOM added by the caller)."""
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(FIELDS), extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: ("" if row.get(key) is None else row.get(key)) for key in FIELDS})
    return stream.getvalue()
