"""Batch hole/electron distribution analysis through the bundled Multiwfn.

Given a Gaussian-formatted .fch (wavefunction) and the matching ORCA .out
(excited-state information), Multiwfn's menu path

    load <file>.fch -> 18 -> 1 -> <out path> -> <state> -> 1 -> <grid>
        -> 10 -> 1 -> 11 -> 1

exports ``hole.cub`` and ``electron.cub`` into the process working directory.
The step positions were verified against the real Multiwfn 3.8 binary:

    step 4  = optional spin choice     ("Load which kind ... 1 Singlet 3 Triplet")
    step 5  = optional excited-state index ("Perform the analysis for which ...")
    step 7  = grid quality             (2 = Medium, 512000 points)
    step 9  = output hole cube         (10), then type 1
    step 11 = output electron cube     (11), then type 1

v1.47: the two prompts marked optional are conditional on the .out contents.
S1 outputs contain only singlets (no spin prompt); T1 outputs contain both
spin kinds (spin prompt present).  When the selected spin kind has exactly
one state Multiwfn auto-selects it and skips the state-index prompt.  Both
conditions are detected per molecule from the final excitation block, and
the loaded multiplicity is verified against the requested stage.

Two Multiwfn quirks are handled here (same as fch_converter.py):

1. Paths on stdin MUST be GBK-encoded; the Fortran build reads the local code
   page and silently fails on UTF-8 bytes.
2. Multiwfn exits with a Fortran EOF error after the pipe closes. Success is
   therefore decided by the presence of both non-empty cube files, never by
   the return code.

Multiwfn is embedded in the onefile exe, so no separate installation is
needed. Its license permits redistribution; the paper must be cited (see the
help page). The hole-electron analysis method has its own citation as well.
"""

from __future__ import annotations

import re
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from .fch_converter import bundled_multiwfn, resolve_multiwfn  # no cycle

CREATE_NO_WINDOW = 0x08000000  # Win32: hide the Multiwfn console window
HE_DIR_NAME = "空穴电子分析"          # sibling of the stage folders, under the calc root
FCH_SUFFIX = ".fch"
OUT_SUFFIX = ".out"
HOLE_CUB = "hole.cub"
ELECTRON_CUB = "electron.cub"
DEFAULT_GRID = "2"                     # Medium quality, 512000 points (consensus Q3)
DEFAULT_STATE = 1
# v1.44: this module deliberately handles ONLY the two excited-state stages.
HE_STAGES = (("s1", "S1优化"), ("t1", "T1优化"))
HE_STAGE_LABELS = dict(HE_STAGES)
# v1.47: Multiwfn 18->1 adds one or two conditional prompts after loading the
# ORCA output.  Which prompts appear depends on the .out contents, not on the
# stage name, so they are detected per molecule before the keystrokes are built.
#   1) Both singlet and triplet excitation blocks present ->
#      "Load which kind of excited states? 1: Singlet 3: Triplet"
#   2) More than one state of the selected kind ->
#      "Perform the analysis for which excited state?"
SINGLET_HEADER = "TD-DFT/TDA EXCITED STATES (SINGLETS)"
TRIPLET_HEADER = "TD-DFT/TDA EXCITED STATES (TRIPLETS)"
SINGLET_HEADER_B = SINGLET_HEADER.encode("ascii")
TRIPLET_HEADER_B = TRIPLET_HEADER.encode("ascii")
STATE_LINE_RE = re.compile(r"^\s*STATE\s+\d+:", re.MULTILINE)
# v1.48: ORCA suppresses configuration pairs whose weight is below its print
# threshold (1.0e-02).  Multiwfn nevertheless declares the full pair count and
# then reads past the last printed row -> Fortran EOF (severe 24).  A tiny
# padding row makes declared == printed; its physical impact is ~1e-7.
MO_PAIRS_RE = re.compile(r"MO pairs:\s*(\d+)")
COEF_LINE_RE = re.compile(rb"^\s*\d+[aAbB]?\s*->\s*\d+[aAbB]?\s*:", re.MULTILINE)
PAD_COEF_LINE = b"    39a ->  46a  :     0.000000 (c= -0.00000100)"
# Do NOT match the .fch header line "Expected multiplicity: 1" - that value
# describes the SCF wavefunction, not the excited state Multiwfn analysed.
MULT_RE = re.compile(r"(?<!Expected )Multiplicity:\s*(\d+)|Multi\.:\s*(\d+)")
KEY_PROMPTS = (
    "Load which kind of excited states",
    "Perform the analysis for which excited state",
    "Input the printing criterion",
    "Input index of the atoms",
    "Input extension distance",
    "Input grid spacing",
)
SPIN_BY_STAGE = {"s1": "1", "t1": "3"}          # Multiwfn answers: 1 Singlet, 3 Triplet
EXPECTED_MULT = {"s1": 1, "t1": 3}


def normalize_he_stages(stages: Any = None) -> list[str]:
    """Return an ordered list of valid stage keys (default: s1 and t1).

    An empty/invalid selection falls back to both stages so the analysis never
    runs with zero stages; the UI blocks unchecking the last remaining stage.
    """
    if not stages:
        return [key for key, _ in HE_STAGES]
    if isinstance(stages, str):
        stages = [part.strip() for part in stages.split(",")]
    valid = {key for key, _ in HE_STAGES}
    result: list[str] = []
    for item in stages:
        key = str(item).strip()
        if key in valid and key not in result:
            result.append(key)
    return result or [key for key, _ in HE_STAGES]


def derive_he_root(source_root: str | Path) -> str:
    """Return ``<source parent>/空穴电子分析``.

    ``source_root`` is the base-optimisation root (e.g. ``...\\计算\\优化基态``);
    its parent is the common calculation root that also holds ``Multiwfn转换``.
    The analysis output root is created next to those, never inside a stage.
    """
    raw = str(source_root or "").strip()
    if not raw:
        return ""
    return str(Path(raw).parent / HE_DIR_NAME)


def he_out_roots(source_root: str | Path) -> dict[str, str]:
    """Return ``{stage_key: <source parent>/<stage label>}`` for .out files."""
    raw = str(source_root or "").strip()
    if not raw:
        return {}
    parent = Path(raw).parent
    return {key: str(parent / label) for key, label in HE_STAGES}


def scan_hole_electron(
    fch_root: str | Path,
    source_root: str | Path,
    stages: Any = None,
) -> dict[str, Any]:
    """List molecules with both .fch and .out, plus their cube output status.

    Layout per stage (consensus Q2/Q5/Q9)::

        <fch root>/<stage label>/<mol>/<mol>.fch        input wavefunction
        <source parent>/<stage label>/<mol>/<mol>.out   input excited states
        <source parent>/空穴电子分析/<stage label>/<mol>/{hole,electron}.cub

    A missing file is recorded in ``skipped`` with a reason; it never aborts
    the other molecules (consensus Q7). ``stage_status`` reports per-stage
    folder availability so the UI can show which stages were skipped.
    """
    result: dict[str, Any] = {
        "success": True, "fch_root": str(fch_root), "source_root": str(source_root),
        "output_root": derive_he_root(source_root),
        "count": 0, "molecules": [], "skipped": [], "existing": 0,
        "stage_status": [], "stages": normalize_he_stages(stages), "error": "",
    }
    root = Path(str(fch_root or "").strip())
    if not str(fch_root or "").strip() or not str(source_root or "").strip():
        result.update(success=False, error="请选择 FCH 根目录和优化基态根目录")
        return result
    if not root.is_dir():
        result.update(success=False, error="FCH 根目录不存在：" + str(root))
        return result

    out_roots = he_out_roots(source_root)
    he_root = Path(result["output_root"])
    for key in result["stages"]:
        label = HE_STAGE_LABELS[key]
        fch_stage = root / label
        out_stage = Path(out_roots[key])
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
            work_dir = he_root / label / folder.name
            hole = work_dir / HOLE_CUB
            electron = work_dir / ELECTRON_CUB
            missing: list[str] = []
            if not fch.is_file():
                missing.append("缺少 .fch")
            if not out.is_file():
                missing.append("缺少 .out")
            record = {
                "name": folder.name, "stage": key, "stage_label": label,
                "fch": str(fch), "out": str(out),
                "work_dir": str(work_dir),
                "hole": str(hole), "electron": str(electron),
                "output": str(work_dir),
                "exists": bool(hole.is_file() and hole.stat().st_size > 0
                               and electron.is_file() and electron.stat().st_size > 0),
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


def default_runner(
    cmd: list[str], stdin_bytes: bytes, cwd: str, timeout: int
) -> dict[str, Any]:
    """Run Multiwfn with piped keystrokes; never raises on EOF or timeout."""
    try:
        proc = subprocess.run(
            cmd, input=stdin_bytes, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, cwd=cwd, timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        full = proc.stdout.decode("gbk", "replace")
        return {
            "ok": True, "returncode": proc.returncode,
            "stdout": full[-4000:],
            "stderr": "",
            # v1.47: the spin/excitation summary is printed long before the
            # grid progress, so capture it before truncating the tail.
            "multiplicity": extract_multiplicity(full),
            "mo_pairs": extract_mo_pairs(full),
            "diagnostics": diagnostic_lines(full),
        }
    except subprocess.TimeoutExpired as exc:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": "超时", "error": str(exc)}
    except OSError as exc:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": str(exc), "error": str(exc)}


def inspect_excitation(out_path: str | Path, stage: str = "") -> dict[str, Any]:
    """Inspect the final excitation block of an ORCA .out.

    Returns ``{"spin_prompt": bool, "state_prompt": bool, "states": int,
    "error": str}`` so the caller can insert exactly the answers Multiwfn
    expects.  Reading failures degrade to the historical fixed sequence.
    """
    info: dict[str, Any] = {
        "spin_prompt": False, "state_prompt": True, "states": 0, "error": "",
    }
    try:
        data = Path(out_path).read_bytes().decode("gbk", "replace")
    except OSError as exc:
        info["error"] = str(exc)
        return info
    last_s = data.rfind(SINGLET_HEADER)
    last_t = data.rfind(TRIPLET_HEADER)
    # A triplet block printed after the last singlet block means the final
    # excitation run contains both spin kinds -> Multiwfn asks which to load.
    info["spin_prompt"] = last_s >= 0 and last_t >= 0 and last_t > last_s
    header = TRIPLET_HEADER if str(stage).strip().lower() == "t1" else SINGLET_HEADER
    start = data.rfind(header)
    if start < 0:
        # No recognisable block: keep the historical sequence so legacy and
        # plain-text excitation files still work.
        return info
    segment = data[start + len(header):]
    ends = [p for p in (segment.find(SINGLET_HEADER), segment.find(TRIPLET_HEADER)) if p >= 0]
    if ends:
        segment = segment[:min(ends)]
    states = len(STATE_LINE_RE.findall(segment))
    info["states"] = states
    # A single state is auto-selected by Multiwfn with no follow-up prompt.
    info["state_prompt"] = states != 1
    return info


def build_payload(
    out_path: str, excited_state: int = DEFAULT_STATE, grid: str = DEFAULT_GRID,
    spin: str | None = None, state_prompt: bool = True,
) -> bytes:
    """Return the GBK-encoded keystroke sequence for one analysis.

    ``spin`` is ``"1"``/``"3"`` for the conditional "Load which kind" prompt;
    ``None`` skips it.  ``state_prompt=False`` skips the "which excited state"
    answer when the selected spin kind has exactly one state.  Defaults keep
    the historical 12-line sequence for callers that do not inspect the .out.
    """
    seq: list[str] = ["18", "1", str(out_path)]
    if spin is not None:
        seq.append(str(spin))
    if state_prompt:
        seq.append(str(excited_state))
    seq.extend(["1", str(grid), "10", "1", "11", "1", "0", "q"])
    return ("\n".join(seq) + "\n").encode("gbk")


def payload_for_out(
    out_path: str | Path, stage: str, excited_state: int = DEFAULT_STATE,
    grid: str = DEFAULT_GRID,
) -> tuple[bytes, dict[str, Any]]:
    """Build the adaptive keystrokes for one molecule and return the inspection."""
    info = inspect_excitation(out_path, stage)
    spin = SPIN_BY_STAGE.get(str(stage).strip().lower()) if info["spin_prompt"] else None
    payload = build_payload(str(out_path), excited_state, grid,
                            spin=spin, state_prompt=bool(info["state_prompt"]))
    return payload, info


def extract_multiplicity(stdout: str) -> int | None:
    """Return the spin multiplicity Multiwfn actually analysed, if printed."""
    match = MULT_RE.search(str(stdout or ""))
    if not match:
        return None
    value = match.group(1) or match.group(2)
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def diagnostic_lines(stdout: str, limit: int = 4) -> list[str]:
    """Pick the lines that explain a failure instead of the Fortran stack tail."""
    text = str(stdout or "").replace("\r", "\n")
    chosen: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if any(key in stripped for key in KEY_PROMPTS) or stripped.startswith("forrtl: severe"):
            if stripped not in chosen:
                chosen.append(stripped[:120])
            if len(chosen) >= limit:
                break
    return chosen


def extract_mo_pairs(stdout: str) -> int | None:
    """Return the pair count Multiwfn declared for the excited state, if any."""
    match = MO_PAIRS_RE.search(str(stdout or ""))
    if not match:
        return None
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return None


def looks_like_eof_failure(stdout: str, diagnostics: list[str] | None = None) -> bool:
    """True when Multiwfn died reading past the printed configuration rows."""
    text = str(stdout or "") + "\n" + "\n".join(diagnostics or [])
    return "end-of-file" in text or "severe (24)" in text or "severe (59)" in text


def patch_excitation_rows(
    out_path: str | Path,
    declared_pairs: int,
    dest_path: str | Path,
) -> tuple[bool, str]:
    """Write a copy of ``out_path`` with enough coefficient rows in its last block.

    Only the selected spin's final excitation block is touched; a padding row
    with a negligible coefficient is appended so Multiwfn reads exactly
    ``declared_pairs`` rows instead of running off the end of the block.  The
    source file is never modified.  Returns ``(changed, message)``.
    """
    try:
        data = Path(out_path).read_bytes()
    except OSError as exc:
        return False, "读取 .out 失败：" + str(exc)
    pattern = re.compile(re.escape(SINGLET_HEADER_B) + b"|" + re.escape(TRIPLET_HEADER_B))
    starts = [m.start() for m in pattern.finditer(data)]
    if not starts:
        return False, "未找到激发态块，无法修补"
    last = starts[-1]
    segment = data[last:]
    s1 = re.search(rb"STATE\s+1:", segment)
    if not s1:
        return False, "未找到 STATE 1，无法修补"
    s2 = re.search(rb"STATE\s+2:", segment[s1.end():])
    seg_end = s1.end() + s2.start() if s2 else len(segment)
    state1 = segment[s1.end():seg_end]
    have = len(COEF_LINE_RE.findall(state1))
    need = int(declared_pairs)
    if need <= have or need <= 0 or need > 40:
        return False, f"无需修补（实际 {have} 行 / 声明 {need} 行）"
    # Insert padding right after the first existing coefficient row's line end.
    first = COEF_LINE_RE.search(state1)
    if not first:
        return False, "STATE 1 无系数行，无法修补"
    nl = state1.find(b"\n", first.start())
    insert_rel = nl + 1 if nl >= 0 else len(state1)
    eol = b"\r\n" if b"\r\n" in state1 else b"\n"
    padding = eol.join([PAD_COEF_LINE] * (need - have)) + eol
    abs_pos = last + s1.end() + insert_rel
    patched = data[:abs_pos] + padding + data[abs_pos:]
    try:
        Path(dest_path).write_bytes(patched)
    except OSError as exc:
        return False, "写入修补输出失败：" + str(exc)
    return True, f"已补齐 {need - have} 行低权重跃迁（{have} → {need}）"


def convert_one(
    item: dict[str, Any],
    multiwfn: str,
    excited_state: int = DEFAULT_STATE,
    grid: str = DEFAULT_GRID,
    overwrite: bool = False,
    timeout: int = 600,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Analyse one molecule. Success is decided by both cube files."""
    name = item.get("name", "")
    fch = Path(item.get("fch", ""))
    out = Path(item.get("out", ""))
    work_dir = Path(item.get("work_dir", ""))
    hole = Path(item.get("hole", "") or work_dir / HOLE_CUB)
    electron = Path(item.get("electron", "") or work_dir / ELECTRON_CUB)
    record: dict[str, Any] = {
        "name": name, "stage": item.get("stage", ""),
        "stage_label": item.get("stage_label", ""),
        "output": str(work_dir), "hole": str(hole), "electron": str(electron),
        "status": "failed", "excited_state": excited_state,
        "hole_mb": 0.0, "electron_mb": 0.0, "reason": "",
    }
    if not fch.is_file():
        record["reason"] = "缺少 .fch 文件"
        return record
    if not out.is_file():
        record["reason"] = "缺少 .out 文件"
        return record

    def sizes() -> tuple[float, float]:
        h = hole.stat().st_size / 1048576 if hole.is_file() else 0.0
        e = electron.stat().st_size / 1048576 if electron.is_file() else 0.0
        return round(h, 3), round(e, 3)

    h, e = sizes()
    if h > 0 and e > 0 and not overwrite:
        record.update(status="skipped", hole_mb=h, electron_mb=e, reason="已存在，跳过")
        return record

    try:
        work_dir.mkdir(parents=True, exist_ok=True)
        if overwrite:
            # Truncate instead of unlink: a stale partial cube would otherwise
            # be mistaken for a fresh result if Multiwfn fails midway.
            for path in (hole, electron):
                if path.is_file():
                    path.write_bytes(b"")
    except OSError as exc:
        record["reason"] = "创建输出目录失败：" + str(exc)
        return record

    fn = runner or default_runner
    stage_key = str(item.get("stage", "") or "").strip().lower()
    payload, inspection = payload_for_out(out, stage_key, excited_state, grid)
    record["spin_prompt"] = bool(inspection["spin_prompt"])
    record["state_prompt"] = bool(inspection["state_prompt"])
    try:
        run = fn([str(multiwfn), str(fch)], payload, str(work_dir), timeout)
    except Exception as exc:  # noqa: BLE001
        record["reason"] = f"调用 Multiwfn 异常: {exc}"
        return record
    if not run.get("ok", False):
        record["reason"] = "Multiwfn 调用失败：" + str(run.get("error") or run.get("stderr") or "未知原因")
        return record

    stdout = str(run.get("stdout") or "")
    h, e = sizes()

    # v1.48 retry: ORCA may omit low-weight configuration pairs that Multiwfn
    # still declares, causing an EOF before any cube is written.  Patch a temp
    # copy of the .out in the work dir and rerun; the user's file is untouched.
    if (h <= 0 or e <= 0) and looks_like_eof_failure(
        stdout, list(run.get("diagnostics") or [])
    ):
        declared = run.get("mo_pairs")
        if declared is None:
            declared = extract_mo_pairs(stdout)
        if declared:
            patched_out = work_dir / "_he_patched_excitation.out"
            changed, msg = patch_excitation_rows(out, declared, patched_out)
            record["patch_info"] = msg
            if changed:
                retry_payload, _ = payload_for_out(patched_out, stage_key, excited_state, grid)
                try:
                    run2 = fn([str(multiwfn), str(fch)], retry_payload, str(work_dir), timeout)
                except Exception as exc:  # noqa: BLE001
                    record["reason"] = f"修补后重跑 Multiwfn 异常: {exc}"
                    patched_out.unlink(missing_ok=True)
                    return record
                finally:
                    # The patched .out is a throwaway input; never leave it in
                    # the user's output folder after the retry has run.
                    patched_out.unlink(missing_ok=True)
                if run2.get("ok", False):
                    run = run2
                    stdout = str(run2.get("stdout") or "")
                    h, e = sizes()

    missing: list[str] = []
    if h <= 0:
        missing.append("hole.cub")
    if e <= 0:
        missing.append("electron.cub")

    # Q2: never accept a cube generated from the wrong spin state.
    multiplicity = run.get("multiplicity")
    if multiplicity is None:
        multiplicity = extract_multiplicity(stdout)
    record["multiplicity"] = multiplicity
    expected_mult = EXPECTED_MULT.get(stage_key)
    if expected_mult is not None and multiplicity is not None and multiplicity != expected_mult:
        record["reason"] = (
            f"激发态自旋不符：{item.get('stage_label') or stage_key} 需要多重度 "
            f"{expected_mult}，Multiwfn 实际加载 {multiplicity}；请检查 .out 是否对应本阶段"
        )
        return record

    if h > 0 and e > 0:
        record.update(status="done", hole_mb=h, electron_mb=e)
        return record

    # Q3: surface the prompt that actually broke the keystroke sequence.
    hints = list(run.get("diagnostics") or []) or diagnostic_lines(stdout)
    tail = stdout.strip().splitlines()
    detail = "；".join(hints[:2]) if hints else (tail[-1][:120] if tail else "")
    record["reason"] = "未生成 " + "、".join(missing) + ("：" + detail if detail else "")
    return record


def convert_batch(
    items: list[dict[str, Any]],
    multiwfn: str,
    excited_state: int = DEFAULT_STATE,
    grid: str = DEFAULT_GRID,
    overwrite: bool = False,
    concurrency: int = 1,
    timeout: int = 600,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Analyse molecules concurrently; one failure never aborts the batch."""
    summary: dict[str, Any] = {
        "success": True, "multiwfn": multiwfn, "total": len(items),
        "done": 0, "skipped": 0, "failed": 0, "results": [], "stages": [],
        "excited_state": excited_state, "grid": grid,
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
                        grid=grid, overwrite=overwrite, timeout=timeout, runner=runner): idx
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
