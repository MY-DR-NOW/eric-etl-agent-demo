"""One Eric at a time: an exclusive lock file in the sandbox folder.

Two cycles at once could load the same file twice or interleave writes. The lock is created atomically
(O_CREAT | O_EXCL), so exactly one process wins. A lock older than `max_age_s` is treated as left behind by a crashed
run and replaced. Age is used instead of checking whether the owner process is alive because probing a process id
is unreliable on Windows and the runtime guard blocks `os.kill`.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

DEFAULT_MAX_AGE_S = 2 * 60 * 60


def acquire(lock: Path, max_age_s: float = DEFAULT_MAX_AGE_S) -> bool:
    """True if this process now holds the lock; False if another live run holds it."""
    for _ in range(2):
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = time.time() - lock.stat().st_mtime
            except FileNotFoundError:
                continue  # released between our two looks: try again
            if age <= max_age_s:
                return False
            try:
                lock.unlink()  # stale: a crashed run left it behind
            except FileNotFoundError:
                pass
            continue
        with os.fdopen(fd, "w") as fh:
            fh.write(f"pid={os.getpid()}\n")  # for a person reading it; never used to decide anything
        return True
    return False


def release(lock: Path) -> None:
    try:
        lock.unlink()
    except FileNotFoundError:
        pass
