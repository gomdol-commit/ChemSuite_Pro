"""Real-time CPU / memory / GPU sampling, stdlib only (v1.19).

Windows CPU and memory come from kernel32 via ctypes - no psutil, no extra
dependency, works in a PyInstaller onefile build. GPU uses nvidia-smi when
available; otherwise ``available=False`` is returned so the UI can show dashes.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from typing import Any

_CREATE_NO_WINDOW = 0x08000000


def _is_windows() -> bool:
    return sys.platform == "win32"


def sample_cpu(interval: float = 0.15) -> dict[str, Any]:
    """Return {"percent": float, "cores": int} or percent=None if unavailable."""
    cores = os.cpu_count() or 1
    if not _is_windows():
        return {"percent": None, "cores": cores}
    try:
        import ctypes
        from ctypes import wintypes

        class FileTime(ctypes.Structure):
            _fields_ = [
                ("low", wintypes.DWORD),
                ("high", wintypes.DWORD),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetSystemTimes.argtypes = [
            ctypes.POINTER(FileTime), ctypes.POINTER(FileTime), ctypes.POINTER(FileTime)
        ]
        kernel32.GetSystemTimes.restype = wintypes.BOOL

        def snap():
            idle, kernel, user = FileTime(), FileTime(), FileTime()
            if not kernel32.GetSystemTimes(
                ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
            ):
                raise OSError("GetSystemTimes failed")
            return tuple(
                (ft.high << 32) | ft.low for ft in (idle, kernel, user)
            )

        idle1, kernel1, user1 = snap()
        time.sleep(max(0.05, float(interval)))
        idle2, kernel2, user2 = snap()

        idle_d = idle2 - idle1
        kernel_d = kernel2 - kernel1
        user_d = user2 - user1
        total_d = kernel_d + user_d
        if total_d <= 0:
            return {"percent": None, "cores": cores}
        percent = 100.0 * (1.0 - idle_d / total_d)
        return {"percent": round(max(0.0, min(100.0, percent)), 1), "cores": cores}
    except Exception:  # noqa: BLE001 - metrics must never break the API
        return {"percent": None, "cores": cores}


def sample_memory() -> dict[str, Any]:
    """Return {"percent": float, "used_gb": float, "total_gb": float}."""
    if not _is_windows():
        return {"percent": None, "used_gb": None, "total_gb": None}
    try:
        import ctypes
        from ctypes import wintypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", wintypes.DWORD),
                ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(MemoryStatus)
        if not kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            raise OSError("GlobalMemoryStatusEx failed")
        total = status.ullTotalPhys
        used = total - status.ullAvailPhys
        return {
            "percent": round(float(status.dwMemoryLoad), 1),
            "used_gb": round(used / (1024 ** 3), 1),
            "total_gb": round(total / (1024 ** 3), 1),
        }
    except Exception:  # noqa: BLE001
        return {"percent": None, "used_gb": None, "total_gb": None}


def sample_gpu() -> dict[str, Any]:
    """Return GPU utilization via nvidia-smi; available=False when absent."""
    unavailable = {
        "available": False, "percent": None, "used_mb": None,
        "total_mb": None, "name": "",
    }
    if not _is_windows():
        return unavailable
    try:
        cmd = [
            "nvidia-smi",
            "--query-gpu=name,utilization.gpu,memory.used,memory.total",
            "--format=csv,noheader,nounits",
        ]
        completed = subprocess.run(
            cmd, capture_output=True, text=True, timeout=2.0,
            creationflags=_CREATE_NO_WINDOW,
        )
        line = (completed.stdout or "").strip().splitlines()
        if completed.returncode != 0 or not line:
            return unavailable
        parts = [p.strip() for p in line[0].split(",")]
        if len(parts) < 4:
            return unavailable
        return {
            "available": True,
            "percent": round(float(parts[1]), 1),
            "used_mb": round(float(parts[2]), 0),
            "total_mb": round(float(parts[3]), 0),
            "name": parts[0],
        }
    except Exception:  # noqa: BLE001 - no NVIDIA driver / timeout / not found
        return unavailable


def sample_all() -> dict[str, Any]:
    """Single snapshot suitable for the monitoring UI."""
    return {
        "success": True,
        "cpu": sample_cpu(),
        "memory": sample_memory(),
        "gpu": sample_gpu(),
        "time": time.strftime("%H:%M:%S"),
    }
