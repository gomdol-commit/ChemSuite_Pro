"""Read-only hardware profile and ORCA version detection (no third-party deps)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from typing import Any

# ORCA does NOT implement --version: it treats the argument as an input file
# name, prints its version banner, then reports "Cannot open input file".
# Therefore we parse the banner text, not a dedicated version reply.
_VERSION_PATTERNS = [
    re.compile(r"\bORCA\s+version\s*(\d+(?:\.\d+)*)", re.I),
    re.compile(r"\bversion\s*(\d+(?:\.\d+){1,})\b", re.I),
    re.compile(r"\bORCA\s*[-_]?\s*v?(\d+(?:\.\d+){1,})\b", re.I),
    re.compile(r"\bORCA\s*[-_]?\s*v?(\d+)\b", re.I),
]
_PATH_PATTERNS = [
    re.compile(r"orca[\s_\-]?v?(\d+(?:[._]\d+){1,})", re.I),
    re.compile(r"orca[\s_\-]?v?(\d+)", re.I),
]

# Cache results: hardware probing must not add seconds to every job.
_CACHE: dict[str, Any] = {}


def parse_orca_version_text(raw: str) -> str | None:
    """Extract an ORCA version string from captured stdout/stderr text."""
    if not raw:
        return None
    for pattern in _VERSION_PATTERNS:
        match = pattern.search(raw)
        if match:
            return match.group(1).replace("_", ".")
    return None


def version_from_path(path: str) -> str | None:
    """Fallback: infer the version from an install folder such as orca_6_0_1."""
    if not path:
        return None
    normalized = path.replace("\\", "/")
    parts = normalized.split("/")
    # Walk from the deepest folder upwards; the install folder is usually
    # the parent of orca.exe, e.g. D:/ORCA_6_0/orca.exe.
    for part in reversed(parts[:-1]):
        for pattern in _PATH_PATTERNS:
            match = pattern.search(part)
            if match:
                return match.group(1).replace("_", ".")
    return None


def detect_orca_version(orca_exe: str) -> dict[str, Any]:
    """Try to read the ORCA version from the binary without running a job."""
    result = {
        "success": False, "version": None, "raw": "", "source": "",
        "from_path": False,
    }
    if not orca_exe or not os.path.isfile(orca_exe):
        return result
    cache_key = "orca:" + os.path.abspath(orca_exe)
    if cache_key in _CACHE:
        return dict(_CACHE[cache_key])

    # Invocations that are known to terminate quickly on all ORCA versions.
    # No bare invocation: some builds would wait for an input file on stdin.
    # v1.70 fix: ORCA 7's startup banner contains non-UTF-8 bytes (e.g. 0xb4).
    # Reading with text=True made subprocess's reader thread raise
    # UnicodeDecodeError, silently yielding empty output and no version.
    # Read raw bytes and decode tolerantly instead.
    for args in (["--version"], ["-v"]):
        try:
            completed = subprocess.run(
                [orca_exe] + args,
                capture_output=True, text=False, timeout=5,
                creationflags=0x08000000 if sys.platform == "win32" else 0,
            )
            out = completed.stdout or b""
            err = completed.stderr or b""
            raw = (out + b"\n" + err).decode("utf-8", errors="replace")
            version = parse_orca_version_text(raw)
            if version:
                result.update({
                    "success": True, "version": version,
                    "raw": raw.strip()[:800], "source": " ".join(args),
                })
                _CACHE[cache_key] = dict(result)
                return result
        except (OSError, subprocess.SubprocessError):
            continue

    version = version_from_path(orca_exe)
    if version:
        result.update({
            "success": True, "version": version,
            "raw": "inferred from install path", "source": "path",
            "from_path": True,
        })
    _CACHE[cache_key] = dict(result)
    return result


def total_ram_gb() -> float | None:
    """Best-effort physical memory size in GiB (stdlib only)."""
    if sys.platform == "win32":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return round(stat.ullTotalPhys / (1024 ** 3), 1)
        except Exception:
            return None
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    return round(int(line.split()[1]) / 1024 / 1024, 1)
    except (OSError, ValueError, IndexError):
        pass
    return None


def detect_gpu() -> dict[str, Any]:
    """Detect NVIDIA GPUs via a single nvidia-smi query if available."""
    info: dict[str, Any] = {
        "detected": False, "vendor": None, "name": None,
        "vram_mb": None, "driver_version": None, "cuda_version": None,
        "source": "nvidia-smi",
    }
    if "gpu" in _CACHE:
        return dict(_CACHE["gpu"])
    smi = shutil.which("nvidia-smi")
    if not smi:
        info["source"] = "nvidia-smi not found"
        _CACHE["gpu"] = dict(info)
        return info
    try:
        completed = subprocess.run(
            [smi, "--query-gpu=name,memory.total,driver_version,cuda_version",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=4,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
        first = (completed.stdout or "").strip().splitlines()[0] if completed.stdout.strip() else ""
        parts = [p.strip() for p in first.split(",")]
        if len(parts) >= 2:
            info["detected"] = True
            info["vendor"] = "NVIDIA"
            info["name"] = parts[0]
            try:
                info["vram_mb"] = int(float(parts[1]))
            except ValueError:
                pass
            if len(parts) >= 3:
                info["driver_version"] = parts[2]
            if len(parts) >= 4:
                info["cuda_version"] = parts[3]
    except (OSError, subprocess.SubprocessError, IndexError):
        info["source"] = "nvidia-smi query failed"
    _CACHE["gpu"] = dict(info)
    return info


def recommend_concurrency(orca_exe: str = "") -> dict[str, Any]:
    """Conservative slot recommendation for batch jobs.

    A single ORCA job on carbon-dot systems can use several GB, so the
    default stays at 1. More slots are suggested only on clearly larger
    machines, and the user can always override the value in the UI.
    """
    cores = os.cpu_count() or 1
    ram = total_ram_gb()
    version = detect_orca_version(orca_exe).get("version")
    gpu = detect_gpu()

    recommended = 1
    reasons = ["default: 1 slot keeps memory pressure low"]
    if cores >= 8 and ram is not None and ram >= 32:
        recommended = 2
        reasons.append("8+ logical cores and 32+ GB RAM")
    if cores >= 16 and ram is not None and ram >= 64:
        recommended = 3
        reasons.append("16+ logical cores and 64+ GB RAM")
    # v1.68 fix: ORCA 7 GPU acceleration (cuEST) is Linux-only per the official
    # manual §2.26 (RIJK only, not RIJCOSX; range-separated hybrids wrong).
    # On Windows the GPU is never used for calculation, so a detected GPU must
    # NOT cap the slot count -- that would waste a 112-thread workstation.
    # Only cap when a GPU is actually usable (Linux + ORCA 7).
    gpu_usable = (gpu.get("detected") and version and version.startswith("7")
                  and sys.platform.startswith("linux"))
    if gpu_usable:
        recommended = min(recommended, 2)
        reasons.append("ORCA 7 GPU active (Linux+cuEST): cap at 2 slots")
    elif gpu.get("detected") and version and version.startswith("7"):
        reasons.append("GPU detected but ORCA 7 GPU is Linux-only; CPU slots unchanged")
    recommended = max(1, min(7, recommended))
    return {
        "success": True,
        "recommended": recommended,
        "cores": cores,
        "ram_gb": ram,
        "version": version,
        "gpu": gpu,
        "reason": "; ".join(reasons),
    }


def hardware_profile(orca_exe: str = "") -> dict[str, Any]:
    return {
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "orca": detect_orca_version(orca_exe),
        "gpu": detect_gpu(),
        "cpu": {"logical_cores": os.cpu_count() or 1},
        "ram_gb": total_ram_gb(),
        "concurrency": recommend_concurrency(orca_exe),
    }


def reset_hardware_cache() -> None:
    """Clear cached probes (used by tests and after settings change)."""
    _CACHE.clear()
