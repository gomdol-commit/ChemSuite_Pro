"""One-click six-stage ORCA pipeline (v1.21).

Pipeline: ground-state opt -> S1 opt -> SOC single point -> T1 opt -> force -> freq.

Design decisions confirmed with the user:
- Only the ground-state root is required; the other five roots default to
  sibling directories under the same parent and can be edited in the UI.
- A molecule folder is identified by ``<root>/<name>/<name>.inp``. The initial
  ground-state folder contains only that .inp; its coordinates are reused to
  re-generate the stage input from the confirmed template.
- Geometry hand-off reads the ORCA-written ``.xyz`` of the upstream stage:
  S1 <- base, SOC/T1 <- S1, force/freq <- base. If an Opt stage did not write
  an .xyz, the final coordinates are extracted from its .out as a fallback.
- Any stage failure moves that molecule's active stage folders to the Windows
  recycle bin (with a throttled notification). v1.34: no failure record file is
  written any more. The pipeline continues with the next molecule.
- Resume is STAGE-level: on start, each stage folder is inspected on disk. A
  stage with a normally terminated .out (and converged .xyz for opt stages) is
  skipped; incomplete stages are rerun with the old .out backed up by OrcaJob.
- Concurrency is molecule-level (max 6, configurable); stages within one
  molecule always run serially.
- Progress is persisted to pipeline_state.json for resume after a restart.
"""

from __future__ import annotations

import json
import queue as queue_mod
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..runner import JobState, OrcaJob, check_output_result
from ..run_log import append as append_run_log
from .base_generator import BASE_DEFAULT_METHOD_LINE, parse_inp_coordinates
from .cleanup_runner import move_to_recycle_bin
from .s1_generator import S1_DEFAULT_METHOD_LINE, read_xyz_coordinates
from .soc_generator import SOC_DEFAULT_METHOD_LINE
from .t1_generator import T1_DEFAULT_METHOD_LINE
from .force_generator import FORCE_DEFAULT_METHOD_LINE
from .freq_generator import FREQ_DEFAULT_METHOD_LINE
from .inp_generator import extract_final_xyz

STAGE_ORDER: tuple[str, ...] = ("base", "s1", "soc", "t1", "force", "freq")
# v1.30: the user can pick "five" (skip the frequency stage) before a run.
FIVE_STAGE_ORDER: tuple[str, ...] = STAGE_ORDER[:-1]
STAGE_LABELS: dict[str, str] = {
    "base": "优化基态", "s1": "S1优化", "soc": "SOC计算",
    "t1": "T1优化", "force": "力计算", "freq": "振动",
}
DEFAULT_DIR_NAMES: dict[str, str] = {
    "base": "优化基态", "s1": "S1优化", "soc": "SOC计算",
    "t1": "T1优化", "force": "力计算", "freq": "振动",
}
GEOMETRY_FROM: dict[str, str | None] = {
    "base": None, "s1": "base", "soc": "s1", "t1": "s1",
    "force": "base", "freq": "base",
}
OPT_STAGES = ("base", "s1", "t1")


def normalize_stages(value: Any = None) -> tuple[str, ...]:
    """Resolve a mode name or explicit stage list to canonical active stages.

    ``None`` / ``"six"`` -> all six stages (default, backwards compatible).
    ``"five"`` -> base -> force, never touching the freq folder.
    An explicit iterable is filtered into STAGE_ORDER order; an empty or
    unknown value falls back to the full six-stage pipeline.
    """
    if value is None or value == "" or value in ("six", "6", 6, "all"):
        return STAGE_ORDER
    if value in ("five", "5", 5):
        return FIVE_STAGE_ORDER
    if isinstance(value, dict):
        return normalize_stages(value.get("mode"))
    if isinstance(value, (list, tuple, set, frozenset)):
        picked = tuple(stage for stage in STAGE_ORDER if stage in value)
        # Only the two supported modes are accepted; anything else (including
        # an arbitrary subset such as ["freq"]) falls back to all six stages.
        return picked if picked in (FIVE_STAGE_ORDER, STAGE_ORDER) else STAGE_ORDER
    return STAGE_ORDER


def stage_mode(value: Any = None) -> str:
    """Return the compact mode name for persistence and UI labels."""
    return "five" if normalize_stages(value) == FIVE_STAGE_ORDER else "six"


DEFAULT_STAGE_CONFIG: dict[str, dict[str, Any]] = {
    "base": {
        "method_line": BASE_DEFAULT_METHOD_LINE, "maxcore_mb": 3000, "nprocs": 8,
        "charge": 0, "multiplicity": 1,
    },
    "s1": {
        "method_line": S1_DEFAULT_METHOD_LINE, "maxcore_mb": 3000, "nprocs": 16,
        "nroots": 5, "iroot": 1, "irootmult": "singlet", "charge": 0, "multiplicity": 1,
    },
    "soc": {
        "method_line": SOC_DEFAULT_METHOD_LINE, "maxcore_mb": 3000, "nprocs": 16,
        "nroots": 5, "dosoc": True, "tda": False, "printlevel": 3,
        "charge": 0, "multiplicity": 1,
    },
    "t1": {
        "method_line": T1_DEFAULT_METHOD_LINE, "maxcore_mb": 3000, "nprocs": 16,
        "nroots": 5, "iroot": 1, "irootmult": "triplet", "charge": 0, "multiplicity": 1,
    },
    "force": {
        "method_line": FORCE_DEFAULT_METHOD_LINE, "maxcore_mb": 3000, "nprocs": 8,
        "charge": 0, "multiplicity": 1,
    },
    "freq": {
        # v1.71: match the single-stage freq page (v1.69) -- analytical
        # Hessian is memory-hungry; 6000 MB avoids ORCA auto-batching.
        "method_line": FREQ_DEFAULT_METHOD_LINE, "maxcore_mb": 6000, "nprocs": 12,
        "charge": 0, "multiplicity": 1,
    },
}


def default_targets(source_root: str | Path) -> dict[str, str]:
    """Derive the five sibling stage roots from the ground-state root."""
    base = Path(source_root).resolve()
    parent = base.parent
    return {stage: str(parent / DEFAULT_DIR_NAMES[stage]) for stage in STAGE_ORDER}


def build_stage_inp(stage: str, coordinates: list[str], cfg: dict[str, Any]) -> str:
    """Assemble one stage .inp from its confirmed template."""
    from .base_generator import build_base_inp_text
    from .s1_generator import build_s1_inp_text
    from .soc_generator import build_soc_inp_text
    from .t1_generator import build_t1_inp_text
    from .force_generator import build_force_inp_text
    from .freq_generator import build_freq_inp_text

    method = str(cfg.get("method_line") or DEFAULT_STAGE_CONFIG[stage]["method_line"])
    maxcore = int(cfg.get("maxcore_mb", DEFAULT_STAGE_CONFIG[stage]["maxcore_mb"]))
    nprocs = int(cfg.get("nprocs", DEFAULT_STAGE_CONFIG[stage]["nprocs"]))
    charge = int(cfg.get("charge", 0))
    mult = int(cfg.get("multiplicity", 1))

    if stage == "base":
        return build_base_inp_text(coordinates, method, maxcore, nprocs, charge, mult)
    if stage == "s1":
        return build_s1_inp_text(
            coordinates, method, maxcore, nprocs,
            int(cfg.get("nroots", 5)), int(cfg.get("iroot", 1)),
            str(cfg.get("irootmult", "singlet")), charge, mult,
        )
    if stage == "soc":
        return build_soc_inp_text(
            coordinates, method, maxcore, nprocs,
            int(cfg.get("nroots", 5)), cfg.get("dosoc", True),
            cfg.get("tda", False), int(cfg.get("printlevel", 3)), charge, mult,
        )
    if stage == "t1":
        return build_t1_inp_text(
            coordinates, method, maxcore, nprocs,
            int(cfg.get("nroots", 5)), int(cfg.get("iroot", 1)),
            str(cfg.get("irootmult", "triplet")), charge, mult,
        )
    if stage == "force":
        return build_force_inp_text(coordinates, method, maxcore, nprocs, charge, mult)
    if stage == "freq":
        return build_freq_inp_text(coordinates, method, maxcore, nprocs, charge, mult)
    raise ValueError(f"未知阶段: {stage}")


def find_molecules(source_root: str | Path) -> list[str]:
    """Return molecule names whose ground-state folder contains a .inp."""
    base = Path(source_root)
    if not base.is_dir():
        return []
    names: list[str] = []
    for folder in sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name):
        if (folder / f"{folder.name}.inp").is_file() or any(folder.glob("*.inp")):
            names.append(folder.name)
    return names


def stage_status(folder: Path, name: str, stage: str) -> tuple[bool, str]:
    """Inspect on-disk artifacts and decide whether one stage is complete.

    v1.21 stage-level resume is file-truth based: pipeline_state.json is only a
    cache for timing/UI. A stage counts as done only when ORCA wrote a normal
    ending; optimization stages additionally require convergence and a readable
    .xyz for downstream geometry hand-off.
    """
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


def _write_xyz(path: Path, coordinates: list[str], molecule: str) -> None:
    body = "\n".join(coordinates)
    path.write_text(
        f"{len(coordinates)}\nCoordinates from ORCA-job {molecule}\n{body}\n",
        encoding="utf-8",
    )


class PipelineRunner:
    """Molecule-parallel, stage-serial six-step ORCA pipeline with resume."""

    def __init__(
        self,
        state_path: str | Path | None = None,
        job_factory: Callable[..., OrcaJob] | None = None,
        max_logs: int = 500,
        log_dir: str | Path | None = None,
        on_finish: Callable[[dict[str, Any]], None] | None = None,
        on_fail: Callable[[str, str, str], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._jobs: dict[int, OrcaJob] = {}
        self._job_factory = job_factory or OrcaJob
        self._max_logs = int(max_logs)
        self.log_dir = str(log_dir) if log_dir else ""
        self.on_finish = on_finish
        self.on_fail = on_fail  # v1.28: throttled failure notification
        self.state_path = Path(state_path) if state_path else None
        self._state = self._blank_state()

    @staticmethod
    def _blank_state() -> dict[str, Any]:
        return {
            "version": 1, "running": False, "source_root": "", "concurrency": 7,
            "total": 0, "done": 0, "failed": 0, "skipped": 0,
            "molecules": {}, "completed": [], "logs": [],
            # v1.30: stages selected for the current batch (legacy states = six).
            "active_stages": list(STAGE_ORDER),
            "started_at": None, "finished_at": None,
        }

    # ------------------------------------------------------------------
    # status / logging / persistence
    # ------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        with self._lock:
            snap = dict(self._state)
            slots = [dict(s) for s in snap.get("slots", [])]
            molecules = {
                name: {
                    "status": entry.get("status", "pending"),
                    "stages": dict(entry.get("stages", {})),
                    "times": dict(entry.get("times") or {}),
                    "reasons": dict(entry.get("reasons") or {}),
                }
                for name, entry in snap.get("molecules", {}).items()
            }
            active = normalize_stages(snap.get("active_stages"))
            result = {
                "success": True, **snap, "slots": slots, "molecules": molecules,
                "active_stages": list(active), "stage_mode": stage_mode(active),
                "logs": list(self._state["logs"]),
            }
        result.update(self._progress_summary(result))
        return result

    @staticmethod
    def _progress_summary(snap: dict[str, Any]) -> dict[str, Any]:
        """Derive overall completion and a rough ETA from recorded stage times."""
        total = int(snap.get("total") or 0)
        done = int(snap.get("done") or 0)
        failed = int(snap.get("failed") or 0)
        skipped = int(snap.get("skipped") or 0)
        running = bool(snap.get("running"))

        # Focus molecule: first running slot, else first unfinished molecule.
        focus = ""
        for slot in snap.get("slots", []):
            if slot.get("status") == "running" and slot.get("molecule"):
                focus = slot["molecule"]
                break
        if not focus:
            for name, entry in snap.get("molecules", {}).items():
                if entry.get("status") != "done":
                    focus = name
                    break
        if not focus and snap.get("molecules"):
            focus = next(iter(snap["molecules"]))

        active = normalize_stages(snap.get("active_stages"))
        active_set = set(active)
        focus_entry = snap.get("molecules", {}).get(focus, {})
        stage_times = dict(focus_entry.get("times") or {})
        stage_states = dict(focus_entry.get("stages") or {})

        # Overall progress = done molecules / total, with in-flight partial credit.
        # v1.30: the denominator follows the selected stage count, so five-stage
        # runs reach 100% after force instead of stalling at 5/6.
        partial = 0.0
        for entry in snap.get("molecules", {}).values():
            if entry.get("status") == "done":
                continue  # already counted in `done`
            stages = entry.get("times") or {}
            measured = sum(
                1 for stage, value in stages.items()
                if stage in active_set and float(value) > 0
            )
            if measured:
                partial += measured / max(1, len(active))
        progress = min(100.0, round(100.0 * (done + partial) / total, 1)) if total else 0.0

        # ETA: average recorded stage time * remaining stages across unfinished molecules.
        all_times: list[float] = []
        for entry in snap.get("molecules", {}).values():
            all_times.extend(
                float(v) for stage, v in (entry.get("times") or {}).items()
                if stage in active_set
            )
        avg_stage = sum(all_times) / len(all_times) if all_times else 0.0
        remaining_stages = 0
        for entry in snap.get("molecules", {}).values():
            if entry.get("status") == "done":
                continue
            finished = sum(
                1 for stage, value in (entry.get("times") or {}).items()
                if stage in active_set and float(value) > 0
            )
            remaining_stages += max(0, len(active) - finished)
        concurrency = max(1, int(snap.get("concurrency") or 1))
        eta_seconds = (
            int(avg_stage * remaining_stages / concurrency)
            if running and avg_stage > 0 and remaining_stages else None
        )

        started = snap.get("started_at")
        finished = snap.get("finished_at")
        elapsed_seconds = (
            int((finished or time.time()) - started) if started else 0
        )
        return {
            "progress": progress,
            "focus_molecule": focus,
            "focus_stage": next(
                (s.get("stage") for s in snap.get("slots", [])
                 if s.get("molecule") == focus and s.get("status") == "running"),
                "",
            ),
            "stage_times": {k: round(float(v), 1) for k, v in stage_times.items()},
            "stage_states": stage_states,
            "eta_seconds": eta_seconds,
            "elapsed_seconds": elapsed_seconds,
        }

    def _log(self, level: str, text: str) -> None:
        with self._lock:
            self._state["logs"].append({
                "time": time.strftime("%H:%M:%S"), "level": level, "text": text,
            })
            if len(self._state["logs"]) > self._max_logs:
                self._state["logs"] = self._state["logs"][-self._max_logs:]
        # v1.27: mirror every line to the daily rolling log on disk.
        append_run_log(self.log_dir, level, text, "pipeline")

    def _set(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)

    def _mutate_mol(self, name: str, **kwargs: Any) -> None:
        with self._lock:
            entry = self._state["molecules"].setdefault(name, {"status": "pending", "stages": {}})
            entry.update(kwargs)

    def _persist(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
            with self._lock:
                payload = {
                    "version": 1,
                    "source_root": self._state["source_root"],
                    "concurrency": self._state["concurrency"],
                    "active_stages": list(
                        normalize_stages(self._state.get("active_stages"))
                    ),
                    "completed": list(self._state["completed"]),
                    "molecules": {
                        name: {
                            "status": entry.get("status", "pending"),
                            "stages": dict(entry.get("stages") or {}),
                            "times": dict(entry.get("times") or {}),
                            "reasons": dict(entry.get("reasons") or {}),
                        }
                        for name, entry in self._state["molecules"].items()
                    },
                }
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError as exc:
            self._log("warn", f"进度保存失败: {exc}")

    def _load_state(self) -> dict[str, Any]:
        if self.state_path is None or not self.state_path.is_file():
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def preview(
        self, source_root: str, targets: dict[str, str] | None = None,
        active_stages: Any = None,
    ) -> dict[str, Any]:
        active = normalize_stages(active_stages)
        names = find_molecules(source_root)
        roots = default_targets(source_root) if names else {}
        roots["base"] = str(Path(source_root).resolve()) if names else ""
        for stage in STAGE_ORDER:
            value = (targets or {}).get(stage, "")
            if value:
                roots[stage] = str(Path(value))
        stages: dict[str, dict[str, str]] = {}
        reasons: dict[str, dict[str, str]] = {}
        for name in names:
            stages[name] = {}
            reasons[name] = {}
            for stage in active:
                folder = Path(roots[stage]) / name
                done, reason = stage_status(folder, name, stage)
                stages[name][stage] = "done" if done else "pending"
                reasons[name][stage] = "" if done else reason
        return {
            "success": True, "count": len(names), "molecules": names,
            "stages": stages, "reasons": reasons,
            "active_stages": list(active), "stage_mode": stage_mode(active),
        }

    def start(
        self,
        source_root: str,
        targets: dict[str, str] | None = None,
        orca_path: str = "",
        extra_args: str = "",
        concurrency: int = 7,
        stages: dict[str, dict[str, Any]] | None = None,
        resume: bool = True,
        active_stages: Any = None,
    ) -> dict[str, Any]:
        active = normalize_stages(active_stages)
        mode_label = "前五阶段（不跑振动）" if len(active) == 5 else "六阶段"
        with self._lock:
            if self._state["running"]:
                return {"success": False, "error": "流水线正在运行"}
        base = Path(source_root)
        if not source_root or not base.is_dir():
            return {"success": False, "error": "优化基态根目录不存在"}
        if not orca_path or not Path(orca_path).is_file():
            return {"success": False, "error": "请先在设置页选择有效的 orca.exe"}

        roots = dict(default_targets(base))
        roots["base"] = str(base)
        for stage in STAGE_ORDER:
            value = (targets or {}).get(stage, "")
            if value:
                roots[stage] = str(Path(value))

        names = find_molecules(base)
        if not names:
            return {"success": False, "error": "优化基态目录下没有含 .inp 的分子文件夹"}

        slots = [
            {"slot": i + 1, "molecule": "", "stage": "", "status": "idle"}
            for i in range(max(1, min(7, int(concurrency))))
        ]
        saved = self._load_state() if resume else {}
        saved_molecules = (
            saved.get("molecules", {})
            if resume and saved.get("source_root") == str(base) and isinstance(saved, dict)
            else {}
        )

        # v1.21: file-truth stage scan. Unchecking resume forces a full rerun.
        stage_done_map: dict[str, dict[str, dict[str, Any]]] = {}
        molecule_entries: dict[str, dict[str, Any]] = {}
        pending: list[str] = []
        all_done: list[str] = []
        for name in names:
            info: dict[str, dict[str, Any]] = {}
            for stage in active:
                if resume:
                    done, reason = stage_status(Path(roots[stage]) / name, name, stage)
                else:
                    done, reason = False, ""
                info[stage] = {"done": done, "reason": reason}
            stage_done_map[name] = info
            saved_entry = saved_molecules.get(name, {})
            times = (
                dict(saved_entry.get("times") or {})
                if isinstance(saved_entry, dict) and resume else {}
            )
            done_all = all(info[s]["done"] for s in active)
            molecule_entries[name] = {
                "status": "done" if done_all else "pending",
                "stages": {
                    s: ("done" if info[s]["done"] else "pending") for s in active
                },
                "times": times,
                "reasons": {
                    s: info[s]["reason"] for s in active if not info[s]["done"]
                },
            }
            (all_done if done_all else pending).append(name)

        skipped = len(all_done)
        self._stop.clear()
        self._state = self._blank_state()
        self._set(
            running=bool(pending), source_root=str(base), concurrency=len(slots),
            active_stages=list(active),
            total=len(names), done=skipped, skipped=skipped, slots=slots,
            started_at=time.time() if pending else None,
            finished_at=None if pending else time.time(),
            molecules=molecule_entries, completed=sorted(all_done),
        )
        self._persist()
        if not pending:
            self._log("info", f"所有分子的{mode_label}产物均已存在，无需重跑")
            return {
                "success": True, "queued": 0, "slots": len(slots),
                "skipped": skipped, "all_done": True,
            }

        work = queue_mod.Queue()
        for name in pending:
            work.put(name)
        cfg = {
            "roots": roots,
            "active_stages": list(active),
            "orca_path": orca_path,
            "extra_args": extra_args or "",
            "stages": {
                stage: {**DEFAULT_STAGE_CONFIG[stage], **(stages or {}).get(stage, {})}
                for stage in STAGE_ORDER
            },
            "stage_done": stage_done_map,
            "saved_times": {name: dict(molecule_entries[name]["times"]) for name in names},
        }
        self._log(
            "info",
            f"一键流水启动（{mode_label}）：{len(pending)} 个待跑（阶段级续跑）/ "
            f"{skipped} 个分子全部完成跳过",
        )
        for name in pending:
            why = "；".join(
                f"{STAGE_LABELS[s]}:{info['reason']}"
                for s, info in stage_done_map[name].items()
                if not info["done"]
            )
            self._log("info", f"{name} 待算原因：{why}")
        workers: list[threading.Thread] = []
        for index in range(len(slots)):
            thread = threading.Thread(
                target=self._worker, args=(index, work, cfg), daemon=True,
                name=f"pipeline-slot-{index + 1}",
            )
            self._threads.append(thread)
            workers.append(thread)
            thread.start()

        # Watchdog: once every worker has finished, mark the pipeline idle so the
        # UI stops polling and a resumed start can read the fully persisted state.
        def _finish() -> None:
            for worker in workers:
                worker.join()
            self._persist()
            self._set(running=False, finished_at=time.time())
            self._log("info", "一键流水已全部结束")
            if self.on_finish is not None:
                try:
                    self.on_finish(self.status())
                except Exception:  # noqa: BLE001 - notification must not break batches
                    pass

        watcher = threading.Thread(target=_finish, daemon=True, name="pipeline-watcher")
        self._threads.append(watcher)
        watcher.start()
        return {"success": True, "queued": len(pending), "slots": len(slots)}

    def stop(self) -> dict[str, Any]:
        if not self._state["running"]:
            return {"success": False, "error": "当前没有运行中的流水线"}
        self._stop.set()
        with self._lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            try:
                if job.state == JobState.RUNNING:
                    job.stop()
            except Exception:  # noqa: BLE001
                pass
        self._log("warn", "收到停止请求：当前阶段结束后不再启动新分子")
        return {"success": True}

    def reset(self) -> dict[str, Any]:
        """Clear saved progress so the next start runs everything from scratch."""
        if self._state["running"]:
            return {"success": False, "error": "请先停止流水线"}
        if self.state_path and self.state_path.is_file():
            try:
                self.state_path.unlink()
            except OSError as exc:
                return {"success": False, "error": f"清除进度失败: {exc}"}
        self._log("info", "已清除断点进度，下次将从头重跑")
        return {"success": True}

    # ------------------------------------------------------------------
    # worker threads
    # ------------------------------------------------------------------
    def _worker(self, slot: int, work: queue_mod.Queue, cfg: dict[str, Any]) -> None:
        try:
            while not self._stop.is_set():
                try:
                    name = work.get_nowait()
                except queue_mod.Empty:
                    break
                self._set_slot(slot, molecule=name, stage="准备", status="running")
                self._run_molecule(slot, name, cfg)
                work.task_done()
        except Exception as exc:  # noqa: BLE001 - never kill a worker silently
            self._log("fail", f"槽位 {slot + 1} 异常: {exc}")
        finally:
            self._set_slot(slot, molecule="", stage="", status="idle")
            with self._lock:
                self._jobs.pop(slot, None)

    def _set_slot(self, slot: int, **kwargs: Any) -> None:
        with self._lock:
            slots = self._state.get("slots", [])
            if 0 <= slot < len(slots):
                slots[slot].update(kwargs)

    def _record_failure(self, name: str, stage: str, reason: str) -> None:
        """Notify only; the caller then recycles the molecule's folders."""
        if self.on_fail is not None:
            try:
                self.on_fail(name, stage, reason)
            except Exception:
                pass  # a notification failure must never break a batch

    def _run_molecule(self, slot: int, name: str, cfg: dict[str, Any]) -> None:
        roots: dict[str, str] = cfg["roots"]
        self._log("run", f"_RUN {name}（槽位 {slot + 1}）")
        initial_dir = Path(roots["base"]) / name
        candidates = [initial_dir / f"{name}.inp"] + sorted(initial_dir.glob("*.inp"))
        initial_inp = next((p for p in candidates if p.is_file()), None)
        if initial_inp is None:
            self._log("fail", f"FAIL {name}: 找不到初始 .inp")
            self._record_failure(name, "准备", "找不到初始 .inp")
            self._cleanup_molecule(name, roots, cfg.get("active_stages"))
            self._bump("failed")
            return

        try:
            coords0, _, _ = parse_inp_coordinates(initial_inp)
        except (OSError, ValueError) as exc:
            self._log("fail", f"FAIL {name}: 初始 .inp 坐标读取失败: {exc}")
            self._record_failure(name, "准备", f"初始 .inp 坐标读取失败: {exc}")
            self._cleanup_molecule(name, roots, cfg.get("active_stages"))
            self._bump("failed")
            return

        active = normalize_stages(cfg.get("active_stages"))
        for stage in active:
            if self._stop.is_set():
                self._log("warn", f"{name}: 用户停止，剩余阶段不再运行（文件夹保留）")
                self._bump("skipped")
                return

            # v1.21: stage-level resume. Skip only stages whose on-disk
            # artifacts were verified at start (file truth, not state cache).
            if cfg.get("stage_done", {}).get(name, {}).get(stage, {}).get("done"):
                with self._lock:
                    entry = self._state["molecules"][name]
                    stage_map = dict(entry["stages"])
                    stage_map[stage] = "done"
                    entry["stages"] = stage_map
                    times = dict(entry.get("times") or {})
                    times.setdefault(
                        stage,
                        float(cfg.get("saved_times", {}).get(name, {}).get(stage, 0.0)),
                    )
                    entry["times"] = times
                self._log("skip", f"SKIP {name}/{STAGE_LABELS[stage]}：目录产物判定已完成")
                continue

            self._set_slot(slot, stage=STAGE_LABELS[stage], status="running")
            coordinates = coords0
            if stage != "base":
                coordinates = self._geometry_for(name, stage, roots)
                if not coordinates:
                    self._log("fail", f"FAIL {name}/{STAGE_LABELS[stage]}: 上游坐标不可用")
                    self._record_failure(name, stage, "上游坐标不可用")
                    self._cleanup_molecule(name, roots, cfg.get("active_stages"))
                    self._bump("failed")
                    return

            target_dir = Path(roots[stage]) / name
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                inp_path = target_dir / f"{name}.inp"
                inp_path.write_text(
                    build_stage_inp(stage, coordinates, cfg["stages"][stage]), encoding="utf-8",
                )
            except OSError as exc:
                self._log("fail", f"FAIL {name}/{STAGE_LABELS[stage]}: 写 .inp 失败: {exc}")
                self._record_failure(name, stage, f"写 .inp 失败: {exc}")
                self._cleanup_molecule(name, roots, cfg.get("active_stages"))
                self._bump("failed")
                return

            out_path = inp_path.with_suffix(".out")
            job = self._job_factory(
                cfg["orca_path"], str(inp_path), str(out_path), cfg["extra_args"],
                cwd=str(target_dir),
            )
            with self._lock:
                self._jobs[slot] = job
            stage_started = time.time()
            job.start()
            while job.state == JobState.RUNNING:
                if self._stop.is_set():
                    try:
                        job.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    break
                time.sleep(0.25)
            if job._thread is not None:
                job._thread.join(timeout=3.0)

            status = job.status()
            with self._lock:
                self._jobs.pop(slot, None)
            if status["state"] == JobState.STOPPED:
                self._log("warn", f"{name}: 用户停止（文件夹保留）")
                self._bump("skipped")
                return
            ok = (
                status["state"] == JobState.FINISHED
                and status.get("normal_end")
                and status.get("optimization_converged") is not False
            )
            if not ok:
                reason = (
                    f"state={status.get('state')}; "
                    f"normal_end={status.get('normal_end')}; "
                    f"converged={status.get('optimization_converged')}; "
                    f"returncode={status.get('returncode')}; "
                    f"error_count={status.get('error_count')}"
                )
                self._log(
                    "fail",
                    f"FAIL {name}/{STAGE_LABELS[stage]}（{reason}）→ 该分子所选 {len(active)} 个阶段文件夹移入回收站",
                )
                self._record_failure(name, stage, reason)
                self._cleanup_molecule(name, roots, cfg.get("active_stages"))
                self._bump("failed")
                return

            if stage in OPT_STAGES:
                self._ensure_xyz(name, stage, roots, out_path)
            with self._lock:
                entry = self._state["molecules"][name]
                stage_map = dict(entry["stages"])
                stage_map[stage] = "done"
                entry["stages"] = stage_map
                times = dict(entry.get("times") or {})
                times[stage] = time.time() - stage_started
                entry["times"] = times
            self._log("done", f"DONE {name}/{STAGE_LABELS[stage]}")
            self._persist()

        with self._lock:
            if name not in self._state["completed"]:
                self._state["completed"].append(name)
            self._state["molecules"][name]["status"] = "done"
        self._bump("done")
        self._set_slot(slot, stage="完成", status="done")
        self._log("done", f"DONE {name}：所选 {len(active)} 个阶段全部完成")
        self._persist()

    def _bump(self, key: str) -> None:
        with self._lock:
            self._state[key] = self._state.get(key, 0) + 1

    def _geometry_for(self, name: str, stage: str, roots: dict[str, str]) -> list[str]:
        upstream = GEOMETRY_FROM[stage]
        if not upstream:
            return []
        folder = Path(roots[upstream]) / name
        if folder.is_dir():
            preferred = folder / f"{name}.xyz"
            candidates = [preferred] if preferred.is_file() else [
                p for p in sorted(folder.glob("*.xyz")) if "_trj" not in p.stem
            ]
            for xyz in candidates:
                try:
                    coords, _ = read_xyz_coordinates(xyz)
                    return coords
                except (OSError, ValueError):
                    continue
        out = folder / f"{name}.out"
        if out.is_file():
            try:
                text = out.read_text(encoding="utf-8", errors="replace")
                block = extract_final_xyz(text)
                coords = block.splitlines() if block else []
                coords = [line for line in coords if line.strip()]
                if coords:
                    _write_xyz(folder / f"{name}.xyz", coords, name)
                    self._log("info", f"{name}/{STAGE_LABELS[upstream]}: 从 .out 兜底提取最终坐标")
                    return coords
            except OSError:
                pass
        return []

    def _ensure_xyz(self, name: str, stage: str, roots: dict[str, str], out_path: Path) -> None:
        folder = out_path.parent
        if (folder / f"{name}.xyz").is_file():
            return
        try:
            text = out_path.read_text(encoding="utf-8", errors="replace")
            block = extract_final_xyz(text)
            coords = [line for line in (block or "").splitlines() if line.strip()]
            if coords:
                _write_xyz(folder / f"{name}.xyz", coords, name)
        except OSError:
            pass

    def _cleanup_molecule(
        self, name: str, roots: dict[str, str], active: Any = None,
    ) -> None:
        # v1.30: only the folders of the selected stages are recycled. A
        # five-stage run must never touch an existing freq result.
        seen: set[str] = set()
        for stage in normalize_stages(active):
            folder = Path(roots[stage]) / name
            key = str(folder)
            if key in seen:
                continue
            seen.add(key)
            moved, error = move_to_recycle_bin(folder)
            if moved:
                self._log("fail", f"{name}: {STAGE_LABELS[stage]} 文件夹已移入回收站")
            elif folder.exists():
                self._log("warn", f"{name}: {STAGE_LABELS[stage]} 移入回收站失败: {error}")
        with self._lock:
            self._state["molecules"][name]["status"] = "failed"
