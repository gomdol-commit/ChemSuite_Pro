"""v1.66: password gate on the normal close path.

Covers:
  - SHA-256 digest stored (no plaintext in source)
  - password_matches: correct / wrong / empty / None
  - install_exit_guard attaches to a pywebview-style closing Event
  - wrong password cancels the close; correct password allows it
  - no destroy() call (avoids re-entrant closing / double dialog)
  - main.py: confirm_close disabled, guard installed
  - build.spec bundles tkinter for the modal dialog
  - resume (file-truth stage resume) still present for the real safety net
  - version bumped to 1.66 with ExitPasswordGuard tag
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api import OrcaAppAPI  # noqa: E402
from core.exit_guard import (  # noqa: E402
    EXIT_PASSWORD_SHA256, password_matches, install_exit_guard,
)

MAIN_SRC = (ROOT / "main.py").read_text(encoding="utf-8")
SPEC_SRC = (ROOT / "build.spec").read_text(encoding="utf-8")
PIPELINE_SRC = (ROOT / "core" / "batch" / "pipeline.py").read_text(encoding="utf-8")
API_SRC = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")


class FakeEvent:
    """Mimics pywebview Event.set() semantics for closing."""
    def __init__(self):
        self.items = []

    def __iadd__(self, fn):
        self.items.append(fn)
        return self

    def fire(self):
        # pywebview: set() returns True when any handler returned False.
        values = [fn() for fn in list(self.items)]
        return any(v is False for v in values)


class FakeEvents:
    def __init__(self):
        self.closing = FakeEvent()


class FakeWindow:
    def __init__(self):
        self.events = FakeEvents()
        self.destroy_calls = 0

    def destroy(self):
        self.destroy_calls += 1


class PasswordTests(unittest.TestCase):
    def test_digest_stored_not_plaintext(self):
        src = (ROOT / "core" / "exit_guard.py").read_text(encoding="utf-8")
        self.assertNotIn("wanghuiyong", src)
        self.assertEqual(len(EXIT_PASSWORD_SHA256), 64)
        self.assertTrue(all(c in "0123456789abcdef" for c in EXIT_PASSWORD_SHA256))

    def test_matches_only_exact_password(self):
        self.assertTrue(password_matches("wanghuiyong"))
        for bad in ("wanghuiyon", "wanghuiyongg", "WANGHUIYONG", "", None, 123):
            self.assertFalse(password_matches(bad), bad)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.window = FakeWindow()
        self.real_prompt = None

    def test_attach(self):
        self.assertTrue(install_exit_guard(self.window))
        self.assertEqual(len(self.window.events.closing.items), 1)

    def test_wrong_password_cancels_close(self):
        import core.exit_guard as eg
        original = eg.prompt_password
        eg.prompt_password = lambda: False
        try:
            install_exit_guard(self.window)
            self.assertTrue(self.window.events.closing.fire())  # cancel
            self.assertEqual(self.window.destroy_calls, 0)
        finally:
            eg.prompt_password = original

    def test_correct_password_allows_close(self):
        import core.exit_guard as eg
        original = eg.prompt_password
        eg.prompt_password = lambda: True
        try:
            install_exit_guard(self.window)
            self.assertFalse(self.window.events.closing.fire())  # allow
            # no destroy() call -> no re-entrant closing / double dialog
            self.assertEqual(self.window.destroy_calls, 0)
        finally:
            eg.prompt_password = original

    def test_missing_event_fails_closed(self):
        self.assertFalse(install_exit_guard(object()))


class WiringTests(unittest.TestCase):
    def test_main_uses_guard_instead_of_confirm_close(self):
        self.assertIn("confirm_close=False", MAIN_SRC)
        self.assertIn("install_exit_guard(window)", MAIN_SRC)
        self.assertNotIn("confirm_close=True", MAIN_SRC)

    def test_tkinter_bundled(self):
        self.assertIn("'tkinter'", SPEC_SRC)
        self.assertIn("'tkinter.simpledialog'", SPEC_SRC)

    def test_resume_safety_net_intact(self):
        # Real protection for tasks against hard kill: file-truth resume.
        self.assertIn("resume", PIPELINE_SRC)
        self.assertIn("pipeline_state.json", PIPELINE_SRC)

    def test_version(self):
        with tempfile.TemporaryDirectory() as td:
            v = OrcaAppAPI(td).get_app_info()["version"]
        self.assertTrue(v.startswith("1.84"), v)
        self.assertIn("ExitPasswordGuard", v)
        self.assertIn('"version": "1.84', API_SRC)


if __name__ == "__main__":
    unittest.main()
