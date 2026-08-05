"""Project-anchored paths + safe JSON persistence.

Fixes two data-integrity hazards found in review:
1. CWD-relative state paths — running the CLI from another directory used
   to create a second, divergent ledger. All state now anchors to the
   project root regardless of where commands run.
2. Concurrent writers (CLI + UI) doing last-writer-wins on JSON files.
   Writes are now atomic (tmp + rename) and serialized with an OS-level
   file lock.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / ".state"


def resolve(path: str | Path) -> Path:
    """Resolve a possibly-relative configured path against the project root."""
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


@contextmanager
def file_lock(target: Path):
    """Advisory lock serializing writers of `target` across processes."""
    lock_path = target.with_suffix(target.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
    try:
        try:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
        except ImportError:              # non-POSIX fallback: best effort
            pass
        yield
    finally:
        try:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
        except ImportError:
            pass
        os.close(fd)


def _replace_with_retry(tmp: str, target: Path, attempts: int = 6, delay: float = 0.05) -> None:
    """os.replace onto `target` can transiently fail on Windows with
    PermissionError [WinError 5] when antivirus/indexing briefly opens a
    just-created file — retry with backoff instead of a spurious failure.
    # ponytail: fixed retry count/delay, bump if it still flakes under load.
    """
    for attempt in range(attempts):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay * (attempt + 1))


def atomic_write_json(target: Path, data) -> None:
    """Write JSON atomically under an inter-process lock."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(target):
        fd, tmp = tempfile.mkstemp(dir=str(target.parent),
                                   prefix=target.name, suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(data, fh, indent=2, default=str)
            _replace_with_retry(tmp, target)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
