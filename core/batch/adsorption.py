"""One-click oxygen-adsorption workflow for three fixed systems.

The workflow was specified with the user (v1.58 consensus Q1-Q13):

    root/
      CDs@尿素/
      CDs@尿素+氧气/
      氧气/

For each system the program prepares ``优化基态`` and ``单点能计算`` folders,
runs a fixed B3LYP geometry optimisation followed by a fixed PBE0 single
point, reads the final ORCA energy, writes ``吸附能汇总.xlsx`` at the root,
then converts the optimisation ``.gbw`` through Molden/FCH into HOMO/LUMO
cubes and renders a face-on structure BMP into ``画图``.

Design decisions that matter:

* The three system names are fixed; no manual molecule management UI.
* Existing ``.inp`` files are never overwritten. Missing inputs are generated
  from the agreed template with charge/multiplicity taken from the source
  ``.inp`` (default 0/1). Oxygen is deliberately kept at 0/1 to reproduce the
  user's example instead of silently forcing a triplet.
* A stage is considered complete only when its ``.out`` really contains
  ORCA's normal-termination marker (and the optimisation-converged marker for
  opt) and its ``.gbw`` is non-empty. Exit codes from ORCA/converters are not
  trusted; the real artifacts are.
* Jobs run serially to avoid ORCA resource contention. A failure for one
  system never aborts the other two.
* Excel uses openpyxl, imported lazily so source trees without that package
  can still import this module and run the rest of the regression suite.
"""

from __future__ import annotations

import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..runner import check_output_result
from .base_generator import build_base_inp_text, parse_inp_coordinates
from .inp_generator import extract_final_xyz
from .s1_generator import read_xyz_coordinates
from .gbw_converter import MOLDEN_SUFFIX, convert_one as gbw_convert_one, resolve_converter
from .fch_converter import convert_one as fch_convert_one, fch_path_for, resolve_multiwfn
from .orbital_cube_converter import (
    convert_one as orb_convert_one, cube_names, parse_homo_lumo,
)
from .vmd_renderer import (
    DEFAULT_AASAMPLES, DEFAULT_RES, DEFAULT_TIMEOUT,
    default_runner as vmd_default_runner, resolve_render_tools,
    tachyon_command,
)
from .cube_geometry import view_rotation as cube_view_rotation

DEFAULT_ROOT = r"D:\ORCA_Work\计算\氧吸附"
SYSTEMS: tuple[str, ...] = ("CDs@尿素", "CDs@尿素+氧气", "氧气")
COMPLEX_SYSTEM = "CDs@尿素+氧气"
BASE_SYSTEM = "CDs@尿素"
OXYGEN_SYSTEM = "氧气"

OPT_DIR = "优化基态"
SP_DIR = "单点能计算"
DRAW_DIR = "画图"
CUB_DIR = "画结构"
EXCEL_NAME = "吸附能汇总.xlsx"

OPT_METHOD_LINE = (
    "! B3LYP def2-TZVPP def2/J def2-TZVPP/C RIJCOSX "
    "tightSCF opt noautostart miniprint nopop"
)
SP_METHOD_LINE = "! PBE0 def2-TZVP SP TightSCF cpcm(water)"

HARTREE_TO_EV = 27.211386245988
HARTREE_TO_KCAL = 627.5094740631

ENERGY_RE = re.compile(r"FINAL\s+SINGLE\s+POINT\s+ENERGY\s+([-+]?\d+\.\d+)", re.I)
STAGE_LABELS = {"opt": "优化基态", "sp": "单点能计算"}
STAGE_DIRS = {"opt": OPT_DIR, "sp": SP_DIR}


# ---------------------------------------------------------------------------
# Path / status helpers
# ---------------------------------------------------------------------------
def normalize_root(root: str = "") -> str:
    """Return the configured root or the agreed default example root."""
    text = str(root or "").strip()
    return text or DEFAULT_ROOT


def system_paths(root: str | Path, name: str) -> dict[str, str]:
    """Return all paths used by one adsorption system."""
    base = Path(normalize_root(str(root)))
    system = base / name
    opt = system / OPT_DIR
    sp = system / SP_DIR
    draw = system / DRAW_DIR
    return {
        "root": str(base),
        "system": str(system),
        "opt": str(opt),
        "sp": str(sp),
        "draw": str(draw),
        "cub": str(opt / CUB_DIR),
    }


def _find_inp(folder: Path, name: str) -> Path | None:
    """Prefer ``<name>.inp``; otherwise use the first existing .inp."""
    if not folder.is_dir():
        return None
    named = folder / f"{name}.inp"
    if named.is_file():
        return named
    candidates = sorted(p for p in folder.glob("*.inp") if p.is_file())
    return candidates[0] if candidates else None


def _find_root_inp(folder: Path, name: str) -> Path | None:
    """Find a starting geometry at the system root without entering stage dirs.

    The user's example uses ``CDs@尿素/CDs+尿素.inp``; the fixed system name
    is different, so the generic ``_find_inp`` fallback would work, but it is
    important never to pick up a generated stage input from a nested folder.
    """
    if not folder.is_dir():
        return None
    candidates = sorted(
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() == ".inp"
    )
    if not candidates:
        return None
    named = folder / f"{name}.inp"
    if named in candidates:
        return named
    return candidates[0]


def _find_out(folder: Path, inp: Path | None) -> Path | None:
    if inp is not None:
        candidate = inp.with_suffix(".out")
        if candidate.is_file():
            return candidate
    if not folder.is_dir():
        return None
    candidates = sorted(p for p in folder.glob("*.out") if p.is_file())
    return candidates[0] if candidates else None


def _gbw_for_out(out: Path | None) -> Path | None:
    if out is None:
        return None
    return out.with_suffix(".gbw")


def valid_out(path: str | Path | None, stage: str) -> bool:
    """Check ORCA's own termination markers, not just file existence."""
    out = Path(str(path or ""))
    if not out.is_file() or out.stat().st_size == 0:
        return False
    try:
        normal, converged = check_output_result(str(out))
    except OSError:
        return False
    if not normal:
        return False
    if stage == "opt" and converged is not True:
        return False
    if stage == "sp" and parse_final_energy(out) is None:
        return False
    return True


def valid_gbw(path: str | Path | None) -> bool:
    gbw = Path(str(path or ""))
    return bool(gbw.is_file() and gbw.stat().st_size > 0)


def valid_bmp(path: str | Path | None) -> bool:
    bmp = Path(str(path or ""))
    if not bmp.is_file() or bmp.stat().st_size == 0:
        return False
    try:
        with bmp.open("rb") as handle:
            return handle.read(2) == b"BM"
    except OSError:
        return False


def parse_final_energy(out: str | Path) -> float | None:
    """Read the last ``FINAL SINGLE POINT ENERGY`` value from an ORCA .out."""
    path = Path(out)
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    matches = ENERGY_RE.findall(text)
    if not matches:
        return None
    try:
        return float(matches[-1])
    except ValueError:
        return None


def adsorption_energy(energies: dict[str, float | None]) -> dict[str, float | None]:
    """Return Eads in Hartree / eV / kcal/mol, or all None when incomplete."""
    values = [energies.get(name) for name in SYSTEMS]
    if any(value is None for value in values):
        return {"hartree": None, "ev": None, "kcal": None}
    eads = (
        float(energies[COMPLEX_SYSTEM])
        - float(energies[BASE_SYSTEM])
        - float(energies[OXYGEN_SYSTEM])
    )
    return {
        "hartree": eads,
        "ev": eads * HARTREE_TO_EV,
        "kcal": eads * HARTREE_TO_KCAL,
    }


def scan_adsorption(root: str = "") -> dict[str, Any]:
    """Read-only inventory of the three systems and their current products."""
    base = normalize_root(root)
    result: dict[str, Any] = {
        "success": True, "root": base, "systems": [], "count": len(SYSTEMS),
        "excel": str(Path(base) / EXCEL_NAME),
        "excel_exists": (Path(base) / EXCEL_NAME).is_file(),
        "error": "",
    }
    if not Path(base).is_dir():
        result.update(success=False, error="氧吸附根目录不存在：" + base)
        return result

    for name in SYSTEMS:
        paths = system_paths(base, name)
        opt_dir, sp_dir = Path(paths["opt"]), Path(paths["sp"])
        opt_inp, sp_inp = _find_inp(opt_dir, name), _find_inp(sp_dir, name)
        opt_out, sp_out = _find_out(opt_dir, opt_inp), _find_out(sp_dir, sp_inp)
        opt_gbw, sp_gbw = _gbw_for_out(opt_out), _gbw_for_out(sp_out)
        bmp = Path(paths["draw"]) / f"{name}.bmp"
        cub_dir, draw_dir = Path(paths["cub"]), Path(paths["draw"])
        ho, lu = "", ""
        info = parse_homo_lumo(Path(paths["opt"]) / f"{opt_out.stem}.fch") if opt_out else {"homo": 0}
        if info.get("homo"):
            ho, lu = cube_names(int(info["homo"]))
        record = {
            "name": name,
            "paths": paths,
            "opt_inp": str(opt_inp or ""), "opt_out": str(opt_out or ""),
            "opt_gbw": str(opt_gbw or ""),
            "opt_done": valid_out(opt_out, "opt") and valid_gbw(opt_gbw),
            "sp_inp": str(sp_inp or ""), "sp_out": str(sp_out or ""),
            "sp_gbw": str(sp_gbw or ""),
            "sp_done": valid_out(sp_out, "sp") and valid_gbw(sp_gbw),
            "energy": parse_final_energy(sp_out) if sp_out else None,
            "bmp": str(bmp), "bmp_exists": valid_bmp(bmp),
            "cub_sources": [str(cub_dir / ho), str(cub_dir / lu)] if ho else [],
            "cub_copies": [str(draw_dir / ho), str(draw_dir / lu)] if ho else [],
            "cubs_copied": bool(ho and all(
                (draw_dir / item).is_file() and (draw_dir / item).stat().st_size > 0
                for item in (ho, lu)
            )),
        }
        result["systems"].append(record)
    return result


# ---------------------------------------------------------------------------
# Input preparation
# ---------------------------------------------------------------------------
def _coords_from_inp(path: Path) -> tuple[list[str], int, int, str]:
    coords, charge, mult = parse_inp_coordinates(path)
    return coords, charge, mult, str(path)


def _coords_from_xyz(path: Path) -> tuple[list[str], int, int, str]:
    coords, _ = read_xyz_coordinates(path)
    return coords, 0, 1, str(path)


def _coords_from_out(path: Path) -> tuple[list[str], int, int, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    block = extract_final_xyz(text)
    if not block:
        raise ValueError("OUT 中未找到最终坐标块")
    coords = [line.strip() for line in block.splitlines() if line.strip()]
    return coords, 0, 1, str(path)


def _geometry_for(root: str | Path, name: str, stage: str) -> tuple[list[str], int, int, str]:
    """Resolve starting geometry using the agreed priority order."""
    paths = system_paths(root, name)
    system_dir = Path(paths["system"])
    opt_dir = Path(paths["opt"])
    stage_dir = Path(paths[stage])

    root_inp = _find_root_inp(system_dir, name)
    opt_inp = _find_inp(opt_dir, name)

    def xyz_candidates(folder: Path) -> list[Path]:
        if not folder.is_dir():
            return []
        return sorted(
            p for p in folder.glob("*.xyz")
            if p.is_file() and "_trj" not in p.stem.lower()
        )

    def out_candidates(folder: Path) -> list[Path]:
        if not folder.is_dir():
            return []
        return sorted(p for p in folder.glob("*.out") if p.is_file())

    sequence: list[tuple[str, Path | None]] = []
    if stage == "opt":
        sequence = [
            ("inp", root_inp),
            ("xyz", next(iter(xyz_candidates(stage_dir)), None)),
            ("out", next(iter(out_candidates(stage_dir)), None)),
        ]
    else:
        named_xyz = opt_inp.with_suffix(".xyz") if opt_inp else None
        sequence = [
            ("xyz", named_xyz if named_xyz and named_xyz.is_file() else None),
            ("xyz", next(iter(xyz_candidates(opt_dir)), None)),
            ("out", next(iter(out_candidates(opt_dir)), None)),
            ("inp", root_inp),
            ("xyz", next(iter(xyz_candidates(stage_dir)), None)),
            ("out", next(iter(out_candidates(stage_dir)), None)),
        ]

    for kind, path in sequence:
        if path is None or not path.is_file():
            continue
        try:
            if kind == "inp":
                return _coords_from_inp(path)
            if kind == "xyz":
                return _coords_from_xyz(path)
            return _coords_from_out(path)
        except (OSError, ValueError):
            continue

    # Preserve charge/multiplicity from an existing input when available.
    for source in (opt_inp, root_inp):
        if source and source.is_file():
            try:
                _, charge, mult = parse_inp_coordinates(source)
                return [], charge, mult, str(source)
            except (OSError, ValueError):
                break
    raise ValueError(f"未找到可用于生成 {stage} .inp 的坐标（{name}）")


def ensure_stage_inp(
    root: str | Path, name: str, stage: str,
    nprocs: int = 1, maxcore: int = 2000,
) -> dict[str, Any]:
    """Return an existing stage .inp or generate one without touching old files."""
    if stage not in STAGE_DIRS:
        raise ValueError("未知阶段：" + stage)
    paths = system_paths(root, name)
    folder = Path(paths[stage])
    folder.mkdir(parents=True, exist_ok=True)
    existing = _find_inp(folder, name)
    if existing is not None:
        return {
            "inp": str(existing), "generated": False,
            "source": str(existing), "coords": 0,
        }
    coords, charge, mult, source = _geometry_for(root, name, stage)
    if not coords:
        raise ValueError(f"坐标为 empty，无法生成 {stage} .inp（{name}）")
    method = OPT_METHOD_LINE if stage == "opt" else SP_METHOD_LINE
    text = build_base_inp_text(coords, method, int(maxcore), int(nprocs), charge, mult)
    target = folder / f"{name}.inp"
    if target.exists():
        return {"inp": str(target), "generated": False,
                "source": source, "coords": len(coords)}
    target.write_text(text, encoding="utf-8")
    return {
        "inp": str(target), "generated": True,
        "source": source, "coords": len(coords),
    }


# ---------------------------------------------------------------------------
# Excel export
# ---------------------------------------------------------------------------
def _fmt(value: float | None, digits: int = 6) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def write_adsorption_excel(
    root: str | Path,
    energies: dict[str, float | None],
    path: str | Path | None = None,
) -> dict[str, Any]:
    """Write the agreed five-column workbook; lazy-imports openpyxl.

    The workbook is deterministic and contains three system rows plus the
    one adsorption-energy row. Missing energies are shown as ``—``.
    """
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font
    except ImportError as exc:  # pragma: no cover - full env has openpyxl
        return {"success": False, "error": "openpyxl 不可用：" + str(exc), "path": ""}

    target = Path(path) if path else Path(normalize_root(str(root))) / EXCEL_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    eads = adsorption_energy(energies)

    wb = Workbook()
    ws = wb.active
    ws.title = "吸附能汇总"
    headers = ["体系", "单点能(Hartree)", "Eads(Hartree)", "Eads(eV)", "Eads(kcal/mol)"]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")
    for name in SYSTEMS:
        ws.append([name, energies.get(name), "—", "—", "—"])
    ws.append([
        "吸附能", "—", eads["hartree"] if eads["hartree"] is not None else "—",
        eads["ev"] if eads["ev"] is not None else "—",
        eads["kcal"] if eads["kcal"] is not None else "—",
    ])
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, min_col=2, max_col=5):
        for cell in row:
            if isinstance(cell.value, (int, float)):
                cell.number_format = "0.000000"
            cell.alignment = Alignment(horizontal="right")
    for col, width in zip("ABCDE", (22, 22, 20, 16, 20)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    try:
        wb.save(str(target))
    except OSError as exc:
        return {"success": False, "error": "写入 Excel 失败：" + str(exc), "path": str(target)}
    return {
        "success": True, "path": str(target), "eads": eads,
        "summary": {
            "hartree": _fmt(eads["hartree"], 6),
            "ev": _fmt(eads["ev"], 6),
            "kcal": _fmt(eads["kcal"], 6),
        },
    }


# ---------------------------------------------------------------------------
# Face-on structure BMP (matches the user's 氧吸附.bmp example)
# ---------------------------------------------------------------------------
def build_tcl_script(
    cub_name: str = "structure.cub",
    rotate_x: str = "0", rotate_y: str = "0", scale: str = "1.3",
) -> str:
    """Pure-ASCII Tcl for a white, face-on CPK structure image.

    The example render contains the molecular skeleton only (no orbital
    isosurfaces), with VMD's usual element colours and the tan carbon from
    ``VMDrender.txt``. Two extracted cubes are still copied to ``画图`` per
    the user's request; the first cube supplies the identical geometry.
    """
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", str(cub_name or "structure.cub"))
    rx = re.sub(r"[^0-9.-]", "", str(rotate_x)) or "0"
    ry = re.sub(r"[^0-9.-]", "", str(rotate_y)) or "0"
    sc = re.sub(r"[^0-9.-]", "", str(scale)) or "1.3"
    return f"""# Generated by ChemSuite Pro - do not edit.
color Display Background white
display projection Orthographic
display depthcue off
display rendermode GLSL
axes location Off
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
light 3 on
mol delete all
mol new {name}
mol modstyle 0 top CPK 0.800000 0.300000 22.000000 22.000000
mol modcolor 0 top Name
mol modmaterial 0 top Opaque
display resetview
rotate x by {rx}
rotate y by {ry}
scale by {sc}
render Tachyon vmdscene.dat
quit
"""


def render_structure_bmp(
    cub: str | Path,
    target: str | Path,
    tools: dict[str, str],
    overwrite: bool = False,
    timeout: int = DEFAULT_TIMEOUT,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Render one cub's atoms as a face-on BMP via bundled VMD + Tachyon."""
    source = Path(cub)
    out = Path(target)
    record: dict[str, Any] = {
        "status": "failed", "bmp": str(out), "size": 0, "reason": "",
        "rotate_x": "0", "rotate_y": "0", "thin_axis": "",
    }
    if valid_bmp(out) and not overwrite:
        record.update(status="skipped", size=out.stat().st_size,
                      reason="BMP 已存在，跳过")
        return record
    if not tools.get("vmd") or not tools.get("tachyon"):
        record["reason"] = "未找到内置 VMD 或 Tachyon"
        return record
    if not source.is_file() or source.stat().st_size == 0:
        record["reason"] = "cub 文件不存在或为空"
        return record

    view = cube_view_rotation(source, fallback_x="0", fallback_y="0")
    record.update(thin_axis=view["thin_axis"], rotate_x=view["rotate_x"],
                  rotate_y=view["rotate_y"])
    work = Path(__import__("tempfile").mkdtemp(prefix="cs_adsbmp_"))
    fn = runner or vmd_default_runner
    try:
        local = work / "structure.cub"
        shutil.copy2(str(source), str(local))
        (work / "render.tcl").write_text(
            build_tcl_script("structure.cub", view["rotate_x"],
                             view["rotate_y"], "1.3"),
            encoding="ascii",
        )
        run1 = fn([tools["vmd"], "-e", "render.tcl", "-eofexit"],
                  str(work), timeout=timeout)
        scene = work / "vmdscene.dat"
        if not scene.is_file() or scene.stat().st_size == 0:
            record["reason"] = "VMD 未生成场景文件：" + str(
                run1.get("error") or run1.get("stdout", ""))[-300:]
            return record
        run2 = fn(tachyon_command(tools["tachyon"], DEFAULT_RES,
                                  DEFAULT_AASAMPLES), str(work), timeout=timeout)
        bmp = work / "vmdscene.bmp"
        if not valid_bmp(bmp):
            record["reason"] = "Tachyon 未生成有效 BMP：" + str(
                run2.get("error") or run2.get("stdout", ""))[-300:]
            return record
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(bmp), str(out))
        record.update(status="done", size=out.stat().st_size)
        return record
    except OSError as exc:
        record["reason"] = "渲染异常：" + str(exc)
        return record
    finally:
        shutil.rmtree(str(work), ignore_errors=True)


# ---------------------------------------------------------------------------
# Serial runner
# ---------------------------------------------------------------------------
class AdsorptionRunner:
    """Serial three-system ORCA + Excel + drawing workflow."""

    def __init__(self, job_factory: Callable[..., Any] | None = None) -> None:
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._job: Any | None = None
        self._job_factory = job_factory
        self._state = self._blank_state()

    @staticmethod
    def _blank_state() -> dict[str, Any]:
        systems = []
        for name in SYSTEMS:
            systems.append({
                "name": name, "status": "pending",
                "opt": "pending", "sp": "pending", "draw": "pending",
                "opt_inp": "", "sp_inp": "", "energy": None,
                "bmp": "", "reason": "", "notes": [],
            })
        return {
            "success": True, "running": False, "root": "", "overwrite": False,
            "total": len(SYSTEMS), "done": 0, "failed": 0, "skipped": 0,
            "current": "", "systems": systems, "excel": "",
            "excel_status": "pending", "logs": [],
            "started_at": None, "finished_at": None, "error": "",
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            snapshot = dict(self._state)
            snapshot["systems"] = [dict(item) for item in self._state["systems"]]
            snapshot["logs"] = list(self._state["logs"])
            snapshot["eads"] = adsorption_energy({
                item["name"]: item.get("energy") for item in self._state["systems"]
            })
            return snapshot

    def _log(self, level: str, text: str) -> None:
        with self._lock:
            self._state["logs"].append({
                "time": time.strftime("%H:%M:%S"), "level": level, "text": text,
            })
            if len(self._state["logs"]) > 300:
                self._state["logs"] = self._state["logs"][-300:]

    def _set(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)

    def _entry(self, name: str) -> dict[str, Any]:
        for item in self._state["systems"]:
            if item["name"] == name:
                return item
        raise KeyError(name)

    def _stage(self, name: str, stage: str, value: str, reason: str = "") -> None:
        with self._lock:
            entry = self._entry(name)
            entry[stage] = value
            if reason and value == "failed":
                entry["reason"] = reason
            if reason and len(entry["notes"]) < 12:
                entry["notes"].append(reason)

    def stop(self) -> dict[str, Any]:
        with self._lock:
            running = bool(self._state["running"])
            job = self._job
        if not running:
            return {"success": False, "error": "当前没有正在运行的氧吸附流程"}
        self._stop.set()
        if job is not None:
            try:
                job.stop()
            except Exception:
                pass
        self._log("warn", "收到停止请求，正在结束当前 ORCA 作业…")
        return {"success": True}

    def start(
        self,
        root: str = "",
        overwrite: bool = False,
        orca_path: str = "",
        extra_args: str = "",
        nprocs: int = 1,
        maxcore: int = 2000,
        converter_override: str = "",
        vmd_override: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            if self._state["running"]:
                return {"success": False, "error": "氧吸附流程已在运行"}
        base = normalize_root(root)
        if not Path(base).is_dir():
            return {"success": False, "error": "氧吸附根目录不存在：" + base}
        if not orca_path or not Path(orca_path).is_file():
            return {"success": False, "error": "请先在设置页选择有效的 orca.exe"}

        self._stop.clear()
        self._state = self._blank_state()
        self._set(running=True, root=base, overwrite=bool(overwrite))
        self._log("info", "开始氧吸附完整流程：" + base)
        self._thread = threading.Thread(
            target=self._run,
            args=(base, bool(overwrite), orca_path, extra_args,
                  int(nprocs), int(maxcore), converter_override, vmd_override),
            daemon=True,
        )
        self._thread.start()
        return {"success": True, "root": base, "overwrite": bool(overwrite)}

    # -- internal stages ---------------------------------------------------
    def _run_orca_stage(
        self, root: str, name: str, stage: str, orca_path: str, extra_args: str,
        nprocs: int, maxcore: int, overwrite: bool,
    ) -> bool:
        paths = system_paths(root, name)
        folder = Path(paths[stage])
        try:
            prep = ensure_stage_inp(root, name, stage, nprocs, maxcore)
        except (OSError, ValueError) as exc:
            self._stage(name, stage, "failed", str(exc))
            return False
        inp = Path(prep["inp"])
        out = inp.with_suffix(".out")
        gbw = inp.with_suffix(".gbw")
        with self._lock:
            entry = self._entry(name)
            entry[f"{stage}_inp"] = str(inp)
        if valid_out(out, stage) and valid_gbw(gbw) and not overwrite:
            self._stage(name, stage, "skipped", "已有有效 OUT/GBW，跳过")
            return True

        try:
            factory = self._job_factory
            if factory is None:
                from ..runner import OrcaJob
                factory = OrcaJob
            job = factory(orca_path, str(inp), str(out), extra_args or "",
                          cwd=str(folder))
        except Exception as exc:  # defensive: factory injected in tests
            self._stage(name, stage, "failed", "启动 ORCA 失败：" + str(exc))
            return False
        with self._lock:
            self._job = job
        self._stage(name, stage, "running")
        self._log("info", f"{name} {STAGE_LABELS[stage]} 开始")
        try:
            job.start()
            while True:
                if self._stop.is_set():
                    try:
                        job.stop()
                    except Exception:
                        pass
                    self._stage(name, stage, "failed", "用户停止")
                    return False
                state = str(getattr(job, "state", ""))
                if state not in ("idle", "running"):
                    break
                time.sleep(0.25)
            status = job.status()
            ok = (
                str(status.get("state")) == "finished"
                and bool(status.get("normal_end"))
                and (stage != "opt" or status.get("optimization_converged") is not False)
                and valid_gbw(gbw)
            )
            if ok:
                self._stage(name, stage, "done")
                self._log("info", f"{name} {STAGE_LABELS[stage]} 完成")
                return True
            reason = (
                "ORCA 未正常结束" if not status.get("normal_end")
                else "优化未收敛" if stage == "opt"
                and status.get("optimization_converged") is False
                else "未生成有效 GBW"
            )
            self._stage(name, stage, "failed", reason)
            self._log("error", f"{name} {STAGE_LABELS[stage]} 失败：{reason}")
            return False
        except Exception as exc:
            self._stage(name, stage, "failed", "ORCA 运行异常：" + str(exc))
            return False
        finally:
            with self._lock:
                self._job = None

    def _draw_system(
        self, root: str, name: str, overwrite: bool,
        orca_path: str, converter_override: str, vmd_override: str,
    ) -> bool:
        paths = system_paths(root, name)
        opt_dir = Path(paths["opt"])
        draw_dir = Path(paths["draw"])
        cub_dir = Path(paths["cub"])
        draw_dir.mkdir(parents=True, exist_ok=True)
        cub_dir.mkdir(parents=True, exist_ok=True)
        bmp = draw_dir / f"{name}.bmp"
        with self._lock:
            self._entry(name)["bmp"] = str(bmp)

        opt_inp = _find_inp(opt_dir, name)
        opt_out = _find_out(opt_dir, opt_inp)
        gbw = _gbw_for_out(opt_out)
        if not valid_gbw(gbw):
            self._stage(name, "draw", "failed", "未找到优化基态 GBW")
            return False

        converter = resolve_converter(orca_path, converter_override)
        multiwfn = resolve_multiwfn()
        tools = resolve_render_tools(vmd_override)
        if not converter or not multiwfn or not tools.get("vmd"):
            self._stage(name, "draw", "failed",
                        "缺少内置工具：orca_2mkl / Multiwfn / VMD")
            return False

        molden = opt_dir / (gbw.stem + MOLDEN_SUFFIX)
        if overwrite or not (molden.is_file() and molden.stat().st_size > 0):
            rec = gbw_convert_one({
                "name": name, "gbw": str(gbw), "basename": gbw.stem,
                "output": str(molden),
            }, converter, overwrite=overwrite)
            if rec.get("status") == "failed":
                self._stage(name, "draw", "failed", rec.get("reason", "GBW 转换失败"))
                return False
        fch = fch_path_for(molden)
        if overwrite or not (fch.is_file() and fch.stat().st_size > 0):
            rec = fch_convert_one({
                "name": name, "path": str(molden), "fch": str(fch),
            }, multiwfn, overwrite=overwrite)
            if rec.get("status") == "failed":
                self._stage(name, "draw", "failed", rec.get("reason", "FCH 转换失败"))
                return False
        info = parse_homo_lumo(fch)
        if not info.get("homo"):
            self._stage(name, "draw", "failed", info.get("error", "无法确定 HOMO/LUMO"))
            return False
        h_name, l_name = cube_names(int(info["homo"]))
        if overwrite or not all(
            (cub_dir / n).is_file() and (cub_dir / n).stat().st_size > 0
            for n in (h_name, l_name)
        ):
            rec = orb_convert_one({
                "name": name, "fch": str(fch), "work_dir": str(cub_dir),
                "homo": int(info["homo"]),
            }, multiwfn, overwrite=overwrite)
            if rec.get("status") == "failed":
                self._stage(name, "draw", "failed", rec.get("reason", "轨道 cub 生成失败"))
                return False

        copied = True
        for cube_name in (h_name, l_name):
            source = cub_dir / cube_name
            target = draw_dir / cube_name
            if not source.is_file() or source.stat().st_size == 0:
                self._stage(name, "draw", "failed", "缺少 cub：" + cube_name)
                return False
            if overwrite or not target.is_file() or target.stat().st_size == 0:
                try:
                    shutil.copy2(str(source), str(target))
                except OSError as exc:
                    self._stage(name, "draw", "failed", "复制 cub 失败：" + str(exc))
                    return False
            copied = copied and target.is_file() and target.stat().st_size > 0

        rec = render_structure_bmp(
            cub_dir / h_name, bmp, tools,
            overwrite=overwrite, timeout=DEFAULT_TIMEOUT,
        )
        if rec.get("status") == "failed":
            self._stage(name, "draw", "failed", rec.get("reason", "VMD 渲染失败"))
            return False
        self._stage(name, "draw", "done")
        self._log("info", f"{name} 画图完成" + ("（含 cub 复制）" if copied else ""))
        return True

    def _run(
        self, base: str, overwrite: bool, orca_path: str, extra_args: str,
        nprocs: int, maxcore: int, converter_override: str, vmd_override: str,
    ) -> None:
        self._set(started_at=time.time())
        try:
            for name in SYSTEMS:
                if self._stop.is_set():
                    break
                self._set(current=name)
                entry = self._entry(name)
                with self._lock:
                    entry["status"] = "running"
                opt_ok = self._run_orca_stage(
                    base, name, "opt", orca_path, extra_args,
                    nprocs, maxcore, overwrite,
                )
                sp_ok = False
                if opt_ok:
                    sp_ok = self._run_orca_stage(
                        base, name, "sp", orca_path, extra_args,
                        nprocs, maxcore, overwrite,
                    )
                else:
                    self._stage(name, "sp", "failed", "优化基态未完成，跳过单点能")
                energy = None
                if sp_ok:
                    sp_inp = Path(entry.get("sp_inp") or "")
                    energy = parse_final_energy(sp_inp.with_suffix(".out")) if sp_inp else None
                with self._lock:
                    entry["energy"] = energy
                if energy is None:
                    self._log("error", f"{name} 未能提取单点能")
                draw_ok = False
                if sp_ok and energy is not None:
                    draw_ok = self._draw_system(
                        base, name, overwrite, orca_path,
                        converter_override, vmd_override,
                    )
                else:
                    self._stage(name, "draw", "failed", "单点能未完成，跳过画图")
                status = "done" if opt_ok and sp_ok and energy is not None and draw_ok else "failed"
                with self._lock:
                    entry["status"] = status
                    if status == "done":
                        self._state["done"] += 1
                    else:
                        self._state["failed"] += 1

            energies = {
                name: self._entry(name).get("energy") for name in SYSTEMS
            }
            excel = write_adsorption_excel(base, energies)
            self._set(
                excel=str(excel.get("path") or ""),
                excel_status="done" if excel.get("success") else "failed",
            )
            if excel.get("success"):
                self._log("info", "吸附能汇总已写入：" + str(excel["path"]))
            else:
                self._log("error", "Excel 写入失败：" + str(excel.get("error")))
        except Exception as exc:  # keep the UI alive on any unexpected error
            self._set(success=False, error=str(exc))
            self._log("error", "流程异常：" + str(exc))
        finally:
            self._set(running=False, current="", finished_at=time.time())
