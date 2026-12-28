"""Batch conversion of ORCA .gbw wavefunctions to Molden input files.

The converter is ORCA's own ``orca_2mkl.exe``:

    orca_2mkl <basename> -molden        (run with cwd = the .gbw folder)

produces ``<basename>.molden.input`` next to the .gbw. Multiwfn is NOT
involved: its settings.ini merely points ``orca_2mklpath`` at this tool and
calls it when a user opens a .gbw. Doing the call here removes the need to
install or launch Multiwfn at all. ORCA itself is still required because
.gbw is its private binary format.

Each molecule gets one subfolder in the target root:

    <target_root>/<molecule>/<molecule>.molden.input

The converter path is derived from the configured orca.exe (same folder),
or can be overridden explicitly. Every subprocess call goes through an
injectable ``runner`` so tests can mock it without ORCA installed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

CREATE_NO_WINDOW = 0x08000000  # Win32: hide the converter console window

# Args passed to orca_2mkl. Kept as a constant so docs/tests stay in sync.
MOLDEN_ARGS = ("-molden",)
MOLDEN_SUFFIX = ".molden.input"
MOLDEN_DIR_NAME = "Multiwfn转换"  # v1.40: sibling output root name

# v1.43: the three optimisation stages sharing one source parent. Keys are
# stable config values; labels are the real folder names on disk.
STAGE_DIRS = (("base", "优化基态"), ("s1", "S1优化"), ("t1", "T1优化"))
STAGE_LABELS = dict(STAGE_DIRS)


def normalize_stages(stages: Any = None) -> list[str]:
    """Return an ordered list of valid stage keys (default: all three).

    A CSV string is accepted because some bridges serialise lists that way.
    An empty/invalid selection falls back to all three so a batch never runs
    with zero stages; the UI blocks unchecking the last remaining stage.
    """
    if not stages:
        return [key for key, _ in STAGE_DIRS]
    if isinstance(stages, str):
        stages = [part.strip() for part in stages.split(",")]
    valid = {key for key, _ in STAGE_DIRS}
    result: list[str] = []
    for item in stages:
        key = str(item).strip()
        if key in valid and key not in result:
            result.append(key)
    return result or [key for key, _ in STAGE_DIRS]


def stage_roots(source_root: str | Path) -> dict[str, str]:
    """Return ``{stage_key: <source parent>/<stage folder>}``.

    The user still types one path (the base optimisation root). Its parent is
    the common root that holds the three stage folders, e.g. ``D:\\...\\计算``.
    """
    raw = str(source_root or "").strip()
    if not raw:
        return {}
    parent = Path(raw).parent
    return {key: str(parent / name) for key, name in STAGE_DIRS}


def derive_molden_root(source_root: str | Path) -> str:
    """Return the sibling ``Multiwfn转换`` root next to ``source_root``.

    The source root is expected to be the folder that contains one subfolder
    per molecule (e.g. ``D:\\ORCA_Work\\优化基态``). The output root is placed
    next to it, never inside it, so the output folders cannot be mistaken for
    molecules on a later scan.
    """
    raw = str(source_root or "").strip()
    if not raw:
        return ""
    return str(Path(raw).parent / MOLDEN_DIR_NAME)


def ensure_molden_root(target_root: str | Path) -> tuple[bool, str]:
    """Create the output root when missing. Returns ``(created, error)``.

    An existing directory is not an error: ``created`` is False and no
    filesystem change is made. Failures are reported, never raised, so the
    caller can still fill the path and show a warning (v1.40 consensus Q5).
    """
    path = Path(str(target_root or "").strip())
    if not str(path):
        return False, "目标目录为空"
    if path.is_dir():
        return False, ""
    try:
        path.mkdir(parents=True, exist_ok=True)
        return True, ""
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


class ConverterNotFound(RuntimeError):
    """orca_2mkl.exe is missing or not configured."""


def resolve_converter(orca_path: str = "", override: str = "") -> str:
    """Return the path to orca_2mkl.exe.

    Priority: explicit override > same directory as the configured orca.exe.
    Returns an empty string when nothing usable is found (callers show a
    clear message; no exception at import/startup time).
    """
    for candidate in (override, orca_path):
        if candidate and str(candidate).strip():
            base = Path(str(candidate).strip())
            # A user may paste either orca.exe or orca_2mkl.exe directly.
            if base.name.lower() == "orca_2mkl.exe" and base.is_file():
                return str(base)
            sibling = base.parent / "orca_2mkl.exe" if base.suffix else base / "orca_2mkl.exe"
            if sibling.is_file():
                return str(sibling)
    return ""


def scan_gbw(source_root: str | Path, target_root: str | Path) -> dict[str, Any]:
    """List molecule folders with a usable .gbw and their conversion status.

    Only one level of subfolders is considered (same layout as all other
    stages: <root>/<molecule>/<molecule>.gbw). Files named *_trj.gbw or
    similar trajectory dumps are not produced by ORCA's optimisation, but
    are skipped defensively. A folder with several .gbw uses the one named
    after the folder, otherwise the first sorted match.
    """
    result: dict[str, Any] = {
        "success": True, "root": str(source_root), "target": str(target_root),
        "count": 0, "molecules": [], "skipped": [], "existing": 0,
    }
    src = Path(source_root)
    if not src.is_dir():
        result.update(success=False, error="优化基态根目录不存在")
        return result

    target = Path(target_root) if target_root else None
    # The output root may be nested inside the source root; never mistake it
    # for a molecule folder.
    target_resolved = target.resolve() if target else None
    for folder in sorted((p for p in src.iterdir() if p.is_dir()), key=lambda p: p.name):
        if target_resolved and folder.resolve() == target_resolved:
            continue
        candidates = sorted(
            p for p in folder.glob("*.gbw")
            if not p.name.lower().startswith("trj_") and "_trj" not in p.stem.lower()
        )
        named = [p for p in candidates if p.stem == folder.name]
        gbw = named[0] if named else (candidates[0] if candidates else None)
        if gbw is None:
            result["skipped"].append({"name": folder.name, "reason": "未找到 .gbw 文件"})
            continue
        out_dir = (target / folder.name) if target else None
        out_file = (out_dir / (folder.name + MOLDEN_SUFFIX)) if out_dir else None
        exists = bool(out_file and out_file.is_file() and out_file.stat().st_size > 0)
        if exists:
            result["existing"] += 1
        result["molecules"].append({
            "name": folder.name,
            "gbw": str(gbw),
            "basename": gbw.stem,
            "output": str(out_file) if out_file else "",
            "exists": exists,
            "size_mb": round(gbw.stat().st_size / (1024 * 1024), 2),
        })
    result["count"] = len(result["molecules"])
    return result


def scan_gbw_stages(
    source_root: str | Path,
    target_root: str | Path,
    stages: Any = None,
) -> dict[str, Any]:
    """v1.43: scan the selected stages under one common root.

    Layout per stage (same as the single-stage scanner)::

        <parent>/<stage label>/<molecule>/<molecule>.gbw
        -> <target root>/<stage label>/<molecule>/<molecule>.molden.input

    A stage folder that is missing or has no usable .gbw is reported in
    ``stage_status`` and does NOT abort the other stages (consensus Q7).
    Every molecule record carries ``stage`` and ``stage_label`` so the UI can
    add a stage column (consensus Q10).
    """
    result: dict[str, Any] = {
        "success": True, "root": str(source_root), "target": str(target_root),
        "count": 0, "molecules": [], "skipped": [], "existing": 0,
        "stage_status": [], "stages": normalize_stages(stages), "error": "",
    }
    parent = Path(str(source_root or "").strip()).parent
    if not str(source_root or "").strip() or not target_root:
        result.update(success=False, error="请选择优化基态根目录和 Molden 输出根目录")
        return result
    roots = stage_roots(source_root)
    target = Path(str(target_root))
    target_resolved = target.resolve()
    for key in result["stages"]:
        label = STAGE_LABELS[key]
        src = Path(roots[key])
        status: dict[str, Any] = {"stage": key, "stage_label": label, "root": str(src),
                                  "exists": src.is_dir(), "count": 0, "note": ""}
        if not src.is_dir():
            status["note"] = "目录不存在，已跳过"
            result["stage_status"].append(status)
            continue
        found = 0
        for folder in sorted((p for p in src.iterdir() if p.is_dir()), key=lambda p: p.name):
            # Never mistake the output root (or any stage subfolder of it) for
            # a molecule when roots are nested.
            if folder.resolve() == target_resolved or target_resolved in folder.resolve().parents:
                continue
            candidates = sorted(
                p for p in folder.glob("*.gbw")
                if not p.name.lower().startswith("trj_") and "_trj" not in p.stem.lower()
            )
            named = [p for p in candidates if p.stem == folder.name]
            gbw = named[0] if named else (candidates[0] if candidates else None)
            if gbw is None:
                result["skipped"].append({
                    "name": folder.name, "stage": key, "stage_label": label,
                    "reason": "未找到 .gbw 文件",
                })
                continue
            out_dir = target / label / folder.name
            out_file = out_dir / (folder.name + MOLDEN_SUFFIX)
            exists = bool(out_file.is_file() and out_file.stat().st_size > 0)
            if exists:
                result["existing"] += 1
            result["molecules"].append({
                "name": folder.name,
                "stage": key,
                "stage_label": label,
                "gbw": str(gbw),
                "basename": gbw.stem,
                "output": str(out_file),
                "exists": exists,
                "size_mb": round(gbw.stat().st_size / (1024 * 1024), 2),
            })
            found += 1
        status["count"] = found
        status["note"] = "" if found else "未找到含 .gbw 的分子，已跳过"
        result["stage_status"].append(status)
    result["count"] = len(result["molecules"])
    return result


def default_runner(cmd: list[str], cwd: str | Path, timeout: int) -> dict[str, Any]:
    """Run orca_2mkl once. Returns stdout/stderr/returncode; never raises."""
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    try:
        completed = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, **kwargs,
        )
        return {
            "ok": completed.returncode == 0,
            "returncode": completed.returncode,
            "stdout": (completed.stdout or "")[-1200:],
            "stderr": (completed.stderr or "")[-1200:],
        }
    except subprocess.TimeoutExpired as exc:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": f"转换超时（{timeout}s）: {exc}"}
    except OSError as exc:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": str(exc)}


def convert_one(
    item: dict[str, Any],
    converter: str,
    *,
    overwrite: bool = False,
    timeout: int = 300,
    runner: Callable[[list[str], str | Path, int], dict[str, Any]] = default_runner,
) -> dict[str, Any]:
    """Convert one .gbw. Returns a per-molecule result dict (never raises)."""
    name = item.get("name", "")
    gbw = Path(item["gbw"])
    basename = item.get("basename") or gbw.stem
    out_dir = Path(item["output"]).parent if item.get("output") else gbw.parent.parent / "Multiwfn转换" / name
    out_file = out_dir / (basename + MOLDEN_SUFFIX)
    record: dict[str, Any] = {
        "name": name,
        "stage": item.get("stage", ""),
        "stage_label": item.get("stage_label", ""),
        "output": str(out_file), "status": "pending",
        "reason": "", "stdout": "", "stderr": "",
    }
    if not converter or not Path(converter).is_file():
        record.update(status="failed", reason="未找到 orca_2mkl.exe（请在设置页指定 ORCA 路径或手动覆盖）")
        return record
    if not gbw.is_file():
        record.update(status="failed", reason=f"GBW 文件不存在: {gbw}")
        return record
    if out_file.is_file() and out_file.stat().st_size > 0 and not overwrite:
        record.update(status="skipped", reason="目标 Molden 文件已存在")
        return record

    cmd = [converter, basename, *MOLDEN_ARGS]
    try:
        call = runner(cmd, gbw.parent, int(timeout))
    except Exception as exc:  # noqa: BLE001 - a bad runner must not kill the batch
        record.update(status="failed", reason=f"转换调用异常: {exc}")
        return record
    record["stdout"] = call.get("stdout", "")
    record["stderr"] = call.get("stderr", "")
    if not call.get("ok"):
        record.update(status="failed", reason=f"orca_2mkl 返回码 {call.get('returncode')}: {call.get('stderr', '')[:200]}")
        return record

    produced = gbw.parent / (basename + MOLDEN_SUFFIX)
    if not produced.is_file() or produced.stat().st_size == 0:
        record.update(status="failed", reason="orca_2mkl 未生成有效的 Molden 文件")
        return record
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(produced), str(out_file))
    except (OSError, shutil.Error) as exc:
        record.update(status="failed", reason=f"写入输出目录失败: {exc}")
        return record
    record.update(status="done", size_mb=round(out_file.stat().st_size / (1024 * 1024), 2))
    return record


def convert_batch(
    items: list[dict[str, Any]],
    converter: str,
    *,
    overwrite: bool = False,
    concurrency: int = 1,
    timeout: int = 300,
    runner: Callable[[list[str], str | Path, int], dict[str, Any]] = default_runner,
) -> dict[str, Any]:
    """Convert many .gbw files concurrently. Order of results follows input."""
    summary: dict[str, Any] = {
        "success": True, "converter": converter, "total": len(items),
        "done": 0, "skipped": 0, "failed": 0, "results": [], "stages": [],
    }
    if not items:
        return summary
    if not converter or not Path(converter).is_file():
        summary.update(success=False, error="未找到 orca_2mkl.exe，请先配置 ORCA 路径")
        return summary

    workers = max(1, min(int(concurrency or 1), len(items), 7))
    results: list[dict[str, Any] | None] = [None] * len(items)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(convert_one, item, converter, overwrite=overwrite,
                        timeout=timeout, runner=runner): idx
            for idx, item in enumerate(items)
        }
        for future in as_completed(futures):
            idx = futures[future]
            try:
                results[idx] = future.result()
            except Exception as exc:  # noqa: BLE001
                results[idx] = {"name": items[idx].get("name", ""),
                                "stage": items[idx].get("stage", ""),
                                "stage_label": items[idx].get("stage_label", ""),
                                "status": "failed", "reason": f"未预期异常: {exc}"}

    for record in results:
        rec = record or {"name": "", "stage": "", "stage_label": "",
                         "status": "failed", "reason": "无结果"}
        summary["results"].append(rec)
        if rec.get("stage") and rec["stage"] not in summary["stages"]:
            summary["stages"].append(rec["stage"])
        key = {"done": "done", "skipped": "skipped", "failed": "failed"}.get(rec.get("status"), "failed")
        summary[key] += 1
    summary["success"] = summary["failed"] == 0 or summary["done"] > 0
    return summary
