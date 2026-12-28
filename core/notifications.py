"""Desktop notifications for batch completion (zero third-party dependencies).

Windows: System.Windows.Forms.NotifyIcon through a hidden PowerShell process,
so the packaged onefile exe stays dependency-free and never flashes a console.
Other platforms: no-op; the web UI falls back to the HTML5 Notification API.
"""

import os
import subprocess
import sys

# Keep the toast alive for a few seconds, then dispose of the tray icon.
_PS_SCRIPT = r"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$ni = New-Object System.Windows.Forms.NotifyIcon
$ni.Icon = [System.Drawing.SystemIcons]::Information
$ni.BalloonTipTitle = $env:ORCA_NOTIFY_TITLE
$ni.BalloonTipText = $env:ORCA_NOTIFY_MESSAGE
$ni.Visible = $true
$ni.ShowBalloonTip(5000)
Start-Sleep -Seconds 7
$ni.Dispose()
"""


def notify(title: str, message: str) -> bool:
    """Fire a Windows balloon notification. Returns False when unavailable."""
    if sys.platform != "win32":
        return False
    try:
        env = dict(os.environ)
        env["ORCA_NOTIFY_TITLE"] = str(title)[:120]
        env["ORCA_NOTIFY_MESSAGE"] = str(message)[:240]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle",
             "Hidden", "-Command", _PS_SCRIPT],
            env=env,
            creationflags=flags,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        return True
    except (OSError, ValueError):
        return False


def batch_finish_message(stats: dict) -> str:
    """Format a batch-completion notification from a runner status snapshot."""
    done = int(stats.get("done") or 0)
    failed = int(stats.get("failed") or 0)
    skipped = int(stats.get("skipped") or 0)
    return "成功 {0} / 失败 {1} / 跳过 {2}".format(done, failed, skipped)
