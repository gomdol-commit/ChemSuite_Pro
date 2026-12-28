"""Lightweight parsers for ORCA .out files.

These are intentionally dependency-free and conservative: a missing value
returns None rather than a guessed number.
"""

from __future__ import annotations

import re
from typing import Any

_FINAL_ENERGY = re.compile(r"FINAL SINGLE POINT ENERGY\s+(-?\d+\.\d+)")
# v1.35: real ORCA writes 8 columns (state, cm-1, nm, fosc, T2, TX, TY, TZ).
# The first four are required; any trailing columns are accepted so both the
# legacy 4-column synthetic tables and genuine output parse identically.
_STATE_ROW = re.compile(
    r"^\s*(\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+"
    r"(-?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?)(?:\s+\S+)*\s*$"
)
_ABS_ELECTRIC = re.compile(
    r"ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS",
    re.IGNORECASE,
)

_SCF_OK = "SCF CONVERGED AFTER"
_OPT_OK = "THE OPTIMIZATION HAS CONVERGED"
_OPT_BAD = "THE OPTIMIZATION DID NOT CONVERGE"
_TERMINATED = "ORCA TERMINATED NORMALLY"
_ERROR_END = "ORCA finished by error termination"


def parse_final_energy(out_text: str) -> float | None:
    """Return the last single-point energy in hartree, if present."""
    matches = _FINAL_ENERGY.findall(out_text)
    return float(matches[-1]) if matches else None


def parse_scf_converged(out_text: str) -> bool:
    return _SCF_OK in out_text


def parse_opt_converged(out_text: str) -> bool | None:
    """True/False when the output states a result; None when no Opt ran."""
    if _OPT_OK in out_text:
        return True
    if _OPT_BAD in out_text:
        return False
    return None


def parse_excited_states(out_text: str) -> list[dict[str, Any]]:
    """Parse the electric-dipole absorption table when present.

    v1.35: restrict to the ELECTRIC DIPOLE section so the VELOCITY DIPOLE
    duplicate table is not counted twice. Falls back to the full text when
    no section header exists (legacy synthetic fixtures).
    """
    match = _ABS_ELECTRIC.search(out_text)
    if match:
        tail = out_text[match.end():]
        stop = re.search(r"\n\s*\n|ABSORPTION SPECTRUM|SPIN ORBIT", tail)
        section = tail[:stop.start()] if stop else tail
    else:
        section = out_text
    states: list[dict[str, Any]] = []
    for line in section.splitlines():
        match = _STATE_ROW.match(line)
        if match:
            states.append(
                {
                    "state": int(match.group(1)),
                    "value_1": float(match.group(2)),
                    "value_2": float(match.group(3)),
                    "osc_strength": float(match.group(4)),
                }
            )
    return states


def classify_output(out_text: str, process_finished: bool) -> str:
    """Classify a job as 'done', 'failed' or 'running'.

    A process that exited successfully is still treated as failed when ORCA
    wrote an explicit error termination or the optimisation did not converge.
    """
    if _ERROR_END in out_text:
        return "failed"
    if _OPT_BAD in out_text:
        return "failed"
    if process_finished and _TERMINATED in out_text:
        return "done"
    if process_finished:
        return "failed"  # exited without the normal ORCA terminator
    return "running"


def summarise(out_text: str) -> dict[str, Any]:
    """Collect the fields most often needed in a result panel."""
    return {
        "final_energy": parse_final_energy(out_text),
        "scf_converged": parse_scf_converged(out_text),
        "opt_converged": parse_opt_converged(out_text),
        "excited_states": parse_excited_states(out_text),
    }
