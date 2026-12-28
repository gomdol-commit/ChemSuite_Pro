"""v1.60: FCH -> electrostatic-potential (ESP) coloured density BMP.

The manual workflow demonstrated by the user (2026-12-10) is reproduced
here with the bundled Multiwfn + VMD + Tachyon:

1. copy ``<molecule>.fch`` into the Multiwfn folder;
2. run ``ESPext.bat`` / ``ESPiso.bat`` / ``ESPpt.bat`` (with the fch name
   hard-coded on the first line) to produce
   ``mol1.pdb`` (skeleton), ``density1.cub`` (isosurface field) and
   ``ESP1.cub`` (surface colour);
3. in VMD type ``iso`` to draw the 0.001 a.u. density isosurface coloured
   by ESP (BWR, -0.03 .. +0.03 a.u., blue = negative);
4. File -> Render -> Tachyon -> ``vmdscene.dat``, then run
   ``tachyon_WIN32.exe`` to turn it into ``vmdscene.bmp``;
5. rename/copy the BMP into ``计算\\静电势\\<molecule>\\<molecule>.bmp``.

Implementation notes (all verified on this host, 2026-12-10):

* Only two Multiwfn passes are needed: ``-ESPrhoiso 0.001`` (density +
  ESP cubes) and the menu-12 sequence that exports ``mol.pdb``.  The third
  legacy bat (``ESPpt``) produces the same skeleton and is redundant.
* The generated cub/pdb names are fixed by Multiwfn regardless of the input
  fch name; a glob fallback keeps the code robust across Multiwfn builds.
* Everything runs inside a temporary **ASCII** directory: the fch is copied
  in as ``input.fch`` so Chinese paths never reach a Tcl script or the
  Fortran stdin pipe.  The finished BMP is copied back afterwards.
* The rendering body is the exact inline Tcl that was trial-rendered on this
  host; the camera uses Reset View + thin-axis rotation from
  ``cube_geometry`` so every molecule faces the camera ("平铺").
* Success is decided by a genuine ``BM`` file signature, never exit codes
  (Multiwfn/VMD return unreliable non-zero codes at EOF).
"""

from __future__ import annotations

import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from .vmd_renderer import (
    DEFAULT_RES, DEFAULT_AASAMPLES, DEFAULT_TIMEOUT,
    default_runner as vmd_default_runner,
    resolve_render_tools, tachyon_command,
)
from .fch_converter import (
    resolve_multiwfn, default_runner as multiwfn_default_runner,
)
from .cube_geometry import view_rotation as cube_view_rotation
from .vmd_colors import (
    parse_hex_rgb as vmd_parse_hex_rgb,
    color_change_lines as vmd_color_change_lines,
)

# Fixed roots (user can override from the UI and the value is remembered).
ESP_DEFAULT_SOURCE_ROOT = r"D:\ORCA_Work\计算\Multiwfn转换\优化基态"
ESP_DEFAULT_OUTPUT_ROOT = r"D:\ORCA_Work\计算\静电势"

# Fixed visual parameters (no new input boxes).
# v1.61: thinner skeleton, narrower colour scale so the near-zero centre
# shows red/blue instead of white, and a slightly more opaque surface.
ESP_ISOVAL = "0.001"
ESP_CMIN = "-0.015"
ESP_CMAX = "0.015"
ESP_BONE_RADIUS = "0.12"             # Licorice atom-stick radius (was 0.30)
ESP_OPACITY = "0.75"                 # Transparent surface opacity (was 0.55)
ESP_RES = DEFAULT_RES               # "2048 1536"
ESP_AASAMPLES = DEFAULT_AASAMPLES    # "24"
ESP_TIMEOUT = 300                    # Multiwfn is the slow stage
ESP_CONCURRENCY = 2

# Working-file names inside the temporary ASCII directory.
FCH_LOCAL = "input.fch"
DENSITY_RAW = "density.cub"
ESP_RAW = "totesp.cub"
MOL_RAW = "mol.pdb"
DENSITY_CUB = "density1.cub"
ESP_CUB = "ESP1.cub"
MOL_PDB = "mol1.pdb"
RENDER_SCRIPT = "render.tcl"
SCENE_FILE = "vmdscene.dat"
BMP_FILE = "vmdscene.bmp"

# Piped keystrokes (ASCII; GBK encoding is applied by the runner).
ESP_ISO_PAYLOAD = "5\n1\n3\n2\n0\n5\n12\n1\n2\n"
ESP_EXT_PAYLOAD = "12\n3\n0.15\n0\n5\nmol.pdb\n6\n2\n"


def _number(value: Any, default: str) -> str:
    """Return a safe ASCII number; bad input falls back to default."""
    text = str(value or "").strip()
    try:
        float(text)
    except (TypeError, ValueError):
        return default
    return text


def normalize_source_root(root: str = "") -> str:
    text = str(root or "").strip()
    return text or ESP_DEFAULT_SOURCE_ROOT


def normalize_output_root(root: str = "") -> str:
    text = str(root or "").strip()
    return text or ESP_DEFAULT_OUTPUT_ROOT


def build_render_tcl(
    rotate_x: str = "0", rotate_y: str = "0",
    pos_color: str = "", neg_color: str = "",
) -> str:
    """Return the pure-ASCII inline Tcl trial-rendered on this host.

    Cube/pdb names are bare because VMD starts in the temporary ASCII work
    directory.  The colour scale is BWR (blue = negative, white = neutral,
    red = positive).

    v1.65 fix: v1.63 mistakenly overwrote ColorID 8/15, but ColorID 8 is
    VMD's background white, so a custom negative colour repainted the
    *background* instead of the isosurface.  The correct VMD API is
    ``color scale colors BWR <min> <mid> <max>``.  A valid ``neg_color``
    redefines the built-in colour name ``blue`` (via ``color change rgb``),
    a valid ``pos_color`` redefines ``red``, then the BWR endpoints are set
    to ``blue white red``.  ``white`` middle and the white background are
    never touched.  Blank/invalid colours emit nothing (stock BWR remains).
    """
    rx = _number(rotate_x, "0")
    ry = _number(rotate_y, "0")
    neg_rgb = vmd_parse_hex_rgb(neg_color)
    pos_rgb = vmd_parse_hex_rgb(pos_color)
    prefix = ""
    if neg_rgb is not None or pos_rgb is not None:
        redefines: list[str] = []
        if neg_rgb is not None:
            redefines.append("color change rgb blue %.6f %.6f %.6f" % neg_rgb)
        if pos_rgb is not None:
            redefines.append("color change rgb red %.6f %.6f %.6f" % pos_rgb)
        redefines.append("color scale colors BWR blue white red")
        prefix = "\n".join(redefines) + "\n"
    return f'''# Generated by ChemSuite Pro - do not edit.
color Display Background white
catch {{color scale method BWR}}
{prefix}display projection Orthographic
display depthcue off
axes location Off
material change ambient Transparent 0.30
material change diffuse Transparent 0.60
material change shininess Transparent 0.25
material change opacity Transparent {ESP_OPACITY}
mol new {MOL_PDB} waitfor all
mol addfile {DENSITY_CUB} type cube molid 0 waitfor all
mol addfile {ESP_CUB} type cube molid 0 waitfor all
mol bondsrecalc 0
mol modstyle 0 0 Licorice {ESP_BONE_RADIUS} 20 20
mol modcolor 0 0 Name
mol addrep 0
mol modstyle 1 0 Isosurface {ESP_ISOVAL} 0 0 0 1
mol modcolor 1 0 Volume 1
mol scaleminmax 0 1 {ESP_CMIN} {ESP_CMAX}
mol modmaterial 1 0 Transparent
display resetview
rotate x by {rx}
rotate y by {ry}
render Tachyon {SCENE_FILE}
quit
'''


def _item_from_fch(fch_path: str | Path, output_root: str = "") -> dict[str, Any]:
    """Build a scan-style item for one arbitrary .fch (single mode)."""
    fch = Path(str(fch_path))
    name = fch.stem
    out_dir = Path(normalize_output_root(output_root)) / name
    return {
        "name": name,
        "fch": str(fch),
        "work_dir": str(out_dir),
        "bmp": str(out_dir / (name + ".bmp")),
    }


def scan_esp(source_root: str = "", output_root: str = "") -> dict[str, Any]:
    """List ``<root>/<molecule>/<molecule>.fch`` with BMP output status."""
    result: dict[str, Any] = {
        "success": True,
        "source_root": normalize_source_root(source_root),
        "output_root": normalize_output_root(output_root),
        "count": 0, "existing": 0, "molecules": [], "skipped": [], "error": "",
    }
    base = Path(result["source_root"])
    if not base.is_dir():
        result.update(success=False, error="FCH 源根目录不存在：" + str(base))
        return result
    out_base = Path(result["output_root"])
    for folder in sorted((p for p in base.iterdir() if p.is_dir()),
                         key=lambda p: p.name):
        name = folder.name
        fch = folder / (name + ".fch")
        if not fch.is_file() or fch.stat().st_size == 0:
            result["skipped"].append({"name": name, "reason": "缺少或损坏的 " + name + ".fch"})
            continue
        out_dir = out_base / name
        bmp = out_dir / (name + ".bmp")
        result["molecules"].append({
            "name": name, "fch": str(fch), "fch_size": fch.stat().st_size,
            "work_dir": str(out_dir), "bmp": str(bmp),
            "bmp_exists": bmp.is_file() and bmp.stat().st_size > 0,
        })
    result["count"] = len(result["molecules"])
    result["existing"] = sum(1 for m in result["molecules"] if m["bmp_exists"])
    return result


def _first_existing(work: Path, exact: str, patterns: tuple[str, ...]) -> Path | None:
    """Locate a Multiwfn output by its canonical name, then by glob."""
    candidate = work / exact
    if candidate.is_file() and candidate.stat().st_size > 0:
        return candidate
    for pattern in patterns:
        for match in sorted(work.glob(pattern)):
            if match.is_file() and match.stat().st_size > 0:
                return match
    return None


def render_one(
    item: dict[str, Any],
    tools: dict[str, str],
    multiwfn: str,
    output_root: str = "",
    overwrite: bool = False,
    timeout: int = ESP_TIMEOUT,
    mw_runner: Callable[..., dict[str, Any]] | None = None,
    vmd_runner: Callable[..., dict[str, Any]] | None = None,
    pos_color: str = "",
    neg_color: str = "",
) -> dict[str, Any]:
    """Generate one molecule's ESP BMP: 2x Multiwfn -> VMD -> Tachyon."""
    name = str(item.get("name", ""))
    target = Path(str(item.get("bmp") or _item_from_fch(
        item.get("fch", ""), output_root)["bmp"]))
    record: dict[str, Any] = {
        "name": name, "fch": str(item.get("fch", "")),
        "bmp": str(target), "status": "failed",
        "reason": "", "size": 0, "thin_axis": "", "rotate_x": "0", "rotate_y": "0",
    }
    if target.is_file() and target.stat().st_size > 0 and not overwrite:
        record.update(status="skipped", size=target.stat().st_size,
                      reason="BMP 已存在，跳过")
        return record
    if not tools.get("vmd") or not tools.get("tachyon"):
        record["reason"] = "未找到内置 VMD 或 Tachyon"
        return record
    if not multiwfn or not Path(multiwfn).is_file():
        record["reason"] = "未找到内置 Multiwfn"
        return record
    fch = Path(str(item.get("fch", "")))
    if not fch.is_file() or fch.stat().st_size == 0:
        record["reason"] = "fch 文件不存在或为空"
        return record

    mw = mw_runner or multiwfn_default_runner
    vr = vmd_runner or vmd_default_runner
    work = Path(tempfile.mkdtemp(prefix="cs_esp_"))
    try:
        local_fch = work / FCH_LOCAL
        try:
            shutil.copy2(str(fch), str(local_fch))
        except OSError as exc:
            record["reason"] = "复制 fch 到临时目录失败：" + str(exc)
            return record

        # Pass 1: density.cub + totesp.cub from -ESPrhoiso 0.001.
        iso_cmd = [multiwfn, FCH_LOCAL, "-ESPrhoiso", ESP_ISOVAL]
        run_iso = mw(iso_cmd, ESP_ISO_PAYLOAD.encode("gbk"), str(work), timeout)
        if run_iso.get("error"):
            record["reason"] = "Multiwfn ESPiso 失败：" + str(run_iso["error"])
            return record
        density = _first_existing(work, DENSITY_RAW, ("*density*.cub",))
        esp = _first_existing(work, ESP_RAW, ("*totesp*.cub", "*esp*.cub"))
        if not density or not esp:
            record["reason"] = "Multiwfn 未生成密度 / ESP cub：" + (
                str(run_iso.get("stdout", ""))[-240:])
            return record

        # Pass 2: mol.pdb skeleton from the menu-12 surface export.
        ext_cmd = [multiwfn, FCH_LOCAL]
        run_ext = mw(ext_cmd, ESP_EXT_PAYLOAD.encode("gbk"), str(work), timeout)
        if run_ext.get("error"):
            record["reason"] = "Multiwfn ESPext 失败：" + str(run_ext["error"])
            return record
        mol = _first_existing(work, MOL_RAW, ("mol*.pdb",))
        if not mol:
            record["reason"] = "Multiwfn 未生成骨架 mol.pdb：" + (
                str(run_ext.get("stdout", ""))[-240:])
            return record

        # Normalise names to the trial-rendered script's bare ASCII files.
        shutil.copy2(str(density), str(work / DENSITY_CUB))
        shutil.copy2(str(esp), str(work / ESP_CUB))
        shutil.copy2(str(mol), str(work / MOL_PDB))

        view = cube_view_rotation(work / DENSITY_CUB, fallback_x="0", fallback_y="0")
        record.update(thin_axis=view["thin_axis"], rotate_x=view["rotate_x"],
                      rotate_y=view["rotate_y"])
        script = work / RENDER_SCRIPT
        try:
            script.write_text(build_render_tcl(
                view["rotate_x"], view["rotate_y"],
                pos_color=pos_color, neg_color=neg_color), encoding="ascii")
        except OSError as exc:
            record["reason"] = "写入 Tcl 脚本失败：" + str(exc)
            return record

        # Stage 1: VMD writes vmdscene.dat.
        run1 = vr([tools["vmd"], "-e", RENDER_SCRIPT, "-eofexit"], str(work), timeout)
        scene = work / SCENE_FILE
        if not scene.is_file() or scene.stat().st_size == 0:
            record["reason"] = "VMD 未生成场景文件：" + (
                str(run1.get("error")) or str(run1.get("stdout", ""))[-240:])
            return record

        # Stage 2: Tachyon turns the scene into a real BMP.
        run2 = vr(tachyon_command(tools["tachyon"], ESP_RES, ESP_AASAMPLES),
                  str(work), timeout)
        bmp = work / BMP_FILE
        if not bmp.is_file() or bmp.stat().st_size == 0:
            record["reason"] = "Tachyon 未生成 BMP：" + (
                str(run2.get("error")) or str(run2.get("stdout", ""))[-240:])
            return record
        with bmp.open("rb") as handle:
            if handle.read(2) != b"BM":
                record["reason"] = "Tachyon 产物不是有效 BMP"
                return record

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(bmp), str(target))
        except OSError as exc:
            record["reason"] = "复制 BMP 到输出目录失败：" + str(exc)
            return record
        record.update(status="done", size=target.stat().st_size)
        return record
    finally:
        shutil.rmtree(str(work), ignore_errors=True)


def render_fch(
    fch_path: str,
    tools: dict[str, str],
    multiwfn: str,
    output_root: str = "",
    overwrite: bool = False,
    timeout: int = ESP_TIMEOUT,
    mw_runner: Callable[..., dict[str, Any]] | None = None,
    vmd_runner: Callable[..., dict[str, Any]] | None = None,
    pos_color: str = "",
    neg_color: str = "",
) -> dict[str, Any]:
    """Single mode: render one arbitrary .fch path."""
    item = _item_from_fch(fch_path, output_root)
    return render_one(item, tools, multiwfn, output_root, overwrite,
                      timeout, mw_runner, vmd_runner, pos_color, neg_color)


def render_batch(
    scanned: dict[str, Any],
    tools: dict[str, str],
    multiwfn: str,
    output_root: str = "",
    names: Any = None,
    overwrite: bool = False,
    concurrency: int = ESP_CONCURRENCY,
    timeout: int = ESP_TIMEOUT,
    mw_runner: Callable[..., dict[str, Any]] | None = None,
    vmd_runner: Callable[..., dict[str, Any]] | None = None,
    pos_color: str = "",
    neg_color: str = "",
) -> dict[str, Any]:
    """Render scanned molecules; ``names`` filters the checked subset."""
    items = list(scanned.get("molecules", []))
    if names:
        wanted = {str(n).strip() for n in (names if isinstance(names, (list, tuple, set))
                                            else [names])}
        items = [m for m in items if m.get("name") in wanted]
    summary: dict[str, Any] = {
        "success": True, "total": len(items), "done": 0,
        "skipped": 0, "failed": 0, "results": [], "concurrency": concurrency,
    }
    if not items:
        return summary
    workers = max(1, min(int(concurrency or 1), len(items)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(render_one, m, tools, multiwfn, output_root, overwrite,
                        timeout, mw_runner, vmd_runner, pos_color, neg_color): m
            for m in items
        }
        for future in as_completed(futures):
            m = futures[future]
            try:
                rec = future.result()
            except Exception as exc:  # noqa: BLE001 - keep the batch alive
                rec = {"name": m.get("name", ""), "status": "failed",
                       "reason": "渲染异常：" + str(exc), "size": 0,
                       "thin_axis": "", "rotate_x": "0", "rotate_y": "0"}
            status = rec.get("status")
            if status == "done":
                summary["done"] += 1
            elif status == "skipped":
                summary["skipped"] += 1
            else:
                summary["failed"] += 1
            summary["results"].append(rec)
    summary["results"].sort(key=lambda r: str(r.get("name", "")))
    summary["success"] = summary["done"] > 0 or summary["skipped"] > 0
    return summary
