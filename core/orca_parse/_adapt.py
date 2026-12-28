# -*- coding: utf-8 -*-
"""Adapt OrcaView parsing source to self-contained package.

OrcaView uses absolute imports like `from core.cancellation import ...` and
`from core.i18n import tr`. Inside our package those live at
`orca_parse.core.*`. This script rewrites all such imports to relative ones
so the copied tree is self-contained and cannot touch the host app's `core`.

Run once after source files are in place. Idempotent (safe to re-run).
"""
import os, re, io

ROOT = os.path.dirname(os.path.abspath(__file__))

# Files that contain host-absolute `core.X` imports
TARGETS = [
    "parsing/orca_out.py", "parsing/orca_extras.py", "parsing/orca_states.py",
    "parsing/formats.py", "parsing/thermochemistry.py", "parsing/versions.py",
    "parsing/composite.py", "parsing/hess.py", "parsing/shards.py",
    "parsing/structure_formats.py", "parsing/__init__.py",
    "spectrum.py", "vibration.py",
]

# Rewrite `from core.X import` -> `from .core.X import` for parsing/*.py
# spectrum.py / vibration.py sit at package root -> `from .core.X import`
pat_from_core = re.compile(r"^(\s*)from\s+core\.([A-Za-z_][\w.]*)\s+import\s+(.+)$", re.M)

# i18n.tr is only used for display notes; stub it away (see _shim below)
def rewrite(path, is_parsing):
    full = os.path.join(ROOT, path)
    if not os.path.exists(full):
        return False, "missing"
    with io.open(full, "r", encoding="utf-8") as f:
        text = f.read()
    orig = text

    def repl(m):
        indent, mod, rest = m.group(1), m.group(2), m.group(3)
        return "%sfrom .core.%s import %s" % (indent, mod, rest)

    text = pat_from_core.sub(repl, text)
    # i18n is a display-only shim; point it to our local stub
    text = text.replace("from .core.i18n import tr", "from .core.i18n import tr")
    if text != orig:
        with io.open(full, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return True, "rewrote"
    return False, "unchanged"

changed = 0
for t in TARGETS:
    ok, why = rewrite(t, t.startswith("parsing/"))
    if ok:
        changed += 1
    print("%-34s %s" % (t, why))
print("adapted %d files" % changed)
