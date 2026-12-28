"""v1.66: password-gated application exit.

Protects long-running calculation tasks from an accidental or casual window
close.  The stored value is a SHA-256 digest, never the plaintext password, so
extracting the exe cannot reveal the phrase directly.

Scope (honest limitation): this guards the *normal* close path (title-bar X,
Alt+F4, menu quit) via pywebview's cancellable ``closing`` event.  It cannot
stop Task Manager / taskkill / logoff / power-off -- those are kernel-level
operations no user-mode application can intercept.  For those, the pipeline's
file-truth stage resume is the real safety net.
"""

from __future__ import annotations

import hashlib
import hmac

# SHA-256 of the user-chosen exit phrase. Keep only the digest in source.
EXIT_PASSWORD_SHA256 = (
    "244b4f6ccff37f5c993e810638d166f335f7dc366eada7cd7a1bb2f8524d26a5"
)


def password_matches(candidate: object) -> bool:
    """Constant-time comparison of a typed password against the stored digest."""
    raw = str(candidate or "")
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return hmac.compare_digest(digest, EXIT_PASSWORD_SHA256)


def prompt_password(title: str = "退出需要密码",
                    prompt: str = "请输入退出密码（防止误关正在运行的计算任务）：") -> bool:
    """Show a modal, always-on-top, masked password box.

    Returns True only when the typed value matches.  Any error (no display,
    tkinter missing, dialog cancelled) fails closed -> returns False, so a
    broken dialog can never let the app close without the password.
    """
    try:
        import tkinter as tk
        from tkinter import simpledialog

        root = tk.Tk()
        root.withdraw()          # hide the empty root window
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        try:
            answer = simpledialog.askstring(
                title, prompt, show="*", parent=root)
        except Exception:
            answer = None
        finally:
            try:
                root.destroy()
            except Exception:
                pass
        return answer is not None and password_matches(answer)
    except Exception:
        return False


def install_exit_guard(window) -> bool:
    """Attach the password check to a pywebview window's closing event.

    pywebview calls closing handlers synchronously on the UI thread and treats
    a handler return value of False as "cancel the close".  A wrong password
    returns False (cancel); a correct one returns True (let it close normally).
    """
    events = getattr(window, "events", None)
    closing = getattr(events, "closing", None)
    if closing is None:
        return False

    def on_closing():
        if not prompt_password():
            return False          # cancel: wrong password or cancelled
        # Correct password: let pywebview close normally. No destroy() call:
        # that would re-enter the closing event and risk a double dialog.
        # Returning True = do not cancel.
        return True

    closing += on_closing
    return True
