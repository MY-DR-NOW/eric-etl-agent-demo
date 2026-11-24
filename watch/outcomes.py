"""Real outcomes, typed in by a person: what actually happened on a morning. This is the ground truth Eric is scored against.

Append-only (one JSON line per entry, nothing is overwritten); when a day has several entries the latest one is used and the
earlier ones stay in the file as history. Holds no file names, sign-ins or server names: only a yes/no, times, a count and a
short note made of plain words.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Optional

_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_NOTE = re.compile(r"^[A-Za-z0-9 ,.;:()'/%\-]{0,160}$")
FIELDS = ("day", "recorded_utc", "real_problem", "first_notice", "real_first_load", "touches", "note")


class OutcomeError(ValueError):
    pass


def make_entry(
    day: str,
    real_problem: bool,
    first_notice: Optional[str],
    real_first_load: Optional[str],
    touches: int,
    note: str,
    recorded_utc: datetime,
) -> Dict[str, Any]:
    try:
        date.fromisoformat(day)
    except ValueError:
        raise OutcomeError("day must look like 2026-11-12") from None
    for label, value in (("first_notice", first_notice), ("real_first_load", real_first_load)):
        if value is not None and not _HHMM.match(value):
            raise OutcomeError(label + " must look like 07:35 (24-hour, MST)")
    if isinstance(touches, bool) or not isinstance(touches, int) or not 0 <= touches <= 100:
        raise OutcomeError("touches must be a whole number from 0 to 100")
    if not _NOTE.match(note):
        raise OutcomeError("note may use only plain words and punctuation, up to 160 characters")
    return {
        "day": day,
        "recorded_utc": recorded_utc.strftime("%Y-%m-%d %H:%M:%S"),
        "real_problem": bool(real_problem),
        "first_notice": first_notice,
        "real_first_load": real_first_load,
        "touches": touches,
        "note": note,
    }


def append_entry(path: Path, entry: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def downgrade_refusal(path: Path, day: str, real_problem: bool, replace_reason: str) -> Optional[str]:
    """Why a new entry is refused, or None. A day recorded as a problem stays a problem unless a reason is given."""
    prev = latest_by_day(path).get(day)
    if prev is not None and prev.get("real_problem") and not real_problem and not replace_reason.strip():
        return (
            "%s is already recorded as a problem day. To change it to no problem, give --replace-reason "
            "with plain words why." % day
        )
    return None


def latest_by_day(path: Path) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    if not path.exists():
        return out
    with open(str(path), encoding="utf-8") as fh:
        for raw in fh:
            if not raw.strip():
                continue
            try:
                e = json.loads(raw)
            except ValueError:
                continue
            if isinstance(e, dict) and set(e) == set(FIELDS):
                out[str(e["day"])] = e  # later lines replace earlier ones for the same day
    return out
