"""Molecular-level ORCA features for the result summary page (v1.32).

Pure-stdlib port of two desktop scripts:
  * ``计算.ipynb``        -> TDDFT photophysics (9 columns)
  * ``全局特征.py``       -> global descriptors (HOMO/LUMO/gap, dipole, rot constants)

No pandas / torch / model files. Every field stays ``None`` when the source
``.out`` does not contain the required table, so the UI can show a dash
instead of guessing. Roots are all optional; a molecule is matched by the
same folder name across roots.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

# ------------------------- physical constants (from notebook) -------------------------
EPS0 = 8.8541878128e-12
H = 6.62607015e-34
HBAR = 1.054571817e-34
C = 299792458.0
CM_TO_J = 1.98630e-23
EV_TO_J = 1.602176634e-19
HARTREE_TO_EV = 27.2114
CM_TO_EV = 0.000123984
AU_TO_DEBYE = 2.541746
S_TO_US = 1e-6

GAP_A = 1e13
GAP_GAMMA = 5.0
KP_PHOS_TYPICAL = 10.0
KN_R_FLUOR = 1e6

TAIL_BYTES = 2 * 1024 * 1024  # all needed tables live near the end of a .out

# Column keys shared with the frontend (prefix avoids collisions with base scan).
PHOTO_COLS: tuple[tuple[str, str], ...] = (
    ("p_lambda_s1_nm", "λem(S1) (nm)"),
    ("p_lambda_t1_nm", "λem(T1) (nm)"),
    ("p_soc_cm", "⟨S|H_SO|T⟩ (cm⁻¹)"),
    ("p_mueff_debye", "μeff(T1) (Debye)"),
    ("p_kp_us", "kp (μs⁻¹)"),
    ("p_knr_us", "knr (μs⁻¹)"),
    ("p_phi_p", "Φp"),
    ("p_tau_p_ms", "τp (ms)"),
    ("p_phi_f", "Φf"),
    ("p_delta_est", "ΔEST (eV)"),
)
GLOBAL_COLS: tuple[tuple[str, str], ...] = (
    ("g_homo_ev", "HOMO (eV)"),
    ("g_lumo_ev", "LUMO (eV)"),
    ("g_gap_ev", "能隙 (eV)"),
    ("g_dipole_debye", "偶极矩 (Debye)"),
    ("g_dipole_x", "偶极 X"),
    ("g_dipole_y", "偶极 Y"),
    ("g_dipole_z", "偶极 Z"),
    ("g_rot_a", "转动常数 A (cm⁻¹)"),
    ("g_rot_b", "转动常数 B (cm⁻¹)"),
    ("g_rot_c", "转动常数 C (cm⁻¹)"),
)


def read_out_text(path: Path) -> str:
    """Read the tail of a .out as text; never raise on bad data."""
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        handle.seek(max(0, size - TAIL_BYTES))
        return handle.read().decode("utf-8", errors="replace")


def molecule_out(root: str | Path | None, name: str) -> Path | None:
    """Return root/name/name.out when the optional root is set and the file exists."""
    if not root:
        return None
    out = Path(root) / name / f"{name}.out"
    return out if out.is_file() and out.stat().st_size > 0 else None


def parse_emission_energy_and_oscillator(text: str) -> tuple[float | None, float | None, float | None]:
    """First row of the last ABSORPTION SPECTRUM table -> (eV, fosc, |mu| Debye)."""
    section = re.search(r"ABSORPTION SPECTRUM.*?(?=\n\n|\Z)", text, re.IGNORECASE | re.DOTALL)
    if not section:
        return None, None, None
    pattern = r"^\s*1\s+([\d.]+)\s+([\d.]+)\s+([\d.Ee+-]+)\s+([\d.]+)\s+([\d.Ee+-]+)\s+([\d.Ee+-]+)\s+([\d.Ee+-]+)\s*$"
    for line in section.group(0).split("\n"):
        match = re.match(pattern, line.strip())
        if not match:
            continue
        try:
            energy_cm = float(match.group(1))
            energy_ev = energy_cm * CM_TO_EV
            f_osc = float(match.group(3))
            tx, ty, tz = (float(match.group(i)) for i in (5, 6, 7))
            return energy_ev, f_osc, math.sqrt(tx * tx + ty * ty + tz * tz)
        except (ValueError, IndexError):
            continue
    return None, None, None


def parse_soc_pair(text: str, t_state: int, s_state: int) -> float | None:
    """Magnitude of (T,S) row in the SOCME table; S=0 is S0, S=1 is S1."""
    section = re.search(r"CALCULATED SOCME BETWEEN TRIPLETS AND SINGLETS.*?(?=\n\n|\Z)", text, re.IGNORECASE | re.DOTALL)
    if not section:
        return None
    # v1.35: real ORCA prints a space before the closing parenthesis, e.g.
    # "(   0.00 ,   -0.38 )"; the old pattern required "(0.00,-0.38)".
    pattern = (
        r"^\s*%d\s+%d\s+\(\s*([\d.-]+)\s*,\s*([\d.-]+)\s*\)\s+"
        r"\(\s*([\d.-]+)\s*,\s*([\d.-]+)\s*\)\s+"
        r"\(\s*([\d.-]+)\s*,\s*([\d.-]+)\s*\)" % (t_state, s_state)
    )
    for line in section.group(0).split("\n"):
        match = re.match(pattern, line.strip())
        if not match:
            continue
        try:
            values = [float(match.group(i)) for i in range(1, 7)]
            return math.sqrt(sum(v * v for v in values))
        except ValueError:
            continue
    return None


def _mueff(soc_cm: float | None, mu_s1_debye: float | None, delta_eV: float | None) -> float | None:
    if soc_cm is None or mu_s1_debye is None or delta_eV is None or abs(delta_eV) < 0.001:
        return None
    soc_hartree = soc_cm * 4.556335e-6
    delta_hartree = delta_eV / HARTREE_TO_EV
    mu_s1_au = mu_s1_debye * 0.393430
    return (soc_hartree / delta_hartree) * mu_s1_au


def _kr(mu_au: float | None, energy_eV: float | None) -> float | None:
    if mu_au is None or energy_eV is None:
        return None
    energy_J = energy_eV * EV_TO_J
    mu_SI = mu_au * 8.47835326e-30
    numerator = energy_J ** 3 * mu_SI ** 2
    denominator = 3 * math.pi * EPS0 * (HBAR ** 4) * (C ** 3)
    return float(numerator / denominator)


def _knr_gap_law(energy_eV: float | None) -> float | None:
    if energy_eV is None:
        return None
    return float(GAP_A * math.exp(-GAP_GAMMA * energy_eV))


def photophysics(name: str, s1_root: str = "", t1_root: str = "", soc_root: str = "") -> dict[str, Any]:
    """Compute the 10 photophysical fields for one molecule, all optional."""
    out: dict[str, Any] = {key: None for key, _ in PHOTO_COLS}
    e_s1 = f_s1 = mu_s1 = None

    s1_file = molecule_out(s1_root, name)
    if s1_file is not None:
        e_s1, f_s1, mu_s1 = parse_emission_energy_and_oscillator(read_out_text(s1_file))
        if e_s1:
            out["p_lambda_s1_nm"] = 1239.841984 / e_s1
        if e_s1 and mu_s1:
            kr_s1 = _kr(mu_s1 * 0.393430, e_s1)
            if kr_s1 is not None:
                out["p_phi_f"] = kr_s1 / (kr_s1 + KN_R_FLUOR)

    e_t1 = None
    t1_file = molecule_out(t1_root, name)
    if t1_file is not None:
        e_t1, _, _ = parse_emission_energy_and_oscillator(read_out_text(t1_file))
        if e_t1:
            out["p_lambda_t1_nm"] = 1239.841984 / e_t1

    soc_file = molecule_out(soc_root, name)
    soc_cm = parse_soc_pair(read_out_text(soc_file), 1, 0) if soc_file is not None else None
    out["p_soc_cm"] = soc_cm

    delta_est = (e_s1 - e_t1) if (e_s1 is not None and e_t1 is not None) else None
    out["p_delta_est"] = delta_est

    # v1.35: the denominator of the spin-mixing coefficient is the S1-T1
    # gap, not the absolute T1 emission energy.
    mu_eff = _mueff(soc_cm, mu_s1, delta_est)
    if mu_eff:
        out["p_mueff_debye"] = mu_eff * AU_TO_DEBYE

    knr_s = _knr_gap_law(e_t1)
    # Only emit the phosphorescence group when a T1 emission actually exists;
    # a molecule with no matched files must stay blank rather than show a
    # constant model value (no guessing).
    if e_t1 is not None and KP_PHOS_TYPICAL:
        out["p_kp_us"] = KP_PHOS_TYPICAL * S_TO_US
    if knr_s is not None:
        out["p_knr_us"] = knr_s * S_TO_US
        total = KP_PHOS_TYPICAL + knr_s
        out["p_phi_p"] = KP_PHOS_TYPICAL / total if total > 0 else 0.0
        out["p_tau_p_ms"] = (1.0 / total * 1e3) if total > 0 else None
    return out


def extract_homo_lumo(content: str) -> tuple[float | None, float | None]:
    starts = [m.start() for m in re.finditer(r"ORBITAL ENERGIES", content, re.IGNORECASE)]
    if not starts:
        return None, None
    section = content[starts[-1]:starts[-1] + 10000]
    occupied: list[float] = []
    unoccupied: list[float] = []
    in_table = False
    for raw in section.strip().split("\n"):
        line = raw.strip()
        if not line:
            continue
        if "NO" in line and "OCC" in line and "E(Eh)" in line:
            in_table = True
            continue
        if in_table and any(key in line.upper() for key in ("****", "----", "DIPOLE")):
            break
        if in_table:
            parts = line.split()
            if len(parts) >= 4:
                try:
                    occ = float(parts[1])
                    energy_ev = float(parts[3])
                except ValueError:
                    continue
                (occupied if occ > 0.5 else unoccupied).append(energy_ev)
    return (occupied[-1] if occupied else None), (unoccupied[0] if unoccupied else None)


def extract_dipole(content: str) -> tuple[float | None, dict[str, float] | None]:
    # Anchor to the ORCA section header, not "Total Dipole Moment" inside the block.
    starts = [m.start() for m in re.finditer(r"(?m)^\s*DIPOLE MOMENT\s*$", content, re.IGNORECASE)]
    if not starts:
        return None, None
    section = content[starts[-1]:starts[-1] + 500]
    total = None
    match = re.search(r"Magnitude\s*\(Debye\)\s*:\s*([-\d.]+)", section, re.IGNORECASE)
    if match:
        total = float(match.group(1))
    comps = None
    for pattern in (
        r"Total Dipole Moment\s*:\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)",
        r"Dipole Moment\s*:\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)",
    ):
        match = re.search(pattern, section)
        if match:
            comps = {"x": float(match.group(1)), "y": float(match.group(2)), "z": float(match.group(3))}
            break
    return total, comps


def extract_rotational(content: str) -> tuple[float | None, float | None, float | None]:
    starts = [m.start() for m in re.finditer(r"Rotational constants in cm-1:", content, re.IGNORECASE)]
    if not starts:
        return None, None, None
    section = content[starts[-1]:starts[-1] + 200]
    match = re.search(r"Rotational constants in cm-1:\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", section, re.IGNORECASE)
    if not match:
        return None, None, None
    return float(match.group(1)), float(match.group(2)), float(match.group(3))


def global_descriptors(name: str, global_root: str = "") -> dict[str, Any]:
    """Compute the 10 global descriptor fields for one molecule, all optional."""
    out: dict[str, Any] = {key: None for key, _ in GLOBAL_COLS}
    out_file = molecule_out(global_root, name)
    if out_file is None:
        return out
    text = read_out_text(out_file)
    homo, lumo = extract_homo_lumo(text)
    out["g_homo_ev"] = homo
    out["g_lumo_ev"] = lumo
    if homo is not None and lumo is not None:
        out["g_gap_ev"] = lumo - homo
    dipole, comps = extract_dipole(text)
    out["g_dipole_debye"] = dipole
    if comps:
        out["g_dipole_x"] = comps["x"]
        out["g_dipole_y"] = comps["y"]
        out["g_dipole_z"] = comps["z"]
    rot_a, rot_b, rot_c = extract_rotational(text)
    out["g_rot_a"], out["g_rot_b"], out["g_rot_c"] = rot_a, rot_b, rot_c
    return out


def enrich_rows(
    rows: list[dict[str, Any]],
    s1_root: str = "",
    t1_root: str = "",
    soc_root: str = "",
    global_root: str = "",
) -> dict[str, Any]:
    """Attach optional feature fields to existing result rows in place."""
    active = {
        "photo": bool(s1_root or t1_root or soc_root),
        "global": bool(global_root),
    }
    active_cols: list[str] = []
    if active["photo"]:
        active_cols.extend(key for key, _ in PHOTO_COLS)
    if active["global"]:
        active_cols.extend(key for key, _ in GLOBAL_COLS)
    for row in rows:
        name = str(row.get("molecule") or "")
        if active["photo"]:
            row.update(photophysics(name, s1_root, t1_root, soc_root))
        if active["global"]:
            row.update(global_descriptors(name, global_root))
        for key in active_cols:
            value = row.get(key)
            if isinstance(value, float) and not math.isfinite(value):
                row[key] = None
    return {
        "active": active,
        "columns": {
            "photo": [[key, label] for key, label in PHOTO_COLS] if active["photo"] else [],
            "global": [[key, label] for key, label in GLOBAL_COLS] if active["global"] else [],
        },
    }
