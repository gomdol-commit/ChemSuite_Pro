"""ORCA runner with automatic cleanup of failed molecule folders.

Powers the six single-stage pages. Scans every molecule folder under a root,
runs its .inp files, and moves the whole folder to the Windows recycle bin when
ORCA fails. Successful folders are left intact.

v1.23 additions (confirmed with the user):
- v1.34: failure record file removed - failed folders go straight to the
  recycle bin; only the throttled notification remains;
- file-truth resume: a molecule whose .out already finished normally (and, for
  optimisation stages, converged with a readable .xyz) is skipped;
- rich status for the per-page tech monitor: molecule list, progress, ETA,
  elapsed time and per-molecule duration.

v1.26: single-stage pages can run several molecules concurrently (1-6 slots,
like the one-click pipeline). Each molecule still uses the page's own nprocs;
the UI shows total threads = slots x nprocs. Concurrency only spreads work
across folders - per-folder completion rules, failure logging and cleanup are
unchanged. Stop means "no new molecules"; jobs already running finish normally.
"""

from __future__ import annotations

import ctypes
import json
import queue as queue_mod
import re
import shutil
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from ..runner import JobState, OrcaJob, check_output_result
from ..run_log import append as append_run_log
from .base_generator import BASE_DEFAULT_METHOD_LINE, build_base_inp_text
from .s1_generator import build_s1_inp_text, read_xyz_coordinates
from .soc_generator import build_soc_inp_text
from .t1_generator import build_t1_inp_text

# Optimisation stages require convergence + a readable .xyz; single points
# (SOC / EnGrad / freq) only need a normal ORCA ending.
OPT_STAGES = ("base", "s1", "t1")

# Single-stage page key -> pipeline stage key (shared completion criteria).
TARGET_STAGE = {
    "molgen": "base", "s1opt": "s1", "socopt": "soc",
    "t1opt": "t1", "forceopt": "force", "freqopt": "freq",
}

FO_DELETE = 3
FOF_ALLOWUNDO = 0x0040
FOF_NOCONFIRMATION = 0x0010
FOF_SILENT = 0x0004
FOF_NOERRORUI = 0x0400


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", ctypes.c_void_p),
        ("pTo", ctypes.c_void_p),
        ("fFlags", wintypes.WORD),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_void_p),
    ]


def move_to_recycle_bin(path: str | Path) -> tuple[bool, str]:
    """Move a directory to the Windows recycle bin (recoverable).

    Uses SHFileOperationW with FOF_ALLOWUNDO; no third-party dependency.
    Returns (success, error_message).
    """
    target = Path(path)
    if not target.exists():
        return True, ""
    if sys.platform != "win32":
        return False, "仅 Windows 支持回收站"
    try:
        buffer = ctypes.create_unicode_buffer(str(target) + "\0")
        op = _SHFILEOPSTRUCTW()
        op.hwnd = None
        op.wFunc = FO_DELETE
        op.pFrom = ctypes.cast(buffer, ctypes.c_void_p)
        op.pTo = None
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        op.fAnyOperationsAborted = False
        op.hNameMappings = None
        op.lpszProgressTitle = None
        result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if result == 0 and not op.fAnyOperationsAborted:
            return True, ""
        return False, f"SHFileOperationW 返回 {result}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def permanently_delete_folder(path: str | Path, root: str | Path | None = None) -> tuple[bool, str]:
    """Permanently delete a folder (NO recycle bin, irreversible).

    v1.24: only used for folders classified as "unusable" (no .inp and no
    .xyz) after the user confirmed deletion in the run dialog. Safety guards:
    the target must be an existing directory, and when ``root`` is given the
    target must be one of its DIRECT children (never the root itself, never a
    nested/guessed path).
    """
    target = Path(path)
    if not target.is_dir():
        return False, "目标不是有效目录"
    if root is not None:
        base = Path(root).resolve()
        try:
            if target.resolve().parent != base:
                return False, "拒绝删除：目标不是根目录的直接子目录"
        except OSError as exc:
            return False, f"无法校验目标路径: {exc}"
    try:
        shutil.rmtree(target)
        return True, ""
    except OSError as exc:  # noqa: BLE001 - surface the error, never swallow
        return False, str(exc)


_MAXCORE_RE = re.compile(r"^%maxcore\s+\d+\s*$", re.M | re.I)
# Matches both the usual single line "%pal nprocs N end" and the force-field
# template's two-line form "%pal nprocs N \nend". Character classes (not \s)
# keep the match from swallowing unrelated lines.
_PAL_RE = re.compile(
    r"^%pal[ \t]+nprocs[ \t]+\d+[ \t]*(?:\r?\n[ \t]*end[ \t]*|[ \t]+end[ \t]*)$",
    re.M | re.I,
)


def _pal_replacement(match: re.Match, nprocs: int) -> str:
    """Rewrite nprocs while preserving the original one-line/two-line layout."""
    if "\n" in match.group(0):
        return f"%pal nprocs {int(nprocs)} \nend"
    return f"%pal nprocs {int(nprocs)} end"


def apply_run_params(inp_path: str | Path, maxcore_mb: int, nprocs: int) -> bool:
    """Apply the page's maxcore/nprocs to an existing .inp.

    Only the parameter lines are rewritten; the method line, TDDFT block and
    coordinates are untouched. A two-line %pal block stays two lines, so the
    force-calculation template keeps its exact layout after nprocs changes.
    Returns True when the file changed.
    """
    path = Path(inp_path)
    text = path.read_text(encoding="utf-8", errors="replace")
    n = int(nprocs)
    updated = _MAXCORE_RE.sub(f"%maxcore {int(maxcore_mb)}", text)
    updated = _PAL_RE.sub(lambda m: _pal_replacement(m, n), updated)
    if updated == text:
        return False
    path.write_text(updated, encoding="utf-8")
    return True


class CleanupRunner:
    """One batch: run .inp files on N slots, clean up failures, report progress."""

    def __init__(
        self,
        max_logs: int = 300,
        stage: str = "",
        log_dir: str | Path | None = None,
        on_finish: Any | None = None,
        on_fail: Any | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._job: OrcaJob | None = None
        self._jobs: dict[int, OrcaJob] = {}  # v1.26: active job per slot
        self._max_logs = int(max_logs)
        self.log_dir = str(log_dir) if log_dir else ""
        self.on_finish = on_finish
        self.on_fail = on_fail  # v1.28: throttled failure notification
        self.stage = str(stage or "")  # page key: molgen / s1opt / ...
        self._state: dict[str, Any] = self._blank_state()

    @staticmethod
    def _blank_state() -> dict[str, Any]:
        return {
            "running": False, "root": "", "total": 0, "done": 0, "failed": 0,
            "skipped": 0, "current": "", "logs": [],
            "molecules": {}, "started_at": None, "finished_at": None,
            "progress": 0.0, "eta_seconds": None, "elapsed_seconds": 0,
            "concurrency": 1, "slots": [],
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            snap = dict(self._state)
            molecules = {k: dict(v) for k, v in snap.get("molecules", {}).items()}
            start = snap.get("started_at")
            finished = snap.get("finished_at")
            elapsed = int((finished or time.time()) - start) if start else 0
            total = int(snap.get("total") or 0)
            processed = int(snap.get("done") or 0) + int(snap.get("failed") or 0) + int(snap.get("skipped") or 0)
            progress = min(100.0, round(100.0 * processed / total, 1)) if total else 0.0
            durations = [
                float(v.get("elapsed", 0) or 0) for v in molecules.values()
                if float(v.get("elapsed", 0) or 0) > 0
            ]
            avg = sum(durations) / len(durations) if durations else 0.0
            slots = max(1, int(snap.get("concurrency") or 1))
            eta = int(avg * (total - processed) / slots) if snap.get("running") and avg > 0 and total > processed else None
            active = [
                str(s.get("molecule") or "") for s in snap.get("slots", [])
                if s.get("status") == "running" and s.get("molecule")
            ]
            current = active[0] if active else str(snap.get("current") or "")
            return {
                "success": True, **snap, "molecules": molecules,
                "logs": list(self._state["logs"]),
                "progress": progress, "eta_seconds": eta,
                "elapsed_seconds": elapsed, "current": current,
                "slots": [dict(s) for s in snap.get("slots", [])],
            }

    def _log(self, level: str, text: str) -> None:
        with self._lock:
            self._state["logs"].append({
                "time": time.strftime("%H:%M:%S"), "level": level, "text": text,
            })
            if len(self._state["logs"]) > self._max_logs:
                self._state["logs"] = self._state["logs"][-self._max_logs:]
        # v1.27: mirror every line to the daily rolling log on disk.
        append_run_log(self.log_dir, level, text, self.stage or "single")

    def _set(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)

    @staticmethod
    def find_molecule_inputs(root: str | Path) -> list[tuple[str, Path]]:
        """Return [(folder_name, inp_path)] for folders containing a .inp."""
        base = Path(root)
        if not base.is_dir():
            return []
        items: list[tuple[str, Path]] = []
        for folder in sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name):
            preferred = folder / f"{folder.name}.inp"
            if preferred.is_file():
                items.append((folder.name, preferred))
                continue
            candidates = sorted(folder.glob("*.inp"))
            if candidates:
                items.append((folder.name, candidates[0]))
        return items

    @staticmethod
    def _find_xyz(folder: Path, name: str) -> Path | None:
        """Locate a usable coordinate .xyz (skip ORCA trajectory files)."""
        preferred = folder / f"{name}.xyz"
        if preferred.is_file():
            return preferred
        for xyz in sorted(folder.glob("*.xyz")):
            if "_trj" not in xyz.stem and xyz.name != f"{name}.xyz":
                return xyz
        return None

    @classmethod
    def precheck(
        cls, root: str | Path, stage: str = "base", resume: bool = True,
    ) -> dict[str, Any]:
        """v1.24 read-only precheck: classify every molecule folder.

        Categories (confirmed with the user):
        - done      : has an .inp and file-truth says the stage finished;
        - pending   : has an .inp but not finished (reason included);
        - need_inp  : no .inp but a readable .xyz exists (build .inp at run);
        - unusable  : neither .inp nor .xyz (candidate for permanent deletion).
        """
        base = Path(root)
        if not root or not base.is_dir():
            return {"success": False, "error": "分子根目录不存在"}
        molecules: dict[str, dict[str, Any]] = {}
        unusable_names: list[str] = []
        counts = {"done": 0, "pending": 0, "need_inp": 0, "unusable": 0}
        for folder in sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name):
            name = folder.name
            preferred = folder / f"{name}.inp"
            candidates = sorted(folder.glob("*.inp"))
            inp = preferred if preferred.is_file() else (candidates[0] if candidates else None)
            if inp is not None:
                done, why = cls.molecule_done(folder, name, stage) if resume else (False, "")
                status = "done" if done else "pending"
                molecules[name] = {
                    "status": status, "reason": "" if done else why,
                    "input": str(inp), "input_kind": "inp",
                }
                counts[status] += 1
                continue
            xyz = cls._find_xyz(folder, name)
            if xyz is not None:
                reason = ""
                try:
                    read_xyz_coordinates(xyz)
                except (OSError, ValueError) as exc:
                    reason = f".xyz 读取失败: {exc}"
                molecules[name] = {
                    "status": "need_inp", "reason": reason,
                    "input": str(xyz), "input_kind": "xyz",
                }
                counts["need_inp"] += 1
                continue
            molecules[name] = {
                "status": "unusable", "reason": "既无 .inp 也无 .xyz",
                "input": "", "input_kind": "",
            }
            unusable_names.append(name)
            counts["unusable"] += 1
        return {
            "success": True, "root": str(base), "stage": stage,
            "count": len(molecules), "molecules": molecules,
            "unusable_names": unusable_names, **counts,
        }

    @staticmethod
    def make_inp_from_xyz(
        folder: Path, name: str, method_line: str,
        maxcore_mb: int, nprocs: int, charge: int, multiplicity: int,
        *, stage: str = "base", nroots: int = 5, iroot: int = 1,
        irootmult: str = "singlet", dosoc: bool = True, tda: bool = False,
        printlevel: int = 3,
    ) -> Path:
        """Build <name>.inp from a readable .xyz using the page's parameters.

        v1.28: S1 / SOC / T1 use their own generators so the %tddft block and
        the page's nroots / iroot / irootmult (and SOC dosoc/TDA/printlevel)
        are honoured. base / force / freq keep the plain base generator.
        """
        xyz = CleanupRunner._find_xyz(folder, name)
        if xyz is None:
            raise ValueError("缺少可读 .xyz")
        coordinates, _ = read_xyz_coordinates(xyz)
        if stage == "s1":
            text = build_s1_inp_text(
                coordinates, method_line, maxcore_mb, nprocs,
                nroots, iroot, irootmult, charge, multiplicity,
            )
        elif stage == "soc":
            text = build_soc_inp_text(
                coordinates, method_line, maxcore_mb, nprocs, nroots,
                dosoc, tda, printlevel, charge, multiplicity,
            )
        elif stage == "t1":
            text = build_t1_inp_text(
                coordinates, method_line, maxcore_mb, nprocs,
                nroots, iroot, irootmult, charge, multiplicity,
            )
        else:
            text = build_base_inp_text(
                coordinates, method_line, int(maxcore_mb), int(nprocs),
                int(charge), int(multiplicity),
            )
        inp = folder / f"{name}.inp"
        inp.write_text(text, encoding="utf-8")
        return inp

    @staticmethod
    def molecule_done(folder: Path, name: str, stage: str) -> tuple[bool, str]:
        """v1.23 file-truth completion check, shared with the six-stage pipeline."""
        out_path = folder / f"{name}.out"
        if not out_path.is_file():
            return False, "缺少 .out"
        try:
            if out_path.stat().st_size == 0:
                return False, ".out 为空"
            normal, converged = check_output_result(str(out_path))
        except OSError as exc:
            return False, f"读取 .out 失败: {exc}"
        if not normal:
            return False, ".out 未正常结束"
        if stage in OPT_STAGES:
            if converged is not True:
                return False, "优化未收敛"
            candidates = [folder / f"{name}.xyz"]
            candidates.extend(
                p for p in sorted(folder.glob("*.xyz"))
                if "_trj" not in p.stem and p.name != f"{name}.xyz"
            )
            for xyz in candidates:
                if not xyz.is_file():
                    continue
                try:
                    read_xyz_coordinates(xyz)
                    return True, ""
                except (OSError, ValueError):
                    continue
            return False, "缺少可读 .xyz"
        return True, ""

    def _record_failure(self, name: str, reason: str) -> None:
        """Notify only; the caller then recycles the failed molecule folder."""
        if self.on_fail is not None:
            try:
                self.on_fail(name, self.stage or "single", reason)
            except Exception:
                pass  # a notification failure must never break a batch

    def start(
        self, root: str, orca_path: str, extra_args: str = "",
        maxcore_mb: int = 2000, nprocs: int = 1, resume: bool = True,
        *, method_line: str = "", charge: int = 0, multiplicity: int = 1,
        create_inp: bool = False, delete_unusable: bool = False,
        concurrency: int = 1,
        nroots: int = 5, iroot: int = 1, irootmult: str = "singlet",
        dosoc: bool = True, tda: bool = False, printlevel: int = 3,
    ) -> dict[str, Any]:
        with self._lock:
            if self._state["running"]:
                return {"success": False, "error": "已有批次正在运行"}
        base = Path(root)
        if not root or not base.is_dir():
            return {"success": False, "error": "分子根目录不存在"}
        if not orca_path or not Path(orca_path).is_file():
            return {"success": False, "error": "请先在设置页选择有效的 orca.exe"}

        # v1.28: page keys (s1opt / socopt / ...) must map to pipeline stages
        # (s1 / soc / ...) before the precheck, otherwise the optimisation
        # stages silently skip convergence and .xyz validation.
        stage = TARGET_STAGE.get(self.stage, self.stage) or self.stage
        # v1.24: runtime re-check (Q12) — never trust a cached precheck.
        pc = self.precheck(base, stage, resume)
        if not pc.get("success"):
            return {"success": False, "error": pc.get("error", "预检失败")}

        # Q10b: only delete unusable folders AFTER the user confirmed in the
        # run dialog (delete_unusable=True from the frontend).
        deleted: list[str] = []
        if delete_unusable and pc.get("unusable_names"):
            for name in pc["unusable_names"]:
                folder = base / name
                ok, err = permanently_delete_folder(folder, base)
                if ok:
                    deleted.append(name)
                    self._log("warn", f"不可算文件夹已永久删除（不可恢复）→ {folder}")
                else:
                    self._log("warn", f"不可算文件夹删除失败：{name}：{err}")

        # Q8: build .inp from .xyz only for need_inp folders; never overwrite
        # an existing .inp. Made at run time, not during the read-only precheck.
        entries: dict[str, dict[str, Any]] = {}
        pending: list[tuple[str, Path]] = []
        skipped_done = 0
        skipped_unusable = 0
        build_errors: list[str] = []
        for name, info in pc["molecules"].items():
            status = info["status"]
            folder = base / name
            if status == "done":
                entries[name] = {"status": "done", "elapsed": 0, "reason": "已完成，跳过"}
                skipped_done += 1
                continue
            if status == "unusable":
                if name in deleted:
                    continue  # already permanently removed
                entries[name] = {"status": "skipped", "elapsed": 0, "reason": "不可算（缺 .inp 与 .xyz）"}
                skipped_unusable += 1
                continue
            if status == "need_inp":
                if not create_inp:
                    entries[name] = {"status": "skipped", "elapsed": 0, "reason": "有 .xyz，但未允许生成 .inp"}
                    skipped_unusable += 1
                    continue
                try:
                    inp = self.make_inp_from_xyz(
                        folder, name, method_line or BASE_DEFAULT_METHOD_LINE,
                        maxcore_mb, nprocs, charge, multiplicity,
                        stage=stage, nroots=nroots, iroot=iroot,
                        irootmult=irootmult, dosoc=dosoc, tda=tda,
                        printlevel=printlevel,
                    )
                except (OSError, ValueError) as exc:
                    build_errors.append(name)
                    entries[name] = {"status": "failed", "elapsed": 0, "reason": f"生成 .inp 失败: {exc}"}
                    self._log("fail", f"FAIL {name}: 生成 .inp 失败: {exc}")
                    continue
                entries[name] = {"status": "pending", "elapsed": 0, "reason": "由 .xyz 现场生成 .inp"}
                pending.append((name, inp))
                continue
            # pending (has .inp)
            inp = Path(info["input"])
            entries[name] = {"status": "pending", "elapsed": 0, "reason": info.get("reason", "")}
            pending.append((name, inp))

        self._stop.clear()
        self._state = self._blank_state()
        slots = max(1, min(7, int(concurrency or 1)))
        self._set(
            running=True, root=str(base), total=len(entries),
            molecules=entries, started_at=time.time(), finished_at=None,
            concurrency=slots,
            slots=[{"slot": i + 1, "molecule": "", "status": "idle",
                    "stage": "", "elapsed": 0} for i in range(slots)],
        )
        skipped_total = skipped_done + skipped_unusable
        if skipped_total:
            self._set(skipped=skipped_total)
        if build_errors:
            self._set(failed=len(build_errors))
        self._log(
            "info",
            f"开始运行 {len(pending)} 个分子 / {slots} 槽位（总线程上限 {slots * int(nprocs)}）"
            f"（{skipped_done} 个已完成跳过 / "
            f"{skipped_unusable} 个不可算跳过 / {len(deleted)} 个不可算永久删除 / "
            f"{len(build_errors)} 个生成 .inp 失败；失败者直接移入回收站）",
        )
        for name, entry in entries.items():
            if entry["status"] == "done":
                self._log("skip", f"SKIP {name}: 目录产物判定已完成")
        if not pending:
            self._set(running=False, finished_at=time.time())
            self._log("info", "没有需要运行的分子，批次结束")
            return {
                "success": True, "queued": 0, "all_done": not build_errors,
                "precheck": pc, "deleted": deleted,
            }

        self._thread = threading.Thread(
            target=self._loop,
            args=(pending, orca_path, extra_args, int(maxcore_mb), int(nprocs), slots),
            daemon=True,
        )
        self._thread.start()
        return {
            "success": True, "queued": len(pending), "skipped": skipped_total,
            "precheck": pc, "deleted": deleted, "concurrency": slots,
        }

    def stop(self) -> dict[str, Any]:
        if not self._state["running"]:
            return {"success": False, "error": "当前没有运行中的批次"}
        # v1.26: no new molecules; jobs already running are left to finish.
        self._stop.set()
        self._log("warn", "收到停止请求：当前槽位跑完后不再启动新分子")
        return {"success": True}

    def _set_molecule(self, name: str, **kwargs: Any) -> None:
        with self._lock:
            entry = self._state["molecules"].setdefault(
                name, {"status": "pending", "elapsed": 0, "reason": ""}
            )
            entry.update(kwargs)

    def _set_slot(self, slot: int, **kwargs: Any) -> None:
        with self._lock:
            slots = self._state.get("slots") or []
            if 0 <= slot < len(slots):
                slots[slot].update(kwargs)

    def _bump(self, field: str, delta: int = 1) -> None:
        """Thread-safe counter increment (v1.26)."""
        with self._lock:
            self._state[field] = int(self._state.get(field) or 0) + int(delta)

    def _loop(
        self, items: list[tuple[str, Path]], orca_path: str, extra_args: str,
        maxcore_mb: int, nprocs: int, concurrency: int = 1,
    ) -> None:
        """v1.26 coordinator: fan molecules out to N workers, then finalise."""
        try:
            slots = max(1, min(7, int(concurrency or 1)))
            self._set(
                concurrency=slots,
                slots=[{"slot": i + 1, "molecule": "", "status": "idle",
                        "stage": "", "elapsed": 0} for i in range(slots)],
            )
            work: queue_mod.Queue = queue_mod.Queue()
            for item in items:
                work.put(item)
            workers: list[threading.Thread] = []
            for slot in range(slots):
                thread = threading.Thread(
                    target=self._worker,
                    args=(slot, work, orca_path, extra_args, maxcore_mb, nprocs),
                    daemon=True,
                )
                workers.append(thread)
                thread.start()
            for thread in workers:
                thread.join()
        except Exception as exc:  # noqa: BLE001 - never kill the coordinator
            self._log("fail", f"运行异常：{exc}")
        finally:
            # Stop = no new molecules; anything still queued is marked skipped.
            with self._lock:
                remaining = 0
                for entry in self._state["molecules"].values():
                    if entry.get("status") == "pending":
                        entry.update(status="skipped", reason="用户停止")
                        remaining += 1
                if remaining:
                    self._state["skipped"] = int(self._state.get("skipped") or 0) + remaining
                snap = dict(self._state)
            if remaining:
                self._log("warn", f"已停止，剩余 {remaining} 个分子不再运行")
            self._set(running=False, current="", finished_at=time.time())
            self._jobs.clear()
            self._log(
                "info",
                f"批次结束：成功 {snap['done']} / 失败 {snap['failed']} / 跳过 {snap['skipped']}",
            )
            if self.on_finish is not None:
                try:
                    self.on_finish(self.status())
                except Exception:  # noqa: BLE001 - notification must not break batches
                    pass

    def _worker(
        self, slot: int, work: queue_mod.Queue, orca_path: str, extra_args: str,
        maxcore_mb: int, nprocs: int,
    ) -> None:
        while not self._stop.is_set():
            try:
                name, inp_path = work.get_nowait()
            except queue_mod.Empty:
                break
            try:
                self._run_item(
                    slot, name, inp_path, orca_path, extra_args, maxcore_mb, nprocs
                )
            except Exception as exc:  # noqa: BLE001 - one slot must not kill others
                prefix = f"[槽{slot + 1}] {name}"
                self._log("fail", f"{prefix}: 槽位异常：{exc}")
                self._set_molecule(name, status="failed", reason=f"槽位异常: {exc}")
                self._bump("failed")
                self._set_slot(slot, status="failed", elapsed=0)
            finally:
                work.task_done()
        self._set_slot(slot, molecule="", status="idle", stage="")

    def _run_item(
        self, slot: int, name: str, inp_path: Path, orca_path: str,
        extra_args: str, maxcore_mb: int, nprocs: int,
    ) -> None:
        """Run one molecule on one slot. All per-molecule logs carry a slot tag."""
        prefix = f"[槽{slot + 1}] {name}"
        self._set_slot(slot, molecule=name, status="running", stage="运行中", elapsed=0)
        self._set_molecule(name, status="running", reason="")
        with self._lock:
            if not self._state.get("current"):
                self._state["current"] = name
        self._log("run", f"{prefix}: _RUN")
        started = time.time()
        try:
            changed = apply_run_params(inp_path, maxcore_mb, nprocs)
            if changed:
                self._log("info", f"{prefix}: 已应用 maxcore={maxcore_mb} / nprocs={nprocs}")
        except OSError as exc:
            self._log("warn", f"{prefix}: 参数写入失败（沿用原 .inp）: {exc}")

        out_path = inp_path.with_suffix(".out")
        job = OrcaJob(
            orca_path, str(inp_path), str(out_path), extra_args,
            cwd=str(inp_path.parent),
        )
        with self._lock:
            self._jobs[slot] = job
            self._job = job
        try:
            job.start()
            while job.state == JobState.RUNNING:
                # stop() deliberately does NOT kill running jobs (v1.26 Q6).
                time.sleep(0.25)
            if job._thread is not None:
                job._thread.join(timeout=3.0)
            status = job.status()
        finally:
            with self._lock:
                self._jobs.pop(slot, None)
                self._job = None
        elapsed = round(time.time() - started, 1)

        if status["state"] == JobState.STOPPED:
            self._log("warn", f"{prefix}: 用户停止，文件夹保留")
            self._set_molecule(name, status="skipped", elapsed=elapsed, reason="用户停止")
            self._bump("skipped")
            self._set_slot(slot, status="skipped", elapsed=elapsed)
            return

        ok = (
            status["state"] == JobState.FINISHED
            and status.get("normal_end")
            and status.get("optimization_converged") is not False
        )
        if ok:
            self._log("done", f"{prefix}: DONE")
            self._set_molecule(name, status="done", elapsed=elapsed, reason="")
            self._bump("done")
            self._set_slot(slot, status="done", elapsed=elapsed)
        else:
            reason = status.get("state")
            self._log("fail", f"{prefix}: FAIL（判定={reason}）")
            # v1.36: notify, then recycle the failed molecule folder.
            self._record_failure(name, str(reason))
            folder = inp_path.parent
            moved, error = move_to_recycle_bin(folder)
            if moved:
                self._log("fail", f"{prefix}: 文件夹已移入回收站 → {folder}")
            else:
                self._log("warn", f"{prefix}: 移入回收站失败，文件夹保留：{error}")
            self._set_molecule(name, status="failed", elapsed=elapsed, reason=str(reason))
            self._bump("failed")
            self._set_slot(slot, status="failed", elapsed=elapsed)
