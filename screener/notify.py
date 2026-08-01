"""Desktop notifications (macOS via osascript; console fallback elsewhere)."""
from __future__ import annotations

import logging
import platform
import subprocess

log = logging.getLogger(__name__)


def notify(title: str, message: str) -> None:
    if platform.system() == "Darwin":
        try:
            script = f'display notification "{_esc(message)}" with title "{_esc(title)}" sound name "Glass"'
            subprocess.run(["osascript", "-e", script], check=False,
                           capture_output=True, timeout=5)
            return
        except Exception as exc:  # pragma: no cover
            log.warning("osascript notification failed: %s", exc)
    # Fallback: visible console line (also what CI/tests see).
    print(f"[NOTIFY] {title}: {message}")


def _esc(s: str) -> str:
    return s.replace('"', "'").replace("\\", "/")
