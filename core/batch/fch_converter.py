"""Batch conversion of Molden wavefunction files to Gaussian .fch files.

Multiwfn performs the export through its interactive menu:

    load <file>.molden.input -> 100 -> 2 -> 7 -> <output path>

There is no official command-line switch for this, but the menu accepts
piped keystrokes. Two facts discovered on the real binary are handled here:

1. Paths sent through stdin MUST be GBK-encoded (the Fortran build reads the
   local code page); UTF-8 makes Multiwfn fail to create the output file.
2. After the export Multiwfn exits with a Fortran runtime error (return code
   24) because stdin reached EOF. The .fch file is nevertheless complete, so
   success is decided by the output file, never by the return code.

Multiwfn is bundled inside the onefile exe (Multiwfn.exe + libiomp5md.dll),
so no separate installation is needed. Its license explicitly permits free
distribution and embedding in other software; the original paper must be
cited (see the help page).
"""

from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

CREATE_NO_WINDOW = 0x08000000  # Win32: hide the Multiwfn console window
MENU_SEQUENCE = ("100", "2", "7")  # main -> Other functions -> Export -> .fch
MOLDEN_PATTERNS = ("*.molden.input", "*.molden")
FCH_SUFFIX = ".fch"
BUNDLE_DIR = "multiwfn"
# v1.43: the same three stage folder labels used by the GBW converter. The
# Molden root now holds one folder per stage, and FCH files are written next
# to their Molden source by fch_path_for().
STAGE_LABELS = {"base": "优化基态", "s1": "S1优化", "t1": "T1优化"}


class MultiwfnNotFound(RuntimeError):
    """Raised when no usable Multiwfn.exe can be located."""


def bundled_multiwfn() -> str:
    """Return the Multiwfn.exe bundled inside the onefile exe, or "".

    PyInstaller extracts ``datas`` into ``sys._MEIPASS`` at startup; that
    temporary directory is the *embedded* copy, not an external installation.
    """
    meipass = getattr(sys, "_MEIPASS", "")
    if not meipass:
        return ""
    candidate = Path(meipass) / BUNDLE_DIR / "Multiwfn.exe"
    try:
        return str(candidate) if candidate.is_file() else ""
    except OSError:
        return ""


def resolve_multiwfn(override: str = "") -> str:
    """Locate Multiwfn.exe.

    Priority (v1.42): bundled copy inside the exe > explicit override >
    development copy. The bundled copy always wins so a stale override left in
    config.json can never make the exe depend on an external installation.
    Returns "" when absent so the UI can show a clear hint instead of crashing.
    """
    candidates: list[Path] = []
    bundled = bundled_multiwfn()
    if bundled:
        candidates.append(Path(bundled))
    if override and str(override).strip():
        candidates.append(Path(str(override).strip()))
    # Development checkout: D:\ORCA_Work\ORCA_Runner_Pro\core\batch\...
    dev_root = Path(__file__).resolve().parents[2].parent
    candidates.append(dev_root / "Multiwfn_3.8_dev_bin_Win64" / "Multiwfn.exe")
    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return ""


def fch_path_for(molden_path: str | Path) -> Path:
    """Return the sibling .fch path for a Molden file.

    ``youhua.molden.input`` and ``youhua.molden`` both map to ``youhua.fch``.
    """
    path = Path(molden_path)
    name = path.name
    for suffix in (".molden.input", ".molden"):
        if name.lower().endswith(suffix):
            return path.with_name(name[: -len(suffix)] + FCH_SUFFIX)
    return path.with_suffix(FCH_SUFFIX)


def scan_molden(*roots: str | Path) -> dict[str, Any]:
    """Recursively find Molden files under the given roots.

    A molecule may have both ``*.molden.input`` and ``*.molden``; only one
    record is kept per output .fch path, preferring ``.molden.input``.
    """
    result: dict[str, Any] = {
        "success": True, "count": 0, "existing": 0, "molecules": [], "error": "",
    }
    valid = [Path(str(r)) for r in roots if str(r).strip()]
    if not valid:
        result.update(success=False, error="请先设置 Molden 输出根目录")
        return result
    missing = [str(r) for r in valid if not r.is_dir()]
    if missing:
        result.update(success=False, error="目录不存在：" + "、".join(missing))
        return result

    found: dict[str, dict[str, Any]] = {}
    for root in valid:
        for pattern in MOLDEN_PATTERNS:
            for path in root.rglob(pattern):
                if not path.is_file():
                    continue
                fch = fch_path_for(path)
                key = str(fch).lower()
                entry = {
                    "name": fch.stem,
                    "path": str(path),
                    "fch": str(fch),
                    "exists": fch.is_file() and fch.stat().st_size > 0,
                }
                previous = found.get(key)
                if previous is None or (
                    path.name.lower().endswith(".molden.input")
                    and not previous["path"].lower().endswith(".molden.input")
                ):
                    found[key] = entry

    molecules = sorted(found.values(), key=lambda m: (m["name"], m["path"]))
    result["molecules"] = molecules
    result["count"] = len(molecules)
    result["existing"] = sum(1 for m in molecules if m["exists"])
    return result


def scan_molden_stages(
    molden_root: str | Path,
    source_root: str | Path = "",
    stages: Any = None,
) -> dict[str, Any]:
    """v1.43: scan Molden files inside the selected stage folders.

    When the output root contains the three stage folders it scans only the
    selected ones and tags every record with ``stage`` / ``stage_label``.
    Legacy flat layouts (Molden directly under the root, or supplied via the
    source root) keep working and are tagged with an empty stage, so old
    batches and the existing regression tests are unaffected.
    """
    from .gbw_converter import normalize_stages  # local import: no cycle at load

    selected = normalize_stages(stages)
    root = Path(str(molden_root or "").strip())
    stage_map: dict[str, tuple[str, str]] = {}
    roots: list[str] = []
    stage_status: list[dict[str, Any]] = []
    if root.is_dir():
        for key in selected:
            label = STAGE_LABELS[key]
            folder = root / label
            exists = folder.is_dir()
            if exists:
                stage_map[str(folder.resolve())] = (key, label)
                roots.append(str(folder))
            stage_status.append({
                "stage": key, "stage_label": label, "root": str(folder),
                "exists": exists, "note": "" if exists else "目录不存在，已跳过",
            })
    if not roots:
        # Legacy flat layout: scan the root itself (old v1.41 behaviour).
        roots.append(str(root))
    if source_root and str(source_root).strip():
        roots.append(str(source_root))

    scan = scan_molden(*roots)

    def tag(path: str) -> tuple[str, str]:
        resolved = Path(path).resolve()
        for prefix, (key, label) in stage_map.items():
            try:
                resolved.relative_to(prefix)
                return key, label
            except ValueError:
                continue
        return "", ""

    for entry in scan.get("molecules", []):
        key, label = tag(entry.get("path", ""))
        entry["stage"] = key
        entry["stage_label"] = label
    scan["stages"] = selected
    scan["stage_status"] = stage_status
    return scan


def default_runner(
    cmd: list[str], stdin_bytes: bytes, cwd: str, timeout: int
) -> dict[str, Any]:
    """Run Multiwfn with piped keystrokes.

    A non-zero return code is reported but is NOT treated as failure by the
    caller: EOF always terminates the Fortran program with an error.
    """
    try:
        proc = subprocess.run(
            cmd, input=stdin_bytes, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, cwd=cwd, timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        return {
            "ok": True, "returncode": proc.returncode,
            "stdout": proc.stdout.decode("gbk", "replace")[-4000:],
            "stderr": "",
        }
    except subprocess.TimeoutExpired as exc:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": "超时", "error": str(exc)}
    except OSError as exc:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": str(exc), "error": str(exc)}


def convert_one(
    item: dict[str, Any],
    multiwfn: str,
    overwrite: bool = False,
    timeout: int = 300,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Export one Molden file to .fch. Success is decided by the output file."""
    name = item.get("name", "")
    fch = Path(item.get("fch", ""))
    molden = Path(item.get("path", ""))
    record = {
        "name": name, "stage": item.get("stage", ""),
        "stage_label": item.get("stage_label", ""),
        "output": str(fch), "status": "failed", "size_mb": 0.0, "reason": "",
    }
    if not molden.is_file():
        record["reason"] = "Molden 源文件不存在"
        return record
    if fch.is_file() and fch.stat().st_size > 0 and not overwrite:
        record.update(status="skipped", size_mb=round(fch.stat().st_size / 1048576, 3),
                      reason="已存在，跳过")
        return record

    # Paths must be GBK-encoded on the pipe; see module docstring.
    payload = "\n".join(list(MENU_SEQUENCE) + [str(fch), ""]).encode("gbk")
    fn = runner or default_runner
    try:
        run = fn([str(multiwfn), str(molden)], payload, str(Path(multiwfn).parent), timeout)
    except Exception as exc:  # noqa: BLE001
        record["reason"] = f"调用 Multiwfn 异常: {exc}"
        return record
    if not run.get("ok", False):
        record["reason"] = "Multiwfn 调用失败：" + str(run.get("error") or run.get("stderr") or "未知原因")
        return record

    if fch.is_file() and fch.stat().st_size > 0:
        record.update(status="done", size_mb=round(fch.stat().st_size / 1048576, 3))
        return record
    tail = str(run.get("stderr") or run.get("stdout") or "").strip().splitlines()
    record["reason"] = "未生成 FCH 文件" + ("：" + tail[-1][:120] if tail else "")
    return record


def convert_batch(
    items: list[dict[str, Any]],
    multiwfn: str,
    overwrite: bool = False,
    concurrency: int = 2,
    timeout: int = 300,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Convert Molden files concurrently; one failure never aborts the batch."""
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
                    "status": "failed",
                    "output": items[idx].get("fch", ""), "reason": f"未预期异常: {exc}",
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
