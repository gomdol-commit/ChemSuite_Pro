"""
ORCA subprocess runner: one job at a time, live output, clean cancellation.

Lessons borrowed from Orcanvas (runtime/jobs.py) and ORCA-Nova (process_windows.go):
- never silently overwrite a previous .out  -> timestamped backup first
- exit code 0 is NOT enough to call a job successful -> check ORCA's own final line
- MPI children must die with the parent -> Windows Job Object, fallback taskkill /T /F
- run ORCA at low CPU priority so the desktop stays responsive

Stdlib only.
"""

import os
import sys
import time
import shutil
import tempfile
import threading
import subprocess
from pathlib import Path

ERROR_KEYWORDS = ("ERROR", "ABNORMAL", "FATAL", "FAILED", "SEGMENTATION", "INSUFFICIENT")
NORMAL_END = "ORCA TERMINATED NORMALLY"
OPT_CONVERGED = "THE OPTIMIZATION HAS CONVERGED"
OPT_NOT_CONVERGED = "THE OPTIMIZATION DID NOT CONVERGE"

# Win32 CreateProcess flags. CREATE_NO_WINDOW hides the console window that
# Windows allocates for console-subsystem children (orca.exe, taskkill.exe).
# stdout/stderr are still captured through PIPE, so logs and .out are unaffected.
CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


# ---------------------------------------------------------------------------
# Windows Job Object: confine the whole process tree (ORCA + MPI ranks).
# Fallback to taskkill if anything fails.
# ---------------------------------------------------------------------------
class _JobObject:
    def __init__(self):
        self.job = None
        self.close_job = None
        self.available = False
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
            # v1.38: declare OpenProcess too. ctypes defaults to c_long (32-bit),
            # which truncates 64-bit process handles and silently breaks
            # AttachProcessToJobObject (the whole process-tree kill guarantee).
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            job = k32.CreateJobObjectW(None, None)
            if not job or job == ctypes.c_void_p(-1).value:
                return

            class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
                class Basic(ctypes.Structure):
                    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                                ("PerJobUserTimeLimit", ctypes.c_longlong),
                                ("LimitFlags", wintypes.DWORD),
                                ("MinimumWorkingSetSize", ctypes.c_size_t),
                                ("MaximumWorkingSetSize", ctypes.c_size_t),
                                ("ActiveProcessLimit", wintypes.DWORD),
                                ("Affinity", ctypes.c_size_t),
                                ("PriorityClass", wintypes.DWORD),
                                ("SchedulingClass", wintypes.DWORD)]
                class Io(ctypes.Structure):
                    _fields_ = [("ReadOperationCount", ctypes.c_ulonglong),
                                ("WriteOperationCount", ctypes.c_ulonglong),
                                ("OtherOperationCount", ctypes.c_ulonglong),
                                ("ReadTransferCount", ctypes.c_ulonglong),
                                ("WriteTransferCount", ctypes.c_ulonglong),
                                ("OtherTransferCount", ctypes.c_ulonglong)]
                _fields_ = [("BasicLimitInformation", Basic),
                            ("IoInfo", Io),
                            ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t),
                            ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]

            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
            ok = k32.SetInformationJobObject(
                job, 9, ctypes.byref(info), ctypes.sizeof(info))
            if not ok:
                k32.CloseHandle(job)
                return
            self.job = job
            self.k32 = k32
            self.available = True
        except Exception:
            self.job = None
            self.available = False

    def attach(self, pid):
        if not self.available:
            return False
        try:
            PROCESS_SET_QUOTA_AND_TERMINATE = 0x101
            handle = self.k32.OpenProcess(PROCESS_SET_QUOTA_AND_TERMINATE, False, pid)
            if not handle:
                return False
            ok = self.k32.AssignProcessToJobObject(self.job, handle)
            self.k32.CloseHandle(handle)
            return bool(ok)
        except Exception:
            return False

    def terminate(self):
        if not self.available or not self.job:
            return False
        try:
            return bool(self.k32.TerminateJobObject(self.job, 1))
        except Exception:
            return False

    def close(self):
        if self.available and self.job:
            try:
                self.k32.CloseHandle(self.job)
            except Exception:
                pass
            self.job = None
            self.available = False


def kill_process_tree(proc, job_object=None):
    """Terminate a process and all children (MPI-safe)."""
    if proc is None or proc.poll() is not None:
        return False
    killed = False
    if job_object is not None:
        killed = job_object.terminate()
    if not killed:
        try:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                )
            else:
                proc.terminate()
            killed = True
        except Exception:
            try:
                proc.kill()
                killed = True
            except Exception:
                pass
    return killed


def path_needs_ascii_sandbox(*paths):
    """ORCA <= 5.x truncates command lines at spaces and mangles non-ASCII paths.

    Return True if any supplied path contains a space, a quote, or a non-ASCII
    character -- in that case the job should run from a clean ASCII sandbox.
    """
    for p in paths:
        s = os.fspath(p)
        if not s.isascii() or any(ch in s for ch in (' ', '"', "'")):
            return True
    return False


def make_ascii_sandbox():
    """Create a fresh temp directory with a guaranteed pure-ASCII path."""
    base = tempfile.gettempdir()
    if path_needs_ascii_sandbox(base):
        # System TEMP itself is unusual (non-ASCII user profile): use drive root.
        drive = os.path.splitdrive(base)[0] or os.path.splitdrive(os.getcwd())[0]
        base = os.path.join(drive + os.sep, "orca_runner_sandbox")
    os.makedirs(base, exist_ok=True)
    return tempfile.mkdtemp(prefix="orca_pro_", dir=base)


def copy_inputs_to_sandbox(source_dir, sandbox_dir, inp_path):
    """Copy the .inp and any sibling input files (e.g. .gbw for %moinp) to sandbox.

    Returns the path of the .inp inside the sandbox.
    """
    src = Path(source_dir)
    dst = Path(sandbox_dir)
    # Copy every regular file in the molecule folder so relative references
    # inside the .inp (%moinp, *xyzfile, etc.) still resolve. Skip outputs.
    skip_suffixes = {".out", ".tmp"}
    for item in src.iterdir():
        if item.is_file() and item.suffix.lower() not in skip_suffixes:
            shutil.copy2(str(item), str(dst / item.name))
    sandbox_inp = dst / Path(inp_path).name
    return str(sandbox_inp)


def copy_artifacts_from_sandbox(sandbox_dir, target_dir, inp_name):
    """Copy all ORCA products (except the .inp) back to the original folder."""
    src = Path(sandbox_dir)
    dst = Path(target_dir)
    copied = []
    for item in src.iterdir():
        if not item.is_file():
            continue
        if item.name == inp_name:
            continue
        try:
            shutil.copy2(str(item), str(dst / item.name))
            copied.append(item.name)
        except OSError:
            pass
    return copied


def backup_existing_output(out_path):
    """Rename an existing non-empty .out to <stem>.<timestamp>.out. Returns new path or None."""
    out = Path(out_path)
    try:
        if not out.is_file() or out.stat().st_size == 0:
            return None
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(out.stat().st_mtime))
        dest = out.with_name(f"{out.stem}.{stamp}.out")
        n = 2
        while dest.exists():
            dest = out.with_name(f"{out.stem}.{stamp}-{n}.out")
            n += 1
        out.rename(dest)
        return str(dest)
    except Exception:
        return None


def scan_output_markers(out_path, chunk_size=1024 * 1024):
    """Scan the WHOLE .out for ORCA end/convergence markers.

    v1.22: the previous tail-only check (8000 bytes) misclassified long S1/T1
    outputs when "THE OPTIMIZATION HAS CONVERGED" fell outside the tail. Read
    in chunks with a small overlap so markers split across chunks are found.
    """
    normal = False
    converged = None
    overlap = b""
    try:
        with open(out_path, "rb") as handle:
            while True:
                chunk = handle.read(chunk_size)
                if not chunk:
                    break
                text = (overlap + chunk).decode("utf-8", errors="replace").upper()
                if not normal and NORMAL_END in text:
                    normal = True
                if OPT_NOT_CONVERGED in text:
                    converged = False
                elif converged is None and OPT_CONVERGED in text:
                    converged = True
                overlap = (overlap + chunk)[-1024:]
        return normal, converged
    except Exception:
        return False, None


def check_output_result(out_path):
    """Return (normal_end, optimization_converged_or_None) from the whole .out."""
    return scan_output_markers(out_path)


class JobState:
    IDLE = "idle"
    RUNNING = "running"
    FINISHED = "finished"
    STOPPED = "stopped"
    ERROR = "error"


class OrcaJob:
    def __init__(self, orca_path, inp_path, out_path, extra_args="", cwd=None):
        self.orca_path = orca_path
        self.inp_path = inp_path
        self.out_path = out_path
        self.extra_args = extra_args
        self.cwd = cwd or str(Path(inp_path).parent)
        self.state = JobState.IDLE
        self.proc = None
        self.start_time = None
        self.end_time = None
        self.returncode = None
        self.lines = []
        self.new_lines = []
        self.error_count = 0
        self.backup_path = None
        self.normal_end = False
        self.optimization_converged = None
        self._lock = threading.Lock()
        self._thread = None
        self._job_object = None
        self._low_priority = True
        # v1.17: ASCII sandbox for paths ORCA cannot handle (spaces / non-ASCII).
        self._sandbox_dir = None
        self._exec_inp = inp_path
        self._exec_cwd = self.cwd
        self._sandbox_used = False
        if path_needs_ascii_sandbox(self.cwd, inp_path):
            try:
                self._sandbox_dir = make_ascii_sandbox()
                self._exec_inp = copy_inputs_to_sandbox(
                    self.cwd, self._sandbox_dir, inp_path)
                self._exec_cwd = self._sandbox_dir
                self._sandbox_used = True
            except Exception as e:
                # If sandbox setup fails, fall back to running in place rather
                # than losing the job entirely; the failure will surface in ORCA.
                self._sandbox_dir = None
                self._exec_inp = inp_path
                self._exec_cwd = self.cwd

    @property
    def elapsed(self):
        if self.start_time is None:
            return 0.0
        end = self.end_time or time.time()
        return end - self.start_time

    def status(self):
        with self._lock:
            new = list(self.new_lines)
            self.new_lines = []
            return {
                "state": self.state,
                "returncode": self.returncode,
                "elapsed": round(self.elapsed, 1),
                "line_count": len(self.lines),
                "new_lines": new,
                "error_count": self.error_count,
                "orca": self.orca_path,
                "inp": self.inp_path,
                "out": self.out_path,
                "backup": self.backup_path,
                "normal_end": self.normal_end,
                "optimization_converged": self.optimization_converged,
                "sandbox_used": self._sandbox_used,
            }

    def start(self):
        if self.state == JobState.RUNNING:
            return False
        self.state = JobState.RUNNING
        self.start_time = time.time()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return True

    def stop(self):
        if self.state != JobState.RUNNING:
            return False
        ok = kill_process_tree(self.proc, self._job_object)
        if ok:
            self.state = JobState.STOPPED
            self._append("[用户强制停止 - 输出可能不完整]")
        return ok

    def _append(self, text):
        with self._lock:
            is_err = any(k in text.upper() for k in ERROR_KEYWORDS)
            self.lines.append(text)
            self.new_lines.append((text, is_err))
            if is_err:
                self.error_count += 1

    def _run(self):
        try:
            # Never silently destroy previous results.
            self.backup_path = backup_existing_output(self.out_path)
            if self.backup_path:
                self._append(f"[备份] 旧输出已保存为 {Path(self.backup_path).name}")

            cmd = [self.orca_path, self._exec_inp]
            if self.extra_args.strip():
                cmd.extend(self.extra_args.split())
            if self._sandbox_used:
                self._append("[沙箱] 检测到路径含空格或非 ASCII 字符，已在纯 ASCII 临时目录运行，完成后拷回产物")

            popen_kwargs = {}
            if sys.platform == "win32":
                # Hide ORCA's black console window; stdout is still piped to .out.
                flags = CREATE_NO_WINDOW
                if self._low_priority:
                    flags |= BELOW_NORMAL_PRIORITY_CLASS
                popen_kwargs["creationflags"] = flags
                self._job_object = _JobObject()

            with open(self.out_path, "w", encoding="utf-8", errors="replace") as out_f:
                self.proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    cwd=self._exec_cwd, text=True, encoding="utf-8", errors="replace",
                    bufsize=1, stdin=subprocess.DEVNULL, **popen_kwargs,
                )
                if self._job_object is not None:
                    self._job_object.attach(self.proc.pid)
                self._append(f"[启动] {' '.join(cmd)}")
                for line in self.proc.stdout:
                    out_f.write(line)
                    out_f.flush()
                    self._append(line.rstrip("\n"))
                self.returncode = self.proc.wait()
                if self.proc.stdout is not None:
                    self.proc.stdout.close()
        except Exception as e:
            self._append(f"[启动失败] {e}")
            self.state = JobState.ERROR
        finally:
            if self._job_object is not None:
                self._job_object.close()
            # Copy every ORCA product back to the original (possibly non-ASCII)
            # folder, then remove the ASCII sandbox. Downstream stages keep
            # reading coordinates from the original path, unchanged.
            if self._sandbox_dir is not None:
                try:
                    copied = copy_artifacts_from_sandbox(
                        self._sandbox_dir, self.cwd, Path(self.inp_path).name)
                    if copied:
                        self._append(f"[沙箱] 已拷回 {len(copied)} 个产物文件")
                except Exception as e:
                    self._append(f"[沙箱] 产物拷回失败: {e}")
                try:
                    shutil.rmtree(self._sandbox_dir, ignore_errors=True)
                except Exception:
                    pass
            self.end_time = time.time()

            # Exit code alone is not trustworthy: ORCA 6.1.1 can exit 0 on unfinished runs.
            self.normal_end, self.optimization_converged = check_output_result(self.out_path)

            if self.state == JobState.RUNNING:
                if self.returncode == 0 and self.normal_end:
                    if self.optimization_converged is False:
                        self.state = JobState.ERROR
                        self._append("[结果] 优化未收敛（尽管 ORCA 正常结束）")
                    else:
                        self.state = JobState.FINISHED
                else:
                    self.state = JobState.ERROR
                    reason = "缺少 ORCA TERMINATED NORMALLY" if self.returncode == 0 else f"退出码 {self.returncode}"
                    self._append(f"[结果] 判定失败：{reason}")
            self._append(f"[结束] 退出码 {self.returncode} / 耗时 {self.elapsed:.1f} 秒")
