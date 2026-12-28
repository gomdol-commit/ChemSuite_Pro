"""Batch-render orbital cube files to BMP with the bundled VMD + Tachyon.

The manual workflow (user demonstration, 2026-12-09) is:

1. copy ``orb000042.cub`` / ``orb000043.cub`` into the VMD folder;
2. launch VMD, type ``orb 42`` (Tian Lu's ``showorb.vmd`` procedure);
3. paste ``VMDrender.txt`` (colour/material/finish commands), rotate to
   a pleasant viewpoint;
4. File -> Render -> Tachyon -> Start rendering (writes ``vmdscene.dat``);
5. run ``tachyon_example.bat`` to convert ``vmdscene.dat`` to
   ``vmdscene.bmp``;
6. rename/copy that BMP back beside the cube as ``orb000042.bmp``.

This module performs the same chain fully unattended via
``vmd.exe -e script.tcl -eofexit`` followed by the Tachyon CLI.

Implementation notes (all verified on this host with VMD 1.9.3 win32):

* VMD's Tcl uses the local ANSI code page.  A Chinese path embedded in a
  Tcl script is mojibaked, so every render runs in a temporary **ASCII**
  working directory: the cube is copied in under its bare name, and the
  resulting BMP is copied back to the (possibly Chinese) molecule folder.
* ``showorb.vmd``'s ``orb`` procedure and ``VMDrender.txt`` are inlined
  into the generated script; no external script file is required.
* VMD writes ``vmdscene.dat`` (scene description); Tachyon then renders
  the real BMP.  Both tools return unreliable exit codes on Windows, so
  success is decided by non-empty output files, exactly like Multiwfn.
* Tachyon takes ~7 s per 2048x1536 image here; concurrency is therefore
  user-controlled and defaults to a small safe value.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from .cube_geometry import view_rotation as cube_view_rotation
from .vmd_colors import color_change_lines as vmd_color_change_lines

CREATE_NO_WINDOW = 0x08000000
VMD_DIR_NAME = "vmd"
VMD_EXE_NAME = "vmd.exe"
TACHYON_EXE_NAME = "tachyon_WIN32.exe"
RENDER_DIR_NAME = "轨道BMP渲染"
STAGES = (("s1", "S1优化"), ("t1", "T1优化"))
STAGE_LABELS = dict(STAGES)

CUB_RE = re.compile(r"^orb(\d{6})\.cub$", re.IGNORECASE)
DEFAULT_ISOVAL = "0.05"
DEFAULT_RES = "2048 1536"
DEFAULT_AASAMPLES = "24"
DEFAULT_ROTATE_X = "20"          # only used when a cube has no atom coordinates
DEFAULT_ROTATE_Y = "20"
DEFAULT_SCALE = "1.3"
DEFAULT_CONCURRENCY = 2
DEFAULT_TIMEOUT = 180


# --------------------------------------------------------------------------
# Scanning
# --------------------------------------------------------------------------
def normalize_stages(stages: Any = None) -> list[str]:
    """Valid stage keys in canonical order; empty/invalid -> both stages."""
    if not stages:
        return [key for key, _ in STAGES]
    if isinstance(stages, str):
        stages = [part.strip() for part in stages.split(",")]
    valid = {key for key, _ in STAGES}
    result: list[str] = []
    for item in stages:
        key = str(item).strip()
        if key in valid and key not in result:
            result.append(key)
    return result or [key for key, _ in STAGES]


def scan_orbital_renders(root: str | Path, stages: Any = None) -> dict[str, Any]:
    """List ``orb*.cub`` pairs under ``<root>/<stage>/<molecule>/``.

    ``root`` is the NTO output root (``...\\自然轨道跃迁``).  A molecule is
    renderable when it has at least one non-empty ``orbNNNNNN.cub``.  The
    two lowest-numbered cubes are treated as HOMO/LUMO pair; any additional
    cubes are rendered too.  Existing BMPs are reported so the UI can show
    skip/overwrite state.
    """
    result: dict[str, Any] = {
        "success": True, "root": str(root), "count": 0,
        "molecules": [], "skipped": [], "stage_status": [],
        "stages": normalize_stages(stages), "error": "",
    }
    base = Path(str(root or "").strip())
    if not str(root or "").strip() or not base.is_dir():
        result.update(success=False, error="轨道渲染目录不存在：" + str(base))
        return result

    for key in result["stages"]:
        label = STAGE_LABELS[key]
        stage_dir = base / label
        status: dict[str, Any] = {
            "stage": key, "stage_label": label, "path": str(stage_dir),
            "exists": stage_dir.is_dir(), "count": 0, "note": "",
        }
        if not status["exists"]:
            status["note"] = "阶段目录不存在，已跳过"
            result["stage_status"].append(status)
            continue
        found = 0
        for folder in sorted((p for p in stage_dir.iterdir() if p.is_dir()),
                             key=lambda p: p.name):
            cubes: list[dict[str, Any]] = []
            for child in sorted(folder.iterdir(), key=lambda p: p.name):
                match = CUB_RE.match(child.name)
                if not match or not child.is_file():
                    continue
                number = int(match.group(1))
                bmp = folder / f"orb{number:06d}.bmp"
                cubes.append({
                    "number": number, "cub": str(child),
                    "cub_size": child.stat().st_size,
                    "bmp": str(bmp),
                    "bmp_exists": bmp.is_file() and bmp.stat().st_size > 0,
                })
            if not cubes:
                result["skipped"].append({
                    "name": folder.name, "stage": key,
                    "stage_label": label, "work_dir": str(folder),
                    "reason": "未找到 orb*.cub",
                })
                continue
            record: dict[str, Any] = {
                "name": folder.name, "stage": key, "stage_label": label,
                "work_dir": str(folder), "cubes": cubes,
                "count": len(cubes),
            }
            result["molecules"].append(record)
            found += 1
        status["count"] = found
        status["note"] = "" if found else "未找到轨道 cub，已跳过"
        result["stage_status"].append(status)
    result["count"] = len(result["molecules"])
    return result


# --------------------------------------------------------------------------
# Script generation
# --------------------------------------------------------------------------
def _number(value: str, default: str) -> str:
    """Keep only a safe numeric string (script is ASCII and deterministic)."""
    text = str(value or "").strip()
    try:
        float(text)
    except (TypeError, ValueError):
        return default
    return text


def build_tcl_script(
    number: int,
    isoval: str = DEFAULT_ISOVAL,
    rotate_x: str = DEFAULT_ROTATE_X,
    rotate_y: str = DEFAULT_ROTATE_Y,
    scale: str = DEFAULT_SCALE,
    homo_color: str = "",
    lumo_color: str = "",
) -> str:
    """Return a pure-ASCII Tcl script that renders one cube to scene.dat.

    ``showorb.vmd``'s ``orb`` procedure is inlined so no external script is
    needed.  The camera uses orthographic projection, Reset View and the
    caller-supplied thin-axis rotation, so every molecule faces the camera
    and S1/T1 / HOMO-LUMO images stay directly comparable.  v1.63: valid hex
    colours override ColorID 12 (positive/HOMO) and 22 (negative/LUMO).
    """
    iso = _number(isoval, DEFAULT_ISOVAL)
    rx = _number(rotate_x, DEFAULT_ROTATE_X)
    ry = _number(rotate_y, DEFAULT_ROTATE_Y)
    sc = _number(scale, DEFAULT_SCALE)
    idx = int(number) % 1000000
    overrides = vmd_color_change_lines(
        [(12, homo_color), (22, lumo_color)])
    prefix = (overrides + "\n") if overrides else ""
    # Pure ASCII body: cube name is bare (cwd is the ASCII work dir).
    return f'''# Generated by ChemSuite Pro - do not edit.
{prefix}proc render_orb {{}} {{
    set isoval {iso}
    set mater Glossy
    light 3 on
    color Display Background white
    display projection Orthographic
    display depthcue off
    display rendermode GLSL
    axes location Off
    mol delete all
    mol new orb{idx:06d}.cub
    mol modstyle 0 top CPK 0.800000 0.300000 22.000000 22.000000
    mol addrep top
    mol modstyle 1 top Isosurface $isoval 0 0 0 1 1
    mol modcolor 1 top ColorID 1
    mol modmaterial 1 top $mater
    mol addrep top
    mol modstyle 2 top Isosurface -$isoval 0 0 0 1 1
    mol modcolor 2 top ColorID 0
    mol modmaterial 2 top $mater
}}
render_orb
color Name C tan
color change rgb tan 0.700000 0.560000 0.360000
material change mirror Opaque 0.15
material change outline Opaque 4.000000
material change outlinewidth Opaque 0.5
material change ambient Glossy 0.1
material change diffuse Glossy 0.600000
material change opacity Glossy 0.75
material change ambient Opaque 0.08
material change mirror Opaque 0.0
material change shininess Glossy 1.0
mol modcolor 1 top ColorID 12
mol modcolor 2 top ColorID 22
display resetview
light 3 on
rotate x by {rx}
rotate y by {ry}
scale by {sc}
render Tachyon vmdscene.dat
quit
'''


def tachyon_command(exe: str, res: str = DEFAULT_RES,
                    aasamples: str = DEFAULT_AASAMPLES) -> list[str]:
    """Build the Tachyon CLI args; scene/output names are bare ASCII."""
    resolution = _number(res.split()[0] if res.split() else "2048", "2048")
    height = _number(res.split()[1] if len(res.split()) > 1 else "1536", "1536")
    samples = _number(aasamples, DEFAULT_AASAMPLES)
    return [
        exe, "vmdscene.dat", "-aasamples", samples,
        "-mediumshade", "-trans_vmd", "-res", resolution, height,
        "-format", "BMP", "-o", "vmdscene.bmp",
    ]


# --------------------------------------------------------------------------
# Resolution / runners
# --------------------------------------------------------------------------
def bundled_vmd_dir() -> str:
    """Directory of the bundled VMD, or "" if absent (source tree / exe)."""
    import sys
    base = getattr(sys, "_MEIPASS", "")
    if base:
        candidate = Path(base) / VMD_DIR_NAME
        if (candidate / VMD_EXE_NAME).is_file():
            return str(candidate)
    # Source tree has no VMD; only an explicit override can supply one.
    return ""


def resolve_render_tools(vmd_override: str = "") -> dict[str, str]:
    """Return {'vmd_dir': ..., 'vmd': ..., 'tachyon': ..., 'source': ...}."""
    candidates: list[tuple[str, str]] = []
    bundled = bundled_vmd_dir()
    if bundled:
        candidates.append((bundled, "bundled"))
    override = str(vmd_override or "").strip()
    if override:
        override_path = Path(override)
        directory = str(override_path.parent if override_path.is_file() else override_path)
        candidates.append((directory, "override"))
    for directory, source in candidates:
        vmd = str(Path(directory) / VMD_EXE_NAME)
        tachyon = str(Path(directory) / TACHYON_EXE_NAME)
        if Path(vmd).is_file() and Path(tachyon).is_file():
            return {"vmd_dir": directory, "vmd": vmd,
                    "tachyon": tachyon, "source": source}
    return {"vmd_dir": "", "vmd": "", "tachyon": "", "source": ""}


def default_runner(cmd: list[str], cwd: str, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Run a console process synchronously, capturing bounded output."""
    try:
        proc = subprocess.run(
            cmd, cwd=cwd, timeout=timeout,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )
        stdout = proc.stdout.decode("gbk", errors="replace") if proc.stdout else ""
        return {
            "ok": True, "returncode": proc.returncode,
            "stdout": stdout[-4000:], "stderr": "", "error": "",
        }
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout or b""
        return {
            "ok": False, "returncode": -1,
            "stdout": raw.decode("gbk", errors="replace")[-4000:],
            "stderr": "", "error": "渲染超时（{} 秒）".format(timeout),
        }
    except OSError as exc:
        return {"ok": False, "returncode": -1, "stdout": "",
                "stderr": str(exc), "error": str(exc)}


# --------------------------------------------------------------------------
# Conversion
# --------------------------------------------------------------------------
def render_one(
    cube: dict[str, Any],
    tools: dict[str, str],
    isoval: str = DEFAULT_ISOVAL,
    res: str = DEFAULT_RES,
    aasamples: str = DEFAULT_AASAMPLES,
    rotate_x: str = DEFAULT_ROTATE_X,
    rotate_y: str = DEFAULT_ROTATE_Y,
    scale: str = DEFAULT_SCALE,
    overwrite: bool = False,
    timeout: int = DEFAULT_TIMEOUT,
    runner: Callable[..., dict[str, Any]] | None = None,
    homo_color: str = "",
    lumo_color: str = "",
) -> dict[str, Any]:
    """Render one cube to its BMP beside the original cube file."""
    cub_path = Path(str(cube.get("cub", "")))
    target = Path(str(cube.get("bmp", "")))
    number = int(cube.get("number", 0))
    record: dict[str, Any] = {
        "number": number, "cub": str(cub_path), "bmp": str(target),
        "status": "failed", "reason": "", "size": 0,
    }
    if target.is_file() and target.stat().st_size > 0 and not overwrite:
        record.update(status="skipped", size=target.stat().st_size,
                      reason="BMP 已存在，跳过")
        return record
    if not tools.get("vmd") or not tools.get("tachyon"):
        record["reason"] = "未找到内置 VMD 或 Tachyon"
        return record
    if not cub_path.is_file() or cub_path.stat().st_size == 0:
        record["reason"] = "cub 文件不存在或为空"
        return record

    view = cube_view_rotation(cub_path, fallback_x=rotate_x,
                              fallback_y=rotate_y)
    record["thin_axis"] = view["thin_axis"]
    record["rotate_x"] = view["rotate_x"]
    record["rotate_y"] = view["rotate_y"]

    fn = runner or default_runner
    work = Path(tempfile.mkdtemp(prefix="cs_vmdrender_"))
    try:
        local_cub = work / f"orb{number:06d}.cub"
        shutil.copy2(str(cub_path), str(local_cub))
        script = work / "render.tcl"
        try:
            script.write_text(build_tcl_script(
                number, isoval, view["rotate_x"], view["rotate_y"], scale,
                homo_color=homo_color, lumo_color=lumo_color),
                encoding="ascii")
        except OSError as exc:
            record["reason"] = "写入 Tcl 脚本失败：" + str(exc)
            return record

        # Stage 1: VMD writes vmdscene.dat.
        run1 = fn([tools["vmd"], "-e", script.name, "-eofexit"],
                  str(work), timeout=timeout)
        scene = work / "vmdscene.dat"
        if not scene.is_file() or scene.stat().st_size == 0:
            record["reason"] = "VMD 未生成场景文件：" + (
                run1.get("error") or run1.get("stdout", "")[-300:])
            return record

        # Stage 2: Tachyon turns the scene into a real BMP.
        cmd2 = tachyon_command(tools["tachyon"], res, aasamples)
        run2 = fn(cmd2, str(work), timeout=timeout)
        bmp = work / "vmdscene.bmp"
        if not bmp.is_file() or bmp.stat().st_size == 0:
            record["reason"] = "Tachyon 未生成 BMP：" + (
                run2.get("error") or run2.get("stdout", "")[-300:])
            return record

        # Verify a genuine BMP signature before copying.
        with bmp.open("rb") as handle:
            if handle.read(2) != b"BM":
                record["reason"] = "Tachyon 产物不是有效 BMP"
                return record

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(bmp), str(target))
        except OSError as exc:
            record["reason"] = "复制 BMP 到分子目录失败：" + str(exc)
            return record
        record.update(status="done", size=target.stat().st_size)
        return record
    finally:
        shutil.rmtree(str(work), ignore_errors=True)


def render_batch(
    scanned: dict[str, Any],
    tools: dict[str, str],
    isoval: str = DEFAULT_ISOVAL,
    res: str = DEFAULT_RES,
    aasamples: str = DEFAULT_AASAMPLES,
    rotate_x: str = DEFAULT_ROTATE_X,
    rotate_y: str = DEFAULT_ROTATE_Y,
    scale: str = DEFAULT_SCALE,
    overwrite: bool = False,
    concurrency: int = DEFAULT_CONCURRENCY,
    timeout: int = DEFAULT_TIMEOUT,
    runner: Callable[..., dict[str, Any]] | None = None,
    homo_color: str = "",
    lumo_color: str = "",
) -> dict[str, Any]:
    """Render all cubes of all scanned molecules, with bounded concurrency."""
    jobs: list[tuple[str, str, dict[str, Any]]] = []
    for item in scanned.get("molecules", []):
        for cube in item.get("cubes", []):
            jobs.append((item.get("name", ""), item.get("stage", ""), cube))
    summary: dict[str, Any] = {
        "success": True, "total": len(jobs), "done": 0,
        "skipped": 0, "failed": 0, "results": [], "concurrency": concurrency,
    }
    if not jobs:
        return summary
    workers = max(1, min(int(concurrency or 1), len(jobs)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(render_one, cube, tools, isoval, res, aasamples,
                        rotate_x, rotate_y, scale, overwrite, timeout, runner,
                        homo_color, lumo_color): (name, stage, cube)
            for name, stage, cube in jobs
        }
        for future in as_completed(futures):
            name, stage, cube = futures[future]
            try:
                rec = future.result()
            except Exception as exc:  # noqa: BLE001 - keep the batch alive
                rec = {"number": cube.get("number", 0), "status": "failed",
                       "reason": "渲染异常：" + str(exc), "size": 0}
            rec["name"] = name
            rec["stage"] = stage
            status = rec.get("status")
            if status == "done":
                summary["done"] += 1
            elif status == "skipped":
                summary["skipped"] += 1
            else:
                summary["failed"] += 1
            summary["results"].append(rec)
    summary["results"].sort(key=lambda r: (r.get("stage", ""),
                                           r.get("name", ""),
                                           r.get("number", 0)))
    return summary
