"""Batch orbital cube export from NTO .fch files via bundled Multiwfn.

v1.50: given an NTO wavefunction (.fch) produced by v1.49, Multiwfn's menu
path

    load <mol>S1NTOs.fch -> 200 -> 3 -> <homo>-<lumo> -> 2 -> 1

exports the HOMO and LUMO orbital wavefunctions as cube files named
``orb000042.cub`` / ``orb000043.cub`` in the current folder.  The two orbit
indices are read directly from the .fch header (``Number of alpha
electrons``) instead of the interactive menu 0, which would open a GUI that
cannot be automated and would require the user to note the numbers by hand.
This was verified against the real Multiwfn 3.8 binary on molecules with
HOMO=42, 33 and 29 -- the exported cube numbers always match alpha electrons.

Verification facts (real Multiwfn 3.8, user's machine):
  * The 5-key sequence ``200/3/<range>/2/1`` reliably produces both cubes.
  * Multiwfn exits with Fortran code 24 (EOF on CONIN$) after finishing; this
    is expected and identical to the v1.47/v1.48 behaviour -- success is
    decided by non-empty cube files, never by the return code.
  * Running with cwd set to the molecule's NTO folder writes the cubes
    straight into the target directory, so no external showorb.bat and no
    file moving is needed.  No script file is created on the user's disk.

Paths on stdin must be GBK-encoded; the Fortran build silently fails on UTF-8.
Multiwfn is embedded in the onefile exe, so no separate installation is needed.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from .hole_electron_converter import (
    default_runner as he_default_runner,
    diagnostic_lines,
)
from .nto_converter import NTO_DIR_NAME, NTO_STAGES, NTO_STAGE_LABELS

ALPHA_RE = re.compile(r"Number of alpha electrons\s+I\s+(\d+)", re.IGNORECASE)


def normalize_orbital_cube_stages(stages: Any = None) -> list[str]:
    """Return an ordered list of valid stage keys (default: s1 and t1)."""
    from .hole_electron_converter import normalize_he_stages
    return normalize_he_stages(stages)


def parse_homo_lumo(fch: str | Path) -> dict[str, Any]:
    """Read the HOMO/LUMO orbit indices from a .fch header.

    HOMO = ``Number of alpha electrons`` and LUMO = HOMO + 1.  NTO .fch files
    are closed-shell (alpha == beta), so this is exact for both S1 and T1.
    Returns ``{"homo": int, "lumo": int, "error": str}``.
    """
    info: dict[str, Any] = {"homo": 0, "lumo": 0, "error": ""}
    try:
        with open(fch, "rb") as fh:
            head = fh.read(4000).decode("gbk", "replace")
    except OSError as exc:
        info["error"] = "读取 .fch 失败：" + str(exc)
        return info
    match = ALPHA_RE.search(head)
    if not match:
        info["error"] = "未找到 alpha electrons 字段，无法确定轨道编号"
        return info
    homo = int(match.group(1))
    if homo <= 0:
        info["error"] = "alpha electrons 非法：" + str(homo)
        return info
    info.update(homo=homo, lumo=homo + 1)
    return info


def cube_names(homo: int) -> tuple[str, str]:
    """Multiwfn names cubes as ``orb%06d.cub`` (e.g. 42 -> orb000042.cub)."""
    return f"orb{homo:06d}.cub", f"orb{homo + 1:06d}.cub"


def build_payload(homo: int) -> bytes:
    """Return the GBK keystroke sequence for one HOMO/LUMO cube export."""
    seq = ["200", "3", f"{homo}-{homo + 1}", "2", "1"]
    return ("\n".join(seq) + "\n").encode("gbk")


def scan_orbital_cubes(
    output_root: str | Path,
    stages: Any = None,
) -> dict[str, Any]:
    """List NTO .fch files under ``<output_root>/<stage>/<mol>/`` and their cub status.

    Cube files are written into the same NTO molecule folder (the .fch's
    parent), matching the user's example output paths.
    """
    result: dict[str, Any] = {
        "success": True, "output_root": str(output_root),
        "count": 0, "molecules": [], "skipped": [], "existing": 0,
        "stage_status": [], "stages": normalize_orbital_cube_stages(stages),
        "error": "",
    }
    root = Path(str(output_root or "").strip())
    if not str(output_root or "").strip():
        result.update(success=False, error="请选择 NTO 输出根目录")
        return result
    if not root.is_dir():
        result.update(success=False, error="NTO 输出根目录不存在：" + str(root))
        return result

    for key in result["stages"]:
        label = NTO_STAGE_LABELS[key]
        # output_root IS the 自然轨道跃迁 folder; stage folders sit directly
        # under it, so no additional NTO_DIR_NAME level is inserted here.
        stage_dir = root / label
        status: dict[str, Any] = {
            "stage": key, "stage_label": label,
            "stage_root": str(stage_dir),
            "exists": stage_dir.is_dir(), "count": 0, "note": "",
        }
        if not status["exists"]:
            status["note"] = "阶段目录不存在，已跳过"
            result["stage_status"].append(status)
            continue
        found = 0
        for folder in sorted((p for p in stage_dir.iterdir() if p.is_dir()),
                             key=lambda p: p.name):
            nto = folder / (folder.name + ("S1NTOs.fch" if key == "s1" else "T1NTOs.fch"))
            if not nto.is_file():
                record = {
                    "name": folder.name, "stage": key, "stage_label": label,
                    "fch": str(nto), "work_dir": str(folder),
                    "reason": "缺少 NTO .fch",
                }
                result["skipped"].append(record)
                continue
            info = parse_homo_lumo(nto)
            if info["error"]:
                record = {
                    "name": folder.name, "stage": key, "stage_label": label,
                    "fch": str(nto), "work_dir": str(folder),
                    "reason": info["error"],
                }
                result["skipped"].append(record)
                continue
            homo = info["homo"]
            h_name, l_name = cube_names(homo)
            h_path, l_path = folder / h_name, folder / l_name
            h_ok = h_path.is_file() and h_path.stat().st_size > 0
            l_ok = l_path.is_file() and l_path.stat().st_size > 0
            record = {
                "name": folder.name, "stage": key, "stage_label": label,
                "fch": str(nto), "work_dir": str(folder),
                "homo": homo, "lumo": homo + 1,
                "homo_cube": str(h_path), "lumo_cube": str(l_path),
                "cubes": [h_name, l_name],
                "exists": h_ok and l_ok,
            }
            if record["exists"]:
                result["existing"] += 1
            result["molecules"].append(record)
            found += 1
        status["count"] = found
        status["note"] = "" if found else "未找到 NTO .fch，已跳过"
        result["stage_status"].append(status)
    result["count"] = len(result["molecules"])
    return result


default_runner = he_default_runner


def convert_one(
    item: dict[str, Any],
    multiwfn: str,
    overwrite: bool = False,
    timeout: int = 600,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Export HOMO/LUMO cubes for one NTO .fch.  Success = both cubes non-empty."""
    name = item.get("name", "")
    fch = Path(item.get("fch", ""))
    work_dir = Path(item.get("work_dir", "") or fch.parent)
    homo = item.get("homo") or 0
    if not isinstance(homo, int) or homo <= 0:
        info = parse_homo_lumo(fch)
        homo = info["homo"]
    h_name, l_name = cube_names(homo) if homo > 0 else ("", "")
    h_cube = work_dir / h_name if h_name else work_dir
    l_cube = work_dir / l_name if l_name else work_dir
    record: dict[str, Any] = {
        "name": name, "stage": item.get("stage", ""),
        "stage_label": item.get("stage_label", ""),
        "output": str(work_dir), "work_dir": str(work_dir),
        "homo": homo, "lumo": homo + 1 if homo > 0 else 0,
        "cubes": [h_name, l_name] if h_name else [],
        "status": "failed", "homo_mb": 0.0, "lumo_mb": 0.0,
        "reason": "",
    }
    if not fch.is_file():
        record["reason"] = "缺少 NTO .fch 文件"
        return record
    if homo <= 0:
        record["reason"] = item.get("reason") or parse_homo_lumo(fch)["error"] or "无法确定轨道编号"
        return record

    def sizes() -> tuple[int, int]:
        # Judge by raw byte size; MB values are only for display.  Rounding
        # bytes/MB to 3 decimals would turn a small-but-valid file into 0.0.
        h = h_cube.stat().st_size if h_cube.is_file() else 0
        l = l_cube.stat().st_size if l_cube.is_file() else 0
        return h, l

    def mb(n: int) -> float:
        return round(n / 1048576, 3)

    h0, l0 = sizes()
    if h0 > 0 and l0 > 0 and not overwrite:
        record.update(status="skipped", homo_mb=mb(h0), lumo_mb=mb(l0),
                      reason="cub 已存在，跳过")
        return record

    try:
        work_dir.mkdir(parents=True, exist_ok=True)
        if overwrite:
            # Remove stale cubes so a mid-run failure cannot be mistaken for
            # a fresh success when Multiwfn writes only one of the two files.
            for cube in (h_cube, l_cube):
                if cube.is_file():
                    cube.unlink()
    except OSError as exc:
        record["reason"] = "准备工作目录失败：" + str(exc)
        return record

    fn = runner or default_runner
    # cwd is the molecule's NTO folder: Multiwfn writes orb*.cub straight into
    # the target directory, so no external .bat and no moving is required.
    try:
        run = fn([str(multiwfn), str(fch)], build_payload(homo),
                 str(work_dir), timeout)
    except Exception as exc:  # noqa: BLE001
        record["reason"] = f"调用 Multiwfn 异常: {exc}"
        return record
    if not run.get("ok", False):
        record["reason"] = "Multiwfn 调用失败：" + str(
            run.get("error") or run.get("stderr") or "未知原因"
        )
        return record

    stdout = str(run.get("stdout") or "")
    h_bytes, l_bytes = sizes()
    record["homo_mb"], record["lumo_mb"] = mb(h_bytes), mb(l_bytes)
    if h_bytes > 0 and l_bytes > 0:
        record["status"] = "done"
        return record

    hints = list(run.get("diagnostics") or []) or diagnostic_lines(stdout)
    tail = stdout.strip().splitlines()
    detail = "；".join(hints[:2]) if hints else (tail[-1][:120] if tail else "")
    missing = [n for n, ok in ((h_name, h_bytes > 0), (l_name, l_bytes > 0)) if not ok]
    record["reason"] = "未生成 " + "、".join(missing) + ("：" + detail if detail else "")
    return record


def convert_batch(
    items: list[dict[str, Any]],
    multiwfn: str,
    overwrite: bool = False,
    concurrency: int = 1,
    timeout: int = 600,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Export cubes concurrently; one molecule's failure never aborts the batch."""
    summary: dict[str, Any] = {
        "success": True, "multiwfn": multiwfn, "total": len(items),
        "done": 0, "skipped": 0, "failed": 0, "results": [], "stages": [],
    }
    if not items:
        return summary
    if not multiwfn or not Path(multiwfn).is_file():
        summary.update(success=False, error="未找到 Multiwfn.exe")
        return summary
    workers = max(1, min(int(concurrency or 1), len(items), 7))
    slots: list[dict[str, Any] | None] = [None] * len(items)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(convert_one, item, multiwfn, overwrite=overwrite,
                        timeout=timeout, runner=runner): idx
            for idx, item in enumerate(items)
        }
        for future in as_completed(futures):
            idx = futures[future]
            try:
                slots[idx] = future.result()
            except Exception as exc:  # noqa: BLE001
                slots[idx] = {
                    "name": items[idx].get("name", ""),
                    "stage": items[idx].get("stage", ""),
                    "stage_label": items[idx].get("stage_label", ""),
                    "status": "failed", "reason": f"未预期异常: {exc}",
                }
    for record in slots:
        rec = record or {"name": "", "stage": "", "stage_label": "",
                         "status": "failed", "reason": "无结果"}
        summary["results"].append(rec)
        if rec.get("stage") and rec["stage"] not in summary["stages"]:
            summary["stages"].append(rec["stage"])
        key = {"done": "done", "skipped": "skipped", "failed": "failed"}.get(rec.get("status"), "failed")
        summary[key] += 1
    summary["success"] = summary["done"] > 0 or summary["skipped"] > 0
    return summary
