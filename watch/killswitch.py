"""Kill switch: one stop file (or one setting) drops ERIC to watch-only.

Rules that do not change:
  * Anything that could act (every function in `watch/actions.py`) must call `guard()` first. If the switch is on, `guard()`
    raises `KillSwitchOn` and nothing is done. Watching, judging, mail and pages keep running: the switch stops acting, not seeing.
  * The switch is on when the stop file exists OR the setting `ERIC_KILL` is `1`. The stop file is `ERIC_STOP` in the
    ERIC folder, or the path in `ERIC_STOP_FILE`. A person creates or removes it (`tools/kill.py`).
  * The file holds only a time and a short plain reason. Its content is never read as an instruction.
  * An unreadable path counts as ON (fail safe): if ERIC cannot tell, it does not act.
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Mapping, Optional

STOP_NAME = "ERIC_STOP"
_REASON_OK = re.compile(r"^[A-Za-z0-9_ ,.;:()'/%\-]{1,120}$")


class KillSwitchOn(Exception):
    """Raised by `guard()` when ERIC must not act."""


def _env(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def stop_path(root: Path, env: Optional[Mapping[str, str]] = None) -> Path:
    custom = _env(env).get("ERIC_STOP_FILE", "").strip()
    return Path(custom) if custom else root / STOP_NAME


def is_stopped(root: Path, env: Optional[Mapping[str, str]] = None) -> bool:
    if _env(env).get("ERIC_KILL", "").strip() == "1":
        return True
    try:
        return stop_path(root, env).exists()
    except OSError:  # cannot tell: do not act
        return True


def guard(root: Path, env: Optional[Mapping[str, str]] = None) -> None:
    if is_stopped(root, env):
        raise KillSwitchOn("kill switch is on: ERIC is watch-only")


def set_stopped(
    root: Path, on: bool, reason: str = "", now: Optional[datetime] = None, env: Optional[Mapping[str, str]] = None
) -> str:
    """Turn the stop file on or off. Writes only that one file. Returns a short status line."""
    path = stop_path(root, env)
    if not on:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return status_line(root, env)
    text = reason.strip() or "stopped by a person"
    if not _REASON_OK.match(text):
        raise ValueError("reason must be plain words, up to 120 characters")
    stamp = (now or datetime.now()).isoformat(timespec="seconds")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{stamp} {text}\n", encoding="utf-8")
    return status_line(root, env)


def status_line(root: Path, env: Optional[Mapping[str, str]] = None) -> str:
    if is_stopped(root, env):
        return "kill switch ON: ERIC is watch-only (it watches and tells, it does not act)"
    return "kill switch off"
