"""Runtime data location and one-time migration away from the exe folder.

v1.37: settings and logs no longer appear beside the exe. They live in a
per-user APPDATA home (survives upgrades). On the first launch after upgrading,
legacy files are copied to the new home, verified, and the originals are moved
to the Windows recycle bin (recoverable).

v1.46: the app was renamed to ChemSuite Pro, so the data home moved from
%APPDATA%/ORCA_Runner_Pro to %APPDATA%/ChemSuite_Pro. The same copy-verify-
recycle routine is reused with a distinct marker so existing users keep every
setting (paths, stage selections, thresholds) across the rename.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import Any

# Files/directories that earlier versions kept beside the exe.
LEGACY_NAMES = (
    "config.json",
    "method_presets.json",
    "pipeline_state.json",
    "logs",
    "selftest.json",
)
MARKER_NAME = ".migrated_v137"
# v1.46 rename: new home + distinct marker so the v1.37 migration runs once
# from the exe folder, then the v1.46 migration runs once from the old APPDATA.
NEW_HOME_NAME = "ChemSuite_Pro"
OLD_HOME_NAME = "ORCA_Runner_Pro"
NEW_MARKER_NAME = ".migrated_v146"


def _appdata_root() -> str:
    return os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".orca_runner")


def default_data_home() -> str:
    """Return %APPDATA%/ChemSuite_Pro (fallback: ~/.orca_runner/ChemSuite_Pro)."""
    return os.path.join(_appdata_root(), NEW_HOME_NAME)


def legacy_appdata_home() -> str:
    """Return the pre-v1.46 %APPDATA%/ORCA_Runner_Pro home."""
    return os.path.join(_appdata_root(), OLD_HOME_NAME)


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _same_content(src: Path, dst: Path) -> bool:
    """Compare by hash, never by size: equal-size edits must not be recycled."""
    try:
        if src.is_dir():
            if not dst.is_dir():
                return False
            src_files = sorted(p.relative_to(src) for p in src.rglob("*") if p.is_file())
            dst_files = sorted(p.relative_to(dst) for p in dst.rglob("*") if p.is_file())
            if src_files != dst_files:
                return False
            return all(_file_hash(src / rel) == _file_hash(dst / rel) for rel in src_files)
        if not dst.is_file():
            return False
        return _file_hash(src) == _file_hash(dst)
    except OSError:
        return False


def migrate_legacy_data(
    legacy_home: str | Path, data_home: str | Path, marker_name: str | None = None,
) -> dict[str, Any]:
    """Copy legacy runtime files to data_home, then recycle the originals.

    Idempotent: a marker file in data_home prevents a second migration. A
    failed recycle keeps both copies and leaves the marker absent so the next
    launch retries. Never overwrites a file already present in data_home.

    v1.46: ``marker_name`` lets the rename migration reuse this routine with a
    distinct marker; the default keeps the original v1.37 call signature.
    """
    legacy = Path(legacy_home)
    target = Path(data_home)
    report: dict[str, Any] = {
        "data_home": str(target),
        "copied": [], "recycled": [], "skipped": [], "errors": [],
    }
    try:
        target.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        report["errors"].append(f"无法创建数据目录 {target}: {exc}")
        return report

    marker = target / (marker_name or MARKER_NAME)
    if marker.exists():
        report["skipped"].append("already migrated")
        return report

    # v1.16 kept pipeline_state.json inside an "output" subfolder.
    pairs: list[tuple[str, Path]] = [(name, legacy / name) for name in LEGACY_NAMES]
    pairs.append(("pipeline_state.json", legacy / "output" / "pipeline_state.json"))

    for name, src in pairs:
        if not src.exists():
            continue
        dst = target / name
        if not dst.exists():
            try:
                if src.is_dir():
                    shutil.copytree(src, dst)
                else:
                    shutil.copy2(src, dst)
                report["copied"].append(name)
            except Exception as exc:
                report["errors"].append(f"{name}: 复制失败: {exc}")
                continue
        if not _same_content(src, dst):
            report["errors"].append(f"{name}: 复制内容校验失败，源文件保留")
            continue

    if not report["errors"]:
        from core.batch.cleanup_runner import move_to_recycle_bin

        for name, src in pairs:
            if not src.exists():
                continue
            ok, error = move_to_recycle_bin(src)
            if ok:
                report["recycled"].append(name)
            else:
                report["errors"].append(f"{name}: 移入回收站失败: {error}")

    if not report["errors"]:
        try:
            marker.write_text(
                (marker_name or MARKER_NAME) + " runtime data migration\n", encoding="utf-8"
            )
        except Exception as exc:
            report["errors"].append(f"写入迁移标记失败: {exc}")

    return report
