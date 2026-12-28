"""Daily rolling run log shared by the pipeline and the six single-stage runners.

Every UI log line is mirrored to <app_home>/logs/run_YYYY-MM-DD.log so a closed
window never loses the processing history. Failed molecules go to the Windows
recycle bin and are reported as notifications; this log is the human-readable
chronological record.
"""

import threading
import time
from pathlib import Path

_LOCK = threading.Lock()


def append(log_dir, level: str, text: str, source: str = "") -> None:
    """Append one timestamped line to today's run log. Never raises."""
    if not log_dir:
        return
    try:
        root = Path(log_dir)
        root.mkdir(parents=True, exist_ok=True)
        path = root / ("run_" + time.strftime("%Y-%m-%d") + ".log")
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        prefix = "[{0}] [{1}]".format(stamp, str(level or "info").upper())
        if source:
            prefix += " [" + str(source) + "]"
        line = prefix + " " + str(text) + "\n"
        with _LOCK:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line)
    except (OSError, ValueError):
        pass  # logging must never break a running batch
