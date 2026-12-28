"""Six-directory molecule alignment audit (v1.31).

The user asks for a final check that the six stage directories contain exactly
the same molecule folders.  Any molecule that is missing from at least one
stage is removed from ALL six directories (its whole folder goes to the
Windows recycle bin, recoverable).

Safety contract:
  * ``audit_directories`` is strictly read-only - it never moves or writes.
  * ``apply_alignment`` requires an explicit ``confirm`` flag AND a token
    produced by a fresh audit; it re-scans immediately before acting and
    refuses if the directory set changed since the preview.
  * Only DIRECT child folders of the six resolved stage roots are eligible.
  * If the intersection is empty (e.g. a stage directory is missing or empty),
    execution is refused - deleting every molecule is never the intent.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .cleanup_runner import move_to_recycle_bin
from .pipeline import (
    STAGE_ORDER, STAGE_LABELS, default_targets, normalize_stages, stage_mode,
)

# Names that must never be treated as a removable molecule folder.
_FORBIDDEN_NAMES = {"", ".", ".."}


def resolve_stage_roots(source_root: str | Path, targets: dict[str, str] | None = None) -> dict[str, str]:
    """Resolve the six stage roots from the base root plus saved overrides.

    ``base`` is always the exact source root (it may be named arbitrarily),
    while the other five are derived as siblings unless explicitly overridden.
    """
    base = Path(source_root).resolve()
    roots = default_targets(base)
    roots["base"] = str(base)
    for stage, value in (targets or {}).items():
        if stage in STAGE_ORDER and value:
            roots[stage] = str(Path(value))
    return {stage: str(Path(roots[stage])) for stage in STAGE_ORDER}


def _child_dirs(root: str) -> tuple[list[str], bool]:
    """Return (sorted direct subdirectory names, exists) for one stage root."""
    folder = Path(root)
    if not folder.is_dir():
        return [], False
    try:
        names = sorted(
            child.name for child in folder.iterdir()
            if child.is_dir() and child.name not in _FORBIDDEN_NAMES
        )
    except OSError:
        return [], False
    return names, True


def _safe_children(roots: dict[str, str]) -> dict[str, set[str]]:
    """Map every stage to the set of direct child folder names that exist."""
    result: dict[str, set[str]] = {}
    for stage in STAGE_ORDER:
        names, _exists = _child_dirs(roots[stage])
        result[stage] = set(names)
    return result


def _collections(
    sets: dict[str, set[str]], stages: tuple[str, ...] | list[str],
) -> tuple[set[str], set[str]]:
    """Intersect/union only the stages in scope (v1.35: five-mode skips freq)."""
    stages = tuple(stages)
    if not stages:
        return set(), set()
    common = set.intersection(*(sets[s] for s in stages))
    union = set.union(*(sets[s] for s in stages))
    return common, union


def _token(payload: dict[str, Any]) -> str:
    """Stable digest of the audited state, used to bind preview to execution."""
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def audit_directories(
    source_root: str | Path, targets: dict[str, str] | None = None, mode: Any = None,
) -> dict[str, Any]:
    """Read-only preview of the stage-directory alignment state.

    v1.35: only the stages selected for the current run take part in the
    intersection and in removal. In five-stage mode ``freq`` is out of scope -
    it is shown for information but can neither shrink the common set nor
    authorise deleting molecules from the five active directories.
    """
    if not str(source_root or "").strip():
        return {"success": False, "error": "请先选择优化基态根目录"}
    active = normalize_stages(mode)
    in_scope = set(active)
    roots = resolve_stage_roots(source_root, targets)
    sets = _safe_children(roots)
    common, union = _collections(sets, active)
    remove_names = sorted(union - common)

    dirs: list[dict[str, Any]] = []
    for stage in STAGE_ORDER:
        names, exists = _child_dirs(roots[stage])
        dirs.append({
            "stage": stage,
            "label": STAGE_LABELS[stage],
            "path": roots[stage],
            "exists": exists,
            "count": len(names),
            "molecules": names,
            "in_scope": stage in in_scope,
        })

    removals = []
    for name in remove_names:
        stages = [stage for stage in active if name in sets[stage]]
        removals.append({
            "name": name,
            "stages": stages,
            "folders": [str(Path(roots[stage]) / name) for stage in stages],
        })

    missing_dirs = [
        entry["label"] for entry in dirs
        if not entry["exists"] and entry["in_scope"]
    ]
    empty_common = not common
    # Never allow a wipe: an empty intersection means at least one in-scope
    # stage has zero molecules, usually a missing/misconfigured directory.
    safe = bool(common) and all(
        entry["exists"] for entry in dirs if entry["in_scope"]
    )
    if empty_common:
        reason = "交集为空：至少一个所选阶段目录缺失或没有共同分子；为避免误删全部分子，已禁止执行对齐。"
    elif missing_dirs:
        reason = "以下阶段目录不存在：" + "、".join(missing_dirs) + "；请先检查目录配置。"
    else:
        reason = ""

    state = {
        "roots": roots,
        "active": list(active),
        "common": sorted(common),
        "remove": removals,
    }
    return {
        "success": True,
        "source_root": str(Path(source_root).resolve()),
        "dirs": dirs,
        "active_stages": list(active),
        "stage_mode": stage_mode(active),
        "scope_count": len(active),
        "common_count": len(common),
        "remove_count": len(removals),
        "remove": removals,
        "missing_dirs": missing_dirs,
        "empty_common": empty_common,
        "aligned": not removals,
        "safe": safe,
        "reason": reason,
        "token": _token(state),
    }


def apply_alignment(
    source_root: str | Path,
    targets: dict[str, str] | None = None,
    confirm: bool = False,
    token: str = "",
    log_dir: str | Path | None = None,
    mode: Any = None,
) -> dict[str, Any]:
    """Move misaligned molecule folders to the recycle bin.

    Requires BOTH ``confirm`` and a token matching a fresh audit, so a stale
    preview can never authorise a different batch of deletions. The mode is
    part of the audited state: a preview made in five-stage mode cannot be
    replayed in six-stage mode (which would delete from the freq folder).
    """
    if not confirm:
        return {"success": False, "error": "需要二次确认后才能执行对齐"}
    preview = audit_directories(source_root, targets, mode)
    if not preview.get("success"):
        return preview
    if not preview["safe"]:
        return {"success": False, "error": preview["reason"], "preview": preview}
    if str(token or "") != preview["token"]:
        return {
            "success": False,
            "error": "目录状态在预览之后发生变化，请重新执行最终检验再确认。",
            "preview": preview,
        }
    if preview["aligned"]:
        return {
            "success": True, "moved": 0, "moved_count": 0, "failed": [],
            "failed_count": 0, "aligned": True,
            "message": f"所选 {preview['scope_count']} 个目录已一一对应，无需移除任何分子。", "preview": preview,
        }

    roots = resolve_stage_roots(source_root, targets)
    moved: list[dict[str, str]] = []
    failed: list[dict[str, str]] = []
    from core import run_log

    for item in preview["remove"]:
        name = item["name"]
        for stage, folder in zip(item["stages"], item["folders"]):
            target = Path(folder)
            # Guard: only a direct child of the expected stage root is eligible.
            expected_parent = Path(roots[stage]).resolve()
            try:
                if name in _FORBIDDEN_NAMES or target.name != name or target.parent.resolve() != expected_parent:
                    failed.append({"name": name, "stage": stage, "path": folder, "error": "路径校验失败，已跳过"})
                    continue
            except OSError as exc:
                failed.append({"name": name, "stage": stage, "path": folder, "error": str(exc)})
                continue
            ok, error = move_to_recycle_bin(target)
            if ok:
                moved.append({"name": name, "stage": stage, "path": folder})
                run_log.append(
                    log_dir, "info",
                    f"最终检验：{STAGE_LABELS[stage]} 中的 {name} 已移入回收站（{stage_mode(normalize_stages(mode))}模式对齐）",
                    "directory_audit",
                )
            else:
                failed.append({"name": name, "stage": stage, "path": folder, "error": error})
                run_log.append(
                    log_dir, "error",
                    f"最终检验：{STAGE_LABELS[stage]} 中的 {name} 移入回收站失败：{error}",
                    "directory_audit",
                )

    run_log.append(
        log_dir, "info",
        f"最终检验完成：移除 {len(moved)} 个目录，失败 {len(failed)} 个；交集分子 {preview['common_count']} 个。",
        "directory_audit",
    )
    return {
        "success": not failed,
        "moved": moved,
        "failed": failed,
        "moved_count": len(moved),
        "failed_count": len(failed),
        "aligned": not failed,
        "message": (
            f"已对齐：{len(moved)} 个文件夹移入回收站（可恢复）。"
            + (f" {len(failed)} 个失败，请查看日志。" if failed else "")
        ) if moved else (
            "没有可移除的文件夹。" if not failed else f"{len(failed)} 个失败，请查看日志。"
        ),
        "preview": preview,
    }
