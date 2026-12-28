"""Shared cube-geometry helpers for batch BMP rendering.

The two bundled VMD renderers (hole/electron BMP and orbital BMP) used to
hard-code one camera angle.  That only works when every cube happens to
store the molecule in the same plane.  In this project some cubes have the
molecular plane in XY (thin Z axis) while others have it in XZ (thin Y
axis), so a fixed ``rotate x by 90`` turns half of them into side views.

These helpers read the atom coordinates from the standard Gaussian cube
header and return a camera rotation that faces the molecular plane:

* thin axis Z -> no rotation (default VMD view already looks down Z);
* thin axis Y -> ``rotate x by 90``;
* thin axis X -> ``rotate y by 90``.

Only the first ``nat`` atom lines are read; the (much larger) volumetric
grid is never parsed.  A bad or atom-less cube falls back to caller-supplied
angles so the existing renderers keep working with placeholder test files.
"""

from __future__ import annotations

from pathlib import Path

MAX_ATOMS = 100000


def atom_coordinates(cub_path: str | Path) -> list[tuple[float, float, float]]:
    """Return atom coordinates from a Gaussian cube file, never the grid."""
    try:
        with Path(cub_path).open("r", encoding="ascii", errors="replace") as handle:
            header = [handle.readline() for _ in range(6)]
            if any(not line for line in header):
                return []
            try:
                declared = int(header[2].split()[0])
            except (IndexError, ValueError):
                return []
            count = abs(declared)
            if count <= 0 or count > MAX_ATOMS:
                return []
            coords: list[tuple[float, float, float]] = []
            for _ in range(count):
                line = handle.readline()
                if not line:
                    break
                parts = line.split()
                if len(parts) < 5:
                    continue
                try:
                    coords.append((float(parts[2]), float(parts[3]), float(parts[4])))
                except (TypeError, ValueError):
                    continue
            return coords
    except (OSError, TypeError, ValueError):
        return []


def thin_axis(cub_path: str | Path) -> str:
    """Return the coordinate axis with the smallest atom spread: X/Y/Z."""
    coords = atom_coordinates(cub_path)
    if not coords:
        return ""
    ranges = [max(c[axis] for c in coords) - min(c[axis] for c in coords)
              for axis in range(3)]
    return "XYZ"[min(range(3), key=lambda index: ranges[index])]


def view_rotation(
    cub_path: str | Path,
    fallback_x: str = "0",
    fallback_y: str = "0",
) -> dict[str, str]:
    """Return VMD rotation angles that face the molecular plane.

    ``fallback_*`` are used only when the cube has no usable atom
    coordinates.  The caller's normal defaults are preserved in that case.
    """
    axis = thin_axis(cub_path)
    if axis == "Z":
        return {"thin_axis": axis, "rotate_x": "0", "rotate_y": "0"}
    if axis == "Y":
        return {"thin_axis": axis, "rotate_x": "90", "rotate_y": "0"}
    if axis == "X":
        return {"thin_axis": axis, "rotate_x": "0", "rotate_y": "90"}
    return {"thin_axis": "", "rotate_x": str(fallback_x),
            "rotate_y": str(fallback_y)}
