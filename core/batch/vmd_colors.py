"""v1.63: user-supplied hex colours for the bundled VMD renderers.

The UI lets users type ``#RRGGBB`` (or ``RRGGBB``) to recolour isosurfaces.
VMD's Tcl has no "create colour" command, but an existing colour ID's RGB can
be overwritten with ``color change rgb <id> r g b`` (r/g/b in 0..1).  So each
renderer:

* writes a ``color change rgb <id> ...`` line for every *valid* user colour;
* leaves the stock colour ID untouched when the field is blank or invalid
  (falls back to the renderer's default colour).

Hex parsing is deliberately strict and dependency-free: only 6 hex digits,
with an optional leading ``#``.  Invalid input returns ``None`` so callers
can fall back to defaults without ever emitting a broken Tcl command.
"""

from __future__ import annotations

import re

HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


def parse_hex_rgb(value: object) -> tuple[float, float, float] | None:
    """Return (r, g, b) in 0..1 for a #RRGGBB string, else None.

    Accepts upper/lower case and an optional leading '#'.  Blank, malformed
    or non-colour input returns None (caller keeps its default colour).
    """
    text = str(value or "").strip()
    match = HEX_RE.match(text)
    if not match:
        return None
    digits = match.group(1)
    return (
        int(digits[0:2], 16) / 255.0,
        int(digits[2:4], 16) / 255.0,
        int(digits[4:6], 16) / 255.0,
    )


def color_change_line(color_id: int | str, value: object) -> str:
    """Return a VMD ``color change rgb`` line, or "" when value is invalid.

    Six decimal places keep the generated Tcl deterministic and ASCII-only.
    """
    rgb = parse_hex_rgb(value)
    if rgb is None:
        return ""
    r, g, b = rgb
    return "color change rgb {cid} {r:.6f} {g:.6f} {b:.6f}".format(
        cid=int(color_id), r=r, g=g, b=b)


def color_change_lines(pairs: list[tuple[int | str, object]]) -> str:
    """Join valid ``color change rgb`` lines, one per (color_id, value)."""
    lines: list[str] = []
    for color_id, value in pairs:
        line = color_change_line(color_id, value)
        if line:
            lines.append(line)
    return "\n".join(lines)
