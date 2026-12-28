"""Batch natural transition orbital (NTO) generation via bundled Multiwfn.

v1.49: given a Gaussian-formatted .fch (wavefunction) and the matching ORCA
.out (excited-state information), Multiwfn's menu path

    load <file>.fch -> 18 -> 6 -> <out path> -> [spin] -> [state] -> 2
        -> <output .fch path>

exports the natural transition orbitals into a new .fch.  Verified against the
real Multiwfn 3.8 binary on all 10 S1/T1 molecules in the user's test set:

    S1: 18 -> 6 -> out -> 1 -> 2 -> output
    T1: 18 -> 6 -> out -> 3 -> 1 -> 2 -> output

The two bracketed answers are conditional (same detection as v1.47 HE):
  * T1 .out files contain both singlet and triplet blocks, so Multiwfn asks
    "Load which kind of excited states? 1: Singlet 3: Triplet"; answer 3.
  * When the selected spin kind has more than one state Multiwfn asks which
    excited state to analyse; answer ``excited_state`` (default 1).  With a
    single state it auto-selects and the answer must be omitted.

v1.48's truncated-pair repair is reused: if ORCA printed fewer configuration
rows than Multiwfn declares, a temporary patched copy of the .out is used for
one retry.  The user's source file is never modified, and the temporary copy
is deleted after the retry.  Success is decided by the output .fch being
non-empty AND the analysed multiplicity matching the stage (S1=1 / T1=3).

Paths on stdin must be GBK-encoded; the Fortran build silently fails on UTF-8.
Multiwfn is embedded in the onefile exe, so no separate installation is needed.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from .hole_electron_converter import (
    DEFAULT_STATE, EXPECTED_MULT, SPIN_BY_STAGE,
    default_runner as he_default_runner,
    diagnostic_lines, extract_mo_pairs, extract_multiplicity,
    he_out_roots, inspect_excitation, looks_like_eof_failure,
    normalize_he_stages, patch_excitation_rows,
)

NTO_DIR_NAME = "自然轨道跃迁"
NTO_STAGES = (("s1", "S1优化"), ("t1", "T1优化"))
NTO_STAGE_LABELS = dict(NTO_STAGES)
NTO_SUFFIX = {"s1": "S1NTOs.fch", "t1": "T1NTOs.fch"}
FCH_SUFFIX = ".fch"
OUT_SUFFIX = ".out"
PATCHED_OUT_NAME = "_nto_patched_excitation.out"


def normalize_nto_stages(stages: Any = None) -> list[str]:
    """Return an ordered list of valid stage keys (default: s1 and t1)."""
    return normalize_he_stages(stages)


def derive_nto_root(source_root: str | Path) -> str:
    """Return ``<source parent>/自然轨道跃迁`` (sibling of the stage folders)."""
    raw = str(source_root or "").strip()
    if not raw:
        return ""
    return str(Path(raw).parent / NTO_DIR_NAME)


def nto_out_roots(source_root: str | Path) -> dict[str, str]:
    """Return ``{stage_key: <source parent>/<stage label>}`` for .out files."""
    return he_out_roots(source_root)


def nto_filename(stage: str, name: str) -> str:
    """User-agreed naming: <molecule>S1NTOs.fch / <molecule>T1NTOs.fch."""
    key = str(stage).strip().lower()
    return str(name) + NTO_SUFFIX.get(key, "NTOs.fch")


def scan_nto(
    fch_root: str | Path,
    source_root: str | Path,
    stages: Any = None,
) -> dict[str, Any]:
    """List molecules with both .fch and .out, plus their NTO output status.

    Layout per stage::

        <fch root>/<stage label>/<mol>/<mol>.fch        input wavefunction
        <source parent>/<stage label>/<mol>/<mol>.out   input excited states
        <source parent>/自然轨道跃迁/<stage label>/<mol>/<mol>S1NTOs.fch

    Missing files go to ``skipped`` with a reason; one bad molecule never
    aborts the others.
    """
    result: dict[str, Any] = {
        "success": True, "fch_root": str(fch_root), "source_root": str(source_root),
        "output_root": derive_nto_root(source_root),
        "count": 0, "molecules": [], "skipped": [], "existing": 0,
        "stage_status": [], "stages": normalize_nto_stages(stages), "error": "",
    }
    root = Path(str(fch_root or "").strip())
    if not str(fch_root or "").strip() or not str(source_root or "").strip():
        result.update(success=False, error="请选择 FCH 根目录和优化基态根目录")
        return result
    if not root.is_dir():
        result.update(success=False, error="FCH 根目录不存在：" + str(root))
        return result

    out_roots = nto_out_roots(source_root)
    nto_root = Path(result["output_root"])
    for key in result["stages"]:
        label = NTO_STAGE_LABELS[key]
        fch_stage = root / label
        out_stage = Path(out_roots.get(key, ""))
        status: dict[str, Any] = {
            "stage": key, "stage_label": label,
            "fch_root": str(fch_stage), "out_root": str(out_stage),
            "exists": fch_stage.is_dir(), "count": 0, "note": "",
        }
        if not status["exists"]:
            status["note"] = "FCH 阶段目录不存在，已跳过"
            result["stage_status"].append(status)
            continue
        found = 0
        for folder in sorted((p for p in fch_stage.iterdir() if p.is_dir()),
                             key=lambda p: p.name):
            fch = folder / (folder.name + FCH_SUFFIX)
            out = out_stage / folder.name / (folder.name + OUT_SUFFIX)
            work_dir = nto_root / label / folder.name
            target = work_dir / nto_filename(key, folder.name)
            missing: list[str] = []
            if not fch.is_file():
                missing.append("缺少 .fch")
            if not out.is_file():
                missing.append("缺少 .out")
            record = {
                "name": folder.name, "stage": key, "stage_label": label,
                "fch": str(fch), "out": str(out),
                "work_dir": str(work_dir), "nto": str(target),
                "output": str(target),
                "exists": bool(target.is_file() and target.stat().st_size > 0),
            }
            if missing:
                record["reason"] = "、".join(missing)
                result["skipped"].append(record)
                continue
            if record["exists"]:
                result["existing"] += 1
            result["molecules"].append(record)
            found += 1
        status["count"] = found
        status["note"] = "" if found else "未找到同时含 .fch 与 .out 的分子，已跳过"
        result["stage_status"].append(status)
    result["count"] = len(result["molecules"])
    return result


# Reuse v1.47's validated runner: it captures multiplicity / MO pairs /
# diagnostic lines BEFORE the 4K stdout truncation that would otherwise lose
# the spin summary needed for validation and the repair retry.
default_runner = he_default_runner


def build_payload(
    out_path: str,
    target: str,
    excited_state: int = DEFAULT_STATE,
    spin: str | None = None,
    state_prompt: bool = True,
) -> bytes:
    """Return the GBK keystroke sequence for one NTO export.

    ``spin`` is ``"1"``/``"3"`` for the conditional "Load which kind" prompt;
    ``None`` skips it.  ``state_prompt=False`` omits the excited-state answer
    when the selected spin kind has exactly one state.
    """
    seq: list[str] = ["18", "6", str(out_path)]
    if spin is not None:
        seq.append(str(spin))
    if state_prompt:
        seq.append(str(excited_state))
    seq.extend(["2", str(target), "0", "q"])
    return ("\n".join(seq) + "\n").encode("gbk")


def payload_for_out(
    out_path: str | Path,
    stage: str,
    target: str | Path,
    excited_state: int = DEFAULT_STATE,
) -> tuple[bytes, dict[str, Any]]:
    """Build adaptive keystrokes for one molecule and return the inspection."""
    info = inspect_excitation(out_path, stage)
    key = str(stage).strip().lower()
    spin = SPIN_BY_STAGE.get(key) if info["spin_prompt"] else None
    payload = build_payload(str(out_path), str(target), excited_state,
                            spin=spin, state_prompt=bool(info["state_prompt"]))
    return payload, info


def convert_one(
    item: dict[str, Any],
    multiwfn: str,
    excited_state: int = DEFAULT_STATE,
    overwrite: bool = False,
    timeout: int = 600,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate one NTO .fch.  Success = non-empty output + matching spin."""
    name = item.get("name", "")
    fch = Path(item.get("fch", ""))
    out = Path(item.get("out", ""))
    work_dir = Path(item.get("work_dir", ""))
    stage_key = str(item.get("stage", "") or "").strip().lower()
    nto = Path(item.get("nto", "") or work_dir / nto_filename(stage_key, name))
    record: dict[str, Any] = {
        "name": name, "stage": item.get("stage", ""),
        "stage_label": item.get("stage_label", ""),
        "output": str(nto), "nto": str(nto),
        "status": "failed", "excited_state": excited_state,
        "nto_mb": 0.0, "reason": "",
    }
    if not fch.is_file():
        record["reason"] = "缺少 .fch 文件"
        return record
    if not out.is_file():
        record["reason"] = "缺少 .out 文件"
        return record

    def size_mb() -> float:
        return round(nto.stat().st_size / 1048576, 3) if nto.is_file() else 0.0

    current = size_mb()
    if current > 0 and not overwrite:
        record.update(status="skipped", nto_mb=current, reason="已存在，跳过")
        return record

    try:
        work_dir.mkdir(parents=True, exist_ok=True)
        if overwrite and nto.is_file():
            # Truncate rather than unlink so a stale partial result cannot be
            # mistaken for a fresh one if Multiwfn fails midway.
            nto.write_bytes(b"")
    except OSError as exc:
        record["reason"] = "创建输出目录失败：" + str(exc)
        return record

    fn = runner or default_runner
    payload, inspection = payload_for_out(out, stage_key, nto, excited_state)
    record["spin_prompt"] = bool(inspection["spin_prompt"])
    record["state_prompt"] = bool(inspection["state_prompt"])
    try:
        run = fn([str(multiwfn), str(fch)], payload, str(work_dir), timeout)
    except Exception as exc:  # noqa: BLE001
        record["reason"] = f"调用 Multiwfn 异常: {exc}"
        return record
    if not run.get("ok", False):
        record["reason"] = "Multiwfn 调用失败：" + str(
            run.get("error") or run.get("stderr") or "未知原因"
        )
        return record

    stdout = str(run.get("stdout") or "")
    current = size_mb()

    # v1.48 repair, reused for NTO: ORCA may print fewer configuration pairs
    # than Multiwfn declares -> EOF before the .fch is written.  Patch a temp
    # copy and retry once; the source .out is untouched and the temp is removed.
    if current <= 0 and looks_like_eof_failure(stdout, list(run.get("diagnostics") or [])):
        declared = run.get("mo_pairs")
        if declared is None:
            declared = extract_mo_pairs(stdout)
        if declared:
            patched = work_dir / PATCHED_OUT_NAME
            changed, msg = patch_excitation_rows(out, declared, patched)
            record["patch_info"] = msg
            if changed:
                retry_payload, _ = payload_for_out(patched, stage_key, nto, excited_state)
                try:
                    run2 = fn([str(multiwfn), str(fch)], retry_payload, str(work_dir), timeout)
                except Exception as exc:  # noqa: BLE001
                    record["reason"] = f"修补后重跑 Multiwfn 异常: {exc}"
                    return record
                finally:
                    patched.unlink(missing_ok=True)
                if run2.get("ok", False):
                    run = run2
                    stdout = str(run2.get("stdout") or "")
                    current = size_mb()

    multiplicity = run.get("multiplicity")
    if multiplicity is None:
        multiplicity = extract_multiplicity(stdout)
    record["multiplicity"] = multiplicity
    expected = EXPECTED_MULT.get(stage_key)
    if expected is not None and multiplicity is not None and multiplicity != expected:
        record["reason"] = (
            f"激发态自旋不符：{item.get('stage_label') or stage_key} 需要多重度 "
            f"{expected}，Multiwfn 实际加载 {multiplicity}；请检查 .out 是否对应本阶段"
        )
        return record

    if current > 0:
        record.update(status="done", nto_mb=current)
        return record

    hints = list(run.get("diagnostics") or []) or diagnostic_lines(stdout)
    tail = stdout.strip().splitlines()
    detail = "；".join(hints[:2]) if hints else (tail[-1][:120] if tail else "")
    record["reason"] = "未生成 " + nto.name + ("：" + detail if detail else "")
    return record


def convert_batch(
    items: list[dict[str, Any]],
    multiwfn: str,
    excited_state: int = DEFAULT_STATE,
    overwrite: bool = False,
    concurrency: int = 1,
    timeout: int = 600,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate NTOs concurrently; one molecule's failure never aborts the batch."""
    summary: dict[str, Any] = {
        "success": True, "multiwfn": multiwfn, "total": len(items),
        "done": 0, "skipped": 0, "failed": 0, "results": [], "stages": [],
        "excited_state": excited_state,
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
            pool.submit(convert_one, item, multiwfn, excited_state=excited_state,
                        overwrite=overwrite, timeout=timeout, runner=runner): idx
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
