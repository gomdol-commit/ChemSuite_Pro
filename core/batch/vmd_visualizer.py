"""Interactive cube visualisation through the bundled VMD.

The Multiwfn page produces ``hole.cub`` / ``electron.cub`` under
``<calc root>/空穴电子分析/<stage>/<molecule>/``. This module opens the
two cube files of a molecule together in one VMD window, using the
``cub2`` procedure from Tian Lu's ``showcub.vmd`` (hole in cyan, electron
in red), with a user-adjustable isovalue (default 0.05).

Implementation notes (all verified against VMD 1.9.3 win32 on this host):

1. VMD is bundled inside ``<exe dir>/vmd`` (extracted to ``%TEMP%/_MEI...``
   at runtime). That English path avoids the ``vmdinit.tcl`` read failure
   seen when VMD sits under a Chinese path such as ``D:\\ORCA_Work\\VMD``.
2. Tcl scripts must be ASCII-only: embedding a Chinese path inside a Tcl
   string gets mojibaked ("D:/ORCA鎼寤") because VMD's Tcl uses the local
   code page. The process ``cwd`` is therefore set to the molecule's
   (possibly Chinese) folder and the script references bare file names.
3. VMD is a GUI program. It is launched detached with ``vmd.exe -e script``;
   the script ends with the viewport setup and does not quit, so the user
   keeps an interactive window. A text-mode probe (``-dispdev text``) is
   used by the self-test and cannot show graphics.
4. VMD's licence (University of Illinois TCBG) permits personal, academic
   and internal use but forbids redistributing the VMD binary to third
   parties. This exe is therefore strictly personal-use; the help page
   states the boundary.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Callable

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
VMD_DIR_NAME = "vmd"
VMD_EXE_NAME = "vmd.exe"
HOLE_CUB = "hole.cub"
ELECTRON_CUB = "electron.cub"
DEFAULT_ISOVAL = "0.05"
# Only the two excited-state stages are relevant for hole/electron cubes.
VMD_STAGES = (("s1", "S1优化"), ("t1", "T1优化"))
VMD_STAGE_LABELS = dict(VMD_STAGES)


def bundled_vmd() -> str:
    """Return the path of the bundled VMD executable, or "" if absent."""
    base = getattr(sys, "_MEIPASS", "") if (sys := __import__("sys")) else ""
    candidates: list[Path] = []
    if base:
        candidates.append(Path(base) / VMD_DIR_NAME / VMD_EXE_NAME)
    # Development / source-tree fallback (repo root's sibling VMD folder).
    candidates.append(Path(__file__).resolve().parents[2] / VMD_DIR_NAME / VMD_EXE_NAME)
    for path in candidates:
        try:
            if path.is_file():
                return str(path)
        except OSError:
            continue
    return ""


def resolve_vmd(override: str = "") -> str:
    """Bundled VMD first; an explicit override is used only as a fallback."""
    bundled = bundled_vmd()
    if bundled:
        return bundled
    raw = str(override or "").strip()
    if raw and Path(raw).is_file():
        return raw
    return ""


def normalize_vmd_stages(stages: Any = None) -> list[str]:
    """Valid stage keys in canonical order; empty/invalid -> both stages."""
    if not stages:
        return [key for key, _ in VMD_STAGES]
    if isinstance(stages, str):
        stages = [part.strip() for part in stages.split(",")]
    valid = {key for key, _ in VMD_STAGES}
    result: list[str] = []
    for item in stages:
        key = str(item).strip()
        if key in valid and key not in result:
            result.append(key)
    return result or [key for key, _ in VMD_STAGES]


def scan_vmd_cubes(
    he_root: str | Path,
    stages: Any = None,
) -> dict[str, Any]:
    """List molecules that have both ``hole.cub`` and ``electron.cub``.

    ``he_root`` is the hole/electron analysis output root (``...\\空穴电子分析``).
    Missing/incomplete molecules are reported in ``skipped`` and never abort
    the scan; a missing stage folder is reported in ``stage_status``.
    """
    result: dict[str, Any] = {
        "success": True, "he_root": str(he_root), "count": 0,
        "molecules": [], "skipped": [], "stage_status": [],
        "stages": normalize_vmd_stages(stages), "error": "",
    }
    root = Path(str(he_root or "").strip())
    if not str(he_root or "").strip() or not root.is_dir():
        result.update(success=False, error="空穴电子分析目录不存在：" + str(root))
        return result

    for key in result["stages"]:
        label = VMD_STAGE_LABELS[key]
        stage_dir = root / label
        status: dict[str, Any] = {
            "stage": key, "stage_label": label,
            "path": str(stage_dir), "exists": stage_dir.is_dir(),
            "count": 0, "note": "",
        }
        if not status["exists"]:
            status["note"] = "阶段目录不存在，已跳过"
            result["stage_status"].append(status)
            continue
        found = 0
        for folder in sorted((p for p in stage_dir.iterdir() if p.is_dir()),
                             key=lambda p: p.name):
            hole = folder / HOLE_CUB
            electron = folder / ELECTRON_CUB
            record: dict[str, Any] = {
                "name": folder.name, "stage": key, "stage_label": label,
                "work_dir": str(folder), "hole": str(hole),
                "electron": str(electron), "output": str(folder),
            }
            missing: list[str] = []
            if not hole.is_file() or hole.stat().st_size == 0:
                missing.append("缺少 hole.cub")
            if not electron.is_file() or electron.stat().st_size == 0:
                missing.append("缺少 electron.cub")
            if missing:
                record["reason"] = "、".join(missing)
                result["skipped"].append(record)
                continue
            result["molecules"].append(record)
            found += 1
        status["count"] = found
        status["note"] = "" if found else "未找到完整 cub 的分子，已跳过"
        result["stage_status"].append(status)
    result["count"] = len(result["molecules"])
    return result


def build_tcl_script(isoval: str = DEFAULT_ISOVAL, cube1: str = HOLE_CUB,
                     cube2: str = ELECTRON_CUB) -> str:
    """Return an ASCII-only Tcl script: one window, both cubes side by side.

    The two files are referenced by bare names because the VMD process is
    started with ``cwd`` set to the molecule folder (Chinese paths would be
    mojibaked if embedded in the script). ``cub2`` comes from Tian Lu's
    ``showcub.vmd``; inlining it avoids depending on an external script file.
    """
    try:
        float(str(isoval))
    except (TypeError, ValueError):
        isoval = DEFAULT_ISOVAL
    # Pure-ASCII body: identifiers, numbers and bare file names only.
    return f'''# Generated by ORCA Runner Pro - do not edit.
color Display Background white
display depthcue off
display rendermode GLSL
axes location Off
light 3 on
material change mirror Opaque 0.15
material change outline Opaque 4.000000
material change outlinewidth Opaque 0.5
material change ambient Glossy 0.1
material change diffuse Glossy 0.600000
material change opacity Glossy 0.75
material change shininess Glossy 1.0
foreach i [molinfo list] {{ mol delete $i }}
mol new {cube1}
mol modstyle 0 top CPK 0.800000 0.300000 22.000000 22.000000
mol addrep top
mol modstyle 1 top Isosurface {isoval} 0 0 0 1 1
mol modcolor 1 top ColorID 12
mol modmaterial 1 top Glossy
mol new {cube2}
mol modstyle 0 top CPK 0.800000 0.300000 22.000000 22.000000
mol addrep top
mol modstyle 1 top Isosurface {isoval} 0 0 0 1 1
mol modcolor 1 top ColorID 22
mol modmaterial 1 top Glossy
display distance -8.0
display height 10
'''


def open_one(
    item: dict[str, Any],
    vmd: str,
    isoval: str = DEFAULT_ISOVAL,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Open one molecule's hole/electron cubes in a VMD window."""
    name = item.get("name", "")
    work_dir = Path(item.get("work_dir", ""))
    record: dict[str, Any] = {
        "name": name, "stage": item.get("stage", ""),
        "stage_label": item.get("stage_label", ""),
        "output": str(work_dir), "status": "failed",
        "isoval": isoval, "reason": "",
    }
    if not vmd or not Path(vmd).is_file():
        record["reason"] = "未找到内置 VMD"
        return record
    if not work_dir.is_dir():
        record["reason"] = "分子目录不存在：" + str(work_dir)
        return record
    if not (work_dir / HOLE_CUB).is_file() or not (work_dir / ELECTRON_CUB).is_file():
        record["reason"] = "缺少 hole.cub 或 electron.cub"
        return record

    script = Path(work_dir) / "_orca_vmd_view.tcl"
    try:
        script.write_text(build_tcl_script(isoval), encoding="ascii")
    except OSError as exc:
        record["reason"] = "写入 Tcl 脚本失败：" + str(exc)
        return record

    fn = runner or default_runner
    try:
        run = fn([vmd, "-e", script.name], str(work_dir))
    except OSError as exc:
        record["reason"] = "启动 VMD 失败：" + str(exc)
        return record
    if run.get("ok", False):
        record["status"] = "done"
    else:
        record["reason"] = run.get("stderr", "") or run.get("error", "") or "启动 VMD 失败"
    return record


def default_runner(cmd: list[str], cwd: str) -> dict[str, Any]:
    """Launch VMD detached so the GUI stays open after this call returns."""
    try:
        proc = subprocess.Popen(
            cmd, cwd=cwd, creationflags=DETACHED_PROCESS | CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        return {"ok": True, "returncode": 0, "pid": proc.pid, "stdout": "", "stderr": ""}
    except OSError as exc:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": str(exc), "error": str(exc)}


def open_batch(
    items: list[dict[str, Any]],
    vmd: str,
    isoval: str = DEFAULT_ISOVAL,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Open the selected molecules sequentially in one VMD instance each."""
    summary: dict[str, Any] = {
        "success": True, "vmd": vmd, "total": len(items),
        "done": 0, "failed": 0, "results": [], "isoval": isoval, "stages": [],
    }
    for item in items:
        rec = open_one(item, vmd, isoval=isoval, runner=runner)
        if rec.get("status") == "done":
            summary["done"] += 1
        else:
            summary["failed"] += 1
        summary["results"].append(rec)
        stage = rec.get("stage", "")
        if stage and stage not in summary["stages"]:
            summary["stages"].append(stage)
    return summary
