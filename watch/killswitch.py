"""Kill switch: one stop file (or one setting) drops ERIC to watch-only.

Rules that do not change:
  * Anything that could act (every function in `watch/actions.py`) must call `guard()` first. If the switch is on, `guard()`
    raises `KillSwitchOn` and nothing is done. Watching, judging, mail and pages keep running: the switch stops acting, not seeing.
  * The switch is on when the setting `ERIC_KILL` is `1`, or the stop file `ERIC_STOP` exists in ANY of these places: the path in
    `ERIC_STOP_FILE`; the folder of the mail settings file (`ERIC_MAIL_SETTINGS`, outside the install, so a reinstall or a rollback
    does not remove it); the ERIC folder itself. `on` writes to the first place that is set; `off` removes it everywhere.
  * The file holds only a time and a short plain reason. Its content is never read as an instruction.
  * Fail safe: if the file's state cannot be told (permission denied, a bad path), the switch counts as ON. Only "does not exist"
    counts as off.
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import List, Mapping, Optional

STOP_NAME = "ERIC_STOP"
_REASON_OK = re.compile(r"^[A-Za-z0-9_ ,.;:()'/%\-]{1,120}$")


class KillSwitchOn(Exception):
    """Raised by `guard()` when ERIC must not act."""


def _env(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def candidates(root: Path, env: Optional[Mapping[str, str]] = None) -> List[Path]:
    """Every place a stop file counts, the first one is where `on` writes."""
    e = _env(env)
    found: List[Path] = []
    custom = e.get("ERIC_STOP_FILE", "").strip()
    if custom:
        found.append(Path(custom))
    cfg = e.get("ERIC_MAIL_SETTINGS", "").strip()
    if cfg:
        found.append(Path(cfg).parent / STOP_NAME)
    found.append(root / STOP_NAME)
    return found


def stop_path(root: Path, env: Optional[Mapping[str, str]] = None) -> Path:
    return candidates(root, env)[0]


def _present(path: Path) -> bool:
    """True if the file exists OR its state cannot be told. Only a clean 'not found' is False."""
    try:
        os.stat(str(path))
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return True


def is_stopped(root: Path, env: Optional[Mapping[str, str]] = None) -> bool:
    if _env(env).get("ERIC_KILL", "").strip() == "1":
        return True
    return any(_present(p) for p in candidates(root, env))


def guard(root: Path, env: Optional[Mapping[str, str]] = None) -> None:
    if is_stopped(root, env):
        raise KillSwitchOn("kill switch is on: ERIC is watch-only")


def set_stopped(
    root: Path, on: bool, reason: str = "", now: Optional[datetime] = None, env: Optional[Mapping[str, str]] = None
) -> str:
    """Turn the stop file on or off. Writes or removes only stop files. Returns a short status line."""
    if not on:
        for path in candidates(root, env):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        return status_line(root, env)
    text = reason.strip() or "stopped by a person"
    if not _REASON_OK.match(text):
        raise ValueError("reason must be plain words, up to 120 characters")
    path = stop_path(root, env)
    stamp = (now or datetime.now()).isoformat(timespec="seconds")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{stamp} {text}\n", encoding="utf-8")
    return status_line(root, env)


def survives_reinstall(root: Path, env: Optional[Mapping[str, str]] = None) -> bool:
    """True when `on` writes outside the ERIC folder, so a reinstall or rollback keeps it."""
    first = stop_path(root, env).resolve()
    return root.resolve() not in first.parents


def status_line(root: Path, env: Optional[Mapping[str, str]] = None) -> str:
    if is_stopped(root, env):
        return "kill switch ON: ERIC is watch-only (it watches and tells, it does not act)"
    return "kill switch off"
